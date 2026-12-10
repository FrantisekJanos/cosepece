"""Kontrola karty a popisku od modelu, než se video vyrenderuje (pravidla obsahu z runbooku)."""
from __future__ import annotations

import re
import unicodedata

from .. import attribution
from ..card import Card
from ..enqueue import CAPTION_LIMIT
from .formats import PN_V2_FORMATS, PN_V2_TEMPLATE, STOPA

CLOSING = "Hodnotíme postup, ne politický obsah."
V2_REQUIRED = ("ct", "nazev", "faze", "score", "title", "perex", "quote", "quote_source", "reasons")
V3_REQUIRED = V2_REQUIRED[:6] + ("reasons", "format", "hook", "zdroje")
# pole, která Card.from_json vyžaduje; smí být prázdná (v3 citaci nemusí mít)
PRESENT = ("verified", "quote", "quote_source")
# bezpečné zóny na výšku (Instagram): 150 px nahoře, 340 px dole, 60 px po stranách
SAFE = {"top": 150, "bottom": 1920 - 340, "left": 60, "right": 1020}


def _empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or value in ([], {})


def _v3_block(card: dict, fmt: str) -> list[str]:
    block = card.get(fmt)
    if not isinstance(block, dict) or not block:
        return [f"chybí blok formátu {fmt!r}"]
    errs: list[str] = []
    if fmt == "cesta" and _empty(block.get("kroky")):
        errs.append("cesta: chybí kroky")
    if fmt == "pn" and _empty(block.get("count")):
        errs.append("pn: chybí count")
    if fmt == "zmena":
        # body bez citace vynechá normalizace (normalize.py); chyba je až bez jediné citace
        body = block.get("body") or []
        if not body:
            errs.append("zmena: chybí body")
        elif all(_empty(b.get("citace")) for b in body):
            errs.append("zmena: žádný bod nemá citaci")
        for i, b in enumerate(body, 1):
            if _empty(b.get("zdroj")):
                errs.append(f"zmena: bod {i} nemá zdroj")
        proc = block.get("proc")
        if isinstance(proc, dict) and not _empty(proc.get("text")):
            # „Co uvádí důvodová zpráva“: jen obsah důvodové zprávy, ne úvodní slovo ani „podle předkladatelů“
            if not str(proc.get("zdroj") or "").strip().lower().startswith("důvodová zpráva"):
                errs.append("zmena: proc smí vycházet jen z důvodové zprávy (zdroj „důvodová zpráva k tisku N“); "
                            "jinak blok proc vynech")
    if fmt == "rozprava":
        for side in ("pro", "namitky", "odpovedi"):
            for i, b in enumerate((block.get(side) or {}).get("body") or [], 1):
                if _empty(b.get("url")):
                    errs.append(f"rozprava: {side} bod {i} nemá url")
                for key in ("klic", "recnik", "datum"):
                    if _empty(b.get(key)):
                        errs.append(f"rozprava: {side} bod {i} nemá {key} (projev, ze kterého bod je)")
                if not _empty(b.get("datum")) and not DAY.match(str(b.get("datum"))):
                    errs.append(f"rozprava: {side} bod {i} má datum {b.get('datum')!r}, má být RRRR-MM-DD")
    return errs


DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STENO_URL = re.compile(r"^https://www\.psp\.cz/eknih/\d{4}ps/stenprot/\d{3}schuz/s\d+\.htm(#r\d+)?$")


def _speech_errors(card: dict, autopilot: bool = False) -> list[str]:
    """Pole `citace_projevu` (projevy, ze kterých vychází text karty nebo popisku): povinná pole, odkaz na
    stenozáznam psp.cz, datum RRRR-MM-DD, u doslovné citace text. Autopilot smí citovat jen autorizovaný projev
    (rozhodnutí majitele 2026-11-28: neautorizovaný záznam se po autorizaci může změnit)."""
    rows = card.get("citace_projevu")
    if rows is None:
        return []
    if not isinstance(rows, list):
        return ["citace_projevu musí být seznam"]
    errs: list[str] = []
    for i, sp in enumerate(rows, 1):
        if not isinstance(sp, dict):
            errs.append(f"citace_projevu {i}: není objekt")
            continue
        for key in ("klic", "recnik", "datum", "url"):
            if _empty(sp.get(key)):
                errs.append(f"citace_projevu {i}: chybí {key}")
        if not _empty(sp.get("url")) and not STENO_URL.match(str(sp["url"])):
            errs.append(f"citace_projevu {i}: url {sp['url']!r} není odkaz na stenozáznam psp.cz")
        if not _empty(sp.get("datum")) and not DAY.match(str(sp["datum"])):
            errs.append(f"citace_projevu {i}: datum {sp['datum']!r}, má být RRRR-MM-DD")
        for key in ("autorizovano", "doslovne"):
            if not isinstance(sp.get(key), bool):
                errs.append(f"citace_projevu {i}: {key} musí být true nebo false")
        if sp.get("doslovne") is True and _empty(sp.get("text")):
            errs.append(f"citace_projevu {i}: doslovná citace bez textu (cituj nalezeny_text z over_citaci)")
        if autopilot and sp.get("autorizovano") is not True:
            errs.append(f"citace_projevu {i}: autopilot smí citovat jen autorizovaný projev; neautorizovaný "
                        "projev a text z něj z karty i popisku vynech")
    return errs


# příběh jednoho PN (template_pn_v1): blok pribeh místo hook
PRIBEH_REQUIRED = V2_REQUIRED[:6] + ("reasons", "format", "pribeh")
PN_STATES = ("prijat", "castecne", "zamitnut", "ceka", "nehlasovatelny", "nezaznel")
DECIDED = ("prijat", "castecne", "zamitnut")
VOTE_URL = re.compile(r"^https://www\.psp\.cz/sqw/hlasy\.sqw\?g=\d+$")


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _pribeh_block(card: dict, focus_pn: list[int] | None, focus_info: list[dict] | None) -> list[str]:
    """Pravidla šablony template_pn_v1 (scenar.md): PN je zadaný, změna jen s doslovnou citací a zdrojem,
    znaky se zdrojem a hodnocení AI označené, verdikt přijat / zamítnut jen s hlasováním s počty a odkazem
    na psp.cz a stavem ze serveru, dopad bez štítku AI jen se zdrojem."""
    p = card.get("pribeh")
    if not isinstance(p, dict) or not p:
        return []  # chybějící pole hlásí kontrola povinných polí
    errs: list[str] = []
    if focus_pn and len(focus_pn) == 1 and str(p.get("cislo")) != str(focus_pn[0]):
        errs.append(f"pribeh: cislo {p.get('cislo')!r}, zadání PN {focus_pn[0]}")
    autor = p.get("autor")
    if not isinstance(autor, dict) or _empty(autor.get("jmeno")):
        errs.append("pribeh: chybí autor.jmeno")
    co = p.get("co")
    if not isinstance(co, dict):
        errs.append("pribeh: chybí co (co PN mění, s doslovnou citací)")
    else:
        for key, what in (("citace", "doslovnou citaci z textu PN"), ("zdroj", "zdroj citace"),
                          ("po", "znění po PN")):
            if _empty(co.get(key)):
                errs.append(f"pribeh: co nemá {what} ({key})")
    for i, sign in enumerate(p.get("znaky") or [], 1):
        if not isinstance(sign, dict):
            errs.append(f"pribeh: znak {i} není objekt")
            continue
        if _empty(sign.get("zdroj")):
            errs.append(f"pribeh: znak {i} nemá zdroj")
        if sign.get("typ") == "ai" and sign.get("ai") is not True:
            errs.append(f"pribeh: znak {i} je hodnocení AI bez štítku (ai: true)")
    v = p.get("vysledek")
    if v is not None:
        stav = v.get("stav") if isinstance(v, dict) else None
        if stav not in PN_STATES:
            errs.append(f"pribeh: neznámý stav výsledku {stav!r}")
        elif stav in DECIDED:
            votes = [h for h in v.get("hlasovani") or [] if isinstance(h, dict)
                     and isinstance(h.get("url"), str) and VOTE_URL.match(h["url"])
                     and _number(h.get("pro")) and _number(h.get("proti"))]
            if not votes:
                errs.append(f"pribeh: verdikt {stav!r} bez hlasování s počty a odkazem na psp.cz")
        server = next((i for i in focus_info or [] if isinstance(i, dict) and "vysledek" in i
                       and str(i.get("cislo")) == str(p.get("cislo"))), None)
        if server is not None and stav in PN_STATES:
            srv = server["vysledek"].get("stav") if isinstance(server["vysledek"], dict) else None
            if stav != srv and not (srv not in PN_STATES and stav == "ceka"):
                errs.append(f"pribeh: stav výsledku {stav!r}, server uvádí {srv!r}")
    d = p.get("dopad")
    if isinstance(d, dict) and not _empty(d.get("text")) and d.get("ai") is False and _empty(d.get("zdroj")):
        errs.append("pribeh: dopad bez štítku AI nemá zdroj")
    return errs


# --- legislativní stopa (formát stopa, šablona template_pn_v2; návrh reels-iterace-2026-12, oddíl 3.1) ---
# Pevné texty a pojistky sdílí normalizace (normalize.py je importuje odtud, validate normalize neimportuje).

# věta o zákonu 168/2025 Sb. (05-zakon-168-2025.md, „Věta pro video“): konstanta, model ji nepíše
ZAKON_VETA = "Zákon o regulaci lobbování ukládá poslanci uvést v odůvodnění pozměňovacího návrhu, kdo k němu lobboval."
# právní formy subjektů v citaci podnětu (rozhodnutí 1); nadace, komora a svaz stojí před názvem
LEGAL_FORMS = ("s.r.o.", "a.s.", "k.s.", "v.o.s.", "z.s.", "z.ú.", "o.p.s.", "s.p.", "SE", "družstvo", "nadace",
               "komora", "svaz")
# právní formy za názvem (LEGAL_FORMS bez nadace, komory a svazu) i v typografii s mezerami („s. r. o.“, „a. s.“)
_SUFFIX_FORMS = "|".join(r"\.\s?".join(re.escape(p) for p in f.rstrip(".").split(".")) + r"\."
                         if "." in f else re.escape(f) for f in LEGAL_FORMS[:10])
_UP = attribution.UPPER
_LOW = "a-záčďéěíňóřšťúůýž"
# slova, která do názvu subjektu nepatří (konec předchozí vazby nebo slovesa věty o podnětu): „a to
# prostřednictvím“, „v zájmu“, „který jednal“, „připravila a předala“…
_NAME_STOP = (r"(?:prostřednictvím|zájmu|to|kter\w*|jenž|jež|společnost\w*|subjekt\w*|poskyt\w*|předal\w*|předá\w*|"
              r"připrav\w*|zpracov\w*|vypracov\w*|jedna\w*|navrh\w*|doporuč\w*|podal\w*|dodal\w*|uvád\w*|uved\w*|"
              r"dal[aiy]?|byl\w*|je|jsou|lobb\w*)(?![\w-])")
_CAP_WORD = rf"[{_UP}0-9][^\s,„“]*"
_LOW_WORD = rf"(?:&|(?!{_NAME_STOP})[{_LOW}][^\s,„“]*)"
# zkratka státu: smí zakončit název („Svaz výrobců a dovozců vzorků ČR, z.s.“), sama firmu netvoří
_STATE = r"(?:ČR|SR|ČSR|ČSSR|ČSFR|CZ)(?![\w-])"
# subjekt s právní formou za názvem: název začíná slovem s velkým písmenem (nebo číslicí), za ním další taková
# slova, pak nejvýš 4 slova s malým písmenem („Příklad stavební“, „Asociace zkušebních výrobců“, „PŘÍKLAD a syn“)
# a nakonec smí stát zkratka státu; jiné slovo s velkým písmenem po malém nový název nezačne v témže (tak se název
# neprotáhne na začátek věty). Zkratkou státu název nezačíná. Čárka smí stát jen těsně před právní formou.
# Skupina 1 = název i s právní formou („Příklad, s.r.o.“, „Vzor k.s.“), „společnost“ před názvem do ní nepatří.
# Právní formu „SE“ v řádku psaném celý velkými písmeny vyřadí až _subject_matches („…, KTERÝM SE MĚNÍ…“).
STOPA_SUBJECT = (rf"(?:(?i:společnost)\w*\s+)?((?<![\w-])(?!{_STATE}){_CAP_WORD}(?:\s+{_CAP_WORD})*"
                 rf"(?:\s+{_LOW_WORD}){{0,4}}(?:\s+{_STATE})?,?\s+(?:{_SUFFIX_FORMS}))(?!\w)")
_SUBJECT_TAIL = re.compile(rf",?\s+(?:{_SUFFIX_FORMS})$")
_STATE_TAIL = re.compile(rf"\s+{_STATE}$")
_SE_FORM = re.compile(r"\sSE$")
# akademické tituly: tečka za nimi (stejně jako za zkratkou) větu v textu dokumentu nekončí
_TITLES = {"ing", "mgr", "judr", "phdr", "mudr", "rndr", "paeddr", "thdr", "mvdr", "bc", "doc", "prof", "dr", "arch",
           "csc", "phd"}
_LEGAL_END = re.compile(rf"(?<![\w-])(?:{_SUFFIX_FORMS})$")
STOPA_QUOTE_MAX = 260  # nejdelší citace podnětu (jinak režim obecne)
# strop textu dokumentu a textu změn cílového PN v claimu (ReelJobs::TEXT_MAX): text této délky server oříznul,
# citace, která v něm není, je chyba dat (předpona „data:“), ne chyba modelu (nález 5)
SERVER_TEXT_MAX = 20000
STOPA_TITLE_MAX = 60
STOPA_CO_MENI_MAX = 110
STOPA_GAP = " […], "  # vynechaná fyzická osoba mezi částmi citace (jako GAP v reel.js)
STOPA_REQUIRED = ("ct", "nazev", "faze", "score", "title", "perex", "reasons", "format", "stopa", "zdroje")
PN_V2_REQUIRED = V2_REQUIRED[:6] + ("reasons", "format")
# odstup dnů a zpoždění: zákon lhůtu nestanoví, video ji neuvádí (05-zakon-168-2025.md, posudek D5). Jen počet
# dní („12 dní“, „po 3 dnech“), ne datum („dne 7. 12.“) ani „dnes“; z „dodatečn…“ jen příslovce „dodatečně“
# („dodatečné daňové přiznání“ je obsah PN, ne odstup; R18)
_DELAY = re.compile(r"\d+\s*(?:den|dn[ůuyi]|dní|dnech|dnem|dnům)(?!\w)|(?<!\w)(?:pozdě|opožděn)\w*"
                    r"|(?<!\w)dodatečně(?!\w)|(?<!\w)až\s+po(?!\w)", re.IGNORECASE)
# „lobbista“, „lobboval“ o subjektu z textu: registr lobbistů nikdo neověřil, jen pevná věta o zákonu
_LOBBY = re.compile(r"lobb\w*", re.IGNORECASE)
# fyzická osoba v citaci podnětu: oslovení nebo akademický titul
_ADDRESS = re.compile(r"(?<!\w)(?:pan|pana|panu|panem|paní)(?!\w)|(?<!\w)(?:Ing|Mgr|JUDr|Bc|PhDr|MUDr|doc|prof)\.",
                      re.IGNORECASE)
# dvě slova s velkým písmenem po sobě (jméno a příjmení); v pořádku jen uvnitř názvu subjektu s právní formou
_CAPS_PAIR = re.compile(rf"(?<![\w-])(?=([{_UP}][\w-]*\s+[{_UP}][\w-]*))")
_HASHTAG = re.compile(r"#(\w+)")


def _subject_matches(text: str) -> list[re.Match]:
    """Shody STOPA_SUBJECT v textu; právní forma „SE“ platí jen v řádku, který není psaný celý velkými písmeny
    (nadpis „…ZÁKONA, KTERÝM SE MĚNÍ…“ subjekt nemá)."""
    out: list[re.Match] = []
    for m in re.finditer(STOPA_SUBJECT, text if isinstance(text, str) else ""):
        if _SE_FORM.search(m.group(1)):
            end = text.find("\n", m.end())
            line = text[text.rfind("\n", 0, m.start()) + 1:end if end >= 0 else len(text)]
            if not re.search(f"[{_LOW}]", line):
                continue
        out.append(m)
    return out


def stopa_subjects(texts: list[str]) -> list[str]:
    """Subjekty s právní formou za názvem (STOPA_SUBJECT, _subject_matches) v textech, bez opakování, v pořadí
    výskytu."""
    found: list[str] = []
    for text in texts:
        for m in _subject_matches(text):
            if m.group(1) not in found:
                found.append(m.group(1))
    return found


def stopa_firms(texts: list[str]) -> list[str]:
    """Názvy firem bez právní formy a bez zkratky státu na konci („Příklad“, „Vzor“, „Svaz výrobců a dovozců
    vzorků“) ze subjektů v textech (části citace, věta podnětu z textu dokumentu, viz stopa_firm_texts)."""
    out: list[str] = []
    for subject in stopa_subjects(texts):
        core = _STATE_TAIL.sub("", _SUBJECT_TAIL.sub("", subject).strip()).strip()
        if core and not re.fullmatch(_STATE, core) and core not in out:
            out.append(core)
    return out


def doc_sentences(text: str) -> list[str]:
    """Věty textu dokumentu: konec věty je . ! ? před mezerou a velkým písmenem (nebo „) a nový řádek; ne za
    zkratkou, titulem ani jedním písmenem („č. 9701“, „Ing. Jana“, „J. Vzorového“), za právní formou ano
    („…Příklad, s.r.o. Tento postup…“)."""
    out: list[str] = []
    start = 0
    for m in re.finditer(rf"(?<=[.!?])\s+(?=[{_UP}„])|\n+", text if isinstance(text, str) else ""):
        before = text[start:m.start()]
        if not m.group().startswith("\n") and not _LEGAL_END.search(before):
            word = re.search(r"(\w+)\.$", before)
            if word and not word.group(1).isdigit() and (len(word.group(1)) == 1 or word.group(1).lower()
                                                          in attribution.ABBREV | _TITLES):
                continue
        if before.strip():
            out.append(before)
        start = m.end()
    if isinstance(text, str) and text[start:].strip():
        out.append(text[start:])
    return out


def stopa_firm_texts(parts: list[str], info: dict | None) -> list[str]:
    """Texty, ze kterých se berou názvy firem (rozhodnutí 1, nález 9): části citace podnětu od modelu a věta
    podnětu z textu dokumentu, tj. věta s odkazem na cílový PN (`k_pn.cislo` ze serveru) a se subjektem
    s právní formou. Když taková věta není, věty se dvěma subjekty s právní formou (věta podnětu jmenuje
    oba). Nadpis ani jiné věty dokumentu se neberou."""
    text = info.get("text_dokumentu") if isinstance(info, dict) else None
    target = info.get("k_pn") if isinstance(info, dict) else None
    cislo = target.get("cislo") if isinstance(target, dict) else None
    sentences = doc_sentences(text) if isinstance(text, str) else []
    hits = [s for s in sentences if cislo is not None and re.search(rf"(?<!\d){re.escape(str(cislo))}(?!\d)", s)
            and stopa_subjects([s])]
    if not hits:
        hits = [s for s in sentences if len(stopa_subjects([s])) >= 2]
    return [p for p in parts if isinstance(p, str)] + hits


def fold(text: str) -> str:
    """Pro porovnání s hashtagem: bez diakritiky, mezer a interpunkce, malá písmena („Příklad s.r.o.“ → „prikladsro“)."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", "", plain).casefold()


def firm_in(text: str, core: str, ignore_case: bool = True) -> bool:
    """Stojí název firmy v textu jako samostatný výraz (výchozí bez ohledu na velikost písmen; v doslovné citaci
    s `ignore_case=False`, kde má firma velikost písmen z dokumentu)?"""
    name = r"\s+".join(re.escape(part) for part in core.split())
    flags = re.IGNORECASE if ignore_case else 0
    return bool(name) and re.search(rf"(?<!\w){name}(?!\w)", text, flags) is not None


def stopa_info(block: dict, focus_info: list[dict] | None) -> dict | None:
    """Údaje serveru o dokumentu stopa: položka claimu se stejným číslem jako `stopa.cislo`, jinak jediná položka."""
    items = [i for i in focus_info or [] if isinstance(i, dict)]
    cislo = block.get("cislo") if isinstance(block, dict) else None
    hit = next((i for i in items if cislo is not None and str(i.get("cislo")) == str(cislo)), None)
    return hit if hit is not None else (items[0] if len(items) == 1 else None)


def _stopa_parts(block: dict) -> list[str]:
    podnet = block.get("podnet") if isinstance(block.get("podnet"), dict) else {}
    casti = podnet.get("casti") if isinstance(podnet.get("casti"), list) else []
    return [x for x in casti if isinstance(x, str) and x.strip()]


def _stopa_free(card: dict, text: str, firms: list[str]) -> str:
    """Text popisku bez pevné věty o zákonu, bez doslovných citací z karty (cílový PN, části podnětu; ověřené jako
    v attribution) a bez hashtagů: zbude jen volný text modelu. Citace s názvem firmy se vyřízne, jen když obsahuje
    oba subjekty s právní formou (rozhodnutí 1); dílčí citace s jedním subjektem zůstane a kontrola firmy ji uvidí."""
    text = text.replace(ZAKON_VETA, " ")
    docs = attribution._split_docs(attribution._doc_quotes(card))

    def cut(m: re.Match) -> str:
        inner = m.group(1) if m.group(1) is not None else m.group(2)
        if not attribution._in_docs(inner, docs):
            return m.group(0)
        if any(firm_in(inner, core, ignore_case=False) for core in firms) and len(stopa_subjects([inner])) < 2:
            return m.group(0)
        return " "
    return _HASHTAG.sub(" ", attribution.QUOTE.sub(cut, text))


# vynechané místo mezi částmi citace podnětu (jméno fyzické osoby): nejvýš tolik slov a bez záporu
STOPA_GAP_WORDS = 6
_NEGATIONS = ("ne", "nikoli", "nikoliv", "není", "nejde", "bez")


def _norm_map(text: str) -> tuple[str, list[int]]:
    """Text sjednocený jako attribution._norm (bez uvozovek, mezery po jedné, malá písmena; konce se neořezávají)
    a ke každému znaku výsledku jeho pozice v původním textu."""
    out: list[str] = []
    pos: list[int] = []
    space = False
    for i, ch in enumerate(text):
        if attribution.QUOTE_CHARS.match(ch):
            continue
        if ch.isspace():
            space = bool(out)
            continue
        if space:
            out.append(" ")
            pos.append(i)
            space = False
        for c in ch.casefold():
            out.append(c)
            pos.append(i)
    return "".join(out), pos


def _legal_form_in(text: str) -> str | None:
    """Subjekt s právní formou nebo samotná právní forma za názvem v textu (pro vynechané místo citace)."""
    subject = next(iter(_subject_matches(text)), None)
    if subject is not None:
        return subject.group(1)
    bare = re.search(rf"(?<![\w-])(?:{_SUFFIX_FORMS})(?!\w)", text)
    if bare and not (bare.group() == "SE" and not re.search(f"[{_LOW}]", text)):
        return bare.group()
    return None


def _gap_words(gap: str) -> int:
    """Počet slov vynechaného místa (bez samotné interpunkce)."""
    return len([w for w in gap.split() if re.search(r"\w", w)])


def _gap_problem(gap: str, original: str) -> str | None:
    """Proč vynechané místo mezi dvěma částmi citace neprojde (gap sjednocený, original jako v textu); None = projde.
    Vynechat smí jen jméno fyzické osoby: krátký úsek bez záporu a bez firmy (konec věty vyloučí už dělení na věty)."""
    words = _gap_words(gap)
    if words > STOPA_GAP_WORDS:
        return f"vynechané místo má {words} slov, nejvýš {STOPA_GAP_WORDS}"
    negation = next((w for w in re.findall(r"\w+", gap) if w in _NEGATIONS), None)
    if negation:
        return f"ve vynechaném místě stojí zápor „{negation}“"
    firm = _legal_form_in(original)
    if firm:
        return f"ve vynechaném místě stojí firma s právní formou („{firm}“)"
    return None


def _parts_order_problem(parts: list[str], text: str) -> str | None:
    """Stojí části citace podnětu v textu dokumentu v daném pořadí v téže větě (doc_sentences) a vynechané místo
    mezi sousedními částmi projde _gap_problem? None = ano, jinak důvod pro chybu (nejdál dosažená dvojice částí).
    Výsledek pro (část, konec předchozí části) se pamatuje: opakující se text nevede ke zkoušení všech přiřazení."""
    targets = [attribution._norm(p) for p in parts]
    best = [0, "části nestojí v téže větě textu dokumentu"]  # [dvojice částí, důvod]

    def note(k: int, reason: str) -> None:
        if k > best[0]:
            best[:] = [k, reason]

    for sentence in doc_sentences(text):
        norm, pos = _norm_map(sentence)
        found = [[s for s in attribution._occurrences(norm, t) if t and attribution._bounded(norm, s, s + len(t))]
                 for t in targets]
        seen: dict[tuple[int, int], bool] = {}

        def place(k: int, end: int) -> bool:
            if k == len(targets):
                return True
            if (k, end) in seen:
                return seen[(k, end)]
            ok = False
            later = [s for s in found[k] if k == 0 or s >= end]
            if k > 0 and not later:
                note(k, f"část {k + 1} nestojí v téže větě za částí {k}")
            for s in later:
                if k > 0:
                    reason = _gap_problem(norm[end:s], sentence[pos[end - 1] + 1:pos[s]])
                    if reason:
                        note(k, f"mezi částí {k} a {k + 1}: {reason}")
                        if _gap_words(norm[end:s]) > STOPA_GAP_WORDS:
                            break  # další výskyty stojí ještě dál
                        continue
                if place(k + 1, s + len(targets[k])):
                    ok = True
                    break
            seen[(k, end)] = ok
            return ok

        if place(0, 0):
            return None
    return best[1]


def _stopa_quote_errors(parts: list[str], info: dict | None) -> list[str]:
    """Části citace podnětu: oba subjekty s právní formou, strop délky, doslovnost proti textu dokumentu ze serveru
    (bez textu = chybí data), aspoň 3 slova, bez oslovení, titulu a jména fyzické osoby. Části stojí v textu po sobě
    v téže větě a vynechat smí jen krátké místo bez záporu a firmy (jméno fyzické osoby, nález 3)."""
    errs: list[str] = []
    if len(stopa_subjects(parts)) < 2:
        errs.append("stopa: režim citace potřebuje v částech citace aspoň 2 subjekty s právní formou "
                    f"({', '.join(LEGAL_FORMS[:10])}); jinak režim obecne")
    joined = STOPA_GAP.join(parts)
    if len(joined) > STOPA_QUOTE_MAX:
        errs.append(f"stopa: citace podnětu má {len(joined)} znaků, strop je {STOPA_QUOTE_MAX} (jinak režim obecne)")
    text = info.get("text_dokumentu") if isinstance(info, dict) else None
    docs = attribution._split_docs([text]) if isinstance(text, str) and text.strip() else None
    if docs is None:
        errs.append("data: stopa: text dokumentu chybí, části citace nejde ověřit")
    missing = False
    truncated = isinstance(text, str) and len(text) >= SERVER_TEXT_MAX
    for i, part in enumerate(parts, 1):
        if len(part.split()) < attribution.MIN_PART_WORDS:
            errs.append(f"stopa: část citace {i} má méně než {attribution.MIN_PART_WORDS} slova")
        if docs is not None and not attribution._in_docs(part, docs):
            missing = True
            errs.append(f"data: stopa: část citace {i} není v textu dokumentu ze serveru (text je oříznutý na "
                        f"{SERVER_TEXT_MAX} znaků)" if truncated
                        else f"stopa: část citace {i} není doslova v textu dokumentu")
        address = _ADDRESS.search(part)
        if address:
            errs.append(f"stopa: část citace {i} obsahuje oslovení nebo titul („{address.group()}“): jméno fyzické "
                        "osoby vynech, citaci rozděl na části před ním a za ním")
        spans = [m.span(1) for m in _subject_matches(part)]
        for m in _CAPS_PAIR.finditer(part):
            start, end = m.span(1)
            if not any(s <= start and end <= e for s, e in spans):
                errs.append(f"stopa: část citace {i} obsahuje jméno bez právní formy („{m.group(1)}“): fyzickou "
                            "osobu vynech, citaci rozděl na části před ní a za ní")
                break
    if docs is not None and not missing and len(parts) > 1:
        problem = _parts_order_problem(parts, text)
        if problem:
            errs.append(f"stopa: části citace podnětu nestojí v textu dokumentu po sobě v jedné větě ({problem}): "
                        "části piš v pořadí textu, vynechat smí jen jméno fyzické osoby (nejvýš "
                        f"{STOPA_GAP_WORDS} slov, bez záporu a bez firmy)")
    return errs


def _stopa_word_errors(card: dict, caption: str, block: dict, info: dict | None) -> list[str]:
    """Zákazy slov (posudek D5, rozhodnutí 1): odstup dnů a zpoždění, „lobb…“ mimo pevnou větu a doslovnou citaci,
    hashtag #lobbing, název firmy mimo doslovnou citaci s oběma subjekty v dalších odstavcích popisku."""
    errs: list[str] = []
    k = block.get("k_pn") if isinstance(block.get("k_pn"), dict) else {}
    # firmy z částí citace a z věty podnětu v textu dokumentu (stopa_firm_texts)
    firms = stopa_firms(stopa_firm_texts(_stopa_parts(block), info))
    texts = [("titulek", card.get("title")), ("perex", card.get("perex")), ("k_pn.co_meni", k.get("co_meni")),
             ("popisek", _stopa_free(card, caption, firms))]
    texts = [(where, t) for where, t in texts if isinstance(t, str) and t.strip()]
    for where, t in texts:
        delay = _DELAY.search(t)
        if delay:
            errs.append(f"stopa: {where} uvádí odstup nebo zpoždění („{delay.group()}“): legislativní stopa lhůtu, "
                        "počet dní ani „pozdě“ neuvádí (zákon lhůtu nestanoví)")
        lobby = _LOBBY.search(t)
        if lobby:
            errs.append(f"stopa: {where} obsahuje „{lobby.group()}“: o subjektu z textu se „lobbista“ ani „lobboval“ "
                        "nepíše, o zákonu jen pevná věta (doplní ji systém)")
    tags = _HASHTAG.findall(caption)
    for tag in tags:
        if tag.casefold() == "lobbing":
            errs.append("stopa: hashtag #lobbing se u legislativní stopy nepoužívá")
        elif _LOBBY.search(tag):
            errs.append(f"stopa: hashtag #{tag} obsahuje „lobb…“: u legislativní stopy se nepoužívá")
    # firma jen v doslovné citaci s oběma subjekty, nikdy v titulku, kotvě, hashtagu ani v prvním odstavci popisku
    # (rozhodnutí 1)
    paras = re.split(r"\n[ \t\r]*\n", caption, maxsplit=1) if caption else [""]
    places = [("titulek", card.get("title")), ("perex", card.get("perex")), ("k_pn.co_meni", k.get("co_meni")),
              ("první odstavec popisku", paras[0]),
              ("popisek mimo doslovnou citaci", _stopa_free(card, paras[1], firms) if len(paras) > 1 else "")]
    for core in firms:
        for where, t in places:
            if isinstance(t, str) and firm_in(t, core):
                errs.append(f"stopa: název firmy „{core}“ ({where}): firma smí jen do doslovné citace s oběma "
                            "subjekty, ne do titulku, perexu, shrnutí ani prvního odstavce popisku")
        for tag in tags:
            if fold(core) and fold(core) in fold(tag):
                errs.append(f"stopa: název firmy „{core}“ (hashtag #{tag}): firma do hashtagu nepatří")
    return errs


def _stopa_block(card: dict, caption: str, focus_info: list[dict] | None) -> list[str]:
    """Pravidla formátu stopa (návrh 3.1, posudek D5 a D12): informace, ne nález (bez důvodů skóre), pole modelu
    v limitech, doslovné citace ověřené proti textům ze serveru, firma jen v citaci s oběma subjekty, fyzická osoba
    vynechaná, věta o zákonu pevná. Chyby, které znamenají chybějící data (citaci nejde ověřit), mají předponu
    „data:“ (Task 13 podle ní pozná scenar_data)."""
    d = card.get("stopa")
    if not isinstance(d, dict) or not d:
        return []  # chybějící blok hlásí kontrola povinných polí
    errs: list[str] = []
    info = stopa_info(d, focus_info)
    if card.get("reasons"):
        errs.append("stopa: reasons musí být prázdné (legislativní stopa je informace, ne nález; bez razítek)")
    if card.get("score") != 0:
        errs.append(f"stopa: score {card.get('score')!r}, má být 0 (stopa skóre tisku nenese)")
    if info is not None and str(d.get("cislo")) != str(info.get("cislo")):
        errs.append(f"stopa: cislo {d.get('cislo')!r}, zadání PN {info.get('cislo')}")
    title = card.get("title")
    if isinstance(title, str) and len(title) > STOPA_TITLE_MAX:
        errs.append(f"stopa: titulek má {len(title)} znaků, limit je {STOPA_TITLE_MAX}")
    # cílový PN ze serveru (claim k_pn): bez něj stopa nemá co ukázat ani podle čeho ověřit citaci; chybějící data,
    # úloha skončí bez videa (formats.story_variant ji kvůli rámování #168 nepošle do příběhu PN)
    target = info.get("k_pn") if isinstance(info, dict) else None
    if not isinstance(target, dict):
        errs.append("data: stopa: server neposlal cílový PN (k_pn), video ke stopě bez něj nevznikne")
    k = d.get("k_pn")
    if not isinstance(k, dict):
        errs.append("stopa: chybí k_pn (PN, ke kterému dokument patří)")
        k = {}
    for key, what in (("co_meni", "jedna věta, co cílový PN mění"), ("citace", "doslovná citace z textu cílového PN"),
                      ("zdroj", "zdroj citace cílového PN")):
        if _empty(k.get(key)):
            errs.append(f"stopa: chybí k_pn.{key} ({what})")
    if isinstance(k.get("co_meni"), str) and len(k["co_meni"]) > STOPA_CO_MENI_MAX:
        errs.append(f"stopa: k_pn.co_meni má {len(k['co_meni'])} znaků, limit je {STOPA_CO_MENI_MAX}")
    if not _empty(k.get("citace")) and isinstance(target, dict):
        text_zmen = target.get("text_zmen")
        if not (isinstance(text_zmen, str) and text_zmen.strip()
                and attribution._in_docs(str(k["citace"]), attribution._split_docs([text_zmen]))):
            errs.append("data: stopa: citace cílového PN není doslova v jeho textu"
                        + (f" (text ze serveru je oříznutý na {SERVER_TEXT_MAX} znaků)"
                           if isinstance(text_zmen, str) and len(text_zmen) >= SERVER_TEXT_MAX else ""))
    podnet = d.get("podnet") if isinstance(d.get("podnet"), dict) else {}
    if _empty(podnet.get("zdroj")):
        errs.append("stopa: chybí podnet.zdroj (odkud citace podnětu je)")
    parts = _stopa_parts(d)
    if podnet.get("rezim") == "citace":
        errs += (_stopa_quote_errors(parts, info) if parts
                 else ["stopa: režim citace bez částí citace (podnet.casti)"])
    elif podnet.get("rezim") == "obecne":
        if parts:
            errs.append("stopa: režim obecne nesmí mít části citace (podnet.casti)")
    else:
        errs.append(f"stopa: podnet.rezim {podnet.get('rezim')!r}, má být citace nebo obecne (doplní ho systém)")
    if d.get("druh") != "dodatek":
        zakon = d.get("zakon")
        if not isinstance(zakon, dict) or zakon.get("veta") != ZAKON_VETA:
            errs.append("stopa: věta o zákonu musí být pevná (zakon.veta doplní systém)")
    errs += _stopa_word_errors(card, caption, d, info)
    return list(dict.fromkeys(errs))


def _mentions(value, nums: set[int]) -> bool:
    """Zmiňuje hodnota (i vnořená) některé z čísel PN: pole s číslem, nebo samostatné číslo v textu?"""
    if isinstance(value, dict):
        return any(_mentions(v, nums) for v in value.values())
    if isinstance(value, list):
        return any(_mentions(v, nums) for v in value)
    if isinstance(value, int) and not isinstance(value, bool):
        return value in nums
    if isinstance(value, str):
        return any(int(m) in nums for m in re.findall(r"(?<!\d)\d+(?!\d)", value))
    return False


def _focus_errors(card: dict, caption: str, focus_pn: list[int]) -> list[str]:
    """Video k vybraným PN: karta i popisek musí zmínit číslo aspoň jednoho z nich.

    `pn_autor` doplňuje normalizace ze zadání, a tak se nepočítá: o PN má mluvit obsah karty od modelu.
    """
    nums = set(focus_pn)
    which = ", ".join(str(n) for n in sorted(nums))
    errs = []
    if not _mentions({k: v for k, v in card.items() if k != "pn_autor"}, nums):
        errs.append(f"karta nezmiňuje zadaný PN ({which}): video má být o něm")
    if not _mentions(caption, nums):
        errs.append(f"popisek nezmiňuje číslo zadaného PN ({which})")
    return errs


def has_word(text: str, word: str) -> bool:
    """Je `word` v textu samostatným výrazem? „ANO“ v „(ANO)“ ano, v „ANO2011“ ne; i víceslovné „TOP 09“."""
    return bool(word) and re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text) is not None


# kolik znaků před jménem autora smí stát klub („za ANO Jan Novák“)
CLUB_BEFORE = 40
NAME_FOLLOWING = r"[^\S\n]*\(([^()\n]*)\)?"
# jméno uvnitř závorky: text za ním končí na `)`, `(` nebo na konci řádku; klub je první údaj za čárkou
PAREN_STOP = re.compile(r"[()\n]")
NAME_COMMA = r"[^\S\n]*,[^\S\n]*"


def _club_pattern(klub: str) -> str:
    """Klub jako samostatný výraz; popisek „nezařazení“ splní i „nezařazená“ a „nezařazený“."""
    if klub == "nezařazení":
        return r"(?<!\w)[nN]ezařazen[áíý](?!\w)"
    return rf"(?<!\w){re.escape(klub)}(?!\w)"


def club_matches(text: str, klub: str) -> bool:
    """Stojí klub v textu jako samostatný výraz (jako `has_word`, jen s tvary „nezařazený“, „nezařazená“)?"""
    return bool(klub) and re.search(_club_pattern(klub), text) is not None


def find_name(text: str, jmeno: str) -> tuple[int, int, str | None] | None:
    """První výskyt celého jména v textu: `(začátek, konec, obsah závorky hned za jménem)`; bez závorky
    je obsah `None`, bez jména vrací `None`.

    Celé jméno: části oddělené libovolnými mezerami, ne část delšího slova ani dvojitého příjmení
    („Novák-Dlouhý“). Skloňovaný tvar („Jana Nováka“) se nenajde. Normalizace podle toho klub vkládá,
    kontrola ho podle toho hledá.
    """
    name = r"\s+".join(re.escape(part) for part in jmeno.split())
    m = re.search(rf"(?<![\w-]){name}(?![\w-])", text) if name else None
    if not m:
        return None
    paren = re.match(NAME_FOLLOWING, text[m.end():])
    return m.start(), m.end(), paren.group(1) if paren else None


def name_in_paren(text: str, start: int, end: int) -> str | None:
    """Stojí jméno (`start`–`end`) uvnitř otevřené závorky („PN 2376 (Jan Novák) mění …“)? Vrací text od konce
    jména po nejbližší `)`, `(` nebo konec řádku (`""`, `", ANO"`); `None`, když poslední `(` před jménem má před
    ním svou `)`, když před jménem na jeho řádku žádná `(` není, nebo když za jménem nic z toho nenásleduje.

    Klub pak patří do téže závorky za čárku („(Jan Novák, ANO)“), ne do vnořené závorky. Konec na `(` a na konci
    řádku: klub jiného autora ve vnořené závorce nebo za neuzavřenou závorkou na dalším řádku se nepočítá. Stejně
    se `(` hledá jen na řádku jména: neuzavřená závorka nebo „:(“ na dřívějším řádku jméno do závorky nedává.
    """
    line_start = text.rfind("\n", 0, start) + 1
    opened = text.rfind("(", line_start, start)
    if opened < 0 or text.find(")", opened, start) >= 0:
        return None
    stop = PAREN_STOP.search(text, end)
    return text[end:stop.start()] if stop else None


def club_after_name(inner: str, klub: str) -> bool:
    """Je klub prvním údajem za jménem v závorce („, ANO“ i „, ANO, předkladatel“)? Klub dál v závorce
    („, ODS, ANO“, „, ODS a Jana Malá, ANO“) se nepočítá."""
    return re.match(rf"{NAME_COMMA}(?:{_club_pattern(klub)})", inner) is not None


def club_before(text: str, start: int, klub: str) -> bool:
    """Stojí klub v `CLUB_BEFORE` znacích před pozicí `start` (před jménem)? Klub v závorce, která v tom úseku
    končí nebo začíná (klub jiného autora, „Jan Novák (ANO), Jana Malá“), se nepočítá."""
    lo = max(0, start - CLUB_BEFORE)
    cut = max(text.rfind("(", lo, start), text.rfind(")", lo, start))
    lo = cut + 1 if cut >= 0 else lo
    return any(m.start() >= lo for m in re.finditer(_club_pattern(klub), text[:start]))


def caption_authors(card: dict) -> list[dict]:
    """Autoři zadaných PN z `card["pn_autor"]`, které má jmenovat popisek.

    Nejvýš dva různí autoři (dvojice jméno + klub) v pořadí karty, každý se všemi svými čísly PN:
    `{"jmeno", "klub", "cisla"}`. Klub chybí (`None`), když ho server neuvádí.
    """
    rows = card.get("pn_autor")
    authors: list[dict] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get("jmeno"), str) or not row["jmeno"].strip():
            continue
        jmeno = row["jmeno"].strip()
        klub = row["klub"].strip() if isinstance(row.get("klub"), str) and row["klub"].strip() else None
        author = next((a for a in authors if (a["jmeno"], a["klub"]) == (jmeno, klub)), None)
        if author is None:
            if len(authors) == 2:
                continue
            author = {"jmeno": jmeno, "klub": klub, "cisla": []}
            authors.append(author)
        cislo = row.get("cislo")
        if isinstance(cislo, int) and not isinstance(cislo, bool) and cislo not in author["cisla"]:
            author["cisla"].append(cislo)
    return authors


VOWELS = "aeiouyáéíóúůýě"


def _surname_stem(jmeno: str) -> str:
    """Kmen příjmení, který zůstane i ve skloňovaném tvaru; poslední slovo jména, u spojovníku první část.

    Pohyblivé e na konci (e + souhláska) zmizí s poslední souhláskou („Pavel“ → „Pav“, „Zedníček“ → „Zedníč“,
    „Poslanec“ → „Poslan“), koncová samohláska zmizí („Jurečka“ → „Jurečk“, „Malá“ → „Mal“), jinak zůstane celé
    příjmení („Novák“, aby „Novela“ autora nesplnila). Nejméně tři znaky.
    """
    surname = jmeno.split()[-1].split("-")[0]
    low = surname.lower()
    if len(low) >= 2 and low[-2] == "e" and low[-1].isalpha() and low[-1] not in VOWELS:
        stem = surname[:-2]
    elif low and low[-1] in VOWELS:
        stem = surname[:-1]
    else:
        stem = surname
    return stem if len(stem) >= 3 else surname[:3]


def _names_author(caption: str, jmeno: str) -> bool:
    """Jmenuje popisek autora? Slovo, které začíná kmenem příjmení (rozlišuje velikost písmen)."""
    return re.search(rf"(?<!\w){re.escape(_surname_stem(jmeno))}", caption) is not None


def _club_error(caption: str, jmeno: str, klub: str, which: str) -> str | None:
    """Klub autora u jeho jména: v závorce za prvním výskytem celého jména, jako první údaj za jménem v téže
    závorce, ve které jméno stojí („(Jan Novák, ANO)“, „(Jan Novák, ANO, předkladatel)“), nebo v `CLUB_BEFORE`
    znacích před ním („za ANO Jan Novák“). Bez celého jména (skloňovaný tvar) stačí klub kdekoli v popisku.

    Jméno v závorce, za kterým následuje jiný text než klub („(Jan Novák, ODS)“, „(Jan Novák, ODS a Jana Malá,
    ANO)“), je chyba i se správným klubem dál v závorce nebo před jménem: klub patří k nejbližšímu jménu."""
    missing = f"popisek neuvádí klub autora {which}: „{jmeno} ({klub})“"
    found = find_name(caption, jmeno)
    if found is None:
        return None if club_matches(caption, klub) else missing
    start, end, paren = found
    if paren is not None:
        return None if club_matches(paren, klub) else (
            f"popisek uvádí u autora {which} jiný klub: „{jmeno} ({paren})“, ze serveru ({klub})")
    inner = name_in_paren(caption, start, end)
    if inner is not None and inner.strip():
        return None if club_after_name(inner, klub) else (
            f"popisek uvádí u autora {which} jiný klub nebo text za jménem: „{jmeno}{inner.rstrip()}“, "
            f"ze serveru ({klub})")
    if club_before(caption, start, klub):
        return None
    # jméno v závorce: chyba radí tvar bez vnořené závorky
    return missing if inner is None else f"popisek neuvádí klub autora {which}: „{jmeno}, {klub}“"


def _author_errors(card: dict, caption: str) -> list[str]:
    """Video k vybraným PN: popisek jmenuje autora (stačí kmen příjmení) a u jeho jména klub, když ho server
    uvádí."""
    errs: list[str] = []
    for a in caption_authors(card):
        which = "PN " + ", ".join(str(n) for n in a["cisla"]) if a["cisla"] else "PN"
        if not _names_author(caption, a["jmeno"]):
            errs.append(f"popisek neuvádí autora {which} ({a['jmeno']})")
        club_err = _club_error(caption, a["jmeno"], a["klub"], which) if a["klub"] else None
        if club_err:
            errs.append(club_err)
    return errs


def validate_variant(card: dict, caption: str, *, template: str, ct: int, reason_keys: list[str],
                     fmt: str | None, focus_pn: list[int] | None = None,
                     focus_info: list[dict] | None = None, autopilot: bool = False) -> list[str]:
    """Chyby karty a popisku česky; prázdný seznam = v pořádku. focus_pn = video k vybraným PN (/pn),
    focus_info = jejich údaje z claimu (u formátu pribeh výsledek hlasování ze serveru, u stopa texty dokumentu
    a cílového PN pro kontrolu citací), autopilot = úloha autopilota (zveřejní se bez schválení; citace jen
    autorizovaných projevů).

    Na konci kontrola atribuce (attribution.public_text_errors): výrok ani motiv nepřisouzený osobě, citace
    projevu jen v kanonickém tvaru, „a N dalších“ u navrhovatelů, označení AI; i v textech pro Threads a X."""
    errs: list[str] = []
    is_v3 = template == "template_v3"
    is_pribeh = template == "template_pn_v1"
    is_pn_v2 = template == PN_V2_TEMPLATE
    if is_pn_v2:
        required = STOPA_REQUIRED if fmt == STOPA else PN_V2_REQUIRED
    else:
        required = V3_REQUIRED if is_v3 else PRIBEH_REQUIRED if is_pribeh else V2_REQUIRED
    for key in required:
        if key not in card or (key != "reasons" and _empty(card[key])):
            errs.append(f"chybí pole {key}")
    for key in PRESENT:
        if key not in card:
            errs.append(f"chybí pole {key}")
    if card.get("ct") != ct:
        errs.append(f"karta má ct {card.get('ct')!r}, zadání ct {ct}")
    allowed = set(reason_keys)
    for reason in card.get("reasons") or []:
        key = reason.get("key", "") if isinstance(reason, dict) else ""
        if key not in allowed:
            errs.append(f"klíč důvodu {key!r} tisk nemá (razítko by nebylo doložené)")
    if is_v3 or is_pribeh or is_pn_v2:
        if card.get("format") != fmt:
            errs.append(f"formát karty {card.get('format')!r}, zadání {fmt!r}")
        elif is_pribeh:
            errs += _pribeh_block(card, focus_pn, focus_info)
        elif is_pn_v2:
            if fmt not in PN_V2_FORMATS:
                errs.append(f"šablona {PN_V2_TEMPLATE} potřebuje formát z {', '.join(PN_V2_FORMATS)}, ne {fmt!r}")
            elif fmt == STOPA:
                errs += _stopa_block(card, caption, focus_info)
        elif fmt:
            errs += _v3_block(card, fmt)
    if len(caption) > CAPTION_LIMIT:
        errs.append(f"popisek má {len(caption)} znaků, limit je {CAPTION_LIMIT}")
    if CLOSING not in caption:
        errs.append(f"popisek nemá větu „{CLOSING}“")
    if focus_pn:
        errs += _focus_errors(card, caption, focus_pn)
    if card.get("pn_autor"):  # doplňuje normalizace z údajů serveru o zadaných PN
        errs += _author_errors(card, caption)
    errs += _speech_errors(card, autopilot)
    errs += attribution.public_text_errors(card, caption, ct)
    return errs


def _overflow_text(box: dict) -> str:
    """„přetéká o 3 px (hook.unit 7 znaků, title 41 znaků)“: o kolik a která pole karty to způsobují."""
    px = box.get("overflow_px") or 0
    text = f"přetéká o {px} px" if px > 0 else "text přetéká"
    fields = [f"{o['m']} {o['len']} znaků" for o in box.get("over") or []]
    return f"{text} ({', '.join(fields)})" if fields else text


def check_layout(card: dict, template: str, orientation: str = "portrait") -> list[str]:
    """Bezpečná zóna a přetečení textu po vměstnání (potřebuje Chromium).

    Na výšku platí zóny Instagramu (SAFE), na šířku (1920 × 1080) render.LANDSCAPE_SAFE px dokola; texty chyb stejné.
    """
    from ..render import LANDSCAPE_SAFE, SIZES, measure_blocks

    if orientation == "landscape":
        width, height = SIZES["landscape"]
        safe = {"top": LANDSCAPE_SAFE, "bottom": height - LANDSCAPE_SAFE,
                "left": LANDSCAPE_SAFE, "right": width - LANDSCAPE_SAFE}
    else:
        safe = SAFE
    boxes = measure_blocks(Card.from_json(card), template, orientation=orientation)
    errs: list[str] = []
    for name, b in boxes.items():
        if not name.startswith("scene:"):
            continue
        if b.get("overflow"):
            errs.append(f"{name}: {_overflow_text(b)}")
        if b.get("cut_mid_word"):
            errs.append(f"{name}: text useknutý uprostřed slova")
        if b["top"] < safe["top"] or b["bottom"] > safe["bottom"] or b["left"] < safe["left"] or b["right"] > safe["right"]:
            errs.append(f"{name}: mimo bezpečnou zónu")
    return errs
