<?php
// Strojový výstup pro další nástroje (api.php, JSON, jen čtení) a společné filtry pro RSS (#28).

declare(strict_types=1);

namespace Hlidac;

final class Api
{
    public const VERSION = 1;
    private const MAX_LIMIT = 500;
    /** důvody skóre, jejichž popis obsahuje hodnocení a odůvodnění od jazykového modelu (Scorer: ai, ai_bill) */
    public const AI_REASONS = ['ai', 'ai_bill'];
    /** kořenové upozornění každé odpovědi (AI Act čl. 50, audit #126 D1); klíč upozorneni už nese seznam upozornění */
    public const AI_NOTICE = 'Pole označená ai=true a texty s polem model (rozbory, shrnutí, titulky, vysvětlení „v praxi“) napsal jazykový model (AI) a mohou obsahovat chyby. Při přebírání je označte jako texty od AI a odkažte na zdroj.';

    public function __construct(private Db $db, private Repo $repo, private array $config)
    {
    }

    /** @return array{0:int, 1:array} HTTP kód a tělo odpovědi */
    public function handle(array $q): array
    {
        try {
            if (isset($q['rozbor_verze'])) {
                // ?pn=1046&rozbor_verze=1 nebo ?tisk=47&rozbor_verze=1: jedna verze rozboru AI z historie (kontrola zvenčí)
                $analysis = $this->analysisVersion($q);
                return $analysis === null ? [404, ['error' => 'Verze rozboru nenalezena']] : [200, $this->wrap(['rozbor' => $analysis])];
            }
            if (isset($q['tisk'])) {
                $ct = (int)$q['tisk'];
                // ?pn=1 přidá seznam pozměňovacích návrhů s vysvětlením „v praxi“ (u tisků se stovkou PN stovky kB),
                // ?text=1 text návrhu zákona (normativní část, bez důvodové zprávy; desítky až stovky kB)
                $bill = $ct > 0 ? $this->bill($ct, !empty($q['pn']), !empty($q['text'])) : null;
                return $bill === null ? [404, ['error' => 'Tisk nenalezen']] : [200, $this->wrap(['tisk' => $bill])];
            }
            if (isset($q['pn'])) {
                // ?pn=2589: jeden pozměňovací návrh s texty, ze kterých vznikl rozbor a vysvětlení (kontrola zvenčí)
                $pn = is_string($q['pn']) && preg_match('~^\d{1,6}$~', $q['pn']) ? $this->amendment((int)$q['pn']) : null;
                return $pn === null ? [404, ['error' => 'Pozměňovací návrh nenalezen']] : [200, $this->wrap(['pn' => $pn])];
            }
            if (!empty($q['kontrola'])) {
                return [200, $this->wrap(['tisky' => $this->forReview()])];
            }
            if (!empty($q['vyvazenost'])) {
                // rozložení skóre podle typu a klubu předkladatele (#128), stejná čísla jako metodika#vyvazenost
                return [200, $this->wrap(['vyvazenost' => Balance::compute($this->db, $this->config)])];
            }
            if (!empty($q['pripravovane'])) {
                // ?druh=narizeni: připravovaná nařízení vlády (výchozí jsou návrhy zákonů)
                return [200, $this->wrap(['pripravovane' => $this->upcoming(($q['druh'] ?? '') === 'narizeni' ? 'narizeni' : 'zakon')])];
            }
            $filters = self::filters($q);
            if (!empty($q['upozorneni'])) {
                return [200, $this->wrap(['upozorneni' => $this->alerts($filters)])];
            }
            return [200, $this->wrap(['tisky' => $this->bills($filters)])];
        } catch (\InvalidArgumentException $ex) {
            return [400, ['error' => $ex->getMessage()]];
        }
    }

    public static function filters(array $q): array
    {
        // společné filtry: since=YYYY-MM-DD, min_score=0–100, zakon=159/2006, tisk=221 (u upozornění), limit
        $since = trim((string)($q['since'] ?? ''));
        if ($since !== '' && !preg_match('~^\d{4}-\d{2}-\d{2}$~', $since)) {
            throw new \InvalidArgumentException('since musí být datum ve tvaru YYYY-MM-DD');
        }
        $law = trim((string)($q['zakon'] ?? $q['law'] ?? ''));
        if ($law !== '' && !preg_match('~^\d+/\d{4}$~', $law)) {
            throw new \InvalidArgumentException('zakon musí být číslo zákona ve tvaru 159/2006');
        }
        $min = $q['min_score'] ?? $q['min'] ?? null;
        return [
            'since' => $since,
            'min_score' => $min === null || $min === '' ? null : max(0, min(100, (int)$min)),
            'zakon' => $law,
            'tisk' => isset($q['ct']) ? (int)$q['ct'] : null,
            'limit' => max(1, min(self::MAX_LIMIT, (int)($q['limit'] ?? 100))),
        ];
    }

    public function bills(array $f): array
    {
        // tisky aktuálního období od poslední změny, se skóre a důvody
        $out = [];
        foreach ($this->repo->bills('', '', 1000, 'recent', (int)($f['min_score'] ?? 0)) as $t) {
            if ($f['since'] !== '' && (string)$t['posledni'] < $f['since']) {
                continue;
            }
            if ($f['zakon'] !== '' && !in_array($f['zakon'], explode(',', (string)$t['zakony']), true)) {
                continue;
            }
            $out[] = $this->summary($t);
            if (count($out) >= $f['limit']) {
                break;
            }
        }
        return $out;
    }

    public function bill(int $ct, bool $withAmendments = false, bool $withText = false): ?array
    {
        $t = $this->repo->bill($ct);
        if ($t === null) {
            return null;
        }
        $out = $this->summary($t);
        if ($withAmendments) {
            $out['pozmenovaci_navrhy'] = $this->amendments($ct);
        }
        $out['hlasovani'] = array_map(fn(array $v) => [
            'id' => (int)$v['id_hlasovani'], 'datum' => $v['datum'], 'vysledek' => $v['vysledek'] === 'A' ? 'přijato' : 'zamítnuto',
            'pro' => (int)$v['pro'], 'proti' => (int)$v['proti'], 'zdrzel' => (int)$v['zdrzel'], 'kvorum' => (int)$v['kvorum'],
            'kluby' => array_map(fn(array $c) => ['klub' => $c['klub'], 'pro' => (int)$c['pro'], 'proti' => (int)$c['proti'],
                'zdrzel_nehlasoval' => (int)$c['zdrzel'], 'nepritomen' => (int)$c['nepritomen']], $v['kluby']),
            'psp_url' => 'https://www.psp.cz/sqw/hlasy.sqw?g=' . (int)$v['id_hlasovani'],
        ], $this->repo->votes($ct));
        $out['upozorneni'] = array_map([$this, 'alert'], $this->repo->alerts(100, 0, $ct));
        $status = $this->repo->reviewStatus($ct)[$ct] ?? ['total' => 0, 'done' => 0];
        $out['rozbor_textu'] = ['posouzeno' => (int)$status['done'], 'celkem' => (int)$status['total']];
        // výsledek písemných pozměňovacích návrhů ve 3. čtení (prázdné, dokud není souhrn PN a hlasování)
        $out['vysledky_pn'] = array_values(array_map(fn(array $r) => [
            'cislo' => (int)$r['cislo'], 'pismena' => array_values(array_filter(array_map('trim', explode(',', (string)$r['pismena'])))),
            'stav' => $r['stav'], 'stanovisko_vyboru' => $r['stanovisko'],
            'hlasovani' => array_map(fn(array $v) => ['cislo' => (int)$v['cislo'], 'vysledek' => ($v['vysledek'] ?? '') === 'A' ? 'přijato' : 'zamítnuto',
                'pismeno' => $v['pismeno'] ?? null, 'varianta' => $v['varianta'] ?? null, 'psp_url' => 'https://www.psp.cz/sqw/hlasy.sqw?g=' . (int)$v['id']], $r['hlasovani']),
        ], $this->repo->pnOutcomes($ct)));
        // průchod Senátem a kroky po něm (null, dokud návrh do Senátu nedošel); jen popis postupu, do skóre nevstupuje
        $steps = $this->repo->steps($ct);
        $senate = Analyzer::senate($steps);
        $out['senat'] = $senate['doruceno'] !== null ? $senate + ['popis' => Analyzer::senateLines($senate)] : null;
        // kroky projednávání z otevřených dat Sněmovny: podklad důvodů skóre (zkrácená lhůta, § 90/2, schválení)
        $out['kroky'] = array_map(fn(array $k) => ['datum' => $k['datum'], 'stav' => $k['stav'], 'akce' => $k['akce'],
            'typ_stavu' => (int)$k['typ_stavu'], 'akce_id' => (int)$k['akce_id']], $steps);
        // rozbor textu návrhu (AI a pravidla): závažnost, shrnutí, doslovné citace; null, dokud text není posouzený
        $text = $this->repo->billText($ct);
        $ai = is_array($text['ai'] ?? null) ? $text['ai'] : null;
        $out['rozbor_navrhu'] = $text === null ? null : [
            'ai_zavaznost' => $text['ai_score'] !== null ? (int)$text['ai_score'] : null,
            'shrnuti' => is_string($ai['shrnuti'] ?? null) ? $ai['shrnuti'] : null,
            'duvod' => is_string($ai['duvod'] ?? null) ? $ai['duvod'] : null,
            'citace' => array_values(array_filter((array)($ai['citace'] ?? []), 'is_string')),
            'model' => $text['ai_model'] ?? null,
            // nové znění textu bez rozboru: historie má jen rozbor starého znění, ten verzí aktuálního rozboru není
            'verze' => $text['ai_at'] !== null ? Revisions::latestAiVersion($this->db, 'tisk', $ct) : null,
            'zpetne_pouziti' => array_values(array_filter((array)($text['signals']['retro'] ?? []), 'is_string')),
            'zmena_lhut' => array_values(array_filter((array)($text['signals']['deadline'] ?? []), 'is_string')),
            'docx_url' => $text['docx_url'] ?? null,
            // model dostal jen začátek normativní části (ai.max_chars), zbytek neposoudil
            'posouzen_jen_zacatek' => $ai !== null && AiReviewer::clippedAt((int)$text['chars'], $this->config) !== null,
        ];
        if ($withText) {
            $stored = (string)$this->db->value('SELECT text FROM tisk_text WHERE ct = ?', [$ct]);
            $normative = PnText::normativePart($stored);
            $out['text_navrhu'] = $normative;
            // uložený text je uříznutý (TiskText::STORED_MAX) a důvodová zpráva v něm nezačala: chybí konec
            // normativní části; celý text je ve Wordu (docx_url) a v MCP (osnova_textu, get_cel)
            $out['text_navrhu_zkracen'] = mb_strlen($stored) >= TiskText::STORED_MAX && $normative === $stored;
        }
        return $out;
    }

    /**
     * Jeden pozměňovací návrh se vším, z čeho vznikl rozbor a vysvětlení „v praxi“: text změn, odůvodnění
     * předkladatele a přiložené znění zvlášť (PnPractice::parts), dotčená část projednávaného návrhu ve stejném
     * rozsahu, jaký dostává model (billContext), příznaky pravidel, rozbor AI a vysvětlení. Pro kontrolu zvenčí
     * (kontrola/AGENTS.md). Skryté vysvětlení (kontrola ho nepustila) se nevydává. null = návrh neznáme.
     */
    public function amendment(int $cislo): ?array
    {
        $p = $this->db->one('SELECT p.*, t.nazev, t.uplny_nazev FROM pn p JOIN tisky t ON t.ct = p.ct WHERE p.cislo = ? ORDER BY p.id_dokument DESC', [$cislo]);
        if ($p === null) {
            return null;
        }
        $ct = (int)$p['ct'];
        $obdobi = (int)$this->db->getMeta('obdobi_cislo', '0');
        $x = $this->db->one('SELECT text, chars, docx_url, signals, ai_score, ai_json, ai_model, praxe_json, praxe_model, praxe_zobrazit, praxe_at,
            praxe_kontrola, praxe_kontrola_for FROM pn_text WHERE id_dokument = ?', [(int)$p['id_dokument']]);
        $chars = (int)($x['chars'] ?? 0);
        $text = (string)($x['text'] ?? '');
        [$normative, $justification, $attachment] = PnPractice::parts($text);
        $bill = trim(PnText::normativePart((string)$this->db->value('SELECT text FROM tisk_text WHERE ct = ?', [$ct])));
        $context = $text === '' ? '' : PnPractice::billContext($bill, PnText::normativePart($text), PnPractice::settings($this->config)['bill_max']);
        $signals = json_decode((string)($x['signals'] ?? ''), true) ?: [];
        $ai = json_decode((string)($x['ai_json'] ?? ''), true) ?: null;
        $praxe = $x !== null && (int)$x['praxe_zobrazit'] === 1 ? (json_decode((string)$x['praxe_json'], true) ?: null) : null;
        $outcome = $this->repo->pnOutcomes($ct)[$cislo] ?? null;
        $club = Clubs::label($p['klub'] ?? null);
        return [
            'cislo' => $cislo,
            'ct' => $ct,
            'tisk' => ['nazev' => $p['nazev'], 'uplny_nazev' => $p['uplny_nazev'], 'url' => absUrl('tisk', ['ct' => $ct])],
            'predkladatel' => $p['osoba'],
            'klub' => $club !== '' ? $club : null,
            'podano' => $p['cas'],
            'texty' => $text === '' ? null : [
                'text_zmen' => $normative,
                'oduvodneni' => $justification,
                'prilozene_zneni' => $attachment,
                'dotcena_cast_navrhu' => $context,
                // kontext je výběr z návrhu (jen články a body, které PN zmiňuje, nebo uříznutý), ne celý návrh
                'dotcena_cast_vyber' => $context !== '' && $context !== $bill,
                // uložený text je uříznutý (PnText::STORED_MAX): chybí konec, celý je ve Wordu (docx_url)
                'zkraceno' => mb_strlen($text) >= PnText::STORED_MAX,
            ],
            'priznaky' => [
                // stejný seznam jako skóre a štítek „Přílepek“: bez zákonů, které mění sám návrh, a prázdný,
                // když rozbor AI potvrdil souvislost s předmětem návrhu (#250)
                'jine_zakony' => Scorer::pnOtherLaws($signals, $ai ?? [], $this->repo->billLaws($ct)),
                'rozsahly' => !empty($signals['large']),
                'zmena_lhut' => array_values(array_filter((array)($signals['deadline'] ?? []), 'is_string')),
                'zpetne_pouziti' => array_values(array_filter((array)($signals['retro'] ?? []), 'is_string')),
            ],
            'rozbor_ai' => $ai === null ? null : [
                'zavaznost' => $x['ai_score'] !== null ? (int)$x['ai_score'] : null,
                'titulek' => is_string($ai['titulek'] ?? null) ? $ai['titulek'] : null,
                'shrnuti' => is_string($ai['shrnuti'] ?? null) ? $ai['shrnuti'] : null,
                'duvod' => is_string($ai['duvod'] ?? null) ? $ai['duvod'] : null,
                'citace' => array_values(array_filter((array)($ai['citace'] ?? []), 'is_string')),
                'model' => $x['ai_model'],
                'verze' => Revisions::latestAiVersion($this->db, 'pn', (int)$p['id_dokument']),
                'posouzen_jen_zacatek' => AiReviewer::clippedAt($chars, $this->config) !== null,
            ],
            'v_praxi' => !is_array($praxe) ? null : array_intersect_key($praxe, array_flip(['typ', 'koho_se_tyka', 'co_se_meni', 'pred', 'pred_zdroj', 'po',
                'v_praxi', 'priklad', 'podle_predkladatele', 'nejiste', 'citace'])) + [
                'model' => $x['praxe_model'],
                'verze' => $x['praxe_at'],
                'kontrola' => $x['praxe_kontrola_for'] === $x['praxe_at'] ? $x['praxe_kontrola'] : null,
                'posouzen_jen_zacatek' => PnPractice::clippedAt($chars, $this->config) !== null,
            ],
            'vysledek_3_cteni' => $outcome['stav'] ?? null,
            'docx_url' => $x['docx_url'] ?? null,
            'psp_url' => View::pspSdUrl($cislo, $obdobi),
            'url' => absUrl('tisk', ['ct' => $ct], 'pn-' . $cislo),
        ];
    }

    /**
     * Jedna verze rozboru AI z historie (ai_revize), i když ji už nahradila novější: výtka z kontroly zvenčí cituje
     * verzi, kterou kontrolor četl, a kontrola/overit.py podle ní úryvek ověří. Právě jeden z parametrů pn a tisk;
     * null = neplatný dotaz, neznámý návrh nebo verze, která v historii není.
     */
    private function analysisVersion(array $q): ?array
    {
        $number = fn(string $key): ?int => is_string($q[$key] ?? null) && preg_match('~^\d{1,6}$~', $q[$key]) ? (int)$q[$key] : null;
        $version = $number('rozbor_verze');
        $kind = isset($q['pn']) ? 'pn' : 'tisk';
        $id = $number($kind);
        if ($version === null || $id === null || (isset($q['pn']) && isset($q['tisk']))) {
            return null;
        }
        $cislo = null;
        if ($kind === 'pn') {
            $cislo = $id;
            $id = (int)$this->db->value('SELECT id_dokument FROM pn WHERE cislo = ? ORDER BY id_dokument DESC LIMIT 1', [$cislo]);
        }
        $row = Revisions::aiVersion($this->db, $kind, $id, Revisions::period($this->db), $version);
        if ($row === null) {
            return null;
        }
        // aktuální = poslední verze v historii a položka rozbor právě má (nové znění textu může na rozbor teprve čekat)
        [$table, $column] = Revisions::target($kind);
        $current = $this->db->value("SELECT ai_at FROM $table WHERE $column = ?", [$id]) !== null
            && Revisions::latestAiVersion($this->db, $kind, $id) === $version;
        $ai = $row['ai'];
        return [
            'pn' => $cislo,
            'ct' => (int)$row['ct'],
            'verze' => $version,
            'aktualni' => $current,
            'zavaznost' => $row['ai_score'] !== null ? (int)$row['ai_score'] : null,
            'titulek' => is_string($ai['titulek'] ?? null) ? $ai['titulek'] : null,
            'shrnuti' => is_string($ai['shrnuti'] ?? null) ? $ai['shrnuti'] : null,
            'duvod' => is_string($ai['duvod'] ?? null) ? $ai['duvod'] : null,
            'citace' => array_values(array_filter((array)($ai['citace'] ?? []), 'is_string')),
            'model' => $row['ai_model'],
        ];
    }

    /**
     * Tisky ke kontrole zvenčí (kontrola/AGENTS.md): od nejvyššího skóre, s počtem pozměňovacích návrhů
     * a zobrazených vysvětlení „v praxi“, ať se kontroloři rozdělí a nekontrolují všichni totéž.
     */
    public function forReview(): array
    {
        $rows = $this->db->all('SELECT t.ct, t.nazev, t.score, t.faze, t.posledni, COUNT(p.id_dokument) AS pn,
            SUM(CASE WHEN x.praxe_json IS NOT NULL AND x.praxe_zobrazit = 1 THEN 1 ELSE 0 END) AS vysvetleni
            FROM tisky t LEFT JOIN pn p ON p.ct = t.ct LEFT JOIN pn_text x ON x.id_dokument = p.id_dokument
            GROUP BY t.ct, t.nazev, t.score, t.faze, t.posledni ORDER BY t.score DESC, t.ct');
        return array_map(fn(array $r) => ['ct' => (int)$r['ct'], 'nazev' => $r['nazev'], 'skore' => (int)$r['score'], 'faze' => $r['faze'],
            'posledni_zmena' => $r['posledni'], 'pn' => (int)$r['pn'], 'vysvetleni' => (int)$r['vysvetleni'],
            'api' => absUrl('api', ['tisk' => (int)$r['ct'], 'pn' => 1]), 'url' => absUrl('tisk', ['ct' => (int)$r['ct']])], $rows);
    }

    /**
     * Písemné pozměňovací návrhy k tisku od nejnovějšího: kdo a kdy je podal, závažnost a shrnutí z rozboru AI
     * a vysvětlení „v praxi“ (PnPractice; null, dokud není). Vysvětlení je odvozený text od jazykového modelu
     * a do skóre nevstupuje; interní poznámky o zásazích pojistek se nevydávají.
     */
    public function amendments(int $ct): array
    {
        $obdobi = (int)$this->db->getMeta('obdobi_cislo', '0');
        $texts = $this->repo->pnTexts($ct);
        $out = [];
        foreach ($this->repo->amendments($ct) as $p) {
            $x = $texts[(int)$p['id_dokument']] ?? null;
            $ai = is_array($x['ai'] ?? null) ? $x['ai'] : [];
            $praxe = is_array($x['praxe'] ?? null) && trim((string)($x['praxe']['co_se_meni'] ?? '')) !== '' ? $x['praxe'] : null;
            $club = Clubs::label($p['klub'] ?? null);
            $out[] = [
                'cislo' => (int)$p['cislo'],
                'predkladatel' => $p['osoba'],
                'klub' => $club !== '' ? $club : null,
                'podano' => $p['cas'],
                'ai_zavaznost' => $x !== null && $x['ai_score'] !== null ? (int)$x['ai_score'] : null,
                'shrnuti' => is_string($ai['shrnuti'] ?? null) && $ai['shrnuti'] !== '' ? $ai['shrnuti'] : null,
                // kdo napsal závažnost a shrnutí (jazykový model); null, dokud PN rozbor nemá
                'shrnuti_model' => $x !== null && $x['ai'] !== null ? ($x['ai_model'] ?? null) : null,
                'v_praxi' => $praxe === null ? null : [
                    'typ' => $praxe['typ'] ?? null,
                    'koho_se_tyka' => array_values(array_filter((array)($praxe['koho_se_tyka'] ?? []), 'is_string')),
                    'co_se_meni' => $praxe['co_se_meni'],
                    'pred' => $praxe['pred'] ?? null,
                    'pred_zdroj' => $praxe['pred_zdroj'] ?? null,
                    'po' => $praxe['po'] ?? null,
                    'v_praxi' => $praxe['v_praxi'] ?? null,
                    'priklad' => $praxe['priklad'] ?? null,
                    'podle_predkladatele' => $praxe['podle_predkladatele'] ?? null,
                    'nejiste' => $praxe['nejiste'] ?? null,
                    'citace' => array_values(array_filter((array)($praxe['citace'] ?? []), 'is_string')),
                    'model' => $x['praxe_model'] ?? null,
                ],
                'psp_url' => View::pspSdUrl((int)$p['cislo'], $obdobi),
                'url' => absUrl('tisk', ['ct' => $ct], 'pn-' . (int)$p['cislo']),
            ];
        }
        return $out;
    }

    public function alerts(array $f): array
    {
        return array_map([$this, 'alert'], $this->alertRows($f));
    }

    public function alertRows(array $f): array
    {
        // upozornění (řádky tabulky alerts); bez min_score jen od úrovně „Pozor“ (stejně jako RSS)
        $min = $f['min_score'] ?? (int)Scorer::weights($this->config)['level_watch'];
        $rows = $f['tisk'] !== null ? $this->repo->alerts(self::MAX_LIMIT, 0, $f['tisk']) : $this->repo->alerts(2000, 0, null, $min);
        $laws = null;
        if ($f['zakon'] !== '') {
            $laws = [];
            foreach ($this->db->all('SELECT ct, zakony FROM tisky') as $t) {
                if (in_array($f['zakon'], explode(',', (string)$t['zakony']), true)) {
                    $laws[(int)$t['ct']] = true;
                }
            }
        }
        $out = [];
        foreach ($rows as $a) {
            if ((int)$a['score'] < $min || ($f['since'] !== '' && substr((string)$a['event_at'], 0, 10) < $f['since'])) {
                continue;
            }
            if ($laws !== null) {
                // připravovaný zákon nemá číslo tisku: zákon se pozná z názvu materiálu (titulek upozornění
                // ho nese zkrácený, aktuální název je v tabulce připravovaných)
                if ($a['kind'] === 'prep_narizeni') {
                    // nařízení vlády není zákon; čísla nařízení a zákonů se překrývají
                    $match = false;
                } elseif (str_starts_with((string)$a['kind'], 'prep_')) {
                    $pid = (string)substr((string)$a['alert_key'], strpos((string)$a['alert_key'], ':') + 1);
                    $match = in_array($f['zakon'], Laws::numbersIn($a['title'] . ' ' . (View::upcomingIndex()[$pid]['nazev'] ?? '')), true);
                } else {
                    $match = !View::isPastPeriod($a) && isset($laws[(int)$a['ct']]);
                }
                if (!$match) {
                    continue;
                }
            }
            $out[] = $a;
            if (count($out) >= $f['limit']) {
                break;
            }
        }
        return $out;
    }

    public function upcoming(string $kind = 'zakon'): array
    {
        // připravované zákony u vlády nebo nařízení vlády (otevřená data ODok), od nejpokročilejší fáze
        return array_map(fn(array $u) => [
            'pid' => $u['pid'], 'druh' => $kind, 'nazev' => $u['nazev'], 'resort' => $u['resort'], 'faze' => $u['faze'], 'stav_odok' => $u['stav'],
            'zalozeno' => $u['zalozeno'], 'zmeneno' => $u['zmeneno'],
            'pripominky' => $u['dni'] !== null ? ['od' => $u['pripominky_od'], 'do' => $u['pripominky_do'], 'dni' => (int)$u['dni'], 'mist' => (int)$u['mist']] : null,
            'vlada_projednala' => $u['vlada'], 'mimo_plan' => (bool)$u['mimo_plan'], 'vyjimka' => (bool)$u['vyjimka'],
            'popis' => $u['popis'], 'duvod' => $u['duvod'], 'veklep_url' => GovPrep::url((string)$u['pid']),
        ], $this->repo->upcoming($kind));
    }

    private function summary(array $t): array
    {
        $obdobi = (int)$this->db->getMeta('obdobi_cislo', '0');
        return [
            'ct' => (int)$t['ct'],
            'obdobi' => $obdobi,
            'nazev' => $t['nazev'],
            'uplny_nazev' => $t['uplny_nazev'],
            'typ_navrhu' => $t['typ_navrhu'],
            'navrhovatel' => $t['navrhovatel'],
            'navrhovatel_klub' => self::proposerClubs($t['navrhovatel_klub'] ?? null),
            'faze' => $t['faze'],
            'predlozeno' => $t['predlozeno'],
            'posledni_zmena' => $t['posledni'],
            'zakony' => array_values(array_filter(explode(',', (string)$t['zakony']))),
            // lhůta pro výbory z otevřených dat (podklad důvodu deadline_cut „30 dní místo 60“): dni = null, když ji
            // data neuvádějí; zkracena = příznak zkrácené lhůty, podle kterého skóre důvod přidává (#255 bod 5)
            'lhuta_vybory' => ['dni' => (int)($t['lhuta'] ?? 0) > 0 ? (int)$t['lhuta'] : null, 'vychozi' => Analyzer::LHUTA_VYBORY,
                'zkracena' => (bool)(int)($t['zl'] ?? 0)],
            'skore' => (int)$t['score'],
            'uroven' => Scorer::level((int)$t['score'], $this->config),
            // ai=true: popis obsahuje hodnocení a odůvodnění od jazykového modelu (audit #126 A4, D1)
            'duvody' => array_map(fn(array $r) => ['klic' => $r['key'], 'body' => (int)$r['points'], 'popis' => $r['label'],
                'ai' => in_array($r['key'], self::AI_REASONS, true)],
                $t['reasons_list'] ?? (json_decode((string)$t['reasons'], true) ?: [])),
            'priznaky' => array_map(fn(array $f) => $f[1], $t['flags'] ?? []),
            'url' => absUrl('tisk', ['ct' => (int)$t['ct']]),
            'psp_url' => View::pspTiskUrl((int)$t['ct'], $obdobi),
        ];
    }

    /**
     * Kluby předkladatelů jmenovaných u poslaneckého návrhu (tisky.navrhovatel_klub) jako pole ve stejném
     * pořadí jako jména v poli navrhovatel; null = klub se neurčil. Bez údaje prázdné pole.
     *
     * @return list<?string>
     */
    private static function proposerClubs(?string $clubs): array
    {
        if (trim((string)$clubs) === '') {
            return [];
        }
        return array_map(fn(string $c): ?string => Clubs::label($c) !== '' ? Clubs::label($c) : null, explode(',', (string)$clubs));
    }

    private function alert(array $a): array
    {
        return [
            'id' => $a['alert_key'], 'typ' => $a['kind'], 'ct' => (int)$a['ct'] > 0 ? (int)$a['ct'] : null, 'obdobi' => $a['obdobi'] !== null ? (int)$a['obdobi'] : null,
            'datum' => $a['event_at'], 'titulek' => $a['title'], 'text' => $a['body'], 'skore' => (int)$a['score'],
            'url' => View::alertUrl($a, true),
        ];
    }

    private function wrap(array $data): array
    {
        return ['verze' => self::VERSION, 'zdroj' => siteUrl(), 'aktualizovano' => $this->repo->lastSync(), 'ai_upozorneni' => self::AI_NOTICE] + $data;
    }
}
