"""Pravidla snímku předkladatele a klubu u Reels (#184)."""
from __future__ import annotations

from hlidac_reels.predkladatele import Radek, classify_pn, classify_tisk


def _t(typ, kluby=None, json=None):
    return {"typ_navrhu": typ, "navrhovatel_klub": kluby, "navrhovatele": json}


def test_vladni():
    assert classify_tisk(5, _t("vládní")) == Radek(5, None, "tisk", "vlada", None, [])


def test_senat_a_kraj():
    assert classify_tisk(5, _t("senátní")).typ_predkladatele == "senat"
    assert classify_tisk(5, _t("krajský")).typ_predkladatele == "kraj"


def test_jeden_klub():
    r = classify_tisk(7, _t("poslanecký", "SPD,SPD"))
    assert (r.typ_predkladatele, r.klub, r.kluby_vsechny) == ("poslanci", "SPD", ["SPD"])


def test_napric():
    r = classify_tisk(8, _t("poslanecký", "ANO2011,,ODS"))
    assert r.klub == "napric_kluby" and r.kluby_vsechny == ["ANO2011", "ODS"]


def test_prazdna_polozka_neni_napric():
    assert classify_tisk(8, _t("poslanecký", "SPD,")).klub == "SPD"


def test_chybi_prvni_klub():
    assert classify_tisk(8, _t("poslanecký")).klub == "neurceno"
    assert classify_tisk(8, _t("poslanecký", ",SPD")).klub == "neurceno"


def test_json_navrhovatele():
    r = classify_tisk(9, _t("poslanecký", None,
                            '{"pocet":3,"prvni":{"klub":"ODS"},"kluby":{"ODS":2,"STAN":1}}'))
    assert r.klub == "napric_kluby" and sorted(r.kluby_vsechny) == ["ODS", "STAN"]


def test_json_jeden_klub():
    r = classify_tisk(9, _t("poslanecký", None, '{"pocet":2,"prvni":{"klub":"ODS"},"kluby":{"ODS":2}}'))
    assert (r.klub, r.kluby_vsechny) == ("ODS", ["ODS"])


def test_tisk_chybi():
    assert classify_tisk(10, None).typ_predkladatele == "neurceno"


def test_neznamy_typ():
    assert classify_tisk(10, _t("jiný")).typ_predkladatele == "neurceno"


def test_bez_ct():
    assert classify_tisk(None, None) == Radek(None, None, "tisk", "neurceno", None, [])


def test_pn():
    assert classify_pn(5, 2376, {"klub": "ANO2011"}) == Radek(5, 2376, "pn", "poslanci", "ANO2011", ["ANO2011"])


def test_pn_chybi():
    r = classify_pn(5, 2376, None)
    assert (r.typ_predkladatele, r.klub) == ("neurceno", "neurceno")


def test_souhrn_text():
    from hlidac_reels.predkladatele import Souhrn, souhrn_text
    s = Souhrn(zkontrolovano=42, smazane={"fb": [12, 15], "ig": [], "threads": [15]}, doplnene_snimky=3)
    assert souhrn_text(s, False) == ("Zkontrolováno 42 videí. Smazané: FB 2 (#12, #15), IG 0, Threads 1 (#15). "
                                     "Doplněné snímky: 3. Chyby: 0.")


def test_souhrn_text_nanecisto_a_limit():
    from hlidac_reels.predkladatele import Souhrn, souhrn_text
    s = Souhrn(zkontrolovano=1, chyby=["#3 fb: limit"], zastaveno_limitem=True)
    t = souhrn_text(s, True)
    assert t.startswith("Nanečisto, nic se nezapsalo. ")
    assert "Chyby: 1 (#3 fb: limit)." in t and t.endswith("Zastaveno limitem Meta, pusťte později.")
