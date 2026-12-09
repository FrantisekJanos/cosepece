"""Pojistka shody druhu dokumentu PN v botu (pn_kind) proti PHP (PnKind::verify, ReelJobs::pnInfo).

Vstup je společný soubor `tests/contract/pn-kind.json`, který čte i PHP test (tests/run.php, oddíl „Druh dokumentu PN“):
druh jen z textu (`druh_z_textu`) a signály `odkaz_pn` a `lobby` spočítá z textu PHP a ověří je; port pojistky
v Pythonu z nich musí dát stejný druh jako PHP (`druh`).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from hlidac_reels import pn_kind

CONTRACT = Path(__file__).resolve().parents[2] / "tests" / "contract" / "pn-kind.json"
CASES = json.loads(CONTRACT.read_text(encoding="utf-8"))

STOPA_SIGNALS = json.dumps({"ma_text": True, "zmena": False, "odkaz_pn": [9701], "lobby": True})
PRAXE = json.dumps({"typ": "vecna_zmena"})


@pytest.mark.parametrize("case", CASES, ids=[c["nazev"] for c in CASES])
def test_verify_podle_kontraktu(case):
    signals = {"odkaz_pn": case["odkaz_pn"], "lobby": case["lobby"]}
    assert pn_kind.verify(case["druh_z_textu"], case["praxe"], case["laws"], case["zavaznost"], signals) == case["druh"]


def test_kontrakt_pokryva_vetve_pojistky():
    # kontrakt musí obsahovat případy, kde pojistka druh mění, i případy, kde ho nechá
    changed = {(c["druh_z_textu"], c["druh"]) for c in CASES if c["druh_z_textu"] != c["druh"]}
    assert ("stopa", "nejasny") in changed and ("bezny", "nejasny") in changed
    kept = {c["druh"] for c in CASES if c["druh_z_textu"] == c["druh"] and c["odkaz_pn"]}
    assert {"stopa", "bezny"} <= kept


def _kind(has_row=True, has_text=True, druh="stopa", signaly=STOPA_SIGNALS, laws=None, praxe=None, zobrazit=1,
          ai=None):
    return pn_kind.verified_kind(has_row, has_text, druh, signaly, laws, praxe, zobrazit, ai)


def test_verified_kind_bez_radku_neurcen():
    # text ještě nestažený: bot se chová jako dřív („zatím nemá shrnutí AI“), ne „bez textu“ jako server
    assert _kind(has_row=False, has_text=False, druh=None, signaly=None) is None


def test_verified_kind_prazdny_text_bez_textu():
    assert _kind(has_text=False, druh="bezny") == "bez_textu"
    assert _kind(has_text=False, druh=None) == "bez_textu"


def test_verified_kind_text_bez_druhu_nejasny():
    assert _kind(druh=None) == "nejasny"
    assert _kind(druh="") == "nejasny"


def test_verified_kind_stopa_s_vysvetlenim():
    # vysvětlení „v praxi“ se počítá, jen když je zobrazené (praxe_zobrazit = 1), jako v ReelJobs::pnInfo
    assert _kind(praxe=PRAXE, zobrazit=1) == "nejasny"
    assert _kind(praxe=PRAXE, zobrazit=True) == "nejasny"
    assert _kind(praxe=PRAXE, zobrazit=0) == "stopa"
    assert _kind(praxe=None, zobrazit=1) == "stopa"
    assert _kind(praxe="nečitelné", zobrazit=1) == "stopa"


def test_verified_kind_zakony_a_zavaznost():
    # zákony ze sloupce pn_text.laws (čárkami), prázdné položky se nepočítají; závažnost z ai_json jako (int) v PHP
    assert _kind(laws="123/2020,45/2021") == "nejasny"
    assert _kind(laws="") == "stopa" and _kind(laws=",") == "stopa"
    assert _kind(ai=json.dumps({"titulek": "x", "zavaznost": 4})) == "nejasny"
    assert _kind(ai=json.dumps({"titulek": "x", "zavaznost": "5"})) == "nejasny"
    assert _kind(ai=json.dumps({"titulek": "x", "zavaznost": 3})) == "stopa"
    assert _kind(ai=json.dumps({"titulek": "x", "zavaznost": None})) == "stopa"
    assert _kind(ai="nečitelné") == "stopa"


def test_verified_kind_bezny_s_odkazem():
    linked = json.dumps({"odkaz_pn": [9701], "lobby": False})
    assert _kind(druh="bezny", signaly=linked) == "nejasny"
    assert _kind(druh="bezny", signaly=linked, praxe=PRAXE) == "bezny"
    assert _kind(druh="bezny", signaly=STOPA_SIGNALS, praxe=PRAXE) == "nejasny"
    # nečitelné nebo chybějící signály = žádný odkaz
    assert _kind(druh="bezny", signaly="nečitelné") == "bezny"
    assert _kind(druh="bezny", signaly=None) == "bezny"
