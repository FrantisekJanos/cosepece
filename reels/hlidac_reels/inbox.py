"""Převzetí sady variant z mezisložky (zapisuje PHP API) do fronty reel_queue.

Varianta může mít i video na šířku 16:9 (variant-<n>-sirka.mp4, v manifestu "landscape": true), které dostane
Threads. Vadná šířka variantu nevyřadí: položka vznikne jen s videem na výšku a důvod je v IngestResult.warnings.

Autopilot: když úloha v reel_jobs má autopilot a přepínač je při převzetí zapnutý, položky sady vzniknou rovnou
schválené (approved, autopilot) a bot je zveřejní bez Schválit. Jinak jde sada ke schválení jako každá jiná.
Autopilot platí jen pro druh dokumentu „bezny“; jiný nebo neurčený druh jde vždy ke schválení. První video každého
nového formátu (FIRST_MANUAL_FORMATS) jde ke schválení, dokud žádné video toho formátu nevyšlo (rozhodnutí majitele 6).
Stejně první video nového stylu šablony template_pn_v2 (FIRST_MANUAL_STYLES, styl podpis).
Styl videa (reel_jobs.styl z claimu) se ukládá k položkám šablony template_pn_v2 do reel_queue.styl.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import attribution, media, queue
from .enqueue import CAPTION_LIMIT
from .generator.formats import (DEFAULT_STYLE, FORMATS, PN_V2_FORMATS, PN_V2_STYLES, PN_V2_TEMPLATE, PRIBEH,
                                PRIBEH_TEMPLATE, STOPA)

log = logging.getLogger(__name__)

MAX_VIDEO_BYTES = 30 * 1024 * 1024
MIN_VALID = 1  # sada s jedinou platnou variantou se převezme (stejně jako MIN_OK workeru)
_SOURCES = ("manual", "auto_pick", "fresh")
_TEMPLATES = ("template_v2", "template_v3", PRIBEH_TEMPLATE, PN_V2_TEMPLATE)
_ERROR_LIMIT = 500
AUTOPILOT_KINDS = ("bezny",)  # druhy dokumentu, které smí autopilot zveřejnit bez člověka
# nové formáty šablony template_pn_v2: první video každého jde ke schválení i s autopilotem (rozhodnutí 6,
# reels-iterace-2026-12/04-rozhodnuti-majitele.md); „první“ = v reel_queue zatím žádné zveřejněné video formátu
FIRST_MANUAL_FORMATS = ("stopa", "predpo", "priklad", "prehled")
# nové vizuální styly šablony template_pn_v2 (majitel 2026-12-11): první video stylu jde ke schválení i s autopilotem,
# dokud žádné video toho stylu nevyšlo
FIRST_MANUAL_STYLES = ("podpis",)


@dataclass
class IngestResult:
    job_id: int
    reel_ids: list[int] = field(default_factory=list)
    rejected: dict[int, list[str]] = field(default_factory=dict)  # varianta -> chyby
    ok: bool = False
    warnings: dict[int, list[str]] = field(default_factory=dict)  # varianta -> proč nemá video na šířku
    autopilot: bool = False  # položky vznikly schválené (úloha s autopilotem a přepínač zapnutý)
    skipped: list[dict] = field(default_factory=list)  # z manifestu: nevzniklé varianty [{n, format, errors}]
    # sada autopilota, kterou kontrola atribuce nepustila (varianta -> chyby): jde ke schválení, bot to ohlásí
    attribution: dict[int, list[str]] = field(default_factory=dict)
    # sada autopilota šla ke schválení kvůli druhu dokumentu (kind_hold = ten druh, None = neurčen)
    kind_held: bool = False
    kind_hold: str | None = None
    # sada autopilota šla ke schválení kvůli prvnímu videu nového formátu (ten formát; rozhodnutí 6)
    first_format_hold: str | None = None
    # sada autopilota šla ke schválení kvůli prvnímu videu nového stylu šablony v2 (ten styl)
    first_style_hold: str | None = None
    formats: list[str] = field(default_factory=list)  # formáty založených položek v pořadí variant


# reel_state card:<reel_id> = JSON karty varianty (z manifestu); brána před zveřejněním
# (Bot._publish) podle ní hlídá i „a N dalších“ a citace projevů, nejen popisek
CARD_KEY = "card:"


class _BadManifest(Exception):
    pass


def _parse_manifest(path: Path) -> dict:
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
        job_id, ct, source = m["job_id"], m.get("ct"), m["source"]
        if isinstance(job_id, bool) or not isinstance(job_id, int):
            raise ValueError("job_id")
        if source not in _SOURCES:
            raise ValueError(f"source {source!r}")
        if ct is not None and (isinstance(ct, bool) or not isinstance(ct, int)):
            raise ValueError("ct")
        variants = m["variants"]
        if not isinstance(variants, list) or not variants:
            raise ValueError("variants")
        seen = set()
        for v in variants:
            n = v["n"]
            if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 3 or n in seen:
                raise ValueError(f"n {n!r}")
            seen.add(n)
            if v["template"] not in _TEMPLATES or not isinstance(v["caption"], str):
                raise ValueError("template/caption")
            if v.get("format") is not None and not isinstance(v["format"], str):
                raise ValueError("format")
            if not isinstance(v.get("landscape", False), bool):
                raise ValueError("landscape")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise _BadManifest(f"neplatný manifest: {type(e).__name__}: {e}") from e
    return m


def _job_status(conn, job_id: int) -> str | None:
    with conn.cursor() as cur:
        cur.execute("SELECT status FROM reel_jobs WHERE id=%s", (job_id,))
        r = cur.fetchone()
    conn.commit()
    return r[0] if r else None


def _job_autopilot(conn, job_id: int) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT autopilot FROM reel_jobs WHERE id=%s", (job_id,))
        r = cur.fetchone()
    conn.commit()
    return bool(r and r[0])


def _job_meta(conn, job_id: int) -> tuple[str | None, str | None, str | None]:
    """(druh dokumentu, důvod scénáře, styl) úlohy; None, když úloha chybí nebo hodnota není uložena (druh u úlohy
    převzaté před F1, důvod scénáře u úlohy bez scénáře nebo převzaté před F3, styl mimo šablonu v2 nebo před styly)."""
    with conn.cursor() as cur:
        cur.execute("SELECT druh_dokumentu, scenar_duvod, styl FROM reel_jobs WHERE id=%s", (job_id,))
        r = cur.fetchone()
    conn.commit()
    if not r:
        return None, None, None
    return r[0] or None, r[1] or None, r[2] or None


def _video_style(v: dict, job_style: str | None) -> str | None:
    """Styl videa varianty: jen u šablony template_pn_v2; styl úlohy, bez něj (úloha před styly) zaklad."""
    if v["template"] != PN_V2_TEMPLATE:
        return None
    return job_style if job_style in PN_V2_STYLES else DEFAULT_STYLE


def _style_published(conn, style: str) -> bool:
    """Vyšlo už aspoň jedno video stylu style (stav published)? Zamítnuté ani nezveřejněné se nepočítá."""
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM reel_queue WHERE styl = %s AND status = 'published' LIMIT 1", (style,))
        r = cur.fetchone()
    conn.commit()
    return r is not None


def _format_published(conn, fmt: str) -> bool:
    """Vyšlo už aspoň jedno video formátu fmt (stav published)? Zamítnuté ani nezveřejněné se nepočítá."""
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM reel_queue WHERE format = %s AND status = 'published' LIMIT 1", (fmt,))
        r = cur.fetchone()
    conn.commit()
    return r is not None


def _skipped(m: dict) -> list[dict]:
    """Nevzniklé varianty z manifestu; jen informace, vadný tvar se zahodí (sadu nevyřadí)."""
    raw = m.get("skipped")
    if not isinstance(raw, list):
        return []
    return [s for s in raw if isinstance(s, dict) and isinstance(s.get("n"), int)
            and not isinstance(s.get("n"), bool)]


def _fail_job(conn, job_id: int, error: str) -> None:
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='failed', error=%s, finished_at=now() "
                    "WHERE id=%s AND status IN ('queued','claimed','done')", (error[:_ERROR_LIMIT], job_id))
    conn.commit()


def _copy_video(src: Path, digest: str, media_dir: Path) -> tuple[Path, bool]:
    """Zkopíruje do <media>/videos/<sha>.mp4 (tmp + os.replace); vrací cestu a zda soubor vznikl nově."""
    target_dir = media_dir / "videos"
    target = target_dir / f"{digest}.mp4"
    target_dir.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return target, False
    tmp = target.with_suffix(".tmp")
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, target)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return target, True


def _sha_taken(conn, digest: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM reel_queue WHERE video_sha256=%s", (digest,))
        r = cur.fetchone()
    conn.commit()
    return r is not None


def _check_variant(conn, folder: Path, v: dict, seen_sha: set[str],
                   kind: str | None = None) -> tuple[list[str], str | None]:
    """Chyby varianty z manifestu a otisk videa. kind = druh dokumentu úlohy (reel_jobs.druh_dokumentu): úloha
    druhu stopa přijme jen template_pn_v2 ve formátu stopa (jako ReelsApi::validVariants); starší worker by ke stopě
    vyrobil příběh PN (template_pn_v1/pribeh) s rámováním případu #168."""
    errs: list[str] = []
    src = folder / f"variant-{v['n']}.mp4"
    caption = v["caption"].strip()
    fmt = v.get("format")
    if v["template"] == "template_v3":
        if fmt not in FORMATS:
            errs.append(f"formát {fmt!r} není z {', '.join(FORMATS)}")
    elif v["template"] == PRIBEH_TEMPLATE:
        if fmt != PRIBEH:
            errs.append(f"šablona {PRIBEH_TEMPLATE} potřebuje formát {PRIBEH}, ne {fmt!r}")
    elif v["template"] == PN_V2_TEMPLATE:  # kotva a panel (F2 stopa, F3 a F4 další formáty), jako ReelsApi
        if fmt not in PN_V2_FORMATS:
            errs.append(f"šablona {PN_V2_TEMPLATE} potřebuje formát z {', '.join(PN_V2_FORMATS)}, ne {fmt!r}")
    elif fmt is not None:
        errs.append("template_v2 nesmí mít formát")
    if kind == STOPA and (v["template"] != PN_V2_TEMPLATE or fmt != STOPA):
        return [f"úloha k legislativní stopě potřebuje šablonu {PN_V2_TEMPLATE} s formátem {STOPA}, "
                f"ne {v['template']}/{fmt or 'bez formátu'}"], None
    if not caption:
        errs.append("popisek je prázdný")
    elif len(caption) > CAPTION_LIMIT:
        errs.append(f"popisek má {len(caption)} znaků, limit je {CAPTION_LIMIT}")
    if not src.is_file():
        errs.append("soubor videa chybí")
    else:
        size = src.stat().st_size
        if size > MAX_VIDEO_BYTES:
            errs.append(f"video má {size / 1024 / 1024:.1f} MB, limit je 30 MB")
        try:
            errs += media.validate(media.probe(src))
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            errs.append(f"kontrola videa selhala: {e}")
    if errs:
        return errs, None
    digest = media.sha256(src)
    if digest in seen_sha or _sha_taken(conn, digest):
        return ["toto video už ve frontě je"], None
    return [], digest


def _check_landscape(conn, folder: Path, v: dict, seen_sha: set[str]) -> tuple[list[str], str | None]:
    """Video na šířku varianty: (varování, otisk). Bez šířky v manifestu ([], None)."""
    if not v.get("landscape"):
        return [], None
    src = folder / f"variant-{v['n']}-sirka.mp4"
    if not src.is_file():
        return ["soubor videa na šířku chybí"], None
    errs: list[str] = []
    size = src.stat().st_size
    if size > MAX_VIDEO_BYTES:
        errs.append(f"video na šířku má {size / 1024 / 1024:.1f} MB, limit je 30 MB")
    try:
        errs += media.validate(media.probe(src), orientation="landscape")
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        errs.append(f"kontrola videa na šířku selhala: {e}")
    if errs:
        return errs, None
    digest = media.sha256(src)
    if digest in seen_sha or queue.sha_in_use(conn, digest):
        return ["toto video na šířku už ve frontě je"], None
    return [], digest


def _ingest_one(conn, folder: Path, media_dir: Path, m: dict, autopilot: bool) -> IngestResult:
    """autopilot = úloha má autopilota a přepínač je zapnutý: položky vzniknou rovnou schválené."""
    job_id = m["job_id"]
    res = IngestResult(job_id, skipped=_skipped(m))
    good: list[tuple[dict, str, str | None]] = []
    seen_sha: set[str] = set()
    kind, scenario_reason, job_style = _job_meta(conn, job_id)
    for v in sorted(m["variants"], key=lambda x: x["n"]):
        errs, digest = _check_variant(conn, folder, v, seen_sha, kind)
        if errs:
            res.rejected[v["n"]] = errs
            continue
        seen_sha.add(digest)
        warns, land = _check_landscape(conn, folder, v, seen_sha)
        if warns:
            res.warnings[v["n"]] = warns
            log.warning("sada %s, varianta %s: video na šířku vynecháno: %s", job_id, v["n"], "; ".join(warns))
        if land:
            seen_sha.add(land)
        good.append((v, digest, land))

    if autopilot and kind not in AUTOPILOT_KINDS:
        # autopilot jen pro běžný PN: stopa, oprava, nejasný ani neurčený druh se nezveřejní bez člověka
        log.warning("sada %s: druh dokumentu %s, ke schválení", job_id, kind)
        autopilot = False
        res.kind_held = True
        res.kind_hold = kind
    if autopilot:
        # první video nového formátu ke schválení (rozhodnutí 6); drží se, dokud žádné video formátu nevyšlo
        held = next((v["format"] for v, _, _ in good
                     if v.get("format") in FIRST_MANUAL_FORMATS and not _format_published(conn, v["format"])), None)
        if held:
            log.warning("sada %s: první video formátu %s, ke schválení", job_id, held)
            autopilot = False
            res.first_format_hold = held
    if autopilot:
        # první video nového stylu šablony v2 ke schválení (jako nový formát); drží se, dokud žádné nevyšlo
        held = next((s for v, _, _ in good if (s := _video_style(v, job_style)) in FIRST_MANUAL_STYLES
                     and not _style_published(conn, s)), None)
        if held:
            log.warning("sada %s: první video stylu %s, ke schválení", job_id, held)
            autopilot = False
            res.first_style_hold = held
    if autopilot and good:
        # brána atribuce (docs/reels-citace-bezpecne.md, U3): sada s nálezem se nezveřejní bez člověka
        for v, _, _ in good:
            errs = attribution.public_text_errors(v.get("card"), v["caption"], m.get("ct"))
            if errs:
                res.attribution[v["n"]] = errs
        if res.attribution:
            log.warning("sada %s: kontrola atribuce, ke schválení: %s", job_id, res.attribution)
            autopilot = False
    created: list[Path] = []
    if len(good) >= MIN_VALID:
        try:
            rows = []
            for v, digest, land in good:
                target, new = _copy_video(folder / f"variant-{v['n']}.mp4", digest, media_dir)
                if new:
                    created.append(target)
                land_target = None
                if land:
                    land_target, new = _copy_video(folder / f"variant-{v['n']}-sirka.mp4", land, media_dir)
                    if new:
                        created.append(land_target)
                rows.append((v, target, digest, land_target, land))
            try:
                for v, target, digest, land_target, land in rows:
                    fmt = v["format"] if v["template"] != "template_v2" else "v2"
                    res.formats.append(fmt)
                    res.reel_ids.append(queue.add(
                        conn, video_path=str(target), video_sha256=digest, caption=v["caption"].strip(),
                        ct=m.get("ct"), format=fmt, source=m["source"], set_id=job_id,
                        variant=v["n"], template=v["template"],
                        video_landscape_path=str(land_target) if land_target else None,
                        video_landscape_sha256=land, autopilot=autopilot, druh_dokumentu=kind,
                        scenar_duvod=scenario_reason, styl=_video_style(v, job_style), commit=False))
                if autopilot:
                    # bez Schválit: rovnou schváleno, sent_at = převzetí (sada nikam ke schválení nejde)
                    with conn.cursor() as cur:
                        cur.execute("UPDATE reel_queue SET status='approved', decided_at=now(), sent_at=now() "
                                    "WHERE id = ANY(%s)", (res.reel_ids,))
                conn.commit()  # celá sada v jedné transakci
            except BaseException:
                conn.rollback()
                raise
            res.ok = True
            res.autopilot = autopilot
            # karta každé varianty (i té ke schválení): brána před zveřejněním podle ní hlídá „a N dalších“
            for (v, *_), rid in zip(rows, res.reel_ids):
                if isinstance(v.get("card"), dict):
                    queue.set_state(conn, f"{CARD_KEY}{rid}", json.dumps(v["card"], ensure_ascii=False))
        except Exception as e:  # noqa: BLE001 - sada se nesmí uložit napůl
            log.exception("převzetí sady %s selhalo", job_id)
            res.reel_ids.clear()
            res.formats.clear()
            res.rejected.setdefault(0, []).append(f"zápis sady selhal: {e}")
    if not res.ok:
        for t in created:  # po rollbacku nezůstanou osiřelé soubory
            t.unlink(missing_ok=True)
        reasons = "; ".join(f"varianta {n}: {', '.join(e)}" for n, e in sorted(res.rejected.items()))
        _fail_job(conn, job_id, f"žádná platná varianta. {reasons}")
    return res


def ingest_all(conn, inbox_dir: Path, media_dir: Path, autopilot_on: bool = False) -> list[IngestResult]:
    """Převezme hotové sady (složky s manifest.json a úlohou ve stavu done).

    autopilot_on = stav přepínače v okamžiku převzetí; bez něj jde každá sada ke schválení.
    """
    inbox_dir, media_dir = Path(inbox_dir), Path(media_dir)
    results: list[IngestResult] = []
    if not inbox_dir.is_dir():
        return results
    for folder in sorted(p for p in inbox_dir.iterdir() if p.is_dir()):
        manifest = folder / "manifest.json"
        if not manifest.is_file():
            continue  # napůl zapsaná sada: čeká se na manifest
        try:
            m = _parse_manifest(manifest)
        except _BadManifest as e:
            log.warning("%s: %s", folder.name, e)
            if folder.name.isdigit():
                _fail_job(conn, int(folder.name), str(e))
                results.append(IngestResult(int(folder.name)))
            shutil.rmtree(folder, ignore_errors=True)
            continue
        job_id = m["job_id"]
        if str(job_id) != folder.name:
            log.warning("%s: job_id %s neodpovídá složce", folder.name, job_id)
            if folder.name.isdigit():
                _fail_job(conn, int(folder.name), f"neplatný manifest: job_id {job_id} neodpovídá složce")
                results.append(IngestResult(int(folder.name)))
            shutil.rmtree(folder, ignore_errors=True)
            continue
        status = _job_status(conn, job_id)
        if status in ("queued", "claimed"):
            continue  # PHP možná ztratil nárok; další claim složku přepíše
        if status != "done":
            log.info("%s: úloha %s je %s, složka se maže", folder.name, job_id, status)
            shutil.rmtree(folder, ignore_errors=True)
            continue
        if queue.set_items(conn, job_id):
            # sada už je ve frontě (pád mezi commitem a smazáním složky): jen úklid, jinak by duplicity
            # shodily hotovou úlohu na failed a bot by hlásil falešnou chybu
            log.info("%s: sada %s už je převzatá, složka se maže", folder.name, job_id)
            shutil.rmtree(folder, ignore_errors=True)
            continue
        autopilot = autopilot_on and _job_autopilot(conn, job_id)
        results.append(_ingest_one(conn, folder, media_dir, m, autopilot))
        shutil.rmtree(folder, ignore_errors=True)
    return results
