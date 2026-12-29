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

    /** klub s menším počtem videí k PN se v přehledu videí nezobrazuje samostatně, ale jako „ostatní“ (dohoda v #128) */
    public const MIN_GROUP_VIDEOS = 5;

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

    /** typ předkladatele ve snímku u videa (reel_predkladatele.typ_predkladatele) => klíč TYPES */
    public const REEL_TYPES = ['vlada' => 'vládní', 'poslanci' => 'poslanecký', 'senat' => 'senátní', 'kraj' => 'krajský'];

    /** kdo vybral, k čemu video vznikne (reel_jobs.source); úloha bez zdroje nebo video bez úlohy = neuvedeno */
    public const PICKED_BY = ['manual' => 'clovek', 'fresh' => 'program', 'auto_pick' => 'program'];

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
     *     kluby_pn: list<array>, videa: ?array, pravidla: array}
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
            $billLaws[(int)$x['ct']] = Scorer::billLaws($x['signals']);
        }
        $byPnClub = [];
        foreach ($db->all('SELECT p.ct, p.klub, x.ai_score, x.ai_model, x.ai_json, x.signals FROM pn p
            LEFT JOIN pn_text x ON x.id_dokument = p.id_dokument') as $p) {
            $club = trim((string)$p['klub']);
            $signals = json_decode((string)($p['signals'] ?? ''), true) ?: [];
            $aiJson = json_decode((string)($p['ai_json'] ?? ''), true) ?: [];
            $byPnClub[$club !== '' ? $club : self::UNKNOWN][] = [
                'ai' => Scorer::pnAiScore($p['ai_score'], $p['ai_model'] ?? null, $config),
                'other_law' => Scorer::pnOtherLaws($signals, $aiJson, $billLaws[(int)$p['ct']] ?? null) !== [],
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
            'videa' => self::videos($db),
            'pravidla' => [
                'min_skupina_navrhy' => self::MIN_GROUP_BILLS,
                'min_skupina_pn' => self::MIN_GROUP_PN,
                'min_skupina_videa' => self::MIN_GROUP_VIDEOS,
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
        uksort($out, fn(string $a, string $b): int => self::rank($a) <=> self::rank($b));
        return $out;
    }

    /** Pořadí skupiny klubu: kluby abecedně podle popisku, na konci „napříč kluby“, „ostatní“ a „neurčeno“. */
    private static function rank(string $club): array
    {
        $order = [self::ACROSS => 1, self::OTHER => 2, self::UNKNOWN => 3];
        return [$order[$club] ?? 0, self::sortKey(self::clubLabel($club))];
    }

    /**
     * Zveřejněná videa na sociálních sítích (#128, podklady v #185): k čemu vznikla a podle klubu předkladatele
     * pozměňovacího návrhu, vedle počtu PN, které klub v období podal. Klub je ze snímku uloženého při zveřejnění
     * (reel_predkladatele, klub ke dni podání PN). Video o legislativní stopě (formát stopa) se nepočítá, netýká se
     * předkladatele. Video k víc PN z různých klubů je „napříč kluby“, video, u jehož PN klub v datech chybí,
     * „neurčeno“ (klub se nedomýšlí). Kluby s méně než MIN_GROUP_VIDEOS videi jsou „ostatní“, i s jejich PN.
     * Video smazané ze všech sítí (fb_exists, ig_exists i threads_exists = false podle /prepocet) se nepočítá, jen se
     * uvede počet; neověřené (NULL) se počítá.
     * Tabulky vlastní služba reels/ (PostgreSQL); bez nich nebo bez zveřejněného videa vrací null.
     */
    public static function videos(Db $db): ?array
    {
        try {
            $rows = $db->all("SELECT q.id, q.ct, q.published_at, j.id AS job, j.source, j.focus_pn,
                CASE WHEN COALESCE(q.fb_exists, TRUE) OR COALESCE(q.ig_exists, TRUE) OR COALESCE(q.threads_exists, TRUE) THEN 0 ELSE 1 END AS smazane
                FROM reel_queue q
                LEFT JOIN reel_jobs j ON j.id = q.set_id
                WHERE q.status = 'published' AND (q.format IS NULL OR q.format <> 'stopa')
                ORDER BY q.published_at, q.id");
            $snapshot = $db->all('SELECT reel_id, ct, pn, predmet, typ_predkladatele, klub FROM reel_predkladatele');
        } catch (\PDOException) {
            // web bez Reels (místní SQLite, hosting bez služby reels/): oddíl se nezobrazí
            return null;
        }
        $published = count($rows);
        $rows = array_values(array_filter($rows, fn(array $v): bool => (int)$v['smazane'] === 0));
        if ($rows === []) {
            return null;
        }
        $byReel = [];
        foreach ($snapshot as $r) {
            $byReel[(int)$r['reel_id']][(string)$r['predmet']][] = $r;
        }
        $clubOf = function (?string $club): string {
            $club = trim((string)$club);
            return match ($club) {
                '', 'neurceno' => self::UNKNOWN,
                'napric_kluby' => self::ACROSS,
                default => $club,
            };
        };

        $bills = array_fill_keys(array_keys(self::TYPES), 0) + [self::UNKNOWN => 0];
        $billsAcross = 0;
        $picked = ['k_navrhu' => ['clovek' => 0, 'program' => 0, 'neuvedeno' => 0], 'k_pn' => ['clovek' => 0, 'program' => 0, 'neuvedeno' => 0]];
        $pnVideos = [];
        $pnNumbers = [];
        $pnBills = [];
        foreach ($rows as $v) {
            $snap = $byReel[(int)$v['id']] ?? [];
            $isPn = $v['focus_pn'] !== null && $v['focus_pn'] !== '' && $v['focus_pn'] !== '{}';
            $by = $v['job'] === null ? 'neuvedeno' : (self::PICKED_BY[(string)$v['source']] ?? 'neuvedeno');
            $picked[$isPn ? 'k_pn' : 'k_navrhu'][$by]++;
            if (!$isPn) {
                $bill = $snap['tisk'][0] ?? null;
                $type = self::REEL_TYPES[(string)($bill['typ_predkladatele'] ?? '')] ?? self::UNKNOWN;
                $bills[$type]++;
                if ($type === 'poslanecký' && $clubOf($bill['klub'] ?? null) === self::ACROSS) {
                    $billsAcross++;
                }
                continue;
            }
            // klub videa k PN: jediný klub všech jeho PN; víc klubů = napříč kluby; chybějící klub = neurčeno
            $clubs = [];
            $unknown = ($snap['pn'] ?? []) === [];
            foreach ($snap['pn'] ?? [] as $p) {
                $club = $clubOf($p['klub'] ?? null);
                $pnNumbers[(int)$p['pn']] = true;
                if ($club === self::UNKNOWN) {
                    $unknown = true;
                } elseif ($club !== self::ACROSS) {
                    $clubs[$club] = true;
                }
            }
            $club = count($clubs) > 1 ? self::ACROSS : ($unknown || $clubs === [] ? self::UNKNOWN : (string)array_key_first($clubs));
            $pnVideos[$club] = ($pnVideos[$club] ?? 0) + 1;
            $ct = (int)$v['ct'];
            $pnBills[$ct] = ($pnBills[$ct] ?? 0) + 1;
        }

        // PN podané v celém období podle klubu (stejně jako tabulka pozměňovacích návrhů výše)
        $pnFiled = [];
        foreach ($db->all('SELECT klub, COUNT(*) AS n FROM pn GROUP BY klub') as $r) {
            $club = $clubOf($r['klub']);
            $pnFiled[$club] = ($pnFiled[$club] ?? 0) + (int)$r['n'];
        }
        $groups = [];
        foreach (array_unique(array_merge(array_keys($pnVideos), array_keys($pnFiled))) as $club) {
            $club = (string)$club;
            $special = in_array($club, [self::ACROSS, self::UNKNOWN], true);
            $key = !$special && ($pnVideos[$club] ?? 0) < self::MIN_GROUP_VIDEOS ? self::OTHER : $club;
            $groups[$key]['videi'] = ($groups[$key]['videi'] ?? 0) + ($pnVideos[$club] ?? 0);
            $groups[$key]['pn'] = ($groups[$key]['pn'] ?? 0) + ($pnFiled[$club] ?? 0);
            if ($key === self::OTHER) {
                $groups[$key]['kluby'][] = $club;
            }
        }
        uksort($groups, fn(string $a, string $b): int => self::rank($a) <=> self::rank($b));
        // podíly jen ze skupin s jedním určeným klubem: videa napříč kluby a neurčená ani PN bez klubu se nedělí
        $countable = fn(string $k): bool => !in_array($k, [self::ACROSS, self::UNKNOWN], true);
        $videoBase = array_sum(array_map(fn(string $k): int => $countable($k) ? $groups[$k]['videi'] : 0, array_keys($groups)));
        $pnBase = array_sum(array_map(fn(string $k): int => $countable($k) ? $groups[$k]['pn'] : 0, array_keys($groups)));
        $clubsOut = [];
        foreach ($groups as $club => $g) {
            $club = (string)$club;
            $others = $g['kluby'] ?? [];
            usort($others, fn(string $a, string $b): int => self::rank($a) <=> self::rank($b));
            $clubsOut[] = [
                'klub' => $club,
                'nazev' => self::clubLabel($club),
                'kluby' => array_map([Clubs::class, 'label'], $others),
                'videi' => $g['videi'],
                'podil_videi' => $countable($club) && $videoBase > 0 ? round(100 * $g['videi'] / $videoBase, 1) : null,
                'pn' => $g['pn'],
                'podil_pn' => $countable($club) && $pnBase > 0 && $g['pn'] > 0 ? round(100 * $g['pn'] / $pnBase, 1) : null,
            ];
        }

        $types = [];
        foreach (self::TYPES + [self::UNKNOWN => 'neurčeno'] as $type => $label) {
            if ($bills[$type] > 0) {
                $types[] = ['typ' => $type, 'nazev' => $label, 'videi' => $bills[$type]];
            }
        }
        arsort($pnBills);
        $topCt = (int)array_key_first($pnBills);
        $pnPeriod = $db->one('SELECT MIN(cas) AS od, MAX(cas) AS do_ FROM pn');
        $day = fn($t): ?string => $t !== null && strtotime((string)$t) !== false ? date('Y-m-d', strtotime((string)$t)) : null;
        $pnTotal = array_sum($pnVideos);
        return [
            'od' => $day($rows[0]['published_at']),
            'do' => $day($rows[count($rows) - 1]['published_at']),
            'videi' => count($rows),
            'smazanych' => $published - count($rows),
            'k_navrhu' => array_sum($bills),
            'k_pn' => $pnTotal,
            'navrhy' => $types,
            'navrhy_poslancu_napric' => $billsAcross,
            'vyber' => $picked,
            'pn_ruznych' => count($pnNumbers),
            'nejvic_k_tisku' => $pnTotal > 0 ? ['ct' => $topCt, 'videi' => $pnBills[$topCt]] : null,
            'kluby_pn' => $clubsOut,
            'zaklad_podilu_videi' => $videoBase,
            'zaklad_podilu_pn' => $pnBase,
            'pn_od' => $day($pnPeriod['od'] ?? null),
            'pn_do' => $day($pnPeriod['do_'] ?? null),
        ];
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
