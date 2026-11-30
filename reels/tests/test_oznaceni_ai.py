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


def test_plan_fb_upravit_ig_komentar_threads_odpoved():
    ch = {c.network: c for c in oz.plan(_reel())}
    assert ch["fb"].action == "upravit" and ch["fb"].new_text.startswith(cap.AI_HEAD)
    assert cap.AI_FOOTER in ch["fb"].new_text
    assert ch["ig"].action == "komentar" and ch["ig"].new_text == oz.AI_MARK
    assert ch["threads"].action == "odpoved"


def test_plan_ig_threads_uz_oznacene_jsou_ok():
    ch = {c.network: c for c in oz.plan(_reel(), marked={"ig": True, "threads": True})}
    assert ch["ig"].action == "ok" and ch["threads"].action == "ok"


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


def test_ai_mark_ma_ai_a_myli():
    assert "AI" in oz.AI_MARK and "mýlit" in oz.AI_MARK


def _state():
    st = {}
    return st, st.get, st.__setitem__


def test_add_mark_prida_a_zapise():
    st, get, put = _state()
    posted = []
    res = oz.add_mark(5, "threads", "M1", list_fn=lambda m: [{"text": "jiná odpověď"}],
                      post_fn=lambda m, t: posted.append((m, t)) or "R1", get_state=get, set_state=put)
    assert res == "pridano" and posted == [("M1", oz.AI_MARK)] and st == {"ai_oznaceni:threads:5": "R1"}


def test_add_mark_podruhe_nic_neposle():
    st, get, put = _state()
    st["ai_oznaceni:ig:5"] = "C1"
    called = []
    res = oz.add_mark(5, "ig", "M1", list_fn=lambda m: called.append("list") or [],
                      post_fn=lambda m, t: called.append("post") or "X", get_state=get, set_state=put)
    assert res == "uz" and called == []


def test_add_mark_existujici_komentar_se_neprida():
    st, get, put = _state()
    res = oz.add_mark(5, "ig", "M1", list_fn=lambda m: [{"text": " " + oz.AI_MARK + " "}],
                      post_fn=lambda m, t: pytest.fail("nemá posílat"), get_state=get, set_state=put)
    assert res == "uz" and st["ai_oznaceni:ig:5"] == "nalezeno"


def test_apply_ig_bez_ids_odmitne(capsys):
    assert oz.main(["--apply-threads"]) == 2
    assert oz.main(["--apply-ig"]) == 2


def test_meta_ig_comment_a_comments():
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if req.method == "GET" and url.startswith(f"{G}/I1/comments?"):
            return httpx.Response(200, json={"data": [{"id": "C0", "text": "ahoj"}]})
        if req.method == "POST" and url == f"{G}/I1/comments":
            assert parse_qs(req.content.decode())["message"] == [oz.AI_MARK]
            return httpx.Response(200, json={"id": "C1"})
        raise AssertionError(url)

    m = _meta(handler)
    assert m.ig_comments("I1") == [{"id": "C0", "text": "ahoj"}]
    assert m.ig_comment("I1", oz.AI_MARK) == "C1"


def test_threads_reply_kontejner_a_publish():
    from test_threads import G as TG, _threads
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if req.method == "GET" and url.startswith(f"{TG}/T1/replies?"):
            return httpx.Response(200, json={"data": [{"id": "R0", "text": "x"}]})
        if req.method == "POST" and url == f"{TG}/U1/threads":
            form = parse_qs(req.content.decode())
            assert form["reply_to_id"] == ["T1"] and form["media_type"] == ["TEXT"]
            assert form["text"] == [oz.AI_MARK]
            return httpx.Response(200, json={"id": "K1"})
        if req.method == "GET" and url.startswith(f"{TG}/K1?"):
            return httpx.Response(200, json={"status": "FINISHED"})
        if req.method == "POST" and url == f"{TG}/U1/threads_publish":
            assert parse_qs(req.content.decode())["creation_id"] == ["K1"]
            return httpx.Response(200, json={"id": "R1"})
        raise AssertionError(url)

    t = _threads(handler, calls)
    assert t.replies("T1") == [{"id": "R0", "text": "x"}]
    assert t.reply("T1", oz.AI_MARK) == "R1"
