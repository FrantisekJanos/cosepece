<?php
declare(strict_types=1);

namespace Hlidac;

/**
 * Zlatá sada rozborů AI (eval/rozbor/sada.json): očekávání u PN ověřených kontrolami tisků (kontrola/vysledky).
 * Kontroluje jen strukturovaná pole rozboru: rozsah závažnosti a hodnoty příznaků. Text (shrnutí, důvod) ne,
 * ten by se kontroloval křehce. Spouští bin/eval-rozbor.php.
 */
final class RozborEval
{
    public const FLAGS = ['souvisi_s_predmetem', 'zpetna_ucinnost', 'zkraceni_lhut', 'prospech_uzke_skupiny', 'zasadni_nova_uprava'];

    /** Načte případy sady; vadný soubor = výjimka (eval nesmí tiše projít nad prázdnou sadou). */
    public static function load(string $path): array
    {
        $data = json_decode((string)@file_get_contents($path), true);
        if (!is_array($data) || !is_array($data['pripady'] ?? null) || $data['pripady'] === []) {
            throw new \RuntimeException("sada $path chybí nebo nemá případy");
        }
        foreach ($data['pripady'] as $i => $case) {
            $range = $case['zavaznost'] ?? null;
            if (!is_int($case['pn'] ?? null) || !is_int($case['ct'] ?? null) || !is_array($range) || count($range) !== 2 || $range[0] > $range[1]) {
                throw new \RuntimeException("sada $path: případ $i nemá pn, ct nebo platný rozsah závažnosti");
            }
        }
        return $data['pripady'];
    }

    /** Výsledek jednoho rozboru proti očekávání: seznam neshod (prázdný = prošlo). */
    public static function check(array $result, array $case): array
    {
        $fails = [];
        $score = (int)($result['zavaznost'] ?? -1);
        [$lo, $hi] = $case['zavaznost'];
        if ($score < $lo || $score > $hi) {
            $fails[] = "závažnost $score mimo {$lo}–{$hi}";
        }
        foreach (self::FLAGS as $flag) {
            if (array_key_exists($flag, $case) && ($result[$flag] ?? null) !== $case[$flag]) {
                $fails[] = "$flag = " . json_encode($result[$flag] ?? null) . ', čekáno ' . json_encode($case[$flag]);
            }
        }
        $laws = array_map('strval', (array)($result['jine_zakony'] ?? []));
        foreach ((array)($case['jine_zakony'] ?? []) as $law) {
            if (!in_array($law, $laws, true)) {
                $fails[] = "jine_zakony bez $law";
            }
        }
        return $fails;
    }

    /**
     * Více běhů jednoho případu (model kolísá): závažnost = medián (jako opakované běhy na webu), příznak i zákon v jine_zakony = většina běhů.
     * Vrací [sloučený výsledek, neshody].
     */
    public static function checkRuns(array $results, array $case): array
    {
        $merged = $results[0] ?? [];
        $merged['zavaznost'] = AiReviewer::median(array_map(fn(array $r): int => (int)($r['zavaznost'] ?? 0), $results));
        foreach (self::FLAGS as $flag) {
            $true = count(array_filter($results, fn(array $r): bool => ($r[$flag] ?? null) === true));
            // null jen když příznak neuvedl žádný běh
            $known = array_filter($results, fn(array $r): bool => ($r[$flag] ?? null) !== null);
            $merged[$flag] = $known === [] ? null : $true * 2 > count($results);
        }
        // zákon platí, když ho uvede většina běhů (stejně jako příznaky)
        $counts = [];
        foreach ($results as $r) {
            foreach (array_unique(array_map('strval', (array)($r['jine_zakony'] ?? []))) as $law) {
                $counts[$law] = ($counts[$law] ?? 0) + 1;
            }
        }
        $merged['jine_zakony'] = array_keys(array_filter($counts, fn(int $n): bool => $n * 2 > count($results)));
        return [$merged, self::check($merged, $case)];
    }
}
