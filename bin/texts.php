<?php
// Dožene stažení všech textů tisků a PN (kromě tisků, které už jsou zákonem): php bin/texts.php
// Po změně pravidel: php bin/texts.php --reanalyze
// Po změně převodu z Wordu (PnText::docxToText): php bin/texts.php --prevest [--nanecisto] [--limit=N]
// Běžná synchronizace stahuje jen pár textů za běh; tohle projede vše najednou (šetrně, s pauzami).

declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    exit;
}

require dirname(__DIR__) . '/app/bootstrap.php';

use Hlidac\Http;
use Hlidac\PnText;
use Hlidac\Revisions;
use Hlidac\Scorer;
use Hlidac\TiskText;

// --reanalyze: jen přepočítá pravidlové signály z už stažených textů (po změně pravidel), nic nestahuje
if (in_array('--reanalyze', $argv, true)) {
    $n = 0;
    foreach (db()->all('SELECT ct, text FROM tisk_text WHERE chars > 0') as $x) {
        $a = TiskText::analyze((string)$x['text']);
        db()->run('UPDATE tisk_text SET signals = ? WHERE ct = ?', [json_encode($a['signals'], JSON_UNESCAPED_UNICODE), (int)$x['ct']]);
        $n++;
    }
    foreach (db()->all('SELECT x.id_dokument, x.text, t.zakony FROM pn_text x LEFT JOIN tisky t ON t.ct = x.ct WHERE x.chars > 0') as $x) {
        $a = PnText::analyze((string)$x['text'], array_filter(explode(',', (string)$x['zakony'])), config());
        db()->run('UPDATE pn_text SET signals = ?, laws = ?, rule_score = ? WHERE id_dokument = ?',
            [json_encode($a['signals'], JSON_UNESCAPED_UNICODE), implode(',', $a['laws']), (int)$a['score'], (int)$x['id_dokument']]);
        $n++;
    }
    $scorer = new Scorer(db(), config());
    $scorer->scoreBills();
    $scorer->scoreAlerts();
    echo "Přepočteno $n textů\n";
    exit(0);
}

// --prevest: uložené dokumenty (tisky před vyhlášením a jejich PN) znovu stáhne a převede z Wordu; uloží jen ty,
// jejichž text se změnil (#254: automatické číslování). Text i signály se přepíšou, předchozí text zůstane v historii
// verzí. Rozbor AI a vysvětlení zůstanou, nové se nevytvoří samy (náklady). --nanecisto jen spočítá změny.
if (in_array('--prevest', $argv, true)) {
    $dry = in_array('--nanecisto', $argv, true);
    $limit = preg_match('~^--limit=(\d+)$~m', implode("\n", $argv), $m) ? (int)$m[1] : PHP_INT_MAX;
    $done = ['tisk' => 0, 'pn' => 0, 'beze_zmeny' => 0, 'chyby' => 0];
    $jobs = [
        'tisk' => db()->all("SELECT x.ct AS id, x.text, x.docx_url FROM tisk_text x JOIN tisky t ON t.ct = x.ct
            WHERE x.chars > 0 AND x.docx_url IS NOT NULL AND t.faze <> 'Vyhlášeno' ORDER BY x.ct"),
        'pn' => db()->all("SELECT x.id_dokument AS id, x.text, x.docx_url, t.zakony FROM pn_text x JOIN tisky t ON t.ct = x.ct
            WHERE x.chars > 0 AND x.docx_url IS NOT NULL AND t.faze <> 'Vyhlášeno' ORDER BY x.id_dokument"),
    ];
    foreach ($jobs as $kind => $rows) {
        foreach ($rows as $x) {
            if ($done['tisk'] + $done['pn'] + $done['beze_zmeny'] >= $limit) {
                break 2;
            }
            try {
                $text = PnText::docxToText(Http::get((string)$x['docx_url']));
            } catch (Throwable $ex) {
                $done['chyby']++;
                echo "chyba $kind {$x['id']}: " . $ex->getMessage() . "\n";
                continue;
            }
            usleep(300_000); // šetrně k serveru psp.cz
            $text = mb_substr($text, 0, $kind === 'tisk' ? TiskText::STORED_MAX : PnText::STORED_MAX);
            if ($text === (string)$x['text'] || trim($text) === '') {
                $done['beze_zmeny']++;
                continue;
            }
            $done[$kind]++;
            if ($dry) {
                continue;
            }
            $id = (int)$x['id'];
            db()->pdo->beginTransaction();
            Revisions::recordText(db(), $kind, $id, 'zaloha');
            if ($kind === 'tisk') {
                $a = TiskText::analyze($text);
                db()->run('UPDATE tisk_text SET text = ?, chars = ?, signals = ? WHERE ct = ?',
                    [$text, (int)$a['chars'], json_encode($a['signals'], JSON_UNESCAPED_UNICODE), $id]);
            } else {
                $a = PnText::analyze($text, array_filter(explode(',', (string)$x['zakony'])), config());
                db()->run('UPDATE pn_text SET text = ?, chars = ?, laws = ?, signals = ?, rule_score = ? WHERE id_dokument = ?',
                    [$text, (int)$a['chars'], implode(',', $a['laws']), json_encode($a['signals'], JSON_UNESCAPED_UNICODE), (int)$a['score'], $id]);
            }
            Revisions::recordText(db(), $kind, $id, 'prevod');
            db()->pdo->commit();
        }
    }
    if (!$dry) {
        $scorer = new Scorer(db(), config());
        $scorer->scoreBills();
        $scorer->scoreAlerts();
    }
    echo ($dry ? 'Nanečisto: ' : '') . json_encode($done, JSON_UNESCAPED_UNICODE) . "\n";
    exit($done['chyby'] > 0 ? 2 : 0);
}

$config = config();
$config['tisk_text'] = ['enabled' => true, 'per_run' => 25];
$config['pn_text'] = ['enabled' => true, 'per_run' => 25];

$total = ['tisky' => 0, 'pn' => 0, 'errors' => 0];
foreach (['tisky' => new TiskText(db(), $config), 'pn' => new PnText(db(), $config)] as $label => $fetcher) {
    do {
        $stats = $fetcher->run();
        $total[$label] += $stats['fetched'];
        $total['errors'] += $stats['errors'];
        echo date('H:i:s') . " $label: +{$stats['fetched']} (chyb {$stats['errors']}), celkem {$total[$label]}\n";
    } while ($stats['fetched'] + $stats['errors'] > 0);
}

// pravidlové signály z nových textů se promítnou do skóre hned
$scorer = new Scorer(db(), config());
$scorer->scoreBills();
$scorer->scoreAlerts();
echo json_encode($total, JSON_UNESCAPED_UNICODE), "\n";
