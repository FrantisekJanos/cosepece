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

    // tituly před jménem i za ním (Ing. Jan Novák, Ph.D.)
    // mezery jen na řádku: konec řádku za titulem odděluje jméno od dalšího textu (…, Ph.D.\nk vládnímu návrhu)
    private const TITLE = '(?:(?:Ing|Mgr|Bc|JUDr|MUDr|PhDr|RNDr|MVDr|PaedDr|ThDr|doc|prof|Ph\.\s?D|CSc|MBA|LL\.\s?M|Dr|DiS)\.?[ \t]*,?[ \t]*)';
    // slova s velkým písmenem, která za „poslanců“ / „senátorů“ nejsou jméno (Evropského parlamentu, Poslanecké sněmovny)
    private const NOT_NAME = '(?!(?:Evropsk|Parlament|Poslaneck|Sněmovn|Senát|Česk|Ústav|Vlád|Minist|Krajsk|Zastupitel)\w*)';
    // jméno: slova s velkým počátečním písmenem, i víceslovné příjmení (Pivoňky Vaňkové) a jméno zalomené na konci řádku
    private const NAME = '(?:' . self::TITLE . '*' . self::NOT_NAME . '\p{Lu}\p{Ll}+(?:(?:[ \t\x{00A0}-]+\n?[ \t]*|\n[ \t]*)\p{Lu}\p{Ll}+)*(?:[ \t]*,?[ \t]*' . self::TITLE . ')*)';
    // seznam jmen oddělených čárkou nebo „a“; uvnitř může být „a poslankyně“
    private const LIST = self::NAME . '(?:\s*(?:,|\ba\b)\s*(?:(?:poslan|senátor)\w*\s+)?' . self::NAME . ')*';
    // celé jméno (aspoň dvě slova s velkým písmenem) pro podpis, kde před jménem nestojí „poslanec“:
    // jedno slovo („Zpravodaj poslanec …“, „Praha“) se za jméno nepovažuje
    private const FULL_NAME = '(?:' . self::TITLE . '*' . self::NOT_NAME . '\p{Lu}\p{Ll}+(?:(?:[ \t\x{00A0}-]+\n?[ \t]*|\n[ \t]*)\p{Lu}\p{Ll}+)+(?:[ \t]*,?[ \t]*' . self::TITLE . ')*)';
    // podpisy pod sebou nebo vedle sebe, mezi nimi „v. r.“, čárka nebo „a“
    private const SIGNATURES = self::FULL_NAME . '(?:[ \t]*(?:v\.[ \t]*r\.)?\s*(?:,|\ba\b)?\s*' . self::FULL_NAME . ')*';

    /** Text, ve kterém jsou jména poslanců a senátorů nahrazená značkou [jméno]; ostatní text beze změny. */
    public static function redact(string $text): string
    {
        // [Pp] místo příznaku i: ten by z \p{Lu} udělal libovolné písmeno; „Poslanecká sněmovna“ se vynechá
        $patterns = [
            '~\b([Pp]oslan(?!eck)\w+(?:\s+a\s+poslan\w+)?|[Ss]enátor\w*(?:\s+a\s+senátor\w*)?)\s+' . self::LIST . '~u' => '$1 ' . self::PLACEHOLDER,
            // „Pozměňovací návrh Jana Nováka k …“ bez slova poslanec
            '~(Pozměňovací\s+návrh)\s+' . self::LIST . '(?=\s+k\b)~u' => '$1 ' . self::PLACEHOLDER,
            // titulní strana poslaneckého návrhu: „Navrhovatelé: Andrej Babiš, Boris Šťastný, …“
            '~\b((?:Navrhovatel|Předkladatel)\w*[ \t]*:)\s*' . self::LIST . '~u' => '$1 ' . self::PLACEHOLDER,
            // podpis za místem a datem: „V Praze dne 6. 10. 2026 Marian Jurečka Benjamin Činčila v. r.“
            '~(\bV\s+\p{Lu}\p{Ll}+\s+dne\s+\d{1,2}\.\s*\d{1,2}\.\s*\d{4})(\s*,?\s*)' . self::SIGNATURES . '~u' => '$1$2' . self::PLACEHOLDER,
            // podpis se „v. r.“ nebo funkcí za jménem: „Petr Hladík, poslanec“, „Marek Benda v. r. poslanec …“
            '~' . self::FULL_NAME . '(?=[ \t]*(?:,[ \t]*)?(?:v\.[ \t]*r\.|[Pp]oslan(?!eck)\w*\b|[Ss]enátor\w*\b))~u' => self::PLACEHOLDER,
        ];
        foreach ($patterns as $pattern => $replacement) {
            $text = (string)preg_replace($pattern, $replacement, $text);
        }
        return $text;
    }
}
