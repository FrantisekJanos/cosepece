<?php
// Skóre závažnosti tisku (0–100) a upozornění. Hodnotí se postup, ne politický obsah:
// obcházení připomínkového řízení, zrychlené čtení, zkrácené lhůty, PN na poslední chvíli,
// přílepky a rozsáhlé změny v PN, zpětně použité změny lhůt, rozbor textu AI, citlivé oblasti (střet zájmů, dotace, kontrolní instituce…).

declare(strict_types=1);

namespace Hlidac;

final class Scorer
{
    public const LEVEL_MAJOR = 'major';
    public const LEVEL_WATCH = 'watch';
    public const LEVEL_NORMAL = 'normal';

    // bonus k upozornění podle typu události
    private const KIND_BONUS = ['p90' => 10, 'cut' => 10, 'passed' => 5, 'surge' => 5, 'law' => 0, 'newbill' => 0, 'pn' => 0,
        'senate' => 0, 'override' => 0, 'senate_in' => 0] // Senát a přehlasování: jen popis postupu, bez bodů
        + AlertBuilder::UPCOMING_KINDS;

    /** @var array<int, array> příprava návrhu u vlády podle čísla tisku (jen pro popis důvodu) */
    private array $prep = [];

    public function __construct(private Db $db, private array $config)
    {
    }

    public static function defaults(): array
    {
        // výchozí váhy; v config.php je lze přepsat klíčem 'scoring'
        return [
            'mp_bill' => 15,
            // hlavní nálezy na homepage i pod prahem skóre: ověřený nález AI od této závažnosti (0–10)
            'finding_ai_min' => 8,
            // hlavní nálezy na homepage od tohoto skóre (úroveň „Závažné“ zůstává od level_major)
            'finding_min' => 45,
            // poslanecký návrh, který zatím nepostoupil do 2. čtení (většina takových nikdy neprojde)
            'mp_bill_early' => 5,
            'senate_bill' => 5,
            'region_bill' => 5,
            'p90_requested' => 10,
            'p90_passed' => 25,
            'deadline_cut' => 15,
            'short_gap' => 15,
            'short_gap_days' => 7,
            'late_pn' => 10,
            'late_pn_min' => 3,
            // a zároveň aspoň tento podíl všech PN k tisku (běžná praxe je podávat PN v podrobné rozpravě)
            'late_pn_share' => 0.5,
            'surge' => 5,
            'omnibus' => 3,
            // redakční výběr oblastí (střet zájmů, dotace, média…): malý příplatek, ne hodnocení obsahu
            'topic' => 5,
            'watched' => 10,
            'pn_other_law' => 20,
            'pn_large' => 10,
            'pn_large_chars' => 12000,
            'pn_many_flagged' => 5,
            // víc problematických PN: aspoň pn_many_min a zároveň pn_many_share všech PN k tisku,
            // od pn_many_abs problematických PN stačí samotný počet (#7 bod 6)
            'pn_many_min' => 3,
            'pn_many_share' => 0.2,
            'pn_many_abs' => 10,
            // PN je problematický i podle rozboru AI od této závažnosti (po krácení neověřených nálezů)
            'pn_flag_ai_min' => 6,
            // AI u PN: plné body, když aspoň ai_pn_full_count PN (nebo ai_pn_full_share všech PN) má závažnost
            // ≥ min(ai_pn_full_min, nejhorší nález); jinak body × ai_pn_single_factor (#7 bod 6)
            'ai_pn_full_min' => 6,
            'ai_pn_full_count' => 2,
            'ai_pn_full_share' => 0.25,
            'ai_pn_single_factor' => 0.5,
            'retro_deadline' => 15,
            // stropy skupin, aby se příbuzné signály nesčítaly donekonečna
            'cap_procedure' => 40,
            'cap_content' => 45,
            'cap_context' => 25,
            'ai_multiplier' => 3,
            'level_major' => 50,
            'level_watch' => 25,
            'topics' => [
                'střet zájmů' => 'střet[ua]? zájmů',
                'dotace a SZIF' => 'dotac|zemědělsk\w* intervenční|SZIF',
                'veřejné zakázky' => 'veřejn\w+ zakáz',
                'kontrolní instituce' => 'Nejvyšším kontrolním|NKÚ|státním zastupitelství|soudech a soudcích|registru smluv|svobodném přístupu k informacím',
                // trestní zákoník sám o sobě citlivý není (běžná agenda); sledujeme pravomoci policie a služeb
                'policie a zpravodajské služby' => 'Policii České republiky|zpravodajských služb',
                'volby a parlament' => 'volb|jednacím řádu|politických stran',
                'veřejnoprávní média' => 'České televizi|Českém rozhlasu|mediálních služeb',
                'promlčení a lhůty vymáhání' => 'promlč|prekluz',
                'platy ústavních činitelů' => 'platu a dalších náležitostech',
                'hospodářská soutěž a veřejná podpora' => 'hospodářské soutěže|veřejné podpo',
            ],
        ];
    }

    public static function weights(array $config): array
    {
        $w = array_replace(self::defaults(), $config['scoring'] ?? []);
        if (isset($config['scoring']['topics'])) {
            $w['topics'] = $config['scoring']['topics'];
        }
        return $w;
    }

    public static function level(int $score, array $config): string
    {
        $w = self::weights($config);
        if ($score >= (int)$w['level_major']) {
            return self::LEVEL_MAJOR;
        }
        return $score >= (int)$w['level_watch'] ? self::LEVEL_WATCH : self::LEVEL_NORMAL;
    }

    public function scoreBills(): int
    {
        $w = self::weights($this->config);
        $kroky = [];
        foreach ($this->db->all('SELECT ct, datum, typ_stavu, akce_id FROM kroky ORDER BY id_hist') as $k) {
            $kroky[(int)$k['ct']][] = $k;
        }
        $pnDates = [];
        foreach ($this->db->all('SELECT ct, cas FROM pn') as $p) {
            $pnDates[(int)$p['ct']][] = substr((string)$p['cas'], 0, 10);
        }
        $pnText = [];
        foreach ($this->db->all('SELECT x.ct, x.cislo, x.rule_score, x.ai_score, x.ai_model, x.signals, x.ai_json, p.osoba, p.klub FROM pn_text x JOIN pn p ON p.id_dokument = x.id_dokument') as $x) {
            $pnText[(int)$x['ct']][] = $x;
        }
        $billText = [];
        foreach ($this->db->all('SELECT ct, signals, ai_score, ai_json FROM tisk_text') as $x) {
            $billText[(int)$x['ct']] = $x;
        }
        $surge = [];
        foreach ($this->db->all("SELECT DISTINCT ct FROM alerts WHERE kind = 'surge' AND (obdobi IS NULL OR obdobi = ?)",
            [(int)$this->db->getMeta('obdobi_cislo', '0')]) as $r) {
            $surge[(int)$r['ct']] = true;
        }
        $watchLaws = $this->config['watch_laws'] ?? [];
        $watchTisky = array_map('intval', $this->config['watch_tisky'] ?? []);

        $count = 0;
        $this->db->pdo->beginTransaction();
        $prep = [];
        foreach ($this->db->all('SELECT ct, druh, dni, mist FROM priprava') as $p) {
            $prep[(int)$p['ct']] = $p;
        }
        $this->prep = $prep;
        foreach ($this->db->all('SELECT * FROM tisky') as $t) {
            $ct = (int)$t['ct'];
            $reasons = $this->billReasons($t, $kroky[$ct] ?? [], $pnDates[$ct] ?? [], $pnText[$ct] ?? [],
                $billText[$ct] ?? null, isset($surge[$ct]), $watchLaws, $watchTisky, $w);
            $score = min(100, array_sum(array_column($reasons, 'points')));
            $this->db->run('UPDATE tisky SET score = ?, reasons = ? WHERE id_tisk = ?',
                [$score, json_encode($reasons, JSON_UNESCAPED_UNICODE), (int)$t['id_tisk']]);
            $count++;
        }
        $this->db->pdo->commit();
        return $count;
    }

    public function scoreAlerts(): void
    {
        // skóre upozornění = aktuální skóre tisku + bonus podle typu události
        $scores = [];
        foreach ($this->db->all('SELECT ct, score FROM tisky') as $t) {
            $scores[(int)$t['ct']] = (int)$t['score'];
        }
        $this->db->pdo->beginTransaction();
        // upozornění minulých období se vztahují k jiným tiskům se stejným číslem, jejich skóre zůstává
        $obdobi = (int)$this->db->getMeta('obdobi_cislo', '0');
        foreach ($this->db->all('SELECT alert_key, kind, ct FROM alerts WHERE obdobi IS NULL OR obdobi = ?', [$obdobi]) as $a) {
            $score = min(100, ($scores[(int)$a['ct']] ?? 0) + (self::KIND_BONUS[$a['kind']] ?? 0));
            $this->db->run('UPDATE alerts SET score = ? WHERE alert_key = ?', [$score, $a['alert_key']]);
        }
        $this->db->pdo->commit();
    }

    private function billReasons(array $t, array $kroky, array $pnDates, array $pnText, ?array $billText, bool $surge,
                                 array $watchLaws, array $watchTisky, array $w): array
    {
        $r = [];
        $add = function (string $key, int $points, string $label) use (&$r): void {
            if ($points > 0) {
                $r[] = ['key' => $key, 'points' => $points, 'label' => $label];
            }
        };

        // 1. obcházení připomínkového řízení
        // plné body až když návrh skutečně postupuje (2. čtení a dál, nebo schválení v 1. čtení) (#7 bod 5)
        $progressed = self::progressed($t, $kroky);
        $closed = in_array((string)$t['faze'], ['Vzat zpět', 'Zamítnuto', 'Vráceno předkladateli'], true);
        if ($t['typ_navrhu'] === 'poslanecký') {
            // text připravil poslanec, ne ministerstvo v připomínkovém řízení; vláda si ke svému stanovisku
            // může vyžádat připomínky (data Úřadu vlády) – to body nemění, jen se uvede v popisu
            $p = $this->prep[(int)$t['ct']] ?? null;
            $note = $p === null || $p['druh'] !== 'stanovisko' ? ''
                : ($p['dni'] !== null
                    ? '; vláda si ke stanovisku vyžádala připomínky ' . (int)$p['mist'] . ' míst na ' . (int)$p['dni'] . ' dní'
                    : '; vláda si k němu připomínky nevyžádala');
            if ($progressed) {
                $add('mp_bill', (int)$w['mp_bill'], 'Poslanecký návrh postupuje projednáváním – text nepřipravovalo ministerstvo v připomínkovém řízení' . $note);
            } else {
                $add('mp_bill', (int)$w['mp_bill_early'], 'Poslanecký návrh – text nepřipravovalo ministerstvo v připomínkovém řízení (zatím nepostoupil do 2. čtení)' . $note);
            }
        } elseif ($t['typ_navrhu'] === 'senátní') {
            $add('senate_bill', (int)$w['senate_bill'], 'Senátní návrh – text nepřipravovalo ministerstvo v připomínkovém řízení');
        } elseif ($t['typ_navrhu'] === 'krajský') {
            $add('region_bill', (int)$w['region_bill'], 'Návrh krajského zastupitelstva – text nepřipravovalo ministerstvo v připomínkovém řízení');
        }

        // 2. zrychlené projednání
        if ((int)$t['p90ok']) {
            $add('p90_passed', (int)$w['p90_passed'], 'Schváleno už v 1. čtení (§ 90 odst. 2) bez 2. a 3. čtení');
        } elseif ((int)$t['p90'] && !$closed) {
            // návrh na § 90/2 u tisku, který se ještě projednává (ne vzatý zpět, zamítnutý nebo vrácený)
            $add('p90_requested', (int)$w['p90_requested'], 'Navrženo schválit už v 1. čtení (§ 90 odst. 2)');
        }
        if ((int)$t['zl']) {
            $lhuta = isset($t['lhuta']) ? (int)$t['lhuta'] : 0;
            $add('deadline_cut', (int)$w['deadline_cut'], Analyzer::committeeCut($lhuta)
                ? 'Zkrácená lhůta pro výbory: ' . $lhuta . ' dní místo ' . Analyzer::LHUTA_VYBORY
                : 'Zkrácená lhůta při projednávání');
        }

        // 3. krátký čas mezi rozesláním PN a 3. čtením
        $pnDay = null;
        $thirdDay = null;
        $detailEnd = null;
        foreach ($kroky as $k) {
            $typ = (int)$k['typ_stavu'];
            $day = $k['datum'] ? substr((string)$k['datum'], 0, 10) : null;
            if ($typ === 21 && $pnDay === null && $day) {
                // bez souhrnu PN den kroku „Pozměňovací návrhy“; se souhrnem čas jeho rozeslání (níže)
                $pnDay = !empty($t['souhrn_pn_at']) ? substr((string)$t['souhrn_pn_at'], 0, 10) : $day;
            }
            if ($typ === 4 && (int)$k['akce_id'] === 23 && $day) {
                $detailEnd = $day;
            }
            // den, kdy 3. čtení proběhlo: krok „zahájeno“ (238), případně „ukončena“ (23). Krok „projednávání
            // ukončeno“ (71) je den, kdy garanční výbor doručil stanovisko k PN (tisk X/n), ne 3. čtení: u tisku 301
            // je 1. 12., čtení proběhlo 9. 12. (#255 bod 1). Administrativní kroky (rozeslání, „GV nebude
            // projednávat“) se nepočítají. Dokud 3. čtení neproběhlo, odstup se neměří.
            if ($typ === 5 && in_array((int)$k['akce_id'], [238, 23], true) && $pnDay !== null && $day
                && $day >= $pnDay && ($thirdDay === null || $day < $thirdDay)) {
                $thirdDay = $day;
            }
        }
        if ($pnDay && $thirdDay) {
            $gap = (int)round((strtotime($thirdDay) - strtotime($pnDay)) / 86400);
            if ($gap < (int)$w['short_gap_days']) {
                // se souhrnem PN měříme od jeho rozeslání (#2 menší opravy), bez něj od kroku „Pozměňovací návrhy“
                $from = !empty($t['souhrn_pn_at']) ? 'rozesláním souhrnu pozměňovacích návrhů' : 'pozměňovacími návrhy';
                $label = $gap <= 0
                    ? (!empty($t['souhrn_pn_at']) ? 'Souhrn pozměňovacích návrhů rozeslán v den 3. čtení' : 'Pozměňovací návrhy a 3. čtení ve stejný den')
                    : "Mezi $from a 3. čtením jen $gap " . ($gap === 1 ? 'den' : ($gap < 5 ? 'dny' : 'dní'));
                if (empty($t['souhrn_pn_at'])) {
                    $label .= ' (souhrn pozměňovacích návrhů nebyl rozeslán jako sněmovní tisk)';
                }
                $add('short_gap', (int)$w['short_gap'], $label);
            }
        }

        // 4. PN na poslední chvíli (v den ukončení podrobné rozpravy)
        if ($detailEnd !== null) {
            $late = count(array_filter($pnDates, fn(string $d): bool => $d === $detailEnd));
            // relativně k tisku: aspoň late_pn_min a zároveň aspoň late_pn_share všech PN (#7 bod 5)
            if ($late >= (int)$w['late_pn_min'] && $late >= (float)$w['late_pn_share'] * count($pnDates)) {
                $add('late_pn', (int)$w['late_pn'], "$late z " . count($pnDates) . ' pozměňovacích návrhů podáno v den konce podrobné rozpravy');
            }
        }
        if ($surge) {
            $add('surge', (int)$w['surge'], 'Nával pozměňovacích návrhů');
        }

        // 5. obsah textu návrhu a PN: přílepky, rozsáhlé změny, zpětně použité změny lhůt, rozbor AI
        $anyLarge = false;
        $maxAi = 0;
        $flagged = 0;
        $otherLaws = [];
        $otherLawsConfirmed = false;
        $aiWorst = null;
        $retroWhere = null;
        // efektivní závažnost AI u každého posouzeného PN (po krácení neověřených nálezů) (#7 bod 6)
        $pnAiScores = [];
        // počet PN k tisku: podané PN, a kdyby jejich seznam chyběl, aspoň stažené texty
        $pnTotal = max(count($pnDates), count($pnText));
        // zákony, které mění samotný text návrhu: PN k nim není přílepek (#7 bod 8)
        $billLawsInText = self::billLaws($billText['signals'] ?? null);
        $billSignals = $billText !== null ? (json_decode((string)$billText['signals'], true) ?: []) : [];
        // body jen když text obsahuje změnu lhůty i ustanovení se zpětným použitím u vymáhání nebo kontroly (#2 bod 9)
        // když tentýž nález potvrdil rozbor AI (body „ai_bill“/„ai“), pravidlové body se nepřičítají podruhé (#7 bod 4)
        $aiConfirms = function (?string $json, $score): bool {
            $ai = json_decode((string)$json, true) ?: [];
            return $score !== null && (int)$score >= 4 && (!empty($ai['zpetna_ucinnost']) || !empty($ai['zkraceni_lhut']));
        };
        if (!empty($billSignals['retro_deadline']) && !empty($billSignals['deadline'])
            && !$aiConfirms($billText['ai_json'] ?? null, $billText['ai_score'] ?? null)) {
            $retroWhere = 'Text návrhu';
        }
        foreach ($pnText as $x) {
            $signals = json_decode((string)$x['signals'], true) ?: [];
            // přílepek podle čísla zákona v textu PN; když rozbor AI výslovně potvrdil, že změna s předmětem
            // návrhu souvisí (např. navazující změny jiných zákonů), za přílepek ji nepočítáme
            $aiJson = json_decode((string)($x['ai_json'] ?? ''), true) ?: [];
            // pravidlové body PN rozlišujeme podle zdroje (rule_score je součet přílepku a rozsahu):
            // přílepek, který AI označila za související, PN nečiní problematickým (issue #7, bod 1)
            $large = !empty($signals['large']);
            $anyLarge = $anyLarge || $large;
            $pnOtherLaws = self::pnOtherLaws($signals, $aiJson, $billLawsInText);
            $ruleFlag = $large || $pnOtherLaws !== [];
            foreach ($pnOtherLaws as $law) {
                $otherLaws[$law] = true;
            }
            if ($pnOtherLaws !== [] && ($aiJson['souvisi_s_predmetem'] ?? null) === false) {
                $otherLawsConfirmed = true;
            }
            if ($retroWhere === null && !empty($signals['retro_deadline']) && !empty($signals['deadline'])
                && !$aiConfirms($x['ai_json'] ?? null, $x['ai_score'])) {
                $retroWhere = 'Pozměňovací návrh č. ' . $x['cislo'];
            }
            // neověřený nález se krátí (pnAiScore); do $aiWorst jde už zkrácená hodnota
            $ai = self::pnAiScore($x['ai_score'], $x['ai_model'] ?? null, $this->config) ?? 0;
            if ($x['ai_score'] !== null) {
                $x['ai_score'] = $ai;
            }
            if ($ruleFlag || $ai >= (int)$w['pn_flag_ai_min']) {
                $flagged++;
            }
            if ($x['ai_score'] !== null) {
                $pnAiScores[] = $ai;
                if ($ai > $maxAi) {
                    $maxAi = $ai;
                    $aiWorst = $x;
                }
            }
        }
        if ($otherLaws !== []) {
            $add('pn_other_law', (int)$w['pn_other_law'], 'Přílepek: pozměňovací návrh mění i jiný zákon (' . implode(', ', array_map(fn($l) => $l . ' Sb.', array_keys($otherLaws))) . ')'
                . ($otherLawsConfirmed ? '; rozbor textu potvrdil, že s předmětem návrhu nesouvisí' : ''));
        } elseif ($anyLarge) {
            $add('pn_large', (int)$w['pn_large'], 'Rozsáhlá nová úprava zavedená pozměňovacím návrhem');
        }
        if ($retroWhere !== null) {
            $add('retro_deadline', (int)$w['retro_deadline'], $retroWhere . ' mění lhůtu pro vymáhání nebo kontrolu a obsahuje ustanovení, které se výslovně vztahuje i na případy z doby před účinností');
        }
        // víc problematických PN: absolutní minimum a zároveň podíl všech PN k tisku, aby u tisku se stovkou PN
        // nestačily tři; od pn_many_abs problematických PN se podíl nevyžaduje (#7 bod 6)
        if ($flagged >= (int)$w['pn_many_min']
            && ($flagged >= (float)$w['pn_many_share'] * $pnTotal || $flagged >= (int)$w['pn_many_abs'])) {
            $add('pn_many', (int)$w['pn_many_flagged'], "$flagged z $pnTotal pozměňovacích návrhů je problematických");
        }
        if ($billText !== null && $billText['ai_score'] !== null && (int)$billText['ai_score'] >= 4) {
            $ai = json_decode((string)$billText['ai_json'], true) ?: [];
            $why = trim((string)($ai['duvod'] ?? ''));
            // odůvodnění napsal jazykový model: v popisu výslovně „podle AI“ (AI Act čl. 50, audit #126 A4)
            $add('ai_bill', (int)$billText['ai_score'] * (int)$w['ai_multiplier'], 'Rozbor AI textu návrhu: závažnost ' . (int)$billText['ai_score'] . '/10' . ($why !== '' ? ' – podle AI: ' . $why : ''));
        }
        if ($aiWorst !== null && $maxAi >= 4) {
            $ai = json_decode((string)$aiWorst['ai_json'], true) ?: [];
            $why = trim((string)($ai['duvod'] ?? ''));
            // nejhorší z mnoha PN je i dílem náhody: plné body, jen když podobně závažných PN je víc
            // (aspoň ai_pn_full_count), nebo tvoří aspoň ai_pn_full_share všech PN; jinak krácené (#7 bod 6)
            $level = min((int)$w['ai_pn_full_min'], $maxAi);
            $reaching = count(array_filter($pnAiScores, fn(int $s): bool => $s >= $level));
            $full = $reaching >= (int)$w['ai_pn_full_count'] || $reaching >= (float)$w['ai_pn_full_share'] * $pnTotal;
            $points = $maxAi * (int)$w['ai_multiplier'];
            if (!$full) {
                $points = (int)round($points * (float)$w['ai_pn_single_factor']);
            }
            // hodnocení modelu bez jména a klubu předkladatele (ty jsou u PN samotného), odůvodnění označené
            // „podle AI“ (audit #126 A4); za číslem PN nesmí být závorka, MCP ji při přeznačení vynechává
            $add('ai', $points, 'Rozbor AI u PN č. ' . $aiWorst['cislo'] . ': závažnost ' . $maxAi . '/10'
                . "; $reaching z $pnTotal PN se závažností ≥ $level"
                . ($full ? '' : ' (ojedinělý nález mezi více PN: ' . (int)round(100 * (float)$w['ai_pn_single_factor']) . ' % bodů)')
                . ($why !== '' ? ' – podle AI: ' . $why : ''));
        }

        // 6. citlivé oblasti a souhrnné novely
        $title = $t['nazev'] . ' ' . $t['uplny_nazev'];
        foreach ($w['topics'] as $label => $regex) {
            if (@preg_match('~' . $regex . '~iu', $title)) {
                $add('topic', (int)$w['topic'], 'Citlivá oblast: ' . $label);
                break;
            }
        }
        if (preg_match('~mění některé zákony|mění a zrušují|v souvislosti s přijetím~u', (string)$t['uplny_nazev'])) {
            $add('omnibus', (int)$w['omnibus'], 'Souhrnná novela více zákonů');
        }
        $laws = array_filter(explode(',', (string)$t['zakony']));
        if (array_intersect($laws, $watchLaws) !== [] || in_array((int)$t['ct'], $watchTisky, true)) {
            $add('watched', (int)$w['watched'], 'Sledovaný zákon');
        }

        return self::applyCaps($r, $w);
    }

    /**
     * Zákony, které mění sám text návrhu (tisk_text.signals → laws, TiskText::analyze): PN k nim není přílepek.
     * $billSignals je uložený JSON nebo už dekódované pole. Text se zněním, které žádný zákon nemění = []. Null =
     * zákony návrhu nejsou známé: text není stažený, je prázdný, nebo jeho signály klíč laws nemají (data před #255).
     *
     * @return list<string>|null
     */
    public static function billLaws(mixed $billSignals): ?array
    {
        if (is_string($billSignals)) {
            $billSignals = json_decode($billSignals, true);
        }
        $laws = is_array($billSignals) ? ($billSignals['laws'] ?? null) : null;
        return is_array($laws) ? array_values(array_filter($laws, 'is_string')) : null;
    }

    /**
     * Zákony, které PN mění mimo předmět návrhu (přílepek): bez zákonů, které mění sám text návrhu (#7 bod 8),
     * a žádné, když rozbor AI výslovně potvrdil souvislost s předmětem návrhu (#7 bod 1). Jediný seznam pro skóre,
     * štítek „Přílepek“ na webu (Repo::pnTexts), API (priznaky.jine_zakony), tabulku vyváženosti a zadání Reels
     * (ReelJobs::pnInfo); surové signals.other_laws jinde nečti (#250). Stejné pravidlo má MCP (rag tools.py,
     * _jine_zakony), shodu hlídá tests/contract/pn-other-laws.json.
     * U návrhu zcela nového zákona (tisk bez čísla zákona v názvu, příznak no_title_laws z PnText::analyze) chrání
     * před falešným přílepkem jen zákony z textu návrhu: když nejsou známé ($billLawsInText = null), přílepek se
     * netvrdí (#255). U tisku s číslem zákona v názvu neznámý text nic neodečte.
     * $signals a $aiJson jsou dekódované pn_text.signals a pn_text.ai_json, $billLawsInText dává billLaws().
     *
     * @return list<string>
     */
    public static function pnOtherLaws(array $signals, array $aiJson, ?array $billLawsInText): array
    {
        if (($aiJson['souvisi_s_predmetem'] ?? null) === true) {
            return [];
        }
        if ($billLawsInText === null && !empty($signals['no_title_laws'])) {
            return [];
        }
        $other = array_filter((array)($signals['other_laws'] ?? []), 'is_string');
        return array_values(array_diff($other, $billLawsInText ?? []));
    }

    /**
     * Závažnost rozboru AI u PN, tak jak ji počítá skóre: nález od ai.verify_min výš se naplno počítá až po ověření
     * silnějším modelem, do té doby nejvýš verify_min − 1, aby jeden neověřený PN mezi desítkami nevytáhl skóre
     * (#7 bod 6). null = PN rozbor AI nemá.
     */
    public static function pnAiScore(mixed $score, ?string $model, array $config): ?int
    {
        if ($score === null) {
            return null;
        }
        $verifyMin = (int)($config['ai']['verify_min'] ?? 6);
        $ai = (int)$score;
        return $ai >= $verifyMin && (string)$model !== AiReviewer::verifyModel($config) ? $verifyMin - 1 : $ai;
    }

    /**
     * Návrh postupuje projednáváním: je ve 2. čtení nebo dál (i pozměňovací návrhy, typ stavu 21), nebo byl
     * schválen už v 1. čtení (p90ok). Podle toho dostane poslanecký návrh plné body za připomínkové řízení;
     * stejné pravidlo používá přehled vyváženosti (Balance).
     */
    public static function progressed(array $t, array $kroky): bool
    {
        if ((int)($t['p90ok'] ?? 0) === 1) {
            return true;
        }
        foreach ($kroky as $k) {
            $typ = (int)$k['typ_stavu'];
            if (in_array($typ, Analyzer::STAV_2_3_CTENI, true) || in_array($typ, Analyzer::STAV_PO_SNEMOVNE, true) || $typ === 21) {
                return true;
            }
        }
        return false;
    }

    public static function applyCaps(array $reasons, array $w): array
    {
        // body v každé skupině nejvýš do stropu; důvod zůstane vidět i s krácenými (nebo nulovými) body
        $groups = [
            'procedure' => ['mp_bill', 'senate_bill', 'region_bill', 'p90_passed', 'p90_requested', 'deadline_cut', 'short_gap', 'late_pn', 'surge'],
            'content' => ['pn_other_law', 'pn_large', 'retro_deadline', 'pn_many', 'ai_bill', 'ai'],
            'context' => ['topic', 'omnibus', 'watched'],
        ];
        usort($reasons, fn(array $a, array $b): int => $b['points'] <=> $a['points']);
        $left = [];
        foreach ($groups as $group => $keys) {
            $left[$group] = (int)($w['cap_' . $group] ?? 100);
        }
        foreach ($reasons as &$reason) {
            foreach ($groups as $group => $keys) {
                if (in_array($reason['key'], $keys, true)) {
                    $points = min((int)$reason['points'], $left[$group]);
                    if ($points < (int)$reason['points']) {
                        $reason['capped'] = true;
                    }
                    $reason['points'] = $points;
                    $left[$group] -= $points;
                    break;
                }
            }
        }
        unset($reason);
        usort($reasons, fn(array $a, array $b): int => $b['points'] <=> $a['points']);
        return $reasons;
    }
}
