-- Fronta reelů k publikaci (Telegram schválení, Instagram, Facebook a Threads).
CREATE TABLE IF NOT EXISTS reel_queue (
    id                     bigserial PRIMARY KEY,
    source                 text NOT NULL DEFAULT 'ukazka',
    ct                     integer,
    format                 text,
    video_path             text NOT NULL,
    video_sha256           text NOT NULL,
    caption                text NOT NULL,
    status                 text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','pending','approved','publishing','published','rejected','failed','unknown')),
    telegram_video_msg_id  bigint,
    telegram_msg_id        bigint,
    ig_container_id        text,
    ig_media_id            text,
    ig_permalink           text,
    fb_video_id            text,
    fb_permalink           text,
    public_token           text,
    error                  text,
    attempts               integer NOT NULL DEFAULT 0,
    created_at             timestamptz NOT NULL DEFAULT now(),
    sent_at                timestamptz,
    decided_at             timestamptz,
    published_at           timestamptz,
    UNIQUE (video_sha256),
    UNIQUE (public_token)
);
CREATE INDEX IF NOT EXISTS reel_queue_status_idx ON reel_queue (status, id);

-- Threads (2026-11-20): v produkci už tabulka existuje, sloupce se doplní na konec.
-- Pořadí sloupců nevadí, queue.py vybírá sloupce jménem (stejné pořadí jako pole Reel).
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS threads_container_id text;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS threads_media_id     text;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS threads_permalink    text;

-- Video na šířku 16:9 (2026-11-20): volitelné, pro Threads; FB a IG dostanou 9:16.
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS video_landscape_path      text;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS video_landscape_sha256    text;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS telegram_landscape_msg_id bigint;
-- otisk šířky, která opravdu odešla do Telegramu (schválit jde jen ta, kterou vlastník viděl)
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS telegram_landscape_sha256 text;

-- Drobný stav služby (např. offset Telegramu).
CREATE TABLE IF NOT EXISTS reel_state (
    key   text PRIMARY KEY,
    value text
);

-- Sada variant z generátoru (část 2, 2026-11-20): úlohy generátoru a vazba položek fronty na sadu.
CREATE TABLE IF NOT EXISTS reel_jobs (
    id            bigserial PRIMARY KEY,
    source        text NOT NULL CHECK (source IN ('manual','auto_pick','fresh')),
    ct            integer,
    format_hint   text,
    reason_keys   text,  -- JSON seznam klíčů v době založení (fresh)
    status        text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','claimed','done','failed','expired','cancelled')),
    claimed_at    timestamptz,
    claim_token   text,
    attempts      integer NOT NULL DEFAULT 0,
    error         text,
    set_id        bigint,
    created_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz,
    notified_at   timestamptz
);
-- Video k vybraným PN (/pn, 2026-11-24): čísla PN seřazená a bez duplicit; NULL = celý tisk.
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS focus_pn integer[];
-- Autopilot (2026-11-24): úloha zadaná se zapnutým autopilotem, její videa se zveřejní bez schválení.
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS autopilot boolean NOT NULL DEFAULT false;
-- Pro jeden tisk a jednu množinu PN nejvýš jedna aktivní úloha (úloha k celému tisku a k jeho PN běží vedle sebe).
-- Původní index jen nad ct se ruší.
DROP INDEX IF EXISTS reel_jobs_active_ct;
CREATE UNIQUE INDEX IF NOT EXISTS reel_jobs_active_ct_pn ON reel_jobs (ct, COALESCE(focus_pn, '{}'::integer[]))
    WHERE status IN ('queued','claimed') AND ct IS NOT NULL;

ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS set_id   bigint;  -- reel_jobs.id
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS variant  smallint;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS template text;
-- Autopilot: položka z úlohy s autopilotem (zveřejní se bez schválení).
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS autopilot boolean NOT NULL DEFAULT false;
-- Odesílání ke schválení (F1): počet pokusů, chyba, čas dalšího pokusu, čas převzetí; nový stav held.
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS send_attempts integer NOT NULL DEFAULT 0;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS send_error    text;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS next_send_at  timestamptz;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS picked_at     timestamptz;
-- Nové stavy expired, withdrawn a held: CHECK se vytvoří znovu (idempotentně, i nad starou produkční tabulkou).
ALTER TABLE reel_queue DROP CONSTRAINT IF EXISTS reel_queue_status_check;
ALTER TABLE reel_queue ADD CONSTRAINT reel_queue_status_check
    CHECK (status IN ('queued','pending','approved','publishing','published','rejected','failed','unknown',
                      'expired','withdrawn','held'));

-- Protokol úloh (F3, 2026-11-24): odklad, vydání s prodloužením, fáze, druh chyby, stavová zpráva.
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS not_before    timestamptz;  -- úloha se nevydá dřív
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS wait_reason   text;         -- proč čeká (např. titulek AI)
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS lease_until   timestamptz;  -- vydání platí do (claim, progress)
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS stage         text;         -- fáze: model, kontrola, oprava, render, upload
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS stage_at      timestamptz;
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS fail_kind     text;         -- content, timeout, env, infra, data, lease, scenar_data
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS env_retries   integer NOT NULL DEFAULT 0;  -- návraty do fronty (env, infra)
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS detail        text;         -- JSON výsledku po variantách: {"variants": [n…], "skipped": [{n, format, errors}]}
ALTER TABLE reel_jobs ADD COLUMN IF NOT EXISTS status_msg_id bigint;       -- stavová zpráva v Telegramu

-- Události úloh a workeru: historie a fronta zpráv do Telegramu.
-- urgency: 0 = jen historie, 1 = poslat hned, 2 = denní souhrn; dedupe brání dvojí události.
CREATE TABLE IF NOT EXISTS reel_events (
    id          bigserial PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT now(),
    kind        text NOT NULL,
    job_id      bigint,
    set_id      bigint,
    reel_id     bigint,
    detail      text,
    dedupe      text UNIQUE,
    urgency     smallint NOT NULL DEFAULT 0,
    notified_at timestamptz
);
CREATE INDEX IF NOT EXISTS reel_events_unsent_idx ON reel_events (urgency, id) WHERE notified_at IS NULL;
CREATE INDEX IF NOT EXISTS reel_events_job_idx ON reel_events (job_id, id);

-- Reels na X přes složku Pro X (2026-11-26): vlastník u zveřejněné položky klikne Na X, worker na PC zkopíruje
-- video do složky a nahlásí ready (nebo missing), bot pošle text s odkazem intent X. done/skipped = vyřízeno.
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS x_status       text;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS x_requested_at timestamptz;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS x_ready_at     timestamptz;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS x_msg_id       bigint;  -- zpráva Pro X / video chybí (odeslaná = nic znovu)
ALTER TABLE reel_queue DROP CONSTRAINT IF EXISTS reel_queue_x_status_check;
ALTER TABLE reel_queue ADD CONSTRAINT reel_queue_x_status_check
    CHECK (x_status IS NULL OR x_status IN ('wanted','ready','missing','done','skipped'));
CREATE INDEX IF NOT EXISTS reel_queue_x_status_idx ON reel_queue (x_status) WHERE x_status IS NOT NULL;

-- snímek předkladatele a klubu u zveřejněného videa (#184, hlidac_reels/predkladatele.py): řádek pro tisk
-- a řádek pro každý PN videa; zapisuje se při zveřejnění a příkazem /prepocet, co nejde určit = 'neurceno'
CREATE TABLE IF NOT EXISTS reel_predkladatele (
    id                 bigserial PRIMARY KEY,
    reel_id            bigint NOT NULL,  -- reel_queue.id (bez FK: testy dělají TRUNCATE reel_queue)
    ct                 integer,
    pn                 integer,
    predmet            text NOT NULL CHECK (predmet IN ('tisk','pn')),
    typ_predkladatele  text NOT NULL CHECK (typ_predkladatele IN ('vlada','poslanci','senat','kraj','neurceno')),
    klub               text,
    kluby_vsechny      text[] NOT NULL DEFAULT '{}',
    zdroj              text NOT NULL CHECK (zdroj IN ('publish','backfill')),
    snapshot_at        timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS reel_predkladatele_uniq
    ON reel_predkladatele (reel_id, COALESCE(ct, 0), COALESCE(pn, 0));

-- existence příspěvku na sítích podle poslední kontroly /prepocet (NULL = neověřeno, false = smazaný)
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS fb_exists         boolean;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS ig_exists         boolean;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS threads_exists    boolean;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS exists_checked_at timestamptz;

-- druh dokumentu PN (bezny, stopa, dodatek, oprava, stazeny, bez_textu, nejasny); zapisuje ho až claim() a inbox
ALTER TABLE reel_jobs  ADD COLUMN IF NOT EXISTS druh_dokumentu text;
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS druh_dokumentu text;

-- scénář videa k jednomu PN (Reels v2 F3): vybírá ho claim() na serveru (app/ReelScenario.php); zapisuje ho až claim()
ALTER TABLE reel_jobs  ADD COLUMN IF NOT EXISTS scenar       text;  -- pribeh, predpo, priklad, stopa; NULL = víc PN, celý tisk, bez kandidáta
ALTER TABLE reel_jobs  ADD COLUMN IF NOT EXISTS scenar_duvod text;  -- proč server scénář vybral (řádek pro Telegram)
ALTER TABLE reel_jobs  ADD COLUMN IF NOT EXISTS scenar_tried text;  -- scénáře, kterým chyběla data (fail scenar_data), čárkami
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS scenar_duvod text;  -- kopie reel_jobs.scenar_duvod pro zprávy bota

-- vizuální styl šablony template_pn_v2 (zaklad, podpis; majitel 2026-12-11): vybírá ho claim() na serveru
-- (app/ReelScenario.php) a střídá 50/50 mezi videi šablony v2; reel_queue nese styl hotového videa pro porovnání
ALTER TABLE reel_jobs  ADD COLUMN IF NOT EXISTS styl text;  -- zaklad, podpis; NULL = jiná šablona nebo před zavedením stylů
ALTER TABLE reel_queue ADD COLUMN IF NOT EXISTS styl text;  -- kopie reel_jobs.styl u videa šablony template_pn_v2
