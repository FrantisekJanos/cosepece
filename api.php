<?php
// Strojový výstup (JSON, jen čtení) pro napojení dalších nástrojů (#28):
//   api.php                       tisky od poslední změny (since=YYYY-MM-DD, min_score, zakon=159/2006, limit)
//   api.php?tisk=221              detail tisku: skóre, důvody, hlasování, upozornění
//   api.php?upozorneni=1          upozornění (since, min_score, zakon, ct=221, limit)
//   api.php?tisk=221&text=1       detail tisku i s textem návrhu zákona (normativní část)
//   api.php?pn=2589               pozměňovací návrh: texty, příznaky, rozbor AI, vysvětlení „v praxi“
//   api.php?pn=2589&rozbor_verze=1   jedna verze rozboru AI z historie (u návrhu zákona ?tisk=221&rozbor_verze=1)
//   api.php?kontrola=1            tisky ke kontrole zvenčí (kontrola/AGENTS.md): skóre, počet PN a vysvětlení

declare(strict_types=1);

require_once __DIR__ . '/app/bootstrap.php';

use Hlidac\Api;
use Hlidac\RateLimit;
use Hlidac\Repo;

// limit dotazů na IP (config.php → rate_limit.api, výchozí 60 za minutu), popis na data.php#limity
RateLimit::guard('api', 60);
[$status, $body] = (new Api(db(), new Repo(db()), config()))->handle($_GET);
if (!headers_sent()) {
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Access-Control-Allow-Origin: *');
    header('Cache-Control: public, max-age=300');
    header('X-Content-Type-Options: nosniff');
}
echo json_encode($body, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT), "\n";
