<?php
// Vyváženost (#128): jak se skóre rozkládá podle typu předkladatele a podle klubu předkladatele. Klub ani jméno
// do skóre nevstupují; tady slouží jen k zobrazení. Počítá se živě z databáze, stejná čísla vydává
// api.php?vyvazenost=1. Zásady zobrazení (dohoda v #128, posudek v PR #196): kluby abecedně, malé skupiny dohromady
// jako „ostatní“, návrhy poslanců z více klubů „napříč kluby“, neurčený klub zvlášť jako „neurčeno“; poslanecké
// návrhy i rozdělené podle fáze (postoupil do 2. čtení / nepostoupil), protože většina signálů vzniká až u návrhu,
// který postupuje; tabulka PN počítá nálezy AI a přílepky stejně jako skóre.

declare(strict_types=1);

namespace Hlidac;

final class Balance
{
    /** klub s menším počtem poslaneckých návrhů se nezobrazuje samostatně, ale jako „ostatní“ */
    public const MIN_GROUP_BILLS = 10;

    /** klub s menším počtem pozměňovacích návrhů se nezobrazuje samostatně, ale jako „ostatní“ */
    public const MIN_GROUP_PN = 20;

    /** z menšího počtu návrhů se medián a průměr neukazují (šum) */
    public const MIN_STATS = 5;

    /** typ předkladatele (tisky.typ_navrhu) => popisek, v tomto pořadí */
    public const TYPES = ['vládní' => 'Vláda', 'poslanecký' => 'Poslanci', 'senátní' => 'Senát', 'krajský' => 'Kraje'];

    /** skupiny signálů skóre u poslaneckých návrhů: klíč => [popisek, klíče důvodů ze Scorer] */
    public const SIGNALS = [
        'pripominky' => ['Připomínkové řízení', ['mp_bill']],
        'zrychleni' => ['§ 90/2, zkrácená lhůta', ['p90_requested', 'p90_passed', 'deadline_cut']],
        'cas_pn' => ['Čas na PN', ['short_gap', 'late_pn', 'surge']],
        'text' => ['Přílepky, lhůty', ['pn_other_law', 'pn_large', 'pn_many', 'retro_deadline']],
        'ai' => ['Rozbor AI', ['ai', 'ai_bill']],
        'temata' => ['Téma', ['topic', 'omnibus', 'watched']],
    ];

    /** fáze poslaneckého návrhu: klíč => popisek */
    public const PHASES = ['postoupilo' => 'postoupil do 2. čtení', 'nepostoupilo' => 'nepostoupil'];

    /** zvláštní skupiny klubů (klíče, které nejsou zkratkou klubu) */
    public const ACROSS = 'napric';
    public const OTHER = 'ostatni';
    public const UNKNOWN = 'neurceno';

    /**
     * Celý přehled: předkladatelé podle typu, poslanecké návrhy podle klubu a fáze a pozměňovací návrhy podle klubu.
     * Pole mají české klíče, protože je beze změny vydává API.
     *
     * @return array{stav_k: ?string, predkladatele: list<array>, poslanecke_celkem: array, kluby_navrhy: list<array>,
     *     kluby_pn: list<array>, pravidla: array}
     */
    public static function compute(Db $db, array $config): array
    {
        $w = Scorer::weights($config);
        $kroky = [];
        foreach ($db->all("SELECT k.ct, k.typ_stavu FROM kroky k JOIN tisky t ON t.ct = k.ct WHERE t.typ_navrhu = 'poslanecký'") as $k) {
            $kroky[(int)$k['ct']][] = $k;
        }
        $byType = [];
        $byClub = [];
        foreach ($db->all('SELECT ct, typ_navrhu, score, reasons, p90ok, navrhovatel_klub, navrhovatele FROM tisky ORDER BY ct') as $t) {
            $type = (string)$t['typ_navrhu'];
            $score = (int)$t['score'];
            $byType[$type][] = ['score' => $score, 'points' => []];
            if ($type !== 'poslanecký') {
                continue;
            }
            $points = array_fill_keys(array_keys(self::SIGNALS), 0);
            foreach ((array)(json_decode((string)$t['reasons'], true) ?: []) as $r) {
                foreach (self::SIGNALS as $key => [, $keys]) {
                    if (in_array($r['key'] ?? '', $keys, true)) {
                        $points[$key] += (int)($r['points'] ?? 0);
                    }
                }
            }
            $byClub[self::billClub($t['navrhovatel_klub'] ?? null, $t['navrhovatele'] ?? null)][] = [
                'score' => $score, 'progressed' => Scorer::progressed($t, $kroky[(int)$t['ct']] ?? []), 'points' => $points,
            ];
        }

        $types = [];
        foreach (self::TYPES as $type => $label) {
            $stats = self::stats($byType[$type] ?? [], $config, false);
            unset($stats['prumer_bodu']);
            $types[] = ['typ' => $type, 'nazev' => $label] + $stats;
        }

        $clubs = [];
        foreach (self::group($byClub, self::MIN_GROUP_BILLS) as $club => $rows) {
            $clubs[] = ['klub' => $club, 'nazev' => self::clubLabel($club)] + self::billGroup($rows, $config);
        }

        // PN: nález AI a přílepek stejně jako ve skóre (Scorer::pnAiScore, Scorer::pnOtherLaws)
        $aiMin = (int)$w['pn_flag_ai_min'];
        $billLaws = [];
        foreach ($db->all('SELECT ct, signals FROM tisk_text') as $x) {
            $billLaws[(int)$x['ct']] = (array)((json_decode((string)$x['signals'], true) ?: [])['laws'] ?? []);
        }
        $byPnClub = [];
        foreach ($db->all('SELECT p.ct, p.klub, x.ai_score, x.ai_model, x.ai_json, x.signals FROM pn p
            LEFT JOIN pn_text x ON x.id_dokument = p.id_dokument') as $p) {
            $club = trim((string)$p['klub']);
            $signals = json_decode((string)($p['signals'] ?? ''), true) ?: [];
            $aiJson = json_decode((string)($p['ai_json'] ?? ''), true) ?: [];
            $byPnClub[$club !== '' ? $club : self::UNKNOWN][] = [
                'ai' => Scorer::pnAiScore($p['ai_score'], $p['ai_model'] ?? null, $config),
                'other_law' => Scorer::pnOtherLaws($signals, $aiJson, $billLaws[(int)$p['ct']] ?? []) !== [],
            ];
        }
        $pn = [];
        foreach (self::group($byPnClub, self::MIN_GROUP_PN) as $club => $rows) {
            $pn[] = [
                'klub' => $club,
                'nazev' => self::clubLabel($club),
                'pn' => count($rows),
                'posouzeno_ai' => count(array_filter($rows, fn(array $r): bool => $r['ai'] !== null)),
                'ai_nalez' => count(array_filter($rows, fn(array $r): bool => $r['ai'] !== null && $r['ai'] >= $aiMin)),
                'prilepek' => count(array_filter($rows, fn(array $r): bool => $r['other_law'])),
            ];
        }

        $sync = (string)$db->getMeta('last_sync', '');
        return [
            'stav_k' => $sync !== '' ? $sync : null,
            'predkladatele' => $types,
            'poslanecke_celkem' => self::billGroup(array_merge([], ...array_values($byClub)), $config),
            'kluby_navrhy' => $clubs,
            'kluby_pn' => $pn,
            'pravidla' => [
                'min_skupina_navrhy' => self::MIN_GROUP_BILLS,
                'min_skupina_pn' => self::MIN_GROUP_PN,
                'min_pro_median' => self::MIN_STATS,
                'body_pripominky_postupuje' => (int)$w['mp_bill'],
                'body_pripominky_nepostupuje' => (int)$w['mp_bill_early'],
                'ai_nalez_od' => $aiMin,
                'skupiny_signalu' => array_map(fn(array $s): array => ['nazev' => $s[0], 'duvody' => $s[1]], self::SIGNALS),
            ],
        ];
    }

    /**
     * Skupina poslaneckých návrhů: počty, souhrn všech návrhů a zvlášť návrhy, které postoupily do 2. čtení,
     * a které ne (srovnání ve stejné fázi).
     *
     * @param list<array{score: int, progressed: bool, points: array<string, int>}> $rows
     */
    private static function billGroup(array $rows, array $config): array
    {
        $out = [
            'navrhu' => count($rows),
            'do_2_cteni' => count(array_filter($rows, fn(array $r): bool => $r['progressed'])),
            'vse' => self::stats($rows, $config, true),
        ];
        foreach (array_keys(self::PHASES) as $phase) {
            $out[$phase] = self::stats(array_values(array_filter($rows,
                fn(array $r): bool => $r['progressed'] === ($phase === 'postoupilo'))), $config, true);
        }
        return $out;
    }

    /**
     * Ukazatele skupiny návrhů: počet, medián a průměr skóre (pod MIN_STATS návrhů null), počty Závažné a Pozor
     * a průměrné body po skupinách signálů (také pod MIN_STATS null).
     *
     * @param list<array{score: int, points: array<string, int>}> $rows
     */
    private static function stats(array $rows, array $config, bool $signals): array
    {
        $scores = array_column($rows, 'score');
        $enough = count($rows) >= self::MIN_STATS;
        $out = [
            'navrhu' => count($rows),
            'median_skore' => $enough ? self::median($scores) : null,
            'prumer_skore' => $enough ? round(array_sum($scores) / count($scores), 1) : null,
            'zavazne' => count(array_filter($scores, fn(int $s): bool => Scorer::level($s, $config) === Scorer::LEVEL_MAJOR)),
            'pozor' => count(array_filter($scores, fn(int $s): bool => Scorer::level($s, $config) === Scorer::LEVEL_WATCH)),
            'prumer_bodu' => null,
        ];
        if ($signals && $enough) {
            $out['prumer_bodu'] = [];
            foreach (array_keys(self::SIGNALS) as $key) {
                $out['prumer_bodu'][$key] = round(array_sum(array_map(fn(array $r): int => $r['points'][$key], $rows)) / count($rows), 1);
            }
        }
        return $out;
    }

    /**
     * Skupina poslaneckého návrhu podle klubu: klub prvního předkladatele ke dni předložení; návrh poslanců z více
     * klubů „napříč kluby“; neurčený klub „neurčeno“. $clubs = tisky.navrhovatel_klub (kluby jmenovaných
     * předkladatelů), $proposers = tisky.navrhovatele (JSON s rozdělením celé skupiny podle klubů, je-li známé).
     */
    public static function billClub(?string $clubs, ?string $proposers): string
    {
        $named = array_values(array_unique(array_filter(array_map('trim', explode(',', (string)$clubs)), fn(string $c): bool => $c !== '')));
        $group = json_decode((string)$proposers, true);
        $groupClubs = is_array($group['kluby'] ?? null) ? array_keys(array_filter($group['kluby'])) : [];
        if (count($named) > 1 || count($groupClubs) > 1) {
            return self::ACROSS;
        }
        $first = trim(explode(',', (string)$clubs)[0]);
        return $first !== '' ? $first : self::UNKNOWN;
    }

    /** Popisek skupiny klubu na webu. */
    public static function clubLabel(string $club): string
    {
        return match ($club) {
            self::ACROSS => 'napříč kluby',
            self::OTHER => 'ostatní kluby',
            self::UNKNOWN => 'neurčeno',
            default => Clubs::label($club),
        };
    }

    /**
     * Malé kluby (pod $min položek) sloučí do „ostatní“ a seřadí: kluby abecedně podle popisku, na konci „napříč
     * kluby“, „ostatní“ a „neurčeno“. „Napříč kluby“ a „neurčeno“ zůstávají samostatně i jako malé skupiny.
     *
     * @param array<string, list<array>> $groups
     * @return array<string, list<array>>
     */
    public static function group(array $groups, int $min): array
    {
        $out = [];
        foreach ($groups as $club => $rows) {
            $club = (string)$club;
            $special = in_array($club, [self::ACROSS, self::UNKNOWN], true);
            $key = !$special && count($rows) < $min ? self::OTHER : $club;
            $out[$key] = array_merge($out[$key] ?? [], $rows);
        }
        $order = [self::ACROSS => 1, self::OTHER => 2, self::UNKNOWN => 3];
        $rank = fn(string $k): array => [$order[$k] ?? 0, self::sortKey(self::clubLabel($k))];
        uksort($out, fn(string $a, string $b): int => $rank($a) <=> $rank($b));
        return $out;
    }

    /** Medián celých čísel (prázdný seznam = null). */
    public static function median(array $values): ?float
    {
        if ($values === []) {
            return null;
        }
        sort($values);
        $n = count($values);
        $mid = intdiv($n, 2);
        return $n % 2 === 1 ? (float)$values[$mid] : ($values[$mid - 1] + $values[$mid]) / 2;
    }

    /** Klíč pro abecední řazení bez ohledu na diakritiku a velikost písmen (bez rozšíření intl). */
    private static function sortKey(string $label): string
    {
        return strtr(mb_strtolower($label), ['á' => 'a', 'č' => 'c', 'ď' => 'd', 'é' => 'e', 'ě' => 'e', 'í' => 'i', 'ň' => 'n',
            'ó' => 'o', 'ř' => 'r', 'š' => 's', 'ť' => 't', 'ú' => 'u', 'ů' => 'u', 'ý' => 'y', 'ž' => 'z']);
    }
}
