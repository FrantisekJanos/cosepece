"""Souhrn průchodu Senátem z kroků historie tisku (#271): stejná pravidla a věty jako Analyzer::senate() webu."""
from __future__ import annotations

from hlidac_rag.nastroje import _senat as senat


def K(datum, typ_stavu, akce_id, id_hlasovani=None):
    return {"datum": datum, "typ_stavu": typ_stavu, "akce_id": akce_id, "id_hlasovani": id_hlasovani}


# tisk 163 (pořadí kroků podle MCP get_tisk(163, kroky) 21. 12. 2026, čísla stavů a akcí podle Analyzer.php):
# Senát zamítl 22. 4., Sněmovna setrvala 24. 4.
# V historii se krok jmenuje „Prezident / setrváno“, protože tisk po něm míří k prezidentovi.
TISK_163 = [K("2026-04-15 00:00:00", 12, 3), K("2026-04-22 00:00:00", 14, 27), K("2026-04-22 14:22:00", 14, 4),
            K("2026-04-24 00:00:00", 8, 20), K("2026-04-24 00:00:00", 8, 9), K("2026-05-11 00:00:00", 10, 5)]
# zákon vrácený Senátem, přehlasovaný, vetovaný a znovu přehlasovaný (tisk 76; shodný případ jako tisk 90 v testech webu)
TISK_S_VETEM = [K("2026-07-10", 12, 3), K("2026-08-24", 14, 27), K("2026-09-08", 8, 20, 88449),
                K("2026-09-17", 13, 7), K("2026-10-14", 10, 20), K("2026-10-19", 99, 1)]


def test_prehlasovani_senatu_neni_hlasovani_u_prezidenta():
    s = senat.prubeh(TISK_163)
    assert (s["doruceno"], s["vysledek"], s["rozhodnuto"]) == ("2026-04-15", "zamitnut", "2026-04-22")
    assert (s["snemovna"], s["snemovna_datum"], s["veto"], s["veto_prehlasovano"]) == ("setrvala", "2026-04-24", None, None)
    assert s["popis"] == ["Senát návrh zamítl (22. 4. 2026).",
                          "Sněmovna setrvala na původním znění a Senát přehlasovala (24. 4. 2026, 2 dny poté)."]


def test_veto_a_jeho_prehlasovani():
    s = senat.prubeh(TISK_S_VETEM)
    assert (s["vysledek"], s["snemovna"], s["veto"], s["veto_prehlasovano"]) == (
        "zamitnut", "setrvala", "2026-09-17", "2026-10-14")
    assert s["popis"][-2:] == ["Prezident zákon nepodepsal a vrátil ho Sněmovně (17. 9. 2026).",
                               "Sněmovna na zákonu setrvala a veto prezidenta přehlasovala (14. 10. 2026)."]


def test_navrh_ktery_do_senatu_nedosel_nema_souhrn():
    assert senat.prubeh([K("2026-01-01", 1, 1), K("2026-02-01", 5, 2)]) is None
    assert senat.prubeh([]) is None
    # akce 20 mimo kroky po Senátu nebo po vetu nic neznamená
    assert senat.vyznamy([K("2026-01-01", 1, 1), K("2026-02-01", 5, 20)]) == []


def test_cekajici_senat_ma_lhutu_a_prijeti_zneni_senatu():
    s = senat.prubeh([K("2026-12-01", 12, 3)])
    assert s["vysledek"] is None and s["lhuta_do"] == "2026-12-31"
    assert s["popis"] == ["Senát návrh dostal 1. 12. 2026. Na projednání má 30 dní, tedy do 31. 12. 2026."]
    s = senat.prubeh([K("2026-05-26", 12, 3), K("2026-06-10", 63, 24), K("2026-06-11", 8, 15)])
    assert (s["vysledek"], s["snemovna"]) == ("vracen", "prijala")
    assert s["popis"][1] == "Sněmovna přijala znění s pozměňovacími návrhy Senátu (11. 6. 2026, den poté)."
    # nové doručení Senátu ruší dřívější výsledek (návrh vrácený a znovu postoupený)
    s = senat.prubeh([K("2026-01-01", 12, 3), K("2026-01-20", 14, 27), K("2026-03-01", 12, 3)])
    assert (s["doruceno"], s["vysledek"]) == ("2026-03-01", None)


def test_vyznamy_kroku_s_hlasovanim():
    v = senat.vyznamy(TISK_S_VETEM)
    assert v == [{"den": "2026-09-08", "vyznam": senat.PREHLASOVAN_SENAT, "id_hlasovani": 88449},
                 {"den": "2026-10-14", "vyznam": senat.PREHLASOVANO_VETO, "id_hlasovani": None}]
    assert "prezident" not in senat.PREHLASOVAN_SENAT.lower()      # přehlasování Senátu se nesmí plést s vetem


# ---------------------------------------------------------------- get_tisk a seznam_tisku

def test_get_tisk_s_kroky_vraci_souhrn_senatu_a_kroky_beze_zmeny():
    from test_tools import _STATS, _TISK_ROW, FakeConn

    from hlidac_rag import tools
    kroky = [{**k, "stav": "Prezident" if k["akce_id"] == 20 else "x", "akce": "setrváno" if k["akce_id"] == 20 else "y"}
             for k in TISK_163]
    r = tools.get_tisk(FakeConn([_TISK_ROW], [], [_STATS], kroky, [{"ok": False}]), 163, ["kroky"])
    assert r["senat"]["snemovna"] == "setrvala" and "Senát přehlasovala" in r["senat"]["popis"][1]
    assert set(r["kroky"][0]) == {"datum", "stav", "akce"}                # čísla stavů a akcí ven nejdou
    assert {"stav": "Prezident", "akce": "setrváno", "datum": "2026-04-24 00:00:00"} in r["kroky"]
    r = tools.get_tisk(FakeConn([_TISK_ROW], [], [_STATS], [], [{"ok": False}]), 163, ["kroky"])
    assert r["senat"] is None
    assert "senat" not in tools.get_tisk(FakeConn([_TISK_ROW], [], [_STATS], [], [{"ok": False}]), 163, ["zakony"])


def test_seznam_tisku_odmitne_neznamy_filtr_senatu():
    import pytest
    from test_tools import FakeConn

    from hlidac_rag import tools
    with pytest.raises(ValueError, match="prehlasovan"):
        tools.seznam_tisku(FakeConn([]), senat="prehlasovano'; DROP TABLE tisky; --")
    c = FakeConn([])
    assert "filtr_senat" not in tools.seznam_tisku(c) and "kroky" not in c.sql[0]


SCHEMA = "test_senat_php"


def pg(test):
    import os

    import pytest
    test = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="bez DATABASE_URL (PostgreSQL)")(test)
    return pytest.mark.pg(test)


@pg
def test_seznam_tisku_filtr_senatu_nad_databazi():
    import pytest

    from hlidac_rag import db, tools
    c = db.connect()
    if not c.execute("SELECT current_database()").fetchone()[0].endswith("_test"):
        c.close()
        pytest.skip("databáze nekončí na _test")
    try:
        with c.cursor() as cur:
            cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
            cur.execute(f"""CREATE SCHEMA {SCHEMA};
                CREATE TABLE {SCHEMA}.tisky (ct int PRIMARY KEY, typ_navrhu varchar(20), nazev varchar(255),
                  uplny_nazev text, navrhovatel varchar(255), predlozeno varchar(10), faze varchar(60),
                  posledni varchar(19), pn_count int, zakony varchar(255), sbirka varchar(20), score int);
                CREATE TABLE {SCHEMA}.kroky (id_hist int PRIMARY KEY, id_tisk int, ct int NOT NULL, datum varchar(19),
                  typ_stavu int, stav varchar(120), akce_id int, akce varchar(120), id_hlasovani int);
                SET search_path TO {SCHEMA}, public""")
            for ct in (76, 163, 200, 201, 202):
                cur.execute("INSERT INTO tisky (ct, nazev, score) VALUES (%s, %s, %s)", (ct, f"Tisk {ct}", ct))
            id_hist = 0
            for ct, kroky in ((163, TISK_163), (76, TISK_S_VETEM),
                              (200, [K("2026-05-26", 12, 3), K("2026-06-10", 63, 24), K("2026-06-11", 8, 15)]),
                              (201, [K("2026-01-01", 1, 1), K("2026-02-01", 5, 20)]),       # akce 20 mimo Senát
                              (202, [K("2026-05-26", 12, 3), K("2026-06-10", 8, 21)])):      # Senát schválil
                for k in kroky:
                    id_hist += 1
                    cur.execute("INSERT INTO kroky (id_hist, ct, datum, typ_stavu, akce_id) VALUES (%s, %s, %s, %s, %s)",
                                (id_hist, ct, k["datum"], k["typ_stavu"], k["akce_id"]))

        def cts(hodnota):
            return sorted(t["ct"] for t in tools.seznam_tisku(c, senat=hodnota)["tisky"])

        assert cts("prehlasovan") == [76, 163]
        assert cts("zamitnut") == [76, 163] and cts("vracen") == [200]
        assert cts("veto") == [76] and cts("veto_prehlasovano") == [76]
        assert len(tools.seznam_tisku(c)["tisky"]) == 5
        # filtr odpovídá souhrnu z get_tisk: stejná pravidla na obou místech
        for hodnota, klic in (("prehlasovan", "snemovna"), ("veto", "veto"), ("veto_prehlasovano", "veto_prehlasovano")):
            for ct in (76, 163, 200, 201, 202):
                kroky = tools._rows(c, "SELECT datum, typ_stavu, akce_id FROM kroky WHERE ct = %s ORDER BY datum, id_hist", (ct,))
                s = senat.prubeh(kroky) or {}
                ma = s.get(klic) == "setrvala" if klic == "snemovna" else bool(s.get(klic))
                assert (ct in cts(hodnota)) == ma, (hodnota, ct)
    finally:
        c.rollback()
        c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        c.commit()
        c.close()
