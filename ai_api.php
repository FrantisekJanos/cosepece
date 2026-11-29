<?php
// Rozhraní pro vzdálený AI rozbor: hosting neumí spustit claude CLI, takže fronta textů se stáhne
// na stroj s Claude Code (bin/ai.php --remote), tam se posoudí přes předplatné a výsledky se pošlou zpět.
// Token jen v hlavičce X-Hlidac-Token (v adrese by končil v logu přístupů); vlastní token ai.remote_token,
// token webcronu (cron_token) tu neplatí. Bez ai.remote_token je rozhraní vypnuté.
//   GET  ai_api.php?action=queue&limit=10[&ct=221][&verify=1]  → {"items": [{kind, id, ct, prompt}]}
//        verify=1: nejzávažnější nálezy k ověření silnějším modelem
//        praxe=1: fronta vysvětlení PN „v praxi“ (kind = praxe; s verify=1 druhé kolo silnějším modelem;
//        s kontrola=1 kontrola hotových vysvětlení, kind = praxe_kontrola, položka nese praxe_at)
//        hlaseni=1: fronta hlášení čtenářů k roztřídění (kind = hlaseni, app/Reports.php); s verify=1 fronta
//        kontrol nahlášených vysvětlení silnějším modelem (kind = kontrola, id = id dokumentu PN)
//        skupiny=1: fronta posouzení „zvláštní pravidla pro vymezenou skupinu“ (app/GroupRules.php,
//        kind = skupina_tisk nebo skupina_pn); s verify=1 nálezy rychlého modelu k potvrzení silnějším
//   POST ai_api.php?action=result  {"kind","id","result","model"} nebo {"kind","id","error"}
//        u kind = praxe odpověď {"ok": true, "accepted": false}, když výsledek neprošel pojistkami
//   POST ai_api.php?action=done    → přepočet skóre

declare(strict_types=1);

require_once __DIR__ . '/app/bootstrap.php';

use Hlidac\AiReviewer;
use Hlidac\GroupRules;
use Hlidac\PnPractice;
use Hlidac\Reports;
use Hlidac\Scorer;

header('Content-Type: application/json; charset=utf-8');

function aiApiReply(array $data, int $status = 200): never
{
    http_response_code($status);
    echo json_encode($data, JSON_UNESCAPED_UNICODE);
    exit;
}

// vlastní token pro AI: jeden uniklý token tak neotevře webcron i zápis výsledků rozboru
$expected = (string)config('ai.remote_token', '');
// jen v hlavičce X-Hlidac-Token (token v adrese by končil v logu přístupů)
$token = Hlidac\Http::requestToken($_SERVER, $_GET);
// po 10 chybných tokenech za 15 minut se adresa dočasně odmítá (hádání tokenu)
$blocked = Hlidac\RateLimit::authBlocked();
if ($blocked !== null) {
    aiApiReply(['error' => 'Příliš mnoho chybných pokusů, zkuste to za ' . $blocked . ' s'], 429);
}
if ($expected === '' || str_starts_with($expected, 'ZMENTE') || !hash_equals($expected, $token)) {
    Hlidac\RateLimit::authFailed();
    aiApiReply(['error' => 'Neplatný token'], 403);
}
if (empty(config('ai.enabled'))) {
    aiApiReply(['error' => 'AI rozbor je vypnutý (ai.enabled)'], 409);
}

$reviewer = new AiReviewer(db(), config());
$practice = new PnPractice(db(), config());
$reports = new Reports(db(), config());
$groups = new GroupRules(db(), config());
$action = (string)($_GET['action'] ?? '');

try {
    if ($action === 'queue' && $_SERVER['REQUEST_METHOD'] === 'GET') {
        $limit = max(1, min(50, (int)($_GET['limit'] ?? 10)));
        $ct = isset($_GET['ct']) ? (int)$_GET['ct'] : null;
        // známka života klienta AI i při prázdné frontě (hlídání dat v botovi reels)
        $reviewer->markPolled();
        if (!empty($_GET['hlaseni'])) {
            aiApiReply(['items' => !empty($_GET['verify']) ? $reports->checkQueue($limit) : $reports->queue($limit)]);
        }
        if (!empty($_GET['skupiny'])) {
            aiApiReply(['items' => $groups->queue($limit, $ct, !empty($_GET['verify']))]);
        }
        if (!empty($_GET['praxe'])) {
            if (!empty($_GET['kontrola'])) {
                aiApiReply(['items' => $practice->checkQueue($limit, $ct)]);
            }
            aiApiReply(['items' => $practice->queue($limit, $ct, !empty($_GET['verify']))]);
        }
        aiApiReply(['items' => $reviewer->queue($limit, $ct, !empty($_GET['verify']))]);
    }
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
        aiApiReply(['error' => 'Neznámá akce'], 400);
    }
    if ($action === 'result') {
        $body = json_decode((string)file_get_contents('php://input', false, null, 0, 1_000_000), true);
        if (!is_array($body) || !isset($body['kind'], $body['id'])) {
            aiApiReply(['error' => 'Chybí kind a id'], 400);
        }
        $isPractice = (string)$body['kind'] === 'praxe';
        $isReport = (string)$body['kind'] === 'hlaseni';
        $isCheck = (string)$body['kind'] === 'kontrola';
        $isPracticeCheck = (string)$body['kind'] === 'praxe_kontrola';
        $isGroup = in_array((string)$body['kind'], ['skupina_tisk', 'skupina_pn'], true);
        if (isset($body['result']) && is_array($body['result'])) {
            $model = isset($body['model']) && is_string($body['model']) && preg_match('~^[a-z0-9.\-]{1,60}$~', $body['model']) ? $body['model'] : null;
            if ($isGroup) {
                // zvláštní pravidla pro skupinu: nález bez ověřené citace zruší pojistky, do skóre nevstupuje
                aiApiReply(['ok' => true, 'accepted' => $groups->saveResult((string)$body['kind'], (int)$body['id'], $body['result'], $model)]);
            }
            if ($isPracticeCheck) {
                // kontrola vysvětlení „v praxi“: výsledek patří k verzi praxe_at, ke starší verzi se zahodí
                $for = isset($body['praxe_at']) && is_string($body['praxe_at']) ? $body['praxe_at'] : null;
                aiApiReply(['ok' => true, 'accepted' => $practice->saveCheck((int)$body['id'], $body['result'], $model, $for)]);
            }
            if ($isCheck) {
                // kontrola nahlášeného vysvětlení: oprava, která neprojde pojistkami, se neuloží a zkusí se znovu
                // jen k hlášením a verzi vysvětlení ze zadání (starší klient je neposílá: pak ke všem čekajícím)
                $reportIds = isset($body['reports']) && is_array($body['reports']) ? array_values(array_filter($body['reports'], 'is_int')) : null;
                $for = isset($body['praxe_at']) && is_string($body['praxe_at']) ? $body['praxe_at'] : null;
                aiApiReply(['ok' => true, 'accepted' => $reports->saveCheck((int)$body['id'], $body['result'], $model, $reportIds, $for)]);
            }
            if ($isReport) {
                // třídění hlášení čtenáře: verdikt mimo pevný seznam hlášení neschválí ani nevyřadí
                aiApiReply(['ok' => true, 'accepted' => $reports->saveResult((int)$body['id'], $body['result'], $model)]);
            }
            if ($isPractice) {
                // vysvětlení PN „v praxi“: výsledek, který neprojde pojistkami, se neuloží a zkusí se znovu
                aiApiReply(['ok' => true, 'accepted' => $practice->saveResult((int)$body['id'], $body['result'], $model)]);
            }
            $reviewer->saveResult((string)$body['kind'], (int)$body['id'], $body['result'], $model);
        } elseif ($isGroup) {
            $groups->saveError((string)$body['kind'], (int)$body['id'], (string)($body['error'] ?? 'Neznámá chyba'));
        } elseif ($isPracticeCheck) {
            $practice->saveCheckError((int)$body['id'], (string)($body['error'] ?? 'Neznámá chyba'));
        } elseif ($isCheck) {
            $reports->saveCheckError((int)$body['id'], (string)($body['error'] ?? 'Neznámá chyba'));
        } elseif ($isReport) {
            $reports->saveError((int)$body['id'], (string)($body['error'] ?? 'Neznámá chyba'));
        } elseif ($isPractice) {
            // klient hlásí výpadek modelu (limit předplatného, časový limit): nepočítá se mezi odmítnutí pojistkou
            $practice->saveError((int)$body['id'], (string)($body['error'] ?? 'Neznámá chyba'));
        } else {
            $reviewer->saveError((string)$body['kind'], (int)$body['id'], (string)($body['error'] ?? 'Neznámá chyba'));
        }
        aiApiReply(['ok' => true]);
    }
    if ($action === 'done') {
        $scorer = new Scorer(db(), config());
        $scorer->scoreBills();
        $scorer->scoreAlerts();
        aiApiReply(['ok' => true]);
    }
    aiApiReply(['error' => 'Neznámá akce'], 400);
} catch (Throwable $ex) {
    error_log('ai_api.php: ' . $ex->getMessage());
    Hlidac\Sentry::capture($ex, ['kde' => 'ai_api.php']);
    aiApiReply(['error' => Hlidac\Http::redact($ex->getMessage())], 500);
}
