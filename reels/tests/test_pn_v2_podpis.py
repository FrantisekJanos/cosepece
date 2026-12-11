"""Šablona template_pn_v2, styl `podpis` (karta.styl, majitel 2026-12-11; posudek Fabla reels-iterace-2026-12/08,
doporučení 1–3): úvodní úder (větší číslo PN v úvodu, pop + hit), zvuk ke každému prvku panelu, červený závěr
jako template_pn_v1 (stěrka přes posledních 0,2 s, kotva zůstane na místě a ztmavne, logo padá po písmenech)
a „Hlídač zákonů“ v patce. Pravidla spec v2 platí dál pro styl zaklad (test_pn_v2.py); tady s výjimkou: červená
a plocha přes celou obrazovku jen od stěrky do konce videa. Délka, scény, panely a kotva od 4. s jsou stejné
jako v zaklad."""
from __future__ import annotations

import copy

import pytest

from conftest import load_fixture
from hlidac_reels.card import Card
from hlidac_reels.render import _page, audio_cues, measure_blocks
from test_pn_pribeh import CUE_TYPES, LONG
from test_pn_v2 import (ANCHOR_JS, COLOR_PROPS, NAMES, ORIENTATIONS, PREDPO, PRIKLAD, RED_JS, V2, WIPE_JS, _assert_safe,
                        _long_f3, _times)

ALL = NAMES + PREDPO + PRIKLAD
MAIN = [NAMES[0], PREDPO[0], PRIKLAD[0]]
WIPE = 0.2
END = 3


def _card(name: str, styl: str | None = "podpis") -> Card:
    raw = copy.deepcopy(load_fixture(name))
    if styl is not None:
        raw["styl"] = styl
    return Card.from_json(raw)


def _end_start(page) -> float:
    """Začátek závěru s2-end = konec posledního panelu (délka videa je zaokrouhlená na snímky)."""
    return page.evaluate("(() => { const p = window.panelTimes(), l = p[p.length - 1]; return l.start + l.dur; })()")


@pytest.mark.render
@pytest.mark.parametrize("name", ALL)
def test_podpis_same_timeline_as_zaklad(name):
    # délka, scény a panely se stylem nemění; bez styl i styl "zaklad" = dosavadní vzhled
    out = {}
    for styl in (None, "zaklad", "podpis"):
        with _page(_card(name, styl), V2) as page:
            out[styl] = (page.evaluate("window.duration()"), page.evaluate("window.sceneIds()"),
                         page.evaluate("window.panelTimes()"))
    assert out[None] == out["zaklad"] == out["podpis"]
    assert out["podpis"][0] <= 45


@pytest.mark.render
@pytest.mark.parametrize("name", ALL)
def test_podpis_red_only_from_wipe(name):
    # červená před stěrkou jen tam, kde ji dovoluje zaklad (úsek proti v pruhu hlasování), od stěrky celý závěr
    with _page(_card(name), V2) as page:
        start = _end_start(page)
        before = [t for t in _times(start, 0.25) if t < start - WIPE - 0.01]
        found = page.evaluate(RED_JS, [before, COLOR_PROPS])
        after = page.evaluate(RED_JS, [[start - 0.1, start + 0.5, start + END - 0.05], COLOR_PROPS])
    assert all(in_bar for _, in_bar in found), found
    if name.startswith("stopa") or name == PRIKLAD[0] or name == PREDPO[1]:
        assert found == [], found
    keys = [k for k, _ in after]
    assert any(k.startswith("wipe ") for k in keys) and any(k.startswith("frame ") for k in keys), keys


@pytest.mark.render
@pytest.mark.parametrize("name", [NAMES[0], PREDPO[0], PRIKLAD[0]])
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_podpis_full_screen_only_wipe_and_end(name, orientation):
    with _page(_card(name), V2, orientation) as page:
        start = _end_start(page)
        hits = page.evaluate(WIPE_JS, _times(start + END, 0.05))
    # plocha přes celou obrazovku jen stěrka v posledních WIPE s před závěrem (závěr sám je pozadí #frame)
    assert hits and all(start - WIPE - 0.001 <= t < start and el == "wipe" for t, el in hits), hits


@pytest.mark.render
@pytest.mark.parametrize("name", MAIN)
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_podpis_anchor_stable_and_same_as_zaklad(name, orientation):
    states = {}
    for styl in ("zaklad", "podpis"):
        with _page(_card(name, styl), V2, orientation) as page:
            total = page.evaluate("window.duration()")
            states[styl] = []
            for t in (4.0, 12.0, total - 0.1):
                page.evaluate("t => window.seek(t)", t)
                states[styl].append(page.evaluate(ANCHOR_JS))
    p = states["podpis"]
    assert p[0] == p[1] == p[2], p
    # od 4. s je kotva v podpis stejná jako v zaklad (v závěru jen jinou barvou)
    assert p[0] == states["zaklad"][0]


INTRO_JS = """() => {
  window.seek(2.8);
  const r = document.getElementById('hk-big').getBoundingClientRect();
  return [r.height, document.getElementById('footer').textContent];
}"""


@pytest.mark.render
@pytest.mark.parametrize("name", MAIN)
def test_podpis_intro_bigger_number_and_brand_footer(name):
    out = {}
    for styl in ("zaklad", "podpis"):
        with _page(_card(name, styl), V2) as page:
            out[styl] = page.evaluate(INTRO_JS)
    assert out["podpis"][0] >= 1.4 * out["zaklad"][0], out
    assert out["podpis"][1].startswith("Hlídač zákonů · tisk ") and "cosepece.cz" in out["podpis"][1]
    assert "Hlídač" not in out["zaklad"][1]


@pytest.mark.render
@pytest.mark.parametrize("name", MAIN)
def test_podpis_cues(name):
    card = _card(name)
    cues = audio_cues(card, V2)
    types = [c["type"] for c in cues]
    times = [c["t"] for c in cues]
    with _page(card, V2) as page:
        start = _end_start(page)
    # zvuk ke každému prvku: 45–60 událostí (zaklad 20–27), bez razítka
    assert 45 <= len(cues) <= 60, len(cues)
    assert "stamp" not in types and set(types) <= CUE_TYPES
    assert times == sorted(times) and times[0] >= 0
    # úvodní úder, stěrka, závěr s padajícím logem (11 písmen „cosepece.cz“)
    assert {"t": 0.34, "type": "hit", "gain": 0.8} in cues
    assert [c["t"] for c in cues if c["type"] == "whoosh"] == [pytest.approx(start - WIPE, abs=0.002)]
    assert [c["t"] for c in cues if c["type"] == "outro"] == [pytest.approx(start, abs=0.002)]
    assert types.count("drop") == 11
    assert audio_cues(card, V2, "landscape") == cues
    # zaklad beze změny
    assert len(audio_cues(_card(name, "zaklad"), V2)) < 30


@pytest.mark.render
@pytest.mark.parametrize("name", ALL)
@pytest.mark.parametrize("orientation,safe", ORIENTATIONS)
def test_podpis_safe_zone(name, orientation, safe):
    boxes = measure_blocks(_card(name), V2, orientation)
    _assert_safe(boxes, safe)
    assert not any(b.get("truncated") for k, b in boxes.items() if not k.startswith("scene:")), boxes


@pytest.mark.render
@pytest.mark.parametrize("name", [PREDPO[0], PRIKLAD[0]])
@pytest.mark.parametrize("orientation,safe", ORIENTATIONS)
def test_podpis_long_texts_stay_in_safe_zone(name, orientation, safe):
    raw = _long_f3(name, LONG).to_dict()
    raw["styl"] = "podpis"
    _assert_safe(measure_blocks(Card.from_json(raw), V2, orientation), safe)


@pytest.mark.render
def test_podpis_seek_is_deterministic():
    with _page(_card(PREDPO[0]), V2) as page:
        total = page.evaluate("window.duration()")
        times = _times(total, 0.5) + [0.25, 3.25, total - 3.1, total - 2.5]
        shots = {}
        for t in times:
            page.evaluate("t => window.seek(t)", t)
            shots[t] = page.screenshot(type="png")
        for t in reversed(times):
            page.evaluate("t => window.seek(t)", t)
            assert page.screenshot(type="png") == shots[t], t
