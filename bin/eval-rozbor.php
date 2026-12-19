<?php
// Eval rozborů AI na zlaté sadě (eval/rozbor/sada.json): PN ověřené kontrolami tisků (kontrola/vysledky).
// Každý případ projde stejným promptem, ověřením citací a pojistkami jako na webu (nic se neukládá) a porovná se
// s očekáváním: rozsah závažnosti, příznaky rozboru, zákony v jine_zakony. Pouštět před změnou promptu nebo modelu
// a po ní; výsledky se dají porovnat (--json).
//   php bin/eval-rozbor.php [--model=…] [--runs=3] [--pn=2392,1526] [--sada=eval/rozbor/sada.json]
//                           [--json=soubor.jsonl] [--min-podil=0.8]
//   --runs      běhy na případ (model kolísá): závažnost = medián, příznaky = většina (výchozí 3)
//   --min-podil pod tímto podílem prošlých případů skončí kódem 1 (výchozí: jen výpis, kód 0)
// Kód: 0 = doběhlo (a splnilo --min-podil), 1 = podíl pod --min-podil, 2 = neúplný běh (PN chybí v sadě nebo v DB, chyba modelu).

declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    exit;
}

require dirname(__DIR__) . '/app/bootstrap.php';

use Hlidac\AiReviewer;
use Hlidac\PnText;
use Hlidac\RozborEval;

$opt = getopt('', ['model:', 'runs:', 'pn:', 'sada:', 'json:', 'min-podil:']);
$root = dirname(__DIR__);
$cases = RozborEval::load((string)($opt['sada'] ?? "$root/eval/rozbor/sada.json"));
if (isset($opt['pn'])) {
    $only = array_map('intval', explode(',', (string)$opt['pn']));
    $cases = array_values(array_filter($cases, fn(array $c): bool => in_array($c['pn'], $only, true)));
    if ($missing = array_diff($only, array_column($cases, 'pn'))) {
        fwrite(STDERR, 'PN v sadě nejsou: ' . implode(', ', $missing) . "\n");
        exit(2);
    }
}
$runs = max(1, (int)($opt['runs'] ?? 3));
$config = config();
$db = db();
$reviewer = new AiReviewer($db, $config);
$model = (string)($opt['model'] ?? AiReviewer::model($config));
$out = isset($opt['json']) ? fopen((string)$opt['json'], 'a') : null;

$passed = 0;
$incomplete = 0;
foreach ($cases as $case) {
    $row = $db->one('SELECT x.*, t.uplny_nazev FROM pn_text x JOIN tisky t ON t.ct = x.ct WHERE x.cislo = ? AND x.ct = ?', [$case['pn'], $case['ct']]);
    if ($row === null || (int)$row['chars'] === 0) {
        echo "CHYBÍ  PN {$case['pn']}: text v databázi není\n";
        $incomplete++;
        continue;
    }
    $prompt = $reviewer->pnPromptForRow($row);
    $results = [];
    try {
        for ($i = 0; $i < $runs; $i++) {
            $r = $reviewer->callModel($prompt, $model);
            // jako AiReviewer::saveResult: ověřené citace a pojistky (strop závažnosti apod.)
            $r['citace'] = AiReviewer::verifyQuotes(array_slice(array_values(array_filter((array)($r['citace'] ?? []), 'is_string')), 0, 10),
                PnText::normativePart((string)$row['text']));
            $results[] = AiReviewer::sanitize($r);
        }
    } catch (Throwable $ex) {
        echo "CHYBA  PN {$case['pn']}: " . $ex->getMessage() . "\n";
        $incomplete++;
        continue;
    }
    [$merged, $fails] = RozborEval::checkRuns($results, $case);
    $scores = implode('/', array_map(fn(array $r): int => (int)$r['zavaznost'], $results));
    if ($fails === []) {
        $passed++;
        echo "OK     PN {$case['pn']} (tisk {$case['ct']}): závažnost {$merged['zavaznost']} [$scores]\n";
    } else {
        echo "NESEDÍ PN {$case['pn']} (tisk {$case['ct']}): " . implode('; ', $fails) . " [$scores]\n"
            . '       ' . ($case['proc'] ?? '') . "\n";
    }
    if ($out) {
        fwrite($out, json_encode(['datum' => date('c'), 'model' => $model, 'prompt' => AiReviewer::PROMPT_VERSION, 'pn' => $case['pn'],
            'zavaznosti' => array_map(fn(array $r): int => (int)$r['zavaznost'], $results), 'neshody' => $fails], JSON_UNESCAPED_UNICODE) . "\n");
    }
}
$done = count($cases) - $incomplete;
$share = $done > 0 ? $passed / $done : 0.0;
printf("\nProšlo %d z %d (%.0f %%), model %s, prompt v%d, %d běh(ů) na případ%s\n", $passed, $done, 100 * $share, $model,
    AiReviewer::PROMPT_VERSION, $runs, $incomplete ? ", neúplné: $incomplete" : '');
if ($incomplete > 0) {
    exit(2);
}
exit(isset($opt['min-podil']) && $share < (float)$opt['min-podil'] ? 1 : 0);
