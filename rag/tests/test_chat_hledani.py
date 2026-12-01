"""Hledání chatu, když přesná slova nic nenajdou (konverzace z 30. 11. 2026 o tisku 221)."""
import json
import logging

from hlidac_rag import tools
from hlidac_rag.chat import __main__ as sluzba
from hlidac_rag.chat import nastroje
from test_embed_hledani import FakeConn

AI_221 = json.dumps({
    "titulek": "Lhůta pro vrácení zemědělských dotací se zkracuje z 10 na 4 roky – i zpětně",
    "shrnuti": "Návrh zkracuje lhůty pro vrácení dotací a pro odvody.", "duvod": "Stát může vymáhat kratší dobu."})
AI_48 = json.dumps({"titulek": "Rostlinolékařská péče", "shrnuti": "Dotace zmiňuje okrajově."})


def _rozbory():
    return [dict(ct=48, nazev="Novela A", ai_json=AI_48, ai_model="m"),
            dict(ct=221, nazev="Novela B", ai_json=AI_221, ai_model="m"),
            dict(ct=5, nazev="Vadný", ai_json="{", ai_model="m"),
            dict(ct=6, nazev="Není objekt", ai_json="[]", ai_model="m")]


def test_rozbory_najdou_tisk_221_puvodni_otazkou():
    r = tools.hledej_v_rozborech(FakeConn(_rozbory()), "zkrácení vymáhání zpětných dotací z 10 let na 4 roky")
    assert r["tisky"][0]["ct"] == 221 and "z 10 na 4 roky" in r["tisky"][0]["titulek"]
    assert r["tisky"][0]["ai"] is True and r["tisky"][0]["model"] == "m" and r["ai_pole"]
    assert "48" not in [str(t["ct"]) for t in r["tisky"]]      # jediné společné slovo nestačí


def test_rozbory_v_adapteru_maji_tisk_i_oznaceny_rozbor():
    # podle slov nic, ani volněji; rozbor tisk přesto najde
    conn = FakeConn([dict(ok=True)], [dict(n=0)], [dict(n=0)], [], _rozbory())
    v = nastroje.vykonej(conn, "hledej_v_textech", {"dotaz": "vrácení dotací 4 roky"})
    assert not v.chyba and [p.klic for p in v.polozky][:2] == ["tisk:221", "rozbor:tisk:221"]
    assert v.polozky[1].meta["odvozeny"] is True
    assert "rozbory_ai" in v.text and nastroje.PRAZDNO not in v.text


def test_texty_po_nule_hledaji_volneji():
    radek = dict(druh="tisk", ct=221, cislo_pn=0, verze="puvodni", poradi=12, oznaceni="Čl. VI", cesta="Čl. VI",
                 docx_url=None, text="Lhůta pro zahájení řízení o vrácení dotace")
    conn = FakeConn([dict(ok=True)], [dict(n=0)], [dict(n=1)], [radek])
    r = tools.hledej_v_textech(conn, "promlčení vrácení dotace", rezim="fulltext", volne=True)
    assert r["celkem"] == 1 and r["vysledky"][0]["ct"] == 221 and r["vysledky"][0]["shoda"] == "cast_slov"
    assert "jen část slov" in r["poznamka"] and "«" in r["vysledky"][0]["uryvek"]


def test_mcp_fulltext_zustava_presny():
    r = tools.hledej_v_textech(FakeConn([dict(ok=True)], [dict(n=0)], []), "promlčení vrácení dotace", rezim="fulltext")
    assert r["celkem"] == 0


def test_chybejici_klic_openai_se_hlasi_pri_startu(caplog):
    with caplog.at_level(logging.ERROR):
        sluzba.zkontroluj_hledani()
    assert "CHAT_OPENAI_API_KEY" in caplog.text
