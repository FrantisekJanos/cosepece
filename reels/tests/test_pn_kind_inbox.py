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
    """Sada dvou variant v3; úloha druhu stopa dostane sadu, jakou přijme: jedinou variantu template_pn_v2 formátu
    stopa (jinou šablonu server i inbox u stopy odmítnou)."""
    import json

    from hlidac_reels import inbox
    jid = _job(conn, druh, autopilot)
    if druh == "stopa":
        folder = _set(tmp_path, jid, ["ok"], templates={1: "template_pn_v2"})
        m = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        m["variants"][0]["format"] = "stopa"
        (folder / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    else:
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
    assert [r.status for r in items] == ["queued"]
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
    assert [r.status for r in items] == ["queued"]
    assert all(r.druh_dokumentu == "stopa" for r in items)


def _ingest_v2(conn, tmp_path, fmt, druh="bezny"):
    """Sada autopilota s jedinou variantou template_pn_v2 formátu fmt (video s jiným otiskem pro každou úlohu)."""
    import json

    from hlidac_reels import inbox
    jid = _job(conn, druh)
    folder = _set(tmp_path, jid, [f"ok{jid}"], templates={1: "template_pn_v2"})
    m = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    m["variants"][0]["format"] = fmt
    (folder / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    res = inbox.ingest_all(conn, tmp_path / "inbox", tmp_path / "media", autopilot_on=True)
    assert len(res) == 1 and res[0].ok
    return res[0], queue.set_items(conn, jid)


def _queue_item(conn, fmt, status, sha):
    rid = queue.add(conn, video_path="/v.mp4", video_sha256=sha, caption="x", ct=311, format=fmt,
                    template="template_pn_v2")
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_queue SET status=%s WHERE id=%s", (status, rid))
    conn.commit()
    return rid


@pytest.mark.pg
def test_first_new_format_held(conn, fake_probe, tmp_path):
    # rozhodnutí 6: první video nového formátu jde ke schválení i s autopilotem a druhem bezny
    res, items = _ingest_v2(conn, tmp_path, "predpo")
    assert res.autopilot is False and res.first_format_hold == "predpo" and res.kind_held is False
    assert [(r.status, r.autopilot, r.format) for r in items] == [("queued", False, "predpo")]
    # dokud první video nevyjde, drží se i další sada téhož formátu
    res, items = _ingest_v2(conn, tmp_path, "predpo")
    assert res.first_format_hold == "predpo" and [r.status for r in items] == ["queued"]


@pytest.mark.pg
def test_new_format_po_zverejneni_autopilot(conn, fake_probe, tmp_path):
    _queue_item(conn, "predpo", "published", "pub")
    _queue_item(conn, "priklad", "rejected", "rej")
    res, items = _ingest_v2(conn, tmp_path, "predpo")
    assert res.autopilot is True and res.first_format_hold is None
    assert [(r.status, r.autopilot) for r in items] == [("approved", True)]


@pytest.mark.pg
def test_new_format_zamitnute_drzi(conn, fake_probe, tmp_path):
    # zamítnuté nebo nezveřejněné video formátu se nepočítá: další sada jde zase ke schválení
    _queue_item(conn, "predpo", "rejected", "rej")
    _queue_item(conn, "predpo", "failed", "fail")
    _queue_item(conn, "priklad", "published", "pub")  # jiný formát nepomůže
    res, items = _ingest_v2(conn, tmp_path, "predpo")
    assert res.autopilot is False and res.first_format_hold == "predpo"
    assert [r.status for r in items] == ["queued"]


@pytest.mark.pg
def test_stopa_drzi_druh_ne_formatu(conn, fake_probe, tmp_path):
    # stopa má druh stopa: brzdí už druh dokumentu (hlášení kind_hold_text s příznakem), ne první video formátu
    res, items = _ingest_v2(conn, tmp_path, "stopa", druh="stopa")
    assert res.kind_held is True and res.kind_hold == "stopa" and res.first_format_hold is None
    assert res.formats == ["stopa"] and [r.status for r in items] == ["queued"]


@pytest.mark.pg
def test_stary_format_bez_brzdy(conn, fake_probe, tmp_path):
    res, items = _ingest(conn, tmp_path, "bezny")
    assert res.first_format_hold is None and res.formats == ["pn", "pn"]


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


def test_set_text_duvod_scenare():
    reel = dataclasses.replace(_reel("bezny"), format="predpo", template="template_pn_v2",
                               scenar_duvod="predpo: věcná změna, poslední video bylo pribeh")
    for kw in ({}, {"remaining": True}, {"reminder": True}):
        lines = messages.set_text([reel], **kw).splitlines()
        assert "Scénář: predpo – věcná změna, poslední video bylo pribeh" in lines, kw
    # bez důvodu (úloha před F3, víc PN, celý tisk) řádek není
    for duvod in (None, "", "  "):
        assert "Scénář" not in messages.set_text([dataclasses.replace(reel, scenar_duvod=duvod)])


def test_set_text_duvod_scenare_bez_predpony():
    # vynucený scénář bez dat: důvod nezačíná scénářem, scénář je formát položky
    reel = dataclasses.replace(_reel("oprava"), format="pribeh", template="template_pn_v1",
                               scenar_duvod="vynucený scénář priklad nemá data: pribeh: ruční kontrola (druh oprava)")
    assert ("Scénář: pribeh – vynucený scénář priklad nemá data: pribeh: ruční kontrola (druh oprava)"
            in messages.set_text([reel]).splitlines())
    # stopa a prehled jako předpona, jiné slovo předponou není
    stopa = dataclasses.replace(reel, format="stopa", template="template_pn_v2",
                                scenar_duvod="stopa: legislativní stopa (druh stopa)")
    assert "Scénář: stopa – legislativní stopa (druh stopa)" in messages.set_text([stopa]).splitlines()
    jine = dataclasses.replace(reel, format="predpo", scenar_duvod="cesta: něco")
    assert "Scénář: predpo – cesta: něco" in messages.set_text([jine]).splitlines()


@pytest.mark.pg
def test_inbox_prenese_duvod_scenare(conn, fake_probe, tmp_path):
    # důvod scénáře z úlohy (reel_jobs.scenar_duvod, zapisuje claim) se uloží ke každé položce sady
    from hlidac_reels import inbox
    jid = _job(conn, "bezny", autopilot=False)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET scenar_duvod = %s WHERE id = %s",
                    ("predpo: věcná změna, poslední video bylo pribeh", jid))
    conn.commit()
    _set(tmp_path, jid, ["ok", "ok"])
    (res,) = inbox.ingest_all(conn, tmp_path / "inbox", tmp_path / "media")
    assert res.ok
    items = queue.set_items(conn, jid)
    assert [r.scenar_duvod for r in items] == ["predpo: věcná změna, poslední video bylo pribeh"] * 2
    assert all(r.druh_dokumentu == "bezny" for r in items)


@pytest.mark.pg
def test_inbox_bez_duvodu_scenare(conn, fake_probe, tmp_path):
    res, items = _ingest(conn, tmp_path, "bezny", autopilot=False)
    assert [r.scenar_duvod for r in items] == [None, None]


def test_kind_hold_text():
    assert messages.kind_hold_text(12, "stopa") == \
        "⚠️ Sada #12: autopilot nezveřejnil, dokument je legislativní stopa. Jde ke schválení."
    assert messages.kind_hold_text(12, None) == \
        "⚠️ Sada #12: autopilot nezveřejnil, druh dokumentu není určený. Jde ke schválení."


# --- styl šablony v2 (reel_jobs.styl z claimu → reel_queue.styl; první video stylu podpis ke schválení) ---

def _ingest_styl(conn, tmp_path, fmt, styl, template="template_pn_v2"):
    import json

    from hlidac_reels import inbox
    jid = _job(conn, "bezny")
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET styl = %s WHERE id = %s", (styl, jid))
    conn.commit()
    folder = _set(tmp_path, jid, [f"ok{jid}"], templates={1: template})
    m = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    m["variants"][0]["format"] = fmt
    (folder / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    res = inbox.ingest_all(conn, tmp_path / "inbox", tmp_path / "media", autopilot_on=True)
    assert len(res) == 1 and res[0].ok
    return res[0], queue.set_items(conn, jid)


@pytest.mark.pg
def test_prvni_video_stylu_podpis_ke_schvaleni(conn, fake_probe, tmp_path):
    _queue_item(conn, "predpo", "published", "pub")  # formát už vyšel, brzdí jen nový styl
    res, items = _ingest_styl(conn, tmp_path, "predpo", "podpis")
    assert res.autopilot is False and res.first_style_hold == "podpis" and res.first_format_hold is None
    assert [(r.status, r.styl) for r in items] == [("queued", "podpis")]
    # zaklad brzdu nemá
    res, items = _ingest_styl(conn, tmp_path, "predpo", "zaklad")
    assert res.autopilot is True and res.first_style_hold is None and [r.styl for r in items] == ["zaklad"]


@pytest.mark.pg
def test_styl_podpis_po_zverejneni_autopilot(conn, fake_probe, tmp_path):
    _queue_item(conn, "predpo", "published", "pub")
    rid = _queue_item(conn, "priklad", "published", "pub2")
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_queue SET styl = 'podpis' WHERE id = %s", (rid,))
    conn.commit()
    res, items = _ingest_styl(conn, tmp_path, "predpo", "podpis")
    assert res.autopilot is True and res.first_style_hold is None
    assert [(r.status, r.styl) for r in items] == [("approved", "podpis")]


@pytest.mark.pg
def test_styl_jen_u_sablony_v2(conn, fake_probe, tmp_path):
    # úloha před styly (styl NULL) u šablony v2 = zaklad; jiná šablona styl nemá
    _queue_item(conn, "predpo", "published", "pub")
    _, items = _ingest_styl(conn, tmp_path, "predpo", None)
    assert [r.styl for r in items] == ["zaklad"]
    _, items = _ingest_styl(conn, tmp_path, "pribeh", "podpis", template="template_pn_v1")
    assert [r.styl for r in items] == [None]
