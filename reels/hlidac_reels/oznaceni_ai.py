"""CLI reels-oznaceni-ai: doplnění označení AI do popisků už zveřejněných Reels (audit F3, F4; AI Act čl. 50 odst. 4).

Co API sítí dovolí (ověřeno v dokumentaci Graph API, 30. 11. 2026):
- Facebook: popis zveřejněného Reelu stránky jde přepsat (POST /{video-id}, pole description, token stránky).
- Instagram: popisek zveřejněného příspěvku API měnit neumí (POST /{ig-media-id} bere jen comment_enabled).
  Zbývá ruční úprava v aplikaci, nebo komentář pod příspěvkem (vyžaduje oprávnění instagram_manage_comments).
- Threads: úpravu zveřejněného příspěvku API nemá. Zbývá odpověď pod příspěvkem (threads_manage_replies).

Výchozí běh nic nemění: vypíše, co by se u každé zveřejněné položky změnilo (nový text s hlavičkou a patkou AI
podle caption.for_network). `--fetch` k tomu načte dnešní popis z FB (jen čtení). Zápis jde jen na FB, jen
u vyjmenovaných položek (`--apply-fb --ids 12,15`), hromadně nikdy. Tokeny se nevypisují.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass

from . import caption as cap
from .queue import Reel

IG_NOTE = ("IG: API popisek nezmění; ručně v aplikaci (Upravit) na text níže, "
           "nebo komentář „🤖 Shrnutí AI z dat Sněmovny, může se mýlit.“")
THREADS_NOTE = "Threads: API příspěvek nezmění; nanejvýš odpověď pod příspěvkem s označením AI."


@dataclass
class Change:
    reel_id: int
    network: str
    target: str        # id příspěvku nebo odkaz
    action: str        # "upravit" | "rucne" | "ok"
    new_text: str
    note: str = ""


def first_line_has_ai(text: str) -> bool:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return re.search(r"(?<!\w)AI(?!\w)", line) is not None


def plan(reel: Reel, fb_live: str | None = None) -> list[Change]:
    """Změny pro jednu zveřejněnou položku. fb_live = dnešní popis na FB (None = nenačten, počítá se z fronty)."""
    out: list[Change] = []
    if reel.fb_video_id:
        new = cap.for_network(reel.caption, reel.ct, "fb")
        current = fb_live if fb_live is not None else reel.caption
        done = fb_live is not None and first_line_has_ai(fb_live) and cap.AI_FOOTER in fb_live
        out.append(Change(reel.id, "fb", reel.fb_video_id, "ok" if done else "upravit", new,
                          "" if fb_live is None else f"dnes: {current[:80]!r}"))
    if reel.ig_media_id:
        out.append(Change(reel.id, "ig", reel.ig_permalink or reel.ig_media_id, "rucne",
                          cap.for_network(reel.caption, reel.ct, "ig"), IG_NOTE))
    if reel.threads_media_id:
        out.append(Change(reel.id, "threads", reel.threads_permalink or reel.threads_media_id, "rucne",
                          cap.for_network(reel.caption, reel.ct, "threads"), THREADS_NOTE))
    return out


def report(changes: list[Change], dry_run: bool = True) -> str:
    lines = []
    for c in changes:
        lines.append(f"#{c.reel_id} {c.network} {c.target}: {c.action}" + (f" ({c.note})" if c.note else ""))
        if c.action != "ok":
            lines.append("  nový první řádek: " + c.new_text.splitlines()[0][:160])
    n = sum(c.action == "upravit" for c in changes)
    lines.append(f"Celkem: FB k úpravě přes API {n}, IG ručně {sum(c.network == 'ig' for c in changes)}, "
                 f"Threads ručně {sum(c.network == 'threads' for c in changes)}."
                 + (" Nic se nezměnilo (dry-run)." if dry_run else ""))
    return "\n".join(lines)


def _ids(text: str) -> list[int]:
    return [int(x) for x in text.split(",") if x.strip()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="reels-oznaceni-ai",
                                 description="Označení AI v popiscích zveřejněných Reels (výchozí dry-run)")
    ap.add_argument("--fetch", action="store_true", help="načíst dnešní popis z FB (jen čtení)")
    ap.add_argument("--ids", type=_ids, default=None, help="jen tyto položky (čísla oddělená čárkou)")
    ap.add_argument("--apply-fb", action="store_true",
                    help="přepsat popis na FB, jen s --ids (hromadně nikdy)")
    args = ap.parse_args(argv)
    if args.apply_fb and not args.ids:
        print("chyba: --apply-fb jen s --ids (hromadná úprava se nedělá)", file=sys.stderr)
        return 2

    from . import db, queue
    from .meta import Meta, MetaError

    env = os.environ
    meta = None
    if args.fetch or args.apply_fb:
        meta = Meta(env["META_SYSTEM_TOKEN"], env["META_PAGE_ID"], env["META_IG_USER_ID"],
                    version=env.get("META_GRAPH_VERSION") or "v23.0")
    conn = db.connect()
    try:
        reels = [r for r in queue.by_status(conn, ("published",)) if args.ids is None or r.id in args.ids]
    finally:
        conn.close()
    changes: list[Change] = []
    for r in sorted(reels, key=lambda x: x.id):
        live = None
        if meta is not None and r.fb_video_id:
            try:
                live = meta.fb_description(r.fb_video_id)
            except MetaError as e:
                print(f"#{r.id} fb: čtení selhalo: {e.message}", file=sys.stderr)
        changes += plan(r, live)
    print(report(changes, dry_run=not args.apply_fb))
    if args.apply_fb:
        for c in changes:
            if c.network == "fb" and c.action == "upravit":
                meta.fb_set_description(c.target, c.new_text)
                print(f"#{c.reel_id} fb: popis upraven")
    return 0


if __name__ == "__main__":
    sys.exit(main())
