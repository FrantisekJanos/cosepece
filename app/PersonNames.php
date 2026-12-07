<?php
// Jména předkladatelů v textech pro model AI (#7): model nemá vědět, kdo návrh podal. Jména jsou v hlavičce PN
// („Pozměňovací návrh poslance Jana Nováka“), v názvu poslaneckého a senátního návrhu („Návrh poslanců …
// na vydání zákona“) i v odůvodnění. Test s prohozeným podpisem ukázal, že známé jméno posune závažnost rozboru.

declare(strict_types=1);

namespace Hlidac;

final class PersonNames
{
    public const PLACEHOLDER = '[jméno]';
    // den nasazení nahrazování jmen: rozbory starší než tento den jména vidět mohly (metodika, zmeny.php);
    // při nasazení v jiný den upravit jen tady
    public const SINCE = '2026-12-07';

    // tituly před jménem (Ing. Jan Novák) a za ním (Jan Novák, Ph.D.) zvlášť: „…, Ph.D., Mgr. Jana …“ je titul za
    // jedním jménem a před dalším. Mezery jen na řádku: konec řádku za titulem odděluje jméno od dalšího textu.
    private const PRE = '(?:Ing|Mgr|Bc|JUDr|MUDr|PhDr|RNDr|MVDr|PaedDr|ThDr|doc|prof|Dr)';
    // mezera na řádku včetně nezlomitelné (Word ji dává za tituly a iniciály: „MUDr.\u00A0Milana“)
    private const SP = '[ \t\x{00A0}]';
    private const PRE_TITLE = '(?:' . self::PRE . '\.?' . self::SP . '*)';
    private const POST_TITLE = '(?:' . self::SP . '*,?' . self::SP . '*(?:Ph\.?\s?D|Th\.?\s?D|CSc|DrSc|MBA|MPA|MSc|BSc|M\.\s?A|LL\.\s?[MB]|DiS)\.?)';
    // slova s velkým písmenem, která za „poslanců“ / „senátorů“ nejsou jméno (Evropského parlamentu, Poslanecké sněmovny)
    // a nadpisy, které mohou stát samy na řádku (Platné znění, Obecná část, Hlava …)
    private const NOT_NAME = '(?!(?:Evropsk|Parlament|Poslaneck|Sněmovn|Senát|Česk|Ústav|Vlád|Minist|Krajsk|Zastupitel'
        . '|Pozměňovac|Odůvodněn|Zdůvodněn|Důvodov|Platn|Obecn|Zvláštn|Hlav|Část|Díl|Oddíl|Příloh|Návrh|Text)\w*)';
    // slovo jména (ne titul „Ing.“), mezi slovy mezera, spojovník nebo konec řádku (jméno zalomené na konci řádku)
    private const WORD = '(?!' . self::PRE . '\.)\p{Lu}\p{Ll}+';
    private const WORD_SEP = '(?:[ \t\x{00A0}-]+\n?[ \t]*|\n[ \t]*)';
    // jméno: i víceslovné příjmení (Pivoňky Vaňkové) a iniciála křestního jména (M. Jurečky)
    private const NAME = '(?:' . self::PRE_TITLE . '*' . self::NOT_NAME . '(?:\p{Lu}\.' . self::SP . '*)?' . self::WORD
        . '(?:' . self::WORD_SEP . self::WORD . ')*' . self::POST_TITLE . '*)';
    // seznam jmen oddělených čárkou nebo „a“; uvnitř může být „a poslankyně“
    private const LIST = self::NAME . '(?:[\s\x{00A0}]*(?:,|\ba\b)[\s\x{00A0}]*(?:(?:poslan|senátor)\w*\s+)?' . self::NAME . ')*';
    // celé jméno (aspoň dvě slova s velkým písmenem) pro podpis, kde před jménem nestojí „poslanec“:
    // jedno slovo („Zpravodaj poslanec …“, „Praha“) se za jméno nepovažuje
    private const FULL_NAME = '(?:' . self::PRE_TITLE . '*' . self::NOT_NAME . self::WORD
        . '(?:' . self::WORD_SEP . self::WORD . ')+' . self::POST_TITLE . '*)';
    // podpisy pod sebou nebo vedle sebe, mezi nimi „v. r.“, čárka nebo „a“
    private const SIGNATURES = self::FULL_NAME . '(?:[ \t]*(?:v\.[ \t]*r\.)?\s*(?:,|\ba\b)?\s*' . self::FULL_NAME . ')*';

    /** Text, ve kterém jsou jména poslanců a senátorů nahrazená značkou [jméno]; ostatní text beze změny. */
    public static function redact(string $text): string
    {
        // [Pp] místo příznaku i: ten by z \p{Lu} udělal libovolné písmeno; „Poslanecká sněmovna“ se vynechá
        $patterns = [
            '~\b((?:[Pp]oslan(?!eck)\w+(?:\s+a\s+poslan\w+)?|[Ss]enátor\w*(?:\s+a\s+senátor\w*)?)[ \t]*:?)[\s\x{00A0}]+'
                . self::LIST . '~u' => '$1 ' . self::PLACEHOLDER,
            // „Pozměňovací návrh Jana Nováka k …“ / „k pozměňovacímu návrhu Huberta Langa … č. 1989“ bez slova poslanec;
            // za jmény „k“, „č.“ nebo konec řádku, aby „pozměňovací návrh Rozpočtového výboru“ zůstal
            '~([Pp]ozměňovací\w*\s+návrh\w*)[\s\x{00A0}]+' . self::LIST . '(?=[ \t]*,?\s+(?:k\b|č\.)|[ \t]*\n)~u'
                => '$1 ' . self::PLACEHOLDER,
            // „Poslanecký návrh Lucie Šafránkové, Andreje Babiše …“ (opakovaný název návrhu v textu PN)
            '~\b(Poslaneck\w+\s+návrh\w*)\s+' . self::LIST . '~u' => '$1 ' . self::PLACEHOLDER,
            // titulní strana poslaneckého návrhu: „Navrhovatelé: Andrej Babiš, Boris Šťastný, …“
            '~\b((?:Navrhovatel|Předkladatel|Předkládá)\w*[ \t]*:)\s*' . self::LIST . '~u' => '$1 ' . self::PLACEHOLDER,
            // podpis za místem a datem: „V Praze dne 6. 10. 2026 Marian Jurečka Benjamin Činčila v. r.“; měsíc i slovem
            // („13. listopadu 2026“), rok i „dne“ chybět mohou, místo data i tečky („V Praze dne ……“)
            '~(\bV\s+\p{Lu}\p{Ll}+(?:\s+dne)?\s+(?:\d{1,2}\.\s*(?:\d{1,2}\.|\p{Ll}+)(?:\s*\d{4})?|[.…]{3,}))(\s*,?\s*)'
                . self::SIGNATURES . '~u' => '$1$2' . self::PLACEHOLDER,
            // samotné podpisy na posledních řádcích (za odůvodněním): od prázdného řádku do konce textu nebo dalšího
            // prázdného řádku, jen řádky se jménem
            '~(\n[ \t]*\n[ \t]*)' . self::SIGNATURES . '(?=[ \t]*(?:v\.[ \t]*r\.)?[ \t]*(?:\n[ \t]*\n|\s*\z))~u'
                => '$1' . self::PLACEHOLDER,
            // podpis se „v. r.“ nebo funkcí za jménem: „Petr Hladík, poslanec“, „Marek Benda v. r. poslanec …“
            '~' . self::FULL_NAME . '(?=[ \t]*(?:,[ \t]*)?(?:v\.[ \t]*r\.|[Pp]oslan(?!eck)\w*\b|[Ss]enátor\w*\b))~u' => self::PLACEHOLDER,
        ];
        foreach ($patterns as $pattern => $replacement) {
            $text = (string)preg_replace($pattern, $replacement, $text);
        }
        return $text;
    }
}
