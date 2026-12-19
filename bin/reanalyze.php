<?php
// Znovu spočítá pravidlové signály (přílepek, rozsah, zpětnost, lhůty) u už stažených textů tisků a PN,
// bez stahování z psp.cz a bez AI; pak přepočítá skóre. Použití po změně pravidel v PnText/TiskText:
//   php bin/reanalyze.php
// Když po změně pravidel vyjde normativní část prázdná (dokument má jen důvodovou zprávu, např. tisk 87),
// rozbor AI se smaže: vznikl z textu, který znění návrhu není, a fronta AI ho už nepřepíše (chars > 0).

declare(strict_types=1);

require_once __DIR__ . '/../app/bootstrap.php';

use Hlidac\PnText;
use Hlidac\Scorer;
use Hlidac\TiskText;

$db = db();
$changed = ['pn' => 0, 'tisk' => 0, 'rozbor_smazan' => []];
// rozbor AI z textu bez znění návrhu: smazat (historie v ai_revize zůstane)
$clearAi = function (string $table, string $column, int $id, string $label, array $r, int $chars) use ($db, &$changed): void {
    if ($chars === 0 && (int)$r['chars'] > 0 && $r['ai_json'] !== null) {
        $db->run("UPDATE $table SET ai_json = NULL, ai_score = NULL, ai_at = NULL, ai_model = NULL WHERE $column = ?", [$id]);
        if ($table === 'pn_text') {
            // vysvětlení „v praxi“ vzniklo ze stejného textu
            $db->run('UPDATE pn_text SET praxe_json = NULL, praxe_model = NULL, praxe_at = NULL WHERE id_dokument = ?', [$id]);
        }
        $changed['rozbor_smazan'][] = $label;
    }
};
foreach ($db->all('SELECT x.id_dokument, x.cislo, x.text, x.signals, x.rule_score, x.chars, x.laws, x.ai_json, t.zakony FROM pn_text x JOIN tisky t ON t.ct = x.ct') as $r) {
    $a = PnText::analyze((string)$r['text'], array_filter(explode(',', (string)$r['zakony'])), config());
    $signals = json_encode($a['signals'], JSON_UNESCAPED_UNICODE);
    // i když se změní jen seznam měněných zákonů (zákon, který mění i sám návrh, signál ani body nemění)
    if ($signals !== (string)$r['signals'] || (int)$a['score'] !== (int)$r['rule_score'] || (int)$a['chars'] !== (int)$r['chars']
        || implode(',', $a['laws']) !== (string)$r['laws']) {
        $db->run('UPDATE pn_text SET signals = ?, rule_score = ?, laws = ?, chars = ? WHERE id_dokument = ?',
            [$signals, (int)$a['score'], implode(',', $a['laws']), (int)$a['chars'], (int)$r['id_dokument']]);
        $clearAi('pn_text', 'id_dokument', (int)$r['id_dokument'], 'PN ' . $r['cislo'], $r, (int)$a['chars']);
        $changed['pn']++;
    }
}
foreach ($db->all('SELECT ct, text, signals, chars, ai_json FROM tisk_text') as $r) {
    $a = TiskText::analyze((string)$r['text']);
    $signals = json_encode($a['signals'], JSON_UNESCAPED_UNICODE);
    if ($signals !== (string)$r['signals'] || (int)$a['chars'] !== (int)$r['chars']) {
        $db->run('UPDATE tisk_text SET signals = ?, chars = ? WHERE ct = ?', [$signals, (int)$a['chars'], (int)$r['ct']]);
        $clearAi('tisk_text', 'ct', (int)$r['ct'], 'tisk ' . $r['ct'], $r, (int)$a['chars']);
        $changed['tisk']++;
    }
}
$scorer = new Scorer($db, config());
$scorer->scoreBills();
$scorer->scoreAlerts();
echo 'Změněno: ' . json_encode($changed) . ", skóre přepočítáno\n";
