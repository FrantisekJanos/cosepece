"""CLI reels-oznaceni-ai: doplnění označení AI k už zveřejněným Reels (audit F3, F4; AI Act čl. 50 odst. 4).

Co API sítí dovolí (ověřeno v dokumentaci Graph API, 30. 11. 2026):
- Facebook: popis zveřejněného Reelu stránky jde přepsat (POST /{video-id}, pole description, token stránky).
- Instagram: popisek zveřejněného příspěvku API měnit neumí (POST /{ig-media-id} bere jen comment_enabled).
  Zbývá komentář pod příspěvkem (POST /{ig-media-id}/comments, oprávnění instagram_manage_comments).
- Threads: úpravu zveřejněného příspěvku API nemá. Zbývá odpověď pod příspěvkem (kontejner s reply_to_id
  a threads_publish, oprávnění threads_manage_replies).

Výchozí běh nic nemění: vypíše, co by se u každé zveřejněné položky změnilo. `--fetch` k tomu načte dnešní
popis z FB (jen čtení). Zápis jen u vyjmenovaných položek (`--ids 12,15`), hromadně nikdy:
`--apply-fb` přepíše popis na FB, `--apply-ig` přidá komentář AI_MARK pod Reel na IG, `--apply-threads`
odpověď AI_MARK pod příspěvek na Threads. Komentář ani odpověď se nepřidají podruhé: záznam v reel_state
(klíč ai_oznaceni:<síť>:<id položky>) a před odesláním kontrola, že stejný text pod příspěvkem ještě není.
Mezi položkami pauza `--pause` s; chyba limitu sítě běh zastaví (návratový kód 3). Tokeny se nevypisují.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable

from . import caption as cap
from .queue import Reel

AI_MARK = "🤖 Shrnutí AI z dat Sněmovny, může se mýlit."
STATE_PREFIX = "ai_oznaceni:"
# kódy limitu Threads API (stejné jako u Graph API)
THREADS_LIMIT_CODES = frozenset({4, 17, 32, 613})

IG_NOTE = "IG: API popisek nezmění; komentář s označením AI (--apply-ig)"
THREADS_NOTE = "Threads: API příspěvek nezmění; odpověď s označením AI (--apply-threads)"


@dataclass
class Change:
    reel_id: int
    network: str
    target: str        # id příspěvku nebo odkaz
    action: str        # "upravit" | "komentar" | "odpoved" | "ok"
    new_text: str
    note: str = ""


def first_line_has_ai(text: str) -> bool:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return re.search(r"(?<!\w)AI(?!\w)", line) is not None


def state_key(network: str, reel_id: int) -> str:
    return f"{STATE_PREFIX}{network}:{reel_id}"


def plan(reel: Reel, fb_live: str | None = None, marked: dict[str, bool] | None = None) -> list[Change]:
    """Změny pro jednu zveřejněnou položku.

    fb_live = dnešní popis na FB (None = nenačten, počítá se z fronty); marked = sítě, kde už komentář
    nebo odpověď s označením AI visí (podle reel_state).
    """
    marked = marked or {}
    out: list[Change] = []
    if reel.fb_video_id:
        new = cap.for_network(reel.caption, reel.ct, "fb")
        current = fb_live if fb_live is not None else reel.caption
        done = fb_live is not None and first_line_has_ai(fb_live) and cap.AI_FOOTER in fb_live
        out.append(Change(reel.id, "fb", reel.fb_video_id, "ok" if done else "upravit", new,
                          "" if fb_live is None else f"dnes: {current[:80]!r}"))
    if reel.ig_media_id:
        out.append(Change(reel.id, "ig", reel.ig_permalink or reel.ig_media_id,
                          "ok" if marked.get("ig") else "komentar", AI_MARK, IG_NOTE))
    if reel.threads_media_id:
        out.append(Change(reel.id, "threads", reel.threads_permalink or reel.threads_media_id,
                          "ok" if marked.get("threads") else "odpoved", AI_MARK, THREADS_NOTE))
    return out


def report(changes: list[Change], dry_run: bool = True) -> str:
    lines = []
    for c in changes:
        lines.append(f"#{c.reel_id} {c.network} {c.target}: {c.action}" + (f" ({c.note})" if c.note else ""))
        if c.action == "upravit":
            lines.append("  nový první řádek: " + c.new_text.splitlines()[0][:160])
    n = sum(c.action == "upravit" for c in changes)
    lines.append(f"Celkem: FB k úpravě přes API {n}, IG komentář {sum(c.action == 'komentar' for c in changes)}, "
                 f"Threads odpověď {sum(c.action == 'odpoved' for c in changes)}."
                 + (" Nic se nezměnilo (dry-run)." if dry_run else ""))
    return "\n".join(lines)


def has_mark(items: list[dict[str, Any]], text: str = AI_MARK) -> bool:
    return any((i.get("text") or "").strip() == text for i in items)


def add_mark(reel_id: int, network: str, media_id: str, *,
             list_fn: Callable[[str], list[dict[str, Any]]],
             post_fn: Callable[[str, str], str],
             get_state: Callable[[str], str | None],
             set_state: Callable[[str, str], None]) -> str:
    """Přidá komentář/odpověď AI_MARK pod příspěvek, jen když tam ještě není. Vrátí "uz" nebo "pridano"."""
    key = state_key(network, reel_id)
    if get_state(key):
        return "uz"
    if has_mark(list_fn(media_id)):
        set_state(key, "nalezeno")
        return "uz"
    new_id = post_fn(media_id, AI_MARK)
    set_state(key, new_id)
    return "pridano"


def _ids(text: str) -> list[int]:
    return [int(x) for x in text.split(",") if x.strip()]


def main(argv=None, sleep: Callable[[float], None] = time.sleep) -> int:
    ap = argparse.ArgumentParser(prog="reels-oznaceni-ai",
                                 description="Označení AI u zveřejněných Reels (výchozí dry-run)")
    ap.add_argument("--fetch", action="store_true", help="načíst dnešní popis z FB (jen čtení)")
    ap.add_argument("--ids", type=_ids, default=None, help="jen tyto položky (čísla oddělená čárkou)")
    ap.add_argument("--apply-fb", action="store_true", help="přepsat popis na FB, jen s --ids")
    ap.add_argument("--apply-ig", action="store_true", help="přidat komentář s označením AI na IG, jen s --ids")
    ap.add_argument("--apply-threads", action="store_true",
                    help="přidat odpověď s označením AI na Threads, jen s --ids")
    ap.add_argument("--pause", type=float, default=15.0, help="pauza mezi položkami při zápisu (s)")
    args = ap.parse_args(argv)
    applying = args.apply_fb or args.apply_ig or args.apply_threads
    if applying and not args.ids:
        print("chyba: --apply-* jen s --ids (hromadná úprava se nedělá)", file=sys.stderr)
        return 2

    from . import db, queue
    from .meta import Meta, MetaError, is_rate_limit
    from .threads import Threads, ThreadsError

    env = os.environ
    meta = None
    if args.fetch or args.apply_fb or args.apply_ig:
        meta = Meta(env["META_SYSTEM_TOKEN"], env["META_PAGE_ID"], env["META_IG_USER_ID"],
                    version=env.get("META_GRAPH_VERSION") or "v23.0")
    conn = db.connect()
    try:
        reels = sorted((r for r in queue.by_status(conn, ("published",)) if args.ids is None or r.id in args.ids),
                       key=lambda x: x.id)
        threads = None
        if args.apply_threads:
            from .bot import threads_token
            if not env.get("THREADS_USER_ID"):
                print("chyba: chybí THREADS_USER_ID", file=sys.stderr)
                return 2
            threads = Threads(env["THREADS_USER_ID"], lambda: threads_token(conn) or env.get("THREADS_TOKEN") or "",
                              version=env.get("THREADS_GRAPH_VERSION") or "v1.0")
        changes: list[Change] = []
        for r in reels:
            live = None
            if meta is not None and (args.fetch or args.apply_fb) and r.fb_video_id:
                try:
                    live = meta.fb_description(r.fb_video_id)
                except MetaError as e:
                    print(f"#{r.id} fb: čtení selhalo: {e.message}", file=sys.stderr)
            marked = {n: bool(queue.get_state(conn, state_key(n, r.id))) for n in ("ig", "threads")}
            changes += plan(r, live, marked)
        print(report(changes, dry_run=not applying))
        if not applying:
            return 0

        by_id = {r.id: r for r in reels}
        failed = 0
        first = True
        for c in changes:
            r = by_id[c.reel_id]
            if c.network == "fb" and c.action == "upravit" and args.apply_fb:
                call = lambda c=c: meta.fb_set_description(c.target, c.new_text) or "upraven popis"
            elif c.network == "ig" and c.action == "komentar" and args.apply_ig:
                call = lambda r=r: add_mark(r.id, "ig", r.ig_media_id, list_fn=meta.ig_comments,
                                            post_fn=meta.ig_comment,
                                            get_state=lambda k: queue.get_state(conn, k),
                                            set_state=lambda k, v: queue.set_state(conn, k, v))
            elif c.network == "threads" and c.action == "odpoved" and args.apply_threads:
                call = lambda r=r: add_mark(r.id, "threads", r.threads_media_id, list_fn=threads.replies,
                                            post_fn=threads.reply,
                                            get_state=lambda k: queue.get_state(conn, k),
                                            set_state=lambda k, v: queue.set_state(conn, k, v))
            else:
                continue
            if not first and args.pause > 0:
                sleep(args.pause)
            first = False
            try:
                print(f"#{c.reel_id} {c.network}: {call()}", flush=True)
            except MetaError as e:
                failed += 1
                print(f"#{c.reel_id} {c.network}: SELHALO: {e.message}", flush=True)
                if is_rate_limit(e):
                    print("limit Meta: běh zastaven", flush=True)
                    return 3
            except ThreadsError as e:
                failed += 1
                print(f"#{c.reel_id} {c.network}: SELHALO: {e.message}", flush=True)
                if e.code in THREADS_LIMIT_CODES:
                    print("limit Threads: běh zastaven", flush=True)
                    return 3
        return 1 if failed else 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
