<?php
// Výdej úloh generátoru Reels pro worker na PC (tabulky reel_jobs, reel_queue, reel_state vlastní služba reels/,
// schéma reels/hlidac_reels/schema_reels.sql; PHP je nemigruje). Každá změna stavu je jeden podmíněný UPDATE,
// takže souběžné požadavky workeru nevydají jednu úlohu dvakrát.

declare(strict_types=1);

namespace Hlidac;

final class ReelJobs
{
    /** fresh úloha starší než tento počet dní se nevydá (expired) */
    public const FRESH_MAX_DAYS = 7;
    /** lhůta vydání po claim (lease_until): bez průběhu nebo výsledku se úloha po tolika minutách vrátí do fronty */
    public const CLAIM_TIMEOUT_MIN = 60;
    /** lhůta vydání po každém hlášení průběhu (progress) */
    public const PROGRESS_LEASE_MIN = 15;
    /** propadlé vydání se vrátí do fronty s tímto odkladem (minuty) */
    public const LEASE_RETRY_MIN = 10;
    /** úloha bez rozboru AI se zkusí znovu za tolik minut */
    public const AI_RETRY_MIN = 30;
    /** na rozbor AI úloha čeká nejvýš tolik hodin od založení, pak failed (data) */
    public const AI_MAX_HOURS = 6;
    /** worker hlásí průběh po tolika sekundách (posílá se v odpovědi claim) */
    public const PROGRESS_INTERVAL_S = 120;
    /** po tolika pokusech úloha skončí jako failed */
    public const MAX_ATTEMPTS = 3;
    /** po tolika návratech do fronty kvůli prostředí (fail env/infra) úloha skončí jako failed */
    public const ENV_MAX_RETRIES = 5;
    /** odklad po fail env/infra v sekundách: výchozí, když worker retry_after_s nepošle, a povolený rozsah */
    public const RETRY_DEFAULT_S = 900;
    public const RETRY_MIN_S = 60;
    public const RETRY_MAX_S = 21600;
    /** fáze úlohy na PC, které worker hlásí v progress */
    public const STAGES = ['model', 'kontrola', 'oprava', 'render', 'upload'];
    /**
     * druhy chyb, které posílá worker (data a lease zapisuje jen server); scenar_data = scénáři úlohy s jedním PN
     * chybí data, server vybere další (ReelScenario)
     */
    public const FAIL_KINDS = ['content', 'timeout', 'env', 'infra', 'scenar_data'];
    /** důvody pozastavení workeru v heartbeat */
    public const PAUSE_REASONS = ['limit', 'login', 'mcp', 'nastroje', 'env'];
    /**
     * Strop textu dokumentu stopy (`text_dokumentu`) a textu změn cílového PN (`k_pn.text_zmen`) v claimu (znaky).
     * Model cituje z celého textu přes MCP; generátor citaci za stropem hlásí jako chybu dat
     * (reels/hlidac_reels/generator/validate.py SERVER_TEXT_MAX).
     */
    public const TEXT_MAX = 20000;
    /** pořadí výdeje podle zdroje úlohy, uvnitř podle created_at */
    /** Nejvýš tolik už vydaných videí k tisku dostane generátor v claim (pole published). */
    private const PUBLISHED_LIMIT = 10;
    private const SOURCE_ORDER = "CASE source WHEN 'manual' THEN 0 WHEN 'auto_pick' THEN 1 ELSE 2 END";

    /** @var callable(): int */
    private $now;

    /** Počet INSERTů do reel_events, které databáze odmítla kvůli klíči dedupe (souběh; pro test). */
    public int $dedupeConflicts = 0;

    public function __construct(private Db $db, private array $config, ?callable $now = null)
    {
        $this->now = $now ?? fn(): int => time();
    }

    /**
     * Čas pro uložení a porovnání se sloupci časů. SQLite má časy jako text 'Y-m-d H:i:s' (řadí se správně
     * jako řetězec); PostgreSQL má timestamptz, proto dostane i posun časového pásma, jinak by text vyložil
     * v pásmu spojení (v produkci UTC) a 60 minut by se posunulo o hodinu či dvě.
     */
    public function stamp(int $ts): string
    {
        return date($this->db->driver === 'pgsql' ? 'Y-m-d H:i:sP' : 'Y-m-d H:i:s', $ts);
    }

    /**
     * Vydá další úlohu workeru, nebo null, když ve frontě nic není. Nejdřív uklidí propadlá vydání a prošlé
     * fresh úlohy, pak bere frontu bez odkladu (not_before) v pořadí manual, auto_pick, fresh. Úloha bez rozboru
     * AI počká (wait_reason ai_title), dokud rozbor nedorazí, nejvýš AI_MAX_HOURS od založení.
     * Úloha s jedním PN dostane scénář videa (scenar, scenar_duvod; ReelScenario, viz scenario()); $workerScenarios =
     * scénáře z ReelScenario::OPTIONAL, které worker ohlásil (?scenare=), pribeh a stopa umí každý. Úloha, které
     * po náhradách (fail scenar_data) nezbyl žádný scénář, skončí jako failed (data).
     * Úloha se scénářem šablony v2 (stopa, predpo, priklad) dostane i vizuální styl (styl; ReelScenario::style, viz
     * styleFor()); $workerStyles = styly z ReelScenario::OPTIONAL_STYLES, které worker ohlásil (?styly=).
     */
    public function claim(array $workerScenarios = [], array $workerStyles = []): ?array
    {
        $now = ($this->now)();
        $stampNow = $this->stamp($now);

        // 1. propadlá vydání: lease_until v minulosti, starý worker bez lease_until podle claimed_at + 60 min.
        //    Po řádcích (podmíněný UPDATE s tokenem), aby šlo po každé změně zapsat událost. Podmínka propadnutí
        //    platí i v UPDATE: průběh, který mezi SELECT a UPDATE vydání prodloužil, se nepřepíše.
        $staleCond = "status = 'claimed' AND (lease_until < ? OR (lease_until IS NULL AND claimed_at < ?))";
        $staleParams = [$stampNow, $this->stamp($now - self::CLAIM_TIMEOUT_MIN * 60)];
        $stale = $this->db->all("SELECT id, claim_token, attempts, stage FROM reel_jobs WHERE $staleCond ORDER BY id", $staleParams);
        foreach ($stale as $row) {
            $where = "id = ? AND claim_token = ? AND $staleCond";
            $params = [(int)$row['id'], (string)$row['claim_token'], ...$staleParams];
            $stage = trim((string)($row['stage'] ?? ''));
            if ((int)$row['attempts'] >= self::MAX_ATTEMPTS) {
                // po 3 vydáních failed; poslední fáze z průběhu napoví, kde PC uvázlo
                $error = 'PC nedokončilo úlohu ' . self::MAX_ATTEMPTS . '×' . ($stage !== '' ? " (poslední fáze: $stage)" : '');
                $dead = $this->db->run(
                    "UPDATE reel_jobs SET status = 'failed', error = ?, finished_at = ?, claim_token = NULL, fail_kind = 'lease' WHERE $where",
                    [$error, $stampNow, ...$params]
                );
                if ($dead->rowCount() > 0) {
                    $this->failedEvent((int)$row['id']);
                }
            } else {
                // zpět do fronty s odkladem: PC, které právě spadlo, nedostane úlohu hned znovu
                $next = $now + self::LEASE_RETRY_MIN * 60;
                $back = $this->db->run(
                    "UPDATE reel_jobs SET status = 'queued', claim_token = NULL, claimed_at = NULL, lease_until = NULL, stage = NULL,
                            stage_at = NULL, fail_kind = 'lease', not_before = ?, wait_reason = 'retry' WHERE $where",
                    [$this->stamp($next), ...$params]
                );
                if ($back->rowCount() > 0) {
                    $this->event('lease', (int)$row['id'], [
                        'next_hm' => date('G:i', $next), 'attempts' => (int)$row['attempts'], 'stage' => $stage !== '' ? $stage : null,
                    ]);
                }
            }
        }
        // 2. fresh starší 7 dní se už nevydá; až po kroku 1, aby se nevydala ani prošlá úloha vrácená do fronty
        $expired = $this->db->all(
            "SELECT id FROM reel_jobs WHERE source = 'fresh' AND status = 'queued' AND created_at < ? ORDER BY id",
            [$this->stamp($now - self::FRESH_MAX_DAYS * 86400)]
        );
        foreach ($expired as $row) {
            $gone = $this->db->run(
                "UPDATE reel_jobs SET status = 'expired', finished_at = ? WHERE id = ? AND status = 'queued'",
                [$stampNow, (int)$row['id']]
            );
            if ($gone->rowCount() > 0) {
                $this->event('expired', (int)$row['id'], [], 2, 'expired:' . (int)$row['id']);
            }
        }

        // 3.–4. první úloha ve frontě bez odkladu; při souběhu nebo nepoužitelné úloze se zkusí další
        $queued = $this->db->all(
            "SELECT id, source, ct, format_hint, focus_pn, autopilot, error, scenar, scenar_duvod, scenar_tried, styl FROM reel_jobs
              WHERE status = 'queued' AND (not_before IS NULL OR not_before <= ?) ORDER BY " . self::SOURCE_ORDER . ', created_at, id',
            [$stampNow]
        );
        foreach ($queued as $job) {
            $id = (int)$job['id'];
            $ct = $job['ct'] !== null ? (int)$job['ct'] : null;
            if ($ct === null) {
                if ($job['source'] !== 'auto_pick') {
                    $this->markFailed($id, 'úloha nemá číslo tisku', 'data');
                    continue;
                }
                // souběžný požadavek může stejný nález přiřadit jiné úloze; pak se vybere znovu (ten už je obsazený)
                $assigned = 'conflict';
                for ($try = 0; $try < 3 && $assigned === 'conflict'; $try++) {
                    $ct = $this->pickFinding();
                    $assigned = $ct === null ? 'none' : $this->assignCt($id, $ct);
                }
                if ($assigned === 'none') {
                    $this->markFailed($id, 'není nález bez videa', 'data');
                    continue;
                }
                if ($assigned !== 'ok') {
                    continue; // úlohu mezitím vzal jiný požadavek, nebo se nález nepodařilo přiřadit
                }
            }
            $focus = self::parsePnArray($job['focus_pn'] ?? null);
            // úloha k PN (/pn) čeká na rozbor AI všech zadaných PN, i když karta z titulku tisku existuje:
            // video k PN bez rozboru nemá o čem mluvit (25. 11. vyšlo video „rozbor AI zatím není“)
            if ($focus !== null && $focus !== [] && $this->aiPending($ct, $focus)) {
                $this->deferOrFail($id, $ct, $focus, $now);
                continue;
            }
            $card = $this->cardV2($ct, $focus);
            if ($card === null) {
                $this->deferOrFail($id, $ct, $focus, $now);
                continue;
            }
            // údaje PN se počítají jednou: druh úlohy a scénář se zapíšou do téhož UPDATE a stejné pole jde workeru
            $extra = [];
            $info = $focus !== null ? $this->pnInfo($ct, $focus, $extra) : [];
            $scenario = ['scenar' => null, 'duvod' => null];
            // úloha s jedním PN podle zadání (focus_pn), ne podle počtu řádků údajů (PN se stejným číslem může být
            // v pn dvakrát); údaje bere z prvního řádku
            if ($focus !== null && count($focus) === 1 && $info !== []) {
                $scenario = $this->scenario($id, $ct, $job, $info[0] + ($extra[$info[0]['cislo']] ?? []), $workerScenarios);
                if ($scenario === null) {
                    $tried = implode(', ', ReelScenario::parseList($job['scenar_tried'] ?? null));
                    $last = trim((string)($job['error'] ?? ''));
                    $this->markFailed($id, "žádný další scénář videa k PN (zkoušeno: $tried)" . ($last !== '' ? ": $last" : ''), 'data');
                    continue;
                }
            }
            $style = $this->styleFor($id, $job, $scenario['scenar'], $workerStyles);
            $token = bin2hex(random_bytes(16));
            $claimed = $this->db->run(
                "UPDATE reel_jobs SET status = 'claimed', claim_token = ?, claimed_at = ?, lease_until = ?, attempts = attempts + 1,
                        not_before = NULL, wait_reason = NULL, stage = NULL, stage_at = NULL, druh_dokumentu = ?, scenar = ?, scenar_duvod = ?,
                        styl = ?
                  WHERE id = ? AND status = 'queued'",
                [$token, $stampNow, $this->stamp($now + self::CLAIM_TIMEOUT_MIN * 60), self::jobKind($info), $scenario['scenar'],
                    $scenario['duvod'], $style, $id]
            );
            if ($claimed->rowCount() === 0) {
                continue;
            }
            // pořadí vydání a chyba předchozího pokusu (UPDATE výše error nemění)
            $issued = $this->db->one('SELECT attempts, error FROM reel_jobs WHERE id = ?', [$id]);
            $lastError = $issued !== null && $issued['error'] !== null && $issued['error'] !== '' ? (string)$issued['error'] : null;
            $this->event('claimed', $id, ['attempt' => (int)($issued['attempts'] ?? 0)]);
            return [
                'job_id' => $id,
                'claim_token' => $token,
                'ct' => $ct,
                'source' => (string)$job['source'],
                'format_hint' => $job['format_hint'] !== null && $job['format_hint'] !== '' ? (string)$job['format_hint'] : null,
                'reason_keys' => array_column($card['reasons'], 'key'),
                'has_amendments' => $this->hasAmendments($ct),
                'card_v2' => $card,
                'published' => $this->published($ct),
                // video jen o těchto PN (/pn); null = celý tisk. Starší worker pole ignoruje.
                'focus_pn' => $focus,
                'focus_pn_info' => $info,
                // úloha autopilota (/pn): worker dělá jen 2 varianty (v2 a v3 pn). Starší worker pole ignoruje.
                'autopilot' => self::isTrue($job['autopilot'] ?? false),
                // protokol F3: kolikáté vydání, chyba minulého pokusu, lhůta vydání a interval hlášení průběhu.
                // Starší worker pole ignoruje.
                'attempt' => (int)($issued['attempts'] ?? 0),
                'last_error' => $lastError,
                'lease_s' => self::CLAIM_TIMEOUT_MIN * 60,
                'progress_s' => self::PROGRESS_INTERVAL_S,
                // scénář videa k jednomu PN (pribeh, predpo, priklad, stopa) a proč ho server vybral; null = víc PN,
                // celý tisk nebo druh bez videa. Starší worker pole ignoruje.
                'scenar' => $scenario['scenar'],
                'scenar_duvod' => $scenario['duvod'],
                // vizuální styl šablony v2 (zaklad, podpis); null = scénář jiné šablony nebo bez scénáře.
                // Starší worker pole ignoruje a kreslí zaklad (podpis dostane jen worker, který ho ohlásil).
                'styl' => $style,
            ];
        }
        return null;
    }

    /**
     * Scénář úlohy s jedním PN ($pn = položka focus_pn_info s chars a zavaznost). Vybraný scénář se drží: claim po
     * propadlém vydání nebo po fail env/infra vrátí uložený scenar i scenar_duvod (jiný scénář by změnil otisk vstupu
     * generátoru a zahodil rozdělanou práci). Nový výběr (ReelScenario::choose) při prvním vydání, po fail scenar_data
     * (scenar je NULL, zkoušené v scenar_tried), když uložený scénář tento worker neumí a když už není kandidátem
     * podle aktuálního druhu a dat PN (druh se při claimu přepočítá, např. pn-kind.php --save mezitím změní druh na
     * stopa, nebo se skryje vysvětlení v praxi, na kterém stojí predpo a priklad); otisk vstupu generátoru pak stejně
     * nesedí. Ruční přepsání = format_hint.
     * Null = po náhradách nezbyl žádný kandidát (úloha selže); bez kandidáta od začátku scenar i duvod null.
     *
     * @return array{scenar: ?string, duvod: ?string}|null
     */
    private function scenario(int $id, int $ct, array $job, array $pn, array $workerScenarios): ?array
    {
        $tried = ReelScenario::parseList($job['scenar_tried'] ?? null);
        $stored = trim((string)($job['scenar'] ?? ''));
        if ($stored !== '' && !in_array($stored, $tried, true) && in_array($stored, ReelScenario::allowed($workerScenarios), true)
            && in_array($stored, ReelScenario::candidates($pn), true)) {
            $reason = trim((string)($job['scenar_duvod'] ?? ''));
            return ['scenar' => $stored, 'duvod' => $reason !== '' ? $reason : null];
        }
        [$lastOverall, $lastForCt, $lastNew] = $this->scenarioHistory($id, $ct);
        $hint = $job['format_hint'] !== null ? (string)$job['format_hint'] : null;
        $choice = ReelScenario::choose($pn, $lastOverall, $lastForCt, $tried, $hint, $workerScenarios, $lastNew);
        return $choice['scenar'] === null && $tried !== [] ? null : $choice;
    }

    /**
     * Historie scénářů pro střídání: [poslední scénář celkem, poslední 2 scénáře u tisku $ct, poslední nový scénář
     * z ReelScenario::NEW_SCENARIOS pro mix] z úloh s jedním PN
     * (scénář má jen ta) ve stavu claimed nebo done, bez úlohy $id, nejnovější podle založení. Bez rozboru focus_pn
     * (v PostgreSQL integer[], v SQLite text), proto přenositelně.
     *
     * @return array{0: ?string, 1: list<string>, 2: ?string}
     */
    private function scenarioHistory(int $id, int $ct): array
    {
        $rows = $this->db->all(
            "SELECT scenar, ct FROM reel_jobs WHERE scenar IS NOT NULL AND status IN ('claimed','done') AND id <> ?
              ORDER BY created_at DESC, id DESC LIMIT 20",
            [$id]
        );
        $last = $rows !== [] ? (string)$rows[0]['scenar'] : null;
        $forCt = [];
        $lastNew = null;
        foreach ($rows as $r) {
            if ($lastNew === null && in_array((string)$r['scenar'], ReelScenario::NEW_SCENARIOS, true)) {
                $lastNew = (string)$r['scenar'];
            }
            if ($r['ct'] !== null && (int)$r['ct'] === $ct && count($forCt) < 2) {
                $forCt[] = (string)$r['scenar'];
            }
        }
        return [$last, $forCt, $lastNew];
    }

    /**
     * Styl videa úlohy se scénářem $scenario (ReelScenario::style). Uložený styl se drží jako scénář (claim po
     * propadlém vydání nebo po fail env/infra), dokud scénář patří šabloně v2 a tento worker styl umí (zaklad umí
     * každý); jinak nový výběr podle stylu posledního videa šablony v2.
     */
    private function styleFor(int $id, array $job, ?string $scenario, array $workerStyles): ?string
    {
        if (!in_array($scenario, ReelScenario::V2_SCENARIOS, true)) {
            return null;
        }
        $stored = trim((string)($job['styl'] ?? ''));
        if (in_array($stored, ReelScenario::STYLES, true)
            && ($stored === ReelScenario::DEFAULT_STYLE || in_array($stored, $workerStyles, true))) {
            return $stored;
        }
        return ReelScenario::style($scenario, $this->lastStyle($id), $workerStyles);
    }

    /**
     * Styl posledního videa šablony v2 (úloha se scénářem z ReelScenario::V2_SCENARIOS ve stavu claimed nebo done,
     * bez úlohy $id, nejnovější podle založení); null = žádné nebo úloha z doby před styly.
     */
    private function lastStyle(int $id): ?string
    {
        $marks = implode(', ', array_fill(0, count(ReelScenario::V2_SCENARIOS), '?'));
        $row = $this->db->one(
            "SELECT styl FROM reel_jobs WHERE scenar IN ($marks) AND status IN ('claimed','done') AND id <> ?
              ORDER BY created_at DESC, id DESC LIMIT 1",
            [...ReelScenario::V2_SCENARIOS, $id]
        );
        $style = $row !== null ? trim((string)($row['styl'] ?? '')) : '';
        return $style !== '' ? $style : null;
    }

    /** Logická hodnota z DB: PostgreSQL vrací bool, SQLite a MySQL 0/1 (i jako text), PostgreSQL jako text 't'. */
    private static function isTrue(mixed $value): bool
    {
        return in_array($value, [true, 1, '1', 't', 'true'], true);
    }

    /**
     * Sloupec focus_pn: PostgreSQL integer[] přijde z PDO jako text '{2376,2377}' (v testech nad SQLite stejný
     * text). Vrací seřazená čísla, nebo null (NULL, prázdné nebo neplatné pole = celý tisk).
     */
    public static function parsePnArray(mixed $value): ?array
    {
        if (!is_string($value) || !preg_match('~^\{\s*(\d+(?:\s*,\s*\d+)*)\s*\}$~', trim($value), $m)) {
            return null;
        }
        $nums = array_values(array_unique(array_map('intval', explode(',', $m[1]))));
        sort($nums);
        return $nums;
    }

    /**
     * Druh dokumentu úlohy z údajů jejích PN (focus_pn_info): jeden PN = jeho druh; víc PN = první druh různý od
     * „bezny“ podle pořadí PnKind::KINDS, jinak „bezny"; bez PN (celý tisk) null.
     */
    public static function jobKind(array $info): ?string
    {
        if ($info === []) {
            return null;
        }
        $kinds = array_map(fn(array $r): string => (string)($r['druh_dokumentu'] ?? ''), $info);
        if (count($kinds) === 1) {
            return $kinds[0] !== '' ? $kinds[0] : null;
        }
        foreach (PnKind::KINDS as $kind) {
            if ($kind !== 'bezny' && in_array($kind, $kinds, true)) {
                return $kind;
            }
        }
        return 'bezny';
    }

    /**
     * Údaje vybraných PN tisku pro zadání generátoru: číslo, autor, čas podání, titulek rozboru AI, odkaz na psp.cz,
     * id osoby autora, klub autora ke dni podání (pn.klub z Importeru v podobě Clubs::label; bez údaje null, nic
     * se neodhaduje), den, ke kterému klub platí, zda je stažený text PN, počet spolupodepsaných z hlavičky textu
     * (`spolu`, Proposers::pnCosigners; null = nejde určit) a výsledek ve 3. čtení (`vysledek`,
     * PnOutcome; null = výsledek zatím není), druh dokumentu (`druh_dokumentu`: uložený druh z pn_text po pojistce
     * PnKind::verify; PN bez textu = bez_textu, text bez uloženého druhu = nejasny) a signály, ze kterých druh vyšel
     * (`druh_signaly`, uložený JSON; null = neuloženy), vysvětlení v praxi (`v_praxi`: pole z pn_text.praxe_json, která
     * potřebují scénáře videa, jen když se vysvětlení zobrazuje; jinak null) a signály pravidel z textu PN (`priznaky`:
     * pn_text.signals, prázdné nebo neplatné = objekt {}; `other_laws` jen zákony počítané ve skóre, viz ruleSignals).
     * Tvar drží tests/contract/focus-pn-info.json (čte ho i test
     * generátoru v Pythonu). Starší worker nová pole ignoruje; nový worker podle klíče `vysledek` pozná server, který
     * přijme šablonu template_pn_v1. Do $extra zapíše podle čísla PN údaje pro výběr scénáře, které worker nedostává:
     * chars (délka normativní části, pn_text.chars) a zavaznost (rozbor AI, null = bez rozboru).
     */
    private function pnInfo(int $ct, array $pns, array &$extra = []): array
    {
        $outcomes = $this->pnOutcomes($ct, $pns);
        $repo = new Repo($this->db);
        $obdobi = $repo->obdobi();
        // zákony měněné samotným návrhem: jeden dotaz na tisk, ne na PN (příznak other_laws jako ve skóre, #250)
        $billLaws = $repo->billLaws($ct);
        $marks = implode(', ', array_fill(0, count($pns), '?'));
        $rows = $this->db->all(
            "SELECT p.cislo, p.osoba, p.cas, p.id_osoba, p.klub, x.ai_json, SUBSTR(x.text, 1, 1000) AS hlavicka,
                    x.druh_dokumentu, x.druh_signaly, x.laws, x.praxe_json, x.praxe_zobrazit, x.signals, x.chars,
                    CASE WHEN x.text IS NOT NULL AND x.text <> '' THEN 1 ELSE 0 END AS has_text
               FROM pn p LEFT JOIN pn_text x ON x.id_dokument = p.id_dokument
              WHERE p.ct = ? AND p.cislo IN ($marks) ORDER BY p.cislo",
            [$ct, ...$pns]
        );
        $extra = [];
        return array_map(function (array $r) use ($obdobi, $outcomes, $ct, $billLaws, &$extra): array {
            $ai = json_decode((string)($r['ai_json'] ?? ''), true);
            $title = is_array($ai) ? trim((string)($ai['titulek'] ?? '')) : '';
            $cas = $r['cas'] !== null ? (string)$r['cas'] : null;
            $club = Clubs::label($r['klub'] !== null ? (string)$r['klub'] : null);
            $signals = json_decode((string)($r['druh_signaly'] ?? ''), true);
            $signals = is_array($signals) ? $signals : null;
            // vysvětlení v praxi jen zobrazované (praxe_zobrazit, stejně jako web a MCP)
            $praxe = self::isTrue($r['praxe_zobrazit'] ?? false) ? json_decode((string)($r['praxe_json'] ?? ''), true) : null;
            $praxe = is_array($praxe) ? $praxe : null;
            $zavaznost = is_array($ai) && isset($ai['zavaznost']) && is_numeric($ai['zavaznost']) ? (int)$ai['zavaznost'] : null;
            if ((int)$r['has_text'] !== 1) {
                $kind = 'bez_textu';
            } elseif ($r['druh_dokumentu'] === null || (string)$r['druh_dokumentu'] === '') {
                $kind = 'nejasny';
            } else {
                $kind = PnKind::verify((string)$r['druh_dokumentu'], $praxe, explode(',', (string)($r['laws'] ?? '')), $zavaznost,
                    $signals ?? []);
            }
            $extra[(int)$r['cislo']] = ['chars' => (int)($r['chars'] ?? 0), 'zavaznost' => $zavaznost];
            // stopa a dodatek: údaje o PN, ke kterému se vztahují, a text dokumentu pro kontrolu citací v generátoru
            $targetPn = null;
            $documentText = null;
            if (in_array($kind, ['stopa', 'dodatek'], true)) {
                $refs = is_array($signals['odkaz_pn'] ?? null) ? array_values($signals['odkaz_pn']) : [];
                $targetPn = $refs !== [] ? $this->targetPn($ct, (int)$refs[0], $obdobi) : null;
                $documentText = (string)$this->db->value('SELECT SUBSTR(text, 1, ' . self::TEXT_MAX . ') FROM pn_text WHERE id_dokument = (SELECT id_dokument FROM pn WHERE ct = ? AND cislo = ?)',
                    [$ct, (int)$r['cislo']]);
            }
            $item = [
                'cislo' => (int)$r['cislo'],
                'osoba' => $r['osoba'] !== null ? (string)$r['osoba'] : null,
                'cas' => $cas,
                'titulek' => $title !== '' ? $title : null,
                'url_psp' => View::pspSdUrl((int)$r['cislo'], $obdobi),
                'id_osoba' => $r['id_osoba'] !== null ? (int)$r['id_osoba'] : null,
                'klub' => $club !== '' ? $club : null,
                'klub_ke_dni' => $club !== '' && $cas !== null ? substr($cas, 0, 10) : null,
                'has_text' => (int)$r['has_text'] === 1,
                // spolupodepsaní z hlavičky textu PN (bez autora); null = nejde určit (video: „podle evidence psp.cz“)
                'spolu' => Proposers::pnCosigners($r['hlavicka'] !== null ? (string)$r['hlavicka'] : null,
                    $r['osoba'] !== null ? (string)$r['osoba'] : null),
                'druh_dokumentu' => $kind,
                'druh_signaly' => $signals,
                'k_pn' => $targetPn,
                'vysledek' => $outcomes[(int)$r['cislo']] ?? null,
                'v_praxi' => $praxe !== null ? self::practiceForVideo($praxe) : null,
                'priznaky' => self::ruleSignals($r['signals'] ?? null, is_array($ai) ? $ai : [], $billLaws),
            ];
            if ($documentText !== null) {
                $item['text_dokumentu'] = $documentText;
            }
            return $item;
        }, $rows);
    }

    /**
     * Pole vysvětlení v praxi (PnPractice::sanitize), ze kterých stojí scénáře predpo a priklad: texty (chybějící
     * nebo prázdný = null) a seznamy koho_se_tyka a citace (jen neprázdné texty, jinak []).
     */
    private static function practiceForVideo(array $praxe): array
    {
        $out = [];
        foreach (['typ', 'co_se_meni', 'pred', 'pred_zdroj', 'po', 'v_praxi', 'priklad'] as $key) {
            $value = $praxe[$key] ?? null;
            $out[$key] = is_string($value) && trim($value) !== '' ? $value : null;
        }
        foreach (['koho_se_tyka', 'citace'] as $key) {
            $list = is_array($praxe[$key] ?? null) ? $praxe[$key] : [];
            $out[$key] = array_values(array_filter($list, fn($v): bool => is_string($v) && trim($v) !== ''));
        }
        return $out;
    }

    /**
     * Signály pravidel z textu PN (pn_text.signals, PnText::analyze: other_laws, large, new_sections, retro, …) jako
     * objekt JSON: neprázdný slovník jako pole, prázdný nebo neplatný jako stdClass, aby worker dostal {} a ne [].
     * other_laws nese jen zákony, které jako přílepek počítá skóre (Scorer::pnOtherLaws: bez zákonů měněných samotným
     * návrhem, nic při souvislosti potvrzené rozborem AI); když žádný nezbyde, klíč chybí. Výběr scénáře
     * (ReelScenario::isProcedural) i generátor (řádek zadání, znak predpo) tak přílepek netvrdí tam, kde ho
     * skóre nepočítá (#250). Pomocný příznak no_title_laws (návrh nového zákona, #255) worker nedostane.
     * $aiJson = dekódovaný rozbor AI téhož PN, $billLaws = Repo::billLaws tisku (null = zákony návrhu nejsou známé).
     */
    private static function ruleSignals(mixed $json, array $aiJson = [], ?array $billLaws = null): array|\stdClass
    {
        $signals = json_decode((string)($json ?? ''), true);
        if (!is_array($signals) || $signals === [] || array_is_list($signals)) {
            return new \stdClass();
        }
        $other = Scorer::pnOtherLaws($signals, $aiJson, $billLaws);
        unset($signals['other_laws'], $signals['no_title_laws']);
        if ($other !== []) {
            $signals['other_laws'] = $other;
        }
        return $signals !== [] ? $signals : new \stdClass();
    }

    /**
     * PN, ke kterému se vztahuje stopa nebo dodatek (k_pn ve focus_pn_info): číslo, stav výsledku ve 3. čtení z pn_vysledek
     * (stavy PnOutcome::STATES; bez výsledku null) s českým textem (`stav_text` = popis stavu z PnOutcome::STATES malým
     * písmenem, jak ho ukazuje web; neznámý stav null), odkaz na psp.cz, zda je stažený text a `text_zmen` = normativní
     * část textu (PnText::normativePart, bez odůvodnění) nejvýš TEXT_MAX znaků (bez textu null). Generátor podle něj
     * ověřuje doslovnost citace.
     */
    private function targetPn(int $ct, int $cislo, int $obdobi): array
    {
        $stav = $this->db->value('SELECT stav FROM pn_vysledek WHERE ct = ? AND cislo = ?', [$ct, $cislo]);
        $stav = $stav !== null && $stav !== false && (string)$stav !== '' ? (string)$stav : null;
        $text = $this->db->value('SELECT x.text FROM pn p JOIN pn_text x ON x.id_dokument = p.id_dokument WHERE p.ct = ? AND p.cislo = ?', [$ct, $cislo]);
        $text = is_string($text) && trim($text) !== '' ? $text : null;
        $label = PnOutcome::STATES[$stav ?? ''] ?? null;
        return [
            'cislo' => $cislo,
            'stav' => $stav,
            'stav_text' => $label !== null ? mb_strtolower(mb_substr($label, 0, 1)) . mb_substr($label, 1) : null,
            'url_psp' => View::pspSdUrl($cislo, $obdobi),
            'has_text' => $text !== null,
            'text_zmen' => $text !== null ? mb_substr(PnText::normativePart($text), 0, self::TEXT_MAX) : null,
        ];
    }

    /**
     * Výsledky vybraných PN ve 3. čtení (tabulka pn_vysledek z PnOutcome) s hlasováními: číslo PN => {stav, pismena,
     * stanovisko, hlasovani: [{cislo, schuze, datum (den), vysledek prijato|zamitnuto, pro, proti, zdrzel, nehlasoval,
     * pismeno, varianta, url_psp, kluby: [{klub (Clubs::label), pro, proti, zdrzel}]}]}. Hlasování, které tabulka
     * hlasovani nemá, se vynechá (bez počtů by video verdikt neukázalo).
     */
    private function pnOutcomes(int $ct, array $pns): array
    {
        $marks = implode(', ', array_fill(0, count($pns), '?'));
        $rows = $this->db->all("SELECT cislo, pismena, stav, hlasovani, stanovisko FROM pn_vysledek WHERE ct = ? AND cislo IN ($marks)",
            [$ct, ...$pns]);
        $refs = [];
        foreach ($rows as $i => $r) {
            $list = json_decode((string)($r['hlasovani'] ?? ''), true);
            $rows[$i]['hlasovani'] = is_array($list) ? array_values(array_filter($list, fn($v) => is_array($v) && isset($v['id']))) : [];
            foreach ($rows[$i]['hlasovani'] as $v) {
                $refs[(int)$v['id']] = true;
            }
        }
        $votes = [];
        $clubs = [];
        if ($refs !== []) {
            $ids = array_keys($refs);
            $in = implode(', ', array_fill(0, count($ids), '?'));
            foreach ($this->db->all("SELECT id_hlasovani, schuze, cislo, datum, pro, proti, zdrzel, nehlasoval, vysledek FROM hlasovani WHERE id_hlasovani IN ($in)", $ids) as $v) {
                $votes[(int)$v['id_hlasovani']] = $v;
            }
            foreach ($this->db->all("SELECT id_hlasovani, klub, pro, proti, zdrzel FROM hlasovani_kluby WHERE id_hlasovani IN ($in) ORDER BY klub", $ids) as $c) {
                $clubs[(int)$c['id_hlasovani']][] = ['klub' => Clubs::label((string)$c['klub']), 'pro' => (int)$c['pro'],
                    'proti' => (int)$c['proti'], 'zdrzel' => (int)$c['zdrzel']];
            }
        }
        $out = [];
        foreach ($rows as $r) {
            $list = [];
            foreach ($r['hlasovani'] as $ref) {
                $v = $votes[(int)$ref['id']] ?? null;
                if ($v === null) {
                    continue;
                }
                $list[] = [
                    'cislo' => (int)$v['cislo'],
                    'schuze' => $v['schuze'] !== null ? (int)$v['schuze'] : null,
                    'datum' => $v['datum'] !== null ? substr((string)$v['datum'], 0, 10) : null,
                    'vysledek' => (string)$v['vysledek'] === 'A' ? 'prijato' : 'zamitnuto',
                    'pro' => (int)$v['pro'],
                    'proti' => (int)$v['proti'],
                    'zdrzel' => (int)$v['zdrzel'],
                    'nehlasoval' => (int)$v['nehlasoval'],
                    'pismeno' => isset($ref['pismeno']) ? (string)$ref['pismeno'] : null,
                    'varianta' => !empty($ref['varianta']) ? (int)$ref['varianta'] : null,
                    'url_psp' => 'https://www.psp.cz/sqw/hlasy.sqw?g=' . (int)$v['id_hlasovani'],
                    'kluby' => $clubs[(int)$v['id_hlasovani']] ?? [],
                ];
            }
            $out[(int)$r['cislo']] = [
                'stav' => (string)$r['stav'],
                'pismena' => $r['pismena'] !== null && $r['pismena'] !== '' ? (string)$r['pismena'] : null,
                'stanovisko' => $r['stanovisko'] !== null && $r['stanovisko'] !== '' ? (string)$r['stanovisko'] : null,
                'hlasovani' => $list,
            ];
        }
        return $out;
    }

    /** Platí token pro vydanou úlohu? (po vrácení do fronty nebo novém výdeji starý token neplatí) */
    public function checkClaim(int $jobId, string $token): bool
    {
        $row = $this->db->one('SELECT status, claim_token FROM reel_jobs WHERE id = ?', [$jobId]);
        return $row !== null && $row['status'] === 'claimed' && $token !== ''
            && hash_equals((string)$row['claim_token'], $token);
    }

    /**
     * Úloha hotová: sada variant má set_id = id úlohy. False, když token neplatí. $note = poznámka do sloupce
     * error (např. které varianty nevznikly); úloha je přesto done. $detail = výsledek po variantách
     * ({"variants": [n…], "skipped": [{n, format, errors}]}) do sloupce detail jako JSON.
     */
    public function finish(int $jobId, string $token, ?string $note = null, ?array $detail = null): bool
    {
        if (!$this->checkClaim($jobId, $token)) {
            return false;
        }
        $note = $note !== null && $note !== '' ? mb_substr($note, 0, 2000) : null;
        $json = $detail !== null ? json_encode($detail, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES) : false;
        $done = $this->db->run(
            "UPDATE reel_jobs SET status = 'done', finished_at = ?, set_id = id, error = ?, detail = ?
              WHERE id = ? AND status = 'claimed' AND claim_token = ?",
            [$this->stamp(($this->now)()), $note, $json === false ? null : $json, $jobId, $token]
        );
        if ($done->rowCount() === 0) {
            return false;
        }
        $this->event('done', $jobId, [
            'variants' => count((array)($detail['variants'] ?? [])),
            'skipped' => array_values((array)($detail['skipped'] ?? [])),
        ]);
        return true;
    }

    /**
     * Worker hlásí chybu. Vrací nový stav ('queued' nebo 'failed'), nebo 'conflict', když token neplatí (úloha
     * mezitím propadla, vrátila se, skončila nebo ji uživatel zrušil) – nic se nemění. Podle druhu ($kind):
     * - content, timeout: failed hned (rozpočet oprav už vyčerpalo PC);
     * - env, infra: pokus se vrací (attempts − 1, env_retries + 1), úloha čeká retry_after_s (výchozí 900 s,
     *   rozsah 60–21600 s); wait_reason limit (env s důvodem limit), env, nebo retry (infra). Po ENV_MAX_RETRIES
     *   návratech failed;
     * - scenar_data (scénáři chybí data): scénář jde do scenar_tried, scenar a scenar_duvod se vynulují a úloha se vrátí
     *   do fronty bez odkladu; pokus nespotřebuje (attempts − 1, env_retries beze změny), další claim vybere jiný scénář.
     *   Neprošel-li scénář bez náhrady (ReelScenario::NO_REPLACEMENT: pribeh = záloha, stopa = jediný kandidát druhu
     *   stopa), nebo by šlo o víc než ReelScenario::MAX_REPLACEMENTS náhrad, failed (data) hned. Úloha
     *   bez scénáře (víc PN, celý tisk) jako content;
     * - bez druhu nebo neznámý (starší worker): do 3 pokusů zpět do fronty bez odkladu, potom failed; fail_kind content.
     */
    public function fail(int $jobId, string $token, string $error, ?string $kind = null, ?int $retryAfterS = null, ?string $reason = null): string
    {
        if (!$this->checkClaim($jobId, $token)) {
            return 'conflict';
        }
        $now = ($this->now)();
        $error = mb_substr($error, 0, 2000);
        $kind = in_array($kind, self::FAIL_KINDS, true) ? $kind : null;
        $where = "id = ? AND status = 'claimed' AND claim_token = ?";
        $row = $this->db->one('SELECT attempts, env_retries, scenar, scenar_tried FROM reel_jobs WHERE id = ?', [$jobId]);
        if ($row === null) {
            return 'conflict';
        }

        if ($kind === 'scenar_data') {
            $scenario = trim((string)($row['scenar'] ?? ''));
            if ($scenario === '') {
                $kind = 'content';
            } else {
                $tried = ReelScenario::parseList($row['scenar_tried'] ?? null);
                if (!in_array($scenario, $tried, true)) {
                    $tried[] = $scenario;
                }
                // pribeh a stopa náhradu nemají: konec hned, bez kola ve frontě, které by selhalo až při claimu
                if (in_array($scenario, ReelScenario::NO_REPLACEMENT, true) || count($tried) > ReelScenario::MAX_REPLACEMENTS) {
                    $stmt = $this->db->run(
                        "UPDATE reel_jobs SET status = 'failed', error = ?, finished_at = ?, claim_token = NULL, fail_kind = 'data', scenar_tried = ?
                          WHERE $where",
                        ["$error (zkoušené scénáře: " . implode(', ', $tried) . ')', $this->stamp($now), implode(',', $tried), $jobId, $token]
                    );
                    return $this->failedResult($stmt, $jobId);
                }
                // náhrada scénáře pokus nespotřebuje; další claim vybere prvního kandidáta mimo scenar_tried
                $stmt = $this->db->run(
                    "UPDATE reel_jobs SET status = 'queued', error = ?, fail_kind = 'scenar_data', claim_token = NULL, claimed_at = NULL,
                            lease_until = NULL, stage = NULL, stage_at = NULL, not_before = NULL, wait_reason = NULL,
                            attempts = CASE WHEN attempts > 0 THEN attempts - 1 ELSE 0 END,
                            scenar = NULL, scenar_duvod = NULL, scenar_tried = ?
                      WHERE $where",
                    [$error, implode(',', $tried), $jobId, $token]
                );
                return $this->requeuedResult($stmt, $jobId, 'scenar_data', $error, null, (int)$row['env_retries']);
            }
        }

        if ($kind === 'env' || $kind === 'infra') {
            if ((int)$row['env_retries'] >= self::ENV_MAX_RETRIES) {
                $stmt = $this->db->run(
                    "UPDATE reel_jobs SET status = 'failed', error = ?, finished_at = ?, claim_token = NULL, fail_kind = ? WHERE $where",
                    ['Zadání se ' . self::ENV_MAX_RETRIES . "× vrátilo kvůli prostředí (poslední: $error)", $this->stamp($now), $kind, $jobId, $token]
                );
                return $this->failedResult($stmt, $jobId);
            }
            // chyba prostředí pokus nespotřebuje; úloha počká, ať se PC (limit, přihlášení, síť) vzpamatuje
            $delay = max(self::RETRY_MIN_S, min(self::RETRY_MAX_S, $retryAfterS ?? self::RETRY_DEFAULT_S));
            $wait = $kind === 'infra' ? 'retry' : ($reason === 'limit' ? 'limit' : 'env');
            $stmt = $this->db->run(
                "UPDATE reel_jobs SET status = 'queued', error = ?, fail_kind = ?, claim_token = NULL, claimed_at = NULL,
                        lease_until = NULL, stage = NULL, stage_at = NULL, not_before = ?, wait_reason = ?,
                        attempts = CASE WHEN attempts > 0 THEN attempts - 1 ELSE 0 END, env_retries = env_retries + 1
                  WHERE $where",
                [$error, $kind, $this->stamp($now + $delay), $wait, $jobId, $token]
            );
            return $this->requeuedResult($stmt, $jobId, $kind, $error, $now + $delay, (int)$row['env_retries'] + 1);
        }

        // content a timeout jsou konečné; bez druhu (starší worker) do MAX_ATTEMPTS pokusů zpět do fronty bez odkladu
        if ($kind !== null || (int)$row['attempts'] >= self::MAX_ATTEMPTS) {
            $stmt = $this->db->run(
                "UPDATE reel_jobs SET status = 'failed', error = ?, finished_at = ?, claim_token = NULL, fail_kind = ? WHERE $where",
                [$error, $this->stamp($now), $kind ?? 'content', $jobId, $token]
            );
            return $this->failedResult($stmt, $jobId);
        }
        $stmt = $this->db->run(
            "UPDATE reel_jobs SET status = 'queued', error = ?, fail_kind = 'content', claim_token = NULL, claimed_at = NULL,
                    lease_until = NULL, stage = NULL, stage_at = NULL
              WHERE $where",
            [$error, $jobId, $token]
        );
        // bez odkladu: událost čas dalšího pokusu nenese (úloha se vydá, jakmile si ji PC vezme)
        return $this->requeuedResult($stmt, $jobId, 'content', $error, null, (int)$row['env_retries']);
    }

    /**
     * Worker se ozval (bot podle toho hlásí, že PC je dlouho offline): reel_state.worker_seen_at. Se stavem
     * ($state = {state: running|paused, reason?, detail?, until?}) navíc reel_state.worker_state jako JSON
     * {"state", "reason" (z PAUSE_REASONS, jinak null), "detail" (nejvýš 200 znaků), "until" (ISO 8601), "at"}.
     * Neplatný stav se nezapíše; bez $state (starší worker) zůstane worker_state, jak byl. Při změně stavu proti
     * uloženému událost (urgency 1): worker_paused (z running i bez uloženého stavu), worker_resumed (paused → running).
     * Opakovaný paused s novým until (každá sonda workeru) událost nepřidá.
     */
    public function heartbeat(?array $state = null): void
    {
        $now = ($this->now)();
        $this->putState('worker_seen_at', date('c', $now));
        if ($state === null || !in_array($state['state'] ?? null, ['running', 'paused'], true)) {
            return;
        }
        $reason = $state['reason'] ?? null;
        $detail = is_string($state['detail'] ?? null) ? trim($state['detail']) : '';
        $until = is_string($state['until'] ?? null) && trim($state['until']) !== '' ? strtotime(trim($state['until'])) : false;
        $stored = [
            'state' => $state['state'],
            'reason' => in_array($reason, self::PAUSE_REASONS, true) ? $reason : null,
            'detail' => $detail !== '' ? mb_substr($detail, 0, 200) : null,
            'until' => $until !== false ? date('c', $until) : null,
            'at' => date('c', $now),
        ];
        $value = json_encode($stored, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE);
        if ($value === false) {
            return;
        }
        $before = $this->workerState();
        $this->putState('worker_state', $value);
        if ($stored['state'] === 'paused' && $before !== 'paused') {
            $this->event('worker_paused', null, [
                'reason' => $stored['reason'], 'detail' => $stored['detail'], 'until_hm' => $until !== false ? date('G:i', $until) : null,
            ], 1);
        } elseif ($stored['state'] === 'running' && $before === 'paused') {
            $this->event('worker_resumed', null, [], 1);
        }
    }

    /**
     * Karta pro šablonu v2 (stejný tvar jako data/reels-ukazky/cards-export.php) nebo null, když tisk nemá
     * titulek z rozboru AI. U úlohy k vybraným PN ($focusPn) se titulek tisku bez nálezu (Repo::headline bere jen
     * závažnost ≥ 4 s citací) nahradí rozborem prvního zadaného PN s titulkem, bez ohledu na závažnost. Volitelně typ_navrhu, predlozeno, deadline (zkrácená lhůta pro výbory)
     * a pn (počet PN, autorů a podaných v den konce podrobné rozpravy), predkladatel (proposerCard) a pn_autor
     * (autor PN, ze kterého je titulek, s klubem ke dni podání; headlineAuthor). timeline se nevyplňuje: popisy kroků
     * v ruční sérii jsou redakční, z tabulky kroky by šly do videa surové názvy stavů.
     */
    public function cardV2(int $ct, ?array $focusPn = null): ?array
    {
        $t = $this->db->one('SELECT * FROM tisky WHERE ct = ?', [$ct]);
        if ($t === null) {
            return null;
        }
        $h = (new Repo($this->db))->headline($ct);
        if ($h === null && $focusPn !== null) {
            $h = $this->pnHeadline($ct, $focusPn);
        }
        if ($h === null) {
            return null;
        }
        $reasons = array_map(
            fn(array $r): array => ['key' => (string)($r['key'] ?? ''), 'label' => (string)($r['label'] ?? ''), 'points' => (int)($r['points'] ?? 0)],
            array_values(array_filter((array)(json_decode((string)$t['reasons'], true) ?: []), 'is_array'))
        );
        // podle bodů sestupně (usort je stabilní, stejné body drží pořadí ze skóre)
        usort($reasons, fn(array $a, array $b): int => $b['points'] <=> $a['points']);

        $card = [
            'ct' => $ct,
            'nazev' => $t['nazev'],
            'faze' => $t['faze'],
            'score' => (int)$t['score'],
            'title' => $h['title'],
            'perex' => $h['perex'],
            'quote' => $h['quote'],
            'quote_source' => $h['source'],
            'verified' => $h['verified'],
            'reasons' => $reasons,
            'url' => rtrim((string)($this->config['site_url'] ?? ''), '/') . '/' . Url::path('tisk', ['ct' => $ct]),
            'data_date' => date('Y-m-d', ($this->now)()),
        ];
        if (($t['typ_navrhu'] ?? '') !== '') {
            $card['typ_navrhu'] = (string)$t['typ_navrhu'];
        }
        if (($t['predlozeno'] ?? '') !== '' && $t['predlozeno'] !== null) {
            $card['predlozeno'] = substr((string)$t['predlozeno'], 0, 10);
        }
        // kdo návrh předkládá (scéna „Kdo to přináší“) a autor PN, ze kterého je titulek; jen z dat, ne od modelu
        $who = self::proposerCard($t);
        if ($who !== null) {
            $card['predkladatel'] = $who;
        }
        $authors = $this->headlineAuthor($ct, (string)$h['source']);
        if ($authors !== []) {
            $card['pn_autor'] = $authors;
        }
        $lhuta = isset($t['lhuta']) ? (int)$t['lhuta'] : null;
        if (Analyzer::committeeCut($lhuta)) {
            $card['deadline'] = ['label' => 'Lhůta pro výbory', 'normal' => Analyzer::LHUTA_VYBORY, 'actual' => $lhuta, 'unit' => 'dní'];
        }
        $pn = $this->db->one('SELECT COUNT(*) AS n, COUNT(DISTINCT osoba) AS authors FROM pn WHERE ct = ?', [$ct]);
        if ($pn !== null && (int)$pn['n'] > 0) {
            $card['pn'] = ['count' => (int)$pn['n'], 'authors' => (int)$pn['authors']];
            // počet pozdních PN z důvodu skóre late_pn („N z M pozměňovacích návrhů podáno v den konce…“)
            foreach ($reasons as $r) {
                if ($r['key'] === 'late_pn' && preg_match('~^(\d+) z \d+ ~u', $r['label'], $m)) {
                    $card['pn']['late_count'] = (int)$m[1];
                    $card['pn']['late_label'] = 'podáno v den konce podrobné rozpravy';
                }
            }
        }
        $card['prijmeni_osob'] = $this->personSurnames();
        return $card;
    }

    /**
     * Příjmení osob, které video nesmí jmenovat volným textem (kontrola atribuce generátoru, reels/attribution.py):
     * autoři PN (pn.osoba) a ze schématu steno služby rag/ poslanci, kteří v tomto období hlasovali
     * (hlasovani_poslanci), a řečníci ve stenozáznamech (mezi nimi členové vlády). Bez schématu steno (SQLite,
     * hosting) jen autoři PN. Seřazené, bez duplicit; jen se předává generátoru, nikde se nezobrazuje.
     *
     * @return list<string>
     */
    public function personSurnames(): array
    {
        $names = [];
        foreach ($this->db->all('SELECT DISTINCT osoba FROM pn WHERE osoba IS NOT NULL') as $r) {
            $parts = preg_split('~\s+~u', trim((string)$r['osoba']), -1, PREG_SPLIT_NO_EMPTY) ?: [];
            if (count($parts) >= 2) {
                $names[] = end($parts);
            }
        }
        if ((new PnOutcome($this->db, []))->stenoAvailable()) {
            try {
                // JOIN na sjednocení id místo „IN (…) OR IN (…)“: velký poddotaz nad hlasovani_poslanci se nevešel
                // do work_mem a PostgreSQL ho procházel pro každou osobu (claim trval minuty, 2. 12. 2026)
                foreach ($this->db->all('SELECT DISTINCT o.prijmeni FROM steno.osoba o
                        JOIN (SELECT id_osoba FROM hlasovani_poslanci
                              UNION SELECT id_osoba FROM steno.projev WHERE id_osoba IS NOT NULL) x
                          ON x.id_osoba = o.id_osoba') as $r) {
                    $names[] = trim((string)$r['prijmeni']);
                }
            } catch (\Throwable) {
                // starší schéma steno bez tabulky osoba: zůstanou autoři PN
            }
        }
        $names = array_values(array_unique(array_filter($names, fn(string $n): bool => mb_strlen($n) >= 3)));
        sort($names);
        return $names;
    }

    /**
     * Předkladatel návrhu pro scénu „Kdo to přináší“ šablony v2: {typ, jmeno, funkce?, klub?, predlozeno?,
     * skupina?: {count, kluby?: [{klub, count}]}}. Deterministicky z řádku tisku:
     * - vládní: celý název ministerstva z navrhovatele (Proposers::institution, neznámý tvar beze změny),
     * - poslanecký: první navrhovatel celým jménem (tisky.navrhovatele z Importeru, jinak text navrhovatele, např.
     *   „Babiš A.“) a jeho klub ke dni předložení; u skupiny počet poslanců z úplného názvu a kluby jen tehdy,
     *   když se určily u všech (jinak jen počet nebo „a další poslanci“),
     * - senátní: Senát a senátoři z navrhovatele, krajský: zastupitelstvo z úplného názvu.
     * Klub je jen popisek (Clubs::label), žádné hodnocení. Bez jména null (šablona scénu vynechá).
     */
    public static function proposerCard(array $t): ?array
    {
        $typ = (string)($t['typ_navrhu'] ?? '');
        $text = trim((string)($t['navrhovatel'] ?? ''));
        $day = ($t['predlozeno'] ?? '') !== '' && $t['predlozeno'] !== null ? substr((string)$t['predlozeno'], 0, 10) : null;
        $who = null;
        if ($typ === 'vládní') {
            $name = Proposers::institution($text);
            $who = $name !== null ? ['typ' => 'Vládní návrh', 'jmeno' => $name] : null;
        } elseif ($typ === 'senátní') {
            $who = ['typ' => 'Senátní návrh', 'jmeno' => 'Senát'];
            if ($text !== '') {
                $who['funkce'] = 'navrhli senátoři ' . $text;
            }
        } elseif ($typ === 'krajský') {
            $name = Proposers::regionName($t['uplny_nazev'] ?? null) ?? ($text !== '' ? $text : null);
            $who = $name !== null ? ['typ' => 'Krajský návrh', 'jmeno' => $name] : null;
        } elseif ($typ === 'poslanecký') {
            $who = self::mpProposer($t, $text);
        }
        if ($who === null) {
            return null;
        }
        if ($day !== null) {
            $who['predlozeno'] = $day;
        }
        return $who;
    }

    /** Poslanecký návrh pro proposerCard(): první navrhovatel, jeho klub a skupina (viz tam). */
    private static function mpProposer(array $t, string $text): ?array
    {
        $data = json_decode((string)($t['navrhovatele'] ?? ''), true);
        $data = is_array($data) ? $data : [];
        $first = is_array($data['prvni'] ?? null) ? $data['prvni'] : null;
        [$parts, $rest] = Clubs::proposerParts($text, $t['navrhovatel_klub'] ?? null);
        $name = $first !== null && trim((string)($first['jmeno'] ?? '')) !== '' ? trim((string)$first['jmeno']) : trim((string)($parts[0][0] ?? ''));
        if ($name === '') {
            return null;
        }
        $club = $first !== null && ($first['klub'] ?? null) !== null ? Clubs::label((string)$first['klub']) : (string)($parts[0][1] ?? '');
        $count = isset($data['pocet']) && is_int($data['pocet']) ? $data['pocet'] : null;
        $female = ($first['pohlavi'] ?? null) === 'Z';
        $who = ['typ' => 'Poslanecký návrh', 'jmeno' => $name];
        if ($count !== null && $count > 1) {
            $who['funkce'] = $female ? 'první podepsaná' : 'první podepsaný';
            // „a N dalších“ u jména (videa Reels: nikdy jen první jméno)
            $who += ['vice' => true, 'dalsi' => $count - 1, 'dalsi_text' => Proposers::othersText($count - 1)];
            $group = ['count' => $count];
            if (is_array($data['kluby'] ?? null) && array_sum($data['kluby']) === $count) {
                $kluby = [];
                foreach ($data['kluby'] as $k => $n) {
                    $kluby[] = ['klub' => Clubs::label((string)$k), 'count' => (int)$n];
                }
                // od největšího zastoupení, při shodě podle zkratky (stabilní pořadí, žádné řazení podle strany)
                usort($kluby, fn(array $a, array $b): int => [$b['count'], $a['klub']] <=> [$a['count'], $b['klub']]);
                $group['kluby'] = $kluby;
            }
            $who['skupina'] = $group;
        } elseif ($rest !== '' || count($parts) > 1) {
            // počet neznámý (název končí „a dalších“): jen že jich je víc
            $who['funkce'] = 'a další poslanci';
            $who += ['vice' => true, 'dalsi' => null, 'dalsi_text' => Proposers::othersText(null)];
        } elseif ($first !== null && ($first['pohlavi'] ?? null) !== null) {
            $who['funkce'] = $female ? 'poslankyně' : 'poslanec';
        }
        if ($club !== '') {
            $who['klub'] = $club;
        }
        return $who;
    }

    /**
     * Autor PN, ze kterého je titulek karty (zdroj „pozměňovací návrh č. N“ z Repo::headline nebo pnHeadline),
     * s klubem ke dni podání (pn.klub z Importeru, Clubs::label) a počtem spolupodepsaných z hlavičky textu PN
     * (Proposers::pnCosigners, null = nejde určit): [{cislo, jmeno, klub, spolu}] jako pn_autor u /pn.
     * Titulek z textu návrhu nebo PN bez autora = [].
     */
    private function headlineAuthor(int $ct, string $source): array
    {
        if (!preg_match('~^pozměňovací návrh č\. (\d+)$~u', $source, $m)) {
            return [];
        }
        $row = $this->db->one('SELECT p.cislo, p.osoba, p.klub, SUBSTR(x.text, 1, 1000) AS hlavicka FROM pn p
            LEFT JOIN pn_text x ON x.id_dokument = p.id_dokument WHERE p.ct = ? AND p.cislo = ? ORDER BY p.id_dokument LIMIT 1', [$ct, (int)$m[1]]);
        $name = $row !== null ? trim((string)$row['osoba']) : '';
        if ($name === '') {
            return [];
        }
        $club = Clubs::label($row['klub'] !== null ? (string)$row['klub'] : null);
        return [['cislo' => (int)$row['cislo'], 'jmeno' => $name, 'klub' => $club !== '' ? $club : null,
            'spolu' => Proposers::pnCosigners($row['hlavicka'] !== null ? (string)$row['hlavicka'] : null, $name)]];
    }

    /**
     * Titulek karty z rozboru AI prvního zadaného PN (podle čísla), které titulek má; citace je první citace
     * rozboru, nebo prázdná. Stejný tvar jako Repo::headline. Null, když žádné zadané PN titulek nemá.
     */
    private function pnHeadline(int $ct, array $pns): ?array
    {
        if ($pns === []) {
            return null;
        }
        $marks = implode(', ', array_fill(0, count($pns), '?'));
        $rows = $this->db->all(
            "SELECT p.cislo, x.ai_json, x.ai_model FROM pn p JOIN pn_text x ON x.id_dokument = p.id_dokument
              WHERE p.ct = ? AND p.cislo IN ($marks) AND x.ai_json IS NOT NULL ORDER BY p.cislo",
            [$ct, ...$pns]
        );
        foreach ($rows as $r) {
            $ai = json_decode((string)$r['ai_json'], true);
            $title = is_array($ai) ? trim((string)($ai['titulek'] ?? '')) : '';
            if ($title === '') {
                continue;
            }
            return [
                'title' => $title,
                'perex' => trim((string)($ai['perex'] ?? '')),
                'quote' => trim((string)(((array)($ai['citace'] ?? []))[0] ?? '')),
                'source' => 'pozměňovací návrh č. ' . (int)$r['cislo'],
                'verified' => (string)$r['ai_model'] === AiReviewer::verifyModel($this->config),
            ];
        }
        return null;
    }

    /**
     * Videa k tisku, která už vyšla nebo se právě publikují (nejnovější první, nejvýš PUBLISHED_LIMIT):
     * generátor z nich pozná, jaký úhel už zazněl, a zvolí jiný.
     */
    private function published(int $ct): array
    {
        $rows = $this->db->all(
            "SELECT format, caption, published_at FROM reel_queue
              WHERE ct = ? AND status IN ('approved', 'publishing', 'published') ORDER BY id DESC LIMIT " . self::PUBLISHED_LIMIT,
            [$ct]
        );
        return array_map(fn(array $r): array => [
            'format' => $r['format'] !== null ? (string)$r['format'] : null,
            'caption' => (string)$r['caption'],
            'published_at' => $r['published_at'] !== null ? (string)$r['published_at'] : null,
        ], $rows);
    }

    /** Text návrhu mění jiný předpis („nahrazuje se“, bez ohledu na velikost písmen) – volba formátu zmena. */
    private function hasAmendments(int $ct): bool
    {
        $text = $this->db->value('SELECT text FROM tisk_text WHERE ct = ?', [$ct]);
        return $text !== null && mb_stripos((string)$text, 'nahrazuje se') !== false;
    }

    /**
     * Pro auto_pick: první hlavní nález (Závažné, nejvýš 60) s titulkem, ke kterému ještě není video
     * ve frontě reel_queue ani úloha mimo failed/expired/cancelled.
     */
    private function pickFinding(): ?int
    {
        $repo = new Repo($this->db);
        $level = (int)Scorer::weights($this->config)['level_major'];
        foreach (ReelsSnapshot::findings($repo, $level) as $t) {
            $ct = (int)$t['ct'];
            if ($this->db->value('SELECT 1 FROM reel_queue WHERE ct = ?', [$ct]) !== null) {
                continue;
            }
            $active = $this->db->value(
                "SELECT 1 FROM reel_jobs WHERE ct = ? AND status NOT IN ('failed', 'expired', 'cancelled')",
                [$ct]
            );
            if ($active === null) {
                return $ct;
            }
        }
        return null;
    }

    /**
     * Přiřadí auto_pick úloze tisk: 'ok', 'taken' (úloha už není queued bez ct) nebo 'conflict', když tisk
     * mezitím dostala jiná aktivní úloha k celému tisku (v PostgreSQL unikátní index reel_jobs_active_ct_pn vyhodí výjimku).
     */
    private function assignCt(int $id, int $ct): string
    {
        try {
            $set = $this->db->run(
                "UPDATE reel_jobs SET ct = ? WHERE id = ? AND status = 'queued' AND ct IS NULL",
                [$ct, $id]
            );
        } catch (\PDOException $e) {
            // 23505 = unique_violation (PostgreSQL), 23000 = porušení omezení (SQLite, MySQL)
            if (in_array((string)$e->getCode(), ['23505', '23000'], true)) {
                return 'conflict';
            }
            throw $e;
        }
        return $set->rowCount() > 0 ? 'ok' : 'taken';
    }

    /** Úloha ve frontě, kterou nejde vydat, skončí jako failed (jen pokud je pořád queued); $kind = fail_kind. */
    private function markFailed(int $id, string $error, ?string $kind = null): void
    {
        $stmt = $this->db->run(
            "UPDATE reel_jobs SET status = 'failed', error = ?, finished_at = ?, fail_kind = ? WHERE id = ? AND status = 'queued'",
            [$error, $this->stamp(($this->now)()), $kind, $id]
        );
        if ($stmt->rowCount() > 0) {
            $this->failedEvent($id);
        }
    }

    /**
     * Úloha bez karty (tisk ani zadané PN nemají titulek z rozboru AI). Když rozbor ještě neproběhl, počká
     * AI_RETRY_MIN minut (wait_reason ai_title), po AI_MAX_HOURS od založení failed. Když rozbor proběhl a titulek
     * nedal (např. závažnost pod 4), čekat nemá smysl: failed hned.
     */
    private function deferOrFail(int $id, int $ct, ?array $focus, int $now): void
    {
        if (!$this->aiPending($ct, $focus)) {
            $this->markFailed($id, $focus === null ? 'tisk nemá titulek z rozboru AI' : 'tisk ani zadané PN nemají titulek z rozboru AI', 'data');
            return;
        }
        $young = $this->db->value(
            'SELECT 1 FROM reel_jobs WHERE id = ? AND created_at >= ?',
            [$id, $this->stamp($now - self::AI_MAX_HOURS * 3600)]
        );
        if ($young !== null) {
            $next = $now + self::AI_RETRY_MIN * 60;
            $wait = $this->db->run(
                "UPDATE reel_jobs SET not_before = ?, wait_reason = 'ai_title' WHERE id = ? AND status = 'queued'",
                [$this->stamp($next), $id]
            );
            if ($wait->rowCount() > 0) {
                // jedna událost na celé čekání (dedupe), další odklady po 30 min nic nepřidají
                $this->event('waiting', $id, ['reason' => 'ai_title', 'next_hm' => date('G:i', $next)], 0, "waiting:$id:ai_title");
            }
            return;
        }
        $this->markFailed($id, ($focus === null ? 'rozbor AI tisku' : 'rozbor AI zadaných PN') . ' nedorazil do ' . self::AI_MAX_HOURS . ' h', 'data');
    }

    /**
     * Rozbor AI ještě neproběhl: u úlohy k PN některé zadané PN nemá řádek pn_text nebo rozbor (ai_json IS NULL;
     * PN, které ještě není v tabulce pn, také), u celého tisku chybí řádek tisk_text nebo rozbor.
     */
    private function aiPending(int $ct, ?array $focus): bool
    {
        if ($focus === null) {
            $bill = $this->db->one('SELECT ai_json FROM tisk_text WHERE ct = ?', [$ct]);
            return $bill === null || $bill['ai_json'] === null;
        }
        if ($focus === []) {
            return false;
        }
        $marks = implode(', ', array_fill(0, count($focus), '?'));
        $done = (int)$this->db->value(
            "SELECT COUNT(DISTINCT p.cislo) FROM pn p JOIN pn_text x ON x.id_dokument = p.id_dokument
              WHERE p.ct = ? AND p.cislo IN ($marks) AND x.ai_json IS NOT NULL",
            [$ct, ...$focus]
        );
        return $done < count(array_unique($focus));
    }

    /**
     * Worker hlásí průběh vydané úlohy: vydání platí PROGRESS_LEASE_MIN minut od teď. Fáze z STAGES se zapíše,
     * čas fáze (stage_at) jen při změně; jiná nebo chybějící fáze vydání jen prodlouží. Vrací 'ok', 'cancelled'
     * (uživatel úlohu zrušil, worker běh ukončí) nebo 'conflict' (token neplatí, úloha patří jinému vydání).
     * $note = poznámka k fázi (nejvýš 120 znaků). Událost stage {stage, note} jen s platnou fází, když se fáze nebo
     * poznámka liší od poslední události stage tohoto vydání (stageEvent).
     */
    public function progress(int $jobId, string $token, ?string $stage, ?string $note = null): string
    {
        $now = ($this->now)();
        if (!$this->checkClaim($jobId, $token)) {
            return $this->status($jobId) === 'cancelled' ? 'cancelled' : 'conflict';
        }
        $this->heartbeat(); // hlášení průběhu = worker se ozval (worker_seen_at), stav workeru se nemění
        $stage = in_array($stage, self::STAGES, true) ? $stage : null;
        $note = $note !== null && trim($note) !== '' ? mb_substr(trim($note), 0, 120) : null;
        $lease = $this->stamp($now + self::PROGRESS_LEASE_MIN * 60);
        $where = "id = ? AND status = 'claimed' AND claim_token = ?";
        if ($stage !== null) {
            $changed = $this->db->run(
                "UPDATE reel_jobs SET lease_until = ?, stage = ?, stage_at = ? WHERE $where AND (stage IS NULL OR stage <> ?)",
                [$lease, $stage, $this->stamp($now), $jobId, $token, $stage]
            );
            if ($changed->rowCount() > 0) {
                $this->stageEvent($jobId, $stage, $note);
                return 'ok';
            }
        }
        $extended = $this->db->run("UPDATE reel_jobs SET lease_until = ? WHERE $where", [$lease, $jobId, $token]);
        // MySQL hlásí 0 řádků i u UPDATE beze změny (dvě hlášení v téže sekundě), proto při 0 ještě kontrola tokenu
        if ($extended->rowCount() > 0 || $this->checkClaim($jobId, $token)) {
            if ($stage !== null) {
                $this->stageEvent($jobId, $stage, $note); // stejná fáze, nová poznámka (např. další varianta)
            }
            return 'ok';
        }
        return $this->status($jobId) === 'cancelled' ? 'cancelled' : 'conflict';
    }

    /** Stav úlohy (queued, claimed, done, failed, expired, cancelled), null = úloha neexistuje. */
    public function status(int $jobId): ?string
    {
        $status = $this->db->value('SELECT status FROM reel_jobs WHERE id = ?', [$jobId]);
        return $status !== null ? (string)$status : null;
    }

    /**
     * Zápis do reel_state bez ON CONFLICT (přenositelnost): když řádek existuje UPDATE, jinak INSERT. Existence
     * dotazem, ne podle rowCount: MySQL po UPDATE se stejnou hodnotou hlásí 0 řádků (viz ReelsSnapshot::write).
     */
    private function putState(string $name, string $value): void
    {
        $key = $this->db->driver === 'mysql' ? '`key`' : 'key';
        if ($this->db->value("SELECT 1 FROM reel_state WHERE $key = ?", [$name]) !== null) {
            $this->db->run("UPDATE reel_state SET value = ? WHERE $key = ?", [$value, $name]);
        } else {
            $this->db->run("INSERT INTO reel_state ($key, value) VALUES (?, ?)", [$name, $value]);
        }
    }

    /** Uložený stav workeru (running, paused) z reel_state.worker_state, null = zatím žádný nebo nečitelný. */
    private function workerState(): ?string
    {
        $key = $this->db->driver === 'mysql' ? '`key`' : 'key';
        $value = $this->db->value("SELECT value FROM reel_state WHERE $key = ?", ['worker_state']);
        $data = $value !== null ? json_decode((string)$value, true) : null;
        return is_array($data) && is_string($data['state'] ?? null) ? $data['state'] : null;
    }

    /**
     * Výsledek fail() po UPDATE do failed: 'failed' a událost failed, nebo 'conflict', když UPDATE nic nezměnil
     * (token mezitím přestal platit).
     */
    private function failedResult(\PDOStatement $stmt, int $jobId): string
    {
        if ($stmt->rowCount() === 0) {
            return 'conflict';
        }
        $this->failedEvent($jobId);
        return 'failed';
    }

    /**
     * Výsledek fail() po UPDATE zpět do fronty: 'queued' a událost requeued, jinak 'conflict'. Další pokus v $nextTs
     * (next_hm); null = bez odkladu, událost next_hm nemá.
     */
    private function requeuedResult(\PDOStatement $stmt, int $jobId, string $kind, string $error, ?int $nextTs, int $envRetries): string
    {
        if ($stmt->rowCount() === 0) {
            return 'conflict';
        }
        $detail = ['kind' => $kind, 'error' => $error];
        if ($nextTs !== null) {
            $detail['next_hm'] = date('G:i', $nextTs);
        }
        $this->event('requeued', $jobId, $detail + ['env_retries' => $envRetries]);
        return 'queued';
    }

    /**
     * Událost failed podle řádku úlohy (volá se hned po přechodu do failed). Vyžádaná úloha (manual, auto_pick)
     * urgency 1 = zpráva hned, automatická (fresh) 2 = denní souhrn. Klíč failed:<id> je stejný, jakým bot převezme
     * selhání bez události (events.adopt_failed), takže zpráva o selhání vznikne jen jednou.
     */
    private function failedEvent(int $id): void
    {
        $row = $this->db->one('SELECT source, error, fail_kind, attempts, env_retries, stage FROM reel_jobs WHERE id = ?', [$id]);
        if ($row === null) {
            return;
        }
        $stage = trim((string)($row['stage'] ?? ''));
        $this->event('failed', $id, [
            'kind' => $row['fail_kind'] !== null && $row['fail_kind'] !== '' ? (string)$row['fail_kind'] : null,
            'error' => (string)($row['error'] ?? ''),
            'attempts' => (int)$row['attempts'],
            'env_retries' => (int)$row['env_retries'],
            'stage' => $stage !== '' ? $stage : null,
        ], (string)$row['source'] === 'fresh' ? 2 : 1, "failed:$id");
    }

    /**
     * Událost stage, když se fáze nebo poznámka liší od poslední události stage tohoto vydání. Porovnává se s poslední
     * událostí claimed nebo stage úlohy: po novém vydání (claimed) se první fáze zapíše, i když byla stejná jako minule.
     */
    private function stageEvent(int $jobId, string $stage, ?string $note): void
    {
        try {
            $last = $this->db->one(
                "SELECT kind, detail FROM reel_events WHERE job_id = ? AND kind IN ('claimed', 'stage') ORDER BY id DESC LIMIT 1",
                [$jobId]
            );
        } catch (\PDOException $e) {
            // tabulka ještě není (okno nasazení, viz event()): průběh platí, událost se nezapíše
            error_log('reels event: ' . $e->getMessage());
            return;
        }
        if ($last !== null && $last['kind'] === 'stage') {
            $prev = json_decode((string)$last['detail'], true);
            if (is_array($prev) && ($prev['stage'] ?? null) === $stage && ($prev['note'] ?? null) === $note) {
                return;
            }
        }
        $this->event('stage', $jobId, ['stage' => $stage, 'note' => $note]);
    }

    /**
     * Událost do reel_events (historie úlohy a fronta zpráv bota; text zprávy skládá bot). Volá se jen po podmíněném
     * UPDATE, který řádek opravdu změnil. Klíč dedupe, který už v tabulce je (opakované čekání, selhání převzaté
     * botem), se přeskočí bez INSERTu: odmítnutý INSERT by PostgreSQL zapsal do logu jako ERROR (čekání na rozbor AI
     * každých 30 min). Když klíč mezi dotazem a INSERTem zapíše souběžný požadavek nebo bot, odmítnutí se tiše
     * přeskočí a započítá do dedupeConflicts. Jiná chyba (např. tabulka nebo sloupec ještě není: web dostal novou
     * verzi dřív, než bot založil reel_events) jde jen do error_log: přechod úlohy už platí a worker musí dostat
     * odpověď, jinak by ztratil token a úloha by visela do propadnutí vydání. Web zapisuje bez transakce (autocommit),
     * takže odmítnutý INSERT v PostgreSQL neruší další dotazy.
     */
    private function event(string $kind, ?int $jobId, array $detail = [], int $urgency = 0, ?string $dedupe = null): void
    {
        // (object): prázdné pole jako {} (detail je vždy objekt JSON)
        $json = json_encode((object)$detail, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE);
        try {
            if ($dedupe !== null && $dedupe !== '' && $this->db->value('SELECT 1 FROM reel_events WHERE dedupe = ?', [$dedupe]) !== null) {
                return;
            }
            $this->db->run(
                'INSERT INTO reel_events (at, kind, job_id, detail, urgency, dedupe) VALUES (?, ?, ?, ?, ?, ?)',
                [$this->stamp(($this->now)()), $kind, $jobId, $json === false ? '{}' : $json, $urgency, $dedupe]
            );
        } catch (\PDOException $e) {
            // 23505 = unique_violation (PostgreSQL), 23000 = porušení omezení (SQLite, MySQL): klíč dedupe mezitím
            // zapsal souběžný požadavek
            if (in_array((string)$e->getCode(), ['23505', '23000'], true)) {
                $this->dedupeConflicts++;
            } else {
                error_log('reels event: ' . $e->getMessage());
            }
        }
    }
}
