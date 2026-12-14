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
import http.client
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
SHARED_CONTEXT_FILE = "dotcena-cast.txt"
PER_PAGE = 100  # nejvíc položek na stránku, kolik GitHub dovolí
MAX_PAGES = 5  # strop stránek jednoho seznamu (500 PR nebo souborů), ať výběr nevyčerpá limit dotazů
MAX_PULLS = 40  # u kolika otevřených PR bez čísla tisku v názvu se načtou soubory: GitHub bez tokenu dovolí 60 dotazů za hodinu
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
    except (OSError, ValueError, http.client.HTTPException) as ex:  # OSError: i vypršení času (URLError je jeho podtřída)
        raise RuntimeError(str(getattr(ex, "reason", ex)))


RESULT_FILE = re.compile(r"^kontrola/vysledky/(\d+)-\d{4}-\d{2}-\d{2}-[a-z0-9-]+\.json$")


# „Kontrola tisku 311 (GPT-5)“, i víc tisků v jednom PR: „Kontrola tisku 174 a 213“, „Kontrola tisků 174, 213“
BILL_IN_TITLE = re.compile(r"^\s*Kontrola tisk[uů]\s+(\d+(?:\s*(?:,|a|\+|&)\s*\d+)*)\b", re.IGNORECASE)
# chyby sítě, přerušená nebo nečekaná odpověď GitHubu: výběr pak pokračuje s tím, co je zjištěné
GITHUB_ERRORS = (RuntimeError, OSError, ValueError, http.client.HTTPException, KeyError, TypeError, AttributeError)


def all_pages(github, path):
    """Celý seznam z GitHub API po stránkách (PER_PAGE položek, nejvýš MAX_PAGES stránek); jiná odpověď než seznam je chyba."""
    items = []
    for page in range(1, MAX_PAGES + 1):
        batch = github("%s%sper_page=%d&page=%d" % (path, "&" if "?" in path else "?", PER_PAGE, page))
        if not isinstance(batch, list):
            raise ValueError("nečekaná odpověď GitHubu")
        items += batch
        if len(batch) < PER_PAGE:
            return items
    print("VAROVÁNÍ: seznam z GitHubu je delší než %d položek, čtu jen ty." % (PER_PAGE * MAX_PAGES), file=sys.stderr)
    return items


def claimed_bills(github):
    """Tisky, jejichž výsledek čeká v otevřeném pull requestu (někdo je právě kontroluje).

    Čísla tisků se berou z názvu PR („Kontrola tisku 311 (GPT-5)“, „Kontrola tisku 174 a 213“), soubory se načtou
    jen u ostatních PR. Když GitHub selže, vrátí tisky zjištěné do té doby a vypíše varování.
    """
    claimed = set()
    try:
        untitled = []
        for pull in all_pages(github, PULLS_PATH + "?state=open"):
            m = BILL_IN_TITLE.match(pull.get("title") or "")
            if m:
                claimed |= {int(n) for n in re.findall(r"\d+", m.group(1))}
            else:
                untitled.append(pull["number"])
        if len(untitled) > MAX_PULLS:
            print("VAROVÁNÍ: otevřených pull requestů bez čísla tisku v názvu je %d, prohlížím jen %d nejnovějších."
                  % (len(untitled), MAX_PULLS), file=sys.stderr)
        for number in untitled[:MAX_PULLS]:
            claimed |= bills_in_files(all_pages(github, PULLS_PATH + "/%d/files" % number))
    except GITHUB_ERRORS as ex:
        print("VAROVÁNÍ: otevřené pull requesty se nepodařilo zjistit celé (%s), tisk může už někdo kontrolovat." % ex,
              file=sys.stderr)
    return claimed


def bills_in_files(files):
    """Čísla tisků z výsledků kontroly, které pull request přidává nebo mění."""
    out = set()
    for changed in files:
        m = RESULT_FILE.match(changed.get("filename") or "")
        if m and changed.get("status") != "removed":
            out.add(int(m.group(1)))
    return out


def choose(api, github, results_dir):
    data = api({"kontrola": 1})
    bills = [t for t in (data or {}).get("tisky", []) if t.get("vysvetleni", 0) > 0]
    if not bills:
        raise SystemExit("API nevrátilo žádný tisk s vysvětlením.")
    done = done_bills(results_dir)
    claimed = claimed_bills(github)
    free = [t for t in bills if t["ct"] not in claimed]
    if not free:
        print("VAROVÁNÍ: všechny tisky s vysvětlením jsou rozpracované v otevřených pull requestech, vybírám i z nich.", file=sys.stderr)
    bills = free or bills
    fresh = [t for t in bills if t["ct"] not in done]
    # nejdřív tisky bez výsledku (od nejvyššího skóre), jinak ten s nejstarším výsledkem
    pick = fresh[0] if fresh else min(bills, key=lambda t: done.get(t["ct"], ""))
    print("Vybraný tisk: %d – %s (skóre %d, PN %d, vysvětlení %d)" % (pick["ct"], pick["nazev"], pick["skore"], pick["pn"], pick["vysvetleni"]))
    print("Dál: python3 podklady.py %d" % pick["ct"])
    return pick["ct"]


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def amendment_file(detail):
    return "pn-%d.json" % detail["pn"]["cislo"]


def fetch_amendments(api, amendments, folder):
    """Detaily PN z API v daném pořadí (neznámé vynechá), s průběhem na obrazovce. Každý PN zapíše hned
    po stažení: když API uprostřed vypadne, stažené soubory ve složce zůstanou."""
    details = []
    for i, p in enumerate(amendments, 1):
        detail = api({"pn": p["cislo"]})
        if detail is not None:
            details.append(detail)
            write_json(os.path.join(folder, amendment_file(detail)), detail)
        print("\r%d/%d PN" % (i, len(amendments)), end="", flush=True)
    print()
    return details


def share_common_context(details, folder):
    """Dotčená část návrhu bývá u všech PN stejná (krátký návrh jde modelu celý): uloží ji jednou
    do SHARED_CONTEXT_FILE a v PN nechá jen odkaz. Vrací True, když ji sdílí."""
    shared_file = os.path.join(folder, SHARED_CONTEXT_FILE)
    if os.path.exists(shared_file):
        os.remove(shared_file)  # z minulého stažení; dnešní PN se k němu už vázat nemusí
    texts = [d["pn"]["texty"] for d in details if d["pn"].get("texty")]  # PN bez staženého textu nemá ani kontext
    contexts = {t.get("dotcena_cast_navrhu") for t in texts}
    if len(texts) < 2 or len(contexts) != 1 or not next(iter(contexts)):
        return False
    with open(shared_file, "w", encoding="utf-8") as f:
        f.write(contexts.pop())
    for t in texts:
        del t["dotcena_cast_navrhu"]
        t["dotcena_cast_soubor"] = SHARED_CONTEXT_FILE
    return True


def display_path(path):
    """Cesta pro výpis: relativní k pracovní složce; na Windows mezi dvěma disky relativní cesta není, pak celá."""
    try:
        return os.path.relpath(path)
    except ValueError:
        return path


def download(ct, api, downloads_dir):
    data = api({"tisk": ct, "pn": 1, "text": 1})
    if data is None or "tisk" not in data:
        raise SystemExit("Tisk %d neexistuje." % ct)
    bill = data["tisk"]
    folder = os.path.join(downloads_dir, str(ct))
    os.makedirs(folder, exist_ok=True)
    write_json(os.path.join(folder, "tisk.json"), data)
    amendments = bill.get("pozmenovaci_navrhy") or []
    # nejdřív PN s vysvětlením, pak od nejvyšší závažnosti rozboru AI
    amendments.sort(key=lambda p: (p.get("v_praxi") is None, -(p.get("ai_zavaznost") or 0)))
    details = fetch_amendments(api, amendments, folder)
    shared = share_common_context(details, folder)
    lines = ["# Tisk %d: %s" % (ct, bill.get("nazev")), "",
             "Skóre %s, fáze %s. Důvody skóre: %s" % (bill.get("skore"), bill.get("faze"), ", ".join(d["klic"] for d in bill.get("duvody", [])) or "žádné"), ""]
    if shared:
        lines += ["Dotčená část návrhu je u všech PN stejná, je jednou v `%s`." % SHARED_CONTEXT_FILE, ""]
    lines += ["| PN | vysvětlení | závažnost AI | soubor |", "|---|---|---|---|"]
    for detail in details:
        pn = detail["pn"]
        name = amendment_file(detail)
        if shared:
            write_json(os.path.join(folder, name), detail)  # sdílená část se z PN přesunula do souboru
        lines.append("| %d | %s | %s | %s |" % (pn["cislo"], "ano" if pn.get("v_praxi") else "ne",
                                               (pn.get("rozbor_ai") or {}).get("zavaznost", "–"), name))
    with open(os.path.join(folder, "prehled.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("Podklady jsou v %s (tisk.json, %d× pn-*.json, prehled.md%s)." % (display_path(folder), len(details), ", " + SHARED_CONTEXT_FILE if shared else ""))


def run_isolated(script):
    """Spustí skript bez argumentů jako v konzoli Windows (výstup v cp1250) a vrátí jeho stdout. Běží s -I: Python
    pak nenačítá moduly ze složky skriptu ani z pracovní složky a nečte PYTHON* z prostředí (kódování konzole proto
    nastaví zavaděč, ne PYTHONIOENCODING)."""
    import subprocess
    loader = ("import runpy, sys\n"
              "for stream in (sys.stdout, sys.stderr):\n"
              "    stream.reconfigure(encoding='cp1250', errors='replace')\n"
              "sys.argv = sys.argv[1:]\n"
              "runpy.run_path(sys.argv[0], run_name='__main__')\n")
    return subprocess.run([sys.executable, "-I", "-c", loader, script], capture_output=True, timeout=60).stdout


def utf8_output_check(script):
    """Výstup skriptu přesměrovaný v kódování konzole Windows (cp1250) musí zůstat UTF-8. Vrací chybu, nebo None."""
    out = run_isolated(script)
    try:
        out.decode("utf-8")
    except UnicodeDecodeError as ex:
        return "výstup není UTF-8 (%s)" % ex.reason
    return None if out.strip() else "skript nic nevypsal"


def isolation_check():
    """Podproces testu nesmí načíst modul podstrčený vedle skriptu (json.py ve složce kontroly). Vrací chybu, nebo None."""
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        with open(os.path.join(folder, "json.py"), "w", encoding="utf-8") as f:
            f.write("print('PODSTRCENO')\n")
        script = os.path.join(folder, "skript.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write("import json\nprint('hotovo', hasattr(json, 'dumps'))\n")
        out = run_isolated(script).decode("utf-8", "replace")
    return None if "PODSTRCENO" not in out and "hotovo True" in out else "načetl se modul ze složky skriptu: " + out.strip()


def run_main(argv, **sources):
    """main() se zachyceným výstupem: (návratový kód, stdout, stderr)."""
    import contextlib
    import io
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv, **sources)
    return code, out.getvalue(), err.getvalue()


def fake_api(bills, amendments=None):
    """Falešné API: seznam ke kontrole, tisk 301 s PN a detaily PN podle čísla."""
    amendments = amendments or {}
    bill = {"tisk": {"nazev": "Novela A", "skore": 80, "faze": "2. čtení", "duvody": [],
                     "pozmenovaci_navrhy": [{"cislo": n, "v_praxi": {}, "ai_zavaznost": 5} for n in amendments]}}

    def api(params):
        if params.get("kontrola") == 1:
            return {"tisky": bills}
        if params.get("tisk") == 301:
            return bill
        if params.get("pn") in amendments:
            return {"pn": {"cislo": params["pn"], "v_praxi": {}, "texty": {"text_zmen": "Změna.", "dotcena_cast_navrhu": amendments[params["pn"]]}}}
        return None
    return api


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def fake_github(pulls, files_by_pr, fail=None, fail_files=()):
    """Falešné GitHub API: seznam PR, soubory PR (obojí po stránkách jako GitHub); fail = chyba každého dotazu,
    fail_files = PR, u kterých /files selže."""
    def paged(items, path):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
        size, page = int(query.get("per_page", ["30"])[0]), int(query.get("page", ["1"])[0])
        return items[(page - 1) * size:page * size]

    def github(path):
        if fail:
            raise fail
        if path.startswith(PULLS_PATH + "?"):
            return paged(pulls, path)
        number = int(path[len(PULLS_PATH) + 1:].split("/")[0])
        if number in fail_files:
            raise RuntimeError("HTTP 403 rate limit")
        return paged([{"filename": f, "status": "added"} for f in files_by_pr.get(number, [])], path)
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
    error = isolation_check()
    check("podproces testu nenačte modul podstrčený vedle skriptu", error is None, error or "")
    with tempfile.TemporaryDirectory() as results:
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=no_prs, results_dir=results)
        check("--vyber: tisk s nejvyšším skóre bez výsledku", code == 0 and "Vybraný tisk: 301" in out, out + err)
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=claimed_301, results_dir=results)
        check("--vyber: přeskočí tisk s otevřeným pull requestem", code == 0 and "Vybraný tisk: 174" in out, out + err)
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=fake_github([], {}, fail=RuntimeError("HTTP 403 rate limit")), results_dir=results)
        check("--vyber: GitHub nedostupný → varování a výběr jako dřív", code == 0 and "Vybraný tisk: 301" in out and "VAROVÁNÍ" in err, out + err)
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=fake_github([], {}, fail=TimeoutError("timed out")), results_dir=results)
        check("--vyber: vypršení času u GitHubu → varování a výběr jako dřív", code == 0 and "Vybraný tisk: 301" in out and "VAROVÁNÍ" in err, out + err)
        both_claimed = fake_github([{"number": 7}], {7: ["kontrola/vysledky/301-2026-12-01-a.json", "kontrola/vysledky/174-2026-12-01-b.json"]})
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=both_claimed, results_dir=results)
        check("--vyber: všechny tisky rozpracované → varování", code == 0 and "VAROVÁNÍ" in err and "rozpracované" in err, out + err)
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=lambda path: {"message": "Bad credentials"}, results_dir=results)
        check("--vyber: nečekaný tvar odpovědi GitHubu → varování a výběr jako dřív", code == 0 and "Vybraný tisk: 301" in out and "VAROVÁNÍ" in err, out + err)
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=fake_github([], {}, fail=http.client.IncompleteRead(b"")), results_dir=results)
        check("--vyber: přerušená odpověď GitHubu → varování a výběr jako dřív", code == 0 and "Vybraný tisk: 301" in out and "VAROVÁNÍ" in err, out + err)
        half_known = fake_github([{"number": 7}, {"number": 8}], {7: ["kontrola/vysledky/301-2026-12-01-gpt-5.json"]}, fail_files=(8,))
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=half_known, results_dir=results)
        check("--vyber: chyba uprostřed → už zjištěné tisky platí", code == 0 and "Vybraný tisk: 174" in out and "VAROVÁNÍ" in err, out + err)
        titled = fake_github([{"number": 9, "title": "Kontrola tisku 301 (GPT-5)"}], {}, fail_files=(9,))
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=titled, results_dir=results)
        check("--vyber: číslo tisku z názvu PR, bez dotazu na soubory", code == 0 and "Vybraný tisk: 174" in out and "VAROVÁNÍ" not in err, out + err)
        two_bills = fake_github([{"number": 9, "title": "Kontrola tisku 301 a 174 (GPT-5)"}], {}, fail_files=(9,))
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=two_bills, results_dir=results)
        check("--vyber: název PR se dvěma tisky zarezervuje oba", code == 0 and "rozpracované" in err, out + err)
        titles = [BILL_IN_TITLE.match(t) for t in ("Kontrola tisků 174, 213 + 5", "kontrola tisku 311(GPT-5)", "Kontrola tisku", "Oprava kontroly tisku 12")]
        check("číslo tisku v názvu PR: výčet ano, jiný název ne",
              [m and m.group(1) for m in titles] == ["174, 213 + 5", "311", None, None], str(titles))
        second_page = fake_github([{"number": n, "title": "Oprava %d" % n} for n in range(1, 101)] + [{"number": 101, "title": "Kontrola tisku 301"}], {})
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=second_page, results_dir=results)
        check("--vyber: pull request až na druhé stránce seznamu", code == 0 and "Vybraný tisk: 174" in out, out + err)
        long_pr = fake_github([{"number": 7}], {7: ["docs/%d.md" % n for n in range(110)] + ["kontrola/vysledky/301-2026-12-01-gpt-5.json"]})
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=long_pr, results_dir=results)
        check("--vyber: výsledek až na druhé stránce souborů PR", code == 0 and "Vybraný tisk: 174" in out, out + err)
        endless = fake_github([{"number": n, "title": "Kontrola tisku 301"} for n in range(PER_PAGE * MAX_PAGES)], {})
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=endless, results_dir=results)
        check("--vyber: seznam delší než strop stránek → varování", code == 0 and "Vybraný tisk: 174" in out and "delší než" in err, out + err)
        code, out, err = run_main(["podklady.py", "--vyber"], api=fake_api(bills), github=many_prs, results_dir=results)
        check("--vyber: víc otevřených PR než strop → varování", code == 0 and "VAROVÁNÍ" in err and str(MAX_PULLS) in err, out + err)
    with tempfile.TemporaryDirectory() as downloads:
        same = fake_api(bills, {11: "Čl. I celý návrh", 12: "Čl. I celý návrh"})
        code, out, err = run_main(["podklady.py", "301"], api=same, downloads_dir=downloads)
        folder = os.path.join(downloads, "301")
        shared = os.path.join(folder, SHARED_CONTEXT_FILE)
        pn = read_json(os.path.join(folder, "pn-11.json"))["pn"]["texty"] if code == 0 else {}
        check("stejná dotčená část u všech PN → jednou v souboru, PN na něj odkazují",
              os.path.isfile(shared) and "dotcena_cast_navrhu" not in pn and pn.get("dotcena_cast_soubor") == SHARED_CONTEXT_FILE, out + err)
        code, out, err = run_main(["podklady.py", "301"], api=fake_api(bills, {11: "Čl. I", 12: "Čl. II"}), downloads_dir=downloads)
        check("nové stažení bez sdílené části → starý soubor zmizí", code == 0 and not os.path.exists(shared), out + err)
    with tempfile.TemporaryDirectory() as downloads:
        different = fake_api(bills, {11: "Čl. I", 12: "Čl. II"})
        code, out, err = run_main(["podklady.py", "301"], api=different, downloads_dir=downloads)
        folder = os.path.join(downloads, "301")
        pn = read_json(os.path.join(folder, "pn-12.json"))["pn"]["texty"] if code == 0 else {}
        check("různé dotčené části → zůstanou u PN",
              not os.path.exists(os.path.join(folder, SHARED_CONTEXT_FILE)) and pn.get("dotcena_cast_navrhu") == "Čl. II", out + err)
    with tempfile.TemporaryDirectory() as downloads:
        whole = fake_api(bills, {11: "Čl. I", 12: "Čl. II", 13: "Čl. III"})

        def outage(params):
            if params.get("pn") == 13:
                raise SystemExit("API nedostupné")
            return whole(params)
        try:
            run_main(["podklady.py", "301"], api=outage, downloads_dir=downloads)
            stopped = False
        except SystemExit:
            stopped = True
        folder = os.path.join(downloads, "301")
        kept = sorted(n for n in os.listdir(folder) if n.startswith("pn-")) if os.path.isdir(folder) else []
        check("výpadek API uprostřed → stažené PN zůstanou", stopped and kept == ["pn-11.json", "pn-12.json"], str(kept))
    with tempfile.TemporaryDirectory() as downloads:
        relpath = os.path.relpath

        def other_drive(path, start=None):
            raise ValueError("path is on mount 'D:', start on mount 'C:'")
        os.path.relpath = other_drive
        try:
            code, out, err = run_main(["podklady.py", "301"], api=fake_api(bills, {11: "Čl. I"}), downloads_dir=downloads)
        except ValueError as ex:
            code, out, err = 1, "", "ValueError: %s" % ex
        finally:
            os.path.relpath = relpath
        check("složka podkladů na jiném disku než pracovní složka → vypíše celou cestu",
              code == 0 and os.path.join(downloads, "301") in out, out + err)
    print("VŠE OK" if failures == 0 else "CHYB: %d" % failures)
    return 1 if failures else 0


def use_utf8_output():
    """Konzole Windows má kódování cp1250 a přesměrovaný výstup by agent četl rozbitý: vždy UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def main(argv, api=get, github=github_get, results_dir=os.path.join(HERE, "vysledky"), downloads_dir=os.path.join(HERE, "podklady")):
    if len(argv) == 2 and argv[1] == "--test":
        return self_test()
    if len(argv) == 2 and argv[1] == "--vyber":
        choose(api, github, results_dir)
    elif len(argv) == 2 and argv[1].isdigit():
        download(int(argv[1]), api, downloads_dir)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    use_utf8_output()
    sys.exit(main(sys.argv))
