#!/usr/bin/env python3
"""Ověří výsledek kontroly (vysledky/*.json) podle AGENTS.md: formát a doložené úryvky.

  python3 overit.py vysledky/301-2026-11-29-gpt-5.json [další soubory]
  python3 overit.py --test        vlastní test bez sítě (spouští ho GitHub Action)
  HLIDAC_URL=http://127.0.0.1:8103 python3 overit.py …   jiný server (výchozí https://cosepece.cz)

Každý úryvek v poli „doklad“ musí být doslova ve zdroji z pole „zdroj_dokladu“ (staženém z veřejného API);
rozdíly v bílých znacích, druhu uvozovek a pomlček se nepočítají. Úryvek z rozboru AI, který se od kontroly změnil,
se hledá i ve verzi uvedené u rozboru v poli „verze“ (nález = jen varování). Důvod skóre, který tisk od kontroly
ztratil, a úryvek z popisu důvodů skóre, který se mezitím změnil, jsou taky jen varování. Chyba = návratový kód 1, varování ne.
Jen standardní knihovna Pythonu 3.9+; obsah souborů se jen čte jako JSON, nic z něj se nespouští.
"""
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("HLIDAC_URL", "https://cosepece.cz").rstrip("/")
NAME = re.compile(r"^(\d{1,6})-(\d{4}-\d{2}-\d{2})-([a-z0-9][a-z0-9-]{0,59})\.json$")
SOURCE = re.compile(r"^(?:pn:(\d{1,6}):(text_zmen|oduvodneni|prilozene_zneni|dotcena_cast_navrhu|v_praxi|rozbor_ai)|tisk:(kroky|text_navrhu|rozbor_navrhu|duvody))$")
VERDICTS = {"v_poradku", "drobnost", "chyba"}
REASON_VERDICTS = {"sedi", "nesedi", "nelze_overit"}
# klíče důvodů skóre (app/Scorer.php, shodu hlídá tests/run.php); důvod, který kontrola hodnotila, může u tisku
# časem zmizet (jiný rozbor AI, oprava pravidla), sloučená kontrola pak nesmí při opakovaném ověření spadnout
REASON_KEYS = {"mp_bill", "senate_bill", "region_bill", "p90_passed", "p90_requested", "deadline_cut", "short_gap", "late_pn",
               "surge", "pn_other_law", "pn_large", "retro_deadline", "pn_many", "ai_bill", "ai", "topic", "omnibus", "watched"}
SEVERITY = {"vysoka", "stredni", "nizka"}
MAX_BYTES = 1_000_000
_last = [0.0]


def normalize(text):
    """Pro porovnání úryvků: NFC, jednotné uvozovky a pomlčky, bílé znaky jako jedna mezera."""
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"[„“”«»″\"]", '"', text)
    text = re.sub(r"[‚‘’‹›′']", "'", text)
    text = re.sub(r"[‐‑‒–—―−]", "-", text)
    return re.sub(r"\s+", " ", text).strip()


def strings(value):
    """Všechny texty v hodnotě (i ve vnořených polích a objektech)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)]
    return []


class Api:
    """Zdroje z veřejného API s mezipamětí; drží se pod limitem 60 dotazů za minutu."""

    def __init__(self, fetch=None):
        self.cache = {}
        self.fetch = fetch or self._http

    def _http(self, params):
        url = BASE + "/api.php?" + urllib.parse.urlencode(params)
        for attempt in range(5):
            wait = 1.2 - (time.monotonic() - _last[0])
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.monotonic()
            req = urllib.request.Request(url, headers={"User-Agent": "hlidac-kontrola-overit/1", "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as ex:
                if ex.code == 404:
                    return None
                if ex.code in (429, 502, 503, 504) and attempt < 4:
                    time.sleep(int(ex.headers.get("Retry-After") or 0) or 10 * (attempt + 1))
                    continue
                raise RuntimeError("API vrátilo HTTP %d pro %s" % (ex.code, url))
            except urllib.error.URLError as ex:
                if attempt < 4:
                    time.sleep(10 * (attempt + 1))
                    continue
                raise RuntimeError("API nedostupné: %s" % ex.reason)
        raise RuntimeError("API neodpovídá: " + url)

    def get(self, key, params):
        if key not in self.cache:
            self.cache[key] = self.fetch(params)
        return self.cache[key]

    def pn(self, cislo):
        data = self.get(("pn", cislo), {"pn": cislo})
        return (data or {}).get("pn")

    def bill(self, ct):
        data = self.get(("tisk", ct), {"tisk": ct, "text": 1})
        return (data or {}).get("tisk")

    def analysis_text(self, pn, ct, version):
        """Text starší verze rozboru AI (pn = číslo PN, None = návrh zákona), nebo None, když ji historie nemá."""
        params = {"tisk": ct} if pn is None else {"pn": pn}
        data = self.get(("rozbor", pn, ct, version), dict(params, rozbor_verze=version))
        analysis = (data or {}).get("rozbor")
        # server, který parametr nezná, vrátí běžný detail bez pole „rozbor“
        if not isinstance(analysis, dict) or analysis.get("verze") != version or analysis.get("ct") != ct:
            return None
        return "\n".join(normalize(s) for s in strings(analysis))

    def source_text(self, source, ct):
        """Text zdroje pro úryvek (normalizovaný), nebo None, když zdroj neexistuje."""
        m = SOURCE.match(source)
        if m is None:
            return None
        if m.group(1):
            pn = self.pn(int(m.group(1)))
            if pn is None:
                return None
            part = m.group(2)
            value = pn.get(part) if part in ("v_praxi", "rozbor_ai") else (pn.get("texty") or {}).get(part)
        else:
            bill = self.bill(ct)
            if bill is None:
                return None
            part = m.group(3)
            if part == "kroky":
                value = ["%s %s %s" % (k.get("datum", ""), k.get("stav", ""), k.get("akce", "")) for k in bill.get("kroky", [])]
            else:
                value = bill.get(part)
        return "\n".join(normalize(s) for s in strings(value))


def check_text(errors, where, value, field, required=True, max_len=1000):
    text = value.get(field)
    if text is None and not required:
        return
    if not isinstance(text, str) or not text.strip():
        errors.append("%s: pole „%s“ musí být neprázdný text" % (where, field))
    elif len(text) > max_len:
        errors.append("%s: pole „%s“ je delší než %d znaků" % (where, field, max_len))


def analysis_versions(items):
    """Verze rozborů AI, které kontrolor četl: {číslo PN nebo None (návrh zákona): verze}."""
    return {i.get("pn"): i["verze"] for i in items
            if isinstance(i, dict) and (i.get("pn") is None or isinstance(i.get("pn"), int))
            and isinstance(i.get("verze"), int) and not isinstance(i["verze"], bool) and i["verze"] > 0}


def check_evidence(errors, warnings, where, item, ct, api, versions, required):
    doklad = item.get("doklad")
    zdroj = item.get("zdroj_dokladu")
    if doklad in (None, "") and not required:
        return
    if not isinstance(doklad, str) or len(doklad.strip()) < 8:
        errors.append("%s: chybí „doklad“ (doslovný úryvek aspoň 8 znaků)" % where)
        return
    if len(doklad) > 600:
        errors.append("%s: „doklad“ je delší než 600 znaků; stačí 5–40 slov" % where)
        return
    m = SOURCE.match(zdroj) if isinstance(zdroj, str) else None
    if m is None:
        errors.append("%s: neplatný „zdroj_dokladu“ %r (viz AGENTS.md)" % (where, zdroj))
        return
    owner = api.pn(int(m.group(1))) if m.group(1) else None
    if owner is not None and owner.get("ct") != ct:
        errors.append("%s: PN %s nepatří k tisku %d" % (where, m.group(1), ct))
        return
    text = api.source_text(zdroj, ct)
    if text is not None and normalize(doklad) in text:
        return
    if m.group(2) == "rozbor_ai" or m.group(3) == "rozbor_navrhu":
        # rozbor se mohl od kontroly přegenerovat: rozhoduje verze, kterou kontrolor četl
        cited = int(m.group(1)) if m.group(1) else None
        version = versions.get(cited)
        older = api.analysis_text(cited, ct, version) if version is not None else None
        if older is not None and normalize(doklad) in older:
            warnings.append("%s: úryvek je jen ve starší verzi rozboru (%s, verze %d)" % (where, zdroj, version))
            return
    if text is not None and m.group(3) == "duvody":
        # popisy důvodů skóre se mění se skóre a historii nemají: úryvek z nich po čase zmizí (#255 bod 7)
        warnings.append("%s: úryvek už v důvodech skóre není, skóre se od kontroly změnilo: %r" % (where, doklad[:120]))
        return
    if text is None:
        errors.append("%s: zdroj %s neexistuje" % (where, zdroj))
    else:
        errors.append("%s: úryvek není doslova ve zdroji %s: %r" % (where, zdroj, doklad[:120]))


def check_ai_version(errors, warnings, where, item, current):
    """Nepovinná „verze“ rozboru AI (číslo verze z historie na webu): jen celé číslo; jiná než dnešní nebo žádná = varování."""
    version = item.get("verze")
    if version is None:  # chybí, nebo agent opsal null z API (rozbor bez verze)
        return
    if not isinstance(version, int) or isinstance(version, bool):
        errors.append("%s: „verze“ musí být číslo verze rozboru (rozbor_ai.verze, u návrhu rozbor_navrhu.verze)" % where)
    elif current is None:
        warnings.append("%s: rozbor teď na webu není (nové znění textu čeká na rozbor)" % where)
    elif version != current:
        warnings.append("%s: rozbor se od kontroly změnil (verze %d, teď %d)" % (where, version, current))


def check_problems(errors, warnings, where, problems, ct, api, versions):
    if not isinstance(problems, list) or len(problems) > 20:
        errors.append("%s: „problemy“ musí být seznam (nejvýš 20 položek)" % where)
        return []
    serious = []
    for i, p in enumerate(problems, 1):
        w = "%s, problém %d" % (where, i)
        if not isinstance(p, dict):
            errors.append("%s: musí být objekt" % w)
            continue
        check_text(errors, w, p, "pole", max_len=40)
        check_text(errors, w, p, "popis", max_len=1000)
        check_text(errors, w, p, "oprava", required=False, max_len=1000)
        if p.get("zavaznost") not in SEVERITY:
            errors.append("%s: „zavaznost“ musí být vysoka, stredni nebo nizka" % w)
            continue
        if p["zavaznost"] != "nizka":
            serious.append(p)
        check_evidence(errors, warnings, w, p, ct, api, versions, required=p["zavaznost"] != "nizka")
    return serious


def validate(path, api):
    """Vrátí (chyby, varování) pro jeden soubor."""
    errors, warnings = [], []
    name = os.path.basename(path)
    m = NAME.match(name)
    if not m:
        return ["%s: název musí být <tisk>-<RRRR-MM-DD>-<model>.json (malá písmena, číslice, pomlčky)" % name], []
    if os.path.getsize(path) > MAX_BYTES:
        return ["%s: soubor je větší než 1 MB" % name], []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (ValueError, UnicodeDecodeError) as ex:
        return ["%s: neplatný JSON v UTF-8 (%s)" % (name, ex)], []
    if not isinstance(data, dict):
        return ["%s: obsah musí být objekt JSON" % name], []
    if data.get("verze_schematu") != 1:
        errors.append("%s: „verze_schematu“ musí být 1" % name)
    ct = data.get("tisk")
    if not isinstance(ct, int) or ct != int(m.group(1)):
        return errors + ["%s: „tisk“ musí být číslo a shodovat se s názvem souboru" % name], warnings
    if data.get("datum") != m.group(2):
        errors.append("%s: „datum“ se musí shodovat s názvem souboru" % name)
    check_text(errors, name, data, "model", max_len=100)
    check_text(errors, name, data, "souhrn", max_len=1500)
    check_text(errors, name, data, "kontrolor", required=False, max_len=60)
    bill = api.bill(ct)
    if bill is None:
        return errors + ["%s: tisk %d v API neexistuje" % (name, ct)], warnings
    sections = {key: data.get(key, []) for key in ("vysvetleni", "duvody_skore", "rozbor_ai", "jine")}
    for key, items in sections.items():
        if not isinstance(items, list):
            errors.append("%s: „%s“ musí být seznam" % (name, key))
            sections[key] = []
    versions = analysis_versions(sections["rozbor_ai"])
    if not any(sections.values()):
        errors.append("%s: výsledek nic neobsahuje (vysvetleni, duvody_skore, rozbor_ai ani jine)" % name)

    for i, item in enumerate(sections["vysvetleni"], 1):
        w = "%s: vysvětlení %d" % (name, i)
        if not isinstance(item, dict) or not isinstance(item.get("pn"), int):
            errors.append("%s: musí mít číslo „pn“" % w)
            continue
        w = "%s: vysvětlení PN %d" % (name, item["pn"])
        pn = api.pn(item["pn"])
        if pn is None or pn.get("ct") != ct:
            errors.append("%s: PN v API neexistuje nebo nepatří k tisku %d" % (w, ct))
            continue
        if item.get("verdikt") not in VERDICTS:
            errors.append("%s: „verdikt“ musí být v_poradku, drobnost nebo chyba" % w)
        serious = check_problems(errors, warnings, w, item.get("problemy", []), ct, api, versions)
        if item.get("verdikt") == "chyba" and not serious:
            errors.append("%s: verdikt chyba potřebuje aspoň jeden problém se závažností vysoka nebo stredni" % w)
        if item.get("verdikt") == "v_poradku" and serious:
            errors.append("%s: verdikt v_poradku nesmí mít problém se závažností vysoka nebo stredni" % w)
        current = (pn.get("v_praxi") or {}).get("verze")
        if current is None:
            warnings.append("%s: vysvětlení teď na webu není (skryté nebo zatím nevzniklo)" % w)
        elif item.get("verze") != current:
            warnings.append("%s: vysvětlení se od kontroly změnilo (verze %s, teď %s)" % (w, item.get("verze"), current))

    reason_keys = {d.get("klic") for d in bill.get("duvody", [])}
    for i, item in enumerate(sections["duvody_skore"], 1):
        w = "%s: důvod skóre %d" % (name, i)
        if not isinstance(item, dict):
            errors.append("%s: musí být objekt" % w)
            continue
        if item.get("klic") not in REASON_KEYS:
            errors.append("%s: klíč %r není důvod skóre" % (w, item.get("klic")))
        elif item.get("klic") not in reason_keys:
            warnings.append("%s: důvod %r teď mezi důvody skóre tisku není (skóre se od kontroly změnilo)" % (w, item.get("klic")))
        if item.get("verdikt") not in REASON_VERDICTS:
            errors.append("%s: „verdikt“ musí být sedi, nesedi nebo nelze_overit" % w)
        check_text(errors, w, item, "popis", max_len=1000)
        check_evidence(errors, warnings, w, item, ct, api, versions, required=item.get("verdikt") == "nesedi")

    for i, item in enumerate(sections["rozbor_ai"], 1):
        w = "%s: rozbor AI %d" % (name, i)
        if not isinstance(item, dict) or not (item.get("pn") is None or isinstance(item.get("pn"), int)):
            errors.append("%s: „pn“ musí být číslo PN nebo null (návrh zákona)" % w)
            continue
        if item.get("pn") is not None and (api.pn(item["pn"]) or {}).get("ct") != ct:
            errors.append("%s: PN %s v API neexistuje nebo nepatří k tisku %d" % (w, item["pn"], ct))
            continue
        if item.get("verdikt") not in VERDICTS:
            errors.append("%s: „verdikt“ musí být v_poradku, drobnost nebo chyba" % w)
        serious = check_problems(errors, warnings, w, item.get("problemy", []), ct, api, versions)
        if item.get("verdikt") == "chyba" and not serious:
            errors.append("%s: verdikt chyba potřebuje aspoň jeden problém se závažností vysoka nebo stredni" % w)
        analysis = (api.pn(item["pn"]) or {}).get("rozbor_ai") if item.get("pn") is not None else bill.get("rozbor_navrhu")
        check_ai_version(errors, warnings, w, item, (analysis or {}).get("verze"))

    for i, item in enumerate(sections["jine"], 1):
        w = "%s: jiné %d" % (name, i)
        if not isinstance(item, dict):
            errors.append("%s: musí být objekt" % w)
            continue
        check_text(errors, w, item, "popis", max_len=1000)
        check_evidence(errors, warnings, w, item, ct, api, versions, required=False)
    return errors, warnings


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


def self_test():
    """Test bez sítě: falešné API s jedním tiskem a jedním PN."""
    pn = {"cislo": 2569, "ct": 301, "texty": {"text_zmen": "V § 7 se slova „do 30 dnů“ nahrazují slovy „do 60 dnů“.",
                                             "oduvodneni": "Delší lhůta pomůže.", "prilozene_zneni": "", "dotcena_cast_navrhu": ""},
          "v_praxi": {"po": "Lhůta by byla 60 dnů a pokuta 500 000 Kč.", "verze": "2026-11-28 21:45:12"}, "rozbor_ai": {"citace": [], "verze": 2}}
    bill = {"ct": 301, "duvody": [{"klic": "deadline_cut"}], "kroky": [{"datum": "2026-11-26", "stav": "Pozměňovací návrhy", "akce": "změna lhůty pozmň. návrhu"}],
            "text_navrhu": "Čl. I", "rozbor_navrhu": None}
    api = Api(fetch=lambda params: {"pn": pn} if params.get("pn") == 2569 else ({"tisk": bill} if params.get("tisk") == 301 else None))
    good = {"verze_schematu": 1, "tisk": 301, "datum": "2026-11-29", "model": "test", "souhrn": "Test.",
            "vysvetleni": [{"pn": 2569, "verze": "2026-11-28 21:45:12", "verdikt": "chyba", "problemy": [
                {"pole": "po", "zavaznost": "vysoka", "popis": "Pokuta v textu změn není.", "doklad": "slova \"do 30 dnů\" nahrazují slovy",
                 "zdroj_dokladu": "pn:2569:text_zmen", "oprava": None}]}],
            "duvody_skore": [{"klic": "deadline_cut", "verdikt": "sedi", "popis": "Lhůta se měnila.", "doklad": "změna lhůty", "zdroj_dokladu": "tisk:kroky"}],
            "rozbor_ai": [{"pn": 2569, "verze": 2, "verdikt": "v_poradku", "problemy": []}]}
    bad = json.loads(json.dumps(good))
    bad["rozbor_ai"][0]["verze"] = "dva"
    bad["vysvetleni"][0]["problemy"][0]["doklad"] = "pokuta 1 000 000 Kč se ukládá"
    bad["duvody_skore"][0]["klic"] = "neexistuje"
    import tempfile
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        for name, data, expect_errors in (("301-2026-11-29-test.json", good, 0), ("301-2026-11-29-spatne.json", bad, 3)):
            path = os.path.join(tmp, name)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            errors, _ = validate(path, api)
            ok = len(errors) == expect_errors
            failures += 0 if ok else 1
            print(("OK   " if ok else "FAIL ") + name + ("" if ok else ": " + "; ".join(errors)))
        older = json.loads(json.dumps(good))
        older["rozbor_ai"][0]["verze"] = 1
        path = os.path.join(tmp, "301-2026-11-29-starsi.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(older, f, ensure_ascii=False)
        errors, warnings = validate(path, api)
        ok = not errors and any("rozbor se od kontroly změnil" in w for w in warnings)
        failures += 0 if ok else 1
        print(("OK   " if ok else "FAIL ") + "starší verze rozboru AI → varování")
        # úryvek z rozboru, který se od kontroly přegeneroval: rozhoduje verze, kterou kontrolor četl
        revisions = {"1": "Staré shrnutí s chybou."}
        with_history = Api(fetch=lambda params: ({"rozbor": {"pn": 2569, "ct": 301, "verze": params["rozbor_verze"],
                                                             "shrnuti": revisions[str(params["rozbor_verze"])]}}
                                                 if str(params["rozbor_verze"]) in revisions else None)
                           if "rozbor_verze" in params else api.fetch(params))
        for label, version, quote, server, expect_errors in (
                ("úryvek ze starší verze rozboru → varování", 1, "Staré shrnutí s chybou.", with_history, 0),
                ("úryvek, který ve starší verzi není → chyba", 1, "Vymyšlené shrnutí.", with_history, 1),
                ("verze, kterou historie nemá → chyba", 7, "Staré shrnutí s chybou.", with_history, 1),
                ("úryvek ze starší verze bez uvedené verze → chyba", None, "Staré shrnutí s chybou.", with_history, 1),
                ("server bez historie rozborů → chyba", 1, "Staré shrnutí s chybou.", api, 1)):
            cited = json.loads(json.dumps(good))
            cited["rozbor_ai"][0].update(verze=version, verdikt="chyba", problemy=[
                {"pole": "shrnuti", "zavaznost": "stredni", "popis": "Shrnutí nesedí.", "doklad": quote, "zdroj_dokladu": "pn:2569:rozbor_ai"}])
            path = os.path.join(tmp, "301-2026-11-29-citace.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cited, f, ensure_ascii=False)
            errors, warnings = validate(path, server)
            ok = len(errors) == expect_errors and (expect_errors > 0 or any("jen ve starší verzi rozboru" in w for w in warnings))
            failures += 0 if ok else 1
            print(("OK   " if ok else "FAIL ") + label + ("" if ok else ": " + "; ".join(errors + warnings)))
        pn["rozbor_ai"]["verze"] = None
        errors, warnings = validate(os.path.join(tmp, "301-2026-11-29-test.json"), api)
        pn["rozbor_ai"]["verze"] = 2
        ok = not errors and any("rozbor teď na webu není" in w for w in warnings)
        failures += 0 if ok else 1
        print(("OK   " if ok else "FAIL ") + "rozbor AI na webu bez verze → varování")
        copied_null = json.loads(json.dumps(good))
        copied_null["rozbor_ai"][0]["verze"] = None
        path = os.path.join(tmp, "301-2026-11-29-bez-verze.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(copied_null, f, ensure_ascii=False)
        errors, _ = validate(path, api)
        ok = not errors
        failures += 0 if ok else 1
        print(("OK   " if ok else "FAIL ") + "opsaná verze null → bez chyby")
        # důvod skóre, který tisk mezitím ztratil: sloučená kontrola při opakovaném ověření jen varuje
        gone = json.loads(json.dumps(good))
        gone["duvody_skore"][0].update(klic="short_gap", doklad="Mezi rozesláním souhrnu a 3. čtením jen 5 dní", zdroj_dokladu="tisk:duvody")
        path = os.path.join(tmp, "301-2026-11-29-zmizely.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(gone, f, ensure_ascii=False)
        errors, warnings = validate(path, api)
        ok = (not errors and any("teď mezi důvody skóre tisku není" in w for w in warnings)
              and any("úryvek už v důvodech skóre není" in w for w in warnings))
        failures += 0 if ok else 1
        print(("OK   " if ok else "FAIL ") + "důvod skóre, který tisku zmizel → varování" + ("" if ok else ": " + "; ".join(errors + warnings)))
        errors, _ = validate(os.path.join(tmp, "Spatny nazev.json"), api)
        ok = len(errors) == 1
        failures += 0 if ok else 1
        print(("OK   " if ok else "FAIL ") + "špatný název souboru")
    error = utf8_output_check(os.path.abspath(__file__))
    failures += 1 if error else 0
    print(("FAIL " if error else "OK   ") + "výstup v UTF-8 i v konzoli Windows" + (": " + error if error else ""))
    error = isolation_check()
    failures += 1 if error else 0
    print(("FAIL " if error else "OK   ") + "podproces testu nenačte modul podstrčený vedle skriptu" + (": " + error if error else ""))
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
    files = argv[1:]
    if not files:
        print(__doc__)
        return 2
    api = Api()
    failed = False
    for path in files:
        try:
            errors, warnings = validate(path, api)
        except RuntimeError as ex:
            errors, warnings = ["%s: nelze ověřit, %s" % (os.path.basename(path), ex)], []
        for w in warnings:
            print("VAROVÁNÍ " + w)
        for e in errors:
            print("CHYBA " + e)
        if errors:
            failed = True
        else:
            print("OK %s" % os.path.basename(path))
    return 1 if failed else 0


if __name__ == "__main__":
    use_utf8_output()
    sys.exit(main(sys.argv))
