<?php
// Druh dokumentu pozměňovacího návrhu z jeho textu: běžný PN, legislativní stopa, doplnění nebo oprava jiného PN,
// zpětvzetí, dokument bez textu, nebo nejasný případ. Klasifikace je deterministická (regulární výrazy nad textem),
// bez modelu. Na webu ani ve skóre se nepoužívá; podle druhu se rozhoduje, zda autopilot Reels smí video
// k PN zveřejnit sám (jen „bezny“), nebo jde ke schválení člověkem, nebo se video nedělá vůbec.

declare(strict_types=1);

namespace Hlidac;

final class PnKind
{
    public const KINDS = ['bezny', 'stopa', 'dodatek', 'oprava', 'stazeny', 'bez_textu', 'nejasny'];

    // formule změny (novelizační věta) podle vzoru PnText::NEXT_POINT: „se“ a do 200 znaků na témže řádku sloveso
    // změny ve 3. osobě, nebo „zní:“ / „znějí:“. Sloveso v 1. osobě („doplňuji“) formuli nesplní, jinak by ji splnil
    // úvod legislativní stopy („V souladu se zákonem … doplňuji“); „se“ za „kterým/kterou/kterými“ a „jímž/jíž/jimiž“
    // také ne, jinak by ji splnil každý nadpis s titulem zákona („…, kterým se mění zákon č. …“, „…, jímž se mění …“).
    // Úsek mezi „se“ a slovesem nesmí přeskočit další „se“: jinak by předložka „se“ před titulem („v souvislosti
    // se …, kterým se mění“) nebo úvod stopy na jednom řádku s titulem dosáhly až na „mění“ z titulu. Lookbehind
    // počítá s právě jedním bílým znakem, proto signals() bílé znaky nejdřív sjednotí (normalize). Věta rozdělená
    // koncem řádku mezi „se“ a slovesem se nepozná a stejně tak věta, kde mezi „se“ a slovesem stojí citace
    // s „kterým se“; takový PN skončí v „nejasny“. Známá mez: titul se vztažným zájmenem bez „se“ („… nakládání
    // se zbraněmi, který mění zákon …“) formuli splní, předložka „se“ dosáhne až na „mění“; úsek takové zájmeno
    // záměrně nehlídá.
    public const CHANGE = '~(?<!kterým\s)(?<!kterou\s)(?<!kterými\s)(?<!jímž\s)(?<!jíž\s)(?<!jimiž\s)\bse\b(?:(?!\bse\b)[^\n]){0,200}?\b(?:mění|doplňuj(?:e|í)|vkládá|vkládají|nahrazuj(?:e|í)|zrušuj(?:e|í)|vypouští|vypouštějí|zvyšuj(?:e|í)|snižuj(?:e|í)|označuj(?:e|í)|přečíslov(?:ává|ávají|uje|ují))\b|\b(?:zní|znějí)\s*:~iu';

    // hlavička dokumentu (text před první formulí změny) se čte nejvýš do této délky (znaky)
    private const HEAD_MAX = 1500;

    private const PN_HEADING = '~^\s*Pozměňovací\s+návrh~miu';
    private const ADDENDUM_HEADING = '~^\s*(?:Doplňující\s+informace|Doplnění|Dodatek|Legislativní\s+stopa)~miu';
    private const PN_REFERENCE = '~pozměňovací\w*\s+návrh\w*\s+č\.\s?(\d+)~iu';
    private const LOBBY = '~168/2025|legislativní\s+stop~iu';
    private const CORRECTION = '~oprav|nové\s+znění|nahrazuje|revidovan|aktualizovan~iu';
    private const WITHDRAWAL = '~zpětvzetí|beru\s+zpět|bere\s+zpět|stahuj~iu';

    /**
     * Signály z textu dokumentu. Formule změny se hledá jen v textu změn (bez odůvodnění), nadpisy, odkazy na jiné
     * PN, oprava a zpětvzetí jen v hlavičce (text do první formule změny), lobbing v celém textu. Odkaz na jiný PN
     * platí, jen když ten PN patří k témuž tisku ($ctPns = čísla PN tisku) a není to vlastní číslo dokumentu.
     * Uložený text má bílé znaky tak, jak přišly z Wordu; před hledáním se sjednotí (normalize).
     *
     * @param list<int|string> $ctPns
     * @return array{ma_text: bool, zmena: bool, nadpis_pn: bool, nadpis_dodatek: bool, odkaz_pn: list<int>,
     *     lobby: bool, oprava: bool, zpetvzeti: bool}
     */
    public static function signals(string $text, int $cislo, array $ctPns): array
    {
        $text = self::normalize($text);
        $head = self::head($text);
        $ctPns = array_map('intval', $ctPns);
        $refs = [];
        preg_match_all(self::PN_REFERENCE, $head, $m);
        foreach ($m[1] as $number) {
            $number = (int)$number;
            if ($number !== $cislo && in_array($number, $ctPns, true) && !in_array($number, $refs, true)) {
                $refs[] = $number;
            }
        }
        return [
            'ma_text' => trim($text) !== '',
            'zmena' => preg_match(self::CHANGE, PnText::normativePart($text)) === 1,
            'nadpis_pn' => preg_match(self::PN_HEADING, $head) === 1,
            'nadpis_dodatek' => preg_match(self::ADDENDUM_HEADING, $head) === 1,
            'odkaz_pn' => $refs,
            'lobby' => preg_match(self::LOBBY, $text) === 1,
            'oprava' => preg_match(self::CORRECTION, $head) === 1,
            'zpetvzeti' => preg_match(self::WITHDRAWAL, $head) === 1,
        ];
    }

    /**
     * Druh dokumentu ze signálů; pravidla platí v tomto pořadí, první shoda vyhrává. Legislativní stopa i doplnění
     * odkazují na právě jeden jiný PN a nemají formuli změny; „lobby“ v odůvodnění běžného PN nevadí, protože
     * běžný PN formuli změny má. Zpětvzetí s formulí změny (stažený PN, který cituje svůj text) je nejasné:
     * nesmí projít jako běžný PN ani jako oprava.
     */
    public static function classify(array $signals): string
    {
        $zmena = !empty($signals['zmena']);
        $refs = count($signals['odkaz_pn'] ?? []);
        if (empty($signals['ma_text'])) {
            return 'bez_textu';
        }
        if (!empty($signals['zpetvzeti']) && !$zmena) {
            return 'stazeny';
        }
        if (!empty($signals['zpetvzeti']) && $zmena) {
            return 'nejasny';
        }
        if (!$zmena && $refs === 1) {
            if (!empty($signals['lobby'])) {
                return 'stopa';
            }
            if (!empty($signals['nadpis_dodatek'])) {
                return 'dodatek';
            }
        }
        if ($zmena && $refs > 0 && !empty($signals['oprava'])) {
            return 'oprava';
        }
        if ($zmena && !empty($signals['nadpis_pn'])) {
            return 'bezny';
        }
        return 'nejasny';
    }

    /**
     * Pojistka shody s ostatními údaji o PN (ne úsudek): stopa nebo doplnění, ke kterým existuje vysvětlení
     * „v praxi“, čísla dotčených zákonů nebo rozbor AI se závažností ≥ 4, se chovají jako skutečný PN, a tak
     * jsou nejasné. Běžný PN, který odkazuje na jiný PN tisku, může být stopa, která opakuje text změny; nejasný
     * je, když nemá vysvětlení „v praxi“, nebo když text zmiňuje lobbing (zákon o regulaci lobbování, legislativní
     * stopa). Vysvětlení „v praxi“ samo stopu nevyloučí, PnPractice ho píše ke každému PN s textem. Běžný PN
     * s odkazem, vysvětlením a bez zmínky o lobbingu (PN k jinému PN) zůstává běžný.
     *
     * @param list<string> $laws čísla zákonů z textu změn (pn_text.laws)
     */
    public static function verify(string $druh, ?array $praxe, array $laws, ?int $zavaznost, array $signals): string
    {
        $hasLaws = array_filter($laws, static fn($law): bool => trim((string)$law) !== '') !== [];
        if (in_array($druh, ['stopa', 'dodatek'], true) && ($praxe !== null || $hasLaws || ($zavaznost ?? 0) >= 4)) {
            return 'nejasny';
        }
        if ($druh === 'bezny' && !empty($signals['odkaz_pn']) && ($praxe === null || !empty($signals['lobby']))) {
            return 'nejasny';
        }
        return $druh;
    }

    /**
     * Druh dokumentu jen z textu (bez pojistky shody) a signály, ze kterých vyšel.
     *
     * @param list<int|string> $ctPns
     * @return array{druh: string, signaly: array}
     */
    public static function fromText(string $text, int $cislo, array $ctPns): array
    {
        $signals = self::signals($text, $cislo, $ctPns);
        return ['druh' => self::classify($signals), 'signaly' => $signals];
    }

    /**
     * Hlavička dokumentu (text před první formulí změny) po sjednocení bílých znaků; pro výpisy bin/pn-kind.php.
     */
    public static function headOf(string $text): string
    {
        return self::head(self::normalize($text));
    }

    // sjednocení bílých znaků: konce řádků na \n, řada vodorovných bílých znaků (mezera, tabulátor, nezlomitelná
    // mezera) na jednu mezeru, bez mezer kolem konce řádku; „kterým  se“ i „kterým \r\nse“ pak lookbehind v CHANGE
    // pozná. Neplatné UTF-8 zůstane beze změny (preg_replace s u vrátí null).
    private static function normalize(string $text): string
    {
        $text = preg_replace('~\r\n?~', "\n", $text) ?? $text;
        $text = preg_replace('~\h+~u', ' ', $text) ?? $text;
        return preg_replace('~ ?\n ?~', "\n", $text) ?? $text;
    }

    // hlavička: text do první formule změny, nejvýš HEAD_MAX znaků; bez formule začátek celého textu
    // (volá se se sjednoceným textem z signals())
    private static function head(string $text): string
    {
        if (preg_match(self::CHANGE, $text, $m, PREG_OFFSET_CAPTURE)) {
            $text = substr($text, 0, $m[0][1]);
        }
        return mb_substr($text, 0, self::HEAD_MAX);
    }
}
