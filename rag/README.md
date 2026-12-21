# hlidac_rag: stenoprotokoly a MCP server

Python služba vedle PHP webu. Stahuje stenoprotokoly Poslanecké sněmovny (10. volební období) do PostgreSQL,
propojuje projevy s tisky, body pořadu a poslanci a zpřístupňuje data přes MCP server (jen čtení).

## Data

- Metadata z otevřených dat psp.cz (`poslanci.zip`, `schuze.zip`, `tisky.zip`, `steno.zip`) jednou denně.
- Text projevů z HTML částí `…/stenprot/NNNschuz/sNNNTTT.htm` (windows-1250), jeden požadavek za sekundu.
- Tabulky ve schématu `steno`: `osoba`, `klub_clenstvi`, `schuze`, `bod`, `cast`, `projev`, `projev_verze`, `rec`, `beh`.
  Stávající tabulky webu (`tisky`, `pn`, …) se nemění, vazba je hodnotou `ct`.
- Rozprava (`schema_rozprava.sql`): `projev_tisk` (ke kterým tiskům projev patří: bod z `rec`, konec nebo název bodu,
  nadpis), `projev_pn` (čísla PN zmíněná v textu) a sloupce `projev.druh`, `predchozi_recnik_id`, `reaguje_na_odhad`.
  Plní je přepočet při každém složení schůze; hodnoty jsou odvozené z textu, ne z otevřených dat.

## Texty návrhů zákonů a PN (schéma `texty`)

Krok ingestu po stenoprotokolech (`hlidac_rag.texty.ingest.sync_texty`, chyba neshodí běh stenoprotokolů):

1. převzetí textů z tabulek webu (`tisk_text`, `pn_text`); změna textu (hash) = nové rozdělení,
2. stažení chybějících textů tisků a PN z psp.cz (DOCX), nejvýš `--texty-limit` dokumentů za běh (výchozí 40),
3. schválené znění tisků po 3. čtení (historie → stránka schváleného znění → „Originál dokumentu“),
4. rozdělení dokumentů na celky (části, hlavy, články, paragrafy, body PN; `texty.cel`).

Po změně pravidel dělení (`texty/parser.py`) se už rozdělené dokumenty samy nepředělají, dělí se znovu jen při změně
textu. Dotčené dokumenty je potřeba vrátit do fronty ručně: `UPDATE texty.dokument SET rozdeleno_at = NULL WHERE …`
(další běh ingestu je rozdělí znovu; změněné celky pak dostanou nové embeddingy a otisky). Příklad z 21. 12. 2026,
části s víceslovnou číslovkou („ČÁST DVACÁTÁ ČTVRTÁ“): `WHERE text ~ '(^|\n)„?ČÁST\s+\w+\s+\w+\s*(\n|$)'`.

Chyba jednoho dokumentu (nečitelný DOCX, HTTP 403/500/503, timeout) se zapíše do `texty.dokument.chyba` a běh
pokračuje dalším. Opakování: chybějící původní text po 7 dnech, po přechodné síťové chybě (timeout, spojení,
HTTP 5xx) po 24 h („jen PDF“ se neopakuje), schválené znění po 24 h
(nečitelný DOCX po 7 dnech). Výpadek spojení s psp.cz nebo 3 síťové chyby za sebou stahování v běhu ukončí.
Když dělení selže, celky dokumentu se smažou a nástroje vrací chybu, dokud se text nezmění.
Výsledek běhu (ok a počty) je v `stav_dat` jako `steno_last_result.texty_ok` a `steno_last_result.texty`.

Po rozdělení spočítá krok `hlidac_rag.texty.otisky.sync_otisky` otisky odstavců nově rozdělených dokumentů
(`schema_otisky.sql`: `texty.otisk`, `texty.otisk_stav`) pro nástroj `shody_textu`. Běží bez sítě, tabulky
`texty.dokument` a `texty.cel` nemění (embeddingy se nepřepočítávají) a chyba neshodí běh. První běh po nasazení
otiskne všechny dokumenty (na datech z 20. 12. 2026 asi 20 s, 226 tisíc odstavců, 46 MB i s indexem); po změně
pravidel stačí zvýšit `otisky.VERZE`. Chyba u jednoho dokumentu se započítá a zkusí se při dalším běhu; výsledek
je v `stav_dat` jako `steno_last_result.otisky_ok` a `steno_last_result.otisky` (`dokumentu`, `odstavcu`, `chyby`).
Pravidla a měření: [`docs/shody-textu.md`](docs/shody-textu.md).

## Programové dokumenty (schéma `programy`)

Programová prohlášení vlády a volební programy rozdělené na body, aby šlo dohledat, co kdo slíbil, doslova
a s odkazem. Zdroje jsou vyjmenované v `hlidac_rag/programy/zdroje.py`. Prohlášení vlády jsou z vlada.gov.cz (první
zdroj mimo psp.cz; `robots.txt` webu jejich adresy nezakazuje):

| Klíč | Dokument | Datum | Zdroj |
|---|---|---|---|
| `vlada-2026` | prohlášení vlády Andreje Babiše | 5. 1. 2026 | stránka HTML `…/cz/vlada/programove-prohlaseni/programove-prohlaseni-vlady-224629/` |
| `vlada-2022` | prohlášení vlády Petra Fialy, znění, se kterým žádala o důvěru | 6. 1. 2022 | PDF `…/assets/jednani-vlady/programove-prohlaseni/programove-prohlaseni-vlady-Petra-Fialy.pdf` |
| `vlada-2022-upravene` | prohlášení vlády Petra Fialy, upravené znění | 1. 3. 2023 | stránka HTML `…/cz/programove-prohlaseni-vlady-193547/` |

Vláda Petra Fialy své prohlášení po roce upravila. Obě znění jsou samostatné dokumenty s vlastním datem a adresou
zdroje; nástroje je neporovnávají ani nehodnotí, vrací body doslova a srovnání je na čtenáři.

Znění z ledna 2022 vyšlo jen jako PDF. Server PDF nestahuje ani nečte: body z něj byly připraveny jednou a jsou
v repozitáři jako datový soubor `hlidac_rag/programy/data/vlada-2022.json`. Soubor uvádí adresu PDF, jeho kopii ve
Wayback Machine a SHA-256 (stejný otisk má soubor na vlada.gov.cz i archivní kopie ze 7. 1. 2022). Převod jde
zopakovat: `python -m hlidac_rag.programy.prevod_pdf vlada-2022 soubor.pdf` ověří otisk staženého PDF, pustí
`pdftohtml -xml` (poppler-utils, jen na počítači, kde se převod dělá; služba ho nepotřebuje) a z řádků textu složí
body podle pravidel popsaných v záhlaví `prevod_pdf.py`. Test `tests/test_programy_prevod_pdf.py` s proměnnou
`PROGRAMY_PDF_VLADA_2022=soubor.pdf` ověří, že převod dá přesně uložený soubor. Bod z PDF nese místo kotvy kapitoly
stranu PDF (`#page=N`). Ingest datový soubor při každém běhu načte a zapíše jen při jiném otisku bodů (první
načtení, oprava převodu v repozitáři).

Krok ingestu po textech (`hlidac_rag.programy.ingest.sync_programy`, chyba neshodí běh): stránka se stahuje
nejvýš jednou za 7 dní (po chybě za 24 h) a dělí se na body (`hlidac_rag.programy.parser`): bod je odstavec nebo
položka seznamu, nese cestu „kapitola › oddíl“ a kotvu kapitoly na stránce zdroje. Odstavec, ve kterém věta
neskončila (stránka ji má rozdělenou do dvou odstavců), pokračuje dalším odstavcem jako jeden bod.
Tabulky `programy.dokument`
(klíč `vlada-2026`, název, vlastník, druh, datum, adresa, kopie v archivu, otisk, čas stažení, chyba)
a `programy.bod` (pořadí od 1,
kapitola, text, fulltext nad textem i názvem kapitoly). Body uložené při prvním stažení se už nepřepisují: když se
text na stránce později změní (jiný otisk bodů), zapíše se chyba a nové znění se přidává ručně jako další dokument.
Když stažení selže, stránka je uříznutá nebo změní strukturu (méně než `min_bodu` bodů), zapíše se důvod do
`programy.dokument.chyba` a dosavadní body zůstanou. Embeddingy bodů zatím nejsou, hledá se podle slov.

Bod programu patří vlastníkovi dokumentu jako celku (vládě, straně, koalici), ne jednotlivému poslanci: nástroje
vrací vlastníka a adresu zdroje a nic nehodnotí.

### Volební programy 2025

Programy všech šesti subjektů zvolených do Sněmovny ve volbách 3. a 4. 10. 2025 (`druh` „volebni“), všechny stejně:
znění z kopie ve Wayback Machine pořízené před koncem voleb, body připravené jednou a uložené v repozitáři jako
datový soubor `hlidac_rag/programy/data/<klíč>.json`. Server nic nestahuje. Datum dokumentu je u všech první den
voleb (3. 10. 2025), vlastník je strana, hnutí nebo koalice jako celek.

| Klíč | Vlastník | Zdroj na webu strany | Kopie v archivu z | Bodů |
|---|---|---|---|---|
| `ano-2025` | ANO 2011 | PDF `anobudelip.cz/file/edee/ke-stazeni/volebni-program-2025.pdf` | 4. 10. 2025 9.22 UTC | 325 |
| `motoriste-2025` | Motoristé sobě | PDF `motoristesobe.cz/wp-content/uploads/Volebni_program-2025_MOTORISTE-SOBE.pdf` | 25. 9. 2025 | 278 |
| `pirati-2025` | Česká pirátská strana | PDF `majak.pirati.cz/documents/506/PROGRAM_PIRATU_2025.pdf` | 25. 9. 2025 | 173 |
| `spd-2025` | Svoboda a přímá demokracie (SPD) | PDF `spd.cz/wp-content/uploads/2025/09/Program-SPD-pro-volby-do-Poslanecke-snemovny-2025.pdf` | 1. 10. 2025 | 152 |
| `spolu-2025` | koalice SPOLU (ODS, KDU-ČSL, TOP 09) | PDF `spolu25.cz/pdf/SPOLU-program-2025.pdf` | 25. 9. 2025 | 141 |
| `stan-2025` | Starostové a nezávislí (STAN) | stránka `starostove.cz/dobry-program-detailne` | 29. 9. 2025 | 747 |

Každý datový soubor uvádí adresu na webu strany, adresu kopie v archivu, SHA-256 a velikost předlohy a den, kdy byl
otisk ověřen. Všech pět PDF mělo 20. 12. 2026 na webu strany stejný otisk jako kopie z doby před koncem voleb; stránka
STAN má jiný kód kolem programu, ale dává stejné body. Kdyby strana dokument později změnila, platí uložené znění.
Adresa na webu strany může přestat fungovat: doména webu kampaně `spolu25.cz` 21. 12. 2026 v DNS není (registrace
vypršela 20. 11. 2026). Znění pak zůstává dohledatelné v kopii v archivu; nástroje ji vrací v poli `archiv`
u dokumentu (`seznam_programu`, `get_bod_programu`, `programy` ve výsledku `hledej_v_programech`).
Program Pirátů je z PDF, na které odkazoval web kampaně `nakopnemeto.pirati.cz`. Stránka kampaně `/program` (kopie
z 30. 9. 2025) se od PDF na třech místech liší jednotlivými slovy („občanů a občanek“ / „občanů“, „Poslanecké
sněmovny“ / „parlamentu“, „byrokracie“ / „byrokracii“); platí znění PDF. Stránka `pirati.cz/program` z 16. 9. 2025
má jiný text než PDF (žádný z jejích 311 odstavců delších než 80 znaků v PDF doslova není).
Počet bodů neříká nic o rozsahu programu, jen o tom, jak je vysázený: STAN má program jako seznamy krátkých bodů,
ostatní jako odstavce.

Převod jde zopakovat. PDF: `python -m hlidac_rag.programy.prevod_pdf <klíč> soubor.pdf` ověří otisk a z výstupu
`pdftohtml -xml` složí body podle sazby: každé písmo a velikost má v `PREVODY` roli (kapitola, oddíl, text, záhlaví
k vynechání), neznámé písmo je chyba, nový bod začíná odrážkou, nadpisem nebo větší mezerou mezi řádky. Vynechávají
se jen obálky, obsah, záhlaví a paty stran, čísla stran a zapomenutý výplňový text sazby na straně 18 programu
Motoristů (výčet písem je u každého programu v `prevod_pdf.py`). Úvodní dopisy, hesla i podpisy pod nimi zůstávají
jako body. Nadpis, pod kterým v programu není žádný text (heslo bez rozvedení), je samostatný bod. Stránka
STAN: `python -m hlidac_rag.programy.prevod_html stan-2025 soubor.html` nad kopií staženou z archivu (adresa
s `id_` za časem kopie dává stránku beze změn archivu); bod je položka seznamu nebo odstavec, cesta je „kapitola ›
oddíl › Cíle nebo Řešení“, u části bodů ještě s tučným podnadpisem, a odkaz vede na kotvu kapitoly. Testy
`tests/test_programy_volby_2025.py` hlídají datové soubory a s proměnnou `PROGRAMY_VOLBY_2025=adresář` (soubory
`<klíč>.pdf` a `stan-2025.html`) ověří, že převod dá přesně uložené soubory.

Členění bodů a cest se mezi programy liší podle toho, jak je který vysázený (někde je návěští „Toto chceme:“
součástí bodu, jinde je „Řešení“ v cestě). Text bodů je vždy doslova; rozdíl v členění není rozdíl v obsahu.

Nástroje programy stran neporovnávají ani nehodnotí. `souvisejici_k_bodu` k volebním programům nic nehledá
(pravidlo podle `druh`): strany nemají stejnou možnost program prosadit a program koalice nejde přiřadit jednomu
klubu.

## Hlídání změn

psp.cz zveřejní část neautorizovanou a za 2–3 týdny ji nahradí autorizovanou verzí. `Last-Modified` nepomůže,
proto se u každé části ukládá hash obsahu včetně hlášky o autorizaci a termín další kontroly:

| Stav části | Další kontrola |
|---|---|
| den jednání před ≤ 2 dny | za 2 hodiny |
| neautorizováno | denně |
| konečná, změněná v posledních 60 dnech | týdně |
| konečná, starší | za 90 dní |

Při změně se projevy schůze složí znovu. Změněný projev dostane `verze + 1`, předchozí znění zůstane
v `steno.projev_verze`. Projev, který z nové verze zmizí, se nejdřív označí `zruseno` a smaže až při dalším složení.

## Příkazy

```bash
pip install -e ".[dev]"
python -m pytest tests                       # parser a skládání projevů nad uloženými stránkami
python -m hlidac_rag.run                     # jeden běh ingestu (DATABASE_URL nebo PGHOST/PGUSER/PGPASSWORD)
python -m hlidac_rag.run --reassemble        # znovu složit projevy všech schůzí
python -m hlidac_rag.run --prepocitej-rozpravu   # znovu složit projevy všech schůzí z uložených částí a přepočítat rozpravu, bez sítě
python -m hlidac_rag.tokens add <jméno>      # nový token pro MCP (vypíše se jen jednou; jako hlidac, ne mcp_ro)
MCP_DB_PASSWORD=… python -m hlidac_rag.role  # role mcp_ro pro MCP server (idempotentní, po migraci)
python -m hlidac_rag.mcp_server              # MCP server na :8000, endpoint /mcp
```

V Dockeru běží jako služby `rag-ingest` (smyčka po hodině) a `mcp` (viz `docker/docker-compose.yml`). Tokeny a roli
spravujte v kontejneru `rag-ingest` (`docker compose exec rag-ingest python -m hlidac_rag.tokens list`).

MCP server běží pod rolí `mcp_ro` (`hlidac_rag/role.py`): čte jen vyjmenované tabulky webu (`TABULKY_CTENI`,
`MCP_NAVIC`) a celá schémata `steno`, `texty`, `rag`, `programy`; `meta` a `reel_state` jen přes pohledy
s vyjmenovanými klíči.
Tokeny ověřuje a volání zapisuje přes funkce `SECURITY DEFINER` (`mcp.over_token`, `mcp.zapis_volani`,
`mcp.volani_od`), tabulky `mcp.token` a `mcp.volani` číst nesmí. Nová tabulka webu, kterou má nástroj číst, patří do
výčtu v `role.py`; pak znovu `python -m hlidac_rag.role` (test `tests/test_role_mcp.py` chybějící GRANT pozná).
Totéž po přidání schématu do `SCHEMATA_CTENI` (naposledy `programy`): bez nového spuštění role schéma nečte.

## MCP

Streamable HTTP na `/mcp`, hlavička `Authorization: Bearer <token>`, limit 60 volání za minutu a 2 000 denně.
Připojení v Claude Code:

```bash
claude mcp add --transport http hlidac https://<doména>/mcp --header "Authorization: Bearer <token>"
```

Nástroje: `get_tisk`, `seznam_tisku`, `tisky_menici_zakon`, `tisk_podle_sbirky`, `pn_k_tisku`, `get_pn`,
`rozprava`, `projevy_k_tisku`, `projevy_recnika`, `get_projev`, `hledej_v_projevech`, `najdi_osobu`, `program_schuze`,
`zmeny_projevu`, `stav_dat`, `over_citaci`, `hlasovani_k_tisku`, `get_hlasovani` a nad texty návrhů a PN:

- `osnova_textu(ct | pn, verze, vcetne_duvodove, limit, offset)`: seznam celků textu (označení, cesta, začátek),
  stránkovaně. U tisku se bez `verze` vrací schválené znění, je-li, jinak původní (`verze="puvodni"|"schvalene"`).
- `get_cel(ct | pn, oznaceni | poradi, verze, max_znaku, offset_znaku)`: jeden celek (např. `oznaceni="§ 17c"`),
  nejvýš 8 000 znaků na volání, se sousedními celky.
- `hledej_v_textech(dotaz, ct, pn, druh, meni_zakon, verze, vcetne_duvodove, limit, offset)`: fulltext nad celky
  s úryvkem kolem shody; prázdný dotaz s filtrem (`ct`, `pn` nebo `meni_zakon`) vrátí všechny celky filtru.
- `over_citaci(citace, klic | ct | pn, oznaceni | poradi, verze)`: ověří, že citace (3 slova až 2 000 znaků) zazněla
  v projevu, nebo stojí v celku textu; `shoda` presne | priblizne | nenalezeno, `nalezeny_text` k citování, `kontext`
  a celek (`poradi`, `oznaceni`), kde shoda začíná. Bez `oznaceni` hledá v celém dokumentu (u největšího PN do ~1 s).
- `shody_textu(ct | pn, verze, poradi, vztah, vcetne_duvodove, limit, offset, pasazi)`: dokumenty Sněmovny (návrhy
  zákonů, schválená znění, PN), ve kterých stojí doslova stejné pasáže jako v zadaném textu. Shoda = souvislá pasáž
  celých odstavců se stejným zněním, nejméně 200 znaků mimo krátké a obvyklé odstavce; bílé znaky se sjednotí
  a vlastní číslo bodu na začátku odstavce se neporovnává, jinak znak po znaku. U každého dokumentu `vztah`
  (`jiny_tisk`, `tisk_a_jeho_pn`, `pn_tehoz_tisku`, `jina_verze_tisku`), `url_psp`, `url_docx` a nejdelší pasáže
  s místem na obou stranách (`zde`, `tam`: `poradi` a `offset_znaku` pro `get_cel`) a úryvkem. Nic nehodnotí: shoda
  neříká, kdo text napsal ani odkud ho kdo převzal, a prázdný výsledek neznamená, že text jinde není. Důvodové
  zprávy a odůvodnění jen s `vcetne_duvodove`. Nejvýš 10 dokumentů na stránku a 5 pasáží u dokumentu. Jen MCP,
  chat nástroj nemá. Pravidla, prahy a měření: [`docs/shody-textu.md`](docs/shody-textu.md).

Nad rozpravou:

- `rozprava(ct, format, osoby, cteni, druh, od_poradi, max_znaku)`: celá rozprava k tisku v pořadí, jak zazněla
  (bez předsedajících), s druhem vystoupení, čtením, zmíněnými PN a odhadem adresáta faktické poznámky. `format="prehled"`
  (prvních 150 znaků) nebo `"plny"` (celé texty, u faktické i ohlášení předsedajícího). Souhrn řečníků a klubů platí pro
  celou filtrovanou rozpravu. Stránkování `od_poradi` = `dalsi_od_poradi`, rozpočet stránky `max_znaku` 1 000–40 000.

Nad hlasováním Sněmovny (tabulky webu `hlasovani`, `hlasovani_kluby`; data, párování a známé vady
v [`docs/hlasovani-data.md`](docs/hlasovani-data.md)):

- `hlasovani_k_tisku(ct, limit, offset)`: hlasování k tisku chronologicky (schůze, číslo, datum, výsledek, počty,
  kvórum, krok historie, kluby `{klub: [pro, proti, zdrzel, nepritomen]}`), nejvýš 70 na stránku. Na každé stránce
  navíc `klicova` (hlasování z historie tisku a přehlasování Senátu nebo veta s polem `vyznam`, nejvýš 8 posledních)
  a `projevy` (`{klíč projevu: [čísla hlasování]}`: kde předsedající řekl, o čem se hlasuje). Se `zaznelo=True`
  navíc `zaznelo` (`{číslo hlasování: úryvek}`: co předsedající řekl těsně před hlasováním), nejvýš 30 na stránku.
- `get_hlasovani(id_hlasovani)`: detail jednoho hlasování s tiskem, všemi kluby a projevy, které ho zmiňují.

Nad programovými dokumenty (schéma `programy`: programová prohlášení vlády a volební programy 2025):

- `seznam_programu()`: dokumenty rozdělené na body (klíč `program`, název, vlastník, druh, datum, `url` zdroje,
  `archiv` = kopie předlohy ve Wayback Machine u dokumentu z datového souboru, počet bodů, den stažení).
- `hledej_v_programech(dotaz, program, limit, offset)`: fulltext nad body (slova bez diakritiky, všechna musí být
  v textu bodu nebo v názvu jeho kapitoly) s úryvkem kolem shody, kapitolou a `url` zdroje s kotvou kapitoly;
  prázdný dotaz s `program` vypíše body v pořadí. Nejvýš 50 na stránku. Bez `program` hledá ve všech dokumentech
  a řadí podle shody slov; `celkem_podle_programu` říká, kolik shod je v kterém dokumentu, i když na stránce nejsou.
  `programy` nese u každého dokumentu na stránce název, vlastníka, druh, datum, `url` a `archiv`.
- `get_bod_programu(program, poradi)`: jeden bod doslova s kapitolou, `url`, údaji o dokumentu a sousedními body.
- `souvisejici_k_bodu(program, poradi, zdroj, limit)`: k bodu programu tisky a projevy 10. období, které s ním
  mohou souviset, a u každého důvod nálezu (`duvody`). U tisků `zakon` (bod jmenuje zákon z názvu tisku; názvy
  zákonů jsou z úplných názvů tisků), `vyznam` (blízký úsek textu podle embeddingu kapitoly a textu bodu; samotná
  podobnost musí být těsná, volnější jen s dalším důvodem) a `slova` (aspoň 2 významná slova bodu v jednom celku
  textu). U projevů jen `vyznam` s těsnou podobností. Nic nehodnotí: souvislost není důkaz, že se bod plní,
  a prázdný výsledek neznamená, že se neplní. U tisku vrací předkladatele, typ návrhu, fázi a datum, jak je má
  web, a hlasování, která jsou krokem jeho historie, bez počtů hlasů (`hlasovani_celkem`, počty dá
  `hlasovani_k_tisku`); u projevu řečníka, klub a autorizaci. Nejvýš 10 tisků (podle počtu důvodů) a 10 projevů
  (od nejpodobnějšího). Program z doby před začátkem období a volební program vrátí `bez_vysledku` s důvodem.
  Prahy a přesnost důvodů u tisků měří `python -m eval.souvisejici` nad označenou sadou
  `eval/souvisejici_body.json` (proti kopii dat s embeddingy); poslední výsledek je
  v `eval/vysledky/2026-12-14-souvisejici.md`.

Sémantické hledání (embeddingy) přijde v další fázi.

### Změny rozhraní (větev mcp-kvalita)

- Nenalezený tisk, PN, projev, osoba, schůze nebo celek vrací chybu nástroje (`isError`), ne text v odpovědi.
- `get_pn` už nemá parametr `s_textem`; text PN je přes `osnova_textu(pn=…)` a `get_cel` (`osnova_dostupna`).
- Hledání odmítne příliš krátký dotaz (žádné slovo o 3 a více znacích) jako chybu nástroje.
- Seznamy mají `celkem`, `offset` a `dalsi_offset`; `klub` se hledá podle začátku zkratky nebo názvu.

### Změny rozhraní (větev mcp-rozprava)

- `projevy_k_tisku` hledá přes `projev_tisk`: projevy sloučené rozpravy (tisky 76 a 77) vrátí u obou tisků; nový filtr
  `druh` a pole `druh` v řádcích.
- `hledej_v_projevech`, `projevy_recnika` a `zmeny_projevu` filtrují `ct` přes `projev_tisk` (projevy sloučené rozpravy
  u obou tisků).
- `get_tisk`: `projevy` a `body_poradu` počítá z `projev_tisk`; `body_poradu` má jednu položku na schůzi (`body` = čísla
  bodů, `projevu`, `projevu_vse`), i u schůze bez projevů a u sloučené rozpravy.
- `get_pn`: `projevy` (nejvýš 20 projevů, které PN zmiňují) a `projevy_celkem`.
- Projev v bodu bez tisku (interpelace, volby) už nedědí tisk z nadpisu předchozího bodu.

## Eval

Sada otázek `eval/otazky.json` se pouští proti běžícímu MCP serveru (z adresáře `rag/`):

```bash
MCP_TOKEN=… python -m eval.run --url https://<doména>/mcp                 # celá sada
MCP_TOKEN=… python -m eval.run --url https://<doména>/mcp --jen-faze dnes,pr2
```

Token se čte jen z proměnné prostředí `MCP_TOKEN` (ne z argumentu ani souboru). Výsledek se zapíše
do `eval/vysledky/RRRR-MM-DD.md` (výběr fází do `RRRR-MM-DD-<fáze>.md`) a porovná s posledním během stejného druhu.
`--jen-faze` bez odpovídající otázky skončí kódem 2.

## Sentry

Ingest i MCP server hlásí neošetřené chyby do Sentry (`sentry-sdk`, modul `hlidac_rag/sentry.py`).
Zapíná se proměnnou `SENTRY_DSN_RAG` v `docker/.env` (do kontejnerů jde jako `SENTRY_DSN`); prázdná = vypnuto.
Události nesou tag `component` (`ingest` / `mcp`) a release z `SENTRY_RELEASE`. Před odesláním se z nich odstraní
citlivé klíče, e-maily, IP adresy, tokeny, hesla z řetězců připojení (`password=…`) a cesty serveru (stejná pravidla
jako PHP `app/Sentry.php`); lokální proměnné framů se neposílají. `ToolError` (očekávané chyby nástrojů) se neodesílá.
Limit: každý proces pošle nejvýš 5 událostí za hodinu a stejný otisk jen jednou za hodinu.

## Embeddingy a hledání podle významu (schéma `rag`, fáze 4)

`hledej_v_projevech` a `hledej_v_textech` mají parametr `rezim`: `auto` (výchozí) sloučí výsledky podle slov
(fulltext, top 50) a podle významu (vektory, top 50) metodou RRF (k = 60), `fulltext` hledá jen slova, `vyznam`
jen vektory. Odpověď nese `rezim_pouzity` (`hybrid` | `vyznam` | `fulltext`) a u každé položky `shoda`
(`slova` | `vyznam` | `obe`). Když není klíč, index je prázdný, API neodpoví do 3 s nebo je vyčerpaný denní strop,
hledá se jen podle slov a `poznamka` řekne proč. Prázdný dotaz s filtrem v `hledej_v_textech` je vždy lexikální.

- Data: `rag.usek` (`schema_embeddingy.sql`, pgvector `halfvec(1024)`, HNSW). Úsek = kus projevu (od 200 znaků)
  nebo celku textu do 2 400 znaků s překryvem ~300, embeduje se s hlavičkou (řečník, klub, datum, schůze, bod,
  tisky; u celku tisk/PN, název, cesta, měněný zákon). Z jednoho projevu nebo celku jdou do výsledků nejvýš 2 úseky.
- Indexování: krok 6 v `python -m hlidac_rag.run` po textech, jen nové a změněné zdroje (otisk textu a údajů
  hlavičky v SQL; změna modelu = přeindexování), zrušené projevy a nedostupné dokumenty úseky ztratí. Zdroj se
  zapisuje celý v jedné transakci. Úvodní indexace ručně s vyšším stropem:
  `python -m hlidac_rag.run --jen-embeddingy --embed-max-tokenu 40000000`.
- Proměnné: `OPENAI_API_KEY` (bez něj se indexování přeskočí a hledá se jen podle slov; klíč nikdy do repa ani
  logu), `EMBED_MODEL` (výchozí `text-embedding-3-large`), `EMBED_DIM` (1024, musí sedět se sloupcem),
  `EMBED_MAX_TOKENS_PER_RUN` (strop tokenů za hodinový běh, výchozí 3 000 000; odhad 2 znaky na token),
  `EMBED_DOTAZY_DEN` (denní strop embeddingů dotazů v procesu MCP napříč tokeny, výchozí 20 000, den podle UTC), `EMBED_MAX_VZDALENOST` (práh kosinové vzdálenosti hustých výsledků, výchozí 0,60: věcné
  dotazy mají nejbližší úseky 0,43–0,55, nesouvisející 0,61+, takže dotaz mimo témata Sněmovny podle významu nic nevrátí).
- Cena: `-large` 0,13 USD, `-small` 0,02 USD za milion tokenů. Čeština s hlavičkami vychází na 2,2 znaku na
  token (změřeno na vzorku), celý korpus (~65 mil. znaků textu) tedy odhadem 35–40 mil. tokenů, asi 5 USD s `-large`. Výsledek běhu (úseky, tokeny, odhad USD) je v `steno.beh` a
  v `stav_dat` (`embeddingy`, `steno_last_result.embeddingy`). Během indexace se součty zapisují do
  `steno.beh.vysledek.embeddingy` po každé dávce (`bezi: true`); běh ukončený zvenku (restart kontejneru při
  redeployi, ukončené `docker compose exec`) označí další běh `nedokonceno: true` a zaplacené tokeny v záznamu
  zůstanou. Úvodní indexaci proto nepouštět těsně před redeployem. Oba stropy nastavuje `docker/docker-compose.yml`.
- Porovnání modelů na vzorku (jen proti lokální kopii dat):
  `DATABASE_URL=… python -m eval.porovnani_modelu --vzorek 1500` (odhad ceny předem, nad 0,50 USD jen s `--ano`;
  recall@10/@20 na otázkách fáze 4 s polem `cile` v `eval/otazky.json`).
