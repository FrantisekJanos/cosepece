<?php
// Jména předkladatelů v textech pro model AI (#7): model nemá vědět, kdo návrh podal. Jména jsou v hlavičce PN
// („Pozměňovací návrh poslance Jana Nováka“), v názvu poslaneckého a senátního návrhu („Návrh poslanců …
// na vydání zákona“) i v odůvodnění. Test s prohozeným podpisem ukázal, že známé jméno posune závažnost rozboru.

declare(strict_types=1);

namespace Hlidac;

final class PersonNames
{
    public const PLACEHOLDER = '[jméno]';

    // tituly před jménem i za ním (Ing. Jan Novák, Ph.D.)
    // mezery jen na řádku: konec řádku za titulem odděluje jméno od dalšího textu (…, Ph.D.\nk vládnímu návrhu)
    private const TITLE = '(?:(?:Ing|Mgr|Bc|JUDr|MUDr|PhDr|RNDr|MVDr|PaedDr|ThDr|doc|prof|Ph\.\s?D|CSc|MBA|LL\.\s?M|Dr|DiS)\.?[ \t]*,?[ \t]*)';
    // slova s velkým písmenem, která za „poslanců“ / „senátorů“ nejsou jméno (Evropského parlamentu, Poslanecké sněmovny)
    private const NOT_NAME = '(?!(?:Evropsk|Parlament|Poslaneck|Sněmovn|Senát|Česk|Ústav|Vlád|Minist|Krajsk|Zastupitel)\w*)';
    // jméno: slova s velkým počátečním písmenem, i víceslovné příjmení (Pivoňky Vaňkové) a jméno zalomené na konci řádku
    private const NAME = '(?:' . self::TITLE . '*' . self::NOT_NAME . '\p{Lu}\p{Ll}+(?:(?:[ \t\x{00A0}-]+\n?[ \t]*|\n[ \t]*)\p{Lu}\p{Ll}+)*(?:[ \t]*,?[ \t]*' . self::TITLE . ')*)';
    // seznam jmen oddělených čárkou nebo „a“; uvnitř může být „a poslankyně“
    private const LIST = self::NAME . '(?:\s*(?:,|\ba\b)\s*(?:(?:poslan|senátor)\w*\s+)?' . self::NAME . ')*';

    /** Text, ve kterém jsou jména poslanců a senátorů nahrazená značkou [jméno]; ostatní text beze změny. */
    public static function redact(string $text): string
    {
        // [Pp] místo příznaku i: ten by z \p{Lu} udělal libovolné písmeno; „Poslanecká sněmovna“ se vynechá
        $patterns = [
            '~\b([Pp]oslan(?!eck)\w+(?:\s+a\s+poslan\w+)?|[Ss]enátor\w*(?:\s+a\s+senátor\w*)?)\s+' . self::LIST . '~u',
            // „Pozměňovací návrh Jana Nováka k …“ bez slova poslanec
            '~(Pozměňovací\s+návrh)\s+' . self::LIST . '(?=\s+k\b)~u',
        ];
        foreach ($patterns as $pattern) {
            $text = (string)preg_replace($pattern, '$1 ' . self::PLACEHOLDER, $text);
        }
        return $text;
    }
}
