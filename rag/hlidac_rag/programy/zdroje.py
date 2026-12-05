"""Programové dokumenty, které se stahují a dělí na body (schéma programy).

Jen oficiální zdroje. Zatím jediný: programové prohlášení vlády na vlada.gov.cz (jedna stránka HTML; robots.txt
webu cestu /cz/vlada/ nezakazuje). Další dokument = další položka ZDROJE a test rozdělení nad uloženou kopií
jeho stránky (tests/test_programy_parser.py).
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
    url: str                         # stránka zdroje; odtud se stahuje a na ni vede odkaz u každého bodu
    kontejner: tuple[str, str, str]  # (značka, atribut, část jeho hodnoty): čte se jen první takový prvek stránky
    od: str                          # regulární výraz: program začíná prvním nadpisem, který mu odpovídá
    vzor_kapitoly: str               # nadpis, který mu odpovídá, je kapitola; každý jiný nadpis je její oddíl
    min_bodu: int                    # méně bodů = stránka změnila strukturu: chyba, dosavadní body zůstanou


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
)
