"""Výběr dvou formátů v3 pro sadu generátoru (spec: Výběr formátů v3) a varianty úlohy s jedním PN (story_variant)."""
import pytest

from hlidac_reels.generator import formats
from hlidac_reels.generator.formats import pick_formats


def test_zkracena_lhuta_a_pozdni_pn():
    assert pick_formats(["deadline_cut", "late_pn"], has_amendments=False) == ["cesta", "pn"]


def test_poradi_podle_poradi_klicu():
    assert pick_formats(["pn_other_law", "deadline_cut"], has_amendments=False) == ["pn", "cesta"]


def test_jediny_format_doplni_zmena():
    assert pick_formats(["p90_passed"], has_amendments=True) == ["cesta", "zmena"]


def test_jediny_format_bez_novelizace_doplni_pn():
    assert pick_formats(["p90_passed"], has_amendments=False) == ["cesta", "pn"]


def test_zadny_klic():
    assert pick_formats([], has_amendments=True) == ["zmena", "pn"]
    assert pick_formats([], has_amendments=False) == ["pn", "cesta"]


def test_video_k_pn_ma_pevne_formaty():
    # zadání /pn: oba formáty v3 o obsahu PN, hint ani klíče důvodů nerozhodují
    assert pick_formats(["deadline_cut"], False, hint="cesta", focus=True) == ["pn", "zmena"]
    assert pick_formats([], True, focus=True) == ["pn", "zmena"]


def test_focus_bez_textu_jen_pn():
    # PN bez textu: varianta zmena nemá z čeho citovat, sada má jen v2 a pn
    assert pick_formats(["deadline_cut"], True, focus=True, has_text=False) == ["pn"]
    assert pick_formats([], True, focus=True, has_text=True) == ["pn", "zmena"]
    # bez /pn se has_text nebere
    assert pick_formats([], True, has_text=False) == ["zmena", "pn"]


def test_autopilot_dva_formaty():
    # úloha autopilota (/pn): jen v3 pn, sada má 2 varianty (v2 z rozboru AI + v3 pn); hint ani text PN nerozhodují
    assert pick_formats(["deadline_cut"], True, hint="cesta", focus=True, autopilot=True) == ["pn"]
    assert pick_formats([], False, focus=True, has_text=False, autopilot=True) == ["pn"]
    assert pick_formats([], True, autopilot=True) == ["pn"]
    assert pick_formats([], True, focus=True, autopilot=False) == ["pn", "zmena"]


def test_hint_je_prvni():
    assert pick_formats(["deadline_cut", "late_pn"], False, hint="zmena") == ["zmena", "cesta"]


def test_rozprava_jen_z_hintu():
    assert "rozprava" not in pick_formats(["deadline_cut", "late_pn", "pn_other_law"], True)
    assert pick_formats(["deadline_cut"], False, hint="rozprava")[0] == "rozprava"


def test_neznamy_hint_vyhodi_valueerror():
    with pytest.raises(ValueError):
        pick_formats([], False, hint="video")


# --- úloha s jedním PN: jediná varianta (story_variant) ---

def _info(**change) -> dict:
    """Údaje PN z claimu nového serveru (klíč `vysledek` i null = server přijme šablonu template_pn_v1)."""
    info = {"cislo": 9801, "osoba": "Test Poslanec", "has_text": True, "druh_dokumentu": "bezny", "k_pn": None,
            "vysledek": {"stav": "ceka", "hlasovani": []}}
    info.update(change)
    return info


def test_jeden_pn_od_noveho_serveru_je_pribeh():
    assert formats.story_variant([9801], [_info()]) == ("template_pn_v1", "pribeh")
    # výsledek zatím není: příběh i tak
    assert formats.story_variant([9801], [_info(vysledek=None)]) == ("template_pn_v1", "pribeh")


def test_ostatni_zadani_zustanou():
    old = _info()
    del old["vysledek"]
    assert formats.story_variant([9801], [old]) is None  # starší server: template_pn_v1 by odmítl
    assert formats.story_variant([9801, 9802], [_info(), _info(cislo=9802)]) is None  # společné video více PN
    assert formats.story_variant(None, []) is None  # celý tisk
    assert formats.story_variant([9801], [_info(has_text=False)]) is None  # bez textu PN není z čeho citovat
    assert formats.story_variant([9801], []) is None
    assert "pribeh" not in formats.FORMATS and "stopa" not in formats.FORMATS  # /video je nezadá
