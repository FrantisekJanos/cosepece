"""Šablony a atribuce (docs/reels-citace-bezpecne.md, U6): „a N dalších“ u jmen, nadpisy rozpravy bez výroku
osoby, zdroj bodu „projev:“, blok zmena.proc jen z důvodové zprávy. Testy šablon potřebují Chromium (marker render);
kontrola popisků k fixtures predpo a priklad běží bez něj."""
from __future__ import annotations

import copy
import json

import pytest

from conftest import load_fixture
from hlidac_reels import attribution as at
from hlidac_reels.card import Card
from hlidac_reels.render import _page, measure_blocks, scene_ids

AUTHOR = [{"cislo": 2376, "jmeno": "Jan Novák", "klub": "ANO", "spolu": 3}]

TEXTS_JS = """(sel) => {
  return [...document.querySelectorAll(sel)].map(e => e.textContent.replace(/\\s+/g, ' ').trim());
}"""

SCENE_JS = """(id) => {
  const sc = document.getElementById(id);
  sc.style.display = 'block';
  return {labs: [...sc.querySelectorAll('.lab')].map(e => e.textContent.trim()),
          who: [...sc.querySelectorAll('.who2')].length,
          src: [...sc.querySelectorAll('.bs .src')].map(e => e.textContent.trim())};
}"""


def _card(name: str, **change) -> Card:
    raw = copy.deepcopy(load_fixture(name))
    raw.update(change)
    return Card.from_json(raw)


def _eval(card: Card, template: str, js: str, arg):
    with _page(card, template) as page:
        return page.evaluate(js, arg)


@pytest.mark.render
@pytest.mark.parametrize("template,name", [("template_v3", "v3-pn-311.json"), ("template_pn_v1", "pribeh-pn-1813.json"),
                                           ("template_pn_v2", "stopa-pn-9775.json"),
                                           ("template_pn_v2", "predpo-pn-1796.json"),
                                           ("template_pn_v2", "priklad-pn-9702.json"),
                                           ("template_v2", "card-1-v2.json")])
def test_hook_autor_a_n_dalsich(template, name):
    sel = "#title-pn" if template == "template_v2" else "#hk-pn"
    raw = load_fixture(name)
    cislo = next((raw[k]["cislo"] for k in ("pribeh", "stopa", "predpo", "priklad") if isinstance(raw.get(k), dict)),
                 2376)
    author = [dict(AUTHOR[0], cislo=cislo)]
    text = " ".join(_eval(_card(name, pn_autor=author), template, TEXTS_JS, sel))
    assert f"PN {cislo} · Jan Novák a 3 další" in text, text
    five = [dict(author[0], spolu=5)]
    assert "Jan Novák a 5 dalších" in " ".join(_eval(_card(name, pn_autor=five), template, TEXTS_JS, sel))
    none = [dict(author[0], spolu=None)]
    text = " ".join(_eval(_card(name, pn_autor=none), template, TEXTS_JS, sel))
    assert f"PN {cislo} · Jan Novák" in text and "další" not in text, text


@pytest.mark.render
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_pribeh_spolu_0_3_null(orientation):
    raw = load_fixture("pribeh-pn-1813.json")
    for spolu, want in ((3, "a 3 další poslanci"), (0, ""), (None, "předkladatel podle evidence psp.cz")):
        card = copy.deepcopy(raw)
        autor = card["pribeh"]["autor"]
        autor.pop("spolu", None)
        if spolu is None:
            autor["pozn"] = "předkladatel podle evidence psp.cz"
        else:
            autor["spolu"] = spolu
        with _page(Card.from_json(card), "template_pn_v1", orientation) as page:
            shown = page.evaluate(TEXTS_JS, "#kd-spolu")
        assert shown == [want], (spolu, shown)
        b = measure_blocks(Card.from_json(card), "template_pn_v1", orientation)
        scenes = {k: v for k, v in b.items() if k.startswith("scene:")}
        assert not any(v["overflow"] for v in scenes.values()), spolu


@pytest.mark.render
def test_v2_predkladatel_a_dalsi_poslanci():
    who = {"typ": "Poslanecký návrh", "jmeno": "Radek Vondráček", "klub": "ANO", "funkce": "první podepsaný",
           "skupina": {"count": 4}, "vice": True, "dalsi": 3, "dalsi_text": "a 3 další poslanci"}
    shown = _eval(_card("card-1-v2.json", predkladatel=who), "template_v2", TEXTS_JS, "#who-funkce")
    assert shown == ["první podepsaný · a 3 další poslanci"]
    unknown = dict(who, funkce="a další poslanci", dalsi=None, dalsi_text="a další poslanci")
    assert _eval(_card("card-1-v2.json", predkladatel=unknown), "template_v2", TEXTS_JS, "#who-funkce") == [
        "a další poslanci"]


@pytest.mark.render
def test_rozprava_nadpisy_bez_recnika_zdroj_projev():
    raw = load_fixture("v3-rozprava-311.json")
    raw = copy.deepcopy(raw)
    raw["rozprava"]["pro"]["lab"] = "Proč to předkladatel chce"
    raw["rozprava"]["pro"]["kdo"] = "Alena Schillerová, ministryně financí (ANO)"
    raw["rozprava"]["pro"]["body"][0]["zdroj"] = "Schillerová · 13. 10."
    card = Card.from_json(raw)
    pro = _eval(card, "template_v3", SCENE_JS, "s-r-pro")
    assert pro["labs"][0] == "V projevech pro návrh zaznělo" and pro["who"] == 0
    assert pro["src"][0] == "projev: Schillerová · 13. 10." and pro["src"][1].startswith("projev: ")
    assert _eval(card, "template_v3", SCENE_JS, "s-r-proti")["labs"][0] == "V projevech proti zaznělo"
    assert _eval(card, "template_v3", SCENE_JS, "s-r-odp")["labs"][0] == "V odpovědi zaznělo"


@pytest.mark.render
def test_zmena_proc_jen_s_duvodovou_zpravou():
    raw = load_fixture("v3-zmena-221.json")
    assert "s-z-proc" in scene_ids(Card.from_json(raw), "template_v3")
    labs = _eval(Card.from_json(raw), "template_v3", SCENE_JS, "s-z-proc")["labs"]
    assert labs[0] == "Co uvádí důvodová zpráva"
    other = copy.deepcopy(raw)
    other["zmena"]["proc"]["zdroj"] = "úvodní slovo 13. 10. 2026"
    other["zmena"].pop("pozor", None)
    assert "s-z-proc" not in scene_ids(Card.from_json(other), "template_v3")


@pytest.mark.render
def test_pn_karta_autor_a_n_dalsich():
    raw = copy.deepcopy(load_fixture("v3-pn-311.json"))
    raw["pn"]["top"][0]["spolu"] = 2
    texts = _eval(Card.from_json(raw), "template_v3", TEXTS_JS, "#pt-list .pch .src")
    assert texts[0].endswith(" a 2 další"), texts


@pytest.mark.render
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_nejdelsi_jmeno_a_trimistny_pocet(orientation):
    from hlidac_reels.generator.validate import check_layout
    raw = copy.deepcopy(load_fixture("v3-pn-311.json"))
    raw["pn_autor"] = [{"cislo": 2376, "jmeno": "Pavla Pivoňka Vaňková-Dlouhá", "klub": "nezařazení", "spolu": 123},
                       {"cislo": 2377, "jmeno": "Benjamin Činčila Svárovský", "klub": "KDU-ČSL", "spolu": 999}]
    assert check_layout(raw, "template_v3", orientation) == []
    assert json.dumps(raw)  # karta zůstala serializovatelná


# ---------- fixtures predpo a priklad s popiskem (F3, posudek B2) ----------
# Syntetické popisky ve stylu návrhu 3.2 a 3.3: kdo PN podal (údaje serveru v pn_autor, „a N další“ podle spolu),
# doslovná citace z bloku, shrnutí a modelový příklad označené AI, výsledek a závěrečná věta.

CLOSING = "Hodnotíme postup, ne politický obsah."
TAGS = "#snemovna #zakony #cosepece #pozmenovacinavrh"

F3_CAPTIONS = {
    "predpo-pn-1796.json": (
        {"cislo": 1796, "jmeno": "Test Poslanec", "klub": "Motoristé", "spolu": 0},
        "Z jaké částky má stát platit zdravotní pojistné za své pojištěnce? PN 1796 k novele o pojistném mění "
        "jedinou částku: 17 540 Kč místo 18 362 Kč z vládního návrhu. Podal ho Test Poslanec (Motoristé) "
        "22. září 2026.\n\n"
        "V textu PN stojí: „V čl. I bodě 1 se částka „18 362 Kč“ nahrazuje částkou „17 540 Kč“.“\n\n"
        "Shrnutí AI: stát by za své pojištěnce platil pojistné ze základu 17 540 Kč měsíčně, o 822 Kč méně než "
        "podle vládního návrhu. Dnes je to 14 074 Kč.\n\n"
        "Sněmovna návrh přijala 4. listopadu 2026 v hlasování č. 399: 113 pro, 17 proti, 1 se zdržel.\n\n"
        f"{CLOSING}\n\n{TAGS}"),
    "predpo-pn-9702.json": (
        {"cislo": 9702, "jmeno": "Test Poslankyně", "klub": "STAN", "spolu": 2},
        "Kolik bude stát zkouška? PN 9702 ke zkušebnímu zákonu mění ve vládním návrhu poplatek: 300 Kč místo "
        "500 Kč. Podala ho Test Poslankyně (STAN) a 2 další poslanci 1. prosince 2026.\n\n"
        "V textu PN stojí: „V § 12 odst. 1 se částka „500 Kč“ nahrazuje částkou „300 Kč“.“\n\n"
        "Shrnutí AI: zkouška by stála 300 Kč, o 200 Kč méně než podle vládního návrhu.\n\n"
        "PN mění i jiný zákon: 998/2026 Sb. Změna jiného zákona v PN není sama o sobě zakázaná.\n\n"
        "O návrhu se zatím nehlasovalo, garanční výbor ho doporučil. Tisk je po 2. čtení.\n\n"
        f"{CLOSING}\n\n{TAGS}"),
    "priklad-pn-9702.json": (
        {"cislo": 9702, "jmeno": "Test Poslankyně", "klub": "STAN", "spolu": 2},
        "Kolik by se platilo za zkoušku? PN 9702 ke zkušebnímu zákonu snižuje poplatek za zkoušku. Podala ho "
        "Test Poslankyně (STAN) a 2 další poslanci 1. prosince 2026.\n\n"
        "V textu PN stojí: „V § 12 odst. 1 se částka „500 Kč“ nahrazuje částkou „300 Kč“.“\n\n"
        "Shrnutí AI: poplatek za zkoušku by byl nižší. Modelový příklad od AI, ne skutečný případ: uchazeč se "
        "přihlásí ke zkoušce. Podle vládního návrhu by zaplatil 500 Kč, po změně 300 Kč.\n\n"
        "Sněmovna návrh přijala 18. listopadu 2026 v hlasování č. 97: 120 pro, 30 proti.\n\n"
        f"{CLOSING}\n\n{TAGS}"),
}


@pytest.mark.parametrize("name", sorted(F3_CAPTIONS))
def test_f3_fixture_s_popiskem_projde(name):
    # pn_autor píše normalizace do každé varianty; fixture ho nemá, aby kotvu v testech šablony řídil blok autor
    author, caption = F3_CAPTIONS[name]
    raw = copy.deepcopy(load_fixture(name))
    raw["pn_autor"] = [author]
    assert at.public_text_errors(raw, caption, raw["ct"]) == []
    # stejný popisek bez označení AI neprojde (shrnutí a příklad jsou od AI)
    plain = caption.replace("Shrnutí AI: ", "").replace("Modelový příklad od AI, ne skutečný případ: ", "")
    assert any(e.startswith("popisek musí zmínit") for e in at.public_text_errors(raw, plain, raw["ct"]))
