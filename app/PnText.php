<?php
// Stažení textu pozměňovacích návrhů (Word ze stránky sněmovního dokumentu) a pravidlová analýza:
// přílepek (PN mění jiný zákon než návrh), rozsah, nové paragrafy, zpětné použití a změny lhůt vymáhání.

declare(strict_types=1);

namespace Hlidac;

use RuntimeException;
use ZipArchive;

final class PnText
{
    // ukládá se jen začátek textu PN (jako TiskText::STORED_MAX; hledání si delší dokument stáhne celý)
    public const STORED_MAX = 200000;

    public function __construct(private Db $db, private array $config)
    {
    }

    public function run(): array
    {
        $cfg = $this->config['pn_text'] ?? [];
        if (empty($cfg['enabled'])) {
            return ['fetched' => 0, 'errors' => 0];
        }
        $limit = (int)($cfg['per_run'] ?? 40);
        $obdobi = (int)$this->db->getMeta('obdobi_cislo', '10');

        // PN k tiskům, které ještě nejsou zákonem; přednost mají PN, které ještě nebyly v upozornění, pak nejnovější.
        // Neúspěšné stažení (chyba sítě, chybějící Word) se zkusí znovu po retry_hours, až po nových textech.
        $retryBefore = date('Y-m-d H:i:s', time() - 3600 * max(1, (int)($cfg['retry_hours'] ?? 24)));
        $rows = $this->db->all(
            "SELECT p.*, t.zakony FROM pn p
             LEFT JOIN pn_text x ON x.id_dokument = p.id_dokument
             LEFT JOIN pn_seen s ON s.id_dokument = p.id_dokument
             JOIN tisky t ON t.ct = p.ct
             WHERE t.faze <> ? AND (x.id_dokument IS NULL
                OR (x.error IS NOT NULL AND (x.text IS NULL OR x.text = '') AND x.fetched_at < ?))
             ORDER BY CASE WHEN x.id_dokument IS NULL THEN 0 ELSE 1 END,
                CASE WHEN s.id_dokument IS NULL THEN 0 ELSE 1 END, p.cas DESC
             LIMIT " . $limit,
            ['Vyhlášeno', $retryBefore]
        );

        $stats = ['fetched' => 0, 'errors' => 0];
        foreach ($rows as $row) {
            try {
                $docxUrl = $this->findDocxUrl((int)$row['cislo'], $obdobi);
                $text = $docxUrl !== null ? self::docxToText(Http::get($docxUrl)) : '';
                $analysis = self::analyze($text, array_filter(explode(',', (string)$row['zakony'])), $this->config);
                $this->save($row, $docxUrl, $text, $analysis, $docxUrl === null ? 'Dokument nemá verzi ve Wordu' : null);
                $stats['fetched']++;
            } catch (\Throwable $ex) {
                $this->save($row, null, '', ['chars' => 0, 'laws' => [], 'signals' => [], 'score' => 0], $ex->getMessage());
                $stats['errors']++;
            }
            usleep(300_000); // šetrně k serveru psp.cz
        }
        return $stats;
    }

    private function findDocxUrl(int $cislo, int $obdobi): ?string
    {
        // na stránce dokumentu je odkaz <span class="file docx"><a href="/sqw/text/orig2.sqw?idd=...">
        $base = 'https://www.psp.cz';
        $html = Http::get($base . '/sqw/sd.sqw?cd=' . $cislo . '&o=' . $obdobi);
        $html = iconv('CP1250', 'UTF-8//IGNORE', $html) ?: $html;
        if (preg_match('~class="file docx"><a href="(/sqw/text/orig2\.sqw\?idd=\d+)"~', $html, $m)) {
            return $base . html_entity_decode($m[1]);
        }
        return null;
    }

    // strop rozbalené velikosti částí DOCX: stažený soubor má nejvýš 20 MB (Http::get), ale po rozbalení může mít
    // řádově víc a vyčerpaná paměť je fatální chyba, která by synchronizaci shodila na stejném dokumentu při každém
    // běhu. Největší skutečné návrhy mají word/document.xml v jednotkách MB.
    private const DOCX_XML_MAX = 50_000_000;
    private const DOCX_AUX_MAX = 10_000_000;

    /** $maxXml = strop rozbalené velikosti word/document.xml v bajtech (jiný než výchozí jen v testech). */
    public static function docxToText(string $binary, int $maxXml = self::DOCX_XML_MAX): string
    {
        // text z word/document.xml: odstavce na řádky, značky pryč
        $tmp = tempnam(sys_get_temp_dir(), 'pn');
        file_put_contents($tmp, $binary);
        $zip = new ZipArchive();
        if ($zip->open($tmp) !== true) {
            @unlink($tmp);
            throw new RuntimeException('Soubor není platný DOCX');
        }
        try {
            $xml = self::zipPart($zip, 'word/document.xml', $maxXml);
            if ($xml === null) {
                throw new RuntimeException('Dokument je po rozbalení příliš velký (word/document.xml nad ' . round($maxXml / 1_000_000, 1) . ' MB)');
            }
            // číslování je jen doplněk: příliš velké pomocné části se vynechají a text se zpracuje bez čísel bodů
            $numbering = new DocxNumbering(self::zipPart($zip, 'word/numbering.xml', self::DOCX_AUX_MAX) ?? '',
                self::zipPart($zip, 'word/styles.xml', self::DOCX_AUX_MAX) ?? '');
        } finally {
            $zip->close();
            @unlink($tmp);
        }
        // sledované změny: smazaný a přesunutý-odsud text do znění nepatří (#2 bod 9). Když regulární výraz na velkém
        // dokumentu selže (limit PCRE), smazaný text by ve znění zůstal a citoval by se jako platný: raději chyba
        foreach (['~<w:(del|moveFrom)\b[^>]*/>|<w:(del|moveFrom)\b[^>]*>.*?</w:\2>~s', '~<w:delText\b[^>]*>.*?</w:delText>~s'] as $deleted) {
            $xml = preg_replace($deleted, '', $xml);
            if ($xml === null) {
                throw new RuntimeException('Dokument se nepodařilo zpracovat (sledované změny, limit regulárních výrazů)');
            }
        }
        if (!$numbering->isEmpty()) {
            // automatické číslování („15.“, „a)“) není v textu odstavce, doplní se před něj (#254, bod 2)
            $xml = preg_replace_callback('~<w:p(?:\s[^>]*[^/>])?>.*?</w:p>~s', function (array $m) use ($numbering): string {
                $label = $numbering->label($m[0]);
                if ($label === '' || trim(strip_tags($m[0])) === '') {
                    return $m[0];
                }
                return (string)preg_replace('~^(<w:p\b[^>]*>(?:\s*<w:pPr\b[^>]*>.*?</w:pPr>)?)~s', '${1}' . htmlspecialchars($label, ENT_XML1) . "\t", $m[0], 1);
            }, $xml) ?? $xml;
        }
        $xml = str_replace(['</w:p>', '<w:tab/>', '<w:br/>'], ["\n", "\t", "\n"], $xml);
        $text = html_entity_decode(strip_tags($xml), ENT_QUOTES | ENT_XML1, 'UTF-8');
        return trim(preg_replace("~\n{3,}~", "\n\n", $text) ?? $text);
    }

    /**
     * Část archivu DOCX jako text: '' když v archivu není, null když je po rozbalení větší než $max (velikost se čte
     * z hlavičky archivu a čtení je navíc omezené, takže nepravdivá hlavička strop neobejde).
     */
    private static function zipPart(ZipArchive $zip, string $name, int $max): ?string
    {
        $stat = $zip->statName($name);
        if ($stat === false) {
            return '';
        }
        if ((int)$stat['size'] > $max) {
            return null;
        }
        $data = $zip->getFromName($name, $max + 1);
        if ($data === false) {
            return '';
        }
        return strlen($data) > $max ? null : $data;
    }

    // nadpis odůvodnění / důvodové zprávy na samostatném řádku; může být číslovaný („II. Odůvodnění“ za „I. Text
    // pozměňovacího návrhu“), jinak by se odůvodnění počítalo do textu změn (délka, rozsáhlý PN, čísla zákonů pro
    // přílepek, text pro rozbor AI)
    // (kontroly tisků, #254: „Odůvodnění pozměňovacího návrhu:“, „Část II — Odůvodnění“, „II. Odůvodnění (Důvodová
    // zpráva)“, „Odůvodnění pozměňovacího návrhu č. 1“ u dvou PN v jednom dokumentu). Podnadpis „Odůvodnění krytí“
    // nebo „Odůvodnění k bodu 1“ nadpisem není, stojí až uvnitř odůvodnění.
    private const JUSTIFICATION_HEAD = '~^\s*(?:(?:Část\s+)?(?:[IVX]{1,4}|\d{1,2}|[A-D])(?:\.|\s*[—–-])\s*|[—–-]\s*)?'
        . '(Odůvodnění|Zdůvodnění|O\s*d\s*ů\s*v\s*o\s*d\s*n\s*ě\s*n\s*í|D\s*ů\s*v\s*o\s*d\s*o\s*v\s*á\s+z\s*p\s*r\s*á\s*v\s*a)'
        . '(?:[ \t]+(?:pozměňovacího[ \t]+)?návrhu(?:[ \t]+č\.[ \t]*\d{1,3})?|[ \t]+pozměňovacích[ \t]+návrhů|[ \t]+k[ \t]+pozměňovacímu[ \t]+návrhu|[ \t]+\(důvodová[ \t]+zpráva\))?'
        . '\s*:?\s*(?:\[[.…]+\])?\s*$~mui';

    // začátek dalšího bodu PN v textu mezi dvěma nadpisy „Odůvodnění“ (PN s odůvodněním za každým bodem):
    // číslovaný bod („2.“, „3.	V části první…“), další PN v témže dokumentu („Pozměňovací návrh č. 2“) nebo
    // novelizační věta („V části první se za bod 12 přidává…“, „Za čl. I se vkládá…“)
    private const NEXT_POINT = '~^[ \t]*(?:\d{1,3}\.[ \t]*(?:$|\t|(?:V|Ve|Za|Do|Na|Před|Dosavadní|Část|Čl\.|§|Body?|Slova|Text|Příloha)\b)'
        . '|Pozměňovací\s+návrh\s+č\.'
        . '|(?:V|Ve|Za|Před)\s+(?:části|čl\.|článku|§|bodě|bod|novelizačním|pozměňovacím|zákoně|příloze|odstavci|odst\.)\b'
        . '[^\n]{0,200}?\bse\b[^\n]{0,80}?\b(?:vkládá|vkládají|nahrazuj\w*|zrušuj\w*|vypouštěj\w*|vypouští|doplňuj\w*|mění|označuj\w*|přidává|přidávají|přečíslov\w*|zní|znějí))~mu';

    public static function normativePart(string $text): string
    {
        return self::sections($text)[0];
    }

    /**
     * Text dokumentu rozdělený na text změn a odůvodnění (bez nadpisů). Bez nadpisu je celý text textem změn.
     *
     * PN s odůvodněním za každým bodem („1. … Odůvodnění: … 2. … Odůvodnění: …“): úsek mezi dvěma nadpisy
     * „Odůvodnění“ je odůvodnění předchozího bodu a od začátku dalšího bodu (NEXT_POINT) text změn. Za posledním
     * nadpisem je jen odůvodnění. Platí jen pro nadpisy „Odůvodnění“ a „Zdůvodnění“: důvodová zpráva návrhu zákona
     * se dál dělí na prvním nadpisu, jinak by se zvláštní část („K bodu 1: V § 5 se vkládá…“) brala jako text změn.
     *
     * @return array{0: string, 1: string}
     */
    public static function sections(string $text): array
    {
        if (!preg_match_all(self::JUSTIFICATION_HEAD, $text, $heads, PREG_OFFSET_CAPTURE)) {
            return [$text, ''];
        }
        $first = $heads[0][0];
        $normative = (string)substr($text, 0, $first[1]);
        $isPn = fn(string $head): bool => !preg_match('~D\s*ů\s*v\s*o\s*d\s*o\s*v\s*á~ui', $head);
        if (count($heads[0]) === 1 || !$isPn($first[0])) {
            return [$normative, self::withoutHead((string)substr($text, $first[1]))];
        }
        $points = [];
        $justification = [];
        $n = count($heads[0]);
        for ($i = 0; $i < $n; $i++) {
            $from = $heads[0][$i][1] + strlen($heads[0][$i][0]);
            $to = $i + 1 < $n ? $heads[0][$i + 1][1] : strlen($text);
            $chunk = (string)substr($text, $from, $to - $from);
            // úsek před dalším nadpisem „Odůvodnění“ končí dalším bodem; za posledním nadpisem je jen odůvodnění
            if ($i + 1 < $n && $isPn($heads[0][$i + 1][0]) && preg_match(self::NEXT_POINT, $chunk, $m, PREG_OFFSET_CAPTURE)) {
                $points[] = (string)substr($chunk, $m[0][1]);
                $chunk = (string)substr($chunk, 0, $m[0][1]);
            }
            $justification[] = trim($chunk);
        }
        if ($points === []) {
            return [$normative, self::withoutHead((string)substr($text, $first[1]))];
        }
        return [rtrim($normative) . "\n\n" . implode("\n\n", array_map('trim', $points)),
            implode("\n\n", array_filter($justification, fn(string $j): bool => $j !== ''))];
    }

    // odůvodnění bez prvního řádku (nadpisu)
    private static function withoutHead(string $rest): string
    {
        return trim((string)preg_replace('~^[^\n]*\n?~u', '', ltrim($rest, "\n"), 1));
    }

    public static function sentences(string $text): array
    {
        // rozdělení na věty; Word mívá celý odstavec (i několik bodů novely) na jednom řádku
        $out = [];
        foreach (preg_split("~\n+~u", $text) ?: [] as $line) {
            $line = trim(preg_replace('~\s+~u', ' ', $line) ?? $line);
            // konec věty: . ; nebo uzavírací uvozovka, za nimi velké písmeno, uvozovka nebo číslo bodu („15. V § …“)
            foreach (preg_split('~(?<=[.;“])\s+(?=[„"(]?\p{Lu}|\d+\.\s)~u', $line) ?: [] as $sentence) {
                $sentence = trim($sentence);
                if ($sentence !== '') {
                    $out[] = $sentence;
                }
            }
        }
        return $out;
    }

    public static function procedureSignals(string $normative): array
    {
        // věty s typickými procedurálními riziky; vrací doslovné citace pro web a pro AI.
        // retro_deadline = zpětné použití přímo u lhůty, vymáhání nebo kontroly (body ve skóre jen za tento signál)
        $retro = [];
        $deadline = [];
        $retroDeadline = [];
        $deadlineTopic = '~(?:lhůt|promlč|preklu|zánik|vymáh|vrácení|odvod|kontrol|sankc|pokut|porušení\s+rozpočtové\s+kázně)~ui';
        foreach (self::sentences($normative) as $sentence) {
            if (mb_strlen($sentence) > 800) {
                continue;
            }
            // nové pravidlo se výslovně použije i na situace vzniklé před účinností
            // „přede dnem nabytí účinnosti“, i s přivlastněním („nabytí jejich účinnosti“, PN 2075)
            $before = '(?:před(?:e)?\s+dnem\s+nabytí\s+(?:(?:její|jeho|jejich|této|tohoto)\s+)?účinnosti|před\s+účinností)';
            $isRetro = preg_match('~\bi\s+(?:tehdy|v\s+případech?|na\s+(?:případy|řízení|nároky|platby|dotace|práva|povinnosti))\b[^.]{0,300}?' . $before . '~ui', $sentence)
                // „… se vztahuje / použije / uplatní i na hospodaření (jednání, období …) přede dnem nabytí účinnosti“ (PN 627),
                // „… se použijí také při posuzování přestupků spáchaných přede dnem nabytí jejich účinnosti“ (PN 2075, #255)
                || preg_match('~\b(?:vztahuj|použij|uplatn|aplikuj)\w*\s+(?:se\s+)?(?:i\s+na|(?:také|též|rovněž)\s+(?:na|při|pro|u))\b[^.]{0,300}?' . $before . '~ui', $sentence)
                || (preg_match('~\bzpětn(?:ě|á|é|ou)\s+(?:účinnost|použi)~ui', $sentence) && !self::negatesRetro($sentence));
            // změna lhůty pro vymáhání, kontrolu, promlčení nebo prekluzi (počet let/měsíců ve stejné větě)
            $isDeadline = preg_match('~(?:lhůt|promlč|preklu|nejpozději\s+do|zanik(?:á|ne)\s+(?:nárok|právo|odpovědnost))~ui', $sentence)
                && preg_match('~\b\d+\s+(?:let|roků|rok[uy]?|měsíců)\b~u', $sentence)
                && preg_match('~(?:vrácení|odvod|vymáh|kontrol|řízení|sankc|pokut|porušení\s+rozpočtové\s+kázně|přestup|promlč|preklu)~ui', $sentence);
            if ($isRetro) {
                $retro[] = mb_substr($sentence, 0, 500);
                if (preg_match($deadlineTopic, $sentence)) {
                    $retroDeadline[] = mb_substr($sentence, 0, 500);
                }
            }
            if ($isDeadline) {
                $deadline[] = mb_substr($sentence, 0, 500);
            }
        }
        $out = [];
        foreach (['retro' => $retro, 'deadline' => $deadline, 'retro_deadline' => $retroDeadline] as $key => $list) {
            if ($list !== []) {
                $out[$key] = array_slice(array_values(array_unique($list)), 0, 5);
            }
        }
        return $out;
    }

    // slova, kterými novelizační věta označuje místo v zákoně („§ 13 odst. 1 písm. a)“, „položce 18 bodu 2 přílohy k“,
    // „čl. XII bodě 1“, „konci textu § 33a“); žádné z nich není sloveso ani „podle“
    private const PLACE = '(?:§{1,2}\s*\d+[a-z]{0,3}|odst\.\s*\d+[a-z]?|písm\.\s*[a-z]{1,2}\)|čl\.\s*(?:[IVXLC]+|\d+)|č\.\s*\d+|\d+[a-z]{0,3}|[a-z]{1,2}\)'
        . '|odstavc\w+|písmen\w*|bod(?:u|ě|ech|y|ů)?|vět\w+|část\w*|hlav\w+|položce|položky|příloze|přílohy|konci|textu|nadpisu|úvodní|ustanovení'
        . '|první|druh[éý]|třetí|(?:čtvrt|pát|šest|sedm|osm|devát|desát)[éý]|posledn\w+|a|až|nebo|v|k)';

    public static function lawsIn(string $normative): array
    {
        // zákony, které text výslovně mění: „V zákoně č. X/YYYY Sb.“, „V příloze k zákonu č. X/YYYY Sb.“
        // a „Zákon č. X/YYYY Sb., … se mění“ / „Příloha k zákonu č. X/YYYY Sb., … se mění“
        preg_match_all('~V\s+(?:zákoně|příloze\s+k\s+zákonu)\s+č\.\s*(\d+/\d{4})\s*Sb\.~u', $normative, $m1);
        // novelizační věta začínající ustanovením: „V § 13 odst. 1 písm. a) zákona č. 2/1969 Sb., … se …“,
        // „Za § 107 zákona č. …“, „V § 296 odst. 1 a v § 297 zákona č. …“, „Na konci textu § 33a zákona č. …“, u novely
        // novely „V čl. XII bodě 1 zákona č. 270/2025 Sb., kterým se mění …, se …“ (PN 1719, #255) a u sazebníku
        // „V položce 18 bodu 2 přílohy k zákonu č. 549/1991 Sb., …“ (PN 2003, #292);
        // velké písmeno na začátku odliší odkaz uvnitř věty („uvedená v § 5 zákona č. …“) a mezi předložkou a zákonem
        // smí být jen slova, která označují místo v zákoně, takže „V řízení podle § 5 zákona č. …“ změnou není
        $cnr = '(?:České\s+národní\s+rady\s+)?';
        preg_match_all('~\b(?:V|Za|Před|Na|Do)\s+(?:' . self::PLACE . '(?:\s*,)?\s+){1,40}(?:ústavního\s+)?zákon[au]\s+' . $cnr
            . 'č\.\s*(\d+/\d{4})\s*Sb\.~u', $normative, $m3);
        // úsek mezi číslem zákona a „se mění“ bývá výčet novel („ve znění zákona č. …“) dlouhý tisíce znaků (#235);
        // nesmí ale přejít do další věty, dalšího článku, části ani další novelizační věty.
        // Čárka za „Sb.“ někdy chybí („Zákon č. 269/1994 Sb. o rejstříku trestů … se mění takto“, PN 926) a starší
        // zákony se jmenují „Zákon České národní rady č. …“ (PN 1446) (#255)
        $stop = '(?:[.;:]\s+(?!Sb\.)\p{Lu}|\n\s*\n|\n\s*(?:Čl\.|ČÁST|Část\s|Zákon\s+' . $cnr . 'č\.|Příloha\s+k\s+zákonu|V\s+zákoně|V\s+příloze|\d+\.\s))';
        $found = preg_match_all('~(?:Zákon|Ústavní\s+zákon|Příloha\s+k\s+zákonu)\s+' . $cnr . 'č\.\s*(\d+/\d{4})\s*Sb\.(?:[,\s](?:(?!' . $stop . ').)*?)?\s*se\s+(?:mění|doplňuje)~su',
            $normative, $m2);
        if ($found === false) {
            // limit PCRE u extrémně dlouhého úseku: aspoň krátký tvar na jednom řádku jako dřív
            preg_match_all('~(?:Zákon|Ústavní\s+zákon|Příloha\s+k\s+zákonu)\s+' . $cnr . 'č\.\s*(\d+/\d{4})\s*Sb\.,?[^\n]{0,400}?se\s+(?:mění|doplňuje)~u', $normative, $m2);
        }
        // věta bez předložky: „§ 124a zákona č. 280/2009 Sb., daňový řád, …, se zrušuje.“ (PN 2112, #292), „Ustanovení § 16
        // zákona č. 46/2000 Sb., …, se … zrušuje“. Jen na začátku řádku a se slovesem změny v téže větě mimo uvozovky:
        // stejně začíná poznámka pod čarou („28) § 113f odst. 1 zákona č. 372/2011 Sb., …“) i přechodné ustanovení
        // („§ 10a odst. 4 zákona č. 456/2011 Sb., …, se … nepoužije“).
        $rest = '(?:(?!' . $stop . ')[^„“])*?';
        preg_match_all('~^\h*(?:\d+\.\s*)?(?:Ustanovení\s+)?(?=§)(?:' . self::PLACE . '(?:\s*,)?\s+){1,40}(?:ústavního\s+)?zákona\s+' . $cnr
            . 'č\.\s*(\d+/\d{4})\s*Sb\.' . $rest . '\s(?:se\s' . $rest . '\b(?:zrušuj|mění|nahrazuj|doplňuj|vklád)|zní:|znějí:)~mu', $normative, $m5);
        // změna názvu projednávaného návrhu: zákon doplněný do názvu („na konci názvu zákona se doplňují slova „a zákon
        // č. 99/1963 Sb., …““, PN 1793; „Název zákona nově zní: …“, PN 1446) návrh nově mění. Berou se jen nová slova,
        // ne ta, která se z názvu ruší nebo nahrazují.
        $m4 = [];
        if (preg_match_all('~^[^\n]*\b[Nn]áz(?:vu|ev)\s+zákona\b[^\n]*$~mu', $normative, $titles)) {
            // čísla zákonů ve slovech názvu; u novely novely („zákon č. 270/2025 Sb., kterým se mění zákon č. 40/2009 Sb., …“)
            // patří čísla za „kterým se mění“ k jejímu názvu, návrh je nemění
            $lawsOf = function (string $words): array {
                $words = preg_replace('~(zákona?\s+č\.\s*\d+/\d{4}\s*Sb\.),\s*kterým\s+se\s+mění.*$~su', '$1', $words) ?? $words;
                preg_match_all('~zákona?\s+č\.\s*(\d+/\d{4})\s*Sb\.~u', $words, $t);
                return $t[1];
            };
            foreach ($titles[0] as $line) {
                // „slova „A“ nahrazují slovy „B““: nové jsou jen zákony, které v nahrazovaných slovech nebyly
                preg_match_all('~„([^“]*)“\s*(?:se\s+)?nahrazuj\w*\s+slovy\s*„([^“]*)“~u', $line, $swap, PREG_SET_ORDER);
                foreach ($swap as [, $from, $to]) {
                    $m4 = array_merge($m4, array_diff($lawsOf($to), $lawsOf($from)));
                }
                preg_match_all('~(?:(?:doplňuj\w*|vkládaj\w*|vkládá)\s+(?:se\s+)?slova|\bzní:?)\s*„([^“]*)“~u', $line, $added);
                foreach ($added[1] as $words) {
                    $m4 = array_merge($m4, $lawsOf($words));
                }
            }
        }
        return array_values(array_unique(array_merge($m1[1], $m2[1], $m3[1] ?? [], $m5[1] ?? [], $m4)));
    }

    public static function negatesRetro(string $sentence): bool
    {
        // „nemá zpětnou účinnost“, „zpětné použití se vylučuje“, „nelze použít zpětně“ = zpětnost výslovně vyloučená
        return (bool)(preg_match('~\b(?:nemá|nemají|nemůže\s+mít|nemohou\s+mít|není|nejsou|nelze|bez|vylučuje\s+se|vyloučen[aáoéý]?|nepoužij\w*|nepoužívá\w*)\s+(?:\S+\s+){0,2}zpětn~ui', $sentence)
            || preg_match('~\bzpětn\w*\s+(?:účinnost|použití)\s+(?:se\s+)?(?:vylučuje|je\s+vyloučen\w*|není\s+přípustn\w*)~ui', $sentence));
    }

    public static function analyze(string $text, array $billLaws, array $config): array
    {
        $weights = $config['scoring'] ?? [];
        $normative = self::normativePart($text);

        // zákony, které PN výslovně mění („V zákoně č. X/YYYY Sb.“ / „Zákon č. X/YYYY Sb., … se mění“)
        $laws = self::lawsIn($normative);

        $signals = [];
        $score = 0;
        if ($billLaws !== []) {
            $other = array_values(array_diff($laws, $billLaws));
            if ($other !== []) {
                $signals['other_laws'] = $other;
                $score += (int)($weights['pn_other_law'] ?? 20);
            }
        } elseif ($laws !== []) {
            // návrh zcela nového zákona (tisk nemá číslo zákona v názvu): co je mimo předmět návrhu, říká jen text
            // návrhu, a ten tady neznáme. Uloží se surový seznam s příznakem no_title_laws; o přílepku rozhodne až
            // Scorer::pnOtherLaws, a jen když je text návrhu stažený (#255). Body pravidla proto PN nedostane.
            $signals['other_laws'] = $laws;
            $signals['no_title_laws'] = true;
        }
        // rozsah se měří bez znění s vyznačením změn, které předkladatel přiložil před odůvodnění: normativePart() ho nechává
        // v textu a krátký PN by kvůli němu byl „rozsáhlý“ (PN 2185: změny 805 znaků, s přílohou 13 819, #292).
        // chars zůstává délka celé normativní části: tu dostává rozbor AI (AiReviewer::clippedAt)
        $chars = mb_strlen($normative);
        $size = mb_strlen(PnPractice::attachment($normative)[0]);
        if ($size >= (int)($weights['pn_large_chars'] ?? 12000)) {
            $signals['large'] = $size;
            $score += (int)($weights['pn_large'] ?? 10);
        }
        $newSections = preg_match_all('~vklád(?:á|ají)\s+(?:se\s+)?(?:nov[ýé]\s+)?§~u', $normative);
        if ($newSections > 0) {
            $signals['new_sections'] = $newSections;
        }
        // zpětné použití a změny lhůt pro vymáhání; body za ně přiděluje Scorer (u PN i u textu tisku)
        $signals += self::procedureSignals($normative);
        return ['chars' => $chars, 'laws' => $laws, 'signals' => $signals, 'score' => min($score, 30)];
    }

    public function save(array $row, ?string $docxUrl, string $text, array $a, ?string $error): void
    {
        // uložení (nového) znění PN; dosavadní text a rozbor zůstanou v historii verzí (#2 bod 2)
        $id = (int)$row['id_dokument'];
        $own = !$this->db->pdo->inTransaction();
        if ($own) {
            $this->db->pdo->beginTransaction();
        }
        try {
            // stav, který v historii ještě není (data z doby před jejím zavedením), se zapíše dřív, než zmizí
            Revisions::recordText($this->db, 'pn', $id, 'zaloha');
            Revisions::recordAi($this->db, 'pn', $id, 'zaloha');
            $this->replaceRow($row, $docxUrl, $text, $a, $error);
            Revisions::recordText($this->db, 'pn', $id, 'stazeni');
            if ($own) {
                $this->db->pdo->commit();
            }
        } catch (\Throwable $ex) {
            if ($own) {
                $this->db->pdo->rollBack();
            }
            throw $ex;
        }
    }

    private function replaceRow(array $row, ?string $docxUrl, string $text, array $a, ?string $error): void
    {
        $this->db->run('DELETE FROM pn_text WHERE id_dokument = ?', [(int)$row['id_dokument']]);
        // druh dokumentu jen z textu (bez pojistky shody); čísla PN téhož tisku slouží k rozpoznání odkazu na jiný PN
        $ctPns = array_column($this->db->all('SELECT cislo FROM pn WHERE ct = ?', [(int)$row['ct']]), 'cislo');
        $kind = PnKind::fromText($text, (int)$row['cislo'], $ctPns);
        $this->db->run(
            'INSERT INTO pn_text (id_dokument, ct, cislo, docx_url, text, chars, laws, signals, rule_score, fetched_at, error, druh_dokumentu, druh_signaly)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [
                (int)$row['id_dokument'], (int)$row['ct'], (int)$row['cislo'], $docxUrl,
                mb_substr($text, 0, self::STORED_MAX), (int)$a['chars'], implode(',', $a['laws']),
                json_encode($a['signals'], JSON_UNESCAPED_UNICODE), (int)$a['score'], date('Y-m-d H:i:s'), $error,
                $kind['druh'], json_encode($kind['signaly'], JSON_UNESCAPED_UNICODE),
            ]
        );
    }
}
