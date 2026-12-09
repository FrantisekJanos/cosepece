"""Autopilot jen pro běžný PN a druh dokumentu v Telegramu (inbox, queue, messages)."""
from __future__ import annotations

import dataclasses
import os
from datetime import datetime, timezone

import pytest

from hlidac_reels import media, messages, queue
from hlidac_reels.media import VideoInfo

from test_inbox import _set  # noqa: F401  (pomocná sada souborů)

OK = VideoInfo("h264", "aac", 1080, 1920, 30.0)


@pytest.fixture
def conn():
    if os.environ.get("REELS_TEST_DB") != "1":
        pytest.skip("chybí REELS_TEST_DB=1 (testy mažou tabulky reel_jobs a reel_queue)")
    from hlidac_reels import db
    c = db.connect()
    db.migrate(c)
    with c.cursor() as cur:
        cur.execute("TRUNCATE reel_jobs RESTART IDENTITY; TRUNCATE reel_queue RESTART IDENTITY")
    c.commit()
    yield c
    c.close()


@pytest.fixture
def fake_probe(monkeypatch):
    monkeypatch.setattr(media, "probe", lambda path: VideoInfo("h264", "aac", 1080, 1920, 30.0,
                                                               len(open(path, "rb").read())))


def _job(conn, druh, autopilot=True):
    from hlidac_reels import jobs
    jid = jobs.add(conn, source="manual", ct=311)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='done', autopilot=%s, druh_dokumentu=%s WHERE id=%s",
                    (autopilot, druh, jid))
    conn.commit()
    return jid


def _ingest(conn, tmp_path, druh, autopilot=True, autopilot_on=True):
    from hlidac_reels import inbox
    jid = _job(conn, druh, autopilot)
    _set(tmp_path, jid, ["ok", "ok"])
    res = inbox.ingest_all(conn, tmp_path / "inbox", tmp_path / "media", autopilot_on=autopilot_on)
    assert len(res) == 1 and res[0].ok
    return res[0], queue.set_items(conn, jid)


@pytest.mark.pg
def test_autopilot_jen_bezny(conn, fake_probe, tmp_path):
    res, items = _ingest(conn, tmp_path, "bezny")
    assert res.autopilot is True and res.kind_held is False
    assert [r.status for r in items] == ["approved", "approved"]
    assert all(r.autopilot and r.druh_dokumentu == "bezny" for r in items)


@pytest.mark.pg
def test_autopilot_stopa_jde_ke_schvaleni(conn, fake_probe, tmp_path):
    res, items = _ingest(conn, tmp_path, "stopa")
    assert res.autopilot is False and res.kind_held is True and res.kind_hold == "stopa"
    assert [r.status for r in items] == ["queued", "queued"]
    assert all(not r.autopilot and r.druh_dokumentu == "stopa" for r in items)


@pytest.mark.pg
def test_autopilot_bez_druhu_jde_ke_schvaleni(conn, fake_probe, tmp_path):
    res, items = _ingest(conn, tmp_path, None)
    assert res.autopilot is False and res.kind_held is True and res.kind_hold is None
    assert [r.status for r in items] == ["queued", "queued"]
    assert all(r.druh_dokumentu is None for r in items)


@pytest.mark.pg
def test_bez_autopilota_neni_kind_held(conn, fake_probe, tmp_path):
    res, items = _ingest(conn, tmp_path, "stopa", autopilot=False)
    assert res.kind_held is False and res.autopilot is False
    assert [r.status for r in items] == ["queued", "queued"]
    assert all(r.druh_dokumentu == "stopa" for r in items)


def _reel(druh):
    base = {f.name: None for f in dataclasses.fields(queue.Reel)}
    base.update(id=1, source="manual", ct=311, format="pn", video_path="v.mp4", video_sha256="x",
                caption="Popisek 1\nDruhý řádek", status="queued", attempts=0,
                created_at=datetime.now(timezone.utc), set_id=12, variant=1, template="template_v3",
                autopilot=False, send_attempts=0, druh_dokumentu=druh)
    return queue.Reel(**base)


def test_set_text_ukaze_druh():
    assert "Druh: legislativní stopa" in messages.set_text([_reel("stopa")])
    assert "Druh: legislativní stopa" in messages.set_text([_reel("stopa")], remaining=True)
    assert "Druh: legislativní stopa" in messages.set_text([_reel("stopa")], reminder=True)
    assert "Druh:" not in messages.set_text([_reel("bezny")])
    assert "Druh:" not in messages.set_text([_reel(None)])
    assert "Druh: nový_druh" in messages.set_text([_reel("nový_druh")])


def test_kind_hold_text():
    assert messages.kind_hold_text(12, "stopa") == \
        "⚠️ Sada #12: autopilot nezveřejnil, dokument je legislativní stopa. Jde ke schválení."
    assert messages.kind_hold_text(12, None) == \
        "⚠️ Sada #12: autopilot nezveřejnil, druh dokumentu není určený. Jde ke schválení."
