"""Označení AI ve videu (AI Act čl. 50 odst. 4, audit F1 a F2): štítek v úvodní scéně (= obálka, snímek 0),
trvalý čip „AI“ v horní liště, patka závěru s „AI“ a „může se mýlit“, nikde „bez AI“."""
from __future__ import annotations

import re

import pytest

from conftest import load_fixture
from hlidac_reels.card import Card
from hlidac_reels.render import _page

CASES = ([("template_v2", f"card-{n}-v2.json") for n in (1, 2, 3)]
         + [("template_v3", n) for n in ("v3-cesta-311.json", "v3-cesta-174.json", "v3-pn-115.json", "v3-pn-311.json",
                                         "v3-rozprava-311.json", "v3-zmena-221.json")]
         + [("template_pn_v1", n) for n in ("pribeh-pn-1796.json", "pribeh-pn-2364.json")])
NO_AI = re.compile(r"bez\s+(?:\S+\s+){0,2}AI", re.IGNORECASE)

STATE_JS = """() => {
  const vis = (el) => { if (!el || el.offsetParent === null) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    let o = 1; for (let e = el; e; e = e.parentElement) o *= +getComputedStyle(e).opacity;
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && o > 0.9; };
  const b = document.getElementById('hk-ai'), c = document.getElementById('top-ai');
  return { banner: vis(b), banner_text: b ? b.textContent : '', chip: vis(c), chip_text: c ? c.textContent : '',
           note: document.getElementById('ai-note').textContent,
           chip_box: c ? c.getBoundingClientRect().toJSON() : null };
}"""


def _states(template: str, name: str, orientation: str = "portrait") -> dict:
    card = Card.from_json(load_fixture(name))
    with _page(card, template, orientation) as page:
        cover = page.evaluate("window.coverTime()")
        total = page.evaluate("window.duration()")
        out = {}
        for key, t in (("cover", cover), ("start", 0.4), ("mid", total / 2), ("end", total - 0.05)):
            page.evaluate("t => window.seek(t)", t)
            out[key] = page.evaluate(STATE_JS)
        return out


@pytest.mark.render
@pytest.mark.parametrize("template,name", CASES)
def test_obalka_ma_stitek_a_cip_ai_po_cele_video(template, name):
    st = _states(template, name)
    assert st["cover"]["banner"] and st["cover"]["banner_text"] == "Shrnutí AI z dat Sněmovny", st["cover"]
    for key in ("cover", "start", "mid", "end"):
        assert st[key]["chip"] and st[key]["chip_text"] == "AI", (key, st[key])
    # čip leží v bezpečné zóně Instagramu (150 px shora, 60 px po stranách)
    box = st["cover"]["chip_box"]
    assert box["top"] >= 150 and box["right"] <= 1020, box


@pytest.mark.render
@pytest.mark.parametrize("template,name", CASES)
def test_patka_zaveru_ma_ai_a_nikdy_netvrdi_bez_ai(template, name):
    note = _states(template, name)["end"]["note"]
    assert re.search(r"(?<!\w)AI(?!\w)", note) and "může se mýlit" in note, note
    assert not NO_AI.search(note), note


@pytest.mark.render
def test_cesta_ma_patku_text_ai():
    note = _states("template_v3", "v3-cesta-311.json")["end"]["note"]
    assert note == "Text: AI z dat psp.cz · může se mýlit · ověřte na cosepece.cz"


@pytest.mark.render
def test_karta_s_ai_note_bez_ai_se_nepouzije():
    raw = load_fixture("v3-cesta-311.json")
    raw["ai_note"] = "Data: historie tisku psp.cz, bez shrnutí AI"
    with _page(Card.from_json(raw), "template_v3") as page:
        page.evaluate("t => window.seek(t)", page.evaluate("window.duration()") - 0.05)
        assert page.evaluate("document.getElementById('ai-note').textContent").startswith("Text: AI z dat psp.cz")


@pytest.mark.render
@pytest.mark.parametrize("template,name", [("template_v2", "card-1-v2.json"), ("template_v3", "v3-pn-311.json"),
                                           ("template_pn_v1", "pribeh-pn-1796.json")])
def test_na_sirku_stitek_i_cip(template, name):
    st = _states(template, name, "landscape")
    assert st["cover"]["banner"] and st["mid"]["chip"]
