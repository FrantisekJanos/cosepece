<?php
// Druh dokumentu (app/PnKind.php) u už stažených textů PN: přepočet a měření nad skutečnými daty.
//   php bin/pn-kind.php --report [--ct N] [--sample N]   výpis (nic nezapisuje)
//   php bin/pn-kind.php --save [--ct N]                  zapíše pn_text.druh_dokumentu a druh_signaly (druh jen z textu)
// Výpis jde jen na stdout: počty po druzích z textu a po pojistce shody (PnKind::verify), podíl „nejasny“,
// všechny PN mimo „bezny“, úplné výpisy podezřelých „bezny“ (lobby, odkaz na jiný PN, krátký text změn)
// a náhodný vzorek ostatních „bezny“ (--sample, výchozí 30).

declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    exit;
}

require dirname(__DIR__) . '/app/bootstrap.php';

use Hlidac\PnKind;
use Hlidac\PnText;

const SHORT_CHANGE_CHARS = 800;

$save = in_array('--save', $argv, true);
$report = in_array('--report', $argv, true);
$ct = null;
$sample = 30;
foreach ($argv as $i => $arg) {
    if ($arg === '--ct' && isset($argv[$i + 1])) {
        $ct = (int)$argv[$i + 1];
    } elseif ($arg === '--sample' && isset($argv[$i + 1])) {
        $sample = max(0, (int)$argv[$i + 1]);
    }
}
if (!$save && !$report) {
    fwrite(STDERR, "Použití: php bin/pn-kind.php [--save] [--report] [--sample N] [--ct N]\n");
    exit(2);
}

$db = db();
// čísla PN podle tisku (odkaz na jiný PN platí jen v rámci téhož tisku)
$ctPns = [];
foreach ($db->all('SELECT ct, cislo FROM pn') as $p) {
    $ctPns[(int)$p['ct']][] = (int)$p['cislo'];
}
$where = $ct === null ? '' : ' WHERE ct = ' . $ct;
$rows = $db->all('SELECT id_dokument, ct, cislo, text, laws, ai_json, praxe_json, praxe_zobrazit FROM pn_text' . $where . ' ORDER BY ct, cislo');

$fromText = [];
$afterVerify = [];
$withText = 0;
$unclear = 0;
$rest = [];
$listing = [];
foreach ($rows as $r) {
    $text = (string)$r['text'];
    $k = PnKind::fromText($text, (int)$r['cislo'], $ctPns[(int)$r['ct']] ?? []);
    $praxe = (int)$r['praxe_zobrazit'] === 1 ? (json_decode((string)$r['praxe_json'], true) ?: null) : null;
    $zavaznost = json_decode((string)$r['ai_json'], true)['zavaznost'] ?? null;
    $verified = PnKind::verify($k['druh'], $praxe, explode(',', (string)$r['laws']),
        $zavaznost === null ? null : (int)$zavaznost, $k['signaly']);
    $fromText[$k['druh']] = ($fromText[$k['druh']] ?? 0) + 1;
    $afterVerify[$verified] = ($afterVerify[$verified] ?? 0) + 1;
    if ($k['signaly']['ma_text']) {
        $withText++;
        $unclear += $verified === 'nejasny' ? 1 : 0;
    }
    if ($save) {
        $db->run('UPDATE pn_text SET druh_dokumentu = ?, druh_signaly = ? WHERE id_dokument = ?',
            [$k['druh'], json_encode($k['signaly'], JSON_UNESCAPED_UNICODE), (int)$r['id_dokument']]);
    }
    if (!$report) {
        continue;
    }
    // řádek výpisu: číslo, tisk, druh po pojistce, odkazované PN, prvních 120 znaků hlavičky
    $line = implode("\t", [$r['cislo'], $r['ct'], $verified, implode(',', $k['signaly']['odkaz_pn']),
        str_replace(["\n", "\t"], ' ', mb_substr(PnKind::headOf($text), 0, 120))]);
    if ($verified !== 'bezny') {
        $rest[] = $line;
        continue;
    }
    $suspicious = $k['signaly']['lobby'] || $k['signaly']['odkaz_pn'] !== []
        || mb_strlen(PnText::normativePart($text)) < SHORT_CHANGE_CHARS;
    $listing[$suspicious ? 'suspicious' : 'ordinary'][] = $line;
}

if ($save) {
    echo 'Uloženo: ' . count($rows) . " PN\n";
}
if (!$report) {
    exit(0);
}
$printCounts = static function (string $title, array $counts): void {
    echo $title . "\n";
    foreach (PnKind::KINDS as $druh) {
        echo $druh . "\t" . ($counts[$druh] ?? 0) . "\n";
    }
};
$printCounts('# druh z textu', $fromText);
$printCounts('# druh po pojistce shody (verify)', $afterVerify);
echo "# podíl nejasny z PN s textem (po pojistce)\n";
echo $unclear . '/' . $withText . "\t" . ($withText > 0 ? round(100 * $unclear / $withText, 1) : 0) . " %\n";
echo "# cislo\tct\tdruh\todkaz_pn\thlavicka (120 znaků)\n";
echo "# PN mimo bezny\n" . implode("\n", $rest) . ($rest === [] ? '' : "\n");
echo "# podezřelé bezny (lobby, odkaz na jiný PN, text změn pod " . SHORT_CHANGE_CHARS . " znaků)\n";
$suspicious = $listing['suspicious'] ?? [];
echo implode("\n", $suspicious) . ($suspicious === [] ? '' : "\n");
$ordinary = $listing['ordinary'] ?? [];
// náhodný výběr v PHP (SQL RANDOM()/RAND() se mezi databázemi liší)
shuffle($ordinary);
echo "# vzorek ostatních bezny (" . min($sample, count($ordinary)) . ' z ' . count($ordinary) . ")\n";
$picked = array_slice($ordinary, 0, $sample);
echo implode("\n", $picked) . ($picked === [] ? '' : "\n");
