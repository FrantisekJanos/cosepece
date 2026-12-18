<?php
declare(strict_types=1);

namespace Hlidac;

/**
 * Automatické číslování odstavců z DOCX (#254, bod 2). Word ukládá čísla bodů, odstavců a písmen mimo text:
 * odstavec má w:numPr (přímo nebo ze stylu) a formát je ve word/numbering.xml. Bez nich převod ztratí „15.“ před
 * novelizačním bodem i „a)“ až „d)“ ve výčtu, takže odkaz „bod 15“ z PN nejde v textu dohledat.
 *
 * Napodobuje Word v běžných případech: počítadlo po úrovních (vyšší úroveň nuluje nižší), seznamy se stejnou
 * abstraktní definicí pokračují v číslování, lvlOverride/startOverride začne znovu, numId 0 číslování vypne.
 * Odrážky (bullet) a formát „none“ nedají nic.
 */
final class DocxNumbering
{
    /** @var array<string, array{abstract: string, overrides: array<int, int>}> */
    private array $nums = [];
    /** @var array<string, array<int, array{start: int, fmt: string, text: string}>> */
    private array $levels = [];
    /** @var array<string, array{0: ?string, 1: int}> styl → [numId, ilvl] */
    private array $styles = [];
    /** @var array<string, array<int, int>> abstractNumId → úroveň → poslední číslo */
    private array $counters = [];
    /** @var array<string, bool> numId, u kterých už se použil startOverride */
    private array $started = [];

    public function __construct(string $numberingXml, string $stylesXml = '')
    {
        if (preg_match_all('~<w:abstractNum\b[^>]*w:abstractNumId="(\d+)"[^>]*>(.*?)</w:abstractNum>~s', $numberingXml, $abs, PREG_SET_ORDER)) {
            foreach ($abs as [, $id, $body]) {
                $this->levels[$id] = self::parseLevels($body);
            }
        }
        if (preg_match_all('~<w:num\b[^>]*w:numId="(\d+)"[^>]*>(.*?)</w:num>~s', $numberingXml, $nums, PREG_SET_ORDER)) {
            foreach ($nums as [, $id, $body]) {
                if (!preg_match('~<w:abstractNumId\s+w:val="(\d+)"~', $body, $a)) {
                    continue;
                }
                $overrides = [];
                if (preg_match_all('~<w:lvlOverride\s+w:ilvl="(\d)"[^>]*>(.*?)</w:lvlOverride>~s', $body, $ov, PREG_SET_ORDER)) {
                    foreach ($ov as [, $lvl, $obody]) {
                        if (preg_match('~<w:startOverride\s+w:val="(\d+)"~', $obody, $so)) {
                            $overrides[(int)$lvl] = (int)$so[1];
                        }
                    }
                }
                $this->nums[$id] = ['abstract' => $a[1], 'overrides' => $overrides];
            }
        }
        if (preg_match_all('~<w:style\b[^>]*w:styleId="([^"]+)"[^>]*>(.*?)</w:style>~s', $stylesXml, $styles, PREG_SET_ORDER)) {
            $raw = [];
            foreach ($styles as [, $id, $body]) {
                $raw[$id] = [
                    preg_match('~<w:numId\s+w:val="(\d+)"~', $body, $n) ? $n[1] : null,
                    preg_match('~<w:ilvl\s+w:val="(\d)"~', $body, $l) ? (int)$l[1] : null,
                    preg_match('~<w:basedOn\s+w:val="([^"]+)"~', $body, $b) ? $b[1] : null,
                ];
            }
            foreach (array_keys($raw) as $id) {
                // číslování i úroveň se dědí ze stylu, na kterém styl stojí (basedOn)
                [$num, $lvl, $base] = $raw[$id];
                for ($depth = 0; $base !== null && isset($raw[$base]) && $depth < 10 && ($num === null || $lvl === null); $depth++) {
                    $num ??= $raw[$base][0];
                    $lvl ??= $raw[$base][1];
                    $base = $raw[$base][2];
                }
                if ($num !== null) {
                    $this->styles[$id] = [$num, $lvl ?? 0];
                }
            }
        }
    }

    /** Má dokument vůbec nějaké číslování? */
    public function isEmpty(): bool
    {
        return $this->nums === [];
    }

    /**
     * Číslo odstavce podle jeho XML (<w:p>…</w:p>), např. „15.“, „a)“, „(2)“; prázdný řetězec = bez čísla.
     * Volat po odstavcích v pořadí dokumentu: počítadla si pamatuje.
     */
    public function label(string $paragraphXml): string
    {
        $pPr = preg_match('~<w:pPr\b[^>]*>(.*?)</w:pPr>~s', $paragraphXml, $p) ? $p[1] : '';
        $numId = preg_match('~<w:numId\s+w:val="(\d+)"~', $pPr, $n) ? $n[1] : null;
        $ilvl = preg_match('~<w:ilvl\s+w:val="(\d)"~', $pPr, $l) ? (int)$l[1] : null;
        if (preg_match('~<w:pStyle\s+w:val="([^"]+)"~', $pPr, $s) && isset($this->styles[$s[1]])) {
            $numId ??= $this->styles[$s[1]][0];
            $ilvl ??= $this->styles[$s[1]][1];
        }
        if ($numId === null || $numId === '0' || !isset($this->nums[$numId])) {
            return '';
        }
        $ilvl ??= 0;
        $abstract = $this->nums[$numId]['abstract'];
        $levels = $this->levels[$abstract] ?? [];
        if (!isset($levels[$ilvl])) {
            return '';
        }
        $counter = $this->counters[$abstract] ?? [];
        $overrides = $this->nums[$numId]['overrides'];
        if (!isset($this->started[$numId]) && $overrides !== []) {
            // seznam s startOverride začíná znovu (typicky „1.“ v dalším článku)
            $this->started[$numId] = true;
            $counter = [];
            foreach ($overrides as $lvl => $start) {
                $counter[$lvl] = $start - 1;
            }
        }
        $start = $overrides[$ilvl] ?? $levels[$ilvl]['start'];
        $counter[$ilvl] = isset($counter[$ilvl]) ? $counter[$ilvl] + 1 : $start;
        foreach (array_keys($counter) as $lvl) {
            if ($lvl > $ilvl) {
                unset($counter[$lvl]);
            }
        }
        $this->counters[$abstract] = $counter;
        $fmt = $levels[$ilvl]['fmt'];
        if ($fmt === 'bullet' || $fmt === 'none') {
            return '';
        }
        return trim((string)preg_replace_callback('~%(\d)~', function (array $m) use ($counter, $levels): string {
            $lvl = (int)$m[1] - 1;
            $value = $counter[$lvl] ?? ($levels[$lvl]['start'] ?? 1);
            return self::format($value, $levels[$lvl]['fmt'] ?? 'decimal');
        }, $levels[$ilvl]['text']));
    }

    /** @return array<int, array{start: int, fmt: string, text: string}> */
    private static function parseLevels(string $abstractBody): array
    {
        $out = [];
        if (preg_match_all('~<w:lvl\b[^>]*w:ilvl="(\d)"[^>]*>(.*?)</w:lvl>~s', $abstractBody, $lvls, PREG_SET_ORDER)) {
            foreach ($lvls as [, $lvl, $body]) {
                $out[(int)$lvl] = [
                    'start' => preg_match('~<w:start\s+w:val="(\d+)"~', $body, $s) ? (int)$s[1] : 1,
                    'fmt' => preg_match('~<w:numFmt\s+w:val="(\w+)"~', $body, $f) ? $f[1] : 'decimal',
                    'text' => preg_match('~<w:lvlText\s+w:val="([^"]*)"~', $body, $t) ? html_entity_decode($t[1], ENT_QUOTES | ENT_XML1, 'UTF-8') : '',
                ];
            }
        }
        return $out;
    }

    public static function format(int $n, string $fmt): string
    {
        // Word čísluje písmena a, b, c, … i v češtině (bez „ch“), stejně jako v dokumentu
        $letters = fn(int $n): string => str_repeat(chr(97 + ($n - 1) % 26), intdiv($n - 1, 26) + 1);
        return match ($fmt) {
            'lowerLetter' => $letters(max(1, $n)),
            'upperLetter' => strtoupper($letters(max(1, $n))),
            'lowerRoman' => strtolower(self::roman($n)),
            'upperRoman' => self::roman($n),
            'decimalZero' => sprintf('%02d', $n),
            default => (string)$n,
        };
    }

    private static function roman(int $n): string
    {
        $out = '';
        foreach (['M' => 1000, 'CM' => 900, 'D' => 500, 'CD' => 400, 'C' => 100, 'XC' => 90, 'L' => 50, 'XL' => 40, 'X' => 10, 'IX' => 9, 'V' => 5, 'IV' => 4, 'I' => 1] as $r => $v) {
            for (; $n >= $v; $n -= $v) {
                $out .= $r;
            }
        }
        return $out;
    }
}
