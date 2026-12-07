"""Dokument bez znění návrhu (tisk 87: jen „I.“ a důvodová zpráva, normativní část chars = 0).

Rozbor AI a vysvětlení z takového textu nedávají smysl: MCP i chat je nevydají a řeknou, že znění v dokumentu chybí.
"""
from __future__ import annotations

from hlidac_rag import tools
from test_tools import FakeConn, _STATS, _TISK_ROW, _pn_row

_AI = '{"titulek": "Text návrhu neobsahuje žádné normativní ustanovení", "shrnuti": "Nemění žádný zákon."}'


def _tt(chars: int, docx: str | None = "https://www.psp.cz/sqw/text/orig2.sqw?idd=1") -> dict:
    return {"ai_json": _AI, "ai_score": 0, "ai_model": "m", "signals": None, "chars": chars, "docx_url": docx}


def test_get_tisk_bez_zneni_nevyda_rozbor_a_rekne_proc():
    r = tools.get_tisk(FakeConn([_TISK_ROW], [], [_STATS], [_tt(0)], [{"ok": False}]), 87, ["rozbor"])
    roz = r["rozbor"]
    assert roz["ai"] is None and roz["ai_skore"] is None and roz["model"] is None
    assert roz["poznamka"] == tools.BEZ_ZNENI and roz["znaku_textu"] == 0
    assert "ai_pole" not in r


def test_get_tisk_bez_wordu_nema_poznamku_o_zneni():
    # tisk bez verze ve Wordu (172, 234): text nikdo nestáhl, o chybějícím znění nic nevíme
    r = tools.get_tisk(FakeConn([_TISK_ROW], [], [_STATS], [_tt(0, docx=None)], [{"ok": False}]), 172, ["rozbor"])
    assert r["rozbor"]["ai"] is None and "poznamka" not in r["rozbor"]


def test_get_tisk_se_znenim_vyda_rozbor():
    r = tools.get_tisk(FakeConn([_TISK_ROW], [], [_STATS], [_tt(3)], [{"ok": False}]), 231, ["rozbor"])
    assert r["rozbor"]["ai"]["shrnuti"] == "Nemění žádný zákon." and "poznamka" not in r["rozbor"]


def test_get_pn_bez_zneni_nevyda_rozbor_ani_v_praxi():
    row = dict(_pn_row(), chars=0, docx_url="https://www.psp.cz/x", ai_json=_AI,
               praxe_json='{"co_se_meni": "Věta."}', praxe_model="h")
    r = tools.get_pn(FakeConn([row], [{"ok": False}], [{"ok": False}]), 894)
    assert r["ai"] is None and r["v_praxi"] is None and r["ai_score"] is None and r["ai_model"] is None
    assert r["poznamka"] == tools.BEZ_ZNENI and "ai_pole" not in r


def test_pn_k_tisku_bez_zneni_nema_titulek():
    autori = [dict(osoba="A", n=1)]
    pn = [dict(cislo=1, id_osoba=1, osoba="A", klub=None, cas=None, ai_score=0, ai_json=_AI, ai_model="m",
               laws=None, chars=0, praxe_json='{"co_se_meni": "Věta."}', praxe_model="h")]
    r = tools.pn_k_tisku(FakeConn(autori, pn), 76)
    assert r["pn"][0]["titulek"] is None and r["pn"][0]["v_praxi"] is None and "ai_pole" not in r


def test_hledani_v_rozborech_vynecha_text_bez_zneni():
    conn = FakeConn([])
    tools.hledej_v_rozborech(conn, "vlajky")
    assert "x.chars > 0" in conn.sql[0]


def test_bez_zneni_podle_tisku_i_pn():
    assert tools._bez_zneni(FakeConn([{"chars": 0, "docx_url": "u"}]), 87, None) is True
    assert tools._bez_zneni(FakeConn([{"chars": 0, "docx_url": None}]), 172, None) is False
    assert tools._bez_zneni(FakeConn([{"chars": 5, "docx_url": "u"}]), 231, None) is False
    assert tools._bez_zneni(FakeConn([]), 999, None) is False
    conn = FakeConn([{"chars": 0, "docx_url": "u"}])
    assert tools._bez_zneni(conn, None, 822) is True and "pn_text" in conn.sql[0]
