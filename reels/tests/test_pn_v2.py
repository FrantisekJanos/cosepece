"""Šablona template_pn_v2: kotva, panel a průběh; formát `stopa` (dokument vedený jako PN, který jen doplňuje
odůvodnění jiného PN údajem, od koho přišel podnět). Kotva od 4. s stojí, panely se mění bez stěrky přes celou
obrazovku, délka panelu podle vzorce, ve formátu stopa žádná červená ani razítko. Fixtures jsou syntetické.

F3: formáty `predpo` („Co by se změnilo“: změna, v praxi, jak dopadl) a `priklad` („Pozměňovák na příkladu“: koho
se týká, modelový příklad AI, kde to v textu je). Fixture PN 1796 nese veřejná čísla, hlasování a citaci z fixture
pribeh-pn-1796.json, PN 9702 je syntetický; autoři vždy „Test Poslanec“ / „Test Poslankyně“."""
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


def _raw(name: str = NAMES[0], **block_change) -> dict:
    """Karta jako dict se změněnými poli bloku formátu (karta.stopa, karta.predpo…; None = pole odebrat)."""
    raw = copy.deepcopy(load_fixture(name))
    block = raw[raw["format"]]
    for key, value in block_change.items():
        if value is None:
            block.pop(key, None)
        else:
            block[key] = value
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


# ---------- F3: formáty predpo a priklad ----------

PREDPO = ["predpo-pn-1796.json", "predpo-pn-9702.json"]
PRIKLAD = ["priklad-pn-9702.json"]
F3 = PREDPO + PRIKLAD
ORDER_PP = ["s2-kotva", "s2-pp-zmena", "s2-pp-praxe", "s2-pp-stav", "s2-end"]
ORDER_PR = ["s2-kotva", "s2-pr-koho", "s2-pr-priklad", "s2-pr-doklad", "s2-end"]
RUBRIKA = {"predpo": "Co by se změnilo", "priklad": "Pozměňovák na příkladu"}
WAITING = "Čeká na hlasování ve 3. čtení"
EXAMPLE_AI = "příklad AI, ne skutečný případ"
CARD_FIELDS = {"ct", "nazev", "faze", "score", "title", "perex", "quote", "quote_source", "verified", "format", "reasons",
               "url", "data_date", "zdroje"}
# maxima textů z tabulek bloků karty (návrh 3.2 a 3.3); text z běžných slov
FILL = ("Návrh mění podmínky pro přiznání příspěvku a přidává žadatelům i úřadům nové povinnosti při podání žádosti, "
        "její kontrole a výplatě. ")

# panel v ustáleném stavu: posun na konec panelu (počty v pruhu doběhly), pak text a slova
PANEL_END_JS = """(id) => {
  const p = window.panelTimes().find(x => x.id === id);
  window.seek(p.start + p.dur - 0.1);
}"""
COUNT_JS = """([id, sel]) => document.querySelectorAll('[data-panel="' + id + '"] ' + sel).length"""
BAR_JS = """(id) => {
  const b = document.querySelector('[data-panel="' + id + '"] .vbar');
  return b ? {seats: b.dataset.seats, widths: [...b.children].map(c => [c.className, c.style.width])} : null;
}"""
# počet zvýrazněných bloků v každém kroku panelu
HL_JS = """(id) => [...document.querySelectorAll('[data-panel="' + id + '"] .step')].map(s => s.querySelectorAll('.hl').length)"""
# červená: kde se objeví a zda leží v úseku „proti“ pruhu hlasování
RED_JS = """([times, props]) => {
  const found = new Map();
  for (const t of times) {
    window.seek(t);
    for (const el of document.querySelectorAll('*')) {
      if (el.offsetParent === null && !['HTML', 'BODY'].includes(el.tagName) && getComputedStyle(el).position !== 'fixed') continue;
      const cs = getComputedStyle(el);
      for (const p of props) if (String(cs[p]).includes('228, 0, 43'))
        found.set((el.id || el.className || el.tagName) + ' ' + p, el.closest('.vbar .vproti') !== null);
    }
  }
  return [...found.entries()];
}"""


def _fmt(name: str) -> str:
    return name.split("-")[0]


def _order(name: str) -> list[str]:
    return ORDER_PP if _fmt(name) == "predpo" else ORDER_PR


def _text(n: int) -> str:
    """Text z běžných slov o délce přesně n znaků."""
    t = (FILL * (n // len(FILL) + 2))[:n]
    return t[:-1] + "." if t.endswith(" ") else t


def _panel(page, pid: str) -> dict:
    page.evaluate(PANEL_END_JS, pid)
    return page.evaluate(PANEL_JS, pid)


def test_f3_fixtures():
    for name in F3:
        raw = load_fixture(name)
        fmt = _fmt(name)
        assert CARD_FIELDS <= raw.keys(), name
        assert raw["format"] == fmt and raw["reasons"] == [] and isinstance(raw["score"], int), name
        b = raw[fmt]
        assert b["autor"]["jmeno"] in ("Test Poslanec", "Test Poslankyně"), name
        # citace karty = citace bloku (predpo: zmena, priklad: doklad), ověřená
        src = b["zmena"] if fmt == "predpo" else b["doklad"]
        assert (raw["quote"], raw["quote_source"], raw["verified"]) == (src["citace"], src["zdroj"], True), name
        assert len(raw["title"]) <= 70, name
        if fmt == "predpo":
            z = b["zmena"]
            assert len(z["pred"]) <= 90 and len(z["po"]) <= 90 and len(z.get("rozdil", "")) <= 40
            assert len(b["praxe"]["text"]) <= 200 and len(b["praxe"]["koho"]) <= 3 and len(b.get("faze_text", "")) <= 40
            assert "ferove" not in b or "znak" in b
        else:
            assert len(b["koho"]["stitky"]) <= 3 and len(b["koho"]["veta"]) <= 140 and len(b["stav_text"]) <= 50
            assert 2 <= len(b["priklad"]["kroky"]) <= 3 and all(len(k) <= 110 for k in b["priklad"]["kroky"])
    # PN 1796: částky, hlasování a citace shodné s fixture pribeh (veřejná data, která už v repu jsou)
    pp, pr = load_fixture(PREDPO[0])["predpo"], load_fixture("pribeh-pn-1796.json")["pribeh"]
    assert (pp["zmena"]["pred"], pp["zmena"]["po"], pp["zmena"]["citace"]) == (pr["co"]["pred"], pr["co"]["po"], pr["co"]["citace"])
    h, g = pp["vysledek"]["hlasovani"][0], pr["vysledek"]["hlasovani"][0]
    assert all(h[k] == g[k] for k in ("cislo", "schuze", "datum", "vysledek", "pro", "proti", "zdrzel", "nehlasoval", "url"))
    assert pp["vysledek"]["stav"] == "prijat"
    # syntetický PN 9702: čeká (predpo) a přijat 120 : 30 v hlasování č. 97 (priklad)
    assert load_fixture(PREDPO[1])["predpo"]["vysledek"]["stav"] == "ceka"
    v = load_fixture(PRIKLAD[0])["priklad"]["vysledek"]
    assert v["stav"] == "prijat" and [(x["pro"], x["proti"], x["cislo"]) for x in v["hlasovani"]] == [(120, 30, 97)]


@pytest.mark.render
@pytest.mark.parametrize("name", F3)
def test_f3_scene_order(name):
    assert scene_ids(_card(name), V2) == _order(name)
    assert scene_ids(_card(name), V2, "landscape") == _order(name)


@pytest.mark.render
def test_f3_without_data_only_anchor_and_end():
    # predpo bez změny (před a po) ani priklad bez kroků příkladu se nestaví
    assert scene_ids(_card(PREDPO[0], zmena=None), V2) == ["s2-kotva", "s2-end"]
    assert scene_ids(_card(PREDPO[0], cislo=None), V2) == ["s2-kotva", "s2-end"]
    assert scene_ids(_card(PRIKLAD[0], priklad={"kroky": [], "ai": True}), V2) == ["s2-kotva", "s2-end"]
    assert scene_ids(_card(PRIKLAD[0], cislo=None), V2) == ["s2-kotva", "s2-end"]


@pytest.mark.render
def test_pp_zmena_steps():
    with _page(_card(PREDPO[0]), V2) as page:
        zmena = _panel(page, "s2-pp-zmena")
    # krok 1 před, krok 2 rozdíl a po, krok 3 doslovná citace se zdrojem
    assert zmena["steps"] == 3, zmena
    text = zmena["text"]
    assert text.index("Vládní návrh") < text.index("18 362 Kč") < text.index("o 822 Kč měsíčně méně") < text.index("Po PN")
    assert text.index("Po PN") < text.index("17 540 Kč") < text.index("V čl. I bodě 1")
    assert "zdroj: PN 1796" in text


@pytest.mark.render
def test_pp_praxe_tags_only_with_koho():
    with _page(_card(PREDPO[0]), V2) as page:
        praxe = _panel(page, "s2-pp-praxe")
        tags = page.evaluate(COUNT_JS, ["s2-pp-praxe", ".tag"])
    assert tags == 3 and "shrnutí AI" in praxe["text"] and "státní rozpočet" in praxe["text"], praxe
    raw = _raw(PREDPO[0])
    raw["predpo"]["praxe"]["koho"] = []
    with _page(Card.from_json(raw), V2) as page:
        praxe = _panel(page, "s2-pp-praxe")
        tags = page.evaluate(COUNT_JS, ["s2-pp-praxe", ".tag"])
    assert tags == 0 and praxe["steps"] == 1 and "Koho se týká" not in praxe["text"], praxe
    assert "shrnutí AI" in praxe["text"] and "14 074 Kč" in praxe["text"]
    # štítek AI zmizí, jen když karta výslovně řekne, že text není od AI
    raw["predpo"]["praxe"]["ai"] = False
    with _page(Card.from_json(raw), V2) as page:
        assert "shrnutí AI" not in _panel(page, "s2-pp-praxe")["text"]


@pytest.mark.render
def test_pp_stav_waiting_without_bar():
    with _page(_card(PREDPO[1]), V2) as page:
        stav = _panel(page, "s2-pp-stav")
        bars = page.evaluate(COUNT_JS, ["s2-pp-stav", ".vbar"])
    assert bars == 0 and stav["steps"] == 3, stav
    text = stav["text"]
    # čeká, pak stanovisko a fáze, znak jako poslední řádek a k němu férová věta
    assert text.index(WAITING) < text.index("garanční výbor: doporučující") < text.index("Tisk je po 2. čtení.")
    assert text.index("Tisk je po 2. čtení.") < text.index("Mění i jiný zákon: 998/2026 Sb.") < text.index("není sama o sobě")
    assert "PŘIJAT" not in text and "hlasování č." not in text
    # férová věta jen se znakem
    with _page(_card(PREDPO[1], znak=None), V2) as page:
        stav = _panel(page, "s2-pp-stav")
    assert stav["steps"] == 2 and "není sama o sobě" not in stav["text"] and "998/2026" not in stav["text"], stav


@pytest.mark.render
def test_pp_stav_accepted_vote_bar():
    with _page(_card(PREDPO[0]), V2) as page:
        stav = _panel(page, "s2-pp-stav")
        bar = page.evaluate(BAR_JS, "s2-pp-stav")
    text = stav["text"]
    assert "PŘIJAT" in text and "hlasování č. 399, 4. 11. 2026" in text, stav
    assert "113 pro" in text and "17 proti" in text and "1 zdržel se" in text, stav
    # pruh 200 poslanců: úseky pro, proti, zdrželi se v poměru k 200
    assert bar == {"seats": "200", "widths": [["vpro", "56.5%"], ["vproti", "8.5%"], ["vzdr", "0.5%"]]}, bar
    assert stav["steps"] == 1, stav
    # přijat bez doloženého hlasování: verdikt ani pruh se neukážou, fáze zůstane
    raw = _raw(PREDPO[0], faze_text="Návrh je v Senátu.")
    raw["predpo"]["vysledek"]["hlasovani"] = []
    with _page(Card.from_json(raw), V2) as page:
        stav = _panel(page, "s2-pp-stav")
        assert page.evaluate(COUNT_JS, ["s2-pp-stav", ".vbar"]) == 0
    assert "PŘIJAT" not in stav["text"] and "Návrh je v Senátu." in stav["text"] and stav["steps"] == 1, stav
    # bez hlasování, stanoviska, fáze i znaku nemá panel co ukázat a vypadne
    raw["predpo"].pop("faze_text")
    assert scene_ids(Card.from_json(raw), V2) == ["s2-kotva", "s2-pp-zmena", "s2-pp-praxe", "s2-end"]


@pytest.mark.render
@pytest.mark.parametrize("stav, text", [("nehlasovatelny", "Nehlasovalo se o něm"),
                                        ("nezaznel", "Nezazněl ve 2. čtení")])
def test_pp_stav_neutral_text(stav, text):
    # nerozhodující stav PN: neutrální text stavu místo verdiktu (jako priklad), bez pruhu hlasování
    vysledek = {"stav": stav, "hlasovani": [], "stanoviska": "garanční výbor: doporučující"}
    with _page(_card(PREDPO[1], vysledek=vysledek), V2) as page:
        panel = _panel(page, "s2-pp-stav")
        bars = page.evaluate(COUNT_JS, ["s2-pp-stav", ".vbar"])
        states = page.evaluate(COUNT_JS, ["s2-pp-stav", ".state"])
    assert text in panel["text"] and bars == 0 and states == 1, panel
    assert panel["text"].index(text) < panel["text"].index("garanční výbor: doporučující")
    assert WAITING not in panel["text"] and "PŘIJAT" not in panel["text"] and "hlasování č." not in panel["text"]


# text stavu, který starší normalizace dávala do priklad.stav_text i k rozhodnutému výsledku bez hlasování
DECIDED_TEXT = {"prijat": "přijat ve 3. čtení", "castecne": "přijat zčásti ve 3. čtení",
                "zamitnut": "zamítnut ve 3. čtení"}


@pytest.mark.render
@pytest.mark.parametrize("name", [PREDPO[1], PRIKLAD[0]])
@pytest.mark.parametrize("stav", ["prijat", "castecne", "zamitnut"])
def test_f3_verdict_only_with_vote(name, stav):
    # rozhodnutý výsledek bez doloženého hlasování: verdikt se neukáže v žádném formátu (pravidlo pribeh), ani
    # z textu stavu v kartě
    pid = "s2-pp-stav" if _fmt(name) == "predpo" else "s2-pr-doklad"
    vysledek = {"stav": stav, "hlasovani": [], "stanoviska": "garanční výbor: doporučující"}
    with _page(_card(name, vysledek=vysledek, stav_text=DECIDED_TEXT[stav]), V2) as page:
        panel = _panel(page, pid)
        votes = page.evaluate(COUNT_JS, [pid, ".vote, .vbar"])
        states = page.evaluate(COUNT_JS, [pid, ".state"])
    text = panel["text"].lower()
    assert "přijat" not in text and "zamítnut" not in text and "hlasování č." not in text, panel
    assert votes == 0 and states == 0, panel


@pytest.mark.render
def test_pr_koho_ai_label():
    with _page(_card(PRIKLAD[0]), V2) as page:
        koho = _panel(page, "s2-pr-koho")
        tags = page.evaluate(COUNT_JS, ["s2-pr-koho", ".tag"])
    assert tags == 2 and "shrnutí AI" in koho["text"] and koho["steps"] == 2, koho
    assert koho["text"].index("zkušební místa") < koho["text"].index("Poplatek za zkoušku by byl nižší.")
    with _page(_card(PRIKLAD[0], koho={"stitky": ["uchazeči o zkoušku"], "veta": "Věta bez AI.", "ai": False}), V2) as page:
        assert "shrnutí AI" not in _panel(page, "s2-pr-koho")["text"]


@pytest.mark.render
def test_pr_priklad_label_and_last_step_highlighted():
    with _page(_card(PRIKLAD[0]), V2) as page:
        pr = _panel(page, "s2-pr-priklad")
        hl = page.evaluate(HL_JS, "s2-pr-priklad")
    assert EXAMPLE_AI in pr["text"] and pr["steps"] == 3, pr
    assert hl == [0, 0, 1], hl
    # štítek příkladu platí vždy, i když karta ai neuvádí
    with _page(_card(PRIKLAD[0], priklad={"kroky": ["První krok.", "Druhý krok."]}), V2) as page:
        pr = _panel(page, "s2-pr-priklad")
        hl = page.evaluate(HL_JS, "s2-pr-priklad")
    assert EXAMPLE_AI in pr["text"] and hl == [0, 1], (pr, hl)


@pytest.mark.render
def test_pr_doklad_state_label():
    with _page(_card(PRIKLAD[0]), V2) as page:
        dok = _panel(page, "s2-pr-doklad")
        bars = page.evaluate(COUNT_JS, ["s2-pr-doklad", ".vbar"])
    assert "přijat 120 : 30, hlasování č. 97" in dok["text"] and bars == 0, dok
    assert "V § 12 odst. 1" in dok["text"] and "zdroj: PN 9702, bod 1" in dok["text"] and dok["steps"] == 2
    # čeká: stav_text ze serveru
    with _page(_card(PRIKLAD[0], vysledek={"stav": "ceka", "hlasovani": []}, stav_text="čeká na hlasování ve 3. čtení"), V2) as page:
        dok = _panel(page, "s2-pr-doklad")
    assert "čeká na hlasování ve 3. čtení" in dok["text"] and "přijat" not in dok["text"], dok
    # neurčeno: štítek stavu vypadne
    with _page(_card(PRIKLAD[0], vysledek={"stav": "neurceno", "hlasovani": []}, stav_text="neurčeno"), V2) as page:
        dok = _panel(page, "s2-pr-doklad")
        states = page.evaluate(COUNT_JS, ["s2-pr-doklad", ".state"])
    assert states == 0 and dok["steps"] == 1 and "neurčeno" not in dok["text"], dok


@pytest.mark.render
@pytest.mark.parametrize("name", [PREDPO[0], PRIKLAD[0]])
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_f3_anchor_stable_from_4s(name, orientation):
    with _page(_card(name), V2, orientation) as page:
        total = page.evaluate("window.duration()")
        states = []
        for t in (4.0, 12.0, 20.0, total - 0.1):
            page.evaluate("t => window.seek(t)", t)
            states.append(page.evaluate(ANCHOR_JS))
    assert states[0] == states[1] == states[2] == states[3], states
    text = re.sub(r"\s+", " ", states[0]["text"])
    raw = load_fixture(name)
    b = raw[_fmt(name)]
    assert RUBRIKA[_fmt(name)] in text and raw["title"] in text, text
    assert f"PN {b['cislo']} · {b['autor']['jmeno']}" in text and f"tisk {raw['ct']}" in text, text


@pytest.mark.render
@pytest.mark.parametrize("name", F3)
@pytest.mark.parametrize("orientation,safe", ORIENTATIONS)
def test_f3_safe_zone(name, orientation, safe):
    boxes = measure_blocks(_card(name), V2, orientation)
    assert sorted(k for k in boxes if k.startswith("scene:")) == sorted("scene:" + s for s in _order(name))
    _assert_safe(boxes, safe)
    assert not any(b.get("truncated") for k, b in boxes.items() if not k.startswith("scene:")), boxes


def _long_f3(name: str, filler: str) -> Card:
    raw = _raw(name)
    raw.update(title=filler[:170], nazev=filler[:140], url="https://cosepece.cz/" + "x" * 80)
    b = raw[raw["format"]]
    b["autor"] = {"jmeno": "Jméno Velmidlouhépříjmení Dvojitépříjmení-Ještědelšípříjmení", "klub": "Nezařazení", "spolu": 123}
    if raw["format"] == "predpo":
        b["zmena"].update(pred_lab=filler[:40], pred=filler, po_lab=filler[:40], po=filler, rozdil=filler[:80],
                          citace=filler, zdroj=filler[:120])
        b["praxe"].update(text=filler, koho=[filler[:80]] * 3)
        b["vysledek"]["stanoviska"] = filler[:120]
        b["faze_text"] = filler[:80]
        b["znak"] = {"typ": "jiny_zakon", "text": filler[:200], "zdroj": filler[:120]}
        b["ferove"] = filler[:200]
    else:
        b["koho"].update(stitky=[filler[:80]] * 3, veta=filler)
        b["priklad"]["kroky"] = [filler[:200]] * 3
        b["doklad"].update(citace=filler, zdroj=filler[:120])
        b["vysledek"] = {"stav": "ceka", "hlasovani": []}
        b["stav_text"] = filler[:120]
    return Card.from_json(raw)


@pytest.mark.render
@pytest.mark.parametrize("name", [PREDPO[0], PRIKLAD[0]])
@pytest.mark.parametrize("orientation,safe", ORIENTATIONS)
@pytest.mark.parametrize("filler", [LONG, (WORD + " ") * 12], ids=["dlouhe-vety", "dlouha-slova"])
def test_f3_long_texts_stay_in_safe_zone(name, filler, orientation, safe):
    card = _long_f3(name, filler)
    assert scene_ids(card, V2, orientation) == _order(name)
    boxes = measure_blocks(card, V2, orientation)
    if filler is LONG:
        _assert_safe(boxes, safe)
    else:
        for key, b in boxes.items():
            if key.startswith("scene:"):
                assert not b["overflow"] and b["overflow_px"] == 0, (key, b)
                assert b["top"] >= safe["top"] and b["bottom"] <= safe["bottom"], (key, b)
                assert b["left"] >= safe["left"] and b["right"] <= safe["right"], (key, b)


def _max_f3(name: str) -> Card:
    """Všechny texty na maximální délce z tabulek bloků (title 70, před/po 90, v praxi 200, věta 140, krok 110)."""
    raw = _raw(name)
    raw.update(title=_text(70), nazev=_text(140))
    b = raw[raw["format"]]
    b["autor"] = {"jmeno": "Test Poslankyně", "klub": "KDU-ČSL", "spolu": 3}
    if raw["format"] == "predpo":
        b["zmena"].update(pred=_text(90), po=_text(90), rozdil=_text(40), citace=_text(200), zdroj=_text(30))
        b["praxe"].update(text=_text(200), koho=[_text(40)] * 3)
        b["vysledek"]["stanoviska"] = "garanční výbor: nedoporučující"
        b["faze_text"] = _text(40)
        b["znak"] = {"typ": "jiny_zakon", "text": _text(90), "zdroj": _text(30)}
        b["ferove"] = _text(140)
    else:
        b["koho"].update(stitky=[_text(40)] * 3, veta=_text(140))
        b["priklad"]["kroky"] = [_text(110)] * 3
        b["doklad"].update(citace=_text(200), zdroj=_text(30))
        b["vysledek"] = {"stav": "ceka", "hlasovani": []}
        b["stav_text"] = _text(50)
    return Card.from_json(raw)


@pytest.mark.render
@pytest.mark.parametrize("name", [PREDPO[0], PRIKLAD[0]])
@pytest.mark.parametrize("orientation,safe", ORIENTATIONS)
def test_f3_max_lengths_fit(name, orientation, safe):
    card = _max_f3(name)
    with _page(card, V2, orientation) as page:
        assert page.evaluate("window.sceneIds()") == _order(name)
        assert page.evaluate("window.duration()") <= 45
        boxes = page.evaluate("window.measureBlocks()")
    _assert_safe(boxes, safe)
    assert not any(b.get("truncated") for k, b in boxes.items() if not k.startswith("scene:")), boxes


@pytest.mark.render
@pytest.mark.parametrize("name", F3)
def test_f3_duration_bounds(name):
    card = _card(name)
    with _page(card, V2) as page:
        total = page.evaluate("window.duration()")
        panels = page.evaluate("window.panelTimes()")
        dom = {p["id"]: page.evaluate(PANEL_JS, p["id"]) for p in panels}
    assert 28 <= total <= 40, total
    assert [p["id"] for p in panels] == _order(name)[1:-1]
    assert panels[0]["start"] == 4.0
    for p in panels:
        assert p["words"] == dom[p["id"]]["words"] and p["steps"] == dom[p["id"]]["steps"], (p, dom[p["id"]])
        assert 1 <= p["steps"] <= 3
        assert p["dur"] == pytest.approx(min(12, max(7, 1.5 + p["words"] / 2.8 + 0.6 * p["steps"]))), p
    assert total == pytest.approx(4 + sum(p["dur"] for p in panels) + 3, abs=1 / 30)
    with _page(card, V2, "landscape") as page:
        assert page.evaluate("window.duration()") == total


@pytest.mark.render
@pytest.mark.parametrize("name", F3)
def test_f3_red_only_in_votes_against(name):
    with _page(_card(name), V2) as page:
        total = page.evaluate("window.duration()")
        found = page.evaluate(RED_JS, [_times(total, 0.25), COLOR_PROPS])
    # #E4002B jen v úseku „proti“ pruhu hlasování (predpo s doloženým hlasováním), jinde nikde
    assert all(in_bar for _, in_bar in found), found
    if name == PREDPO[0]:
        assert found, "pruh hlasování bez úseku proti"
    else:
        assert found == [], found


@pytest.mark.render
@pytest.mark.parametrize("name", F3)
def test_f3_cues_without_stamp(name):
    card = _card(name)
    cues = audio_cues(card, V2)
    types = [c["type"] for c in cues]
    assert "stamp" not in types and set(types) <= CUE_TYPES
    assert types.count("outro") == 1
    times = [c["t"] for c in cues]
    assert times == sorted(times) and times[0] >= 0
    assert audio_cues(card, V2, "landscape") == cues


@pytest.mark.render
@pytest.mark.parametrize("name", [PREDPO[0], PRIKLAD[0]])
def test_f3_no_full_screen_wipe(name):
    with _page(_card(name), V2) as page:
        total = page.evaluate("window.duration()")
        assert page.evaluate(WIPE_JS, _times(total, 0.1)) == []


@pytest.mark.render
@pytest.mark.parametrize("name", [PREDPO[0], PRIKLAD[0]])
def test_f3_seek_is_deterministic(name):
    with _page(_card(name), V2) as page:
        times = _times(page.evaluate("window.duration()"), 0.5)
        shots = {}
        for t in times:
            page.evaluate("t => window.seek(t)", t)
            shots[t] = page.screenshot(type="png")
        # druhý průchod pozpátku: snímek závisí jen na t, ne na předchozím stavu
        for t in reversed(times):
            page.evaluate("t => window.seek(t)", t)
            assert page.screenshot(type="png") == shots[t], t
