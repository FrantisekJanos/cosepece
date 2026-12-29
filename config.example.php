<?php
// Vzor konfigurace. Zkopírujte jako config.php a upravte. config.php se do gitu nenahrává.

return [
    // veřejná adresa webu (bez lomítka na konci) – používá se v odkazech v příspěvcích
    'site_url' => 'https://hlidac.example.cz',

    // hezké adresy bez .php (/tisk/221, /zakon/159/2006, /tisky…); potřebují Apache s mod_rewrite a .htaccess.
    // Na hostingu bez mod_rewrite nastavte false: web pak používá adresy s .php (tisk.php?ct=221).
    'pretty_urls' => true,

    // databáze: SQLite (výchozí, nic nenastavujete), PostgreSQL nebo MySQL/MariaDB
    'db_dsn' => 'sqlite:' . __DIR__ . '/data/hlidac.sqlite',
    // 'db_dsn' => 'pgsql:host=localhost;dbname=hlidac',
    // 'db_dsn' => 'mysql:host=localhost;dbname=hlidac;charset=utf8mb4',
    'db_user' => null,
    'db_pass' => null,

    // zdroj dat
    'source_url' => 'https://www.psp.cz/eknih/cdrom/opendata/',
    'source_dir' => null, // lokální adresář se ZIPy místo stahování (testy)

    // tajný klíč pro webcron (cron.php): posílá se v hlavičce X-Hlidac-Token
    'cron_token' => 'ZMENTE-NA-DLOUHY-NAHODNY-RETEZEC',
    // true = cron.php přijme token i v adrese (cron.php?token=…), jen pro webcron, který hlavičku poslat neumí;
    // token v adrese končí v logu přístupů, proto je výchozí false
    'cron_query_token' => false,

    // sledované zákony (číslo/rok) a tisky – dostanou přednost a vlastní upozornění
    'watch_laws' => ['159/2006', '586/1992'],
    'watch_tisky' => [],

    // od kolika PN za jeden běh jde o „nával“
    'surge_threshold' => 10,

    // měření návštěvnosti Umami (bez cookies); prázdné = tracker se nevloží
    'umami' => [
        'src' => '',        // např. https://stat.example.cz/sv.js
        'website_id' => '',
        'domains' => '',    // měřit jen na těchto doménách, např. example.cz
    ],

    // Google Analytics 4, jen se souhlasem z cookie lišty; prázdné = lišta ani GA4 se nevloží
    'ga4' => [
        'measurement_id' => '', // např. G-XXXXXXXXXX
    ],

    // Chat (služba /chat-api): 'vypnuto' = nic se nevloží, 'skryte' = jen s cookie chat_beta nebo ?chat=<kód>
    // (platnost ověřuje služba), 'verejne' = vždy
    'chat' => [
        'rezim' => 'vypnuto',
    ],

    // odkaz na veřejné issues (podněty a chyby)
    // limity dotazů z jedné IP adresy za minutu (app/RateLimit.php; 0 = bez limitu); popis pro uživatele na data.php#limity
    'rate_limit' => ['web' => 240, 'api' => 60, 'rss' => 30, 'og' => 120],

    // adresa MCP serveru pro AI asistenty (stránka mcp.php); prázdné = https://mcp.<doména webu>/mcp
    'mcp_url' => '',
    // vydávání tokenů na stránce mcp.php (jen s PostgreSQL a službou rag/): zapnuto, limity na IP a den
    // token z webu se zruší, když ho nikdo nepoužije do unused_days dní nebo ho nepoužívá déle než idle_days dní
    'mcp' => ['web_tokens' => true, 'tokens_per_ip' => 3, 'tokens_per_day' => 200, 'unused_days' => 7, 'idle_days' => 90],

    'issues_url' => 'https://github.com/FrantisekJanos/cosepece/issues',

    // stránka /provozovatel (impressum, AI Act a GDPR): kdo web provozuje a odpovídá za obsah; jména a e-mail patří
    // jen sem, ne do repozitáře. Dokud nejsou vyplněné nazev, aspoň jedna osoba a email, stránka ukáže kontakt přes GitHub.
    'provozovatel' => [
        'nazev' => '',          // jméno a příjmení nebo spolek
        'sidlo' => '',          // obec nebo sídlo, případně IČO
        'osoby' => [            // za co kdo odpovídá, např. ['jmeno' => '…', 'role' => 'web a rozbory AI']
        ],
        'email' => '',          // kontaktní e-mail pro opravy, stížnosti a žádosti podle GDPR
        'lhuta_dni' => 0,       // do kolika dní odpovídáme (0 = neuvádět)
    ],

    // stahování textů pozměňovacích návrhů (Word) a pravidlová analýza přílepků a rozsahu
    // které pozměňovací návrhy prošly: stahování souhrnů PN po 2. čtení (párování s hlasováním jen se službou rag/)
    'pn_outcome' => ['enabled' => true, 'per_run' => 10, 'retry_hours' => 24],

    'pn_text' => [
        'enabled' => true,
        'per_run' => 40, // kolik PN zpracovat za jeden běh (první běh dožene historii postupně)
        'retry_hours' => 24, // neúspěšné stažení (síť, chybějící Word) zkusit znovu po tolika hodinách
    ],

    // nové kroky a PN ze stránek historie tisků (historie.sqw), než je přinesou noční otevřená data psp.cz:
    // tisky se změnou v posledních `days` dnech a tisky na pořadu běžící nebo příští schůze
    'history_html' => [
        'enabled' => true,
        'per_run' => 30, // nejvýš tolik stránek za běh synchronizace (hodinu)
        'days' => 14,
        'delay_ms' => 1000, // pauza mezi požadavky na psp.cz
    ],

    // stahování textů samotných návrhů zákonů (Word); zásadní změny bývají přímo v poslaneckých návrzích
    // příprava návrhu u vlády z otevřených dat Úřadu vlády (ODok/VeKLEP); jen zobrazení u tisku
    'odok' => [
        'enabled' => true,
    ],

    'tisk_text' => [
        'enabled' => true,
        'per_run' => 15, // přednost mají poslanecké a senátní návrhy, § 90/2 a zkrácené lhůty
        'retry_hours' => 24,
        'refresh_days' => 7, // jednou za týden ověřit, jestli psp.cz nevyměnilo dokument (pak nové znění a nový rozbor)
        'refresh_per_run' => 5,
    ],

    // rozbor textů návrhů zákonů a PN přes Claude (zpětná účinnost, zkrácení lhůt vymáhání, přílepky,
    // prospěch úzké skupiny). Výchozí je levný model Haiku.
    //  - backend 'cli': claude -p přes předplatné Claude Code. Na sdíleném hostingu CLI není – tam spouštějte
    //    z vlastního počítače: php bin/ai.php --remote=https://vas-web.cz --token=REMOTE_TOKEN
    //  - backend 'api': placené Claude API s klíčem (api_key nebo proměnná ANTHROPIC_API_KEY)
    'ai' => [
        'enabled' => false,
        'backend' => 'cli',
        'cli_path' => 'claude', // v cronu bývá potřeba plná cesta, např. /Users/jmeno/.local/bin/claude
        // 'cli_prefix' => [], // spouštěč před cli_path, např. [PHP_BINARY] pro skript .php (Windows, testy)
        'remote_token' => '',   // vlastní token pro ai_api.php (jiný než cron_token); prázdné = rozhraní vypnuté
        'api_key' => '',
        'model' => 'claude-haiku-5-5',
        // druhé kolo: nálezy se závažností ≥ verify_min znovu posoudí silnější model (php bin/ai.php --verify)
        'verify_model' => 'claude-sonnet-5-5',
        'verify_min' => 6,
        // spolehlivost (#7 bod 7): hraniční hodnocení repeat_min–repeat_max posoudí rychlý model repeat_runs× a platí medián;
        // každý sample_every-tý text s hodnocením pod sample_below namátkou ověří i silnější model
        'repeat_runs' => 3, 'repeat_min' => 3, 'repeat_max' => 7, 'sample_every' => 10, 'sample_below' => 4,
        // vysvětlení PN „v praxi“ (app/PnPractice.php, bin/ai.php --praxe): samostatný průchod, do skóre nevstupuje.
        // praxe_bill_max = do kolika znaků se text návrhu zákona přiloží celý (u delších jen články, které PN zmiňuje);
        // praxe_verify_min = od jaké závažnosti (nebo s příznakem pravidel) vysvětlení přepíše silnější model;
        // praxe_verify_types = typy změn, které přepíše vždy (výchozí ['vecna_zmena']; [] = jen podle závažnosti)
        // praxe_tries = kolikrát smí pojistky výsledek odmítnout; praxe_fails = kolikrát smí selhat model nebo spojení
        // praxe_check = hotové vysvětlení zkontroluje nezávislý model (praxe_check_model) a ukáže se, až ho kontrola
        // pustí; s chybou ho druhé kolo přepíše s výtkami, nejvýš praxe_rewrites× po sobě (false = ukáže se hned)
        'praxe_enabled' => true, 'praxe_bill_max' => 40000, 'praxe_verify_min' => 4, 'praxe_verify_types' => ['vecna_zmena'], 'praxe_tries' => 3, 'praxe_fails' => 10,
        'praxe_check' => true, 'praxe_check_model' => 'claude-opus-5-5', 'praxe_rewrites' => 2,
        'per_run' => 20,       // kolik textů (tisky + PN) posoudit za běh
        'max_chars' => 150000, // delší texty se zkrátí
        // rozbor PN dostane i stav před změnou (přiložené znění, dotčená část návrhu): nejvýš znaků každého bloku, 0 = vypnuto
        'context_max' => 20000,
        'timeout' => 300,      // s na jeden rozbor přes CLI
    ],

    // hlášení chyb ve vysvětlení PN „v praxi“ od čtenářů (praporek u vysvětlení, app/Reports.php). Třídí je rychlý
    // model při běhu AI (bin/ai.php --hlaseni); přehled: php bin/hlaseni.php. per_hour = hlášení z jedné adresy
    // za hodinu, per_day = všech za den, open_per_pn = kolik nevyřízených smí čekat u jednoho vysvětlení,
    // keep_days = po kolika dnech se vyřazená hlášení smažou, tries = kolikrát smí třídění selhat
    // per_ip_day = kolik hlášení za 24 hodin z jedné adresy (per_day je strop pro všechny, vyřazená se nepočítají)
    'hlaseni' => ['enabled' => true, 'per_hour' => 5, 'per_ip_day' => 20, 'per_day' => 200, 'max_note' => 500, 'open_per_pn' => 10, 'keep_days' => 30, 'tries' => 3,
        // kontrola vysvětlení, ke kterému přišlo platné hlášení, silnějším modelem (bin/ai.php --hlaseni --verify):
        // check_per_day = strop zkontrolovaných hlášení za 24 h, check_tries = kolikrát smí oprava neprojít pojistkami
        'check' => true, 'check_per_day' => 40, 'check_tries' => 3,
        // zveřejnění platných hlášení s poznámkou jako podnětů na GitHubu (jedno vysvětlení = jeden podnět, další
        // hlášení jako komentář). Prázdný repo = vypnuto. S vyplněným repo formulář čtenáře upozorní, že se poznámka
        // zveřejní, a zveřejní se jen hlášení podaná s tímto upozorněním. dry_run = true jen zapisuje do
        // data/hlaseni-github.log (po vypnutí se zapsaná hlášení odešlou). token = fine-grained token jen s právem
        // „Issues: Read and write“ pro tento repozitář; patří jen do config.php na serveru. per_day = strop za 24 h.
        'github' => ['repo' => '', 'token' => '', 'dry_run' => true, 'per_day' => 20, 'label' => 'hlaseni-ctenaru'],
    ],

    // profily na sociálních sítích (ikony v hlavičce webu); výchozí jsou v app/View.php (View::SOCIAL),
    // tady je lze přepsat, prázdná adresa ikonu skryje
    // 'social' => ['facebook' => 'https://www.facebook.com/…', 'instagram' => '', 'x' => 'https://x.com/…'],

    // generátor Reels: worker na PC si přes reels_api.php bere úlohy a nahrává videa (token v hlavičce X-Hlidac-Token).
    // Prázdný token nebo ZMENTE… = rozhraní vypnuté (403). inbox_dir = mezisložka pro bota (volume reelsinbox).
    'reels' => [
        'worker_token' => '',
        'inbox_dir' => '/srv/reels-inbox',
    ],

    // váhy skóre závažnosti; co neuvedete, vezme se z Hlidac\Scorer::defaults()
    'scoring' => [
        // 'mp_bill' => 15, 'p90_passed' => 25, 'deadline_cut' => 15, 'short_gap' => 15,
        // 'pn_other_law' => 20, 'topic' => 15, 'level_major' => 50, 'level_watch' => 25,
        // víc problematických PN (#7 bod 6): 'pn_many_min' => 3, 'pn_many_share' => 0.2, 'pn_many_abs' => 10,
        // 'pn_flag_ai_min' => 6 (od této závažnosti AI je PN problematický),
        // body AI u PN: 'ai_pn_full_min' => 6, 'ai_pn_full_count' => 2, 'ai_pn_full_share' => 0.25, 'ai_pn_single_factor' => 0.5,
    ],

    // Sentry: hlášení neošetřených chyb. Prázdné dsn = vypnuto (nic se neodesílá).
    'sentry' => [
        'dsn' => '',
        'environment' => 'production',
    ],

    'notify' => [
        // true = nic se neposílá, příspěvky se zapisují do data/posts.log
        'dry_run' => true,
        'max_posts_per_run' => 10,
        // co se posílá: 'all' = vše nad prahem, 'watch' = jen sledované zákony, 'off' = nic
        // (vypnutá upozornění zůstanou jen na webu a v RSS a po zapnutí se zpětně neposílají)
        'post' => 'all',
        'hashtags' => '#Sněmovna',

        // na sítě jdou jen upozornění se skóre od tohoto prahu (0–100); ostatní zůstanou na webu
        'min_score' => 50,
        // upozornění pod prahem čeká tolik hodin na doběhnutí rozboru textů, pak se znovu posoudí skóre
        'hold_hours' => 48,
        // typy upozornění, které se neposílají nikdy: newbill, p90, cut, surge, passed, law, pn
        'kinds_off' => [],

        // Bluesky: handle a heslo aplikace (Nastavení → Soukromí a zabezpečení → Hesla aplikací)
        'bluesky' => [
            'enabled' => false,
            'service' => 'https://bsky.social',
            'handle' => 'hlidac-zakonu.bsky.social',
            'app_password' => '',
        ],
        // Mastodon: token aplikace s oprávněním write:statuses
        'mastodon' => [
            'enabled' => false,
            'instance' => 'https://mastodon.social',
            'token' => '',
            'visibility' => 'public',
        ],
        // Telegram: bot musí být administrátorem kanálu
        'telegram' => [
            'enabled' => false,
            'bot_token' => '',
            'chat_id' => '@hlidac_zakonu',
        ],
        // X: aplikace s oprávněním Read and write, klíče OAuth 1.0a
        'x' => [
            'enabled' => false,
            'api_key' => '',
            'api_secret' => '',
            'access_token' => '',
            'access_secret' => '',
        ],
    ],
];
