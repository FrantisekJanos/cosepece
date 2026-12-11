"""Příznak nového formátu v Telegramu (rozhodnutí 4 a 6, Reels v2): které zprávy ho nesou a které ne."""
from __future__ import annotations

import dataclasses
from datetime import datetime, timezone

from hlidac_reels import messages, queue


def _reel(fmt="stopa", template="template_pn_v2", **kw):
    base = {f.name: None for f in dataclasses.fields(queue.Reel)}
    base.update(id=1, source="manual", ct=311, format=fmt, video_path="v.mp4", video_sha256="x",
                caption="Popisek 1\nDruhý řádek", status="queued", attempts=0,
                created_at=datetime.now(timezone.utc), set_id=12, variant=1, template=template,
                autopilot=False, send_attempts=0, druh_dokumentu="bezny")
    base.update(kw)
    return queue.Reel(**base)


def test_nazvy_novych_formatu():
    assert messages.FORMAT_NAMES["stopa"] == "legislativní stopa"
    assert messages.FORMAT_NAMES["predpo"] == "co by se změnilo"
    assert messages.FORMAT_NAMES["priklad"] == "pozměňovák na příkladu"
    assert messages.FORMAT_NAMES["prehled"] == "přehled PN s kotvou"
    assert messages.NEW_FORMATS == ("stopa", "predpo", "priklad", "prehled")
    assert messages.new_format_line("predpo") == "🆕 NOVÝ FORMÁT: co by se změnilo"
    assert messages.new_format_line("pribeh") == ""
    assert messages.new_format_line(None) == ""


def test_variant_label_pn_v2():
    assert messages._variant_label(_reel("priklad")) == "pozměňovák na příkladu"
    assert messages._variant_label(_reel("pribeh", "template_pn_v1")) == "příběh PN"


def test_new_format_flag_in_set_text():
    for kw in ({}, {"remaining": True}, {"reminder": True}):
        text = messages.set_text([_reel("predpo")], **kw)
        assert "\n🆕 NOVÝ FORMÁT: co by se změnilo" in text
        assert "1 (co by se změnilo):" in text
    assert "🆕" not in messages.set_text([_reel("pribeh", "template_pn_v1")])
    # dva nové formáty v sadě: řádek za každý, jednou
    text = messages.set_text([_reel("predpo"), _reel("priklad", id=2, variant=2), _reel("predpo", id=3, variant=3)])
    assert text.count("🆕 NOVÝ FORMÁT: co by se změnilo") == 1
    assert text.count("🆕 NOVÝ FORMÁT: pozměňovák na příkladu") == 1


def test_new_format_flag_in_set_text_dlouhe_popisky():
    # dlouhé popisky se zkrátí, příznak v hlavičce zůstane a zpráva se vejde do limitu
    items = [_reel("stopa", id=n, variant=n, caption=("slovo " * 900) + "\n" + ("dalsi " * 900)) for n in (1, 2, 3)]
    text = messages.set_text(items)
    assert len(text) <= messages.TEXT_LIMIT and "🆕 NOVÝ FORMÁT: legislativní stopa" in text


def test_new_format_flag_in_video_caption():
    reel = _reel("stopa")
    assert messages.video_caption(reel) == "#1 · tisk 311 · legislativní stopa · 🆕 NOVÝ FORMÁT: legislativní stopa"
    assert messages.video_caption(reel, landscape=True).endswith(
        f"{messages.LANDSCAPE_NOTE} · 🆕 NOVÝ FORMÁT: legislativní stopa")
    assert messages.set_video_caption(reel) == \
        "#12 · varianta 1 · legislativní stopa · 🆕 NOVÝ FORMÁT: legislativní stopa"
    pribeh = _reel("pribeh", "template_pn_v1")
    assert "🆕" not in messages.video_caption(pribeh) and "🆕" not in messages.set_video_caption(pribeh)


def test_video_caption_limit_s_priznakem(monkeypatch):
    # dlouhý popisek: příznak zůstane celý na konci a popisek nepřekročí limit Telegramu
    monkeypatch.setattr(messages, "LANDSCAPE_NOTE", "x" * 2000)
    text = messages.video_caption(_reel("stopa"), landscape=True)
    assert len(text) <= messages.VIDEO_CAPTION_LIMIT
    assert text.endswith(" · 🆕 NOVÝ FORMÁT: legislativní stopa") and text.startswith("#1 · tisk 311")
    # i název formátu přes limit: popisek se jen ořízne
    monkeypatch.setitem(messages.FORMAT_NAMES, "stopa", "y" * 2000)
    assert len(messages.video_caption(_reel("stopa"))) <= messages.VIDEO_CAPTION_LIMIT
    assert len(messages.set_video_caption(_reel("stopa"))) <= messages.VIDEO_CAPTION_LIMIT


def test_autopilot_done_flag():
    reel = _reel("priklad", id=40, fb_permalink="https://fb/x")
    text = messages.autopilot_done(reel, [9701])
    assert text.startswith("Autopilot zveřejnil #40 (PN 9701, tisk 311, varianta priklad (pozměňovák na příkladu))")
    assert "🆕 NOVÝ FORMÁT: pozměňovák na příkladu" in text.splitlines()
    assert "🆕" not in messages.autopilot_done(_reel("pribeh", "template_pn_v1"), [9701])


def test_first_format_hold_text():
    assert messages.first_format_hold_text(12, "predpo") == \
        "🆕 Sada #12: první video formátu „co by se změnilo“, autopilot ho nezveřejnil. Jde ke schválení."


def test_kind_hold_text_s_priznakem():
    assert messages.kind_hold_text(12, "stopa", "stopa") == (
        "⚠️ Sada #12: autopilot nezveřejnil, dokument je legislativní stopa. Jde ke schválení.\n"
        "🆕 NOVÝ FORMÁT: legislativní stopa")
    # bez formátu nebo se starým formátem beze změny (F1)
    assert messages.kind_hold_text(12, "stopa") == messages.kind_hold_text(12, "stopa", "pribeh") == \
        "⚠️ Sada #12: autopilot nezveřejnil, dokument je legislativní stopa. Jde ke schválení."


def test_bez_priznaku_v_ostatnich_zpravach():
    reel = _reel("stopa", status="published", fb_permalink="https://fb/x", ig_permalink="https://ig/x",
                 send_error="chyba", send_attempts=5)
    assert "🆕" not in messages.preview_text(reel, threads=True)
    assert "🆕" not in messages.result_text(reel, threads=True)
    assert "🆕" not in messages.held_text(reel)


# --- vizuální styl šablony v2 (zaklad, podpis; majitel 2026-12-11) ---

def test_set_text_styl_vedle_scenare():
    reel = _reel("predpo", scenar_duvod="predpo: věcná změna", styl="podpis")
    for kw in ({}, {"remaining": True}, {"reminder": True}):
        lines = messages.set_text([reel], **kw).splitlines()
        i = lines.index("Scénář: predpo – věcná změna")
        assert lines[i + 1] == "Styl: podpis", lines
    # nový styl nese příznak jako nový formát, zaklad ne; bez stylu (jiná šablona) řádek není
    assert "🆕 NOVÝ FORMÁT: styl podpis" in messages.set_text([reel]).splitlines()
    zaklad = messages.set_text([dataclasses.replace(reel, styl="zaklad")]).splitlines()
    assert "Styl: zaklad" in zaklad and not any("styl" in line for line in zaklad if line.startswith("🆕"))
    bez = messages.set_text([_reel("pribeh", "template_pn_v1", scenar_duvod="pribeh: věcná změna")])
    assert "Styl:" not in bez


def test_first_style_hold_text():
    assert messages.first_style_hold_text(12, "podpis") == \
        "🆕 Sada #12: první video stylu „podpis“, autopilot ho nezveřejnil. Jde ke schválení."
    assert messages.new_style_line("podpis") == "🆕 NOVÝ FORMÁT: styl podpis"
    assert messages.new_style_line("zaklad") == messages.new_style_line(None) == ""
