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


def _reel(conn, ct=221, set_id=None, status="published", sha="a", fmt=None):
    from hlidac_reels import queue
    rid = queue.add(conn, video_path="/v.mp4", video_sha256=sha, caption="x", ct=ct, set_id=set_id, format=fmt)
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


class FakeNet:
    """Falešná Meta i Threads: exists[(síť, id)] = True/False/výjimka."""

    def __init__(self, exists=None):
        self.exists = exists or {}
        self.calls = []

    def _check(self, net, oid):
        self.calls.append((net, oid))
        v = self.exists.get((net, oid), True)
        if isinstance(v, Exception):
            raise v
        return v

    def object_exists(self, oid, kind=None):
        return self._check(kind or "threads", oid)


def _ids(conn, rid, fb="V1", ig="M1", th=None):
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_queue SET fb_video_id=%s, ig_media_id=%s, threads_media_id=%s WHERE id=%s",
                    (fb, ig, th, rid))
    conn.commit()


def _exists(conn, rid):
    with conn.cursor() as cur:
        cur.execute("SELECT fb_exists, ig_exists, threads_exists, exists_checked_at IS NOT NULL "
                    "FROM reel_queue WHERE id=%s", (rid,))
        return cur.fetchone()


def test_recheck_smazane_fb(conn):
    from hlidac_reels import predkladatele
    rid = _reel(conn)
    _ids(conn, rid, th="T1")
    net = FakeNet({("fb", "V1"): False})
    s = predkladatele.recheck(conn, net, net)
    assert s.zkontrolovano == 1 and s.smazane == {"fb": [rid], "ig": [], "threads": []}
    assert _exists(conn, rid) == (False, True, True, True)


def test_recheck_chyba_nemeni(conn):
    from hlidac_reels import predkladatele
    from hlidac_reels.meta import MetaError
    rid = _reel(conn)
    _ids(conn, rid)
    net = FakeNet({("fb", "V1"): MetaError("výpadek", status=500, code=2)})
    s = predkladatele.recheck(conn, net, None)
    assert _exists(conn, rid)[0] is None and s.chyby and not s.zastaveno_limitem


def test_recheck_limit_zastavi(conn):
    from hlidac_reels import predkladatele
    from hlidac_reels.meta import MetaError
    a, b = _reel(conn, sha="a"), _reel(conn, sha="b")
    _ids(conn, a)
    _ids(conn, b, fb="V2", ig="M2")
    net = FakeNet({("fb", "V1"): MetaError("limit", status=400, code=4)})
    s = predkladatele.recheck(conn, net, None)
    assert s.zastaveno_limitem and s.smazane["fb"] == []
    assert ("fb", "V2") not in net.calls
    assert _exists(conn, b) == (None, None, None, False)


def test_recheck_nanecisto_nic_nezapise(conn):
    from hlidac_reels import predkladatele
    rid = _reel(conn)
    _ids(conn, rid)
    s = predkladatele.recheck(conn, FakeNet({("ig", "M1"): False}), None, nanecisto=True)
    assert s.smazane["ig"] == [rid] and s.doplnene_snimky == 1
    assert _exists(conn, rid) == (None, None, None, False) and _rows(conn, rid) == []


def test_recheck_doplni_snimek(conn):
    from hlidac_reels import predkladatele
    done, todo, nepub = _reel(conn, sha="a"), _reel(conn, sha="b"), _reel(conn, sha="c", status="rejected")
    predkladatele.snapshot(conn, done)
    s = predkladatele.recheck(conn, FakeNet(), None)
    assert s.doplnene_snimky == 1 and _rows(conn, todo)[0][5] == "backfill"
    assert _rows(conn, nepub) == [] and _rows(conn, done)[0][5] == "publish"


def test_recheck_chyba_snimku_nepreskoci_ostatni(conn, monkeypatch):
    from hlidac_reels import predkladatele
    a, b = _reel(conn, sha="a"), _reel(conn, sha="b")
    real = predkladatele.snapshot

    def flaky(c, rid, zdroj="publish"):
        if rid == a:
            raise RuntimeError("tajne")
        return real(c, rid, zdroj)
    monkeypatch.setattr(predkladatele, "snapshot", flaky)
    s = predkladatele.recheck(conn, FakeNet(), None)
    assert s.zkontrolovano == 2 and _rows(conn, b) and any(f"#{a}" in c for c in s.chyby)
    assert not any("tajne" in c for c in s.chyby)


def test_recheck_limit_davky(conn):
    from hlidac_reels import predkladatele
    ids = [_reel(conn, sha=str(i)) for i in range(3)]
    for i in ids:
        _ids(conn, i, fb=f"V{i}", ig=f"M{i}")
    s = predkladatele.recheck(conn, FakeNet(), None, limit=2)
    assert s.zkontrolovano == 2 and s.zbyva == 1
    s = predkladatele.recheck(conn, FakeNet(), None, limit=2)
    assert _exists(conn, ids[2])[3] is True  # další běh vezme nejdřív neověřená


def test_stopa_mimo_soucty(conn):
    # rozhodnutí 3: video ke stopě se do součtů klubů nezapočítává, snímek nemá žádný řádek
    from hlidac_reels import predkladatele
    jid = _job(conn, 221, [2376])
    stopa = _reel(conn, set_id=jid, sha="s", fmt="stopa")
    assert predkladatele.rows_for(conn, stopa) == []
    assert predkladatele.snapshot(conn, stopa) == 0 and _rows(conn, stopa) == []
    pribeh = _reel(conn, set_id=_job(conn, 221, [2376]), sha="p", fmt="pribeh")
    assert [(r.ct, r.pn, r.predmet, r.klub) for r in predkladatele.rows_for(conn, pribeh)] == \
        [(221, None, "tisk", "napric_kluby"), (221, 2376, "pn", "SPD")]


def test_recheck_stopa_bez_snimku(conn):
    # stopa se bere jako video se snímkem: /prepocet ji nedoplňuje ani nepočítá (posudek D10)
    from hlidac_reels import predkladatele
    stopa = _reel(conn, set_id=_job(conn, 221, [2376]), sha="s", fmt="stopa")
    for _ in range(2):
        s = predkladatele.recheck(conn, FakeNet(), None, nanecisto=True)
        assert s.doplnene_snimky == 0 and s.zkontrolovano == 1
    for _ in range(2):
        s = predkladatele.recheck(conn, FakeNet(), None)
        assert s.doplnene_snimky == 0 and not s.chyby
    assert _rows(conn, stopa) == []
