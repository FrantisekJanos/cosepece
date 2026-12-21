"""Nástroj souvisejici_k_bodu: k bodu programového dokumentu sněmovní tisky a projevy, které s ním mohou souviset.

Nástroj nic netvrdí a nehodnotí: vrací kandidáty a u každého důvod, proč ho našel. Souvislost není důkaz, že se bod
plní, a prázdný výsledek neznamená, že se neplní. Tisk může jít i proti bodu, proto se u něj vrací předkladatel, typ
návrhu, fáze a datum tak, jak je má web (typ návrhu a fázi web odvozuje z dat Sněmovny).
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from ..embed import hledani
from ..tools import (OBDOBI, PSP, _DOSTUPNY, _SPEECH_COLS, _excerpt, _one, _rows, _snippet, _speech_meta, _tisk_urls,
                     _zkus_husty, unaccent_py)
from .programy import _get_bod_programu

ZDROJE = ("tisky", "projevy", "vse")
MAX_LIMIT_SOUVISEJICI = 10  # nejvýš tolik tisků a tolik projevů; větší odpověď by se nevešla do 60 000 znaků
MAX_HLASOVANI_TISKU = 5     # hlasování s krokem má tisk jen několik; víc se vrátí posledních pět
MAX_CESTA = 120             # cesta celku v osnově („ČÁST TŘETÍ / Čl. V / § 12“) se u důvodu zkrátí
MAX_URYVEK = 300            # úryvek u důvodu i se značkami « » a výpustkou
POZNAMKA = ("Souvislost není důkaz, že se bod plní, a prázdný výsledek neznamená, že se neplní: nástroj vrací "
            "kandidáty a u každého důvod nálezu (pole duvody), nic nehodnotí. Nález s bodem souviset nemusí: "
            "než ho uvedeš, ověř ho v textu (get_cel, get_projev). Tisk může jít i proti bodu: předkladatele, "
            "typ návrhu a fázi uváděj doslova. Hlasování jsou bez počtů hlasů, ty dá hlasovani_k_tisku(ct). "
            "Bod cituj doslova s url.")

# důvod zakon: „zákon č. 586/1992 Sb., o daních z příjmů“ → číslo a název, stejně jako app/Laws.php na webu; navíc
# krátký název v závorce hned za názvem („o trestním řízení soudním (trestní řád)“), který patří témuž číslu
NAZEV_ZAKONA_RE = re.compile(
    r"zákon\w*\s+č\.\s*(\d+/\d{4})\s*Sb\.,\s*([^,;()]+?)(?:\s*\(([^()]{3,80})\))?"
    r"(?=\s*[,;(]|\s+ve\s+znění|\s+a\s+(?:zákon|další|některé|o\s+změně)|\s*$)")
NENI_NAZEV_RE = re.compile(r"^(ve\s+znění|kterým|kterou|o\s+změně\s+(?:některých|dalších|souvisejících))")
KRATKY_NAZEV_RE = re.compile(r"(zákon|zákoník|řád)$")
TVARY_RADU = "(rad | radu | radem)"     # „řád“ ve frázi i skloňovaný; „rada“, „rady“ (správní rada) k němu nepatří
MAX_NAZEV_ZAKONA = 140
MAX_SLOV_NAZVU = 8          # delší název zákona se v bodu doslova nenajde

# důvod vyznam: kosinová vzdálenost nejbližšího úseku od bodu (embeduje se kapitola + text). Práh
# hledani.MAX_VZDALENOST (0,60) je měřený na krátkých dotazech; věta bodu má k textům blíž, i když s nimi
# nesouvisí. Na sadě eval/souvisejici_body.json (výsledek v eval/vysledky/2026-12-09-souvisejici.md) souvisí
# do TESNA_VZDALENOST polovina nalezených tisků, do VOLNA_VZDALENOST desetina, proto volnější podobnost platí
# jen s dalším důvodem a u projevů, kde další důvod není, neplatí vůbec.
TESNA_VZDALENOST = 0.40
VOLNA_VZDALENOST = 0.46
HUSTYCH_TISKU = 200         # hledani.husty vrací úseky, ne tisky: velký tisk má blízkých úseků desítky

# důvod slova (jen u tisků): slova od MIN_SLOVO znaků se zkracují o koncovku a hledají jako předpona (jako
# tools._tsquery). Významné slovo bodu je v textech nejvýš PODIL_VYZNAMNEHO_SLOVA tisků; při malém počtu tisků
# smí být v MIN_TISKU_SLOVA z nich. Parser 'simple' nemá stopslova, běžná slova („zákon“, „zajistíme“) vyřadí
# až tohle.
MIN_SLOVO = 5
PODIL_VYZNAMNEHO_SLOVA = 0.05
MIN_TISKU_SLOVA = 2
MIN_SLOV = 2                # tolik různých významných slov bodu musí být v jednom celku textu tisku
MAX_SLOV_BODU = 40          # z delšího bodu se bere jen začátek
MAX_SLOV_DUVODU = 10        # v důvodu se vypíše nejvýš tolik shodných slov


def slovnik_zakonu(nazvy: list[str | None]) -> dict[str, list[str]]:
    """Číslo zákona → jeho názvy z úplných názvů tisků, nejčastější první (překlep v jednom názvu se přehlasuje)."""
    videne: dict[str, Counter] = defaultdict(Counter)
    for text in nazvy:
        for cislo, nazev, kratky in NAZEV_ZAKONA_RE.findall(text or ""):
            nazev = re.sub(r"\s+ve\s+znění.*$", "", nazev).strip()
            if not nazev or NENI_NAZEV_RE.match(nazev) or len(nazev) > MAX_NAZEV_ZAKONA:
                continue
            videne[cislo][nazev] += 1
            if KRATKY_NAZEV_RE.search(kratky.strip()):
                videne[cislo][kratky.strip()] += 1
    return {cislo: [n for n, _ in pocty.most_common()] for cislo, pocty in videne.items()}


def _term(slovo: str) -> str:
    """Slovo bez diakritiky na výraz tsquery: od MIN_SLOVO znaků bez koncovky a jako předpona, kratší přesně."""
    if len(slovo) < MIN_SLOVO:
        return slovo
    return (slovo[:-2] if len(slovo) >= 7 else slovo[:-1]) + ":*"


def fraze_zakona(nazev: str) -> str | None:
    """Název zákona jako fráze tsquery (slova hned za sebou), nebo None, když se podle něj hledat nedá.

    Úvodní předložka do fráze nepatří („o podpoře sportu“ se najde i v „podpory sportu“). Název s jediným delším
    slovem („o obcích“) by našel každý bod o obcích, proto se hledá jen celý za slovem zákon; krátký název, který
    sám říká, že jde o zákon („trestní řád“), se hledá tak, jak je."""
    slova = re.findall(r"\w+", unaccent_py(nazev.lower()))
    dlouha = [w for w in slova if len(w) >= MIN_SLOVO]
    if not dlouha or len(slova) > MAX_SLOV_NAZVU:
        return None
    termy = [TVARY_RADU if w == "rad" else _term(w) for w in slova]
    if len(dlouha) < 2 and not KRATKY_NAZEV_RE.search(nazev.strip().lower()):
        return " <-> ".join(["zakon:*", *termy])
    while len(slova[0]) <= 2:
        slova, termy = slova[1:], termy[1:]
    return " <-> ".join(termy)


def _slova(text: str) -> dict[str, str]:
    """Výraz tsquery → slovo bodu, jak je v textu (první výskyt); slova od MIN_SLOVO znaků, čísla se neberou.

    Výraz, který začíná jiným výrazem bodu, se vynechá („sportu“ dá sport:*, „sportovních“ sportovni:*): jediné
    slovo textu by jinak splnilo oba a počítalo se jako dvě různá slova bodu."""
    out: dict[str, str] = {}
    for slovo in re.findall(r"\w+", text):
        w = unaccent_py(slovo.lower())
        if len(w) >= MIN_SLOVO and not any(ch.isdigit() for ch in w):
            out.setdefault(_term(w), slovo)
    kmeny = {term: term.removesuffix(":*") for term in out}
    return {term: slovo for term, slovo in out.items()
            if not any(jiny != term and kmeny[term].startswith(kmeny[jiny]) for jiny in out)}


def slova_bodu(text: str) -> list[str]:
    """Slova bodu od MIN_SLOVO znaků jako výrazy tsquery, každé jednou, v pořadí bodu; čísla se neberou."""
    return list(_slova(text))


def _uryvek(text: str) -> str:
    """Začátek textu zkrácený na celé slovo tak, aby se i s výpustkou vešel do MAX_URYVEK."""
    return _excerpt(text.strip(), MAX_URYVEK - 2)


def _uryvek_slov(text: str, termy: list[str]) -> str:
    """Úryvek kolem první shody se shodami v « »; okolí se zmenšuje, dokud se úryvek nevejde do MAX_URYVEK."""
    for okoli in (120, 80, 40, 0):
        u = _snippet(text, " | ".join(termy), okoli)
        if len(u) <= MAX_URYVEK:
            return u
    return _excerpt(u, MAX_URYVEK - 2)


def _zakony_v_bodu(conn, text: str) -> dict[str, str]:
    """Zákony, které bod jmenuje: číslo → název, pod kterým je v bodu. Názvy jsou z úplných názvů tisků."""
    slovnik = slovnik_zakonu([r["uplny_nazev"] for r in _rows(conn, "SELECT uplny_nazev FROM tisky")])
    fraze = [(cislo, nazev, fraze_zakona(nazev)) for cislo, nazvy in slovnik.items() for nazev in nazvy]
    fraze = [f for f in fraze if f[2]]
    if not fraze:
        return {}
    nalezene = _rows(conn, """SELECT f.i FROM unnest(%s::text[]) WITH ORDINALITY AS f(q, i)
                              WHERE to_tsvector('simple', unaccent_simple(%s)) @@ to_tsquery('simple', f.q)
                              ORDER BY f.i""", ([f[2] for f in fraze], text))
    zakony: dict[str, str] = {}
    for r in nalezene:
        cislo, nazev, _ = fraze[r["i"] - 1]
        zakony.setdefault(cislo, nazev)
    return zakony


def _tisky_podle_zakona(conn, zakony: dict[str, str]) -> dict[int, dict]:
    """Tisky, které mají zákon jmenovaný v bodu v názvu (tisky.zakony): ct → důvod."""
    out: dict[int, dict] = {}
    for cislo, nazev in zakony.items():
        for r in _rows(conn, "SELECT DISTINCT ct FROM tisky WHERE ',' || zakony || ',' LIKE %s", (f"%,{cislo},%",)):
            out.setdefault(r["ct"], {"duvod": "zakon", "zakon": cislo, "nazev_zakona": nazev})
    return out


def _udaje_tisku(conn, cts: list[int]) -> dict[int, dict]:
    """Údaje tisku, jak je má web: název, předkladatel a datum předložení z dat Sněmovny, typ návrhu a fáze,
    které z nich web odvozuje."""
    rows = _rows(conn, """SELECT DISTINCT ON (ct) ct, nazev, navrhovatel AS predkladatel, typ_navrhu, faze, predlozeno
                          FROM tisky WHERE ct = ANY(%s) ORDER BY ct, id_tisk""", (cts,))
    return {r["ct"]: {**r, **_tisk_urls(r["ct"])} for r in rows}


def _hlasovani_tisku(conn, cts: list[int]) -> dict[int, dict] | None:
    """Ke každému tisku hlasování, která jsou krokem jeho historie (krok = 1, jako nástroje hlasování), a počet
    všech hlasování k tisku. Výsledek ani počty hlasů se nevrací: ty dá hlasovani_k_tisku(ct). None = tabulky
    hlasování v databázi nejsou."""
    if _one(conn, "SELECT to_regclass('hlasovani') IS NULL OR to_regclass('kroky') IS NULL AS chybi")["chybi"]:
        return None
    out = {ct: {"hlasovani": [], "hlasovani_celkem": 0} for ct in cts}
    for r in _rows(conn, "SELECT ct, count(*) AS n FROM hlasovani WHERE ct = ANY(%s) GROUP BY ct", (cts,)):
        out[r["ct"]]["hlasovani_celkem"] = r["n"]
    rows = _rows(conn, """
        SELECT h.ct, h.id_hlasovani, h.datum,
               (SELECT nullif(concat_ws(' / ', nullif(k.stav, ''), nullif(k.akce, '')), '')
                FROM kroky k WHERE k.id_hlasovani = h.id_hlasovani AND k.ct = h.ct ORDER BY k.id_hist LIMIT 1) AS krok
        FROM hlasovani h WHERE h.ct = ANY(%s) AND h.krok = 1 ORDER BY h.datum, h.cislo, h.id_hlasovani""", (cts,))
    for r in rows:
        out[r["ct"]]["hlasovani"].append({"id_hlasovani": r["id_hlasovani"], "datum": r["datum"], "krok": r["krok"],
                                          "url_psp": f"{PSP}/sqw/hlasy.sqw?g={r['id_hlasovani']}"})
    for o in out.values():
        o["hlasovani"] = o["hlasovani"][-MAX_HLASOVANI_TISKU:]
    return out


# Volební programy se nepárují: strany nemají stejnou možnost program prosadit a program koalice nejde přiřadit
# jednomu klubu, takže by nálezy vypadaly jako hodnocení stran (#116). Odmítlo by je i pravidlo podle data, ale to
# platí jen, když databáze zná začátek období.
VOLEBNI_NEPARUJI = ("Je to volební program. Související tisky a projevy hledám jen k programovým prohlášením vlády, "
                    "k volebním programům nic nepáruji.")


def _pred_obdobim(conn, datum_programu: str) -> str | None:
    """Důvod, proč se k programu nehledá: je z doby před začátkem období, za které jsou tisky a projevy.
    Začátek období = první schůze ve stenozáznamech; bez něj se hledá."""
    r = _one(conn, "SELECT min(od)::date AS od FROM steno.schuze WHERE obdobi = %s", (OBDOBI,))
    if not r or not r["od"] or str(datum_programu) >= str(r["od"]):
        return None
    return (f"Program je z {datum_programu}, tedy z doby před začátkem {OBDOBI}. volebního období ({r['od']}). "
            f"Tisky a projevy mám jen za {OBDOBI}. období, proto k němu nic nehledám.")


_CELKY_TISKU = f"FROM texty.cel c JOIN texty.dokument d ON d.id = c.dokument_id WHERE d.druh = 'tisk' AND {_DOSTUPNY}"


def _vyznamna_slova(conn, text: str) -> dict[str, str]:
    """Slova bodu, která jsou v textech nejvýš PODIL_VYZNAMNEHO_SLOVA tisků (i žádného): výraz → slovo v bodu."""
    slova = dict(list(_slova(text).items())[:MAX_SLOV_BODU])
    if not slova:
        return {}
    tisku = _one(conn, f"""SELECT count(DISTINCT d.ct) AS n FROM texty.dokument d
                           WHERE d.druh = 'tisk' AND {_DOSTUPNY}""")["n"]
    strop = max(MIN_TISKU_SLOVA, int(tisku * PODIL_VYZNAMNEHO_SLOVA))
    pocty = _rows(conn, f"""SELECT t.term, (SELECT count(DISTINCT d.ct) {_CELKY_TISKU}
                                             AND c.tsv @@ to_tsquery('simple', t.term)) AS n
                            FROM unnest(%s::text[]) AS t(term)""", (list(slova),))
    vzacna = {r["term"] for r in pocty if r["n"] <= strop}
    return {term: slovo for term, slovo in slova.items() if term in vzacna}


def _tisky_podle_slov(conn, slova: dict[str, str]) -> dict[int, dict]:
    """Tisky, které mají v jednom celku aspoň MIN_SLOV významných slov bodu: ct → důvod (celek s nejvíc slovy;
    slov se v důvodu vypíše nejvýš MAX_SLOV_DUVODU)."""
    if len(slova) < MIN_SLOV:
        return {}
    termy = list(slova)
    pocet = " + ".join(["(c.tsv @@ to_tsquery('simple', %s))::int"] * len(termy))
    rows = _rows(conn, f"""SELECT DISTINCT ON (d.ct) d.ct, d.verze, c.poradi, c.cesta, c.text,
                                  ARRAY[{", ".join(["c.tsv @@ to_tsquery('simple', %s)"] * len(termy))}] AS shody
                           {_CELKY_TISKU} AND c.tsv @@ to_tsquery('simple', %s) AND ({pocet}) >= %s
                           ORDER BY d.ct, ({pocet}) DESC, d.verze, c.poradi""",
                 (*termy, " | ".join(termy), *termy, MIN_SLOV, *termy))
    out: dict[int, dict] = {}
    for r in rows:
        nalezene = [t for t, ok in zip(termy, r["shody"]) if ok][:MAX_SLOV_DUVODU]
        out[r["ct"]] = {"duvod": "slova", "slova": [slova[t] for t in nalezene], "verze": r["verze"],
                        "poradi": r["poradi"], "cesta": _excerpt(r["cesta"], MAX_CESTA),
                        "uryvek": _uryvek_slov(r["text"], nalezene)}
    return out


def _tisky_podle_vyznamu(conn, vektor: list[float]) -> dict[int, dict]:
    """Tisky s úsekem textu do VOLNA_VZDALENOST od bodu: ct → důvod a vzdálenost nejbližšího úseku."""
    blizke = [r for r in hledani.husty(conn, vektor, "cel", f"d.druh = 'tisk' AND {_DOSTUPNY}", [], HUSTYCH_TISKU)
              if r["vzdalenost"] <= VOLNA_VZDALENOST]
    if not blizke:
        return {}
    celky = {r["id"]: r for r in _rows(conn, """SELECT c.id, d.ct, d.verze, c.poradi, c.cesta, c.text
                                                FROM texty.cel c JOIN texty.dokument d ON d.id = c.dokument_id
                                                WHERE c.id = ANY(%s)""", ([r["cel_id"] for r in blizke],))}
    out: dict[int, dict] = {}
    for r in blizke:        # od nejbližšího: u tisku zůstane jeho nejbližší úsek
        c = celky[r["cel_id"]]
        out.setdefault(c["ct"], {"duvod": "vyznam", "verze": c["verze"], "poradi": c["poradi"],
                                 "cesta": _excerpt(c["cesta"], MAX_CESTA),
                                 "uryvek": _uryvek(c["text"][r["od_znaku"]:r["do_znaku"]]),
                                 "vzdalenost": r["vzdalenost"]})
    return out


def _souvisejici_tisky(conn, bod: dict, vektor: list[float] | None, limit: int) -> tuple[list[dict], str | None]:
    """Tisky k bodu s důvody, seřazené podle počtu důvodů, pak podle podobnosti a od nejnovějšího; druhá hodnota
    je důvod, proč hledání podle významu selhalo (None, když proběhlo nebo nebylo k dispozici už předtím)."""
    zakon = _tisky_podle_zakona(conn, _zakony_v_bodu(conn, bod["text"]))
    slova = _tisky_podle_slov(conn, _vyznamna_slova(conn, bod["text"]))
    vyznam, selhalo = (None, None) if vektor is None else _zkus_husty(conn, lambda: _tisky_podle_vyznamu(conn, vektor))
    nalezene: list[tuple[tuple, int, list[dict]]] = []
    for ct in {*zakon, *slova, *(vyznam or {})}:
        v = (vyznam or {}).get(ct)
        # samotná podobnost musí být těsná; volnější stačí s dalším důvodem. Slova sama stačí, jen když se
        # podle významu nehledalo.
        if not (ct in zakon or (v and (v["vzdalenost"] <= TESNA_VZDALENOST or ct in slova))
                or (ct in slova and vyznam is None)):
            continue
        bez_cisla = v and {k: x for k, x in v.items() if k != "vzdalenost"}
        duvody = [d for d in (zakon.get(ct), bez_cisla, slova.get(ct)) if d]
        nalezene.append(((-len(duvody), v["vzdalenost"] if v else 2.0, -ct), ct, duvody))
    nalezene.sort()
    nalezene = nalezene[:limit]
    cts = [ct for _, ct, _ in nalezene]
    udaje, hlasovani = _udaje_tisku(conn, cts), _hlasovani_tisku(conn, cts)
    return [{**udaje[ct], "duvody": duvody, **(hlasovani[ct] if hlasovani else {})}
            for _, ct, duvody in nalezene if ct in udaje], selhalo


_PROJEV_OK = "p.zruseno IS NULL AND NOT p.predsedajici"
_POLE_PROJEVU = ("klic", "datum", "recnik", "klub", "autorizovano", "url", "poznamka")


def _projevy_podle_vyznamu(conn, vektor: list[float]) -> dict[int, dict]:
    """Projevy řečníků s úsekem do TESNA_VZDALENOST od bodu: id projevu → jeho nejbližší úsek, od nejbližšího."""
    out: dict[int, dict] = {}
    for r in hledani.husty(conn, vektor, "projev", _PROJEV_OK, []):
        if r["vzdalenost"] <= TESNA_VZDALENOST:
            out.setdefault(r["projev_id"], r)
    return out


def _souvisejici_projevy(conn, bod: dict, vektor: list[float] | None, limit: int) -> tuple[list[dict], str | None]:
    """Projevy k bodu od nejpodobnějšího, jen podle významu: dlouhý projev obsahuje skoro každé slovo, takže
    společná slova tu nic nepotvrdí a volnější podobnost není čím podepřít. Bez vektoru nic nevrací."""
    if vektor is None:
        return [], None
    vyznam, selhalo = _zkus_husty(conn, lambda: _projevy_podle_vyznamu(conn, vektor))
    ids = list(vyznam or {})[:limit]
    radky = {r["id"]: r for r in _rows(conn, f"""SELECT p.id, {_SPEECH_COLS}, p.text FROM steno.projev p
                                                 LEFT JOIN steno.bod b ON b.id_bod = p.id_bod
                                                 WHERE p.id = ANY(%s)""", (ids,))}
    out = []
    for pid in ids:
        r = _speech_meta(radky[pid])
        usek = vyznam[pid]
        uryvek = _uryvek((r["text"] or "")[usek["od_znaku"]:usek["do_znaku"]])
        out.append({**{k: r[k] for k in _POLE_PROJEVU if k in r}, "duvody": [{"duvod": "vyznam", "uryvek": uryvek}]})
    return out, selhalo


_INDEX = {"tisky": "cel", "projevy": "projev"}


def _vektor_bodu(conn, bod: dict, zdroje: list[str]) -> tuple[list[float] | None, dict[str, str]]:
    """Jeden vektor bodu pro tisky i projevy (embeduje se kapitola + text: krátký bod sám neříká, čeho se týká)
    a ke zdrojům, ve kterých se podle významu hledat nedá, důvod. Bez klíče nebo bez indexu se API nevolá."""
    if not hledani.je_zapnuto():
        return None, {z: hledani.DUVOD_BEZ_KLICE for z in zdroje}
    bez = {z: "index pro hledání podle významu zatím není naplněný" for z in zdroje
           if not hledani.je_index(conn, _INDEX[z])}
    if len(bez) == len(zdroje):
        return None, bez
    vektor = hledani.vektor_dotazu(f"{bod['kapitola']}\n{bod['text']}")
    if vektor is None:
        return None, {z: hledani.posledni_chyba() or "embedding dotazu není k dispozici" for z in zdroje}
    return vektor, bez


def _souvisejici_k_bodu(conn, program: str, poradi: int, zdroj: str = "vse", limit: int = 10) -> dict:
    zdroj = (zdroj or "vse").strip().lower()
    if zdroj not in ZDROJE:
        raise ValueError('zdroj je "tisky", "projevy" nebo "vse" (obojí).')
    b = _get_bod_programu(conn, program, poradi)
    bod = b["bod"]
    lim = max(1, min(int(limit or MAX_LIMIT_SOUVISEJICI), MAX_LIMIT_SOUVISEJICI))
    out = {"program": b["program"], "bod": bod, "tisky": [], "projevy": [], "poznamka": POZNAMKA}
    if b["program"]["druh"] == "volebni":
        return {**out, "bez_vysledku": VOLEBNI_NEPARUJI}
    stare = _pred_obdobim(conn, b["program"]["datum"])
    if stare:
        return {**out, "bez_vysledku": stare}
    zdroje = ["tisky", "projevy"] if zdroj == "vse" else [zdroj]
    if "tisky" in zdroje and not _one(conn, "SELECT to_regclass('tisky') IS NOT NULL AS ok")["ok"]:
        raise ValueError("Tisky nejsou v databázi k dispozici (data plní web cosepece.cz). Zkuste to později, "
                         'nebo hledejte jen v projevech (zdroj="projevy").')
    vektor, bez_vyznamu = _vektor_bodu(conn, bod, zdroje)
    for z, hledej in (("tisky", _souvisejici_tisky), ("projevy", _souvisejici_projevy)):
        if z in zdroje:
            out[z], selhalo = hledej(conn, bod, None if z in bez_vyznamu else vektor, lim)
            if selhalo:
                bez_vyznamu[z] = selhalo
    if "tisky" in bez_vyznamu:
        out["poznamka"] += (f" Tisky jsem podle významu nehledal ({bez_vyznamu['tisky']}): jsou nalezené jen podle "
                            "názvu zákona a významných slov bodu, což je méně přesné.")
    if "projevy" in bez_vyznamu:
        out["poznamka"] += (f" Projevy hledám jen podle významu a to teď nejde ({bez_vyznamu['projevy']}); slova "
                            "v projevech najde hledej_v_projevech.")
    return out


def register(server, call, annotations) -> None:
    @server.tool(annotations=annotations)
    def souvisejici_k_bodu(program: str, poradi: int, zdroj: str = "vse", limit: int = 10) -> dict:
        """K jednomu bodu programového dokumentu tisky a projevy 10. volebního období, které s ním mohou souviset,
        a u každého důvod nálezu (pole duvody). Nástroj nic nehodnotí: souvislost není důkaz, že se bod plní (tisk
        může jít i proti bodu), a prázdný výsledek neznamená, že se bod neplní, jen že jsem nic nenašel.
        Důvody u tisku:
        zakon = bod jmenuje zákon, který má tisk v názvu. Názvy zákonů beru z úplných názvů tisků („zákon
        č. 283/2021 Sb., stavební zákon“), protože body čísla Sb. skoro neuvádějí; zákon, ke kterému zatím žádný tisk
        není, tak nepoznám. Najde i tisk, který týž zákon mění v jiné věci.
        vyznam = úsek textu tisku (i důvodové zprávy) je bodu blízký významem (embedding kapitoly a textu bodu).
        Samotná podobnost musí být těsná, volnější platí jen spolu s dalším důvodem; číslo podobnosti nevracím.
        slova = v jednom celku textu tisku jsou aspoň 2 významná slova bodu. Významné slovo má aspoň 5 znaků, není
        číslo a je v textech nejvýš 5 % tisků; hledá se bez diakritiky a bez koncovky, z bodu beru prvních 40 slov
        a v důvodu jich vypíšu nejvýš 10. Slova sama stačí, jen když se podle významu nehledalo (poznamka to řekne).
        U tisku vracím údaje, jak je má web cosepece.cz: nazev, predkladatel a predlozeno z dat Sněmovny, typ_navrhu
        a faze, které z nich odvozuje web, url_psp, url_web a hlasovani: jen hlasování, která jsou krokem historie
        tisku (id_hlasovani, datum, url_psp a krok = stav a akce toho kroku, např. „Odesíláno do Senátu / souhlas“),
        bez počtů hlasů, nejvýš 5 posledních. hlasovani_celkem je počet všech hlasování k tisku; počty hlasů a kluby
        dá hlasovani_k_tisku(ct).
        U projevů jen důvod vyznam (těsná podobnost úseku projevu), s úryvkem do 300 znaků: společná slova u dlouhých
        projevů nic nepotvrdí, slova v projevech hledej přes hledej_v_projevech. U projevu vracím klic (pro
        get_projev), datum, recnik, klub, autorizovano (neautorizovaný projev má poznamku) a url; projevy
        předsedajících nevracím.
        Pořadí tisků: podle počtu důvodů, při shodě podle podobnosti a pak od nejnovějšího; projevy od
        nejpodobnějšího.
        zdroj = "tisky" | "projevy" | "vse" (výchozí), limit nejvýš 10 tisků a 10 projevů.
        Program z doby před začátkem 10. období (starší prohlášení vlády) a volební program vrátí prázdné seznamy
        a pole bez_vysledku s důvodem: k volebním programům stran nic nepáruji. program a poradi vezměte
        z hledej_v_programech.
        Příklad: souvisejici_k_bodu("vlada-2026", 103)."""
        return call("souvisejici_k_bodu", _souvisejici_k_bodu, program, poradi, zdroj, limit)
