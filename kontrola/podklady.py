#!/usr/bin/env python3
"""Podklady ke kontrole jednoho tisku z veřejného API Hlídače zákonů (jen čtení, bez tokenu).

  python3 podklady.py --vyber     vybere tisk ke kontrole: s vysvětleními, bez výsledku ve vysledky/
                                  a bez otevřeného pull requestu (veřejné GitHub API, bez tokenu)
  python3 podklady.py 301         stáhne podklady tisku 301 do podklady/301/
  HLIDAC_URL=http://127.0.0.1:8103 python3 podklady.py 301   jiný server (výchozí https://cosepece.cz)
  python3 podklady.py --test      vlastní test bez sítě (spouští ho GitHub Action)

Drží se pod limitem API (60 dotazů za minutu): mezi dotazy čeká, při odpovědi 429 počká, kolik server řekne.
Jen standardní knihovna Pythonu 3.9+.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("HLIDAC_URL", "https://cosepece.cz").rstrip("/")
PULLS_PATH = "/repos/FrantisekJanos/cosepece/pulls"
MAX_PULLS = 40  # u kolika otevřených PR se načtou soubory: GitHub bez tokenu dovolí 60 dotazů za hodinu
HERE = os.path.dirname(os.path.abspath(__file__))
PAUSE = 1.2  # s mezi dotazy: 50 za minutu, pod limitem 60
_last = [0.0]


def get(params):
    """GET api.php s parametry; vrací JSON. Opakuje při 429 a výpadku (502–504)."""
    url = BASE + "/api.php?" + urllib.parse.urlencode(params)
    for attempt in range(5):
        wait = PAUSE - (time.monotonic() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()
        req = urllib.request.Request(url, headers={"User-Agent": "hlidac-kontrola/1 (+https://github.com/FrantisekJanos/cosepece/tree/main/kontrola)",
                                                   "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as ex:
            if ex.code == 404:
                return None
            if ex.code in (429, 502, 503, 504) and attempt < 4:
                time.sleep(int(ex.headers.get("Retry-After") or 0) or 10 * (attempt + 1))
                continue
            raise SystemExit("Chyba API %s: HTTP %d" % (url, ex.code))
        except urllib.error.URLError as ex:
            if attempt < 4:
                time.sleep(10 * (attempt + 1))
                continue
            raise SystemExit("API nedostupné (%s): %s" % (url, ex.reason))
    raise SystemExit("API neodpovídá: " + url)


def done_bills(results_dir):
    """Tisky, ke kterým už je výsledek ve vysledky/: číslo tisku -> nejnovější datum."""
    out = {}
    for name in os.listdir(results_dir):
        m = re.match(r"^(\d+)-(\d{4}-\d{2}-\d{2})-[a-z0-9-]+\.json$", name)
        if m:
            ct = int(m.group(1))
            out[ct] = max(out.get(ct, ""), m.group(2))
    return out


def github_get(path):
    """GET na veřejné GitHub API bez tokenu; vrací JSON, při chybě RuntimeError."""
    req = urllib.request.Request("https://api.github.com" + path, headers={
        "User-Agent": "hlidac-kontrola/1", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, ValueError) as ex:
        raise RuntimeError(str(getattr(ex, "reason", ex)))


RESULT_FILE = re.compile(r"^kontrola/vysledky/(\d+)-\d{4}-\d{2}-\d{2}-[a-z0-9-]+\.json$")


def claimed_bills(github):
    """Tisky, jejichž výsledek čeká v otevřeném pull requestu (někdo je právě kontroluje)."""
    pulls = github(PULLS_PATH + "?state=open&per_page=100")
    if len(pulls) > MAX_PULLS:
        print("VAROVÁNÍ: otevřených pull requestů je %d, prohlížím jen %d nejnovějších." % (len(pulls), MAX_PULLS), file=sys.stderr)
    out = set()
    for pull in pulls[:MAX_PULLS]:
        for changed in github("%s/%d/files?per_page=100" % (PULLS_PATH, pull["number"])):
            m = RESULT_FILE.match(changed.get("filename", ""))
            if m and changed.get("status") != "removed":
                out.add(int(m.group(1)))
    return out


def claimed_or_empty(github):
    """Rozpracované tisky; když GitHub neodpoví, prázdná množina a varování (výběr pak funguje jako dřív)."""
    try:
        return claimed_bills(github)
    except RuntimeError as ex:
        print("VAROVÁNÍ: otevřené pull requesty se nepodařilo zjistit (%s), tisk může už někdo kontrolovat." % ex, file=sys.stderr)
        return set()


def choose(api, github, results_dir):
    data = api({"kontrola": 1})
    bills = [t for t in (data or {}).get("tisky", []) if t.get("vysvetleni", 0) > 0]
    if not bills:
        raise SystemExit("API nevrátilo žádný tisk s vysvětlením.")
    done = done_bills(results_dir)
    claimed = claimed_or_empty(github)
    bills = [t for t in bills if t["ct"] not in claimed] or bills
    fresh = [t for t in bills if t["ct"] not in done]
    # nejdřív tisky bez výsledku (od nejvyššího skóre), jinak ten s nejstarším výsledkem
    pick = fresh[0] if fresh else min(bills, key=lambda t: done.get(t["ct"], ""))
    print("Vybraný tisk: %d – %s (skóre %d, PN %d, vysvětlení %d)" % (pick["ct"], pick["nazev"], pick["skore"], pick["pn"], pick["vysvetleni"]))
    print("Dál: python3 podklady.py %d" % pick["ct"])
    return pick["ct"]


def download(ct):
    data = get({"tisk": ct, "pn": 1, "text": 1})
    if data is None or "tisk" not in data:
        raise SystemExit("Tisk %d neexistuje." % ct)
    bill = data["tisk"]
    folder = os.path.join(HERE, "podklady", str(ct))
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "tisk.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    amendments = bill.get("pozmenovaci_navrhy") or []
    # nejdřív PN s vysvětlením, pak od nejvyšší závažnosti rozboru AI
    amendments.sort(key=lambda p: (p.get("v_praxi") is None, -(p.get("ai_zavaznost") or 0)))
    lines = ["# Tisk %d: %s" % (ct, bill.get("nazev")), "",
             "Skóre %s, fáze %s. Důvody skóre: %s" % (bill.get("skore"), bill.get("faze"), ", ".join(d["klic"] for d in bill.get("duvody", [])) or "žádné"),
             "", "| PN | vysvětlení | závažnost AI | soubor |", "|---|---|---|---|"]
    total = len(amendments)
    for i, p in enumerate(amendments, 1):
        detail = get({"pn": p["cislo"]})
        if detail is None:
            continue
        name = "pn-%d.json" % p["cislo"]
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            json.dump(detail, f, ensure_ascii=False, indent=1)
        pn = detail["pn"]
        lines.append("| %d | %s | %s | %s |" % (p["cislo"], "ano" if pn.get("v_praxi") else "ne",
                                               (pn.get("rozbor_ai") or {}).get("zavaznost", "–"), name))
        print("\r%d/%d PN" % (i, total), end="", flush=True)
    print()
    with open(os.path.join(folder, "prehled.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("Podklady jsou v %s (tisk.json, %d× pn-*.json, prehled.md)." % (os.path.relpath(folder), total))


def utf8_output_check(script):
    """Výstup skriptu přesměrovaný v kódování konzole Windows (cp1250) musí zůstat UTF-8. Vrací chybu, nebo None."""
    import subprocess
    env = dict(os.environ, PYTHONIOENCODING="cp1250")
    out = subprocess.run([sys.executable, script], env=env, capture_output=True, timeout=60).stdout
    try:
        out.decode("utf-8")
    except UnicodeDecodeError as ex:
        return "výstup není UTF-8 (%s)" % ex.reason
    return None


def run_main(argv, **sources):
    """main() se zachyceným výstupem: (návratový kód, stdout, stderr)."""
    import contextlib
    import io
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv, **sources)
    return code, out.getvalue(), err.getvalue()


def fake_api(bills):
    return lambda params: {"tisky": bills} if params.get("kontrola") == 1 else None


def fake_github(pulls, files_by_pr, fail=False):
    def github(path):
        if fail:
            raise RuntimeError("HTTP 403 rate limit")
        if path.startswith(PULLS_PATH + "?"):
            return pulls
        number = int(path[len(PULLS_PATH) + 1:].split("/")[0])
        return [{"filename": f, "status": "added"} for f in files_by_pr.get(number, [])]
    return github


def self_test():
    """Test bez sítě: falešné API, GitHub a prázdná složka výsledků."""
    import tempfile
    bills = [{"ct": 301, "nazev": "Novela A", "skore": 80, "pn": 9, "vysvetleni": 5},
             {"ct": 174, "nazev": "Novela B", "skore": 60, "pn": 4, "vysvetleni": 2}]
    no_prs = fake_github([], {})
    claimed_301 = fake_github([{"number": 7}], {7: ["kontrola/vysledky/301-2026-12-01-gpt-5.json"]})
    many_prs = fake_github([{"number": n} for n in range(1, 61)], {})
    failures = 0

    def check(name, ok, detail=""):
        nonlocal failures
        failures += 0 if ok else 1
        print(("OK   " if ok else "FAIL ") + name + ("" if ok else ": " + detail))

    error = utf8_output_check(os.path.abspath(__file__))
    check("výstup v UTF-8 i v konzoli Windows", error is None, error or "")
    with tempfile.TemporaryDirectory() as results:
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=no_prs, results_dir=results)
        check("--vyber: tisk s nejvyšším skóre bez výsledku", code == 0 and "Vybraný tisk: 301" in out, out + err)
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=claimed_301, results_dir=results)
        check("--vyber: přeskočí tisk s otevřeným pull requestem", code == 0 and "Vybraný tisk: 174" in out, out + err)
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=fake_github([], {}, fail=True), results_dir=results)
        check("--vyber: GitHub nedostupný → varování a výběr jako dřív", code == 0 and "Vybraný tisk: 301" in out and "VAROVÁNÍ" in err, out + err)
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=many_prs, results_dir=results)
        check("--vyber: víc otevřených PR než strop → varování", code == 0 and "VAROVÁNÍ" in err and str(MAX_PULLS) in err, out + err)
    print("VŠE OK" if failures == 0 else "CHYB: %d" % failures)
    return 1 if failures else 0


def use_utf8_output():
    """Konzole Windows má kódování cp1250 a přesměrovaný výstup by agent četl rozbitý: vždy UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def main(argv, api=get, github=github_get, results_dir=os.path.join(HERE, "vysledky")):
    if len(argv) == 2 and argv[1] == "--test":
        return self_test()
    if len(argv) == 2 and argv[1] == "--vyber":
        choose(api, github, results_dir)
    elif len(argv) == 2 and argv[1].isdigit():
        download(int(argv[1]))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    use_utf8_output()
    sys.exit(main(sys.argv))
