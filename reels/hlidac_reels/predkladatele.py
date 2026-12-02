"""Snímek předkladatele a klubu u zveřejněných Reels (#184).

Při zveřejnění videa se zapíše, ke kterému tisku a PN patří a kdo je předložil (typ předkladatele, klub ke dni
předložení). Data jsou pro analýzu vyváženosti (#128, #185); co nejde určit, je „neurceno“, nic se nedomýšlí.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

NEURCENO = "neurceno"
NAPRIC = "napric_kluby"

# tisky.typ_navrhu → typ předkladatele
TYPES = {"vládní": "vlada", "poslanecký": "poslanci", "senátní": "senat", "krajský": "kraj"}


@dataclass(frozen=True)
class Radek:
    ct: int | None
    pn: int | None
    predmet: str
    typ_predkladatele: str
    klub: str | None
    kluby_vsechny: list[str] = field(default_factory=list)


def _unique(items) -> list[str]:
    """Kluby bez prázdných hodnot a opakování, v pořadí výskytu."""
    out: list[str] = []
    for item in items:
        item = (item or "").strip()
        if item and item not in out:
            out.append(item)
    return out


def _clubs(tisk: dict) -> tuple[str | None, list[str]]:
    """(klub prvního navrhovatele, všechny kluby skupiny) z tisky.navrhovatele, jinak z tisky.navrhovatel_klub."""
    first, all_clubs = None, []
    raw = tisk.get("navrhovatele")
    if raw:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            data = None
        if isinstance(data, dict):
            prvni = data.get("prvni")
            if isinstance(prvni, dict):
                first = (prvni.get("klub") or "").strip() or None
            if isinstance(data.get("kluby"), dict):
                all_clubs = _unique(data["kluby"].keys())
    parts = (tisk.get("navrhovatel_klub") or "").split(",")
    if first is None and parts:
        first = parts[0].strip() or None
    if not all_clubs:
        all_clubs = _unique(parts)
    if first and first not in all_clubs:
        all_clubs.insert(0, first)
    return first, all_clubs


def classify_tisk(ct: int | None, tisk: dict | None) -> Radek:
    """Řádek snímku pro celý tisk podle tisky.typ_navrhu, navrhovatel_klub a navrhovatele."""
    if ct is None or tisk is None:
        return Radek(ct, None, "tisk", NEURCENO, None, [])
    typ = TYPES.get((tisk.get("typ_navrhu") or "").strip(), NEURCENO)
    if typ != "poslanci":
        return Radek(ct, None, "tisk", typ, None, [])
    first, all_clubs = _clubs(tisk)
    if not first:
        return Radek(ct, None, "tisk", typ, NEURCENO, all_clubs)
    return Radek(ct, None, "tisk", typ, NAPRIC if len(all_clubs) > 1 else first, all_clubs)


def classify_pn(ct: int | None, cislo: int, pn: dict | None) -> Radek:
    """Řádek snímku pro jeden PN podle pn.klub (klub ke dni podání); bez klubu se typ nedomýšlí."""
    club = ((pn or {}).get("klub") or "").strip()
    if not club:
        return Radek(ct, cislo, "pn", NEURCENO, NEURCENO, [])
    return Radek(ct, cislo, "pn", "poslanci", club, [club])
