"""Označení AI v popiscích Reels (AI Act čl. 50 odst. 4, audit F3): první řádek a patka na každé síti."""
from __future__ import annotations

import pytest

from hlidac_reels import attribution as at
from hlidac_reels import caption

CAP = "PN 2376 podal Jan Novák (ANO). Zkrátili lhůtu.\n\nDruhý odstavec.\n\n#zakony #snemovna"


def _first_line(text: str) -> str:
    return text.splitlines()[0]


@pytest.mark.parametrize("network", ["fb", "ig", "threads"])
def test_prvni_radek_kazde_site_zacina_shrnutim_ai(network):
    out = caption.for_network(CAP, 221, network)
    assert out.startswith(caption.AI_HEAD)
    assert at._has_ai(_first_line(out))


def test_x_prvni_radek_ma_ai_a_vejde_se():
    out = caption.x_text(CAP, 221)
    assert out.startswith(caption.AI_HEAD)
    assert caption.x_length(out) <= caption.X_LIMIT
    # dlouhý první odstavec: hlavička zůstane, zkrátí se text
    long = "Slovo " * 120 + "konec."
    out = caption.x_text(long, 221)
    assert out.startswith(caption.AI_HEAD) and caption.x_length(out) <= caption.X_LIMIT


def test_threads_s_hlavickou_do_500():
    out = caption.for_network("a" * 600, 12345, "threads")
    assert out.startswith(caption.AI_HEAD) and len(out) <= caption.THREADS_LIMIT


@pytest.mark.parametrize("network", ["fb", "ig"])
def test_fb_a_ig_maji_patku_ai(network):
    out = caption.for_network(CAP, 221, network)
    assert caption.AI_FOOTER in out
    # patka je za textem popisku (i za hashtagy), před koncem sítě
    assert out.index("#snemovna") < out.index(caption.AI_FOOTER)


def test_hlavicka_ani_patka_se_nezdvoji():
    once = caption.with_ai_label(CAP)
    assert caption.with_ai_label(once) == once
    fb = caption.for_network(once + "\n\n" + caption.AI_FOOTER, 221, "fb")
    assert fb.count(caption.AI_HEAD) == 1 and fb.count(caption.AI_FOOTER) == 1


def test_hlavicka_i_bez_ct_a_x_intent():
    assert caption.for_network("Text", None, "fb").startswith(caption.AI_HEAD)
    assert "Shrnut%C3%AD%20AI" in caption.x_intent_url(caption.x_text("Text", 5))


# --- validátor: bez výjimky podle formátu -----------------------------------

@pytest.mark.parametrize("card", [{}, {"format": "cesta", "cesta": {"kroky": []}}, {"format": "zmena"}])
def test_validator_neprijme_tvrzeni_bez_ai(card):
    errs = at.public_text_errors(card, "Cesta zákona bez shrnutí AI.\n\n#zakony", 311)
    assert any("bez AI" in e or "bez shrnutí AI" in e for e in errs), errs


def test_validator_neprijme_ai_note_bez_ai():
    card = {"format": "cesta", "ai_note": "Data: historie tisku psp.cz, bez shrnutí AI"}
    assert any("ai_note" in e for e in at.public_text_errors(card, "", 311))


def test_validator_hlida_oznaceni_ve_vsech_textech_site(monkeypatch):
    # kdyby konec sítě hlavičku ztratil (chyba v caption.py), validátor to nahlásí u každé sítě
    monkeypatch.setattr(caption, "with_ai_label", lambda c: c)
    errs = at.public_text_errors({"format": "cesta"}, "Cesta zákona trvala 40 dní.\n\n#zakony", 311)
    for name in ("Facebook", "Instagram", "Threads", "X"):
        assert any(name in e and "AI" in e for e in errs), (name, errs)


def test_validator_bezny_popisek_cesty_projde():
    assert at.public_text_errors({"format": "cesta"}, "Cesta zákona trvala 40 dní.\n\n#zakony", 311) == []
