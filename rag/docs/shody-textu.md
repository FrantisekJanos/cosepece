# Shody textu: pravidla, prahy a měření

Nástroj MCP `shody_textu` (issue #268) hledá, ve kterých jiných dokumentech Sněmovny stojí doslova stejný text jako
v návrhu zákona nebo pozměňovacím návrhu (PN). První verze je jen v MCP: web, chat ani skóre ji nepoužívají.

## Co nástroj dělá a co ne

- Porovnává jen texty, které server má: předložené návrhy zákonů, schválená znění a PN 10. období (`texty.dokument`).
- Hledá jen doslova stejný text. Skoro stejné texty (jiné slovo, jiná částka) nenajde.
- Nic nehodnotí. Shoda neříká, kdo text napsal ani odkud ho kdo převzal. Stejný text může být citace platného
  zákona, znění s vyznačením změn nebo společný podklad.
- Nepoužívá údaje o osobách z vlastností souborů (rozhodnutí v #202). Jména, která stojí přímo v textu dokumentu
  (záhlaví PN), se do shody nepočítají a pasáž jimi nezačíná.
- Prázdný výsledek neznamená, že text jinde není.

## Pravidla

Jednotkou je odstavec: neprázdný řádek textu dokumentu, tedy odstavec Wordu po převodu. Kód je v
`hlidac_rag/texty/otisky.py` (otisky a váhy) a `hlidac_rag/nastroje/shody.py` (hledání pasáží).

**Stejné znění.** Dva odstavce jsou stejné, když se po této úpravě shodují znak po znaku:

1. bílé znaky (mezery, tabulátory, pevné mezery) se sjednotí na jednu mezeru a z okrajů se odříznou,
2. neviditelné znaky (mezera nulové šířky, měkký rozdělovník, BOM) se vypustí,
3. vlastní číslo bodu na začátku odstavce („12. V § 5 …“) se neporovnává.

Nic dalšího se neupravuje: velikost písmen, interpunkce, uvozovky, písmena a čísla odstavců („a)“, „(1)“) jsou
součást znění. Číslo bodu se vynechává, protože ho od převodu textů z 19. 12. 2026 doplňuje Word podle pořadí
v dokumentu: stejná změna má v jiném dokumentu jiné číslo a schválená znění čísla často nemají vůbec.

**Shoda** je souvislá pasáž odstavců, které mají v obou dokumentech stejné znění a jdou za sebou ve stejném pořadí.
Počítá se, když její odstavce s váhou mají dohromady aspoň 200 znaků (`MIN_SHODA`).

**Váhu nemají** odstavce, které se opakují z povahy věci:

- krátké, pod 40 znaků (`MIN_ODSTAVEC`): nadpisy, „Účinnost“, „Čl. I“,
- skoro bez písmen, pod 20 písmen (`MIN_PISMEN`): oddělovací čáry, řádky čísel,
- úvodní věta novely s výčtem dosavadních novel („Zákon č. …, ve znění zákona č. …, se mění takto:“),
- záhlaví PN: všechno až po poslední odstavec s názvem tisku mezi prvními 30 odstavci (hlavička Sněmovny, jména
  předkladatelů, název tisku),
- odstavec, který stojí v textech více než 5 různých tisků (`BEZNY_TISKU`), například „Parlament se usnesl na
  tomto zákoně České republiky:“ nebo věta o oznámení podle směrnice 2015/1535.

Odstavec bez váhy shodu sám nezaloží, ale shodnou pasáž prodlužuje. Na okrajích pasáže se odstavce bez váhy
odříznou, aby místo shody začínalo vlastním textem.

**Vztah** dokumentů odlišuje druhy shody: `jiny_tisk` (dokumenty patří k různým tiskům), `tisk_a_jeho_pn` (návrh
a PN k němu), `pn_tehoz_tisku` (dva PN k témuž tisku, typicky varianty) a `jina_verze_tisku` (předložené a schválené
znění). Shoda mezi různými tisky je ve výsledku první, ostatní se shodují běžně.

Důvodové zprávy a odůvodnění se porovnávají jen s `vcetne_duvodove=true`. Obsahují hodně ustálených formulací
a shod je s nimi několikrát víc (viz měření).

## Měření

Kopie produkční databáze ze zálohy z 20. 12. 2026: 1 403 dokumentů s textem (187 předložených návrhů, 48 schválených
znění, 1 168 PN), 226 390 odstavců, z toho 152 714 s váhou.

**Počet dvojic dokumentů se shodou podle prahu** (bez důvodových zpráv, odstavec obvyklý od 6 tisků):

| vztah | ≥ 100 znaků | ≥ 150 | ≥ 200 | ≥ 300 | ≥ 400 |
|---|---|---|---|---|---|
| `jiny_tisk` | 180 | 119 | 84 | 68 | 56 |
| `tisk_a_jeho_pn` | 160 | 139 | 129 | 108 | 86 |
| `pn_tehoz_tisku` | 3 772 | 3 577 | 3 465 | 3 027 | 265 |
| `jina_verze_tisku` | 45 | 45 | 44 | 41 | 39 |

Pod 200 znaky přibývají hlavně shody, které o textu nic neříkají: výčty jmen předkladatelů v záhlaví PN, název
měněného zákona, pár písmen výčtu ze stejného paragrafu platného zákona. Proto práh 200. U `pn_tehoz_tisku` dělá
většinu dvojic několik tisků s desítkami PN, které sdílejí stejný odstavec (nejvíc tisk 173).

**Hranice obvyklého odstavce** (dvojice `jiny_tisk` při prahu 200): do 3 tisků 84, do 5 tisků 84, do 10 tisků 118,
bez hranice 127. Rozdíl mezi 5 a 10 tvoří věta „Tento zákon byl oznámen v souladu se směrnicí … 2015/1535 …“
a podobné formule, proto hranice 5.

**Výsledek s výchozím nastavením:** 15 954 pasáží, shodu má 664 z 1 403 dokumentů.

| vztah | pasáží | dvojic dokumentů | dokumentů | tisků |
|---|---|---|---|---|
| `jiny_tisk` | 627 | 84 | 108 | 63 |
| `tisk_a_jeho_pn` | 1 587 | 129 | 142 | 24 |
| `pn_tehoz_tisku` | 11 648 | 3 465 | 463 | 34 |
| `jina_verze_tisku` | 2 092 | 44 | 88 | 44 |

**Co dělá úprava znění:** z 15 954 pasáží je 12 692 stejných znak po znaku i bez úpravy, 1 930 se liší jen bílými
znaky a 1 332 jen číslem bodu nebo neviditelným znakem. Bez vynechání čísla bodu by se tedy ztratilo 8 % pasáží,
mezi verzemi téhož tisku a mezi návrhem a PN víc.

**Ověření proti textům:** všech 15 954 pasáží prošlo nezávislou kontrolou (řádky obou dokumentů porovnané přímo
z `texty.dokument.text`, bez otisků), neshoda žádná. Ručně přečteno 52 náhodných pasáží ze všech čtyř vztahů (u PN k témuž tisku se text v několika dvojicích opakuje),
z toho 28 mezi různými tisky: všechny mají na obou stranách stejné znění.

Příklady shod mezi různými tisky:

- PN 2114 k tisku 213 a předložený návrh tisku 215: 14 pasáží, 27 228 znaků; nejdelší má 53 odstavců od bodu
  „V § 35 odst. 7 se slova ‚k tomu pověřený její zaměstnanec nebo člen, který má‘ nahrazují …“.
- PN 1219 k tisku 67 a předložený návrh tisku 75: 18 odstavců, 3 798 znaků (nové § 55d a 55e o soustavě domovních
  čistíren odpadních vod).
- předložený návrh tisku 207 a PN 1920 k tisku 173: 9 odstavců, 1 958 znaků (nový § 301a).
- předložené návrhy tisků 140 a 141: 13 odstavců, 1 663 znaků.

**S důvodovými zprávami a odůvodněními** (`vcetne_duvodove=true`) je při stejných prazích dvojic `jiny_tisk` 439 (místo 84)
a `pn_tehoz_tisku` 4 043 (místo 3 465).

**Rychlost a velikost:** první otisknutí všech dokumentů 17–20 s, tabulka `texty.otisk` 46 MB i s indexem. Volání
nástroje nad každým z 1 403 dokumentů: medián 61 ms, 95 % do 86 ms, nejdelší 0,5 s, s důvodovými zprávami 1,0 s
(limit dotazu je 5 s).
Největší odpověď při 10 dokumentech a 5 pasážích měla 25 219 znaků (strop 60 000).

## Známé meze

- Pasáž musí být z celých odstavců. Text, který je v jednom dokumentu jeden odstavec a ve druhém dva, se nenajde.
- Jediný pozměněný odstavec uprostřed rozdělí shodu na dvě pasáže; každá musí práh splnit sama.
- Záhlaví PN se pozná podle názvu tisku z dat Sněmovny. Když PN název neuvádí nebo ho uvádí jinak, zůstane
  záhlaví s váhou a dva PN stejných předkladatelů se mohou shodnout jen v něm.
- Dvě novely téhož zákona se mohou shodnout jen v názvu zákona na začátku návrhu, když je dost dlouhý.
- Texty, které jsou jen v PDF nebo se nepodařilo stáhnout, se neporovnávají.
- Otisk je prvních 8 bajtů SHA-256 znění. Náhodná shoda dvou různých odstavců je při stovkách tisíc odstavců
  nepravděpodobná (řádově 10⁻⁹), měření výše žádnou nenašlo.

## Po změně pravidel

Změna normalizace nebo vah: zvýšit `otisky.VERZE`, další běh ingestu otisky přepočítá. Změna prahů `MIN_SHODA`
a `BEZNY_TISKU` přepočet nepotřebuje. Popis nástroje a poznámka v odpovědi čísla prahů opakují, test hlídá, že
souhlasí s kódem.
