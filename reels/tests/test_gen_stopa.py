"""Generátor a formát `stopa` (šablona template_pn_v2): výběr varianty, zadání, normalizace údajů serveru a kontrola
zákazů (rozhodnutí 1, posudek D5, věta o zákonu z 05-zakon-168-2025.md). Všechno syntetické: PN 97xx, tisk 999,
firmy „Příklad, s.r.o.“ a „Vzor k.s.“, prostředník „Jan Vzorový“, autorka „Test Poslankyně“."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

import hlidac_reels.generator.generate as gen
from conftest import load_fixture
from hlidac_reels.generator import formats
from hlidac_reels.generator.claude import build_prompt, prepare_workdir, write_focus
from hlidac_reels.generator.normalize import LEGAL_FORMS, STOPA_SUBJECT, ZAKON_VETA, normalize
from hlidac_reels.generator.validate import CLOSING, _stopa_block, validate_variant

FIXTURE = "stopa-pn-9775.json"
CONTRACT = Path(__file__).resolve().parents[2] / "tests" / "contract" / "pn-kind.json"
# syntetický text dokumentu stopa (kontrakt pn-kind.json, případ „stopa“) a normativní část cílového PN 9701
DOC_TEXT = next(c for c in json.loads(CONTRACT.read_text(encoding="utf-8")) if c["nazev"] == "stopa")["text"]
SENTENCE = DOC_TEXT.split("\n\n")[-1]
TEXT_ZMEN = "1. V § 5 odst. 2 se slova „do 30 dnů“ nahrazují slovy „do 60 dnů“."
JUSTIFICATION = "Tento dokument podle svého textu doplňuje odůvodnění PN 9701."

# popisek podle návrhu 3.1 se syntetickými hodnotami a pevnou větou o zákonu
CAPTION = (
    "Dokument vedený jako PN 9775 ke zkušebnímu zákonu není nový pozměňovací návrh. Doplňuje legislativní stopu "
    "k PN 9701 a text zákona nemění. Podala ho Test Poslankyně (KDU-ČSL) 7. prosince 2026.\n\n"
    "PN 9701 podle shrnutí AI prodlužuje lhůtu v § 5 odst. 2. V jeho textu stojí: „V § 5 odst. 2 se slova "
    "„do 30 dnů“ nahrazují slovy „do 60 dnů“.“ Čeká na hlasování ve 3. čtení.\n\n"
    "V textu doplnění stojí: „Návrh textu pozměňovacího návrhu č. 9701 připravila a předala společnost Příklad, "
    "s.r.o., a to prostřednictvím […], který jednal v zájmu společnosti Vzor k.s.“ Jméno fyzické osoby vynecháváme.\n\n"
    f"{ZAKON_VETA}\n\n{CLOSING}\n\n#snemovna #zakony #cosepece #legislativnistopa"
)


def _info(**change) -> dict:
    """Údaje claimu nového serveru (ReelJobs::pnInfo) o dokumentu stopa 9775 k PN 9701."""
    info = {"cislo": 9775, "osoba": "Test Poslankyně", "cas": "2026-12-07 10:30:00",
            "titulek": "Doplňuje odůvodnění PN 9701", "url_psp": "https://www.psp.cz/sqw/sd.sqw?cd=9775&o=10",
            "id_osoba": 1, "klub": "KDU-ČSL", "klub_ke_dni": "2026-12-07", "has_text": True, "spolu": 0,
            "druh_dokumentu": "stopa",
            "druh_signaly": {"ma_text": True, "zmena": False, "odkaz_pn": [9701], "lobby": True},
            "k_pn": {"cislo": 9701, "stav": "ceka", "stav_text": "čeká na hlasování ve 3. čtení",
                     "url_psp": "https://www.psp.cz/sqw/sd.sqw?cd=9701&o=10", "has_text": True,
                     "text_zmen": TEXT_ZMEN},
            "vysledek": None, "text_dokumentu": DOC_TEXT}
    info.update(change)
    return info


def _server_card() -> dict:
    """Karta tisku ze serveru (card_v2), ze které normalizace bere ct, název, fázi, odkaz a datum dat."""
    fx = load_fixture(FIXTURE)
    return {k: fx[k] for k in ("ct", "nazev", "faze", "url", "data_date")} | {"score": 40, "reasons": []}


def _card() -> dict:
    """Karta po normalizaci: fixture šablony a autor dokumentu ze serveru (`pn_autor`, kontrola autora v popisku)."""
    card = copy.deepcopy(load_fixture(FIXTURE))
    card["pn_autor"] = [{"cislo": 9775, "jmeno": "Test Poslankyně", "klub": "KDU-ČSL", "spolu": 0}]
    return card


def _model_card() -> dict:
    """Karta, jak ji píše model: jen pole M z tabulky 3.1 (bez údajů serveru)."""
    fx = load_fixture(FIXTURE)
    k = fx["stopa"]["k_pn"]
    return {"title": fx["title"], "perex": fx["perex"], "zdroje": fx["zdroje"],
            "stopa": {"k_pn": {"co_meni": k["co_meni"], "citace": k["citace"], "zdroj": k["zdroj"]},
                      "podnet": {"casti": list(fx["stopa"]["podnet"]["casti"]),
                                 "zdroj": fx["stopa"]["podnet"]["zdroj"]}}}


def _normalize(card: dict, caption: str = CAPTION, info: dict | None = None):
    return normalize(card, caption, fmt="stopa", focus_info=[info or _info()], server_card=_server_card())


def _errors(card: dict, caption: str = CAPTION, info: dict | None = None) -> list[str]:
    return validate_variant(card, caption, template="template_pn_v2", ct=999, reason_keys=["deadline_cut"],
                            fmt="stopa", focus_pn=[9775], focus_info=[info or _info()])


def _check(card: dict, caption: str = CAPTION, info: dict | None = None) -> tuple[dict, list[str]]:
    """Normalizace a kontrola jako v generate._check."""
    card, caption, _ = _normalize(card, caption, info)
    return card, _errors(card, caption, info)


# --- výběr varianty ---

def test_story_variant_stopa():
    assert formats.story_variant([9775], [_info()]) == ("template_pn_v2", "stopa")
    # starší server klíč k_pn neposílá: stopa jako dřív podle výsledku (pribeh), bez výsledku nic
    old = _info()
    del old["k_pn"]
    assert formats.story_variant([9775], [old]) == ("template_pn_v1", "pribeh")
    del old["vysledek"]
    assert formats.story_variant([9775], [old]) is None
    # stopa bez cílového PN od nového serveru (k_pn null): pořád formát stopa, ne rámování příběhu (#168);
    # kontrola pak vrátí chybu „data:“ a video nevznikne (test_stopa_server_bez_ciloveho_pn)
    assert formats.story_variant([9775], [_info(k_pn=None)]) == ("template_pn_v2", "stopa")
    # dodatek formát stopa nedostane (posudek D4)
    assert formats.story_variant([9775], [_info(druh_dokumentu="dodatek")]) == ("template_pn_v1", "pribeh")
    assert formats.story_variant([9775], [_info(druh_dokumentu="bezny", k_pn=None)]) == ("template_pn_v1", "pribeh")
    # scénář ze serveru má přednost
    assert formats.story_variant([9775], [_info()], scenar="predpo") == ("template_pn_v2", "predpo")
    assert formats.story_variant([9775], [_info()], scenar="pribeh") == ("template_pn_v1", "pribeh")
    assert formats.story_variant([9775], [_info()], scenar="nesmysl") == ("template_pn_v2", "stopa")
    # společné video víc PN zůstává v2 + v3
    assert formats.story_variant([9775, 9776], [_info(), _info(cislo=9776)]) is None
    assert formats.PN_V2_TEMPLATE == "template_pn_v2" and formats.STOPA == "stopa"
    assert formats.PN_V2_FORMATS == ("stopa", "predpo", "priklad", "prehled")


# --- zadání a návod ---

def test_zadani_stopa(tmp_path):
    prepare_workdir(tmp_path, 999)
    pod = tmp_path / "podklady"
    assert (pod / "stopa.md").is_file()
    vzor = json.loads((pod / "vzor-stopa.json").read_text(encoding="utf-8"))
    assert vzor["format"] == "stopa" and vzor["stopa"]["zakon"]["veta"] == ZAKON_VETA
    write_focus(tmp_path, [9775], [_info()])
    text = (pod / "zadani.md").read_text(encoding="utf-8")
    assert "- druh dokumentu: legislativní stopa" in text
    assert "- dokument doplňuje PN 9701 (stav: čeká na hlasování ve 3. čtení)" in text
    # text dokumentu model čte přes MCP, do zadání se nepíše
    assert "Vzorového" not in text and "Příklad" not in text
    # běžný PN řádek o druhu nemá
    write_focus(tmp_path, [9775], [_info(druh_dokumentu="bezny", k_pn=None)])
    assert "druh dokumentu" not in (pod / "zadani.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("stav, stav_text, line", [
    ("ceka", "čeká na hlasování ve 3. čtení", "stav: čeká na hlasování ve 3. čtení"),
    ("neurceno", "výsledek nelze určit", "stav: výsledek nelze určit"),
    ("nehlasovatelny", "nehlasovalo se o něm (nehlasovatelný)", "stav: nehlasovalo se o něm (nehlasovatelný)"),
    ("nezaznel", "nezazněl ve 2. čtení", "stav: nezazněl ve 2. čtení"),
    (None, None, "stav: výsledek hlasování zatím není"),
    ("ceka", None, "stav: výsledek hlasování zatím není"),
    # stav bez textu (jiný server): „zatím není“ by mohla být nepravda, model stav v popisku neuvede
    ("neurceno", None, "stav neuveden, v popisku ho neuváděj"),
])
def test_zadani_stopa_stav_ciloveho_pn(tmp_path, stav, stav_text, line):
    # „výsledek hlasování zatím není“ jen bez výsledku nebo u stavu ceka (nález 6)
    prepare_workdir(tmp_path, 999)
    info = _info()
    info["k_pn"] = dict(info["k_pn"], stav=stav, stav_text=stav_text)
    write_focus(tmp_path, [9775], [info])
    text = (tmp_path / "podklady" / "zadani.md").read_text(encoding="utf-8")
    assert f"- dokument doplňuje PN 9701 ({line})" in text, text
    if stav not in (None, "ceka"):
        assert "zatím není" not in text


def test_prompt_stopa(tmp_path):
    task = build_prompt(ct=999, formats=["stopa"], workdir=tmp_path).split("Úkol:")[1]
    assert "podklady/stopa.md" in task and "Varianta N = 1" in task and "variant-2" not in task
    assert "v3.md" not in task and "tolik subagentů" in task
    text = (Path(gen.__file__).parent / "prompts" / "stopa.md").read_text(encoding="utf-8")
    assert "over_citaci" in text and "[…]" in text and "nekopíruj" in text
    assert ZAKON_VETA in text and "#lobbing" in text


def test_vzor_pro_model_projde_kontrolou():
    # vzor karty, ze kterého model opisuje tvar, musí sám projít pravidly formátu
    card = json.loads((Path(gen.__file__).parent / "examples" / "stopa-9775.json").read_text(encoding="utf-8"))
    card, errs = _check(card)
    assert errs == []


# --- normalizace ---

def test_normalize_stopa_server_fields():
    card = _card()
    card["reasons"] = [{"key": "deadline_cut", "label": "Zkrácená lhůta", "points": 15}]
    card["score"] = 7
    card["stopa"]["autor"] = {"jmeno": "Jiný Člověk", "klub": "ANO"}
    card["stopa"]["k_pn"]["stav"] = "prijat"
    card["stopa"]["zakon"]["veta"] = "Vlastní věta modelu o zákonu."
    card["stopa"]["zakon"]["veta_oduvodneni"] = None
    new, caption, notes = _normalize(card)
    assert new["reasons"] == [] and new["score"] == 0
    assert new["stopa"]["autor"] == {"jmeno": "Test Poslankyně", "klub": "KDU-ČSL", "spolu": 0}
    assert new["stopa"]["k_pn"]["stav"] == "ceka"
    assert new["stopa"]["k_pn"]["stav_text"] == "čeká na hlasování ve 3. čtení"
    assert new["stopa"]["zakon"]["veta"] == ZAKON_VETA
    assert new["stopa"]["zakon"]["veta_oduvodneni"] == JUSTIFICATION
    assert any("reasons" in n for n in notes) and any("score" in n for n in notes)
    assert any("zákon" in n for n in notes) and any("autor" in n for n in notes)
    assert card["reasons"] and card["score"] == 7  # vstupní karta beze změny
    # text bez „k odůvodnění pozměňovacího návrhu č. 9701“: druhý řádek věty o zákonu vypadne
    other = _info(text_dokumentu=DOC_TEXT.replace("k odůvodnění pozměňovacího návrhu č. 9701", "k návrhu"))
    new, _, _ = _normalize(_card(), info=other)
    assert new["stopa"]["zakon"]["veta_oduvodneni"] is None


def test_normalize_doplni_kartu_od_modelu():
    # model píše jen pole M; zbytek karty doplní normalizace ze serveru a z konstant (= fixture šablony)
    new, caption, notes = _normalize(_model_card())
    fx = _card()
    assert new["stopa"] == fx["stopa"]
    for key in ("format", "ct", "nazev", "faze", "url", "data_date", "score", "reasons", "quote", "quote_source",
                "verified", "title", "perex", "zdroje"):
        assert new[key] == fx[key], key
    assert _errors(new, caption) == []


# pole mimo schéma stopy (bloky opsané z jiných vzorů) normalizace smaže: jejich citace nesmí sloužit jako doslovný
# text dokumentu pro R4 a pro vyříznutí citací před zákazy slov (nález 4)
FAKE = "za tuto změnu lobbovali zástupci průmyslu dlouhé měsíce"


@pytest.mark.parametrize("path", [("zmena", "pred"), ("zmena", "po"), ("pribeh", "citace"), ("pn", "citace"),
                                  ("stopa", "citace"), ("stopa", "podnet", "citace"), ("stopa", "k_pn", "pred")])
def test_normalize_stopa_jen_pole_schematu(path):
    card = _card()
    where = card
    for key in path[:-1]:
        where = where.setdefault(key, {})
    where[path[-1]] = FAKE
    caption = CAPTION.replace("Jméno fyzické osoby vynecháváme.", f"Jméno fyzické osoby vynecháváme. Dále: „{FAKE}“.")
    new, new_caption, notes = _normalize(card, caption, _info(k_pn=None) if path[1:2] == ("k_pn",) else None)
    assert FAKE not in json.dumps(new, ensure_ascii=False), new
    assert any("schéma stopy" in n for n in notes), notes
    errs = _errors(new, new_caption)
    assert any(e.startswith("stopa:") and "lobb" in e for e in errs), errs
    assert any(e.startswith("R4") for e in errs), errs


def test_normalize_stopa_zachova_pole_serveru():
    card = _card()
    card["ai_note"] = "Shrnutí AI"
    card["citace_projevu"] = []
    server = _server_card() | {"prijmeni_osob": ["Poslankyně"]}
    new, _, notes = normalize(card, CAPTION, fmt="stopa", focus_info=[_info()], server_card=server)
    assert new["prijmeni_osob"] == ["Poslankyně"] and new["pn_autor"][0]["jmeno"] == "Test Poslankyně"
    assert "ai_note" not in new and "citace_projevu" not in new
    allowed = {"format", "ct", "nazev", "faze", "score", "title", "perex", "quote", "quote_source", "verified",
               "reasons", "url", "data_date", "stopa", "zdroje", "pn_autor", "prijmeni_osob"}
    assert set(new) <= allowed
    assert set(new["stopa"]) <= {"cislo", "druh", "autor", "podano", "url", "k_pn", "podnet", "zakon"}


def test_normalize_zachova_pn_autor_se_spolu():
    # kontrola „a N dalších“ (attribution.mentions_of_card) čte jen pn_autor, ne stopa.autor
    new, _, _ = _normalize(_card())
    assert new["pn_autor"] == [{"cislo": 9775, "jmeno": "Test Poslankyně", "klub": "KDU-ČSL", "spolu": 0}]
    new, _, _ = _normalize(_card(), info=_info(spolu=2))
    assert new["pn_autor"][0]["spolu"] == 2 and new["stopa"]["autor"]["spolu"] == 2
    new, _, _ = _normalize(_card(), info=_info(spolu=None))
    assert new["pn_autor"][0]["spolu"] is None and "spolu" not in new["stopa"]["autor"]


def test_normalize_rezim_podle_pravni_formy():
    parts = _card()["stopa"]["podnet"]["casti"]
    # oba subjekty s právní formou: citace
    new, _, _ = _normalize(_card())
    assert new["stopa"]["podnet"]["rezim"] == "citace" and new["stopa"]["podnet"]["casti"] == parts
    # firma bez právní formy: jediný subjekt = obecne, bez částí
    card = _card()
    card["stopa"]["podnet"]["casti"] = [parts[0].replace("Příklad, s.r.o.", "Příklad"), parts[1]]
    new, _, notes = _normalize(card)
    assert new["stopa"]["podnet"]["rezim"] == "obecne" and new["stopa"]["podnet"]["casti"] == []
    assert any("obecne" in n for n in notes)
    # části s jediným subjektem s právní formou: také obecne (citace jen se 2 subjekty, rozhodnutí 1)
    card = _card()
    card["stopa"]["podnet"]["casti"] = [parts[0]]
    new, _, _ = _normalize(card)
    assert new["stopa"]["podnet"]["rezim"] == "obecne" and new["stopa"]["podnet"]["casti"] == []
    # model režim nepřepne: bez subjektů zůstane obecne i s „citace“ od modelu
    card = _card()
    card["stopa"]["podnet"] = {"rezim": "citace", "casti": [], "zdroj": "PN 9775"}
    new, _, _ = _normalize(card)
    assert new["stopa"]["podnet"]["rezim"] == "obecne"
    # citace delší než strop: obecne
    card = _card()
    card["stopa"]["podnet"]["casti"] = [parts[0], parts[1] + " " + "slovo " * 40]
    new, _, _ = _normalize(card)
    assert new["stopa"]["podnet"]["rezim"] == "obecne"


def test_normalize_hashtagy_bez_lobbingu_a_firmy():
    caption = CAPTION.replace("#legislativnistopa", "#lobbing #prikladsro #legislativnistopa")
    _, new, notes = _normalize(_card(), caption)
    assert new.endswith("#snemovna #zakony #cosepece #legislativnistopa")
    assert "#lobbing" not in new and "#prikladsro" not in new
    assert any("#lobbing" in n for n in notes)


def test_stopa_subjekt_regex():
    found = [m.group(1) for m in re.finditer(STOPA_SUBJECT, SENTENCE)]
    assert found == ["Příklad, s.r.o.", "Vzor k.s."]
    assert [m.group(1) for m in re.finditer(STOPA_SUBJECT, "Návrh připravilo Ministerstvo zkušebních věcí.")] == []
    assert "nadace" in LEGAL_FORMS and "SE" in LEGAL_FORMS


# názvy s malými slovy a právní forma s mezerami (obvyklá česká typografie)
NAMES = ["Příklad stavební, a.s.", "Příklad, s. r. o.", "Asociace zkušebních výrobců, z.s.", "PŘÍKLAD a syn s.r.o."]


@pytest.mark.parametrize("name", NAMES)
def test_stopa_subjekt_s_malymi_slovy_a_mezerami(name):
    for sentence in (f"Podnět poskytla společnost {name}, a to prostřednictvím […].",
                     f"Podnět dala {name} v zájmu jiného subjektu.",
                     f"Text připravila {name}"):
        assert [m.group(1) for m in re.finditer(STOPA_SUBJECT, sentence)] == [name], sentence


# syntetický dokument se dvěma takovými subjekty (fyzická osoba „Jan Vzorový“ se v citaci vynechá)
DOC_TEXT_2 = ("Doplňující informace k pozměňovacímu návrhu č. 9701\n\nV souladu se zákonem č. 168/2025 Sb., o regulaci "
              "lobbování, doplňuji tímto údaje k odůvodnění pozměňovacího návrhu č. 9701.\n\nNávrh textu "
              "pozměňovacího návrhu č. 9701 připravila společnost Příklad stavební, a.s., a to prostřednictvím "
              "Jana Vzorového, který jednal v zájmu Asociace zkušebních výrobců, z.s.")
PARTS_2 = ["Návrh textu pozměňovacího návrhu č. 9701 připravila společnost Příklad stavební, a.s., a to prostřednictvím",
           "který jednal v zájmu Asociace zkušebních výrobců, z.s."]
CAPTION_2 = CAPTION.replace("Návrh textu pozměňovacího návrhu č. 9701 připravila a předala společnost Příklad, "
                            "s.r.o., a to prostřednictvím […], který jednal v zájmu společnosti Vzor k.s.",
                            f"{PARTS_2[0]} […], {PARTS_2[1]}")


def _card_2() -> dict:
    card = _card()
    card["stopa"]["podnet"]["casti"] = list(PARTS_2)
    return card


def test_stopa_dva_subjekty_s_malymi_slovy_citace():
    info = _info(text_dokumentu=DOC_TEXT_2)
    card, caption, _ = _normalize(_card_2(), CAPTION_2, info)
    assert card["stopa"]["podnet"]["rezim"] == "citace" and card["stopa"]["podnet"]["casti"] == PARTS_2
    assert _errors(card, caption, info) == []


@pytest.mark.parametrize("field, text", [
    ("title", "Příklad stavební dal podnět k PN 9701"),
    ("popisek", "Podnět dala Asociace zkušebních výrobců."),
    ("perex", "Dokument PN 9775 uvádí firmu příklad stavební, text zákona nemění."),
])
def test_stopa_zakazy_firma_s_malymi_slovy(field, text):
    info = _info(text_dokumentu=DOC_TEXT_2)
    card, caption = _with(field, text)
    card["stopa"]["podnet"]["casti"] = list(PARTS_2)
    caption = caption.replace(CAPTION, CAPTION_2) if field != "popisek" else f"{text} {CAPTION_2}"
    assert any(e.startswith("stopa: název firmy") for e in _errors(card, caption, info)), _errors(card, caption, info)


# firmy jen z věty podnětu (věta s odkazem na cílový PN a s právní formou) a z částí citace, ne z nadpisu
# (nález 9): „SE“ v řádku psaném velkými písmeny není právní forma, zkratka státu sama firmu netvoří
HEADING_CAPS = ("DOPLNĚNÍ ODŮVODNĚNÍ POZMĚŇOVACÍHO NÁVRHU Č. 9701 K NÁVRHU ZÁKONA, KTERÝM SE MĚNÍ ZÁKON "
                "Č. 123/2020 SB., O ZKUŠEBNÍM POSTUPU")
# syntetický název s malými spojovacími slovy a zkratkou státu před právní formou
SVAZ = "Svaz výrobců a dovozců vzorků ČR, z.s."
DOC_TEXT_SVAZ = DOC_TEXT.replace("předala společnost Příklad, s.r.o.", f"předal {SVAZ}")
PARTS_SVAZ = [f"Návrh textu pozměňovacího návrhu č. 9701 připravila a předal {SVAZ}, a to prostřednictvím",
              "který jednal v zájmu společnosti Vzor k.s."]


def _firms(info: dict, parts: list[str] | None = None) -> list[str]:
    from hlidac_reels.generator.validate import stopa_firm_texts, stopa_firms
    return stopa_firms(stopa_firm_texts(parts or [], info))


def test_stopa_firmy_jen_z_vety_podnetu():
    assert _firms(_info()) == ["Příklad", "Vzor"]
    # nadpis velkými písmeny s „KTERÝM SE“ firmu nedá
    caps = _info(text_dokumentu=f"{HEADING_CAPS}\n\n{DOC_TEXT}")
    assert _firms(caps) == ["Příklad", "Vzor"]
    card, caption = _with("perex", "Dokument PN 9775, kterým se doplňuje odůvodnění PN 9701, text zákona nemění.")
    assert not any("název firmy" in e for e in _errors(card, caption, caps)), _errors(card, caption, caps)
    _, new, notes = _normalize(_card(), CAPTION.replace("#legislativnistopa", "#kterymsemeni"), caps)
    assert "#kterymsemeni" in new, notes
    # subjekt mimo větu podnětu (bez odkazu na cílový PN) se za firmu nebere
    extra = _info(text_dokumentu=DOC_TEXT.replace("\n\nV souladu", "\n\nKonzultováno se sdružením Třetí strana, z.s."
                                                                     "\n\nV souladu"))
    assert _firms(extra) == ["Příklad", "Vzor"]
    # bez odkazu na cílový PN ve větě: věta se dvěma subjekty s právní formou (věta podnětu je jmenuje oba)
    other = _info(text_dokumentu=DOC_TEXT.replace("Návrh textu pozměňovacího návrhu č. 9701", "Návrh textu"))
    assert _firms(other) == ["Příklad", "Vzor"]
    # části citace od modelu se berou vždy
    assert _firms(_info(text_dokumentu="Bez věty o podnětu."), ["připravila společnost Příklad, s.r.o."]) == ["Příklad"]


def test_stopa_se_jen_za_nazvem_mimo_verzalky():
    from hlidac_reels.generator.validate import stopa_subjects
    assert stopa_subjects(["Text připravila společnost Vzor SE, a to prostřednictvím […]."]) == ["Vzor SE"]
    assert stopa_subjects([HEADING_CAPS]) == []
    assert stopa_subjects(["ZÁKON, KTERÝM SE MĚNÍ ZÁKON\ntext připravila Vzor SE"]) == ["Vzor SE"]


def test_stopa_firma_se_zkratkou_statu():
    from hlidac_reels.generator.validate import stopa_subjects
    assert stopa_subjects([DOC_TEXT_SVAZ]) == [SVAZ, "Vzor k.s."]
    info = _info(text_dokumentu=DOC_TEXT_SVAZ)
    assert _firms(info) == ["Svaz výrobců a dovozců vzorků", "Vzor"]
    # zkratka státu sama firmou není: „v ČR“ v prvním odstavci popisku projde
    card = _card()
    card["stopa"]["podnet"]["casti"] = list(PARTS_SVAZ)
    caption = CAPTION.replace("ke zkušebnímu zákonu", "ke zkušebnímu zákonu platnému v ČR")
    caption = caption.replace("Návrh textu pozměňovacího návrhu č. 9701 připravila a předala společnost Příklad, "
                              "s.r.o., a to prostřednictvím […], který jednal v zájmu společnosti Vzor k.s.",
                              f"{PARTS_SVAZ[0]} […], {PARTS_SVAZ[1]}")
    errs = _errors(card, caption, info)
    assert not any("název firmy" in e for e in errs), errs
    # celý název (bez zkratky státu a právní formy) v titulku je chyba
    card["title"] = "Svaz výrobců a dovozců vzorků dal podnět k PN 9701"
    assert any(e.startswith("stopa: název firmy „Svaz výrobců a dovozců vzorků“ (titulek)") for e in _errors(card, caption, info))
    # zkratka státu na začátku jednoslovnou firmu nevytvoří
    assert stopa_subjects(["Text předala ČR, z.s. v zájmu jiného subjektu."]) == []


def test_stopa_firma_s_malymi_slovy_v_hashtagu():
    info = _info(text_dokumentu=DOC_TEXT_2)
    caption = CAPTION_2.replace("#legislativnistopa", "#prikladstavebni")
    errs = _errors(_card_2(), caption, info)
    assert any(e.startswith("stopa: název firmy") and "#prikladstavebni" in e for e in errs), errs
    # normalizace hashtag s názvem firmy odstraní
    _, new, _ = _normalize(_card_2(), caption, info)
    assert "#prikladstavebni" not in new
    # obecný režim (firma bez citace): název se bere i z textu dokumentu
    card = _card_2()
    card["stopa"]["podnet"] = {"rezim": "obecne", "casti": [], "zdroj": "PN 9775"}
    assert any("#prikladstavebni" in e for e in _errors(card, caption, info))


# --- kontrola ---

def test_stopa_popisek_bez_zakazu():
    assert _errors(_card()) == []
    card, errs = _check(_card())
    assert errs == []


def test_stopa_cast_mimo_text():
    card = _card()
    card["stopa"]["podnet"]["casti"][0] = card["stopa"]["podnet"]["casti"][0].replace("předala", "poslala")
    assert "stopa: část citace 1 není doslova v textu dokumentu" in _errors(card)
    # bez textu dokumentu části nejde ověřit: chybí data
    info = _info()
    del info["text_dokumentu"]
    assert any(e.startswith("data: stopa:") for e in _errors(_card(), info=info))


def test_stopa_cast_za_orezem_textu_je_chyba_dat():
    # server posílá text dokumentu nejvýš SERVER_TEXT_MAX znaků (ReelJobs::TEXT_MAX); část citace za ořezem
    # není chyba modelu, ale chybějící data (nález 5)
    from hlidac_reels.generator.validate import SERVER_TEXT_MAX
    assert SERVER_TEXT_MAX == 20000
    head = DOC_TEXT.split("Návrh textu")[0]
    cut = (head + "slovo " * SERVER_TEXT_MAX)[:SERVER_TEXT_MAX]
    errs = _errors(_card(), info=_info(text_dokumentu=cut))
    assert "data: stopa: část citace 1 není v textu dokumentu ze serveru (text je oříznutý na 20000 znaků)" in errs
    assert not any(e.startswith("stopa: část citace 1 není doslova") for e in errs)
    # celý (neoříznutý) text: chyba modelu jako dřív
    assert "stopa: část citace 1 není doslova v textu dokumentu" in _errors(_card(), info=_info(text_dokumentu=head))
    # text změn cílového PN oříznutý na strop: chyba dat řekne proč
    info = _info()
    info["k_pn"] = dict(info["k_pn"], text_zmen=("1. Úvodní bod. " * SERVER_TEXT_MAX)[:SERVER_TEXT_MAX])
    assert ("data: stopa: citace cílového PN není doslova v jeho textu (text ze serveru je oříznutý na 20000 znaků)"
            in _errors(_card(), info=info))


# části citace podnětu: v textu dokumentu po sobě, v téže větě, mezera mezi nimi (vynechaná fyzická osoba) nejvýš
# 6 slov, bez konce věty, záporu a firmy (nález 3)
PART_A = "Návrh textu pozměňovacího návrhu č. 9701 připravila a předala společnost Příklad, s.r.o., a to prostřednictvím"
PART_B = "který jednal v zájmu společnosti Vzor k.s."


def _order_errors(doc: str, parts: list[str]) -> list[str]:
    card = _card()
    card["stopa"]["podnet"]["casti"] = list(parts)
    caption = CAPTION.replace(f"{PART_A} […], {PART_B}", " […], ".join(parts))
    errs = _errors(card, caption, _info(text_dokumentu=doc))
    assert not any("není doslova" in e for e in errs), errs  # každá část v textu stojí
    return [e for e in errs if e.startswith("stopa: části citace")]


def test_stopa_casti_po_sobe_v_jedne_vete():
    assert _order_errors(DOC_TEXT, [PART_A, PART_B]) == []
    # pořadí obrácené
    assert _order_errors(DOC_TEXT, [PART_B, PART_A])
    # dlouhá mezera (víc než 6 slov) místo jména osoby
    long_gap = DOC_TEXT.replace("Jana Vzorového,", "Jana Vzorového, bytem ve zkušební obci u Vzorova,")
    assert any("slov" in e for e in _order_errors(long_gap, [PART_A, PART_B]))
    # zápor ve vynechaném místě
    negation = DOC_TEXT.replace("a to prostřednictvím Jana Vzorového, který jednal", "nikoli v zájmu nikoho, který jednal")
    first = PART_A.replace(" a to prostřednictvím", "")
    errs = _order_errors(negation, [first, PART_B])
    assert any("nikoli" in e for e in errs), errs
    for word in ("ne", "nikoliv", "není", "nejde", "bez"):
        doc = DOC_TEXT.replace("Jana Vzorového,", f"{word} Jana Vzorového,")
        assert any(f"„{word}“" in e for e in _order_errors(doc, [PART_A, PART_B])), word
    # konec věty ve vynechaném místě: části z různých vět
    split = DOC_TEXT.replace("Jana Vzorového, který jednal", "Jana Vzorového. Ten jednal")
    assert _order_errors(split, [PART_A, "jednal v zájmu společnosti Vzor k.s."])
    # firma ve vynechaném místě
    firm = DOC_TEXT.replace("Jana Vzorového,", "Jana Vzorového z Třetí a.s.,")
    assert any("firm" in e for e in _order_errors(firm, [PART_A, PART_B]))
    # zkratka a titul větu nekončí: mezera s titulem projde
    title = DOC_TEXT.replace("Jana Vzorového,", "Ing. Jana Vzorového, Ph.D.,")
    assert _order_errors(title, [PART_A, PART_B]) == []


def test_stopa_poradi_casti_nezdrzuje_opakujici_se_text():
    import time

    from hlidac_reels.generator.validate import _parts_order_problem
    # mnoho stejných krátkých částí v jedné dlouhé větě a poslední část v jiné větě: hledání nesmí zkoušet všechna
    # přiřazení (bez zapamatování by šlo o miliardy kombinací)
    doc = "Text " + "se slova do " * 300 + "konec věty. Další věta má slova x y z."
    parts = ["se slova do"] * 19 + ["slova x y z"]
    t0 = time.perf_counter()
    assert _parts_order_problem(parts, doc)
    assert time.perf_counter() - t0 < 1.0


def test_stopa_kpn_citace_mimo_text():
    card = _card()
    card["stopa"]["k_pn"]["citace"] = "V § 5 odst. 2 se slova „do 30 dnů“ nahrazují slovy „do 90 dnů“."
    caption = CAPTION.replace("„do 60 dnů“.“", "„do 90 dnů“.“")
    assert "data: stopa: citace cílového PN není doslova v jeho textu" in _errors(card, caption)
    # cílový PN bez textu: citaci nejde ověřit
    info = _info()
    info["k_pn"] = dict(info["k_pn"], text_zmen=None, has_text=False)
    assert "data: stopa: citace cílového PN není doslova v jeho textu" in _errors(_card(), info=info)


def test_stopa_server_bez_ciloveho_pn():
    # server stopu poslal, ale cílový PN ne (k_pn null): chybějící data, úloha skončí bez videa
    info = _info(k_pn=None)
    card, caption, _ = _normalize(_card(), info=info)
    errs = _errors(card, caption, info)
    assert any(e.startswith("data: stopa: server neposlal cílový PN") for e in errs), errs
    assert not any(e.startswith("data: stopa: citace cílového PN") for e in errs)
    assert not any(e.startswith("data: stopa: server") for e in _errors(_card()))


def _with(field: str, text: str) -> tuple[dict, str]:
    """Karta a popisek se změněným polem (title, perex, co_meni) nebo s větou navíc v prvním odstavci popisku."""
    card, caption = _card(), CAPTION
    if field == "co_meni":
        card["stopa"]["k_pn"]["co_meni"] = text
    elif field == "popisek":
        caption = f"{text} {CAPTION}"
    else:
        card[field] = text
    return card, caption


@pytest.mark.parametrize("field, text, word", [
    ("title", "Údaj o původu PN 9701 přibyl po 12 dnech", "12 dnech"),
    ("perex", "Dokument PN 9775 přišel pozdě, text zákona nemění.", "pozdě"),
    ("co_meni", "PN 9701 opožděně mění lhůtu v § 5.", "opožděn"),
    ("popisek", "Údaj k PN 9701 přibyl dodatečně.", "dodatečně"),
    ("popisek", "Údaj přibyl až po podání PN 9701.", "až po"),
    ("popisek", "Doplnění přišlo 12 dní po PN 9701.", "12 dní"),
    ("popisek", "Doplnění přišlo 3 dny po PN 9701.", "3 dny"),
    ("perex", "Dokument PN 9775 přišel po 1 dni, text zákona nemění.", "1 dni"),
    ("title", "Údaj o původu PN 9701 přibyl za 2 dnů", "2 dnů"),
])
def test_stopa_zakazy_lhuty(field, text, word):
    card, caption = _with(field, text)
    assert any(e.startswith("stopa:") and word in e for e in _errors(card, caption)), _errors(card, caption)


# zákaz odstupu (R18): jen počet dní a příslovce „dodatečně“; datum s „dne“, „dnes“ a „dodatečné …“ projdou
@pytest.mark.parametrize("field, text", [
    ("popisek", "Dokument PN 9775 dne 7. 12. 2026 podala Test Poslankyně."),
    ("popisek", "Stav k 8. 12. 2026 dnes: čeká na hlasování."),
    ("perex", "Dokument PN 9775 ze dne 7. 12. 2026 jen doplňuje odůvodnění PN 9701."),
    ("co_meni", "PN 9701 mění lhůtu pro dodatečné daňové přiznání."),
    ("title", "Ke zkušebnímu návrhu přibyl dodatečný údaj o původu"),
])
def test_stopa_lhuty_bez_falesnych_nalezu(field, text):
    card, caption = _with(field, text)
    errs = _errors(card, caption)
    assert not any("odstup nebo zpoždění" in e for e in errs), errs


def test_stopa_zakazy_reasons():
    card = _card()
    card["reasons"] = [{"key": "deadline_cut", "label": "Zkrácená lhůta", "points": 15}]
    assert any(e.startswith("stopa: reasons") for e in _errors(card))


def test_stopa_zakazy_hashtag_lobbing():
    errs = _errors(_card(), CAPTION.replace("#legislativnistopa", "#lobbing"))
    assert any("#lobbing" in e for e in errs), errs


@pytest.mark.parametrize("field, text", [
    ("title", "Lobbista doplnil údaj k PN 9701"),
    ("perex", "Dokument PN 9775 uvádí, kdo lobboval, text zákona nemění."),
    ("co_meni", "PN 9701 je lobbující úprava § 5."),
    ("popisek", "Společnost lobbovala za PN 9701."),
])
def test_stopa_zakazy_lobb(field, text):
    card, caption = _with(field, text)
    assert any(e.startswith("stopa:") and "lobb" in e.lower() for e in _errors(card, caption))


def test_stopa_lobb_v_hashtagu():
    errs = _errors(_card(), CAPTION.replace("#legislativnistopa", "#lobby"))
    assert any(e.startswith("stopa:") and "#lobby" in e for e in errs), errs


@pytest.mark.parametrize("part", ["a to prostřednictvím pana", "a to prostřednictvím paní",
                                  "Ing. Jana", "doc. Jana", "prof. Vzorového"])
def test_stopa_zakazy_osoba_v_citaci(part):
    card = _card()
    card["stopa"]["podnet"]["casti"][1] = f"{part} který jednal v zájmu společnosti Vzor k.s."
    assert any("část citace 2" in e and "oslovení nebo titul" in e for e in _errors(card))


def test_stopa_zakazy_jmeno_bez_titulu():
    # „prostřednictvím Jana Vzorového“ stojí v textu doslova, ale je to fyzická osoba (dvě slova s velkým písmenem)
    card = _card()
    card["stopa"]["podnet"]["casti"][1] = "prostřednictvím Jana Vzorového, který jednal v zájmu společnosti Vzor k.s."
    errs = _errors(card)
    assert any("část citace 2" in e and "Jana Vzorového" in e for e in errs), errs
    assert not any("není doslova" in e for e in errs)


@pytest.mark.parametrize("field, text", [
    ("title", "Příklad dal podnět k PN 9701"),
    ("perex", "Dokument PN 9775 uvádí firmu Vzor, text zákona nemění."),
    ("popisek", "Podnět dala společnost Příklad."),
])
def test_stopa_zakazy_firma(field, text):
    card, caption = _with(field, text)
    assert any(e.startswith("stopa: název firmy") for e in _errors(card, caption))


def test_stopa_zakazy_firma_v_hashtagu():
    errs = _errors(_card(), CAPTION.replace("#legislativnistopa", "#prikladsro"))
    assert any(e.startswith("stopa: název firmy") and "hashtag" in e for e in errs), errs


def test_stopa_zakazy_firma_v_citaci_prvniho_odstavce():
    # firma smí jen do doslovné citace v dalších odstavcích (první odstavec jde zkrácený na Threads a X)
    lines = CAPTION.split("\n\n")
    caption = "\n\n".join([lines[0] + " " + lines[2]] + lines[1:2] + lines[3:])
    assert any(e.startswith("stopa: název firmy") and "první odstavec" in e for e in _errors(_card(), caption))


@pytest.mark.parametrize("quote", [
    "Návrh textu pozměňovacího návrhu č. 9701 připravila a předala společnost Příklad, s.r.o.",
    "který jednal v zájmu společnosti Vzor k.s.",
])
def test_stopa_firma_v_dilci_citaci_s_jednim_subjektem(quote):
    # firma smí jen do citace s oběma subjekty (rozhodnutí 1); dílčí citace s jedním subjektem není výjimka (nález 2)
    full = f"„{PART_A} […], {PART_B}“"
    caption = CAPTION.replace(full, f"„{quote}“")
    assert caption != CAPTION
    errs = _errors(_card(), caption)
    assert any(e.startswith("stopa: název firmy") and "popisek mimo doslovnou citaci" in e for e in errs), errs
    # celá citace s oběma subjekty dál projde
    assert _errors(_card()) == []


def test_stopa_citace_ciloveho_pn_s_obecnym_slovem_jako_firma():
    # citace cílového PN se slovem „vzor“ (obecné slovo, ne firma „Vzor“ s velkým písmenem) se dál vyřízne
    quote = "V § 5 odst. 2 se slovo „vzor“ nahrazuje slovem „formulář“."
    card = _card()
    card["stopa"]["k_pn"]["citace"] = quote
    info = _info()
    info["k_pn"] = dict(info["k_pn"], text_zmen=f"1. {quote}")
    caption = CAPTION.replace("V § 5 odst. 2 se slova „do 30 dnů“ nahrazují slovy „do 60 dnů“.", quote)
    assert caption != CAPTION
    errs = _errors(card, caption, info)
    assert not any("název firmy" in e for e in errs), errs


def test_stopa_zakazy_dlouha_citace():
    card = _card()
    card["stopa"]["podnet"]["casti"][1] += " " + "slovo " * 40
    assert any(e.startswith("stopa: citace podnětu má") for e in _errors(card))


def test_stopa_delky_titulku_a_shrnuti():
    card = _card()
    card["title"] = "Ke zkušebnímu návrhu přibyla informace o původu textu a ještě něco"
    assert any(e.startswith("stopa: titulek má") for e in _errors(card))
    card = _card()
    card["stopa"]["k_pn"]["co_meni"] = "PN 9701 prodlužuje lhůtu v § 5 odst. 2 " + "a upravuje další drobnosti " * 4
    assert any(e.startswith("stopa: k_pn.co_meni má") for e in _errors(card))


def test_stopa_block_primo():
    assert _stopa_block(_card(), CAPTION, [_info()]) == []
    card = _card()
    del card["stopa"]["k_pn"]["citace"]
    assert any("k_pn.citace" in e for e in _stopa_block(card, CAPTION, [_info()]))
    # režim citace s jediným subjektem
    card = _card()
    card["stopa"]["podnet"]["casti"] = [card["stopa"]["podnet"]["casti"][0]]
    assert any("2 subjekty" in e for e in _stopa_block(card, CAPTION, [_info()]))
    # věta o zákonu jen konstanta
    card = _card()
    card["stopa"]["zakon"]["veta"] = "Jiná věta."
    assert any("věta o zákonu" in e for e in _stopa_block(card, CAPTION, [_info()]))


def test_sablona_pn_v2_jiny_format():
    card = _card()
    card["format"] = "pn"
    assert any("formát karty" in e for e in validate_variant(card, CAPTION, template="template_pn_v2", ct=999,
                                                             reason_keys=[], fmt="stopa", focus_pn=[9775],
                                                             focus_info=[_info()]))
