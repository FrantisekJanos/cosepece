<?php
// Scénář videa k jednomu PN (Reels v2 F3, návrh reels-iterace-2026-12 oddíl 4): kandidáti podle druhu dokumentu
// a dat PN, pořadí podle procedurálních příznaků, střídání podle historie videí (K1, K2). Rozhoduje server při claim
// (ReelJobs::claim); generátor nic nepamatuje. Čisté funkce bez databáze, historii dodává ReelJobs.

declare(strict_types=1);

namespace Hlidac;

final class ReelScenario
{
    /** scénáře, které umí každý worker od F2 (pribeh = template_pn_v1, stopa = template_pn_v2) */
    public const ALWAYS = ['pribeh', 'stopa'];
    /** scénáře, které worker musí ohlásit v claim (?scenare=predpo,priklad); F4 přidá prehled */
    public const OPTIONAL = ['predpo', 'priklad'];
    /** scénáře, které smí vynutit ruční zadání (reel_jobs.format_hint, /pn 1234 priklad) */
    public const FORCEABLE = ['pribeh', 'predpo', 'priklad'];
    /** klíče focus_pn_info.priznaky, které dělají PN procedurálním nálezem (new_sections ne, posudek D14);
     *  other_laws tam ReelJobs::ruleSignals nechá, jen když přílepek počítá i skóre (#250) */
    public const PROCEDURAL_SIGNALS = ['other_laws', 'large', 'retro', 'deadline', 'retro_deadline'];
    /** nové scénáře šablony v2, které se u běžného PN střídají se starým pribeh (mix 50/50, majitel 2026-12-11) */
    public const NEW_SCENARIOS = ['predpo', 'priklad'];
    /** od této závažnosti rozboru AI je PN procedurální nález */
    public const PROCEDURAL_AI_MIN = 5;
    /** typy vysvětlení v praxi (PnPractice::TYPES), u kterých má smysl stav před a po; presun_penez zůstává pribeh */
    public const PREDPO_TYPES = ['vecna_zmena', 'vypusteni_casti_navrhu', 'technicka_uprava'];
    /** PN delší než tolik znaků normativní části je na predpo velký */
    public const LARGE_CHARS = 6000;
    /** nejvýš tolik náhrad scénáře po fail scenar_data (počet položek reel_jobs.scenar_tried) */
    public const MAX_REPLACEMENTS = 2;
    /** scénáře bez náhrady: po fail scenar_data úloha hned selže (pribeh je záloha, stopa jediný kandidát druhu stopa) */
    public const NO_REPLACEMENT = ['pribeh', 'stopa'];
    /** scénáře šablony template_pn_v2 (kotva a panel), jen ty mají vizuální styl */
    public const V2_SCENARIOS = ['stopa', 'predpo', 'priklad'];
    /** vizuální styly šablony v2 (majitel 2026-12-11): zaklad = dosavadní vzhled, podpis = červený závěr, zvuk
     *  ke každému prvku a úvodní úder (posudek Fabla 08, doporučení 1–3) */
    public const STYLES = ['zaklad', 'podpis'];
    /** výchozí styl: umí ho každý worker (starší worker, který styly nezná, kreslí zaklad) */
    public const DEFAULT_STYLE = 'zaklad';
    /** styly, které worker musí ohlásit v claim (?styly=podpis) */
    public const OPTIONAL_STYLES = ['podpis'];
    /** druhy, u kterých video vzniká jen jako příběh se schválením člověka */
    private const MANUAL_KINDS = ['nejasny', 'oprava'];
    /** popisky typu vysvětlení do důvodu výběru (řádek v Telegramu) */
    private const TYPE_LABELS = [
        'vecna_zmena' => 'věcná změna',
        'technicka_uprava' => 'technická úprava',
        'presun_penez' => 'přesun peněz',
        'vypusteni_casti_navrhu' => 'vypuštění části návrhu',
    ];

    /**
     * Kandidáti scénáře k PN (pořadí jako v pseudokódu návrhu, řadí je order()). $pn = položka focus_pn_info
     * (druh_dokumentu, v_praxi, priznaky) doplněná o chars (pn_text.chars) a zavaznost (rozbor AI):
     * - stopa → [stopa]; dodatek, stazeny, bez_textu (a neznámý druh) → [] = video se scénářem nevzniká;
     * - nejasny, oprava → [pribeh] (ruční kontrola);
     * - bezny → predpo (typ z PREDPO_TYPES, stav před i po, citace, PN není velký), priklad (příklad, koho se
     *   týká, citace) a vždy pribeh jako záloha.
     *
     * @return list<string>
     */
    public static function candidates(array $pn): array
    {
        $kind = (string)($pn['druh_dokumentu'] ?? '');
        if ($kind === 'stopa') {
            return ['stopa'];
        }
        if (in_array($kind, self::MANUAL_KINDS, true)) {
            return ['pribeh'];
        }
        if ($kind !== 'bezny') {
            return [];
        }
        $out = [];
        $vp = is_array($pn['v_praxi'] ?? null) ? $pn['v_praxi'] : null;
        if ($vp !== null && self::filled($vp['citace'] ?? null)) {
            $large = (int)($pn['chars'] ?? 0) > self::LARGE_CHARS || !empty(self::signals($pn)['large']);
            if (in_array($vp['typ'] ?? null, self::PREDPO_TYPES, true) && self::filled($vp['pred'] ?? null)
                && self::filled($vp['po'] ?? null) && !$large) {
                $out[] = 'predpo';
            }
            if (self::filled($vp['priklad'] ?? null) && self::filled($vp['koho_se_tyka'] ?? null)) {
                $out[] = 'priklad';
            }
        }
        $out[] = 'pribeh';
        return $out;
    }

    /**
     * Procedurální nález: signály PN obsahují klíč z PROCEDURAL_SIGNALS, nebo rozbor AI má závažnost aspoň
     * PROCEDURAL_AI_MIN. Důvody skóre tisku číslo PN nenesou, proto se neberou.
     */
    public static function isProcedural(array $pn): bool
    {
        $signals = self::signals($pn);
        foreach (self::PROCEDURAL_SIGNALS as $key) {
            if (array_key_exists($key, $signals)) {
                return true;
            }
        }
        return isset($pn['zavaznost']) && is_numeric($pn['zavaznost']) && (int)$pn['zavaznost'] >= self::PROCEDURAL_AI_MIN;
    }

    /**
     * Pořadí kandidátů: procedurální nález začíná příběhem (pribeh, predpo, priklad), jinak obsahem (predpo, priklad,
     * pribeh). Ostatní kandidáti (stopa) jdou za ně v původním pořadí.
     *
     * @return list<string>
     */
    public static function order(array $candidates, bool $procedural): array
    {
        $base = $procedural ? ['pribeh', 'predpo', 'priklad'] : ['predpo', 'priklad', 'pribeh'];
        $out = array_values(array_filter($base, fn(string $s): bool => in_array($s, $candidates, true)));
        foreach ($candidates as $s) {
            if (!in_array($s, $out, true)) {
                $out[] = $s;
            }
        }
        return $out;
    }

    /**
     * Výběr z seřazených kandidátů podle historie: K1 = ne dvakrát po sobě stejný scénář ($lastOverall = poslední
     * video k jednomu PN celkem), K2 = u jednoho tisku střídat ($lastForCt = poslední 2 scénáře u tisku). Když by
     * pravidlo vyřadilo všechny, platí předchozí seznam. Důvod: „<scénář>: <podklad>, <historie>“ (řádek v Telegramu).
     *
     * @return array{scenar: ?string, duvod: string}
     */
    public static function pick(array $candidates, ?string $lastOverall, array $lastForCt, string $basis = ''): array
    {
        $candidates = array_values($candidates);
        if ($candidates === []) {
            return ['scenar' => null, 'duvod' => 'žádný možný scénář'];
        }
        $k1 = array_values(array_filter($candidates, fn(string $s): bool => $s !== $lastOverall)) ?: $candidates;
        $k2 = array_values(array_filter($k1, fn(string $s): bool => !in_array($s, $lastForCt, true))) ?: $k1;
        $choice = $k2[0];
        $notes = $basis !== '' ? [$basis] : [];
        if (count($candidates) === 1) {
            $notes[] = 'jediný možný scénář';
        } else {
            if ($lastOverall !== null && $lastOverall !== '') {
                $notes[] = 'poslední video bylo ' . $lastOverall;
            }
            if ($k2[0] !== $k1[0]) {
                $notes[] = 'u tisku naposledy ' . implode(', ', $lastForCt);
            }
        }
        if ($notes === []) {
            $notes[] = 'první v pořadí';
        }
        return ['scenar' => $choice, 'duvod' => $choice . ': ' . implode(', ', $notes)];
    }

    /**
     * Celý výběr pro claim: kandidáti, které worker umí ($workerScenarios z OPTIONAL; ALWAYS vždy) a které ještě
     * nechyběla data ($tried = reel_jobs.scenar_tried), seřazení a výběr podle historie. $forced = ruční přepsání
     * (format_hint z FORCEABLE): platí, když je mezi kandidáty, jinak výběr podle pravidla s důvodem „vynucený scénář
     * X nemá data: …“. Bez kandidáta scenar i duvod null (dodatek, stazeny, bez_textu, nebo vyzkoušené všechny).
     *
     * @return array{scenar: ?string, duvod: ?string}
     */
    public static function choose(array $pn, ?string $lastOverall, array $lastForCt, array $tried = [], ?string $forced = null,
        array $workerScenarios = [], ?string $lastNew = null): array
    {
        $allowed = self::allowed($workerScenarios);
        $left = array_values(array_filter(self::candidates($pn),
            fn(string $s): bool => in_array($s, $allowed, true) && !in_array($s, $tried, true)));
        if ($left === []) {
            return ['scenar' => null, 'duvod' => null];
        }
        $procedural = self::isProcedural($pn);
        $ordered = self::order($left, $procedural);
        if (!$procedural) {
            $ordered = self::mix($ordered, $lastOverall, $lastNew);
        }
        $forced = in_array($forced, self::FORCEABLE, true) ? $forced : null;
        if ($forced !== null && in_array($forced, $ordered, true)) {
            return ['scenar' => $forced, 'duvod' => $forced . ': vynucený scénář'];
        }
        $choice = self::pick($ordered, $lastOverall, $lastForCt, self::basis($pn, $procedural));
        $kind = (string)($pn['druh_dokumentu'] ?? '');
        if (in_array($kind, self::MANUAL_KINDS, true)) {
            $choice['duvod'] = 'pribeh: ruční kontrola (druh ' . $kind . ')';
        } elseif ($kind === 'stopa') {
            $choice['duvod'] = 'stopa: legislativní stopa (druh stopa)';
        }
        if ($forced !== null) {
            $choice['duvod'] = 'vynucený scénář ' . $forced . (in_array($forced, $allowed, true) ? ' nemá data: ' : ' worker zatím neumí: ')
                . $choice['duvod'];
        }
        return $choice;
    }

    /**
     * Mix 50/50 starého a nového formátu (majitel 2026-12-11: staré pribeh je dynamičtější, nechce ho nahradit):
     * po videu jiném než pribeh jde pribeh první, po pribeh nový scénář; nové scénáře se střídají, ten z posledního
     * nového videa ($lastNew) jde dozadu. Bez historie ($lastOverall null) nebo bez pribeh či nového kandidáta beze změny.
     * K1 a K2 v pick() platí dál.
     *
     * @return list<string>
     */
    public static function mix(array $ordered, ?string $lastOverall, ?string $lastNew): array
    {
        $news = array_values(array_filter($ordered, fn(string $s): bool => in_array($s, self::NEW_SCENARIOS, true)));
        if ($lastOverall === null || $lastOverall === '' || $news === [] || !in_array('pribeh', $ordered, true)) {
            return $ordered;
        }
        if (count($news) > 1 && in_array($lastNew, $news, true)) {
            $news = array_values(array_merge(array_diff($news, [$lastNew]), [$lastNew]));
        }
        $rest = array_values(array_filter($ordered, fn(string $s): bool => $s !== 'pribeh' && !in_array($s, $news, true)));
        $head = $lastOverall === 'pribeh' ? array_merge($news, ['pribeh']) : array_merge(['pribeh'], $news);
        return array_merge($head, $rest);
    }

    /**
     * Styl videa šablony v2 (střídání 50/50 mezi videi šablony v2, majitel 2026-12-11): scénář mimo V2_SCENARIOS
     * (pribeh, víc PN, celý tisk) styl nemá (null). Worker bez ohlášeného podpis (?styly=) dostane vždy zaklad.
     * Jinak opak stylu posledního videa šablony v2 ($lastStyle; null = žádné nebo video z doby před styly, tedy
     * zaklad): po podpis zaklad, jinak podpis. Výběr je deterministický, stojí jen na historii reel_jobs.
     */
    public static function style(?string $scenario, ?string $lastStyle, array $workerStyles = []): ?string
    {
        if (!in_array($scenario, self::V2_SCENARIOS, true)) {
            return null;
        }
        if (!in_array('podpis', $workerStyles, true)) {
            return self::DEFAULT_STYLE;
        }
        return $lastStyle === 'podpis' ? 'zaklad' : 'podpis';
    }

    /**
     * Styly z parametru claim ?styly=podpis (řetězec s čárkami): jen známé z OPTIONAL_STYLES, bez duplicit.
     * Starší worker parametr neposílá = [] (kreslí zaklad).
     *
     * @return list<string>
     */
    public static function workerStyles(mixed $value): array
    {
        return is_string($value) ? array_values(array_intersect(self::parseList($value), self::OPTIONAL_STYLES)) : [];
    }

    /** Scénáře, které worker umí: ALWAYS a ohlášené z OPTIONAL. @return list<string> */
    public static function allowed(array $workerScenarios): array
    {
        return array_values(array_unique(array_merge(self::ALWAYS, array_intersect(self::OPTIONAL, $workerScenarios))));
    }

    /**
     * Scénáře z parametru claim ?scenare=predpo,priklad (řetězec s čárkami; pole bootstrap.php zahazuje): jen známé
     * z OPTIONAL, bez duplicit. Starší worker parametr neposílá = [].
     *
     * @return list<string>
     */
    public static function workerScenarios(mixed $value): array
    {
        return is_string($value) ? array_values(array_intersect(self::parseList($value), self::OPTIONAL)) : [];
    }

    /** Seznam z textu s čárkami (reel_jobs.scenar_tried, parametr scenare): bez mezer, prázdných a duplicit. @return list<string> */
    public static function parseList(?string $value): array
    {
        $items = array_filter(array_map('trim', explode(',', (string)$value)), fn(string $s): bool => $s !== '');
        return array_values(array_unique($items));
    }

    /** Podklad důvodu výběru: procedurální nález, typ vysvětlení v praxi, nebo že vysvětlení není. */
    private static function basis(array $pn, bool $procedural): string
    {
        if ($procedural) {
            return 'procedurální nález';
        }
        $vp = is_array($pn['v_praxi'] ?? null) ? $pn['v_praxi'] : null;
        if ($vp === null) {
            return 'bez vysvětlení v praxi';
        }
        return self::TYPE_LABELS[(string)($vp['typ'] ?? '')] ?? '';
    }

    /** Signály PN (focus_pn_info.priznaky: pole, nebo objekt {} z JSON) jako pole. */
    private static function signals(array $pn): array
    {
        $signals = $pn['priznaky'] ?? [];
        return is_object($signals) ? (array)$signals : (is_array($signals) ? $signals : []);
    }

    /** Hodnota je vyplněná: neprázdný text, nebo seznam s aspoň jedním neprázdným textem. */
    private static function filled(mixed $value): bool
    {
        if (is_string($value)) {
            return trim($value) !== '';
        }
        if (is_array($value)) {
            foreach ($value as $item) {
                if (is_string($item) && trim($item) !== '') {
                    return true;
                }
            }
        }
        return false;
    }
}
