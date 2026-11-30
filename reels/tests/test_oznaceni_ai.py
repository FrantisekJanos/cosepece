"""Doplnění označení AI do popisků už zveřejněných Reels (reels-oznaceni-ai): plán změn a úprava popisu na FB."""
from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from hlidac_reels import caption as cap
from hlidac_reels import oznaceni_ai as oz
from test_meta import G, PAGE_TOKEN, _meta


def _reel(**kw):
    base = dict(id=73, ct=311, caption="PN 2376 podal Jan Novák (ANO).\n\n#snemovna", fb_video_id="F1",
                ig_media_id="I1", ig_permalink="https://www.instagram.com/reel/x/", threads_media_id="T1",
                threads_permalink="https://www.threads.net/p/y")
    base.update(kw)
    return SimpleNamespace(**base)


def test_plan_fb_upravit_ig_a_threads_rucne():
    ch = {c.network: c for c in oz.plan(_reel())}
    assert ch["fb"].action == "upravit" and ch["fb"].new_text.startswith(cap.AI_HEAD)
    assert cap.AI_FOOTER in ch["fb"].new_text
    assert ch["ig"].action == "rucne" and "API" in ch["ig"].note
    assert ch["threads"].action == "rucne"


def test_plan_fb_uz_oznaceny_je_ok():
    live = cap.for_network(_reel().caption, 311, "fb")
    assert oz.plan(_reel(), fb_live=live)[0].action == "ok"
    assert oz.plan(_reel(), fb_live="PN 2376 podal Jan Novák (ANO).")[0].action == "upravit"


def test_plan_jen_site_kde_polozka_vysla():
    assert [c.network for c in oz.plan(_reel(ig_media_id=None, threads_media_id=None))] == ["fb"]


def test_report_rika_dry_run():
    text = oz.report(oz.plan(_reel()))
    assert "dry-run" in text and "#73 fb F1: upravit" in text and cap.AI_HEAD.strip() in text


def test_apply_bez_ids_odmitne(capsys):
    assert oz.main(["--apply-fb"]) == 2
    assert "hromadn" in capsys.readouterr().err


def test_meta_fb_description_cte_a_prepise():
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.startswith(f"{G}/PAGE1?"):
            return httpx.Response(200, json={"access_token": PAGE_TOKEN})
        if req.method == "GET" and url.startswith(f"{G}/F1?"):
            assert req.url.params["fields"] == "description"
            return httpx.Response(200, json={"description": "starý", "id": "F1"})
        if req.method == "POST" and url.startswith(f"{G}/F1"):
            assert parse_qs(req.content.decode())["description"] == ["nový"]
            return httpx.Response(200, json={"success": True})
        raise AssertionError(url)

    m = _meta(handler, calls)
    assert m.fb_description("F1") == "starý"
    m.fb_set_description("F1", "nový")
    assert any(c.method == "POST" for c in calls)


def test_meta_fb_set_description_chyba():
    def handler(req):
        if str(req.url).startswith(f"{G}/PAGE1?"):
            return httpx.Response(200, json={"access_token": PAGE_TOKEN})
        return httpx.Response(200, json={"success": False})

    from hlidac_reels.meta import MetaError
    with pytest.raises(MetaError):
        _meta(handler).fb_set_description("F1", "x")
