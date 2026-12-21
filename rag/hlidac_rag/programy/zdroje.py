"""Programové dokumenty rozdělené na body (schéma programy).

Jen oficiální zdroje: programová prohlášení vlády z vlada.gov.cz (robots.txt webu jejich adresy nezakazuje)
a volební programy z webů stran, které je vydaly.
Dokument je buď stránka HTML, kterou ingest stahuje a dělí (parser.py), nebo datový soubor v programy/data s body
připravenými jednou z PDF (prevod_pdf.py) nebo z archivní kopie stránky (prevod_html.py); ten se nestahuje. Další
dokument = další položka ZDROJE a test rozdělení nad uloženou kopií jeho stránky (tests/test_programy_parser.py)
nebo test datového souboru (tests/test_programy_prevod_pdf.py, tests/test_programy_volby_2025.py).

Jedno prohlášení může mít víc znění (vláda ho po čase upraví). Každé znění je samostatný dokument s vlastním klíčem,
datem a adresou; nástroje je neporovnávají.

Volební programy se přidávají jen za všechny subjekty zvolené do Sněmovny najednou a ve stejné podobě: znění z kopie
v archivu pořízené před koncem voleb, stejné datum (první den voleb) a datový soubor s adresou na webu strany,
adresou kopie a SHA-256. Při pozdější změně na webu strany platí uložené znění.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Zdroj:
    klic: str                        # stálý klíč dokumentu (programy.dokument.klic), např. „vlada-2026“
    nazev: str
    vlastnik: str                    # komu program patří: vláda nebo strana jako celek, nikdy jednotlivec
    druh: str                        # „vlada“ = programové prohlášení vlády, „volebni“ = volební program
    datum: str                       # RRRR-MM-DD: den, kdy vlastník dokument schválil; u volebního programu
                                     # první den voleb, pro které byl vydán (stejný pro všechny strany)
    url: str                         # stránka nebo PDF zdroje; na ni vede odkaz u každého bodu
    # stránka HTML (stahuje se z url):
    kontejner: tuple[str, str, str] | None = None   # (značka, atribut, část hodnoty): čte se jen první takový prvek
    od: str | None = None            # regulární výraz: program začíná prvním nadpisem, který mu odpovídá
    vzor_kapitoly: str | None = None  # nadpis, který mu odpovídá, je kapitola; každý jiný nadpis je její oddíl
    min_bodu: int = 1                # méně bodů = stránka změnila strukturu: chyba, dosavadní body zůstanou
    tucny_odstavec_je_oddil: bool = False   # odstavec psaný celý tučně je nadpis oddílu, ne bod
    # body připravené jednou z PDF nebo z archivní kopie stránky (nestahuje se):
    soubor: str | None = None        # jméno datového souboru v hlidac_rag/programy/data


VOLBY_2025 = "2025-10-03"            # první den voleb do Poslanecké sněmovny 2025

ZDROJE: tuple[Zdroj, ...] = (
    Zdroj(
        klic="vlada-2026",
        nazev="Programové prohlášení vlády Andreje Babiše",
        # vlastník i datum podle úvodní věty stránky: „Vláda Andreje Babiše schválila dne 5. ledna 2026 své
        # programové prohlášení.“ Vlastník je vláda jako sbor, ne její předseda.
        vlastnik="vláda Andreje Babiše",
        druh="vlada",
        datum="2026-01-05",
        url="https://vlada.gov.cz/cz/vlada/programove-prohlaseni/programove-prohlaseni-vlady-224629/",
        kontejner=("article", "class", "article"),
        od=r"^1\. Preambule",
        vzor_kapitoly=r"^\d+\. ",   # „3. Vnitřní bezpečnost a veřejná správa“
        min_bodu=200,               # stránka stažená 14. 12. 2026 dává 403 bodů
    ),
    # Prohlášení vlády Petra Fialy má dvě znění. Stránka z 1. 3. 2023 je uvádí větou: „Vláda Petra Fialy schválila
    # 6. ledna 2022 Programové prohlášení vlády České republiky. Jeho upravenou podobu schválil kabinet na jednání
    # ve středu 1. března 2023.“ Znění z ledna 2022 je jen v PDF; stránka nese upravené znění.
    Zdroj(
        klic="vlada-2022",
        nazev="Programové prohlášení vlády Petra Fialy",
        vlastnik="vláda Petra Fialy",
        druh="vlada",
        datum="2022-01-06",
        url="https://vlada.gov.cz/assets/jednani-vlady/programove-prohlaseni/"
            "programove-prohlaseni-vlady-Petra-Fialy.pdf",
        min_bodu=500,               # datový soubor má 605 bodů
        soubor="vlada-2022.json",   # otisk PDF, odkaz na archivní kopii a postup převodu jsou v souboru
    ),
    Zdroj(
        klic="vlada-2022-upravene",
        nazev="Programové prohlášení vlády Petra Fialy, upravené znění z 1. 3. 2023",
        vlastnik="vláda Petra Fialy",
        druh="vlada",
        datum="2023-03-01",
        url="https://vlada.gov.cz/cz/programove-prohlaseni-vlady-193547/",
        kontejner=("article", "class", "article"),
        od=r"^Preambule$",
        vzor_kapitoly=r".",         # kapitoly nejsou číslované: každý nadpis je kapitola, oddíly jsou tučné odstavce
        min_bodu=300,               # stránka stažená 4. 12. 2026 dává 615 bodů
        tucny_odstavec_je_oddil=True,
    ),
    # Volební programy subjektů zvolených do Sněmovny ve volbách 3. a 4. 10. 2025, všech šest stejně: datový soubor
    # se zněním z kopie ve Wayback Machine pořízené před koncem voleb (adresa kopie a SHA-256 jsou v souboru),
    # url je adresa téhož dokumentu na webu strany. Pět programů je PDF (prevod_pdf.py), program STAN vyšel jen jako
    # stránka (prevod_html.py). Vlastník je strana, hnutí nebo koalice jako celek. Pořadí je abecední podle klíče.
    Zdroj(
        klic="ano-2025",
        nazev="Volební program hnutí ANO pro volby do Poslanecké sněmovny 2025",
        vlastnik="ANO 2011",
        druh="volebni",
        datum=VOLBY_2025,
        url="https://www.anobudelip.cz/file/edee/ke-stazeni/volebni-program-2025.pdf",
        min_bodu=250,            # datový soubor má 325 bodů
        soubor="ano-2025.json",
    ),
    Zdroj(
        klic="motoriste-2025",
        nazev="Volební program Motoristů sobě pro volby do Poslanecké sněmovny 2025",
        vlastnik="Motoristé sobě",
        druh="volebni",
        datum=VOLBY_2025,
        url="https://motoristesobe.cz/wp-content/uploads/Volebni_program-2025_MOTORISTE-SOBE.pdf",
        min_bodu=200,            # datový soubor má 278 bodů
        soubor="motoriste-2025.json",
    ),
    Zdroj(
        klic="pirati-2025",
        nazev="Volební program Pirátů pro volby do Poslanecké sněmovny 2025",
        vlastnik="Česká pirátská strana",
        druh="volebni",
        datum=VOLBY_2025,
        url="https://majak.pirati.cz/documents/506/PROGRAM_PIRATU_2025.pdf",
        min_bodu=130,            # datový soubor má 173 bodů
        soubor="pirati-2025.json",
    ),
    Zdroj(
        klic="spd-2025",
        nazev="Volební program SPD pro volby do Poslanecké sněmovny 2025",
        vlastnik="Svoboda a přímá demokracie (SPD)",
        druh="volebni",
        datum=VOLBY_2025,
        url="https://spd.cz/wp-content/uploads/2025/09/"
            "Program-SPD-pro-volby-do-Poslanecke-snemovny-2025.pdf",
        min_bodu=110,            # datový soubor má 152 bodů
        soubor="spd-2025.json",
    ),
    Zdroj(
        klic="spolu-2025",
        nazev="Volební program koalice SPOLU pro volby do Poslanecké sněmovny 2025",
        vlastnik="koalice SPOLU (ODS, KDU-ČSL, TOP 09)",
        druh="volebni",
        datum=VOLBY_2025,
        url="https://spolu25.cz/pdf/SPOLU-program-2025.pdf",
        min_bodu=100,            # datový soubor má 141 bodů
        soubor="spolu-2025.json",
    ),
    Zdroj(
        klic="stan-2025",
        nazev="Volební program hnutí STAN pro volby do Poslanecké sněmovny 2025",
        vlastnik="Starostové a nezávislí (STAN)",
        druh="volebni",
        datum=VOLBY_2025,
        url="https://www.starostove.cz/dobry-program-detailne",
        min_bodu=550,            # datový soubor má 747 bodů
        soubor="stan-2025.json",
    ),
)
