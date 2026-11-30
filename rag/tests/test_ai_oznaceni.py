"""Označení textů od AI ve výstupu MCP (AI Act čl. 50, issue #170, audit A4 a D1).

Každý text, který napsal jazykový model, nese strojový příznak: odpověď vyjmenuje AI pole v ai_pole,
důvody skóre od AI mají ai=true a model, vysvětlení v_praxi ai=true. Jméno předkladatele v řádku hodnocení AI není.
"""
from __future__ import annotations

import json

from hlidac_rag import mcp_server, tools
from test_tools import FakeConn, _STATS, _TISK_ROW, _pn_row

_AI = ("Rozbor PN č. 2112 (Jana Testová, Klub): závažnost 9/10 – Rozsáhlá reforma zcela mimo předmět; "
       "3 z 40 PN se závažností ≥ 7")
_BILL = "Rozbor textu návrhu: závažnost 7/10 – Návrh zavádí nový poplatek"
_REASONS = [{"key": "ai", "points": 27, "label": _AI}, {"key": "ai_bill", "points": 21, "label": _BILL},
            {"key": "p90", "points": 10, "label": "Navrženo schválení už v 1. čtení (§ 90/2)"}]


def _tisk(reasons) -> dict:
    conn = FakeConn([dict(_TISK_ROW, reasons=json.dumps(reasons, ensure_ascii=False))], [], [_STATS],
                    [{"bill": "claude-opus-5-5", "pn": "claude-sonnet-5-5"}], [{"ok": False}])
    return tools.get_tisk(conn, 231, ["body"]), conn


def test_duvod_skore_od_ai_je_oznaceny_a_bez_jmena():
    r, conn = _tisk(_REASONS)
    ai, bill, p90 = r["reasons"]
    assert ai["label"] == ("Rozbor AI u PN č. 2112: závažnost 9/10 – podle AI: Rozsáhlá reforma zcela mimo předmět; "
                           "3 z 40 PN se závažností ≥ 7")
    assert "Testová" not in json.dumps(ai, ensure_ascii=False) and "Klub" not in ai["label"]
    assert ai["ai"] is True and ai["model"] == "claude-sonnet-5-5" and ai["pn"] == 2112
    assert bill["label"] == "Rozbor AI textu návrhu: závažnost 7/10 – podle AI: Návrh zavádí nový poplatek"
    assert bill["ai"] is True and bill["model"] == "claude-opus-5-5"
    assert "ai" not in p90 and "model" not in p90 and p90["label"].startswith("Navrženo")
    assert "reasons[ai=true].label" in r["ai_pole"]
    # model se hledá jen u důvodů od AI: k tisku a k PN z řádku
    assert conn.params[3] == (231, 2112)


def test_duvod_skore_uz_v_novem_tvaru_se_neprepisuje_podruhe():
    novy = "Rozbor AI u PN č. 5: závažnost 6/10 – podle AI: Text"
    r, _ = _tisk([{"key": "ai", "points": 9, "label": novy},
                  {"key": "ai_bill", "points": 4, "label": "Rozbor AI textu návrhu: závažnost 4/10 – podle AI: X"}])
    assert r["reasons"][0]["label"] == novy
    assert r["reasons"][1]["label"] == "Rozbor AI textu návrhu: závažnost 4/10 – podle AI: X"


def test_duvod_bez_oduvodneni_a_neznamy_tvar():
    r, _ = _tisk([{"key": "ai", "points": 9, "label": "Rozbor PN č. 7 (Jan Novák): závažnost 5/10; 1 z 2 PN"},
                  {"key": "ai_bill", "points": 4, "label": "Úplně jiný text"}])
    assert r["reasons"][0]["label"] == "Rozbor AI u PN č. 7: závažnost 5/10; 1 z 2 PN"
    assert r["reasons"][1]["label"] == "Podle AI: Úplně jiný text" and r["reasons"][1]["ai"] is True


def test_tisk_bez_ai_duvodu_nehleda_model_a_nema_ai_pole():
    conn = FakeConn([_TISK_ROW], [], [_STATS], [{"ok": False}])
    r = tools.get_tisk(conn, 231, ["body"])
    assert "ai_pole" not in r and len(conn.sql) == 4


def test_get_tisk_rozbor_je_v_ai_pole():
    tt = {"ai_json": '{"titulek": "T"}', "ai_score": 5, "ai_model": "m", "signals": None, "chars": 1, "docx_url": None}
    conn = FakeConn([_TISK_ROW], [], [_STATS], [tt], [{"ok": False}])
    r = tools.get_tisk(conn, 231, ["rozbor"])
    assert r["ai_pole"] == ["rozbor.ai"] and r["rozbor"]["model"] == "m"


def test_pn_k_tisku_oznaci_titulek_a_v_praxi():
    autori = [dict(osoba="A", n=2)]
    pn = [dict(cislo=1, id_osoba=1, osoba="A", klub=None, cas=None, ai_score=3, ai_json='{"titulek": "T"}',
               ai_model="claude-sonnet-5-5", laws=None, chars=1, praxe_json='{"co_se_meni": "Věta."}',
               praxe_model="claude-haiku-5-5"),
          dict(cislo=2, id_osoba=1, osoba="A", klub=None, cas=None, ai_score=None, ai_json=None, ai_model=None,
               laws=None, chars=1, praxe_json=None, praxe_model=None)]
    r = tools.pn_k_tisku(FakeConn(autori, pn), 76)
    assert r["ai_pole"] == ["pn[].titulek", "pn[].v_praxi"]
    assert r["ai_modely"] == {"titulek": ["claude-sonnet-5-5"], "v_praxi": ["claude-haiku-5-5"]}
    assert "ai_model" not in r["pn"][0] and "praxe_model" not in r["pn"][0]


def test_pn_k_tisku_bez_ai_textu_nema_ai_pole():
    autori = [dict(osoba="A", n=1)]
    pn = [dict(cislo=1, id_osoba=1, osoba="A", cas=None, ai_score=None, ai_json=None, laws=None, chars=1)]
    r = tools.pn_k_tisku(FakeConn(autori, pn), 76)
    assert "ai_pole" not in r and "ai_modely" not in r


def test_get_pn_oznaci_rozbor_a_v_praxi():
    row = dict(_pn_row(), ai_json='{"titulek": "T"}', praxe_json='{"co_se_meni": "Věta."}', praxe_model="h")
    r = tools.get_pn(FakeConn([row], [{"ok": False}], [{"ok": False}]), 894)
    assert r["ai_pole"] == ["ai", "v_praxi"]
    assert r["v_praxi"]["ai"] is True and r["v_praxi"]["model"] == "h" and r["ai_model"] == "m"


def test_get_pn_bez_ai_textu_nema_ai_pole():
    r = tools.get_pn(FakeConn([_pn_row()], [{"ok": False}], [{"ok": False}]), 894)
    assert "ai_pole" not in r


def test_instrukce_serveru_vysvetli_oznaceni_ai():
    i = mcp_server.INSTRUCTIONS
    assert "ai_pole" in i and "ai=true" in i and "jazykový model" in i
    assert "označ" in i  # při dalším zveřejnění zachovat označení AI
    assert "ai=true" in mcp_server.get_tisk.__doc__ and "ai_pole" in mcp_server.pn_k_tisku.__doc__
