#!/usr/bin/env python3
"""Podklady ke kontrole jednoho tisku z veřejného API Hlídače zákonů (jen čtení, bez tokenu).

  python3 podklady.py --vyber     vybere tisk ke kontrole: s vysvětleními, bez výsledku ve vysledky/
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


def done_bills():
    """Tisky, ke kterým už je výsledek ve vysledky/: číslo tisku -> nejnovější datum."""
    out = {}
    for name in os.listdir(os.path.join(HERE, "vysledky")):
        m = re.match(r"^(\d+)-(\d{4}-\d{2}-\d{2})-[a-z0-9-]+\.json$", name)
        if m:
            ct = int(m.group(1))
            out[ct] = max(out.get(ct, ""), m.group(2))
    return out


def choose():
    data = get({"kontrola": 1})
    bills = [t for t in (data or {}).get("tisky", []) if t.get("vysvetleni", 0) > 0]
    if not bills:
        raise SystemExit("API nevrátilo žádný tisk s vysvětlením.")
    done = done_bills()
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


def self_test():
    """Test bez sítě."""
    failures = 0
    error = utf8_output_check(os.path.abspath(__file__))
    failures += 1 if error else 0
    print(("FAIL " if error else "OK   ") + "výstup v UTF-8 i v konzoli Windows" + (": " + error if error else ""))
    print("VŠE OK" if failures == 0 else "CHYB: %d" % failures)
    return 1 if failures else 0


def use_utf8_output():
    """Konzole Windows má kódování cp1250 a přesměrovaný výstup by agent četl rozbitý: vždy UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def main(argv):
    if len(argv) == 2 and argv[1] == "--test":
        return self_test()
    if len(argv) == 2 and argv[1] == "--vyber":
        choose()
    elif len(argv) == 2 and argv[1].isdigit():
        download(int(argv[1]))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    use_utf8_output()
    sys.exit(main(sys.argv))
