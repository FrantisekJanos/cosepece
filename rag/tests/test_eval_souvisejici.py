"""Testy vyhodnocení nástroje souvisejici_k_bodu (eval/souvisejici.py) a označené sady bodů; bez databáze."""
from __future__ import annotations

from pathlib import Path

from eval import souvisejici as e
from hlidac_rag.programy.parser import dekoduj, rozdel
from hlidac_rag.programy.zdroje import ZDROJE

STRANKA = Path(__file__).parent / "fixtures" / "programy" / "vlada-2026.html"

SADA = {"program": "vlada-2026", "tisky_do": 300, "body": [
    {"poradi": 3, "text": "A", "tisky": [{"ct": 10, "nazev": "N", "souvisi": "ano", "proc": "x"},
                                         {"ct": 11, "nazev": "N", "souvisi": "castecne", "proc": "x"},
                                         {"ct": 12, "nazev": "N", "souvisi": "ano", "proc": "x"}]},
    {"poradi": 13, "text": "B", "tisky": []},
    {"poradi": 23, "text": "C", "tisky": []},
]}
PRAZDNE = {"zakon": set(), "slova": set(), "vyznam_tesny": set(), "vyznam_volny": set(), "nastroj": set()}


def test_vyhodnot_pocita_presnost_uplnost_a_body_bez_tisku():
    nalezy = {3: {**PRAZDNE, "nastroj": {10, 11, 99}, "zakon": {11}},
              13: {**PRAZDNE, "nastroj": {50}},
              23: dict(PRAZDNE)}
    v = e.vyhodnot(SADA, nalezy)
    assert v["sada"] == {"bodu": 3, "bodu_bez_tisku": 2, "ano": 2, "oznacenych": 3}
    n = v["nastroj"]
    assert (n["nalezeno"], n["ano"], n["castecne"], n["mimo"]) == (4, 1, 1, 2)
    assert n["presnost"] == 0.25 and n["uplnost"] == 0.5
    assert n["falesne"] == [(3, 99), (13, 50)] and n["bodu_bez_tisku_s_nalezem"] == 1
    assert n["nenalezene"] == [(3, 12)]                      # označené „ano“, které pravidlo nenašlo
    z = v["zakon"]
    assert (z["nalezeno"], z["ano"], z["castecne"], z["presnost"], z["uplnost"]) == (1, 0, 1, 0.0, 0.0)
    assert v["slova"]["presnost"] is None and v["slova"]["uplnost"] == 0.0
    # z označených dvojic (ano i částečně) našel nástroj dvě ze tří, pravidlo zakon jednu: bez toho by výpadek
    # pravidla, které má najít hlavně „částečně“, nebyl vidět
    assert n["z_oznacenych"] == 2 / 3 and z["z_oznacenych"] == 1 / 3 and v["slova"]["z_oznacenych"] == 0.0


def test_vyhodnot_vynecha_tisky_nad_tisky_do():
    v = e.vyhodnot(SADA, {3: {**PRAZDNE, "nastroj": {10, 301}}, 13: {**PRAZDNE, "nastroj": {400}}, 23: dict(PRAZDNE)})
    assert v["nastroj"]["nalezeno"] == 1 and v["nastroj"]["bodu_bez_tisku_s_nalezem"] == 0


def test_markdown_ma_radek_za_kazde_pravidlo_a_vypis_omylu():
    nalezy = {3: {**PRAZDNE, "nastroj": {10, 99}}, 13: dict(PRAZDNE), 23: dict(PRAZDNE)}
    md = e.markdown(SADA, e.vyhodnot(SADA, nalezy), {99: "Novela z. o cenách", 12: "Novela z. o sportu"}, True)
    assert md.count("\n| ") == 6                                 # hlavička + pět pravidel
    assert "| nástroj jako celek | 2 | 1 | 0 | 1 | 50 % | 50 % | 33 % | 0 z 2 |" in md
    assert "| úplnost | z označených |" in md
    assert "- bod 3: tisk 99 Novela z. o cenách" in md
    assert "- bod 3: tisk 12 Novela z. o sportu" in md           # nenalezená dvojice „ano“
    assert "tisk 99" not in e.markdown(SADA, e.vyhodnot(SADA, nalezy), {}, False)


def test_sada_v_repu_je_platna():
    sada = e.nacti_sadu()
    body = sada["body"]
    assert 30 <= len(body) <= 50 and len({b["poradi"] for b in body}) == len(body)
    assert sada["program"] and sada["tisky_do"] > 0 and sada["oznaceno"]
    assert sum(1 for b in body if not b["tisky"]) >= 10          # i body, ke kterým žádný tisk není
    for b in body:
        # celý text bodu a název tisku, aby šla sada číst a zkontrolovat bez databáze
        assert len(b["text"]) > 20 and b["kapitola"] and len({t["ct"] for t in b["tisky"]}) == len(b["tisky"])
        assert all(t["souvisi"] in ("ano", "castecne") and t["proc"] and t["nazev"] and t["ct"] <= sada["tisky_do"]
                   for t in b["tisky"])


def test_nalezy_bodu_odmitnou_bod_s_jinym_textem_nez_v_sade(monkeypatch):
    """Sada je označená pro konkrétní znění bodu: kdyby se text v databázi lišil, označení neplatí."""
    import pytest

    monkeypatch.setattr(e.s, "_souvisejici_k_bodu", lambda conn, program, poradi, zdroj: {
        "bod": {"poradi": poradi, "kapitola": "K", "text": "Jiný text."}, "tisky": []})
    with pytest.raises(ValueError, match="bod 3 .* má v databázi jiný text"):
        e.nalezy_bodu(None, "vlada-2026", 3, "Text ze sady.")


def test_sada_v_repu_odpovida_bodum_ulozene_stranky():
    """Vyhodnocení bod hledá podle pořadí a odmítne jiný text: po změně rozdělení stránky se musí sada přečíslovat."""
    sada = e.nacti_sadu()
    zdroj = next(z for z in ZDROJE if z.klic == sada["program"])
    body = {b.poradi: b for b in rozdel(dekoduj(STRANKA.read_bytes()), zdroj)}
    for b in sada["body"]:
        assert (body[b["poradi"]].kapitola, body[b["poradi"]].text) == (b["kapitola"], b["text"]), b["poradi"]
