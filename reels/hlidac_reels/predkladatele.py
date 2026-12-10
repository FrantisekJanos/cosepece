"""Snímek předkladatele a klubu u zveřejněných Reels (#184).

Při zveřejnění videa se zapíše, ke kterému tisku a PN patří a kdo je předložil (typ předkladatele, klub ke dni
předložení). Data jsou pro analýzu vyváženosti (#128, #185); co nejde určit, je „neurceno“, nic se nedomýšlí.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

NEURCENO = "neurceno"
NAPRIC = "napric_kluby"

# tisky.typ_navrhu → typ předkladatele
TYPES = {"vládní": "vlada", "poslanecký": "poslanci", "senátní": "senat", "krajský": "kraj"}


@dataclass(frozen=True)
class Radek:
    ct: int | None
    pn: int | None
    predmet: str
    typ_predkladatele: str
    klub: str | None
    kluby_vsechny: list[str] = field(default_factory=list)


def _unique(items) -> list[str]:
    """Kluby bez prázdných hodnot a opakování, v pořadí výskytu."""
    out: list[str] = []
    for item in items:
        item = (item or "").strip()
        if item and item not in out:
            out.append(item)
    return out


def _clubs(tisk: dict) -> tuple[str | None, list[str]]:
    """(klub prvního navrhovatele, všechny kluby skupiny) z tisky.navrhovatele, jinak z tisky.navrhovatel_klub."""
    first, all_clubs = None, []
    raw = tisk.get("navrhovatele")
    if raw:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            data = None
        if isinstance(data, dict):
            prvni = data.get("prvni")
            if isinstance(prvni, dict):
                first = (prvni.get("klub") or "").strip() or None
            if isinstance(data.get("kluby"), dict):
                all_clubs = _unique(data["kluby"].keys())
    parts = (tisk.get("navrhovatel_klub") or "").split(",")
    if first is None and parts:
        first = parts[0].strip() or None
    if not all_clubs:
        all_clubs = _unique(parts)
    if first and first not in all_clubs:
        all_clubs.insert(0, first)
    return first, all_clubs


def classify_tisk(ct: int | None, tisk: dict | None) -> Radek:
    """Řádek snímku pro celý tisk podle tisky.typ_navrhu, navrhovatel_klub a navrhovatele."""
    if ct is None or tisk is None:
        return Radek(ct, None, "tisk", NEURCENO, None, [])
    typ = TYPES.get((tisk.get("typ_navrhu") or "").strip(), NEURCENO)
    if typ != "poslanci":
        return Radek(ct, None, "tisk", typ, None, [])
    first, all_clubs = _clubs(tisk)
    if not first:
        return Radek(ct, None, "tisk", typ, NEURCENO, all_clubs)
    return Radek(ct, None, "tisk", typ, NAPRIC if len(all_clubs) > 1 else first, all_clubs)


def classify_pn(ct: int | None, cislo: int, pn: dict | None) -> Radek:
    """Řádek snímku pro jeden PN podle pn.klub (klub ke dni podání); bez klubu se typ nedomýšlí."""
    club = ((pn or {}).get("klub") or "").strip()
    if not club:
        return Radek(ct, cislo, "pn", NEURCENO, NEURCENO, [])
    return Radek(ct, cislo, "pn", "poslanci", club, [club])


# formáty, které se do součtů klubů nezapočítávají: video ke stopě upozorňuje na lobbing, ne na předkladatele
# (rozhodnutí majitele 3, reels-iterace-2026-12/04-rozhodnuti-majitele.md); snímek nemá žádný řádek
MIMO_SOUCTY = ("stopa",)


def rows_for(conn, reel_id: int) -> list[Radek]:
    """Řádky snímku videa: celý tisk a každý PN z reel_jobs.focus_pn (vazba reel_queue.set_id).

    Video formátu z MIMO_SOUCTY (stopa) nemá žádný řádek: do vyváženosti klubů nevstupuje (rozhodnutí 3).
    """
    with conn.cursor() as cur:
        cur.execute("SELECT q.ct, j.focus_pn, q.format FROM reel_queue q LEFT JOIN reel_jobs j ON j.id = q.set_id "
                    "WHERE q.id = %s", (reel_id,))
        row = cur.fetchone()
        if row is None:
            return []
        ct, focus_pn, fmt = row
        if fmt in MIMO_SOUCTY:
            return []
        tisk = None
        if ct is not None:
            cur.execute("SELECT typ_navrhu, navrhovatel_klub, navrhovatele FROM tisky WHERE ct = %s LIMIT 1", (ct,))
            t = cur.fetchone()
            if t:
                tisk = {"typ_navrhu": t[0], "navrhovatel_klub": t[1], "navrhovatele": t[2]}
        out = [classify_tisk(ct, tisk)]
        for cislo in focus_pn or []:
            # číslo PN se v období neopakuje, přednost má přesto řádek téhož tisku
            cur.execute("SELECT klub FROM pn WHERE cislo = %s ORDER BY (ct IS NOT DISTINCT FROM %s) DESC LIMIT 1",
                        (cislo, ct))
            p = cur.fetchone()
            out.append(classify_pn(ct, int(cislo), {"klub": p[0]} if p else None))
    return out


def snapshot(conn, reel_id: int, zdroj: str = "publish") -> int:
    """Zapíše (upsert) snímek videa, smaže jeho řádky, které už neplatí, commitne; vrací počet řádků."""
    rows = rows_for(conn, reel_id)
    try:
        with conn.cursor() as cur:
            keep = []
            for r in rows:
                cur.execute(
                    "INSERT INTO reel_predkladatele (reel_id, ct, pn, predmet, typ_predkladatele, klub, "
                    "kluby_vsechny, zdroj) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (reel_id, COALESCE(ct, 0), COALESCE(pn, 0)) DO UPDATE SET "
                    "predmet = EXCLUDED.predmet, typ_predkladatele = EXCLUDED.typ_predkladatele, "
                    "klub = EXCLUDED.klub, kluby_vsechny = EXCLUDED.kluby_vsechny, zdroj = EXCLUDED.zdroj, "
                    "snapshot_at = now() RETURNING id",
                    (reel_id, r.ct, r.pn, r.predmet, r.typ_predkladatele, r.klub, r.kluby_vsechny, zdroj))
                keep.append(cur.fetchone()[0])
            cur.execute("DELETE FROM reel_predkladatele WHERE reel_id = %s AND NOT (id = ANY(%s))", (reel_id, keep))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return len(rows)


def snapshot_safe(conn, reel_id: int) -> None:
    """Snímek při zveřejnění: chyba se jen zaloguje do reel_events, zveřejnění tím neselže."""
    from . import events
    try:
        snapshot(conn, reel_id)
    except Exception as e:  # noqa: BLE001 – text výjimky se neukládá (mohl by obsahovat tajemství)
        conn.rollback()
        try:
            events.add(conn, "predkladatele_chyba", reel_id=reel_id, detail={"chyba": type(e).__name__})
        except Exception:  # noqa: BLE001 – ani zápis události nesmí zveřejnění shodit
            conn.rollback()


@dataclass
class Souhrn:
    zkontrolovano: int = 0
    smazane: dict[str, list[int]] = field(default_factory=lambda: {"fb": [], "ig": [], "threads": []})
    doplnene_snimky: int = 0
    chyby: list[str] = field(default_factory=list)
    zastaveno_limitem: bool = False
    zbyva: int = 0  # zveřejněná videa nad limit dávky, na která se nedostalo


def _limit(e: Exception) -> bool:
    from .meta import RATE_LIMIT_CODES, RATE_LIMIT_SUBCODES
    return getattr(e, "code", None) in RATE_LIMIT_CODES or getattr(e, "subcode", None) in RATE_LIMIT_SUBCODES


def recheck(conn, meta, threads, *, nanecisto: bool = False, limit: int | None = None) -> Souhrn:
    """Ověří, zda zveřejněná videa na FB, IG a Threads ještě existují, a doplní chybějící snímky předkladatelů.

    Smazané = jen jednoznačná odpověď API (object_exists vrátí False). Jiná chyba stav sítě nemění; limit Meta
    procházení zastaví. nanecisto=True nic nezapisuje, jen spočítá, co by se změnilo. limit = nejvýš tolik videí
    za běh (bot nesmí stát dlouho); nejdřív jdou dosud neověřená, pak nejdéle neověřovaná.
    Video formátu z MIMO_SOUCTY (stopa) se bere jako video se snímkem: řádky v reel_predkladatele záměrně nemá
    a doplňovat se nemá (posudek D10, varianta 1).
    """
    from .meta import MetaError
    from .threads import ThreadsError
    s = Souhrn()
    with conn.cursor() as cur:
        cur.execute("SELECT q.id, q.fb_video_id, q.ig_media_id, q.threads_media_id, "
                    "(COALESCE(q.format = ANY(%s), false) "
                    " OR EXISTS (SELECT 1 FROM reel_predkladatele p WHERE p.reel_id = q.id)) "
                    "FROM reel_queue q WHERE q.status = 'published' "
                    "ORDER BY q.exists_checked_at NULLS FIRST, q.id", (list(MIMO_SOUCTY),))
        reels = cur.fetchall()
    conn.commit()
    if limit is not None and len(reels) > limit:
        s.zbyva = len(reels) - limit
        reels = reels[:limit]
    for reel_id, fb, ig, th, has_snapshot in reels:
        if not has_snapshot:
            s.doplnene_snimky += 1
            if not nanecisto:
                try:
                    snapshot(conn, reel_id, zdroj="backfill")
                except Exception as e:  # noqa: BLE001 – jedno video nesmí zastavit kontrolu ostatních
                    conn.rollback()
                    s.doplnene_snimky -= 1
                    s.chyby.append(f"#{reel_id} snímek: {type(e).__name__}")
        found: dict[str, bool] = {}
        checks = [("fb", fb, lambda i: meta.object_exists(i, "fb")),
                  ("ig", ig, lambda i: meta.object_exists(i, "ig"))]
        if threads is not None:
            checks.append(("threads", th, threads.object_exists))
        for net, oid, fn in checks:
            if not oid:
                continue
            try:
                found[net] = bool(fn(oid))
            except (MetaError, ThreadsError) as e:
                s.chyby.append(f"#{reel_id} {net}: {e.message}")
                if _limit(e):
                    s.zastaveno_limitem = True
                    break
            if found.get(net) is False:
                s.smazane[net].append(reel_id)
        if s.zastaveno_limitem:
            break
        s.zkontrolovano += 1
        if not nanecisto:
            # čas kontroly i bez ID sítí, ať se dávky střídají; sloupce jen z pevné množiny fb/ig/threads
            sets = "".join(f"{net}_exists = %s, " for net in found)
            with conn.cursor() as cur:
                cur.execute(f"UPDATE reel_queue SET {sets}exists_checked_at = now() WHERE id = %s",
                            (*found.values(), reel_id))
            conn.commit()
    return s


def souhrn_text(s: Souhrn, nanecisto: bool) -> str:
    """Souhrn kontroly /prepocet česky pro Telegram a příkazovou řádku."""
    def net(label: str, ids: list[int]) -> str:
        return f"{label} {len(ids)}" + (" (" + ", ".join(f"#{i}" for i in ids) + ")" if ids else "")
    chyby = f"Chyby: {len(s.chyby)}" + (" (" + "; ".join(s.chyby[:5]) + ")" if s.chyby else "") + "."
    text = (f"Zkontrolováno {s.zkontrolovano} videí. Smazané: {net('FB', s.smazane['fb'])}, "
            f"{net('IG', s.smazane['ig'])}, {net('Threads', s.smazane['threads'])}. "
            f"Doplněné snímky: {s.doplnene_snimky}. {chyby}")
    if nanecisto:
        text = "Nanečisto, nic se nezapsalo. " + text
    if s.zbyva:
        text += f" Zbývá {s.zbyva} videí, pusťte /prepocet znovu."
    if s.zastaveno_limitem:
        text += " Zastaveno limitem Meta, pusťte později."
    return text


def main(argv=None) -> int:
    """reels-prepocet [--nanecisto]: ověří existenci zveřejněných Reels a doplní snímky předkladatelů."""
    import argparse
    import os
    import sys

    from . import db
    from .bot import threads_token
    from .meta import Meta
    from .threads import Threads
    ap = argparse.ArgumentParser(prog="reels-prepocet", description=main.__doc__)
    ap.add_argument("--nanecisto", action="store_true", help="nic nezapisovat, jen vypsat, co by se změnilo")
    args = ap.parse_args(argv)
    env = os.environ
    missing = [k for k in ("META_SYSTEM_TOKEN", "META_PAGE_ID", "META_IG_USER_ID") if not env.get(k)]
    if missing:
        print("Chybí proměnné prostředí: " + ", ".join(missing), file=sys.stderr)
        return 1
    meta = Meta(env["META_SYSTEM_TOKEN"], env["META_PAGE_ID"], env["META_IG_USER_ID"],
                version=env.get("META_GRAPH_VERSION") or "v23.0")
    conn = db.connect()
    try:
        db.migrate(conn)
        threads = None
        if env.get("THREADS_USER_ID"):
            threads = Threads(env["THREADS_USER_ID"], lambda: threads_token(conn),
                              version=env.get("THREADS_GRAPH_VERSION") or "v1.0")
        print(souhrn_text(recheck(conn, meta, threads, nanecisto=args.nanecisto), args.nanecisto))
    finally:
        conn.close()
    return 0
