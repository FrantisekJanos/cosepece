"""Výběr formátů v3 pro sadu (obvykle dva, u autopilota a /pn bez textu jeden): pravidlo podle klíčů důvodů skóre, ne úsudek modelu.

Úloha s jedním PN dostane místo toho jedinou variantu (story_variant): `pribeh` (template_pn_v1), nebo formát
šablony template_pn_v2 (od F2 `stopa` pro legislativní stopu, od F3 `predpo` a `priklad` podle scénáře ze serveru).
"""
from __future__ import annotations

FORMATS = ("cesta", "pn", "zmena", "rozprava")
# klíče důvodů skóre, které formát dokládají (data/reels-ukazky/v3/formaty.md)
FORMAT_TRIGGERS: dict[str, tuple[str, ...]] = {
    "cesta": ("deadline_cut", "short_gap", "p90_passed"),
    "pn": ("late_pn", "pn_other_law"),
}


# video k vybraným PN (/pn): oba formáty ukazují obsah PN (kdo co přidal, co se mění)
FOCUS_FORMATS = ["pn", "zmena"]

# příběh jednoho PN (šablona template_pn_v1, návrh docs/superpowers/specs/2026-11-26-reels-pn-pribeh-design.md):
# úloha s jedním PN = jediná varianta; mezi FORMATS není (/video ho nezadá)
PRIBEH = "pribeh"
PRIBEH_TEMPLATE = "template_pn_v1"


# šablona „kotva a panel“ (template_pn_v2, návrh reels-iterace-2026-12): formáty k jednomu PN; F2 = stopa,
# F3 = predpo („Co by se změnilo“) a priklad („Pozměňovák na příkladu“)
PN_V2_TEMPLATE = "template_pn_v2"
STOPA = "stopa"
PREDPO = "predpo"
PRIKLAD = "priklad"
PN_V2_FORMATS = ("stopa", "predpo", "priklad", "prehled")
# formáty úlohy s jedním PN (jediná varianta, vlastní návod prompts/<formát>.md)
STORY_FORMATS = (PRIBEH,) + PN_V2_FORMATS
# scénáře, které worker hlásí v claim (?scenare=…): má pro ně návod a vzor; server je jinak nenabídne (pribeh a stopa
# umí každý worker). F4 přidá prehled.
WORKER_SCENARIOS = (PREDPO, PRIKLAD)
# vizuální styly šablony template_pn_v2 (majitel 2026-12-11): zaklad = dosavadní vzhled, podpis = podpis značky
# (červený závěr, zvuk ke každému prvku, úvodní úder); vybírá je server při claimu (`styl`, ReelScenario::style)
PN_V2_STYLES = ("zaklad", "podpis")
DEFAULT_STYLE = "zaklad"
# styly, které worker hlásí v claim (?styly=…); server bez nich dává jen zaklad
WORKER_STYLES = ("podpis",)
# formáty postavené na vysvětlení v praxi (v_praxi ze serveru)
PRACTICE_FORMATS = (PREDPO, PRIKLAD)
# formáty, u kterých generování skončí po chybách dat („data:“) a worker je hlásí jako scenar_data (server pak zkusí
# další scénář); pribeh je záloha všech scénářů a chyby dat nemá
SCENAR_DATA_FORMATS = (STOPA, PREDPO, PRIKLAD)


def story_variant(focus_pn: list[int] | None, focus_info: list[dict] | None,
                  scenar: str | None = None) -> tuple[str, str] | None:
    """(šablona, formát) jediné varianty úlohy s právě jedním PN (/pn 2376, „Všechny zvlášť“, /pnnew); None = sada
    postaru (v2 + v3), i pro video k víc PN.

    Pořadí: `scenar` ze serveru (F3), když je z PN_V2_FORMATS nebo `pribeh`; jinak druh `stopa` s klíčem `k_pn`
    (i null): formát `stopa`. Klíč `k_pn` posílá jen server, který šablonu template_pn_v2 přijme (Task 8, posudek
    D6); starší server ho nemá a stopa jde postaru. Stopa bez cílového PN (`k_pn` null) nedostane rámování příběhu
    (#168): varianta stopa skončí v kontrole chybou „data:“ a video nevznikne. Druh `dodatek` formát `stopa`
    nedostane (posudek D4). Jinak `pribeh`, když server u PN posílá klíč `vysledek` (i null; ten přijme
    template_pn_v1) a PN má text (příběh stojí na doslovné citaci z textu PN).
    """
    if not focus_pn or len(set(focus_pn)) != 1:
        return None
    if scenar in PN_V2_FORMATS:
        return PN_V2_TEMPLATE, scenar
    if scenar == PRIBEH:
        return PRIBEH_TEMPLATE, PRIBEH
    cislo = int(focus_pn[0])
    info = next((i for i in focus_info or [] if isinstance(i, dict) and str(i.get("cislo")) == str(cislo)), None)
    if info is None:
        return None
    if info.get("druh_dokumentu") == STOPA and "k_pn" in info:
        return PN_V2_TEMPLATE, STOPA
    if "vysledek" in info and info.get("has_text", True) is not False:
        return PRIBEH_TEMPLATE, PRIBEH
    return None


def pick_formats(reason_keys: list[str], has_amendments: bool, hint: str | None = None,
                 focus: bool = False, has_text: bool = True, autopilot: bool = False) -> list[str]:
    """Dva různé formáty v3. reason_keys jsou seřazené podle váhy ve skóre (nejtěžší první).

    `rozprava` jen z ručního hintu; automatika ji nevybírá. focus = video k vybraným PN: vždy FOCUS_FORMATS,
    hint se nebere (/pn formát nezadává a `cesta` ani `rozprava` o obsahu PN nevypráví). has_text = False
    (text PN není k dispozici): jen `pn`, varianta `zmena` by neměla z čeho citovat. autopilot = úloha autopilota
    (/pn, zveřejní se bez schválení): jen `pn`, sada má 2 varianty (v2 z rozboru AI + v3 pn).
    """
    if hint is not None and hint not in FORMATS:
        raise ValueError(f"neznámý formát {hint!r}, povolené: {', '.join(FORMATS)}")
    if autopilot:
        return ["pn"]
    if focus:
        return list(FOCUS_FORMATS) if has_text else ["pn"]
    picked: list[str] = [hint] if hint else []
    for key in reason_keys:
        for fmt, keys in FORMAT_TRIGGERS.items():
            if key in keys and fmt not in picked:
                picked.append(fmt)
    fill = ["zmena", "pn"] if has_amendments else ["pn", "cesta"]
    for fmt in fill + ["cesta", "pn"]:
        if fmt not in picked:
            picked.append(fmt)
    return picked[:2]
