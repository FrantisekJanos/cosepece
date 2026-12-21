"""Průchod Senátem a kroky po něm z historie tisku (tabulka `kroky` webu).

Stejná pravidla jako `Analyzer::senate()` a `senateLines()` v PHP webu (app/Analyzer.php), ať MCP a chat říkají
totéž co stránka tisku a API (`tisk.senat`). Kroky psp.cz se jmenují podle místa, kam tisk po kroku míří: přehlasování
Senátu je v historii „Prezident / setrváno“ a přehlasování veta „Sbírka zákonů / setrváno“. Bez výkladu to svádí
k chybě (hlasování „u prezidenta“), proto nástroje vracejí vedle kroků i tento souhrn (#271).

Výsledek Senátu je akce kroku, který následuje po stavu 12 „Senát“; po stavu 14 nebo 63 akce 20 = Sněmovna setrvala
(přehlasovala Senát), 15 = přijala znění Senátu; po stavu 8 akce 7 = veto, po stavu 13 akce 20 = veto přehlasováno.
Data kroků jsou den, kdy výsledek dorazil do Sněmovny, ne den hlasování v Senátu.
"""
from __future__ import annotations

from datetime import date, timedelta

STAV_SENAT = 12
STAV_PS_PO_SENATU = (14, 63)
STAV_PREZIDENT = 8
STAV_PS_PO_VETU = 13
AKCE_SENAT = {21: "schvalen", 33: "schvalen", 24: "vracen", 27: "zamitnut", 11: "nezabyval", 37: "nezabyval",
              53: "nezabyval", 6: "necinny", 36: "bez_usneseni"}
AKCE_SETRVANO = 20
AKCE_PRIJATA_VERZE_SENATU = 15
AKCE_NEPODEPSAL = 7
SENAT_LHUTA_DNI = 30        # čl. 46 odst. 1 Ústavy
KVORUM_SETRVANI = 101       # nadpoloviční většina všech poslanců (čl. 47 odst. 1 a čl. 50 odst. 2 Ústavy)

PREHLASOVAN_SENAT = "Sněmovna přehlasovala Senát: setrvala na původním znění návrhu"
PRIJATO_ZNENI_SENATU = "Sněmovna přijala znění s pozměňovacími návrhy Senátu"
PREHLASOVANO_VETO = "Sněmovna přehlasovala veto prezidenta: setrvala na vráceném zákonu"

_POLE = ("doruceno", "vysledek", "rozhodnuto", "lhuta_do", "snemovna", "snemovna_datum", "veto",
         "veto_prehlasovano")

# filtr seznam_tisku(senat=…): podmínka nad krokem a typem stavu kroku před ním (stejná pravidla jako prubeh)
FILTRY = {
    "zamitnut": f"pred = {STAV_SENAT} AND akce_id = 27",
    "vracen": f"pred = {STAV_SENAT} AND akce_id = 24",
    "prehlasovan": f"pred IN {STAV_PS_PO_SENATU} AND akce_id = {AKCE_SETRVANO}",
    "veto": f"pred = {STAV_PREZIDENT} AND akce_id = {AKCE_NEPODEPSAL}",
    "veto_prehlasovano": f"pred = {STAV_PS_PO_VETU} AND akce_id = {AKCE_SETRVANO}",
}


def _den(datum) -> str | None:
    return str(datum)[:10] if datum else None


def _cislo(x) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return 0


def vyznam_kroku(pred: int, akce_id: int) -> str | None:
    """Co znamená krok s akcí `akce_id`, kterému předcházel krok se stavem `pred`; None = bez výkladu."""
    if pred in STAV_PS_PO_SENATU and akce_id == AKCE_SETRVANO:
        return PREHLASOVAN_SENAT
    if pred in STAV_PS_PO_SENATU and akce_id == AKCE_PRIJATA_VERZE_SENATU:
        return PRIJATO_ZNENI_SENATU
    if pred == STAV_PS_PO_VETU and akce_id == AKCE_SETRVANO:
        return PREHLASOVANO_VETO
    return None


def vyznamy(kroky: list[dict]) -> list[dict]:
    """Kroky s výkladem (přehlasování Senátu nebo veta, přijetí znění Senátu) v pořadí historie:
    [{den, vyznam, id_hlasovani}]; id_hlasovani je None, když data psp.cz krok s hlasováním nespojují."""
    out, pred = [], 0
    for k in kroky:
        v = vyznam_kroku(pred, _cislo(k.get("akce_id")))
        if v:
            out.append({"den": _den(k.get("datum")), "vyznam": v, "id_hlasovani": k.get("id_hlasovani") or None})
        pred = _cislo(k.get("typ_stavu"))
    return out


def prubeh(kroky: list[dict]) -> dict | None:
    """Souhrn průchodu Senátem z kroků seřazených chronologicky (klíče typ_stavu, akce_id, datum).
    None = návrh do Senátu nedošel. Klíče jako `tisk.senat` v API webu a navíc `popis` (věty česky)."""
    out = dict.fromkeys(_POLE)
    dosel, pred = False, 0
    for k in kroky:
        typ, akce, den = _cislo(k.get("typ_stavu")), _cislo(k.get("akce_id")), _den(k.get("datum"))
        if typ == STAV_SENAT and pred != STAV_SENAT:
            out = dict.fromkeys(_POLE)          # (nové) doručení Senátu: dřívější výsledek už neplatí
            out["doruceno"], dosel = den, True
        elif pred == STAV_SENAT and akce in AKCE_SENAT:
            out["vysledek"], out["rozhodnuto"] = AKCE_SENAT[akce], den
        elif pred in STAV_PS_PO_SENATU and akce in (AKCE_SETRVANO, AKCE_PRIJATA_VERZE_SENATU):
            out["snemovna"] = "setrvala" if akce == AKCE_SETRVANO else "prijala"
            out["snemovna_datum"] = den
        elif pred == STAV_PREZIDENT and akce == AKCE_NEPODEPSAL:
            out["veto"] = den
        elif pred == STAV_PS_PO_VETU and akce == AKCE_SETRVANO:
            out["veto_prehlasovano"] = den
        pred = typ
    if not dosel:
        return None
    if out["doruceno"] and out["vysledek"] is None:
        try:
            out["lhuta_do"] = (date.fromisoformat(out["doruceno"]) + timedelta(days=SENAT_LHUTA_DNI)).isoformat()
        except ValueError:
            pass
    out["popis"] = popis(out)
    return out


def _d(den: str | None) -> str:
    try:
        d = date.fromisoformat(den or "")
    except ValueError:
        return "bez data"
    return f"{d.day}. {d.month}. {d.year}"


def _odstup(od: str | None, do: str | None) -> str:
    try:
        dni = (date.fromisoformat(do or "") - date.fromisoformat(od or "")).days
    except ValueError:
        return ""
    if dni == 0:
        return ", týž den"
    return ", " + ("den" if dni == 1 else f"{dni} {'dny' if dni < 5 else 'dní'}") + " poté"


def popis(s: dict) -> list[str]:
    """Věty o průchodu Senátem, shodné s `Analyzer::senateLines()` webu."""
    vysledek = {
        None: f"Senát návrh dostal {_d(s['doruceno'])}. Na projednání má {SENAT_LHUTA_DNI} dní, tedy do "
              f"{_d(s['lhuta_do'])}.",
        "schvalen": f"Senát návrh schválil ({_d(s['rozhodnuto'])}).",
        "vracen": f"Senát návrh vrátil Sněmovně s pozměňovacími návrhy ({_d(s['rozhodnuto'])}).",
        "zamitnut": f"Senát návrh zamítl ({_d(s['rozhodnuto'])}).",
        "nezabyval": f"Senát se usnesl, že se návrhem nebude zabývat ({_d(s['rozhodnuto'])}); tím je návrh přijat "
                     "(čl. 48 Ústavy).",
        "necinny": f"Senát se ve lhůtě {SENAT_LHUTA_DNI} dnů nevyjádřil ({_d(s['rozhodnuto'])}); návrh tak platí "
                   "za přijatý (čl. 46 odst. 3 Ústavy).",
    }
    radky = [vysledek.get(s["vysledek"], f"Senát návrh projednal bez usnesení ({_d(s['rozhodnuto'])}).")]
    if s["snemovna"]:
        kdy = _d(s["snemovna_datum"]) + _odstup(s["rozhodnuto"], s["snemovna_datum"])
        radky.append(f"Sněmovna setrvala na původním znění a Senát přehlasovala ({kdy})." if s["snemovna"] == "setrvala"
                     else f"Sněmovna přijala znění s pozměňovacími návrhy Senátu ({kdy}).")
    if s["veto"]:
        radky.append(f"Prezident zákon nepodepsal a vrátil ho Sněmovně ({_d(s['veto'])}).")
    if s["veto_prehlasovano"]:
        radky.append(f"Sněmovna na zákonu setrvala a veto prezidenta přehlasovala ({_d(s['veto_prehlasovano'])}).")
    return radky
