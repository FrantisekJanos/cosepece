"""Příkaz reels-worker: worker na PC vyzvedává úlohy z reels_api.php a generuje k nim sady variant.

Smyčka: heartbeat → claim → generate() z části 1 (claude -p na předplatném + render) → nahrání platných videí →
result. Video na šířku 16:9 se nahraje před videem na výšku: server, který šířku ještě neumí (parametr orientation
ignoruje), ho tak přepíše videem na výšku a sada projde bez šířky. Chyba šířky variantu nevyřadí. Bez úlohy nebo při chybě sítě čeká 5 minut. Vždy jen jedna úloha a jedna instance (zámek root/worker.lock),
naplánovaná úloha při přihlášení a ruční spuštění se tak nepotkají.

Chyba prostředí (EnvError: vyčerpaný limit předplatného, odhlášení) úlohu nahlásí jako chybu a worker se pozastaví;
další úlohu vezme až po úspěšné sondě (krátký claude -p). Důvod pozastavení určí pause_reason() podle vzorů
PAUSE_PATTERNS (limit, login, mcp, jinak env). První odstup: když hláška uvádí čas obnovení limitu (epocha za
svislítkem, ISO čas s pásmem, „resets 3pm“ v místním čase PC), čeká do něj (pause_wait, 60 s až MAX_RESET_WAIT_S),
jinak PAUSE_STEPS[0]; po neúspěšné sondě další kroky PAUSE_STEPS. Bez nástrojů (claude, Chromium, ffmpeg/ffprobe,
konfigurace MCP) úlohy nebere vůbec. Výpadek sítě nebo 5xx při nahrávání se opakuje (RETRY_DELAYS).

Stav workeru: každý průchod smyčky pošle heartbeat se stavem {"state": "running"}, pozastavený worker
{"state": "paused", "reason", "detail" (text chyby bez cest k PC, nejvýš 200 znaků), "until" (konec odstupu, ISO
s pásmem)}, bez nástrojů {"state": "paused", "reason": "nastroje", "detail": seznam}. Po úspěšné sondě pošle running
hned, ještě před claim. Server stav ukládá do reel_state.worker_state.

Průběh: během úlohy běží vlákno Progress a posílá serveru `progress` hned po startu, při každé změně fáze
(model, kontrola, oprava, render, upload) a každých PROGRESS_S s; server tím prodlužuje vydání o 15 min.
409 na progress = úlohu zrušil uživatel nebo vydání propadlo a úloha odešla jinému vydání: generování skončí
na nejbližší kontrole (před během modelu nebo renderem, běžící claude -p doběhne), nic se nenahraje, fail se
nevolá a práce zůstane ve složce (příští vydání téže úlohy pokračuje ze state.json). 400 = starší server
progress nezná: worker ho přestane posílat a pracuje dál (vydání pak platí 60 min od claim).

Druh chyby ve fail: 0 platných variant = content (timeout, když vypršel poslední běh claude -p); když ale některá
platná varianta čeká jen na render (GenResult.unrendered), bez druhu: další vydání ji vyrenderuje. Úloha se scénářem
ze serveru (claim `scenar` ze SCENAR_DATA_FORMATS), které zbyly jen chyby dat (GenResult.data_only) = scenar_data:
server ji vrátí s jiným scénářem (bez scénáře ze serveru, tj. u staršího serveru, postaru content). 400, 413
a 422 při nahrávání nebo result (server odmítl data) = content; 5xx nebo výpadek sítě po opakováních a ostatní
4xx (403 Cloudflare, 404, 429) = infra (zpět do fronty za RETRY_INFRA_S), chyba prostředí = env (zpět do fronty,
pokus se vrací); ostatní výjimky bez druhu (server: dnešní chování). Po přijatém result se vlákno Progress hned
zastaví, ať tik po skončené úloze nedostane 409.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from . import xsync
from .api import ApiError, ReelsApi
from .claude import DEFAULT_MODEL, EnvError, _bin, parse_output
from .formats import SCENAR_DATA_FORMATS
from .generate import MIN_OK, Cancelled, generate

log = logging.getLogger("hlidac_reels.worker")

IDLE_S = 300
FAIL_PAUSE_S = 60  # pauza po nezdařené úloze, ať vadná úloha nespálí tři drahé běhy claude za sebou
ERROR_LIMIT = 500
TIMEOUT_S = 1200  # s na jeden běh claude -p
MAX_VIDEO_BYTES = 30 * 1024 * 1024  # limit reels_api.php i ingesteru bota
PAUSE_STEPS = (900, 3600, 10800)  # s: odstupy po chybě prostředí; poslední krok se opakuje
PROBE_TIMEOUT_S = 120
PROBE_PROMPT = "odpověz OK"
RETRY_DELAYS = (60, 300, 900)  # s: opakování nahrávání a result při výpadku sítě nebo 5xx
PROGRESS_S = 120  # s: opakování progress bez změny fáze (server po hlášení drží vydání 15 min)
RETRY_INFRA_S = 900  # s: odklad úlohy po chybě infra (síť, 5xx i po opakováních, 4xx mimo CONTENT_STATUSES)
# HTTP kódy, kterými server odmítá data úlohy (vadné tělo, velké video, neplatná sada): chyba content, konečná
CONTENT_STATUSES = frozenset({400, 413, 422})
MIN_RESET_WAIT_S = 60  # s: nejkratší čekání do obnovení limitu (čas těsně před chvílí nebo za pár sekund)
MAX_RESET_WAIT_S = 21600  # s: nejdelší čekání do obnovení limitu (6 h, pak stejně sonda)
STATE_DETAIL_LIMIT = 200  # znaků popisu stavu v heartbeat (server delší ořízne)

# Důvod pozastavení podle hlášky claude -p: první skupina, jejíž vzor se najde (bez ohledu na velikost písmen),
# jinak "env". Nové hlášky stačí doplnit sem. Čísla a „log in“ s hranicí slova (PID, epocha, „catalog index“),
# „usage“ bez „Usage Policy“ (odmítnutí požadavku není limit).
PAUSE_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("limit", (r"limit", r"usage(?! polic)", r"quota", r"rate.?limit", r"too many requests", r"\b429\b")),
    ("login", (r"\blog ?in", r"logged out", r"authenticat", r"\b401\b", r"credential", r"oauth")),
    ("mcp", (r"\bmcp\b",)),
)

# čas obnovení limitu v hlášce: epocha za svislítkem, ISO čas s pásmem, hodina („resets 3pm“, „resets at 9:30 am“)
_RESET_EPOCH_RE = re.compile(r"\|\s*(\d{9,11})(?!\d)")
_RESET_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})(?![\d:])")
_RESET_CLOCK_RE = re.compile(r"\bresets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.IGNORECASE)

_chromium_path: str | None = None  # nalezené Chromium Playwrightu (driver se pak už nespouští)


def _local_now() -> datetime:
    """Místní čas PC s časovým pásmem (čas obnovení limitu, until v heartbeat)."""
    return datetime.now().astimezone()


def pause_reason(text: str) -> str:
    """Důvod pozastavení po chybě prostředí: limit, login, mcp (PAUSE_PATTERNS), jinak env."""
    text = text or ""
    for reason, patterns in PAUSE_PATTERNS:
        if any(re.search(p, text, re.IGNORECASE) for p in patterns):
            return reason
    return "env"


def _clock_reset(m: re.Match, now: datetime) -> datetime | None:
    """„resets 3pm“ / „resets at 9:30 am“ / „resets 17:45“: nejbližší budoucí výskyt v časovém pásmu now."""
    hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if ampm:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if ampm == "pm" else 0)
    elif hour > 23:
        return None
    if minute > 59:
        return None
    at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return at if at > now else at + timedelta(days=1)


def reset_at(text: str, now: datetime) -> datetime | None:
    """Čas obnovení limitu z hlášky claude -p; None = hláška ho neuvádí, je nečitelný nebo v minulosti.

    Pořadí: epocha za svislítkem („Claude AI usage limit reached|1764000000“), ISO čas s pásmem, hodina
    („resets 3pm“, „resets at 9:30 am“) v časovém pásmu `now` (místní čas PC). Rozhoduje první nalezený tvar.
    """
    text = text or ""
    try:
        if m := _RESET_EPOCH_RE.search(text):
            at = datetime.fromtimestamp(int(m.group(1)), now.tzinfo)
        elif m := _RESET_ISO_RE.search(text):
            at = datetime.fromisoformat(m.group(0))
        elif m := _RESET_CLOCK_RE.search(text):
            at = _clock_reset(m, now)
        else:
            return None
        return at if at is not None and at > now else None
    except (ValueError, OverflowError, OSError, TypeError):  # nečitelné datum, mimo rozsah, naivní now proti pásmu
        return None


def pause_wait(text: str, now: datetime, step: int) -> int:
    """Odstup pozastaveného workeru v s: do obnovení limitu (60 s až MAX_RESET_WAIT_S), jinak krok PAUSE_STEPS."""
    at = reset_at(text, now)
    if at is not None:
        return max(MIN_RESET_WAIT_S, min(MAX_RESET_WAIT_S, math.ceil((at - now).total_seconds())))
    return PAUSE_STEPS[min(max(step, 0), len(PAUSE_STEPS) - 1)]


def _chromium_ok() -> bool:
    """Je nainstalované Chromium pro Playwright? Cestu zjistí driver Playwrightu, nalezenou si pamatuje."""
    global _chromium_path
    if _chromium_path and Path(_chromium_path).is_file():
        return True
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            path = p.chromium.executable_path
    except Exception:  # noqa: BLE001 — chybějící balík i nefunkční driver = Chromium není
        return False
    if path and Path(path).is_file():
        _chromium_path = path
        return True
    return False


def check_tools(mcp_config: Path) -> list[str]:
    """Co workeru chybí k vygenerování sady (prázdný seznam = vše je); bez nástrojů úlohy nebere."""
    missing = []
    # CLAUDE_BIN (stejně jako run_claude) má přednost; jinak claude na PATH
    exe = os.environ.get("CLAUDE_BIN", "").split()[:1] or ["claude"]
    if not (shutil.which(exe[0]) or Path(exe[0]).is_file()):
        missing.append("claude (Claude Code CLI na PATH)")
    if not _chromium_ok():
        missing.append("Chromium pro Playwright (playwright install chromium)")
    for name in ("ffmpeg", "ffprobe"):
        if not shutil.which(name):
            missing.append(name)
    if not Path(mcp_config).is_file():
        missing.append(f"konfigurace MCP {Path(mcp_config).name}")
    return missing


def probe(model: str) -> bool:
    """Sonda po chybě prostředí: jeden krátký claude -p bez nástrojů a MCP; True = model zase odpovídá."""
    argv = [*_bin(), "-p", "--model", model, "--output-format", "json", "--tools", "", "--strict-mcp-config"]
    try:
        # prázdná dočasná složka: žádný CLAUDE.md ani projektová nastavení
        with tempfile.TemporaryDirectory(prefix="reels-probe-") as cwd:
            proc = subprocess.run(argv, cwd=cwd, input=PROBE_PROMPT, capture_output=True, encoding="utf-8",
                                  errors="replace", timeout=PROBE_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("sonda: claude -p neproběhl: %s", e)
        return False
    is_error, result = parse_output(proc.stdout)
    if proc.returncode != 0 or is_error:
        log.warning("sonda: claude -p skončil s kódem %s: %s", proc.returncode, result or "bez výstupu")
        return False
    return True


def _retrying(call, what: str, sleep):
    """Zavolá call(); při výpadku sítě (OSError) nebo 5xx opakuje po RETRY_DELAYS, pak výjimku pustí dál.

    409 (claim vypršel) ani jiné 4xx se neopakují: další pokus by skončil stejně.
    """
    for delay in (*RETRY_DELAYS, None):
        try:
            return call()
        except ApiError as e:
            if delay is None or e.status < 500:
                raise
            err: Exception = e
        except OSError as e:
            if delay is None:
                raise
            err = e
        log.warning("%s selhalo (%s), zkusím znovu za %s s", what, err, delay)
        sleep(delay)


def export_c2pa_env(env: dict[str, str]) -> None:
    """Cesty k certifikátu a klíči C2PA ze souboru --env do prostředí procesu: render (provenance.label_video)
    je čte z os.environ. Proměnná nastavená v prostředí má přednost."""
    from ..provenance import ENV_CERT, ENV_KEY

    for name in (ENV_CERT, ENV_KEY):
        if env.get(name) and not os.environ.get(name):
            os.environ[name] = env[name]


def load_env(path: Path) -> dict[str, str]:
    """Jednoduchý soubor KEY=VALUE: komentáře #, prázdné řádky, volitelně export a uvozovky."""
    out: dict[str, str] = {}
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def clean_error(text: str, root: Path) -> str:
    """Text chyby pro server: bez cest k PC (kořen → <root>, domovská složka → ~), nejvýš ERROR_LIMIT znaků."""
    replacements: list[tuple[str, str]] = []
    for base, mark in ((Path(root), "<root>"), (Path.home(), "~")):
        variants = {str(base), str(base.resolve())}
        for v in list(variants):
            variants.add(v.replace("\\", "/"))
        replacements += [(v, mark) for v in variants if len(v) > 3]
    # nejdřív delší cesty (kořen bývá uvnitř domovské složky)
    for old, new in sorted(replacements, key=lambda p: len(p[0]), reverse=True):
        text = text.replace(old, new)
    return text.strip()[:ERROR_LIMIT] or "neznámá chyba"


class Progress:
    """Pomocné vlákno úlohy: posílá serveru progress (prodloužení vydání a fáze práce).

    Pošle hned po startu, potom každou změnu fáze ze set() v pořadí (fronta, žádná změna se neztratí ani nesloučí)
    a bez změny každých `interval` s znovu poslední fázi. 409 = úloha zrušena nebo vydání propadlo: nastaví
    `cancelled` a skončí. 400 = starší server akci nezná: `unsupported`, skončí, úloha běží dál bez průběhu.
    Jiná chyba (síť, 5xx) jen varování, další pokus po intervalu. Konec bloku with vlákno zastaví a počká na něj,
    stop() totéž dřív (po přijatém result).
    """

    def __init__(self, api, job_id: int, claim_token: str, interval: float = PROGRESS_S):
        self.api = api
        self.job_id = job_id
        self.claim_token = claim_token
        self.interval = interval
        self.cancelled = threading.Event()
        self.unsupported = False
        self._changes: deque[tuple[str, str | None]] = deque()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = False
        self._thread = threading.Thread(target=self._loop, name=f"reels-progress-{job_id}", daemon=True)

    def __enter__(self) -> Progress:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def stop(self) -> None:
        """Zastaví vlákno a počká, až dokončí rozeslaný progress; opakované volání nic nemění."""
        with self._lock:
            self._stop = True
        self._wake.set()
        self._thread.join()

    def set(self, stage: str, note: str | None = None) -> None:
        """Nová fáze práce: zařadí ji do fronty a vlákno hned probudí."""
        with self._lock:
            self._changes.append((stage, note))
        self._wake.set()

    def _loop(self) -> None:
        stage: str | None = None
        note: str | None = None
        while True:
            with self._lock:
                if self._stop:
                    return
            if not self._send(stage, note):
                return
            change = self._next()
            if change is False:
                return
            if change is not None:
                stage, note = change

    def _next(self) -> tuple[str, str | None] | bool | None:
        """Počká na změnu fáze nebo na interval: (fáze, poznámka), None = znovu poslední, False = konec."""
        deadline = time.monotonic() + self.interval
        while True:
            with self._lock:  # pravdu má fronta, událost jen probouzí (set() mezi wait a clear se neztratí)
                if self._stop:
                    return False
                if self._changes:
                    return self._changes.popleft()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._wake.wait(remaining)
            self._wake.clear()

    def _send(self, stage: str | None, note: str | None) -> bool:
        """Jeden progress; False = vlákno končí (409 zrušeno nebo propadlo, 400 starší server)."""
        try:
            self.api.progress(self.job_id, self.claim_token, stage, note)
        except ApiError as e:
            if e.status == 409:
                log.info("úloha %s: server progress odmítl (409): %s", self.job_id, e.snippet)
                self.cancelled.set()
                return False
            if e.status == 400:
                self.unsupported = True
                log.warning("úloha %s: server progress neumí (starší verze), pokračuji bez průběhu", self.job_id)
                return False
            log.warning("úloha %s: progress selhal: %s", self.job_id, e)
        except Exception as e:  # noqa: BLE001 — výpadek sítě ani jiná chyba průběhu úlohu nezastaví
            log.warning("úloha %s: progress selhal (%s: %s)", self.job_id, type(e).__name__, e)
        return True


def _report_fail(api, job_id: int, claim_token: str, error: str, root: Path, kind: str | None = None,
                 retry_after_s: int | None = None, reason: str | None = None) -> bool:
    """Nahlásí chybu úlohy s druhem (kind None = starý význam: server ji počítá jako content)."""
    error = clean_error(error, root)
    log.warning("úloha %s: chyba (%s) – %s", job_id, kind or "bez druhu", error)
    try:
        status = api.fail(job_id, claim_token, error, kind=kind, retry_after_s=retry_after_s, reason=reason)
        log.info("úloha %s: chyba nahlášena, stav %s", job_id, status)
    except ApiError as e:
        if e.status == 409:
            log.warning("úloha %s: už nepatří workeru (409), chyba se nehlásí", job_id)
        else:
            log.error("úloha %s: nahlášení chyby selhalo: %s", job_id, e)
    except OSError as e:
        log.error("úloha %s: nahlášení chyby selhalo (síť): %s", job_id, e)
    return False


def _upload_landscape(api, job_id: int, claim: str, v, sleep=time.sleep) -> None:
    """Nahraje video na šířku varianty, když je; chyba (mimo 409) jen varování, varianta jde dál na výšku."""
    video = getattr(v, "video_landscape", None)
    if not video:
        return
    size = Path(video).stat().st_size
    if size > MAX_VIDEO_BYTES:
        v.warnings = [*v.warnings, f"video na šířku má {size / 1024 / 1024:.1f} MB, limit je 30 MB"]
        log.warning("úloha %s: video na šířku %s je větší než 30 MB, vynechávám", job_id, v.n)
        return
    try:
        r = _retrying(lambda: api.upload_video(job_id, claim, v.n, video, orientation="landscape"),
                      f"úloha {job_id}: nahrání videa na šířku {v.n}", sleep)
    except (ApiError, OSError) as e:
        if isinstance(e, ApiError) and e.status == 409:
            raise
        v.warnings = [*v.warnings, f"nahrání videa na šířku selhalo: {e}"]
        log.warning("úloha %s: nahrání videa na šířku %s selhalo: %s", job_id, v.n, e)
        return
    if isinstance(r, dict) and r.get("orientation") == "landscape":
        log.info("úloha %s: video na šířku %s nahráno", job_id, v.n)
    else:  # starší server: soubor přepíše následující video na výšku
        log.warning("úloha %s: server video na šířku nepřijal (starší verze), varianta %s jen na výšku", job_id, v.n)


def _gone(job_id: int) -> bool:
    """Úloha už workeru nepatří (409 na progress): nic se nenahraje, fail se nevolá, práce zůstane ve složce."""
    log.warning("úloha %s: zrušena nebo propadla (409), práce zůstává ve složce", job_id)
    return False


def process(api, job: dict, *, root: Path, mcp_config: Path, model: str, generate=generate,
            sleep=time.sleep, now: Callable[[], datetime] = _local_now) -> bool:
    """Zpracuje jednu vydanou úlohu; True, když server sadu přijal.

    Po celou dobu běží vlákno Progress (fáze ze generate() přes on_stage, před nahráváním „upload“). Když server
    progress odmítne (409), generate() skončí na nejbližší kontrole (Cancelled) nebo doběhne; potom ani před
    žádným dalším nahráním se nic nenahraje, fail se nevolá a práce zůstane ve složce pro příští vydání.
    Chybu prostředí (EnvError) nahlásí jako env s důvodem pause_reason() a odkladem pause_wait() (úloha se vrátí
    do fronty po stejném odstupu, jaký čeká worker) a vyhodí dál: smyčka se podle ní pozastaví. `sleep` čeká mezi
    opakováními nahrávání, `now` dává místní čas pro čas obnovení limitu.
    """
    root = Path(root)
    try:
        job_id = int(job["job_id"])
        claim = str(job["claim_token"])
        if not claim:
            raise ValueError("prázdný claim_token")
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        # bez job_id a claim_token nejde chybu nahlásit, úloha po 60 min sama vyprší
        log.error("neplatná úloha od serveru (%s: %s), přeskakuji", type(e).__name__, e)
        return False
    workdir = root / str(job_id)
    # scénář úlohy s jedním PN ze serveru (F3); starší server pole neposílá = podle druhu PN
    scenar = job.get("scenar") if isinstance(job.get("scenar"), str) else None
    # vizuální styl šablony template_pn_v2 ze serveru (zaklad, podpis); starší server pole neposílá = zaklad
    styl = job.get("styl") if isinstance(job.get("styl"), str) else None
    log.info("úloha %s: tisk %s%s (%s), generuji", job_id, job.get("ct"),
             f", PN {job['focus_pn']}" if job.get("focus_pn") else "", job.get("source"))
    uploading = False  # výpadek sítě při nahrávání (i po opakováních) = infra, jinde chyba bez druhu
    with Progress(api, job_id, claim, interval=PROGRESS_S) as prog:
        gone = prog.cancelled.is_set
        try:
            res = generate(ct=int(job["ct"]), card_v2=job["card_v2"],
                           reason_keys=list(job.get("reason_keys") or []),
                           has_amendments=bool(job.get("has_amendments")), out=workdir, mcp_config=Path(mcp_config),
                           model=model, hint=job.get("format_hint"), render=True, timeout_s=TIMEOUT_S,
                           published=list(job.get("published") or []),
                           # video k vybraným PN (/pn); starší server pole neposílá = celý tisk
                           focus_pn=[int(n) for n in job.get("focus_pn") or []] or None,
                           focus_info=list(job.get("focus_pn_info") or []),
                           # úloha autopilota: jen 2 varianty (v2 + v3 pn), u jednoho PN jediná varianta pribeh
                           # nebo stopa; starší server pole neposílá
                           autopilot=job.get("autopilot") is True,
                           on_stage=prog.set, should_stop=gone, scenar=scenar, styl=styl)
            if gone():
                return _gone(job_id)
            good = []
            for v in res.variants:
                if not (v.ok and v.video):
                    continue
                size = Path(v.video).stat().st_size
                if size > MAX_VIDEO_BYTES:
                    # server by video odmítl (413) a celá sada by padla: varianta vypadne jako nepovedená
                    v.errors = [*v.errors, f"video má {size / 1024 / 1024:.1f} MB, limit je 30 MB"]
                    log.warning("úloha %s: video %s je větší než 30 MB, vynechávám", job_id, v.n)
                    continue
                good.append(v)
            if not res.ok or len(good) < MIN_OK:
                detail = "; ".join(f"{v.n}: {', '.join(v.errors) or 'bez videa'}" for v in res.variants
                                   if v not in good)
                if res.unrendered:
                    # platná varianta čeká jen na render (selhal Chromium nebo ffmpeg): bez druhu = další pokus,
                    # který ji vyrenderuje bez běhu modelu; content by úlohu hned uzavřel
                    kind = None
                elif getattr(res, "data_only", False) is True and scenar in SCENAR_DATA_FORMATS:
                    # scénáři ze serveru chybí data (chyby „data:“): server úlohu vrátí s dalším scénářem, pokus
                    # nespotřebuje; bez scénáře ze serveru (starší server) postaru, neznámý druh by nepřijal
                    kind = "scenar_data"
                else:  # obojí konečné: vypršel poslední běh claude -p = timeout, jinak obsah
                    kind = "timeout" if res.runs and res.runs[-1].get("timed_out") else "content"
                return _report_fail(api, job_id, claim,
                                    f"málo platných variant ({len(good)}/{len(res.variants)}): {detail}", root,
                                    kind=kind)
            variants = []
            for v in good:
                card = json.loads((workdir / f"variant-{v.n}" / "card.json").read_text(encoding="utf-8"))
                variants.append({"n": v.n, "template": v.template,
                                 # template_v2 formát nemá (inbox jiný než null odmítne), template_v3 ho nese,
                                 # template_pn_v1 má formát pribeh, template_pn_v2 formát stopa (F3 a F4 další
                                 # z formats.PN_V2_FORMATS; server i inbox jiný formát u této šablony odmítnou)
                                 "format": v.format if v.template != "template_v2" else None,
                                 "caption": v.caption, "card": card})
            prog.set("upload")
            uploading = True
            for v in good:
                for w in v.warnings:
                    log.warning("úloha %s: varianta %s: %s", job_id, v.n, w)
                if gone():
                    return _gone(job_id)
                _upload_landscape(api, job_id, claim, v, sleep)
                if gone():
                    return _gone(job_id)
                _retrying(lambda: api.upload_video(job_id, claim, v.n, v.video),
                          f"úloha {job_id}: nahrání videa {v.n}", sleep)
                log.info("úloha %s: video %s nahráno", job_id, v.n)
            # nevzniklé varianty: bot je ohlásí u sady, server je uloží jako poznámku úlohy
            skipped = [{"n": v.n, "format": v.format,
                        "errors": [clean_error(e, root) for e in v.errors] or ["bez videa"]}
                       for v in res.variants if v not in good]
            if gone():
                return _gone(job_id)
            _retrying(lambda: api.result(job_id, claim, variants, skipped), f"úloha {job_id}: odeslání sady",
                      sleep)
            # sada přijata, úloha je done: další progress by dostal 409 (zavádějící „odmítl“ v logu)
            prog.stop()
        except Cancelled:
            return _gone(job_id)
        except EnvError as e:
            if not gone():
                # důvod a odklad z hlášky bez cest k PC (cesta nesmí důvod ani čas ovlivnit)
                text = clean_error(e.reason, root)
                _report_fail(api, job_id, claim, f"prostředí: {e.reason}", root, kind="env",
                             reason=pause_reason(text), retry_after_s=pause_wait(text, now(), 0))
            raise
        except ApiError as e:
            if e.status == 409:
                # úloha mezitím vypršela a vrátila se do fronty: server ji už vydal znovu, fail by nic nezměnil
                log.warning("úloha %s: už nepatří workeru (409), končím bez hlášení", job_id)
                return False
            if gone():
                return _gone(job_id)
            # server odmítl data (CONTENT_STATUSES) = content; 5xx i po opakováních (RETRY_DELAYS) a ostatní 4xx
            # (403 kontrola prohlížeče Cloudflare, 404, 429 omezení pokusů) jsou přechodné = infra
            kind = "content" if e.status in CONTENT_STATUSES else "infra" if e.status >= 400 else None
            return _report_fail(api, job_id, claim, f"API {e}", root, kind=kind,
                                retry_after_s=RETRY_INFRA_S if kind == "infra" else None)
        except Exception as e:  # noqa: BLE001 — každá chyba úlohy se hlásí serveru, worker běží dál
            if gone():
                return _gone(job_id)
            infra = uploading and isinstance(e, OSError)  # URLError i timeout jsou OSError
            return _report_fail(api, job_id, claim, f"{type(e).__name__}: {e}", root,
                                kind="infra" if infra else None, retry_after_s=RETRY_INFRA_S if infra else None)
    log.info("úloha %s: sada %s variant odeslána", job_id, len(variants))
    return True


def run(api, *, root: Path, mcp_config: Path, model: str, sleep=time.sleep, once: bool = False,
        probe=None, now: Callable[[], datetime] = _local_now) -> None:
    """Smyčka workeru; once=True = jeden průchod (i s čekáním, když nic není).

    Každý průchod pošle heartbeat se stavem workeru (running, paused s důvodem). Bez nástrojů (check_tools)
    úlohy nebere. Po chybě prostředí je pozastavený: před dalším claim počká odstup a pustí sondu. První odstup
    je do času obnovení limitu z hlášky (pause_wait), jinak PAUSE_STEPS[0]; neúspěšná sonda = další krok
    PAUSE_STEPS (čas z hlášky už prošel), úspěch = heartbeat running, odstup se nuluje a worker bere úlohy.
    `probe` a `now` (místní čas s pásmem) jde podvrhnout v testech (výchozí = skutečná sonda a hodiny PC).
    """
    probe = probe or globals()["probe"]
    pause: int | None = None  # index do PAUSE_STEPS, None = worker není pozastavený
    paused: dict = {}  # důvod a popis posledního pozastavení po chybě prostředí
    wait = PAUSE_STEPS[0]  # s: nejbližší odstup pozastaveného workeru
    while True:
        try:
            missing = check_tools(mcp_config)
            if missing:
                state = {"state": "paused", "reason": "nastroje", "detail": ", ".join(missing)[:STATE_DETAIL_LIMIT]}
            elif pause is not None:
                until = now() + timedelta(seconds=wait)
                state = {"state": "paused", **paused, "until": until.isoformat(timespec="seconds")}
            else:
                state = {"state": "running"}
            api.heartbeat(state)
            if missing:
                log.error("chybí nástroje, úlohy neberu: %s", ", ".join(missing))
                sleep(IDLE_S)
            elif pause is not None and not _resume(wait, model, sleep, probe):
                pause = min(pause + 1, len(PAUSE_STEPS) - 1)
                wait = PAUSE_STEPS[pause]
            else:
                if pause is not None:
                    log.info("sonda prošla, pozastavení končí")
                    pause = None
                    api.heartbeat({"state": "running"})  # bot obnovení ohlásí hned, ne až po celé úloze
                job = api.claim()
                if job is None:
                    log.debug("žádná úloha")
                    sleep(IDLE_S)
                elif not process(api, job, root=root, mcp_config=mcp_config, model=model, generate=generate,
                                 sleep=sleep, now=now):
                    sleep(FAIL_PAUSE_S)
        except EnvError as e:
            text = clean_error(e.reason, root)  # bez cest k PC: jde na server a cesta nesmí určit důvod
            pause = 0
            wait = pause_wait(text, now(), 0)
            paused = {"reason": pause_reason(text), "detail": text[:STATE_DETAIL_LIMIT]}
            log.error("chyba prostředí (%s: %s), pozastavuji, sonda za %s s", paused["reason"], text, wait)
        except (ApiError, OSError) as e:  # URLError a timeout jsou OSError
            log.error("API nedostupné: %s", e)
            sleep(IDLE_S)
        except Exception as e:  # noqa: BLE001 — jedna vadná iterace nesmí ukončit worker do příštího přihlášení
            log.exception("neočekávaná chyba ve smyčce: %s: %s", type(e).__name__, e)
            sleep(IDLE_S)
        if once:
            return


def _resume(wait: int, model: str, sleep, probe) -> bool:
    """Pozastavený worker: počká odstup `wait` s a pustí sondu; True = může zase brát úlohy."""
    log.info("pozastaveno po chybě prostředí, čekám %s s, pak sonda", wait)
    sleep(wait)
    ok = probe(model)
    if not ok:
        log.warning("sonda neprošla, pozastavení pokračuje")
    return ok


def acquire_lock(root: Path):
    """Výhradní zámek root/worker.lock; vrací otevřený soubor (držet po celý běh), nebo None, když je obsazený."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    fh = open(root / "worker.lock", "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def release_lock(fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    finally:
        fh.close()


def _setup_logging(root: Path) -> list[logging.Handler]:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr),
                                       logging.FileHandler(root / "worker.log", encoding="utf-8")]
    for h in handlers:
        h.setFormatter(fmt)
        log.addHandler(h)
    log.setLevel(logging.INFO)
    return handlers


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Worker generátoru Reels: úlohy z reels_api.php, sady přes claude -p.")
    ap.add_argument("--env", type=Path, required=True,
                    help="soubor s REELS_API_URL, REELS_WORKER_TOKEN, volitelně REELS_MODEL (mimo repo)")
    ap.add_argument("--root", type=Path, required=True, help="pracovní složka (úlohy, worker.lock, worker.log)")
    ap.add_argument("--mcp-config", type=Path, required=True, help="JSON s MCP serverem cosepece (mimo repo)")
    ap.add_argument("--once", action="store_true", help="jeden průchod bez čekání (zkouška)")
    args = ap.parse_args(argv)

    try:
        env = load_env(args.env)
    except OSError as e:
        print(f"nejde načíst --env: {e}", file=sys.stderr)
        return 1
    url, token = env.get("REELS_API_URL", ""), env.get("REELS_WORKER_TOKEN", "")
    if not url or not token:
        print("v --env chybí REELS_API_URL nebo REELS_WORKER_TOKEN", file=sys.stderr)
        return 1
    export_c2pa_env(env)
    if not args.mcp_config.is_file():
        print(f"chybí konfigurace MCP: {args.mcp_config}", file=sys.stderr)
        return 1

    lock = acquire_lock(args.root)
    if lock is None:  # druhá instance nesmí ani sestavit klienta API, natož vyzvednout úlohu
        print("worker už běží")
        return 0
    try:
        api = ReelsApi(url, token)
    except ValueError as e:
        release_lock(lock)
        print(f"chybné REELS_API_URL: {e}", file=sys.stderr)
        return 1
    handlers = _setup_logging(args.root)
    # videa pro X do složky Pro X: vlastní vlákno vedle generování (xsync.py), při --once ne
    xs = None if args.once else xsync.XSync(api, root=args.root, x_dir=xsync.default_dir(env))
    try:
        model = env.get("REELS_MODEL") or DEFAULT_MODEL
        log.info("worker start: API %s, model %s", getattr(api, "host", "?"), model)
        if xs is not None:
            xs.start()
        run(api, root=args.root, mcp_config=args.mcp_config, model=model,
            sleep=(lambda _s: None) if args.once else time.sleep, once=args.once)
        return 0
    except KeyboardInterrupt:
        log.info("worker ukončen")
        return 0
    finally:
        if xs is not None:
            xs.stop()
        for h in handlers:
            log.removeHandler(h)
            h.close()
        release_lock(lock)


if __name__ == "__main__":
    sys.exit(main())
