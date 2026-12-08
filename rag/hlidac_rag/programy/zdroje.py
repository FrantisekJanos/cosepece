"""Programové dokumenty rozdělené na body (schéma programy).

Jen oficiální zdroje, zatím programová prohlášení vlády z vlada.gov.cz (robots.txt webu jejich adresy nezakazuje).
Dokument je buď stránka HTML, kterou ingest stahuje a dělí (parser.py), nebo datový soubor v programy/data s body
připravenými jednou z PDF (prevod_pdf.py); ten se nestahuje. Další dokument = další položka ZDROJE a test rozdělení
nad uloženou kopií jeho stránky (tests/test_programy_parser.py) nebo test datového souboru
(tests/test_programy_prevod_pdf.py).

Jedno prohlášení může mít víc znění (vláda ho po čase upraví). Každé znění je samostatný dokument s vlastním klíčem,
datem a adresou; nástroje je neporovnávají.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Zdroj:
    klic: str                        # stálý klíč dokumentu (programy.dokument.klic), např. „vlada-2026“
    nazev: str
    vlastnik: str                    # komu program patří: vláda nebo strana jako celek, nikdy jednotlivec
    druh: str                        # „vlada“
    datum: str                       # RRRR-MM-DD: den, kdy vlastník dokument schválil
    url: str                         # stránka nebo PDF zdroje; na ni vede odkaz u každého bodu
    # stránka HTML (stahuje se z url):
    kontejner: tuple[str, str, str] | None = None   # (značka, atribut, část hodnoty): čte se jen první takový prvek
    od: str | None = None            # regulární výraz: program začíná prvním nadpisem, který mu odpovídá
    vzor_kapitoly: str | None = None  # nadpis, který mu odpovídá, je kapitola; každý jiný nadpis je její oddíl
    min_bodu: int = 1                # méně bodů = stránka změnila strukturu: chyba, dosavadní body zůstanou
    tucny_odstavec_je_oddil: bool = False   # odstavec psaný celý tučně je nadpis oddílu, ne bod
    # body připravené jednou z PDF (nestahuje se):
    soubor: str | None = None        # jméno datového souboru v hlidac_rag/programy/data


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
        min_bodu=200,               # stránka stažená 27. 10. i 2. 12. 2026 dává 410 bodů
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
)
