<?php
// Webcron pro hostingy bez přístupu k příkazové řádce: token v hlavičce X-Hlidac-Token. Token v adrese
// (/cron.php?token=…) končí v logu přístupů, proto platí jen se zapnutým cron_query_token (webcron, který
// hlavičku poslat neumí).

declare(strict_types=1);

require_once __DIR__ . '/app/bootstrap.php';

header('Content-Type: application/json; charset=utf-8');

// po 10 chybných tokenech za 15 minut se adresa dočasně odmítá (hádání tokenu)
$blocked = Hlidac\RateLimit::authBlocked('cron');
if ($blocked !== null) {
    Hlidac\RateLimit::deny($blocked);
}
// token v hlavičce X-Hlidac-Token (nekončí v logu přístupů); v adrese jen se zapnutým cron_query_token
$token = Hlidac\Http::requestToken($_SERVER, $_GET, config('cron_query_token', false) === true);
$expected = (string)config('cron_token', '');
if ($expected === '' || str_starts_with($expected, 'ZMENTE') || !hash_equals($expected, $token)) {
    Hlidac\RateLimit::authFailed('cron');
    http_response_code(403);
    echo json_encode(['error' => 'Neplatný token']);
    exit;
}

ignore_user_abort(true);
set_time_limit(600);
ini_set('memory_limit', '512M');

try {
    echo json_encode(Hlidac\Sync::run(), JSON_UNESCAPED_UNICODE);
} catch (Throwable $ex) {
    Hlidac\Sentry::capture($ex, ['kde' => 'cron.php']);
    http_response_code(500);
    echo json_encode(['error' => Hlidac\Http::redact($ex->getMessage())], JSON_UNESCAPED_UNICODE);
}
