"""Zápis snímku předkladatelů a recheck existence příspěvků (#184; PostgreSQL, marker pg)."""
from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def conn():
    # TRUNCATE nesmí zasáhnout produkční frontu: jen s výslovným souhlasem
    if os.environ.get("REELS_TEST_DB") != "1":
        pytest.skip("chybí REELS_TEST_DB=1 (testy mažou tabulky reel_*)")
    from hlidac_reels import db
    c = db.connect()
    db.migrate(c)
    with c.cursor() as cur:
        cur.execute("TRUNCATE reel_queue, reel_jobs, reel_events, reel_predkladatele RESTART IDENTITY")
        # dočasné tabulky zastíní skutečné tisky a pn jen v tomto spojení
        cur.execute("CREATE TEMP TABLE tisky (ct int, typ_navrhu text, navrhovatel_klub text, navrhovatele text)")
        cur.execute("CREATE TEMP TABLE pn (cislo int, ct int, klub text)")
        cur.execute("INSERT INTO tisky VALUES (221, 'poslanecký', 'ANO2011,ODS', NULL), (90, 'vládní', NULL, NULL)")
        cur.execute("INSERT INTO pn VALUES (2376, 221, 'SPD'), (2377, 221, NULL)")
    c.commit()
    yield c
    c.close()


def _reel(conn, ct=221, set_id=None, status="published", sha="a"):
    from hlidac_reels import queue
    rid = queue.add(conn, video_path="/v.mp4", video_sha256=sha, caption="x", ct=ct, set_id=set_id)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_queue SET status=%s WHERE id=%s", (status, rid))
    conn.commit()
    return rid


def _job(conn, ct, focus_pn):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO reel_jobs (source, ct, status, focus_pn) VALUES ('manual', %s, 'done', %s) "
                    "RETURNING id", (ct, focus_pn))
        jid = cur.fetchone()[0]
    conn.commit()
    return jid


def _rows(conn, rid):
    with conn.cursor() as cur:
        cur.execute("SELECT ct, pn, predmet, typ_predkladatele, klub, zdroj FROM reel_predkladatele "
                    "WHERE reel_id=%s ORDER BY pn NULLS FIRST", (rid,))
        return cur.fetchall()


def test_tisk_a_pn(conn):
    from hlidac_reels import predkladatele
    rid = _reel(conn, set_id=_job(conn, 221, [2376, 2377]))
    assert predkladatele.snapshot(conn, rid) == 3
    assert _rows(conn, rid) == [
        (221, None, "tisk", "poslanci", "napric_kluby", "publish"),
        (221, 2376, "pn", "poslanci", "SPD", "publish"),
        (221, 2377, "pn", "neurceno", "neurceno", "publish"),
    ]


def test_opakovany_zapis_bez_duplicit(conn):
    from hlidac_reels import predkladatele
    rid = _reel(conn, set_id=_job(conn, 221, [2376, 2377]))
    predkladatele.snapshot(conn, rid)
    predkladatele.snapshot(conn, rid, zdroj="backfill")
    rows = _rows(conn, rid)
    assert len(rows) == 3 and {r[5] for r in rows} == {"backfill"}


def test_bez_ulohy(conn):
    from hlidac_reels import predkladatele
    rid = _reel(conn, ct=90)
    predkladatele.snapshot(conn, rid)
    assert _rows(conn, rid) == [(90, None, "tisk", "vlada", None, "publish")]


def test_bez_ct(conn):
    from hlidac_reels import predkladatele
    rid = _reel(conn, ct=None)
    predkladatele.snapshot(conn, rid)
    assert _rows(conn, rid) == [(None, None, "tisk", "neurceno", None, "publish")]


def test_tisk_chybi_v_tisky(conn):
    from hlidac_reels import predkladatele
    rid = _reel(conn, ct=999)
    predkladatele.snapshot(conn, rid)
    assert _rows(conn, rid)[0][3] == "neurceno"


def test_snapshot_safe_chybu_zaloguje(conn, monkeypatch):
    from hlidac_reels import events, predkladatele
    rid = _reel(conn)

    def boom(*a, **k):
        raise RuntimeError("tajne")
    monkeypatch.setattr(predkladatele, "snapshot", boom)
    predkladatele.snapshot_safe(conn, rid)
    with conn.cursor() as cur:
        cur.execute("SELECT kind, detail FROM reel_events WHERE reel_id=%s", (rid,))
        kind, detail = cur.fetchone()
    assert kind == "predkladatele_chyba" and "tajne" not in str(detail)
