<?php
// Vyváženost (#128): jak se skóre rozkládá podle typu předkladatele a podle klubu předkladatele. Klub ani jméno
// do skóre nevstupují; tady slouží jen k zobrazení a ke kontrole, že pravidla nikoho nezvýhodňují. Počítá se
// živě z databáze, stejná čísla vydává api.php?vyvazenost=1. Zásady zobrazení (dohoda v #128): kluby abecedně,
// skupiny s méně než MIN_GROUP položkami dohromady jako „ostatní“, návrhy poslanců z více klubů „napříč kluby“.

declare(strict_types=1);

namespace Hlidac;

final class Balance
{
    /** skupina s menším počtem návrhů (nebo PN) se nezobrazuje samostatně, ale jako „ostatní“ */
    public const MIN_GROUP = 5;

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

    /** zvláštní skupiny klubů (klíče, které nejsou zkratkou klubu) */
    public const ACROSS = 'napric';
    public const OTHER = 'ostatni';

    /**
     * Celý přehled: předkladatelé podle typu, poslanecké návrhy podle klubu a pozměňovací návrhy podle klubu.
     * Pole mají české klíče, protože je beze změny vydává API.
     *
     * @return array{predkladatele: list<array>, kluby_navrhy: list<array>, kluby_pn: list<array>, pravidla: array}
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
            $byType[$type][] = $score;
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
            $scores = $byType[$type] ?? [];
            $types[] = [
                'typ' => $type,
                'nazev' => $label,
                'navrhu' => count($scores),
                'median_skore' => self::median($scores),
                'zavazne' => count(array_filter($scores, fn(int $s): bool => Scorer::level($s, $config) === Scorer::LEVEL_MAJOR)),
                'pozor' => count(array_filter($scores, fn(int $s): bool => Scorer::level($s, $config) === Scorer::LEVEL_WATCH)),
            ];
        }

        $clubs = [];
        foreach (self::group($byClub) as $club => $rows) {
            $avg = [];
            foreach (array_keys(self::SIGNALS) as $key) {
                $avg[$key] = round(array_sum(array_map(fn(array $r): int => $r['points'][$key], $rows)) / count($rows), 1);
            }
            $clubs[] = [
                'klub' => $club,
                'nazev' => self::clubLabel($club),
                'navrhu' => count($rows),
                'do_2_cteni' => count(array_filter($rows, fn(array $r): bool => $r['progressed'])),
                'median_skore' => self::median(array_column($rows, 'score')),
                'prumer_bodu' => $avg,
            ];
        }

        $aiMin = (int)$w['pn_flag_ai_min'];
        $byPnClub = [];
        foreach ($db->all('SELECT p.klub, x.ai_score, x.signals FROM pn p LEFT JOIN pn_text x ON x.id_dokument = p.id_dokument') as $p) {
            $club = trim((string)$p['klub']);
            $signals = json_decode((string)($p['signals'] ?? ''), true) ?: [];
            $byPnClub[$club !== '' ? $club : self::OTHER][] = [
                'ai' => $p['ai_score'] !== null ? (int)$p['ai_score'] : null,
                'other_law' => !empty($signals['other_laws']),
            ];
        }
        $pn = [];
        foreach (self::group($byPnClub) as $club => $rows) {
            $pn[] = [
                'klub' => $club,
                'nazev' => self::clubLabel($club),
                'pn' => count($rows),
                'posouzeno_ai' => count(array_filter($rows, fn(array $r): bool => $r['ai'] !== null)),
                'ai_nalez' => count(array_filter($rows, fn(array $r): bool => $r['ai'] !== null && $r['ai'] >= $aiMin)),
                'prilepek' => count(array_filter($rows, fn(array $r): bool => $r['other_law'])),
            ];
        }

        return [
            'predkladatele' => $types,
            'kluby_navrhy' => $clubs,
            'kluby_pn' => $pn,
            'pravidla' => [
                'min_skupina' => self::MIN_GROUP,
                'body_pripominky_postupuje' => (int)$w['mp_bill'],
                'body_pripominky_nepostupuje' => (int)$w['mp_bill_early'],
                'ai_nalez_od' => $aiMin,
                'skupiny_signalu' => array_map(fn(array $s): array => ['nazev' => $s[0], 'duvody' => $s[1]], self::SIGNALS),
            ],
        ];
    }

    /**
     * Skupina poslaneckého návrhu podle klubu: klub prvního předkladatele ke dni předložení; návrh poslanců z více
     * klubů „napříč kluby“; neurčený klub mezi „ostatní“. $clubs = tisky.navrhovatel_klub (kluby jmenovaných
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
        return $first !== '' ? $first : self::OTHER;
    }

    /** Popisek skupiny klubu na webu. */
    public static function clubLabel(string $club): string
    {
        return match ($club) {
            self::ACROSS => 'napříč kluby',
            self::OTHER => 'ostatní',
            default => Clubs::label($club),
        };
    }

    /**
     * Malé skupiny (pod MIN_GROUP) sloučí do „ostatní“ a seřadí: kluby abecedně podle popisku, na konci „napříč
     * kluby“ a „ostatní“. „Napříč kluby“ zůstává samostatně i jako malá skupina.
     *
     * @param array<string, list<array>> $groups
     * @return array<string, list<array>>
     */
    public static function group(array $groups): array
    {
        $out = [];
        foreach ($groups as $club => $rows) {
            $club = (string)$club;
            $key = $club !== self::ACROSS && count($rows) < self::MIN_GROUP ? self::OTHER : $club;
            $out[$key] = array_merge($out[$key] ?? [], $rows);
        }
        $rank = fn(string $k): array => [$k === self::ACROSS ? 1 : ($k === self::OTHER ? 2 : 0), self::sortKey(self::clubLabel($k))];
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
        $ascii = strtr(mb_strtolower($label), ['á' => 'a', 'č' => 'c', 'ď' => 'd', 'é' => 'e', 'ě' => 'e', 'í' => 'i', 'ň' => 'n',
            'ó' => 'o', 'ř' => 'r', 'š' => 's', 'ť' => 't', 'ú' => 'u', 'ů' => 'u', 'ý' => 'y', 'ž' => 'z']);
        return $ascii;
    }
}
