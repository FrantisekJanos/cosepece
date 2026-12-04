"""Poslanecké kluby aktuálního složení Sněmovny pro šablony zrcadlových scénářů (`za_kluby`).

Zdroj je stejný jako u ingestu (`hlidac_rag.psp.opendata`): poslanci.zip z otevřených dat psp.cz, orgány typu 1 pod
orgánem aktuálního období a jejich členství bez data konce. Klub bez současných členů a „Nezařazení“ se vynechají.
Po volbách se seznam změní sám, scénáře se nepřepisují.
"""
from __future__ import annotations

import zipfile

from hlidac_rag.psp import opendata
from hlidac_rag.psp.http import Fetcher
from hlidac_rag.tools import unaccent_py

NEZARAZENI = "nezaraz"      # zkratka „Nezařaz“ (Nezařazení), porovnává se bez diakritiky
_PREDPONA = "Poslanecký klub "


def nazev_do_otazky(zkratka: str, nazev: str) -> str:
    """Název klubu do otázky: bez „Poslanecký klub“, se zkratkou v závorce, když se název od zkratky liší i bez mezer
    („Svoboda a přímá demokracie (SPD)“, ale „ANO 2011“ pro ANO2011 a „TOP 09“ pro TOP09)."""
    kratky = (nazev[len(_PREDPONA):] if nazev.startswith(_PREDPONA) else nazev).strip() or zkratka
    if zkratka.replace(" ", "").lower() == kratky.replace(" ", "").lower():
        return kratky
    return f"{kratky} ({zkratka})"


def kluby_ze_zipu(poslanci: zipfile.ZipFile) -> list[tuple[str, str]]:
    """[(zkratka, název do otázky)] klubů aktuálního období se současnými členy, seřazené podle zkratky."""
    id_org, _ = opendata.current_period(poslanci)
    kluby = {c[0]: (c[3], c[4]) for c in opendata.rows(poslanci, "organy.unl") if c[2] == "1" and c[1] == str(id_org)}
    se_cleny = {c[1] for c in opendata.rows(poslanci, "zarazeni.unl")
                if c[1] in kluby and c[2] == "0" and not c[4].strip()}
    out = [(z, nazev_do_otazky(z, n)) for idk, (z, n) in kluby.items()
           if idk in se_cleny and not unaccent_py(z).lower().startswith(NEZARAZENI)]
    return sorted(out, key=lambda k: k[0].lower())


def aktualni_kluby(fetcher: Fetcher | None = None) -> list[tuple[str, str]]:
    """Stáhne poslanci.zip z psp.cz (jeden požadavek) a vrátí kluby aktuálního složení."""
    return kluby_ze_zipu(opendata.download(fetcher or Fetcher(), "poslanci"))


def z_argumentu(text: str) -> list[tuple[str, str]]:
    """--kluby „ANO2011=ANO 2011,ODS,Piráti“ → [(zkratka, název)]; bez „=“ je název zkratka."""
    out = []
    for cast in (c.strip() for c in text.split(",")):
        if cast:
            zkratka, _, nazev = cast.partition("=")
            out.append((zkratka.strip(), nazev.strip() or zkratka.strip()))
    return out
