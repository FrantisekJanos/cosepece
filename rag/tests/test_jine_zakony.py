"""Příznak priznaky.other_laws v get_pn: jen zákony, které jako přílepek počítá skóre webu (#250).

Vstup je společný soubor `tests/contract/pn-other-laws.json`, který čte i PHP test (tests/run.php, Scorer::pnOtherLaws):
zákony, které mění sám text návrhu, se odečtou, a při souvislosti potvrzené rozborem AI nezbyde žádný.
"""
import json
from pathlib import Path

import pytest

from hlidac_rag import tools
from test_tools import FakeConn, _pn_row

CONTRACT = Path(__file__).resolve().parents[2] / "tests" / "contract" / "pn-other-laws.json"
CASES = json.loads(CONTRACT.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[c["nazev"] for c in CASES])
def test_jine_zakony_podle_kontraktu(case):
    assert tools._jine_zakony(case["signals"], case["ai"], case["tisk_signals"]) == case["jine_zakony"]


def _get_pn(signals, ai=None, tisk_signals=None) -> dict:
    row = dict(_pn_row(), signals=json.dumps(signals), ai_json=json.dumps(ai) if ai is not None else None,
               tisk_signals=json.dumps(tisk_signals) if tisk_signals is not None else None)
    conn = FakeConn([row], [{"ok": False}], [{"ok": False}])
    r = tools.get_pn(conn, 894)
    assert "tisk_signals" not in r and "tisk_text" in conn.sql[0]
    return r


def test_get_pn_odecte_zakony_menene_navrhem():
    r = _get_pn({"other_laws": ["111/1994", "89/2012"], "large": 15000}, tisk_signals={"laws": ["111/1994"]})
    assert r["priznaky"] == {"other_laws": ["89/2012"], "large": 15000}


def test_get_pn_bez_prilepku_nema_klic():
    assert _get_pn({"other_laws": ["111/1994"], "large": 15000}, tisk_signals={"laws": ["111/1994"]})["priznaky"] == {"large": 15000}
    assert _get_pn({"other_laws": ["89/2012"]}, ai={"souvisi_s_predmetem": True})["priznaky"] == {}


def test_get_pn_novy_zakon_jen_se_znamym_textem_navrhu():
    # #255: tisk bez čísla zákona v názvu (no_title_laws); pomocný příznak se navenek nevydává
    signals = {"other_laws": ["89/2012", "273/2008"], "no_title_laws": True, "new_sections": 1}
    assert _get_pn(signals)["priznaky"] == {"new_sections": 1}
    assert _get_pn(signals, tisk_signals={"deadline": ["x"]})["priznaky"] == {"new_sections": 1}
    assert _get_pn(signals, tisk_signals={"laws": []})["priznaky"] == {"new_sections": 1, "other_laws": ["89/2012", "273/2008"]}
    assert _get_pn(signals, tisk_signals={"laws": ["273/2008"]})["priznaky"] == {"new_sections": 1, "other_laws": ["89/2012"]}


def test_get_pn_bez_textu_navrhu_nic_neodecita():
    assert _get_pn({"other_laws": ["89/2012"]})["priznaky"] == {"other_laws": ["89/2012"]}
    # starší řádek bez sloupce tisk_signals (falešné spojení v jiných testech) nespadne
    assert tools.get_pn(FakeConn([_pn_row()], [{"ok": False}], [{"ok": False}]), 894)["priznaky"] is None
