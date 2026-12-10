"""Vyhodnocení nástroje souvisejici_k_bodu nad ručně označenou sadou bodů (eval/souvisejici_body.json).

Spuštění z adresáře rag/ proti LOKÁLNÍ databázi s kopií dat (tisky, texty, programy, rag.usek), nikdy proti produkci:
    DATABASE_URL=postgresql://…/hlidac_kopie OPENAI_API_KEY=… python -m eval.souvisejici [--falesne]

Pro každý bod sady spočítá, které tisky najde každý důvod sám (zakon, slova, vyznam do těsné a do volnější
vzdálenosti) a které vrátí nástroj jako celek, a porovná je s označením: ano = tisk upravuje to, o čem bod mluví,
castecne = mění zákon, který bod jmenuje, ale v jiné věci, jinak mimo. Přesnost je podíl „ano“ mezi nalezenými,
úplnost podíl nalezených mezi všemi „ano“ v sadě. Tisky s číslem nad tisky_do sada neoznačuje a vynechají se.
Každý bod stojí jeden embedding dotazu (zlomek centu za celou sadu). Výstup je markdown do stdout; --falesne
vypíše i nalezené tisky označené jako mimo a označené dvojice „ano“, které pravidlo nenašlo.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from hlidac_rag import db
from hlidac_rag.nastroje import souvisejici as s
from hlidac_rag.tools import _rows, _zkus_husty

SADA = Path(__file__).parent / "souvisejici_body.json"


def nacti_sadu(cesta: Path = SADA) -> dict:
    return json.loads(cesta.read_text(encoding="utf-8"))


def nalezy_bodu(conn, program: str, poradi: int, text: str) -> dict[str, set[int]]:
    """Tisky, které k bodu najde každý důvod sám a nástroj jako celek. Bod v databázi musí mít stejný text jako
    v sadě: označení platí pro konkrétní znění."""
    r = s._souvisejici_k_bodu(conn, program, poradi, zdroj="tisky")
    bod = r["bod"]
    if bod["text"] != text:
        raise ValueError(f"bod {poradi} programu {program} má v databázi jiný text než v sadě: {bod['text'][:80]!r}")
    out = {"nastroj": {t["ct"] for t in r["tisky"]},
           "zakon": set(s._tisky_podle_zakona(conn, s._zakony_v_bodu(conn, bod["text"]))),
           "slova": set(s._tisky_podle_slov(conn, s._vyznamna_slova(conn, bod["text"]))),
           "vyznam_tesny": set(), "vyznam_volny": set()}
    vektor, bez = s._vektor_bodu(conn, bod, ["tisky"])
    if vektor is None:
        raise ValueError(f"hledání podle významu není k dispozici: {bez['tisky']}")
    podobne, chyba = _zkus_husty(conn, lambda: s._tisky_podle_vyznamu(conn, vektor))
    if podobne is None:
        raise ValueError(chyba)
    out["vyznam_volny"] = set(podobne)
    out["vyznam_tesny"] = {ct for ct, d in podobne.items() if d["vzdalenost"] <= s.TESNA_VZDALENOST}
    return out


def vyhodnot(sada: dict, nalezy: dict[int, dict[str, set[int]]]) -> dict[str, dict]:
    """Součty za každé pravidlo: nalezeno, ano, castecne, mimo, úplnost (z dvojic „ano“), podíl nalezených ze všech
    označených dvojic (ano i částečně; „částečně“ má najít hlavně pravidlo zakon) a body bez tisku s nálezem."""
    oznaceni = {b["poradi"]: {t["ct"]: t["souvisi"] for t in b["tisky"]} for b in sada["body"]}
    vsech_ano = sum(1 for o in oznaceni.values() for v in o.values() if v == "ano")
    oznacenych = sum(len(o) for o in oznaceni.values())
    bez_tisku = {p for p, o in oznaceni.items() if not o}
    out: dict[str, dict] = {}
    for pravidlo in ("zakon", "slova", "vyznam_tesny", "vyznam_volny", "nastroj"):
        radek = {"nalezeno": 0, "ano": 0, "castecne": 0, "mimo": 0, "falesne": [], "nenalezene": [],
                 "bodu_bez_tisku_s_nalezem": 0}
        for poradi, n in nalezy.items():
            cts = {ct for ct in n[pravidlo] if ct <= sada["tisky_do"]}
            radek["bodu_bez_tisku_s_nalezem"] += bool(cts) and poradi in bez_tisku
            for ct in sorted(cts):
                o = oznaceni[poradi].get(ct, "mimo")
                radek["nalezeno"] += 1
                radek[o] += 1
                if o == "mimo":
                    radek["falesne"].append((poradi, ct))
            radek["nenalezene"] += [(poradi, ct) for ct, o in sorted(oznaceni[poradi].items())
                                    if o == "ano" and ct not in cts]
        radek["presnost"] = radek["ano"] / radek["nalezeno"] if radek["nalezeno"] else None
        radek["uplnost"] = radek["ano"] / vsech_ano if vsech_ano else None
        radek["z_oznacenych"] = (radek["ano"] + radek["castecne"]) / oznacenych if oznacenych else None
        out[pravidlo] = radek
    out["sada"] = {"bodu": len(oznaceni), "bodu_bez_tisku": len(bez_tisku), "ano": vsech_ano,
                   "oznacenych": oznacenych}
    return out


POPISY = {"zakon": "zakon (bod jmenuje zákon z názvu tisku)", "slova": f"slova ({s.MIN_SLOV}+ významná slova v celku)",
          "vyznam_tesny": f"vyznam do {s.TESNA_VZDALENOST}", "vyznam_volny": f"vyznam do {s.VOLNA_VZDALENOST}",
          "nastroj": "nástroj jako celek"}


def _podil(x: float | None) -> str:
    return "–" if x is None else f"{round(100 * x)} %"


def markdown(sada: dict, v: dict[str, dict], nazvy: dict[int, str], falesne: bool) -> str:
    sd = v["sada"]
    radky = [f"Sada {sada['program']}: {sd['bodu']} bodů, z toho {sd['bodu_bez_tisku']} bez souvisejícího tisku; "
             f"označených dvojic „ano“ {sd['ano']}, s „částečně“ {sd['oznacenych']}. Přesnost a úplnost se počítají "
             "z dvojic „ano“, sloupec „z označených“ ze všech označených dvojic.", "",
             "| pravidlo | nalezeno | ano | částečně | mimo | přesnost | úplnost | z označených "
             "| bodů bez tisku s nálezem |",
             "|---|---|---|---|---|---|---|---|---|"]
    for p, popis in POPISY.items():
        r = v[p]
        radky.append(f"| {popis} | {r['nalezeno']} | {r['ano']} | {r['castecne']} | {r['mimo']} "
                     f"| {_podil(r['presnost'])} | {_podil(r['uplnost'])} | {_podil(r['z_oznacenych'])} "
                     f"| {r['bodu_bez_tisku_s_nalezem']} z {sd['bodu_bez_tisku']} |")
    if falesne:
        for p, popis in POPISY.items():
            for nadpis, klic in (("Mimo", "falesne"), ("Nenalezené dvojice „ano“", "nenalezene")):
                radky += ["", f"{nadpis}, {popis}:"] + [f"- bod {poradi}: tisk {ct} {nazvy.get(ct, '')}".rstrip()
                                                       for poradi, ct in v[p][klic]]
    return "\n".join(radky)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Vyhodnocení souvisejici_k_bodu nad označenou sadou bodů.")
    ap.add_argument("--falesne", action="store_true", help="vypsat i omyly: nalezené mimo a nenalezené dvojice ano")
    args = ap.parse_args(argv)
    sada = nacti_sadu()
    with db.connect() as conn:
        nalezy = {b["poradi"]: nalezy_bodu(conn, sada["program"], b["poradi"], b["text"]) for b in sada["body"]}
        nazvy = {r["ct"]: r["nazev"]
                 for r in _rows(conn, "SELECT DISTINCT ON (ct) ct, nazev FROM tisky ORDER BY ct, id_tisk")}
        conn.rollback()
    print(markdown(sada, vyhodnot(sada, nalezy), nazvy, args.falesne))
    return 0


if __name__ == "__main__":
    sys.exit(main())
