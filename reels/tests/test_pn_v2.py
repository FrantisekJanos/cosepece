"""Šablona template_pn_v2: kotva, panel a průběh; formát `stopa` (dokument vedený jako PN, který jen doplňuje
odůvodnění jiného PN údajem, od koho přišel podnět). Kotva od 4. s stojí, panely se mění bez stěrky přes celou
obrazovku, délka panelu podle vzorce, ve formátu stopa žádná červená ani razítko. Fixtures jsou syntetické."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

import hlidac_reels
from conftest import load_fixture
from hlidac_reels.card import Card
from hlidac_reels.render import _page, audio_cues, has_landscape, measure_blocks, scene_ids
from test_pn_pribeh import CUE_TYPES, LONG, SAFE, SAFE_LAND, WORD, _assert_safe

V2 = "template_pn_v2"
TEMPLATE_DIR = Path(hlidac_reels.__file__).parent / V2
NAMES = ["stopa-pn-9775.json", "stopa-pn-9775-obecne.json"]
ORDER = ["s2-kotva", "s2-st-coje", "s2-st-kpn", "s2-st-podnet", "s2-end"]
ORIENTATIONS = [("portrait", SAFE), ("landscape", SAFE_LAND)]
RED = "rgb(228, 0, 43)"
# pevné texty panelu s2-st-coje (konstanty šablony) a věta o zákonu z karty
NOT_NEW = "Není to nový pozměňovací návrh. Text zákona nemění."
REGISTERED = "Sněmovna ho eviduje mezi pozměňovacími návrhy pod číslem 9775."
LAW = "Zákon o regulaci lobbování ukládá poslanci uvést v odůvodnění pozměňovacího návrhu, kdo k němu lobboval."
JUSTIFICATION = "Tento dokument podle svého textu doplňuje odůvodnění PN 9701."
CONTRACT = Path(__file__).resolve().parents[2] / "tests" / "contract" / "pn-kind.json"

# text panelu a počet slov po textových uzlech (slovo = úsek bez mezer s písmenem nebo číslicí)
PANEL_JS = """(id) => {
  const el = document.querySelector('[data-panel="' + id + '"]');
  if (!el) return null;
  let words = 0;
  const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) words += walk.currentNode.nodeValue.split(/\\s+/).filter(w => /[\\p{L}\\p{N}]/u.test(w)).length;
  return {text: el.textContent.replace(/\\s+/g, ' ').trim(), words: words, steps: el.querySelectorAll('.step').length};
}"""

ANCHOR_JS = """() => {
  const a = document.querySelector('[data-anchor]'), r = a.getBoundingClientRect();
  return {rect: [r.left, r.top, r.width, r.height], text: a.textContent};
}"""

# prvky s (téměř) neprůhledným pozadím přes víc než polovinu snímku; html, body a #frame jsou pozadí stránky
WIPE_JS = """(times) => {
  const W = window.innerWidth, H = window.innerHeight, out = [];
  for (const t of times) {
    window.seek(t);
    for (const el of document.querySelectorAll('#frame *')) {
      if (el.offsetParent === null && getComputedStyle(el).position !== 'fixed') continue;
      let o = 1;
      for (let e = el; e; e = e.parentElement) o *= +getComputedStyle(e).opacity;
      if (o < 0.05) continue;
      const m = /rgba?\\(([^)]+)\\)/.exec(getComputedStyle(el).backgroundColor);
      const parts = m ? m[1].split(',').map(Number) : [0, 0, 0, 0];
      if ((parts.length > 3 ? parts[3] : 1) * o < 0.5) continue;
      const r = el.getBoundingClientRect();
      const w = Math.max(0, Math.min(W, r.right) - Math.max(0, r.left)), h = Math.max(0, Math.min(H, r.bottom) - Math.max(0, r.top));
      if (w * h > 0.5 * W * H) out.push([t, el.id || el.className]);
    }
  }
  return out;
}"""

COLOR_PROPS = ["color", "backgroundColor", "backgroundImage", "borderTopColor", "borderRightColor", "borderBottomColor",
               "borderLeftColor", "outlineColor", "textDecorationColor", "boxShadow", "fill", "stroke"]
COLORS_JS = """([times, props]) => {
  const found = new Set();
  for (const t of times) {
    window.seek(t);
    for (const el of document.querySelectorAll('*')) {
      if (el.offsetParent === null && !['HTML', 'BODY'].includes(el.tagName) && getComputedStyle(el).position !== 'fixed') continue;
      const cs = getComputedStyle(el);
      for (const p of props) if (String(cs[p]).includes('228, 0, 43')) found.add((el.id || el.className || el.tagName) + ' ' + p);
    }
  }
  return [...found];
}"""


def _raw(name: str = NAMES[0], **stopa_change) -> dict:
    """Karta jako dict se změněnými poli bloku stopa (None = pole odebrat)."""
    raw = copy.deepcopy(load_fixture(name))
    for key, value in stopa_change.items():
        if value is None:
            raw["stopa"].pop(key, None)
        else:
            raw["stopa"][key] = value
    return raw


def _card(name: str = NAMES[0], **stopa_change) -> Card:
    return Card.from_json(_raw(name, **stopa_change))


def _times(total: float, step: float) -> list[float]:
    return [round(i * step, 3) for i in range(int(total / step) + 1) if i * step <= total - 0.01]


def _contract_sentence() -> str:
    case = next(c for c in json.loads(CONTRACT.read_text(encoding="utf-8")) if c["nazev"] == "stopa")
    return case["text"].split("\n\n")[-1]


def test_template_files_and_fixtures():
    assert sorted(p.name for p in TEMPLATE_DIR.iterdir()) == ["landscape.css", "reel.css", "reel.html", "reel.js"]
    assert has_landscape(V2)
    # pohyb jen přes seek(t): žádné CSS animace ani časovače, písma jen místní
    for css in TEMPLATE_DIR.glob("*.css"):
        assert not re.search(r"\b(transition|animation)\s*:", css.read_text(encoding="utf-8")), css.name
    js = (TEMPLATE_DIR / "reel.js").read_text(encoding="utf-8")
    assert not re.search(r"setTimeout|setInterval|requestAnimationFrame|Date\.now|Math\.random", js)
    html = (TEMPLATE_DIR / "reel.html").read_text(encoding="utf-8")
    assert "http" not in html and "../template/fonts.css" in html
    # záloha popisků klubů stejná jako ve v3 (tu hlídá test_clubs proti Clubs::label v PHP)
    v3 = (TEMPLATE_DIR.parent / "template_v3" / "reel.js").read_text(encoding="utf-8")
    kluby = re.compile(r"var KLUBY\s*=\s*\{(.*?)\};", re.S)
    assert kluby.search(js).group(1) == kluby.search(v3).group(1)
    # fixtures: formát stopa bez skóre a důvodů; části podnětu doslova ze syntetické věty, fyzická osoba vynechaná
    sentence = _contract_sentence()
    for name in NAMES:
        raw = load_fixture(name)
        assert raw["format"] == "stopa" and raw["reasons"] == [] and raw["score"] == 0 and raw["ct"] == 999
        assert raw["stopa"]["cislo"] == 9775 and raw["stopa"]["k_pn"]["cislo"] == 9701
        assert raw["stopa"]["zakon"]["veta"] == LAW
    casti = load_fixture(NAMES[0])["stopa"]["podnet"]["casti"]
    assert len(casti) == 2 and all(c in sentence for c in casti) and not any("Vzorov" in c for c in casti)
    assert load_fixture(NAMES[0])["stopa"]["zakon"]["veta_oduvodneni"] == JUSTIFICATION
    obecne = load_fixture(NAMES[1])["stopa"]
    assert obecne["podnet"]["rezim"] == "obecne" and "casti" not in obecne["podnet"]
    assert obecne["zakon"]["veta_oduvodneni"] is None


@pytest.mark.render
@pytest.mark.parametrize("name", NAMES)
def test_stopa_scene_order(name):
    assert scene_ids(_card(name), V2) == ORDER
    assert scene_ids(_card(name), V2, "landscape") == ORDER


@pytest.mark.render
def test_without_stopa_data_only_anchor_and_end():
    assert scene_ids(_card(NAMES[0], cislo=None), V2) == ["s2-kotva", "s2-end"]
    assert scene_ids(_card(NAMES[0], k_pn=None), V2) == ["s2-kotva", "s2-end"]
    raw = _raw()
    raw["format"] = "pribeh"
    assert scene_ids(Card.from_json(raw), V2) == ["s2-kotva", "s2-end"]


@pytest.mark.render
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_anchor_stable_from_4s(orientation):
    with _page(_card(), V2, orientation) as page:
        total = page.evaluate("window.duration()")
        states = []
        for t in (4.0, 12.0, total - 0.1):
            page.evaluate("t => window.seek(t)", t)
            states.append(page.evaluate(ANCHOR_JS))
    assert states[0] == states[1] == states[2], states
    text = re.sub(r"\s+", " ", states[0]["text"])
    assert "9701" in text and "PN 9775 · Test Poslankyně" in text and "KDU-ČSL" in text
    assert "Příklad" not in text and "Vzor" not in text


@pytest.mark.render
def test_anchor_author_from_server_wins():
    # klub ke dni podání posílá server v pn_autor; cizí PN v seznamu se do kotvy nedostane
    raw = _raw()
    raw["pn_autor"] = [{"cislo": 9775, "jmeno": "Jan Novák", "klub": "ANO", "spolu": 3},
                       {"cislo": 9999, "jmeno": "Jiný Poslanec", "klub": "SPD"}]
    with _page(Card.from_json(raw), V2) as page:
        text = page.evaluate("document.getElementById('hk-pn').textContent")
    assert "PN 9775 · Jan Novák a 3 další" in text and "ANO" in text and "Jiný" not in text and "Test" not in text


@pytest.mark.render
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_no_full_screen_wipe(orientation):
    with _page(_card(), V2, orientation) as page:
        total = page.evaluate("window.duration()")
        assert page.evaluate(WIPE_JS, _times(total, 0.1)) == []


@pytest.mark.render
@pytest.mark.parametrize("name", NAMES)
def test_stopa_without_red(name):
    with _page(_card(name), V2) as page:
        total = page.evaluate("window.duration()")
        assert page.evaluate(COLORS_JS, [_times(total, 0.25), COLOR_PROPS]) == []


@pytest.mark.render
@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("orientation,safe", ORIENTATIONS)
def test_stopa_safe_zone(name, orientation, safe):
    boxes = measure_blocks(_card(name), V2, orientation)
    assert sorted(k for k in boxes if k.startswith("scene:")) == sorted("scene:" + s for s in ORDER)
    _assert_safe(boxes, safe)
    assert not any(b.get("truncated") for k, b in boxes.items() if not k.startswith("scene:")), boxes


def _long_card(filler: str) -> Card:
    raw = _raw()
    raw.update(title=filler[:170], nazev=filler[:140], faze=filler[:40], url="https://cosepece.cz/" + "x" * 80)
    s = raw["stopa"]
    s["autor"] = {"jmeno": "Jméno Velmidlouhépříjmení Dvojitépříjmení-Ještědelšípříjmení", "klub": "Nezařazení", "spolu": 123}
    s["k_pn"].update(co_meni=filler, citace=filler, zdroj=filler[:120], stav_text=filler[:200])
    s["podnet"].update(casti=[filler, filler[:200], filler[:120]], zdroj=filler[:120])
    s["zakon"]["veta_oduvodneni"] = JUSTIFICATION
    return Card.from_json(raw)


@pytest.mark.render
@pytest.mark.parametrize("orientation,safe", ORIENTATIONS)
@pytest.mark.parametrize("filler", [LONG, (WORD + " ") * 12], ids=["dlouhe-vety", "dlouha-slova"])
def test_long_texts_stay_in_safe_zone(filler, orientation, safe):
    card = _long_card(filler)
    assert scene_ids(card, V2, orientation) == ORDER
    boxes = measure_blocks(card, V2, orientation)
    if filler is LONG:
        _assert_safe(boxes, safe)
    else:
        # slovo bez mezery se láme uvnitř (zkrácení uprostřed slova tu nejde vyloučit), zóna a přetečení platí stejně
        for name, b in boxes.items():
            if name.startswith("scene:"):
                assert not b["overflow"] and b["overflow_px"] == 0, (name, b)
                assert b["top"] >= safe["top"] and b["bottom"] <= safe["bottom"], (name, b)
                assert b["left"] >= safe["left"] and b["right"] <= safe["right"], (name, b)


@pytest.mark.render
@pytest.mark.parametrize("name", NAMES)
def test_duration_bounds(name):
    card = _card(name)
    with _page(card, V2) as page:
        total = page.evaluate("window.duration()")
        panels = page.evaluate("window.panelTimes()")
        dom = {p["id"]: page.evaluate(PANEL_JS, p["id"]) for p in panels}
    assert 30 <= total <= 45, total
    assert [p["id"] for p in panels] == ORDER[1:-1]
    assert panels[0]["start"] == 4.0
    for p in panels:
        # délka panelu = max(7, 1,5 + slova / 2,8 + 0,6 × kroky) s, strop 12 s; slova = všechna slova panelu i s citací
        assert p["words"] == dom[p["id"]]["words"] and p["steps"] == dom[p["id"]]["steps"], (p, dom[p["id"]])
        assert 1 <= p["steps"] <= 3
        assert p["dur"] == pytest.approx(min(12, max(7, 1.5 + p["words"] / 2.8 + 0.6 * p["steps"]))), p
    # kotva 4 s, panely, konec 3 s (zaokrouhleno na snímky)
    assert total == pytest.approx(4 + sum(p["dur"] for p in panels) + 3, abs=1 / 30)
    with _page(card, V2, "landscape") as page:
        assert page.evaluate("window.duration()") == total
        assert page.evaluate("[window.innerWidth, window.innerHeight]") == [1920, 1080]


@pytest.mark.render
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_seek_is_deterministic(orientation):
    with _page(_card(), V2, orientation) as page:
        times = _times(page.evaluate("window.duration()"), 0.5)
        shots = {}
        for t in times:
            page.evaluate("t => window.seek(t)", t)
            shots[t] = page.screenshot(type="png")
        # druhý průchod pozpátku: snímek závisí jen na t, ne na předchozím stavu
        for t in reversed(times):
            page.evaluate("t => window.seek(t)", t)
            assert page.screenshot(type="png") == shots[t], t


@pytest.mark.render
@pytest.mark.parametrize("name", NAMES)
def test_cues_without_stamp(name):
    card = _card(name)
    cues = audio_cues(card, V2)
    types = [c["type"] for c in cues]
    assert "stamp" not in types and set(types) <= CUE_TYPES
    assert types.count("outro") == 1
    times = [c["t"] for c in cues]
    assert times == sorted(times) and times[0] >= 0
    assert audio_cues(card, V2, "landscape") == cues


@pytest.mark.render
def test_stopa_fixed_texts():
    with _page(_card(), V2) as page:
        coje = page.evaluate(PANEL_JS, "s2-st-coje")
        podnet = page.evaluate(PANEL_JS, "s2-st-podnet")
    assert NOT_NEW in coje["text"] and REGISTERED in coje["text"] and LAW in coje["text"], coje
    assert JUSTIFICATION in coje["text"] and coje["steps"] == 3
    casti = load_fixture(NAMES[0])["stopa"]["podnet"]["casti"]
    assert f"{casti[0]} […], {casti[1]}" in podnet["text"], podnet
    assert "Jméno fyzické osoby vynecháváme." in podnet["text"] and "Vzorov" not in podnet["text"]

    with _page(_card(NAMES[1]), V2) as page:
        coje = page.evaluate(PANEL_JS, "s2-st-coje")
        podnet = page.evaluate(PANEL_JS, "s2-st-podnet")
    assert NOT_NEW in coje["text"] and REGISTERED in coje["text"] and LAW in coje["text"], coje
    assert "Tento dokument podle svého textu" not in coje["text"]
    # režim obecne: bez citace a bez názvů subjektů
    assert "subjekt mimo Sněmovnu" in podnet["text"] and "dokument 9775" in podnet["text"], podnet
    assert "Příklad" not in podnet["text"] and "Vzor" not in podnet["text"]

    # kroky 1–2 jsou konstanty šablony; bez bloku zakon (dodatek) krok o zákonu vypadne
    raw = _raw(zakon=None)
    raw["stopa"]["druh"] = "dodatek"
    with _page(Card.from_json(raw), V2) as page:
        coje = page.evaluate(PANEL_JS, "s2-st-coje")
    assert coje["steps"] == 2 and NOT_NEW in coje["text"] and "lobbování" not in coje["text"], coje
