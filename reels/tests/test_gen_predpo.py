"""Generátor formátů `predpo` („Co by se změnilo“) a `priklad` („Pozměňovák na příkladu“), šablona template_pn_v2
(návrh reels-iterace-2026-12, oddíly 3.2 a 3.3): údaje serveru v kartě, čísla jen z dat, citace jen z ověřených
citací vysvětlení v praxi, limity délek, štítky AI, chyby dat s předponou „data:“ a konec generování po nich.

PN 1796 je veřejný (už v repu), jeho autor je tu „Test Poslanec“; PN 9702 je syntetický (autorka „Test Poslankyně“)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import hlidac_reels.generator.generate as gen
from hlidac_reels.generator import formats
from hlidac_reels.generator.claude import ClaudeRun, build_prompt, prepare_workdir, write_focus
from hlidac_reels.generator.normalize import normalize
from hlidac_reels.generator.validate import CLOSING, validate_variant
from hlidac_reels.media import VideoInfo

EXAMPLES = Path(gen.__file__).parent / "examples"
PROMPTS = Path(gen.__file__).parent / "prompts"

CITACE_1796 = "V čl. I bodě 1 se částka „18 362 Kč“ nahrazuje částkou „17 540 Kč“."
CITACE_9702 = "V § 12 odst. 1 se částka „500 Kč“ nahrazuje částkou „300 Kč“."
VOTE_399 = {"cislo": 399, "schuze": 34, "datum": "2026-11-04", "vysledek": "prijato", "pro": 113, "proti": 17,
            "zdrzel": 1, "nehlasoval": 15, "pismeno": "A", "varianta": None,
            "url_psp": "https://www.psp.cz/sqw/hlasy.sqw?g=88988", "kluby": []}


# --- PN 1796 (predpo) ---

def _praxe_1796(**change) -> dict:
    """Vysvětlení v praxi PN 1796, jak ho server posílá (ReelJobs::practiceForVideo)."""
    vp = {"typ": "vecna_zmena",
          "co_se_meni": "PN 1796 mění částku, ze které stát platí pojistné za své pojištěnce, z 18 362 Kč "
                        "na 17 540 Kč.",
          "pred": "Vládní návrh stanoví částku 18 362 Kč měsíčně.", "pred_zdroj": "navrh",
          "po": "Stát by platil pojistné z částky 17 540 Kč měsíčně.",
          "v_praxi": "Stát by za každou osobu, za kterou platí pojistné, odváděl pojistné z 17 540 Kč měsíčně, "
                     "o 822 Kč méně než podle vládního návrhu. Dosud to bylo 14 074 Kč.",
          "priklad": None,
          "koho_se_tyka": ["státní pojištěnci", "státní rozpočet", "systém veřejného zdravotního pojištění",
                           "zdravotní pojišťovny"],
          "citace": [CITACE_1796]}
    vp.update(change)
    return vp


def _info_1796(**change) -> dict:
    """Údaje claimu nového serveru (ReelJobs::pnInfo) o PN 1796; počet spolupodepsaných neznámý (null)."""
    info = {"cislo": 1796, "osoba": "Test Poslanec", "cas": "2026-09-22 09:56:00",
            "titulek": "Snižuje částku, ze které stát platí pojistné",
            "url_psp": "https://www.psp.cz/sqw/sd.sqw?cd=1796&o=10", "id_osoba": 1, "klub": "Motoristé",
            "klub_ke_dni": "2026-09-22", "has_text": True, "spolu": None, "druh_dokumentu": "bezny",
            "druh_signaly": None, "k_pn": None,
            "vysledek": {"stav": "prijat", "pismena": "A", "stanovisko": "doporučující", "hlasovani": [VOTE_399]},
            "v_praxi": _praxe_1796(), "priznaky": {}}
    info.update(change)
    return info


def _server_235(**change) -> dict:
    """Karta tisku 235 ze serveru (card_v2): vládní návrh."""
    card = {"ct": 235, "nazev": "Novela zákona o pojistném na veřejné zdravotní pojištění", "faze": "Vyhlášeno",
            "score": 45, "title": "Titulek tisku", "perex": "Perex tisku", "quote": "", "quote_source": "",
            "verified": False, "reasons": [{"key": "p90_requested", "label": "Navrženo v 1. čtení", "points": 10}],
            "url": "https://cosepece.cz/tisk/235", "data_date": "2026-12-09", "typ_navrhu": "vládní",
            "predkladatel": {"typ": "Vládní návrh", "jmeno": "Ministerstvo zdravotnictví"}}
    card.update(change)
    return card


def _card_1796() -> dict:
    """Karta z návrhu 3.2 (příklad PN 1796), autor „Test Poslanec“."""
    return {
        "format": "predpo", "ct": 235, "nazev": "Novela zákona o pojistném na veřejné zdravotní pojištění",
        "faze": "Vyhlášeno", "title": "Stát má platit pojistné z nižší částky, než navrhla vláda",
        "perex": "PN 1796 mění jedinou částku ve vládním návrhu: 17 540 Kč místo 18 362 Kč.",
        "quote": "", "quote_source": "", "verified": False, "reasons": [],
        "url": "https://cosepece.cz/tisk/235", "data_date": "2026-12-09",
        "predpo": {
            "cislo": 1796, "autor": {"jmeno": "Test Poslanec", "klub": "Motoristé", "spolu": None},
            "podano": "2026-09-22 09:56", "url": "https://www.psp.cz/sqw/sd.sqw?cd=1796&o=10",
            "zmena": {"pred_lab": "Vládní návrh", "pred": "18 362 Kč", "po_lab": "Po PN", "po": "17 540 Kč",
                      "rozdil": "o 822 Kč méně na osobu a měsíc", "citace": CITACE_1796, "zdroj": "PN 1796"},
            "praxe": {"text": "Stát by za každou osobu, za kterou platí pojistné, odváděl pojistné z 17 540 Kč "
                              "měsíčně. Dosud to bylo 14 074 Kč.", "ai": True,
                      "koho": ["státní pojištěnci", "státní rozpočet", "systém veřejného zdravotního pojištění"]},
            "vysledek": {"stav": "prijat", "text": "Sněmovna návrh přijala ve 3. čtení.",
                         "hlasovani": [{"o_cem": "návrh A", "cislo": 399, "schuze": 34, "datum": "2026-11-04",
                                        "vysledek": "přijato", "pro": 113, "proti": 17, "zdrzel": 1,
                                        "nehlasoval": 15, "prihlaseno": 146,
                                        "url": "https://www.psp.cz/sqw/hlasy.sqw?g=88988"}],
                         "stanoviska": "doporučující"},
            "faze_text": "Zákon je vyhlášen."},
        "zdroje": "Zdroj: psp.cz, sněmovní dokument 1796, hlasování č. 399 na 34. schůzi; data k 9. 12. 2026"}


# popisek z návrhu 3.2 (PN 1796), autor „Test Poslanec“
CAPTION_1796 = (
    "Z jaké částky má stát platit zdravotní pojistné za své pojištěnce? PN 1796 k novele o pojistném mění jedinou "
    "částku: 17 540 Kč místo 18 362 Kč z vládního návrhu. Podal ho Test Poslanec (Motoristé, podle evidence "
    "psp.cz) 22. září 2026.\n\n"
    "V textu PN stojí: „V čl. I bodě 1 se částka „18 362 Kč“ nahrazuje částkou „17 540 Kč“.“\n\n"
    "Shrnutí AI: stát by za každou osobu, za kterou platí pojistné, odváděl pojistné z 17 540 Kč měsíčně, o 822 Kč "
    "méně než podle vládního návrhu. Dosud to bylo 14 074 Kč.\n\n"
    "Sněmovna návrh přijala 4. listopadu 2026 v hlasování č. 399: 113 pro, 17 proti, 1 se zdržel. Stanovisko "
    "výboru bylo doporučující. Zákon je vyhlášen.\n\n"
    f"{CLOSING}\n\n#snemovna #zakony #cosepece #zdravotnipojisteni #pozmenovacinavrh")


# --- PN 9702 (priklad, syntetický) ---

def _praxe_9702(**change) -> dict:
    vp = {"typ": "vecna_zmena", "co_se_meni": "PN 9702 snižuje poplatek za zkoušku z 500 Kč na 300 Kč.",
          "pred": "Vládní návrh stanoví poplatek za zkoušku 500 Kč.", "pred_zdroj": "navrh",
          "po": "Poplatek za zkoušku by byl 300 Kč.", "v_praxi": "Uchazeč by za zkoušku platil 300 Kč.",
          "priklad": "Například uchazeč, který se přihlásí ke zkoušce, by podle vládního návrhu zaplatil 500 Kč, "
                     "po změně 300 Kč.",
          "koho_se_tyka": ["uchazeči o zkoušku", "zkušební místa"], "citace": [CITACE_9702]}
    vp.update(change)
    return vp


def _info_9702(**change) -> dict:
    info = {"cislo": 9702, "osoba": "Test Poslankyně", "cas": "2026-12-01 14:20:00", "titulek": "Snižuje poplatek",
            "url_psp": "https://www.psp.cz/sqw/sd.sqw?cd=9702&o=10", "id_osoba": 2, "klub": "STAN",
            "klub_ke_dni": "2026-12-01", "has_text": True, "spolu": 2, "druh_dokumentu": "bezny",
            "druh_signaly": None, "k_pn": None,
            "vysledek": {"stav": "ceka", "pismena": "B", "stanovisko": None, "hlasovani": []},
            "v_praxi": _praxe_9702(), "priznaky": {}}
    info.update(change)
    return info


def _server_999(**change) -> dict:
    card = {"ct": 999, "nazev": "Vládní návrh zákona, kterým se mění zákon o zkušebních věcech", "faze": "3. čtení",
            "score": 20, "title": "Titulek tisku", "perex": "Perex tisku", "quote": "", "quote_source": "",
            "verified": False, "reasons": [], "url": "https://cosepece.cz/tisk/999", "data_date": "2026-12-08",
            "typ_navrhu": "vládní"}
    card.update(change)
    return card


def _card_9702() -> dict:
    return {
        "format": "priklad", "ct": 999, "nazev": "Vládní návrh zákona, kterým se mění zákon o zkušebních věcech",
        "faze": "3. čtení", "score": 20, "title": "Kolik by se platilo za zkoušku?",
        "perex": "PN 9702 snižuje poplatek za zkoušku ve vládním návrhu.",
        "quote": "", "quote_source": "", "verified": False, "reasons": [],
        "url": "https://cosepece.cz/tisk/999", "data_date": "2026-12-08",
        "priklad": {
            "cislo": 9702, "autor": {"jmeno": "Test Poslankyně", "klub": "STAN", "spolu": 2},
            "podano": "2026-12-01 14:20", "url": "https://www.psp.cz/sqw/sd.sqw?cd=9702&o=10",
            "koho": {"stitky": ["uchazeči o zkoušku", "zkušební místa"], "veta": "Poplatek za zkoušku by byl nižší.",
                     "ai": True},
            "priklad": {"kroky": ["Uchazeč se přihlásí ke zkoušce.",
                                  "Podle vládního návrhu by zaplatil například 500 Kč.",
                                  "Po změně by zaplatil 300 Kč."], "ai": True},
            "doklad": {"citace": CITACE_9702, "zdroj": "PN 9702, bod 1"},
            "vysledek": {"stav": "ceka", "hlasovani": []}, "stav_text": "čeká na hlasování ve 3. čtení"},
        "zdroje": "Zdroj: psp.cz, sněmovní dokument 9702 k tisku 999; data k 8. 12. 2026"}


CAPTION_9702 = (
    "Kolik by se platilo za zkoušku podle zkušebního zákona? PN 9702 mění ve vládním návrhu výši poplatku. "
    "Podala ho Test Poslankyně (STAN) a 2 další poslanci 1. prosince 2026.\n\n"
    "V textu PN stojí: „V § 12 odst. 1 se částka „500 Kč“ nahrazuje částkou „300 Kč“.“\n\n"
    "Shrnutí AI: poplatek za zkoušku by byl nižší. Modelový příklad od AI, ne skutečný případ: uchazeč by podle "
    "vládního návrhu zaplatil například 500 Kč, po změně 300 Kč.\n\n"
    "O návrhu se zatím nehlasovalo, čeká na 3. čtení.\n\n"
    f"{CLOSING}\n\n#snemovna #zakony #cosepece #pozmenovacinavrh")


def _check(fmt: str, card: dict, caption: str | None = None, info: dict | None = None,
           server: dict | None = None) -> tuple[dict, str, list[str]]:
    """Normalizace a kontrola jako v generate._check."""
    predpo = fmt == "predpo"
    info = info if info is not None else (_info_1796() if predpo else _info_9702())
    server = server if server is not None else (_server_235() if predpo else _server_999())
    caption = caption if caption is not None else (CAPTION_1796 if predpo else CAPTION_9702)
    card, caption, _ = normalize(card, caption, fmt=fmt, focus_info=[info], server_card=server)
    errs = validate_variant(card, caption, template="template_pn_v2", ct=server["ct"],
                            reason_keys=[r["key"] for r in server["reasons"]], fmt=fmt, focus_pn=[info["cislo"]],
                            focus_info=[info])
    return card, caption, errs


def _model(errs: list[str]) -> list[str]:
    return [e for e in errs if not e.startswith("data:")]


# --- karta a popisek z návrhu projdou, vzory pro model projdou ---

def test_predpo_popisek_z_navrhu_projde():
    card, _, errs = _check("predpo", _card_1796())
    assert errs == []
    assert card["predpo"]["vysledek"]["stanoviska"] == "garanční výbor: doporučující"


def test_priklad_karta_projde():
    _, _, errs = _check("priklad", _card_9702())
    assert errs == []


@pytest.mark.parametrize("fmt, name, info", [("predpo", "predpo-1796.json", _info_1796),
                                             ("priklad", "priklad-9702.json", _info_9702)])
def test_vzor_pro_model_projde_kontrolou(fmt, name, info):
    # vzor karty, ze kterého model opisuje tvar, musí sám projít pravidly formátu; autoři jen „Test …“
    raw = (EXAMPLES / name).read_text(encoding="utf-8")
    card = json.loads(raw)
    assert card["format"] == fmt and card[fmt]["autor"]["jmeno"].startswith("Test ")
    server = _server_235() if fmt == "predpo" else _server_999()
    _, _, errs = _check(fmt, card, info=info(), server=server)
    assert errs == []


# --- normalizace: údaje serveru ---

def test_normalize_predpo_server_fields():
    card = _card_1796()
    block = card["predpo"]
    card.update(reasons=[{"key": "p90_requested", "label": "x", "points": 10}], score=3, quote="cizí", verified=False,
                ct=111, url="https://example.org")
    block["autor"] = {"jmeno": "Jiný Člověk", "klub": "ANO", "spolu": 4}
    block["zmena"]["pred_lab"] = "Dnes platí"
    block["zmena"]["po_lab"] = "Nově"
    block["praxe"]["koho"] = ["vymyšlený štítek"]
    block["znak"] = {"typ": "jiny_zakon", "text": "Mění i jiný zákon", "zdroj": "model"}
    block["ferove"] = "Věta modelu."
    block["vysledek"] = {"stav": "zamitnut", "text": "Zamítnut.", "hlasovani": [], "dal": ["x"]}
    block["cislo"] = 1797
    card["pribeh"] = {"co": {"citace": "cizí citace"}}
    new, caption, notes = normalize(card, CAPTION_1796, fmt="predpo", focus_info=[_info_1796()],
                                    server_card=_server_235())
    d = new["predpo"]
    assert new["reasons"] == [] and new["score"] == 45 and new["ct"] == 235
    assert new["url"] == "https://cosepece.cz/tisk/235" and new["format"] == "predpo"
    assert d["cislo"] == 1796 and d["podano"] == "2026-09-22 09:56"
    assert d["url"] == "https://www.psp.cz/sqw/sd.sqw?cd=1796&o=10"
    assert d["autor"] == {"jmeno": "Test Poslanec", "klub": "Motoristé"}
    assert d["zmena"]["pred_lab"] == "Vládní návrh" and d["zmena"]["po_lab"] == "Po PN"
    # štítky „koho se týká“: prvních 3 ze serveru beze změny
    assert d["praxe"]["koho"] == ["státní pojištěnci", "státní rozpočet", "systém veřejného zdravotního pojištění"]
    # znak jen z příznaků PN (žádné), férová věta jen se znakem
    assert "znak" not in d and "ferove" not in d
    assert d["vysledek"]["stav"] == "prijat" and d["vysledek"]["hlasovani"][0]["cislo"] == 399
    assert d["vysledek"]["stanoviska"] == "garanční výbor: doporučující" and "dal" not in d["vysledek"]
    assert d["faze_text"] == "Fáze tisku: Vyhlášeno"
    assert new["quote"] == CITACE_1796 and new["quote_source"] == "PN 1796" and new["verified"] is True
    assert new["pn_autor"] == [{"cislo": 1796, "jmeno": "Test Poslanec", "klub": "Motoristé", "spolu": None}]
    assert "pribeh" not in new and "kdo" not in new
    assert notes
    assert card["score"] == 3  # vstupní karta beze změny


@pytest.mark.parametrize("pred_zdroj, server, label", [
    ("navrh", _server_235(), "Vládní návrh"),
    ("navrh", _server_235(typ_navrhu="poslanecký", predkladatel={"typ": "Poslanecký návrh", "jmeno": "X"}), "Návrh"),
    ("zakon", _server_235(), "Dnes platí"),
    (None, _server_235(), "Bez PN"),
])
def test_normalize_predpo_pred_lab(pred_zdroj, server, label):
    info = _info_1796(v_praxi=_praxe_1796(pred_zdroj=pred_zdroj))
    new, _, _ = normalize(_card_1796(), CAPTION_1796, fmt="predpo", focus_info=[info], server_card=server)
    assert new["predpo"]["zmena"]["pred_lab"] == label


def test_normalize_predpo_znak_z_priznaku():
    card = _card_1796()
    card["predpo"]["ferove"] = "Změna jiného zákona v PN není sama o sobě zakázaná."
    info = _info_1796(priznaky={"other_laws": ["551/1991", "280/1992"], "new_sections": 1})
    new, _, _ = normalize(card, CAPTION_1796, fmt="predpo", focus_info=[info], server_card=_server_235())
    assert new["predpo"]["znak"] == {"typ": "jiny_zakon", "text": "Mění i jiné zákony: 551/1991 Sb., 280/1992 Sb.",
                                     "zdroj": "text PN 1796"}
    assert new["predpo"]["ferove"] == "Změna jiného zákona v PN není sama o sobě zakázaná."


def test_normalize_zdroj_prazdny_doplni():
    card = _card_9702()
    card["priklad"]["doklad"]["zdroj"] = ""
    new, _, errs = _check("priklad", card)
    assert new["priklad"]["doklad"]["zdroj"] == "PN 9702" and new["quote_source"] == "PN 9702"
    assert errs == []


def test_normalize_priklad_server_fields():
    card = _card_9702()
    block = card["priklad"]
    block["koho"]["stitky"] = ["cizí"]
    block["vysledek"] = {"stav": "prijat", "text": "Přijat.", "stanoviska": "x", "hlasovani": []}
    block["stav_text"] = "přijat"
    card["kdo"] = "někdo"
    info = _info_9702(v_praxi=_praxe_9702(koho_se_tyka=["a", "b", "c", "d"]))
    new, _, _ = normalize(card, CAPTION_9702, fmt="priklad", focus_info=[info], server_card=_server_999())
    d = new["priklad"]
    assert d["koho"]["stitky"] == ["a", "b", "c"]
    assert d["vysledek"] == {"stav": "ceka", "hlasovani": []}
    assert d["stav_text"] == "čeká na hlasování ve 3. čtení"
    assert d["autor"] == {"jmeno": "Test Poslankyně", "klub": "STAN", "spolu": 2}
    assert new["quote"] == CITACE_9702 and new["quote_source"] == "PN 9702, bod 1" and new["verified"] is True
    assert "kdo" not in new
    # přijatý PN s doloženým hlasováním: stav a hlasování ze serveru, verdikt ukáže šablona z hlasování (počty
    # a číslo), štítek stavu (stav_text) rozhodnutý výsledek nenese
    vote = dict(VOTE_399, cislo=97, url_psp="https://www.psp.cz/sqw/hlasy.sqw?g=97")
    voted = _info_9702(vysledek={"stav": "prijat", "pismena": "B", "stanovisko": None, "hlasovani": [vote]})
    new, _, _ = normalize(_card_9702(), CAPTION_9702, fmt="priklad", focus_info=[voted], server_card=_server_999())
    assert new["priklad"]["vysledek"]["stav"] == "prijat" and "stav_text" not in new["priklad"]
    assert new["priklad"]["vysledek"]["hlasovani"][0]["url"] == "https://www.psp.cz/sqw/hlasy.sqw?g=97"


@pytest.mark.parametrize("stav", ["prijat", "castecne", "zamitnut"])
def test_normalize_priklad_rozhodnuto_bez_hlasovani_bez_verdiktu(stav):
    # rozhodnutý výsledek bez doloženého hlasování: verdikt do videa nejde (pravidlo pribeh), ani jako štítek stavu
    info = _info_9702(vysledek={"stav": stav, "pismena": "B", "stanovisko": None, "hlasovani": []})
    card = _card_9702()
    card["priklad"]["stav_text"] = "přijat ve 3. čtení"
    new, _, _ = normalize(card, CAPTION_9702, fmt="priklad", focus_info=[info], server_card=_server_999())
    assert new["priklad"]["vysledek"] == {"stav": stav, "hlasovani": []}
    assert "stav_text" not in new["priklad"]


@pytest.mark.parametrize("stav, text", [("ceka", "čeká na hlasování ve 3. čtení"),
                                        ("nehlasovatelny", "nehlasovalo se o něm"),
                                        ("nezaznel", "nezazněl ve 2. čtení")])
def test_normalize_priklad_nerozhodujici_stav_ma_text(stav, text):
    info = _info_9702(vysledek={"stav": stav, "pismena": "B", "stanovisko": None, "hlasovani": []})
    new, _, _ = normalize(_card_9702(), CAPTION_9702, fmt="priklad", focus_info=[info], server_card=_server_999())
    assert new["priklad"]["vysledek"]["stav"] == stav and new["priklad"]["stav_text"] == text


@pytest.mark.parametrize("fmt", ["predpo", "priklad"])
@pytest.mark.parametrize("srv", [None, {"stav": "neurceno", "pismena": None, "stanovisko": None, "hlasovani": []},
                                 "bez klíče"])
def test_normalize_stav_jen_ze_serveru(fmt, srv):
    # predpo a priklad: stav PN jen ze serveru; bez výsledku ze serveru (null, neurčeno, starší server bez klíče)
    # vypadne výsledek od modelu celý, i „čeká“ (pribeh ho nechá), a štítek stavu se nedoplní
    predpo = fmt == "predpo"
    card = _card_1796() if predpo else _card_9702()
    card[fmt]["vysledek"] = {"stav": "ceka", "text": "O návrhu se zatím nehlasovalo.", "hlasovani": []}
    info = _info_1796() if predpo else _info_9702()
    if srv == "bez klíče":
        del info["vysledek"]
    else:
        info["vysledek"] = srv
    new, _, notes = normalize(card, CAPTION_1796 if predpo else CAPTION_9702, fmt=fmt, focus_info=[info],
                              server_card=_server_235() if predpo else _server_999())
    assert "vysledek" not in new[fmt] and "stav_text" not in new[fmt], new[fmt]
    assert any(n.startswith(f"{fmt}: výsledek") for n in notes), notes


def test_normalize_jen_pole_schematu():
    card = _card_9702()
    card["pribeh"] = {"co": {"citace": "za změnou stojí zájmy průmyslu"}}
    card["priklad"]["doklad"]["pred"] = "cizí"
    card["priklad"]["navic"] = 1
    new, _, notes = normalize(card, CAPTION_9702, fmt="priklad", focus_info=[_info_9702()], server_card=_server_999())
    assert "pribeh" not in new and "navic" not in new["priklad"] and "pred" not in new["priklad"]["doklad"]
    assert any("schéma" in n for n in notes), notes


# --- kontrola: čísla, citace, limity, štítky AI ---

def test_predpo_cisla_mimo_data():
    card = _card_1796()
    card["predpo"]["zmena"]["po"] = "18 500 Kč"
    _, _, errs = _check("predpo", card)
    assert any(e.startswith("predpo: zmena.po") and "18500" in e for e in errs), errs
    card = _card_1796()
    card["predpo"]["praxe"]["text"] = "Stát by odváděl pojistné z 17 540 Kč, o 9 999 Kč víc."
    _, _, errs = _check("predpo", card)
    assert any(e.startswith("predpo: praxe.text") and "9999" in e for e in errs), errs


def test_priklad_cisla_mimo_data():
    card = _card_9702()
    card["priklad"]["priklad"]["kroky"][2] = "Po změně by zaplatil například 250 Kč."
    _, _, errs = _check("priklad", card)
    assert any(e.startswith("priklad: krok 3") and "250" in e for e in errs), errs


def test_predpo_citace_mimo_v_praxi():
    card = _card_1796()
    card["predpo"]["zmena"]["citace"] = "V čl. I bodě 1 se částka „18 362 Kč“ nahrazuje."
    caption = CAPTION_1796.replace(CITACE_1796, "V čl. I bodě 1 se částka „18 362 Kč“ nahrazuje.")
    _, _, errs = _check("predpo", card, caption)
    assert "data: predpo: citace není mezi ověřenými citacemi v_praxi" in errs
    assert _model(errs) == [], errs
    # jiné uvozovky a mezery nevadí
    card = _card_1796()
    card["predpo"]["zmena"]["citace"] = 'V čl. I bodě 1 se částka "18 362 Kč" nahrazuje  částkou "17 540 Kč".'
    _, _, errs = _check("predpo", card)
    assert not any("citace není mezi" in e for e in errs), errs


def test_priklad_citace_mimo_v_praxi():
    info = _info_9702(v_praxi=_praxe_9702(citace=["V § 12 odst. 2 se slova „do 30 dnů“ nahrazují slovy „do 60 dnů“."]))
    _, _, errs = _check("priklad", _card_9702(), info=info)
    assert "data: priklad: citace není mezi ověřenými citacemi v_praxi" in errs
    assert _model(errs) == [], errs


@pytest.mark.parametrize("fmt, change, needle", [
    ("predpo", {"v_praxi": None}, "data: predpo: PN nemá zobrazené vysvětlení v praxi"),
    ("predpo", {"v_praxi": _praxe_1796(pred=None)}, "data: predpo: vysvětlení v praxi nemá pred"),
    ("predpo", {"v_praxi": _praxe_1796(citace=[])}, "data: predpo: vysvětlení v praxi nemá citace"),
    ("priklad", {"v_praxi": None}, "data: priklad: PN nemá zobrazené vysvětlení v praxi"),
    ("priklad", {"v_praxi": _praxe_9702(priklad=None)}, "data: priklad: vysvětlení v praxi nemá priklad"),
    ("priklad", {"v_praxi": _praxe_9702(koho_se_tyka=[])}, "data: priklad: vysvětlení v praxi nemá koho_se_tyka"),
])
def test_chybi_vysvetleni_je_chyba_dat(fmt, change, needle):
    info = (_info_1796 if fmt == "predpo" else _info_9702)(**change)
    card = _card_1796() if fmt == "predpo" else _card_9702()
    _, _, errs = _check(fmt, card, info=info)
    assert any(e.startswith(needle) for e in errs), errs


def test_predpo_limity():
    card = _card_1796()
    card["predpo"]["zmena"]["pred"] = "Vládní návrh stanoví částku 18 362 Kč měsíčně " + "a další podrobnosti " * 3
    _, _, errs = _check("predpo", card)
    assert any(e.startswith("data: predpo: zmena.pred má") for e in errs), errs
    card = _card_1796()
    card["title"] = "Stát má platit pojistné z nižší částky, než navrhla vláda ve svém návrhu zákona"
    card["predpo"]["zmena"]["rozdil"] = "o 822 Kč méně na každou osobu a na každý měsíc"
    card["predpo"]["praxe"]["text"] = "Stát by odváděl pojistné z 17 540 Kč měsíčně. " * 5
    _, _, errs = _check("predpo", card)
    for prefix in ("predpo: titulek má", "predpo: zmena.rozdil má", "predpo: praxe.text má"):
        assert any(e.startswith(prefix) for e in errs), (prefix, errs)


def test_priklad_limity():
    card = _card_9702()
    card["priklad"]["koho"]["veta"] = "Poplatek za zkoušku by byl nižší " + "a týkalo by se to mnoha lidí " * 5
    card["priklad"]["priklad"]["kroky"][0] = "Uchazeč se přihlásí ke zkoušce " + "a pak čeká na termín zkoušky " * 4
    _, _, errs = _check("priklad", card)
    assert any(e.startswith("priklad: koho.veta má") for e in errs), errs
    assert any(e.startswith("priklad: krok 1 má") for e in errs), errs
    card = _card_9702()
    card["priklad"]["priklad"]["kroky"] = ["Uchazeč by zaplatil například 300 Kč."]
    _, _, errs = _check("priklad", card)
    assert any(e.startswith("priklad: modelový příklad má 1 krok") for e in errs), errs


@pytest.mark.parametrize("path", [("priklad", "koho", "ai"), ("priklad", "priklad", "ai")])
def test_priklad_bez_stitku_ai(path):
    for value in (None, False):
        card = _card_9702()
        part = card[path[0]][path[1]]
        if value is None:
            del part[path[2]]
        else:
            part[path[2]] = value
        _, _, errs = _check("priklad", card)
        assert any(e.startswith(f"priklad: {path[1]}") and "štítek" in e for e in errs), errs


def test_predpo_bez_stitku_ai():
    card = _card_1796()
    card["predpo"]["praxe"]["ai"] = False
    _, _, errs = _check("predpo", card)
    assert any(e.startswith("predpo: praxe") and "štítek" in e for e in errs), errs


def test_priklad_jmeno_v_kroku():
    card = _card_9702()
    card["priklad"]["priklad"]["kroky"][0] = "Firma Novák a syn přihlásí uchazeče ke zkoušce."
    _, _, errs = _check("priklad", card)
    assert any(e.startswith("priklad: krok 1") and "Novák" in e for e in errs), errs
    # zkratky a jednotky smí („Kč“, „DPH“), velké písmeno na začátku věty také
    card = _card_9702()
    card["priklad"]["priklad"]["kroky"][1] = "Podle vládního návrhu by zaplatil například 500 Kč včetně DPH."
    _, _, errs = _check("priklad", card)
    assert errs == [], errs


def test_priklad_cisla_jen_s_naprikladem():
    card = _card_9702()
    card["priklad"]["priklad"]["kroky"][1] = "Podle vládního návrhu by zaplatil 500 Kč."
    _, _, errs = _check("priklad", card)
    assert any(e.startswith("priklad: čísla v modelovém příkladu") for e in errs), errs
    assert not any(e.startswith("data:") for e in errs)
    # bez čísel v krocích slovo „například“ nutné není
    card = _card_9702()
    card["priklad"]["priklad"]["kroky"] = ["Uchazeč se přihlásí ke zkoušce.", "Po změně by zaplatil méně."]
    _, _, errs = _check("priklad", card)
    assert errs == [], errs


def test_priklad_popisek_cisla_z_prikladu_s_naprikladem():
    caption = CAPTION_9702.replace("zaplatil například 500 Kč", "zaplatil 500 Kč")
    _, _, errs = _check("priklad", _card_9702(), caption)
    assert any(e.startswith("priklad: popisek uvádí čísla z modelového příkladu") for e in errs), errs
    # štítek „příklad AI, ne skutečný případ“ je povinný i v popisku
    caption = CAPTION_9702.replace("Modelový příklad od AI, ne skutečný případ:", "Třeba:")
    _, _, errs = _check("priklad", _card_9702(), caption)
    assert any(e.startswith("priklad: popisek musí") for e in errs), errs
    # čísla ve shrnutí AI před příkladem (z textu PN) „například“ nepotřebují; „není skutečný případ“ označení splní
    caption = CAPTION_9702.replace(
        "Shrnutí AI: poplatek za zkoušku by byl nižší. Modelový příklad od AI, ne skutečný případ: uchazeč by podle "
        "vládního návrhu zaplatil například 500 Kč, po změně 300 Kč.",
        "Shrnutí AI: poplatek by klesl z 500 Kč na 300 Kč. Modelový příklad od AI, není skutečný případ: uchazeč "
        "se přihlásí ke zkoušce a zaplatí méně.")
    _, _, errs = _check("priklad", _card_9702(), caption)
    assert errs == [], errs
    # příklad přes dvě věty: druhá věta s čísly bez „například“ neprojde
    caption = CAPTION_9702.replace("zaplatil například 500 Kč, po změně 300 Kč.",
                                   "nic neplatil. Po změně by zaplatil 300 Kč.")
    _, _, errs = _check("priklad", _card_9702(), caption)
    assert any(e.startswith("priklad: popisek uvádí čísla z modelového příkladu") for e in errs), errs


def test_cisla_vedle_sebe_v_datech():
    # dvě čísla vedle sebe v datech („v roce 2027 500 Kč“) se nesmí slít v jedno: „500 Kč“ v kartě projde
    info = _info_9702(v_praxi=_praxe_9702(v_praxi="Uchazeč by v roce 2027 500 Kč nezaplatil, jen 300 Kč."))
    card = _card_9702()
    card["priklad"]["koho"]["veta"] = "Poplatek by v roce 2027 klesl."
    _, _, errs = _check("priklad", card, info=info)
    assert errs == [], errs


@pytest.mark.parametrize("zdroj, ok", [
    ("PN 9702", True), ("PN 9702, bod 1", True), ("PN 9702, čl. I bod 3", True), ("PN 9702, § 12 odst. 1", True),
    ("PN 9702, písm. c)", True),
    ("PN 9701", False), ("PN 97021", False), ("PN 9702 podle Test Poslankyně", False),
    ("PN 9702, Test Poslankyně", False), ("Pozměňovací návrh 9702", False), ("text PN 9702", False),
    ("PN 9702, bod 1 a další věci, které model napsal navíc", False),
])
def test_zdroj_citace(zdroj, ok):
    card = _card_9702()
    card["priklad"]["doklad"]["zdroj"] = zdroj
    _, _, errs = _check("priklad", card)
    bad = [e for e in errs if e.startswith("priklad: doklad.zdroj")]
    assert (bad == []) is ok, errs
    card = _card_1796()
    card["predpo"]["zmena"]["zdroj"] = zdroj.replace("9702", "1796")
    _, _, errs = _check("predpo", card)
    bad = [e for e in errs if e.startswith("predpo: zmena.zdroj")]
    assert (bad == []) is ok, errs


# --- zadání, návody, vzory ---

def test_podklady_a_navody(tmp_path):
    prepare_workdir(tmp_path, 235)
    pod = tmp_path / "podklady"
    for fmt in ("predpo", "priklad"):
        assert (pod / f"{fmt}.md").is_file()
        assert json.loads((pod / f"vzor-{fmt}.json").read_text(encoding="utf-8"))["format"] == fmt
        task = build_prompt(ct=235, formats=[fmt], workdir=tmp_path).split("Úkol:")[1]
        assert f"podklady/{fmt}.md" in task and "variant-2" not in task
        text = (PROMPTS / f"{fmt}.md").read_text(encoding="utf-8")
        assert "over_citaci" in text and "nekopíruj" in text and "zadani.md" in text
        assert "ai` = `true`" in text
    assert "například" in (PROMPTS / "priklad.md").read_text(encoding="utf-8")
    assert "ne skutečný případ" in (PROMPTS / "priklad.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("fmt", ["predpo", "priklad"])
def test_navod_kartu_vzdy_zapise(fmt):
    # odmítnutí karty by z chyby dat udělalo „chybí soubor card.json“ a úloha by skončila jako content bez náhrady
    # scénáře; data chybějící předem hlídá generate, zbytek ohlásí kontrola chybou „data:“
    text = (PROMPTS / f"{fmt}.md").read_text(encoding="utf-8")
    assert "kartu nepiš" not in text and "Kartu zapiš vždy" in text
    if fmt == "predpo":
        assert "nejlepší zkrácení" in text


def test_pribeh_navod_reasons_jen_k_pn():
    text = (PROMPTS / "pribeh.md").read_text(encoding="utf-8")
    assert "pn_other_law" in text and "mění i jiný zákon" in text
    assert "ferove" in text and "zobrazen" in text


def test_zadani_vysvetleni_v_praxi(tmp_path):
    prepare_workdir(tmp_path, 999)
    info = _info_9702(priznaky={"other_laws": ["998/2026"]})
    write_focus(tmp_path, [9702], [info], outcome=True, practice=True)
    text = (tmp_path / "podklady" / "zadani.md").read_text(encoding="utf-8")
    assert "Například uchazeč, který se přihlásí ke zkoušce" in text
    assert f"„{CITACE_9702}“" in text and "uchazeči o zkoušku" in text
    assert "- PN mění i jiný zákon než návrh (pravidlo z textu PN): 998/2026 Sb." in text
    # bez vysvětlení: řádek, že ho server neposlal
    write_focus(tmp_path, [9702], [_info_9702(v_praxi=None)], outcome=True, practice=True)
    assert "vysvětlení v praxi: server ho neposlal" in (tmp_path / "podklady" / "zadani.md").read_text(encoding="utf-8")
    # ostatní formáty vysvětlení v zadání nemají
    write_focus(tmp_path, [9702], [info], outcome=True)
    assert "Například uchazeč" not in (tmp_path / "podklady" / "zadani.md").read_text(encoding="utf-8")


def test_scenare_workeru_maji_navod_a_vzor():
    # worker v claim hlásí jen scénáře, pro které má návod a vzor
    assert formats.WORKER_SCENARIOS == ("predpo", "priklad")
    for fmt in formats.WORKER_SCENARIOS:
        assert fmt in formats.PN_V2_FORMATS
        assert (PROMPTS / f"{fmt}.md").is_file() and list(EXAMPLES.glob(f"{fmt}-*.json")), fmt
    assert set(formats.SCENAR_DATA_FORMATS) == {"stopa", "predpo", "priklad"}


def test_stary_server_bez_scenare_je_pribeh():
    # claim staršího serveru bez klíče scenar: běžný PN s výsledkem jde jako dřív do příběhu
    info = _info_1796()
    for key in ("v_praxi", "priznaky", "druh_dokumentu", "k_pn"):
        del info[key]
    assert formats.story_variant([1796], [info], None) == ("template_pn_v1", "pribeh")


# --- generate(): data předem, konec po chybách dat, rozvržení ---

@pytest.fixture
def fake(monkeypatch):
    # card None = model kartu ani popisek nenapíše (odmítne); timed_out = běh vyprší
    state = {"calls": [], "card": _card_1796(), "caption": CAPTION_1796, "repair": None, "layout": [],
             "timed_out": False}

    def run_claude(prompt, *, workdir, mcp_config, model, timeout_s=1200):
        state["calls"].append(prompt)
        d = Path(workdir) / "variant-1"
        d.mkdir(parents=True, exist_ok=True)
        card, caption = state["card"], state["caption"]
        if "OPRAVA:" in prompt and state["repair"] is not None:
            card, caption = state["repair"]
        if card is not None:
            (d / "card.json").write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
            (d / "caption.txt").write_text(caption, encoding="utf-8")
        log = Path(workdir) / "claude.log"
        log.write_text("log", encoding="utf-8")
        to = state["timed_out"]
        return ClaudeRun(ok=not to, returncode=None if to else 0, timed_out=to, log_path=log)

    def render_reel(card, out_path, *, template="template", orientation="portrait", **kw):
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(b"mp4")

    def probe(p):
        if Path(p).name.endswith("-sirka.mp4"):
            return VideoInfo("h264", "aac", 1920, 1080, 30.0, 3)
        return VideoInfo("h264", "aac", 1080, 1920, 30.0, 3)

    monkeypatch.setattr(gen, "run_claude", run_claude)
    monkeypatch.setattr(gen, "render_reel", render_reel)
    monkeypatch.setattr(gen, "check_layout", lambda card, template, orientation="portrait":
                        list(state["layout"]) if orientation == "portrait" else [])
    monkeypatch.setattr(gen, "probe", probe)
    return state


def _run(tmp_path, fmt="predpo", info=None, **kw):
    predpo = fmt == "predpo"
    server = _server_235() if predpo else _server_999()
    args = dict(ct=server["ct"], card_v2=server, reason_keys=[], has_amendments=False, out=tmp_path / "out",
                mcp_config=tmp_path / "mcp.json", focus_pn=[1796 if predpo else 9702],
                focus_info=[info or (_info_1796() if predpo else _info_9702())], scenar=fmt, render=False)
    args.update(kw)
    return gen.generate(**args)


def test_generate_predpo_jedna_varianta(tmp_path, fake):
    r = _run(tmp_path)
    assert r.ok and not r.data_only and r.formats == ["predpo"], r.variants[0].errors
    assert [(v.n, v.template, v.format) for v in r.variants] == [(1, "template_pn_v2", "predpo")]
    task = fake["calls"][0].split("Úkol:")[1]
    assert "podklady/predpo.md" in task
    zadani = (tmp_path / "out" / "podklady" / "zadani.md").read_text(encoding="utf-8")
    assert "o 822 Kč méně než podle vládního návrhu" in zadani and "hlasování č. 399" in zadani


def test_generate_stop_on_data_errors(tmp_path, fake):
    # citace karty není mezi ověřenými citacemi v_praxi: po 1. cíleném běhu zbývají jen chyby „data:“ → konec
    info = _info_1796(v_praxi=_praxe_1796(citace=["V čl. I bodě 2 se slova „1. ledna“ nahrazují slovy „1. července“."]))
    r = _run(tmp_path, info=info)
    assert not r.ok and r.data_only
    assert len(fake["calls"]) == 2 and r.model_runs == 2 and "OPRAVA:" in fake["calls"][1]
    errs = r.variants[0].errors
    assert "data: predpo: citace není mezi ověřenými citacemi v_praxi" in errs
    saved = json.loads((tmp_path / "out" / "vysledek.json").read_text(encoding="utf-8"))
    assert saved["data_only"] is True


def test_generate_chyby_modelu_cerpaji_rozpocet(tmp_path, fake):
    # chyba modelu (číslo mimo data) se opravuje až do rozpočtu, data_only zůstane False
    fake["card"]["predpo"]["zmena"]["po"] = "18 500 Kč"
    r = _run(tmp_path)
    assert not r.ok and not r.data_only and len(fake["calls"]) == gen.BUDGET_RUNS


def test_generate_po_oprave_modelu_zbyly_data(tmp_path, fake):
    # 1. běh: chyba modelu i dat; oprava spraví chybu modelu, zbude jen chyba dat → konec po 2 bězích
    info = _info_1796(v_praxi=_praxe_1796(citace=["V čl. I bodě 2 se slova „1. ledna“ nahrazují slovy „1. července“."]))
    bad = copy.deepcopy(fake["card"])
    bad["predpo"]["zmena"]["po"] = "18 500 Kč"
    fake["card"], fake["repair"] = bad, (_card_1796(), CAPTION_1796)
    r = _run(tmp_path, info=info)
    assert r.data_only and len(fake["calls"]) == 2


@pytest.mark.parametrize("fmt, change", [
    ("predpo", {"v_praxi": None}), ("predpo", {"v_praxi": _praxe_1796(po=None)}),
    ("priklad", {"v_praxi": None}), ("priklad", {"v_praxi": _praxe_9702(citace=[])}),
])
def test_generate_bez_vysvetleni_nespusti_model(tmp_path, fake, fmt, change):
    info = (_info_1796 if fmt == "predpo" else _info_9702)(**change)
    r = _run(tmp_path, fmt=fmt, info=info)
    assert not r.ok and r.data_only and fake["calls"] == [] and r.model_runs == 0
    assert [(v.template, v.format) for v in r.variants] == [("template_pn_v2", fmt)]
    assert r.variants[0].errors[0].startswith(f"data: {fmt}:"), r.variants[0].errors


def test_generate_preteceni_je_chyba_dat(tmp_path, fake):
    # přetečení i po fit() ve formátech predpo a priklad: chyba dat (návrh, oddíl 4)
    fake["layout"] = ["scene:s2-pp-praxe: přetéká o 40 px (predpo.praxe.text 190 znaků)"]
    r = _run(tmp_path, render=True)
    assert not r.ok and r.data_only and len(fake["calls"]) == 2
    assert r.variants[0].errors == ["data: predpo: rozvržení: scene:s2-pp-praxe: přetéká o 40 px "
                                    "(predpo.praxe.text 190 znaků)"]


@pytest.mark.parametrize("err, data", [
    ("scene:s2-pp-praxe: přetéká o 40 px (predpo.praxe.text 190 znaků)", True),
    ("scene:s2-pr-priklad: text přetéká", True),
    ("scene:s2-pp-zmena: text useknutý uprostřed slova", True),
    ("scene:s2-pp-stav: mimo bezpečnou zónu", False),
    ("kontrola rozvržení selhala: RuntimeError: Chromium spadl", False),
])
def test_as_data_errors_jen_delka_textu(err, data):
    # chybou dat je jen přetečení po fit() a text useknutý kvůli délce; bezpečná zóna a ostatní jsou chyba šablony
    # a předponu „data:“ nedostanou (jinak by se schovaly za náhradu scénáře)
    from hlidac_reels.generator.validate import as_data_errors
    for fmt in ("predpo", "priklad"):
        assert as_data_errors(fmt, [err]) == ([f"data: {fmt}: rozvržení: {err}"] if data else [err])
    assert as_data_errors("stopa", [err]) == [err] and as_data_errors(None, [err]) == [err]


def test_as_data_errors_z_check_layout(monkeypatch):
    # texty chyb z check_layout: přetečení a useknuté slovo jsou chyba dat, bezpečná zóna ne
    import hlidac_reels.render as render
    from hlidac_reels.generator.validate import as_data_errors, check_layout
    boxes = {"scene:s2-pp-praxe": {"top": 300, "bottom": 900, "left": 60, "right": 1020, "overflow": True,
                                   "overflow_px": 12, "over": [{"m": "predpo.praxe.text", "len": 190}],
                                   "cut_mid_word": True},
             "scene:s2-pp-stav": {"top": 100, "bottom": 900, "left": 60, "right": 1020, "overflow": False,
                                  "cut_mid_word": False}}
    monkeypatch.setattr(render, "measure_blocks", lambda card, template, orientation="portrait": boxes)
    errs = as_data_errors("predpo", check_layout({**_card_1796(), "score": 45}, "template_pn_v2"))
    assert errs == ["data: predpo: rozvržení: scene:s2-pp-praxe: přetéká o 12 px (predpo.praxe.text 190 znaků)",
                    "data: predpo: rozvržení: scene:s2-pp-praxe: text useknutý uprostřed slova",
                    "scene:s2-pp-stav: mimo bezpečnou zónu"], errs


def test_generate_bezpecna_zona_neni_chyba_dat(tmp_path, fake):
    # chyba šablony (mimo bezpečnou zónu) se nehlásí jako chyba dat: běh není data_only, server nezkouší jiný scénář
    fake["layout"] = ["scene:s2-pp-stav: mimo bezpečnou zónu"]
    r = _run(tmp_path, render=True)
    assert not r.ok and not r.data_only, r.variants[0].errors
    assert r.variants[0].errors == ["scene:s2-pp-stav: mimo bezpečnou zónu"]


def test_generate_stopa_bez_ciloveho_pn_je_data_only(tmp_path, fake):
    from test_gen_stopa import _info, _server_card
    r = gen.generate(ct=999, card_v2=_server_card(), reason_keys=[], has_amendments=False, out=tmp_path / "out",
                     mcp_config=tmp_path / "mcp.json", focus_pn=[9775], focus_info=[_info(k_pn=None)], render=False)
    assert not r.ok and r.data_only and fake["calls"] == []


def test_generate_pribeh_neni_data_only(tmp_path, fake):
    # příběh PN chyby dat nemá a nekončí dřív (záloha všech scénářů)
    fake["card"] = {"format": "pribeh"}
    r = _run(tmp_path, scenar="pribeh")
    assert not r.ok and not r.data_only and len(fake["calls"]) == gen.BUDGET_RUNS


# --- model kartu nenapíše (odmítne): chyba dat jen tam, kde data mezeru opravdu mají ---

LONG_PRED = "Vládní návrh stanoví, že stát platí pojistné z částky 18 362 Kč měsíčně za každou osobu, za kterou ho platí."


def test_generate_predpo_bez_karty_s_dlouhym_stavem_je_chyba_dat(tmp_path, fake):
    # jediná mezera v datech, kterou generate předem nevidí: stav před nebo po ze serveru nad limitem 90 znaků.
    # Model kartu nenapíše ani po opravě → konec po 2 bězích jako chyba dat (worker pošle scenar_data)
    assert len(LONG_PRED) > 90
    fake["card"] = None
    r = _run(tmp_path, info=_info_1796(v_praxi=_praxe_1796(pred=LONG_PRED)))
    assert not r.ok and r.data_only and len(fake["calls"]) == 2
    errs = r.variants[0].errors
    assert any(e.startswith("data: predpo: model kartu nenapsal") and "stav před" in e for e in errs), errs
    assert "chybí soubor card.json" not in errs
    # opravný běh dostal chybu s pokynem napsat nejlepší zkrácení
    assert "nejlepší zkrácení" in fake["calls"][1]


def test_generate_predpo_bez_karty_kratke_stavy_je_chyba_modelu(tmp_path, fake):
    # stav před i po se do limitu vejde (model je mohl opsat): chybějící karta je selhání modelu, ne chyba dat
    fake["card"] = None
    r = _run(tmp_path)
    assert not r.ok and not r.data_only and len(fake["calls"]) == gen.BUDGET_RUNS
    assert "chybí soubor card.json" in r.variants[0].errors
    assert not any(e.startswith("data:") for e in r.variants[0].errors)


def test_generate_priklad_bez_karty_je_chyba_modelu(tmp_path, fake):
    # priklad má všechny podmínky dat ověřené předem: chybějící karta je vždy selhání modelu
    fake["card"] = None
    info = _info_9702(v_praxi=_praxe_9702(pred=LONG_PRED))
    r = _run(tmp_path, fmt="priklad", info=info)
    assert not r.ok and not r.data_only and len(fake["calls"]) == gen.BUDGET_RUNS
    assert "chybí soubor card.json" in r.variants[0].errors


def test_generate_predpo_bez_karty_po_timeoutu_neni_chyba_dat(tmp_path, fake):
    # vypršený běh: není jisté, co by model stihl, chyba dat to není
    fake["card"], fake["timed_out"] = None, True
    r = _run(tmp_path, info=_info_1796(v_praxi=_praxe_1796(po=LONG_PRED)))
    assert not r.ok and not r.data_only and len(fake["calls"]) == gen.BUDGET_RUNS
    assert "běh claude -p vypršel (timeout)" in r.variants[0].errors


def test_generate_predpo_karta_bez_popisku_je_chyba_modelu(tmp_path, fake, monkeypatch):
    # karta zapsaná bez popisku: model selhal, i s dlouhým stavem ze serveru
    real = fake["card"]

    def no_caption(prompt, *, workdir, **kw):
        fake["calls"].append(prompt)
        d = Path(workdir) / "variant-1"
        d.mkdir(parents=True, exist_ok=True)
        (d / "card.json").write_text(json.dumps(real, ensure_ascii=False), encoding="utf-8")
        log = Path(workdir) / "claude.log"
        log.write_text("log", encoding="utf-8")
        return ClaudeRun(ok=True, returncode=0, timed_out=False, log_path=log)
    monkeypatch.setattr(gen, "run_claude", no_caption)
    r = _run(tmp_path, info=_info_1796(v_praxi=_praxe_1796(pred=LONG_PRED)))
    assert not r.ok and not r.data_only and "chybí soubor caption.txt" in r.variants[0].errors


# --- vizuální styl šablony template_pn_v2 (claim `styl`): jen rozvržení a render, karta ho nenese ---

def _record_style(monkeypatch, fake):
    seen = {"layout": [], "render": []}

    def check_layout(card, template, orientation="portrait"):
        seen["layout"].append((card.get("styl"), orientation))
        return list(fake["layout"]) if orientation == "portrait" else []

    def render_reel(card, out_path, *, template="template", orientation="portrait", **kw):
        seen["render"].append((card.to_dict().get("styl"), orientation))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(b"mp4")
    monkeypatch.setattr(gen, "check_layout", check_layout)
    monkeypatch.setattr(gen, "render_reel", render_reel)
    return seen


@pytest.mark.parametrize("styl, expected", [("podpis", "podpis"), ("zaklad", "zaklad"), (None, "zaklad"),
                                            ("neznamy", "zaklad")])
def test_generate_styl_do_rozvrzeni_a_renderu(tmp_path, fake, monkeypatch, styl, expected):
    seen = _record_style(monkeypatch, fake)
    r = _run(tmp_path, render=True, styl=styl)
    assert r.ok and r.variants[0].style == expected, r.variants[0].errors
    assert seen["layout"] == [(expected, "portrait"), (expected, "landscape")]
    assert seen["render"] == [(expected, "portrait"), (expected, "landscape")]
    card = json.loads((tmp_path / "out" / "variant-1" / "card.json").read_text(encoding="utf-8"))
    assert "styl" not in card
    state = json.loads((tmp_path / "out" / "state.json").read_text(encoding="utf-8"))
    assert state["variants"]["1"]["styl"] == expected


def test_generate_jiny_styl_jen_novy_render(tmp_path, fake, monkeypatch):
    # opětovné vydání s jiným stylem: kontrola rozvržení a render znovu, model se nespouští
    seen = _record_style(monkeypatch, fake)
    assert _run(tmp_path, render=True, styl="zaklad").ok
    calls = len(fake["calls"])
    assert _run(tmp_path, render=True, styl="zaklad").ok and seen["render"].count(("zaklad", "portrait")) == 1
    r = _run(tmp_path, render=True, styl="podpis")
    assert r.ok and len(fake["calls"]) == calls
    assert seen["render"][-2:] == [("podpis", "portrait"), ("podpis", "landscape")]


def test_generate_pribeh_bez_stylu(tmp_path, fake, monkeypatch):
    seen = _record_style(monkeypatch, fake)
    fake["card"] = {"format": "pribeh"}
    r = _run(tmp_path, scenar="pribeh", styl="podpis")
    assert r.variants[0].template == "template_pn_v1" and r.variants[0].style is None
    assert all(s is None for s, _ in seen["layout"])
