"""Kontrola atribuce výroků a autorství v textech Reels (docs/reels-citace-bezpecne.md, U1, R1–R7)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from hlidac_reels import attribution as at
from hlidac_reels import caption as cap

EXAMPLES = Path(__file__).parents[1] / "hlidac_reels" / "generator" / "examples"
FIXTURES = Path(__file__).parent / "fixtures"
REGRESE = Path(__file__).parent / "regrese"
PEOPLE = ["Alena Schillerová", "Jan Novák"]
CLOSING = "Hodnotíme postup, ne politický obsah."


def _errs(text: str, **kw) -> list[str]:
    args = dict(where="popisek", people=PEOPLE, docs=[], speeches=[])
    args.update(kw)
    return at.attribution_errors(text, **args)


def _codes(errs: list[str]) -> set[str]:
    return {e.split(" ", 1)[0] for e in errs}


# ---------- R1: sloveso mluvení u osoby, role nebo klubu ----------

@pytest.mark.parametrize("text", [
    "Hrnčíř řekl, že návrh je protiústavní.",
    "Opozice tvrdí, že daň zaplatí jedna firma.",
    "Ministryně upozornila na výpadek příjmů.",
    "Předkladatelé změnu zdůvodňují nařízením EU.",
    "Schillerová v rozpravě dodala, že výnos pokryje ztráty.",
    "Poslanci ANO varovali před dopadem.",
])
def test_r1_chyba(text):
    assert "R1" in _codes(_errs(text))


@pytest.mark.parametrize("text", [
    "Přechodné ustanovení (čl. VI) říká, že nová lhůta platí i zpětně.",
    "Důvodová zpráva uvádí odhad 5,5 mld. Kč.",
    "PN 2376 podal Jan Novák (ANO).",
    "Sněmovna návrh zamítla 95 hlasy.",
    "Jednací řád říká, že lhůtu lze zkrátit nejvýš na 7 dní.",
    "Tvrdé údaje: 30 návrhů za den.",
])
def test_r1_bez_chyby(text):
    assert "R1" not in _codes(_errs(text))


def test_r1_vyjimka_dokumentu_neplati_s_osobou():
    assert "R1" in _codes(_errs("PN poslance Nováka říká, že lhůta se zkrátí."))


# ---------- R2: „podle X“ u osoby ----------

@pytest.mark.parametrize("text", [
    "Podle Schillerové jde o nutné opatření.",
    "Podle předkladatelů jde o sladění s praxí.",
    "Výnos pokryje ztráty, podle jejích slov do roka.",
    "Podle Jana Hrnčíře je to protiústavní.",
])
def test_r2_chyba(text):
    assert "R2" in _codes(_errs(text))


@pytest.mark.parametrize("text", [
    "Lhůtu lze zkrátit podle § 90 odst. 2.",
    "Postupuje se podle jednacího řádu.",
    "Podle rozboru AI jde o přílepek.",
    "Autor podle evidence psp.cz: Jan Novák (ANO).",
    "Podle Ústavy musí zákon podepsat prezident.",
    "Podle důvodové zprávy jde o 5 mld. Kč.",
])
def test_r2_bez_chyby(text):
    assert "R2" not in _codes(_errs(text))


# ---------- R3: „Jméno: „…““ ----------

def test_r3_chyba():
    assert "R3" in _codes(_errs("Jan Novák: „Tohle je podvod na voliče.“"))
    assert "R3" in _codes(_errs("Ministryně – „výnos pokryje ztráty“"))


def test_r3_bez_chyby():
    assert "R3" not in _codes(_errs("V textu PN stojí: „lhůta činí 4 roky“", docs=["lhůta činí 4 roky"]))


# ---------- R4: uvozovky bez zdroje ----------

def test_r4_citace_dokumentu_projde():
    doc = "se zvyšují výdaje specifického ukazatele o částku 600 000 000 Kč"
    assert "R4" not in _codes(_errs("PN mění rozpočet: „výdaje specifického ukazatele o částku“.", docs=[doc]))


def test_r4_uvozovky_bez_opory():
    assert "R4" in _codes(_errs("PN mění rozpočet: „výdaje rostou o celou miliardu korun“."))


def test_r4_kratke_uvozovky_projdou():
    assert "R4" not in _codes(_errs("V § 11a se číslo „10“ nahrazuje číslem „4“."))


def test_r4_sjednoceni_mezer_a_uvozovek():
    doc = 'ukazatele "Aktivní politika zaměstnanosti celkem" o částku'
    assert "R4" not in _codes(_errs("Mění „Aktivní politika  zaměstnanosti celkem“ ve výdajích.", docs=[doc]))


# ---------- R5: úvod projevu jen se záznamem v kartě ----------

SPEECH = {"klic": "10/34/25/3", "recnik": "Alena Schillerová", "datum": "2026-10-13",
          "url": "https://www.psp.cz/eknih/2025ps/stenprot/034schuz/s034025.htm#r3",
          "autorizovano": True, "doslovne": True, "text": "Výnos daně pokryje ztráty z let 2022 a 2023 v plné výši."}


def test_speech_leads_tvar():
    leads = at.speech_leads("V projevu A. Schillerové 13. 10. zaznělo: „Výnos daně pokryje ztráty z let 2022.“")
    assert len(leads) == 1
    lead = leads[0]
    assert (lead["den"], lead["mesic"], lead["doslovne"]) == (13, 10, True)
    assert lead["citat"].startswith("Výnos daně")
    shrnuti = at.speech_leads("V projevu A. Schillerové 13. 10. zaznělo, že výnos pokryje ztráty.")
    assert shrnuti[0]["doslovne"] is False


def test_r5_uvod_s_polozkou_projde():
    text = "V projevu A. Schillerové 13. 10. zaznělo: „Výnos daně pokryje ztráty z let 2022 a 2023“."
    assert _errs(text, speeches=[SPEECH]) == []


@pytest.mark.parametrize("text", [
    "V projevu A. Schillerové 14. 10. zaznělo: „Výnos daně pokryje ztráty z let 2022 a 2023“.",
    "V projevu J. Nováka 13. 10. zaznělo: „Výnos daně pokryje ztráty z let 2022 a 2023“.",
    "V projevu A. Schillerové 13. 10. zaznělo: „Výnos daně nepokryje vůbec nic z let 2022“.",
])
def test_r5_jine_datum_jmeno_text(text):
    assert "R5" in _codes(_errs(text, speeches=[SPEECH]))


def test_r5_bez_polozky():
    assert "R5" in _codes(_errs("V projevu A. Schillerové 13. 10. zaznělo, že výnos pokryje ztráty."))


def test_r5_neautorizovany_bez_znacky():
    sp = dict(SPEECH, autorizovano=False)
    text = "V projevu A. Schillerové 13. 10. zaznělo, že výnos pokryje ztráty."
    assert "R5" in _codes(_errs(text, speeches=[sp]))
    ok = "V projevu A. Schillerové 13. 10. (neautorizovaný záznam) zaznělo, že výnos pokryje ztráty."
    assert _errs(ok, speeches=[sp]) == []


# ---------- R7: motiv ----------

@pytest.mark.parametrize("text", [
    "Poslanci lhůtu obešli.",
    "Novela prošla potichu.",
    "Poslanci chtějí lhůtu zkrátit.",
    "Vláda chce zdanit marže rafinerií.",
    "Poslanci se snaží změnu protlačit.",
])
def test_r7_chyba(text):
    assert "R7" in _codes(_errs(text))


@pytest.mark.parametrize("text", [
    "Jednací řád dovoluje lhůtu zkrátit, aby výbory stihly rozpočet.",
    "Návrh chce měnit i další zákony.",
])
def test_r7_bez_chyby(text):
    assert "R7" not in _codes(_errs(text))


# ---------- navrhovatelé: a N dalších ----------

AUTHOR = [{"jmeno": "Jan Novák", "spolu": 2}]


@pytest.mark.parametrize("text", [
    "PN 2376 podal Jan Novák (ANO) a 2 další poslanci.",
    "PN 2376 podal Jan Novák (ANO) se 2 dalšími poslanci.",
    "Návrh Jana Nováka a 2 dalších poslanců mění lhůtu.",
])
def test_spolupodepsani_bez_chyby(text):
    assert at.cosigner_errors(text, where="popisek", authors=AUTHOR) == []


@pytest.mark.parametrize("text", [
    "PN 2376 podal Jan Novák (ANO).",
    "PN 2376 podal Jan Novák (ANO) a 3 další poslanci.",
    "PN 2376 podal Jan Novák (ANO), který s 2 dalšími poslanci mění lhůtu.",
    "PN 2376 podal Jan Novák (ANO). Podepsali ho i 2 další poslanci.",
])
def test_spolupodepsani_chyba(text):
    assert at.cosigner_errors(text, where="popisek", authors=AUTHOR)


def test_spolupodepsani_jeden_a_nula():
    assert at.cosigner_errors("PN podal Jan Novák (ANO) a 1 další poslanec.", where="p",
                              authors=[{"jmeno": "Jan Novák", "spolu": 1}]) == []
    assert at.cosigner_errors("PN podal Jan Novák (ANO).", where="p", authors=[{"jmeno": "Jan Novák", "spolu": 0}]) == []


def test_spolupodepsani_neznamy_pocet():
    authors = [{"jmeno": "Jan Novák", "spolu": None}]
    assert at.cosigner_errors("PN podal Jan Novák (ANO).", where="p", authors=authors)
    assert at.cosigner_errors("PN podal Jan Novák (ANO, podle evidence psp.cz).", where="p", authors=authors) == []


def test_spolupodepsani_starsi_server_bez_klice():
    assert at.cosigner_errors("PN podal Jan Novák (ANO).", where="p", authors=[{"jmeno": "Jan Novák"}]) == []


def test_predkladatel_skupina():
    who = {"typ": "Poslanecký návrh", "jmeno": "Radek Vondráček", "vice": True, "dalsi": 3}
    assert at.proposer_errors("Návrh předložil Radek Vondráček (ANO).", where="p", proposer=who)
    assert at.proposer_errors("Návrh předložil Radek Vondráček (ANO) a 3 další poslanci.", where="p",
                              proposer=who) == []
    unknown = dict(who, dalsi=None)
    assert at.proposer_errors("Návrh předložil Radek Vondráček (ANO) a další poslanci.", where="p",
                              proposer=unknown) == []
    assert at.proposer_errors("Návrh předložil Radek Vondráček (ANO).", where="p", proposer=unknown)
    single = {"typ": "Poslanecký návrh", "jmeno": "Radek Vondráček", "vice": False}
    assert at.proposer_errors("Návrh předložil Radek Vondráček (ANO).", where="p", proposer=single) == []


# ---------- celá karta, popisek, Threads a X ----------

def _caption(first: str) -> str:
    return f"{first}\n\nDruhý odstavec je o postupu.\n\n{CLOSING}\n\n#snemovna"


def test_public_r6_citace_v_prvnim_odstavci():
    card = {"citace_projevu": [SPEECH]}
    first = "V projevu A. Schillerové 13. 10. zaznělo, že výnos pokryje ztráty."
    errs = at.public_text_errors(card, _caption(first), 311)
    assert "R6" in _codes(errs)
    later = f"PN 2376 mění lhůtu.\n\n{first}\n\n{CLOSING}"
    assert "R6" not in _codes(at.public_text_errors(card, later, 311))


def test_public_useknuta_citace_v_odvozenem_textu():
    doc = "slovo " * 120
    first = "Text PN mění lhůtu: „" + doc.strip() + "“ a tím končí."
    card = {"quote": doc.strip()}
    errs = at.public_text_errors(card, _caption(first), 311)
    assert any("useknut" in e for e in errs)


def test_public_znacka_useknuta_na_x():
    # první odstavec bez konce věty: x_text ho zkrátí na slovo hned za klubem a značka „a 2 další“ odpadne
    filler = "slovo " * 31 + "abcdef "  # hlavička AI (caption.AI_HEAD) ubere asi 31 znaků
    first = filler + "Jan Novák (ANO) a 2 další poslanci podali PN 2376 a mění jím lhůtu u dotací"
    card = {"pn_autor": [{"cislo": 2376, "jmeno": "Jan Novák", "klub": "ANO", "spolu": 2}]}
    caption = _caption(first)
    assert "a 2 další" not in cap.x_text(caption, 311)
    errs = at.public_text_errors(card, caption, 311)
    assert any(e.startswith("text pro X") and "Jan Novák" in e for e in errs), errs
    assert not any(e.startswith("popisek") for e in errs)


def test_public_ai_v_popisku():
    card = {"pribeh": {"znaky": [{"typ": "ai", "ai": True, "zdroj": "AI"}]}}
    caption = _caption("PN 2376 mění lhůtu.")
    assert any("AI" in e for e in at.public_text_errors(card, caption, 311))
    assert not any("AI" in e for e in at.public_text_errors(card, caption.replace("lhůtu.", "lhůtu (shrnutí AI)."), 311))


def test_public_prilepek_v_prvnim_odstavci_bez_ai():
    errs = at.public_text_errors({}, _caption("PN 2376 je přílepek k zákonu o daních."), 311)
    assert any("AI" in e for e in errs)
    ok = at.public_text_errors({}, _caption("PN 2376 je podle AI přílepek k zákonu o daních."), 311)
    assert not any("AI" in e for e in ok)


def test_texts_of_card_vynecha_data_a_citace():
    card = {"ct": 1, "url": "https://x", "nazev": "Zákon", "quote": "citace", "title": "Titulek",
            "reasons": [{"key": "a", "label": "Řekl"}], "pribeh": {"co": {"citace": "c", "popis": "Popis"}},
            "zmena": {"body": [{"citace": "z", "co": "Co"}]}, "pn": {"top": [{"autor": "Jan Novák", "titulek": "T"}]}}
    paths = dict(at.texts_of_card(card))
    assert paths == {"title": "Titulek", "pribeh.co.popis": "Popis", "zmena.body[0].co": "Co", "pn.top[0].titulek": "T"}


# ---------- blok stopa ----------

def _stopa_card(**change) -> dict:
    card = json.loads((FIXTURES / "stopa-pn-9775.json").read_text(encoding="utf-8"))
    card.update(change)
    return card


# popisek podle návrhu (oddíl 3.1) se syntetickými hodnotami z fixture
STOPA_CAPTION = (
    "Dokument vedený jako PN 9775 ke zkušebnímu zákonu není nový pozměňovací návrh. Doplňuje legislativní stopu "
    "k PN 9701 a text zákona nemění. Podala ho Test Poslankyně (KDU-ČSL, podle evidence psp.cz) 7. prosince 2026.\n\n"
    "PN 9701 podle shrnutí AI prodlužuje lhůtu v § 5 odst. 2. V jeho textu stojí: „V § 5 odst. 2 se slova "
    "„do 30 dnů“ nahrazují slovy „do 60 dnů“.“ Čeká na hlasování.\n\n"
    "V textu doplnění stojí: „Návrh textu pozměňovacího návrhu č. 9701 připravila a předala společnost Příklad, "
    "s.r.o., a to prostřednictvím […], který jednal v zájmu společnosti Vzor k.s.“ Jméno fyzické osoby vynecháváme.\n\n"
    "Zákon o regulaci lobbování ukládá poslanci uvést v odůvodnění pozměňovacího návrhu, kdo k němu lobboval.\n\n"
    f"{CLOSING}\n\n#snemovna #zakony #cosepece"
)


def test_stopa_ai_bez_oznaceni():
    card = _stopa_card()
    first = "Dokument PN 9775 doplňuje PN 9701 a text zákona nemění."
    errs = at.public_text_errors(card, _caption(first), 9775)
    assert any("AI" in e for e in errs), errs
    # stejná chyba jako u karty pribeh s dopadem AI
    story = {"pribeh": {"znaky": [{"typ": "ai", "ai": True, "zdroj": "AI"}]}}
    ref = [e for e in at.public_text_errors(story, _caption(first), 9775) if "AI" in e]
    assert ref and ref[0] in errs
    ok = at.public_text_errors(card, _caption(first.replace("PN 9701", "PN 9701 (shrnutí AI)")), 9775)
    assert not any("AI" in e for e in ok), ok


def test_stopa_autor_bez_dalsich():
    card = _stopa_card(pn_autor=[{"cislo": 9775, "jmeno": "Test Poslankyně", "klub": "KDU-ČSL", "spolu": 2}])
    first = "PN 9775 podala Test Poslankyně (KDU-ČSL, podle AI) a doplňuje PN 9701."
    errs = at.public_text_errors(card, _caption(first), 9775)
    assert any("další" in e for e in errs), errs
    ok = at.public_text_errors(card, _caption(first.replace("(KDU-ČSL, podle AI)", "(KDU-ČSL) a 2 další poslanci, podle AI,")),
                               9775)
    assert not any("další" in e for e in ok), ok


def test_stopa_citace_firmy_neni_vyrok():
    # autora jmenuje systém (pn_autor ze serveru); firmy stojí jen v doslovné citaci s „[…]“ za fyzickou osobu
    card = _stopa_card(pn_autor=[{"cislo": 9775, "jmeno": "Test Poslankyně", "klub": "KDU-ČSL", "spolu": 0}])
    assert at.public_text_errors(card, STOPA_CAPTION, 9775) == []


def test_stopa_vynechani_neprojde_s_vymyslenou_casti():
    card = _stopa_card(pn_autor=[{"cislo": 9775, "jmeno": "Test Poslankyně", "klub": "KDU-ČSL", "spolu": 0}])
    fake = STOPA_CAPTION.replace("který jednal v zájmu společnosti Vzor k.s.", "který vymyslel úplně jiný text věty")
    assert any(e.startswith("R4") for e in at.public_text_errors(card, fake, 9775))


def _r4_or_r2(errs: list[str]) -> bool:
    return any(e.startswith(("R4", "R2")) for e in errs)


def _has(errs: list[str], code: str) -> bool:
    return any(e.startswith(code) for e in errs)


def test_vynechavka_obracene_poradi_casti():
    card = {"format": "pribeh", "pribeh": {"co": {"citace": "V § 5 odst. 2 se slova „do 30 dnů“ nahrazují slovy „do 60 dnů“."}}}
    # vynechávka uvnitř jednoho úseku dokumentu už neprojde (dokument v tom místě přerušený není)
    inside = _caption("V textu PN stojí: „V § 5 odst. 2 se slova […] nahrazují slovy „do 60 dnů“.“")
    assert _r4_or_r2(at.public_text_errors(card, inside, 1))
    bad = _caption("V textu PN stojí: „V § 5 odst. 2 se slova […] do 60 dnů […] nahrazují slovy […] do 30 dnů“.")
    assert _r4_or_r2(at.public_text_errors(card, bad, 1))


def test_vynechavka_negace_a_cislice():
    card = {"format": "pribeh", "pribeh": {"co": {"citace": "Podle návrhu se lhůta neprodlužuje z 30 na 60 dnů."}}}
    cap = _caption("Text PN uvádí: „Podle návrhu se lhůta […] prodlužuje z 30 na 60 dnů“.")
    assert _has(at.public_text_errors(card, cap, 1), "R4")
    cap = _caption("Text PN uvádí: „prodlužuje z 30 na 60 dnů“.")
    assert _has(at.public_text_errors(card, cap, 1), "R4")
    card = {"quote": "Lhůta se prodlužuje na 600 dnů od podání."}
    assert _has(at.public_text_errors(card, _caption("PN uvádí: „Lhůta se prodlužuje na 60“."), 1), "R4")
    ok = _caption("PN uvádí: „Lhůta se prodlužuje na 600 dnů“.")
    assert not _has(at.public_text_errors(card, ok, 1), "R4")


def test_vynechavka_odstraneny_kvalifikator():
    card = {"quote": "Pokuta se ukládá nejméně ve výši 1000 Kč a nejvýše 5000 Kč."}
    cap = _caption("PN uvádí: „Pokuta se ukládá […] ve výši 1000 Kč“.")
    assert _has(at.public_text_errors(card, cap, 1), "R4")


def test_vynechavka_prostredni_cast_jen_kus_useku():
    card = _stopa_card(pn_autor=[{"cislo": 9775, "jmeno": "Test Poslankyně", "klub": "KDU-ČSL", "spolu": 0}])
    card["stopa"]["podnet"]["casti"] = ["Návrh textu připravila a předala společnost Příklad, s.r.o., a to",
                                        "prostřednictvím osoby, která jednala v zájmu", "společnosti Vzor k.s. ve věci"]
    ok = _caption("Stojí: „připravila a předala společnost Příklad, s.r.o., a to […] prostřednictvím osoby, která "
                  "jednala v zájmu […] společnosti Vzor k.s. ve věci“.")
    assert not _has(at.public_text_errors(card, ok, 9775), "R4")
    bad = _caption("Stojí: „připravila a předala společnost Příklad, s.r.o., a to […] osoby, která jednala v zájmu "
                   "[…] společnosti Vzor k.s. ve věci“.")
    assert _has(at.public_text_errors(card, bad, 9775), "R4")


def _stopa_s_autorem() -> dict:
    return _stopa_card(pn_autor=[{"cislo": 9775, "jmeno": "Test Poslankyně", "klub": "KDU-ČSL", "spolu": 0}])


def test_vynechavka_prohozene_firmy_ve_stope():
    card = _stopa_s_autorem()
    swapped = STOPA_CAPTION.replace(
        "připravila a předala společnost Příklad, s.r.o., a to prostřednictvím […], který jednal v zájmu společnosti "
        "Vzor k.s.", "připravila a předala společnost […] Vzor k.s.")
    assert swapped != STOPA_CAPTION
    assert _has(at.public_text_errors(card, swapped, 9775), "R4")


def test_vynechavka_prvni_cast_neni_pripona_useku():
    card = _stopa_s_autorem()
    # první část je předpona (ne přípona) položky casti[0], druhá je platná předpona casti[1]
    bad = _caption("Stojí: „Návrh textu pozměňovacího návrhu č. 9701 […] který jednal v zájmu“.")
    assert _has(at.public_text_errors(card, bad, 9775), "R4")
    ok = _caption("Stojí: „a to prostřednictvím […] který jednal v zájmu“.")  # 3 slova: přípona i předpona
    assert not _has(at.public_text_errors(card, ok, 9775), "R4")


def test_vynechavka_posledni_cast_neni_predpona_useku():
    card = _stopa_s_autorem()
    # první část je platná přípona casti[0], poslední část leží uprostřed casti[1]
    bad = _caption("Stojí: „předala společnost Příklad, s.r.o., a to prostřednictvím […] jednal v zájmu společnosti Vzor“.")
    assert _has(at.public_text_errors(card, bad, 9775), "R4")
    ok = _caption("Stojí: „předala společnost Příklad, s.r.o., a to prostřednictvím […] který jednal v zájmu společnosti Vzor“.")
    assert not _has(at.public_text_errors(card, ok, 9775), "R4")


def test_vynechavka_useky_z_ruznych_dokumentu():
    card = {"nazev": "Zákon o dani z příjmů fyzických osob a dalších", "quote": "Lhůta se mění z 30 dnů na 60 dnů a také"}
    mixed = _caption("PN stojí: „zákon […] se […] mění […] do 30 dnů […] slovy“.")
    assert _has(at.public_text_errors(card, mixed, 1), "R4")
    # přípona jednoho dokumentu a předpona druhého, jinak vše splněno: jen pravidlo „jeden dokument“
    cross = _caption("PN stojí: „z příjmů fyzických osob a dalších […] Lhůta se mění z 30 dnů“ a tím končí věta.")
    assert _has(at.public_text_errors(card, cross, 1), "R4")
    # stejná citace přes předěl téhož dokumentu projde
    card = {"quote": "Zákon o dani z příjmů fyzických osob a dalších […] Lhůta se mění z 30 dnů na 60 dnů"}
    same = _caption("PN stojí: „z příjmů fyzických osob a dalších […] Lhůta se mění z 30 dnů“ a tím končí věta.")
    assert not _has(at.public_text_errors(card, same, 1), "R4")


def test_vynechavka_nezdrzuje_opakujici_se_dokument():
    import time
    # více úseků (casti) i jeden dlouhý dokument; všechny části mají aspoň 3 slova a poslední nikde nestojí
    quote = ("„se slova do […] slova do se […] do se slova […] se slova do […] slova do se […] do se slova […] "
             "ne se nahrazuje“")
    cap = _caption("PN stojí: " + quote + ".")
    segments = _stopa_s_autorem()
    segments["stopa"]["podnet"]["casti"] = ["se slova do se slova do"] * 80
    plain = {"quote": " ".join(["se slova do"] * 80)}
    for card in (segments, plain):
        t0 = time.perf_counter()
        assert _has(at.public_text_errors(card, cap, 1), "R4")
        assert time.perf_counter() - t0 < 1.0


NBSP = "\u00a0"


@pytest.mark.parametrize("doc,quote", [
    ("Pokuta se ukládá ve výši 1 000 000 Kč.", "Pokuta se ukládá ve výši 1 000"),
    ("Pokuta se ukládá ve výši 1 000 000 Kč.", "Pokuta se ukládá ve výši 1"),
    (f"Pokuta se ukládá ve výši 1{NBSP}000{NBSP}000 Kč.", f"Pokuta se ukládá ve výši 1{NBSP}000"),
    (f"Pokuta se ukládá ve výši 1{NBSP}000{NBSP}000 Kč.", "Pokuta se ukládá ve výši 1"),
    ("Pokuta se ukládá ve výši 1\u202f000\u202f000 Kč.", "Pokuta se ukládá ve výši 1\u202f000"),
    ("Správní pokuta činí 1.000.000 Kč podle návrhu.", "Správní pokuta činí 1.000"),
    ("Sazba daně se zvyšuje na 1,5 % základu.", "Sazba daně se zvyšuje na 1"),
    ("Lhůta neběží ani se neprodlouží, nejde-li o případ.", "Lhůta neběží ani se neprodlouží, nejde"),
    ("Lhůta neběží, nejde-li o případ podle zákona.", "li o případ podle zákona"),
    ("Pokuta činí 1 000 000 Kč ročně podle návrhu.", "000 000 Kč ročně podle návrhu"),
    # R13: rozsah a číslo předpisu („1 až 5 let“ se zkrácením na „1“ mění význam)
    ("Trest odnětí svobody na 1–5 let.", "Trest odnětí svobody na 1"),
    ("Trest odnětí svobody na 1-5 let.", "Trest odnětí svobody na 1"),
    ("Trest odnětí svobody na 1–5 let podle zákona.", "5 let podle zákona"),
    ("Podle zákona č. 586/1992 Sb., o daních z příjmů.", "Podle zákona č. 586"),
    ("Podle zákona č. 586/1992 Sb., o daních z příjmů.", "1992 Sb., o daních z příjmů"),
])
def test_citace_neriznuta_uvnitr_cisla_ani_slova_se_spojovnikem(doc, quote):
    errs = at.public_text_errors({"quote": doc}, _caption(f"PN uvádí: „{quote}“."), 1)
    assert _has(errs, "R4"), errs


@pytest.mark.parametrize("doc,quote", [
    ("Pokuta se ukládá ve výši 1 000 000 Kč.", "Pokuta se ukládá ve výši 1 000 000 Kč"),
    ("Sazba daně se zvyšuje na 1,5 % základu.", "Sazba daně se zvyšuje na 1,5 %"),
    ("Lhůta neběží, nejde-li o případ podle zákona.", "Lhůta neběží, nejde-li o případ"),
    ("Trest odnětí svobody na 1–5 let.", "Trest odnětí svobody na 1–5 let"),
    ("Trest odnětí svobody na 1-5 let.", "Trest odnětí svobody na 1-5 let"),
    ("Podle zákona č. 586/1992 Sb., o daních z příjmů.", "Podle zákona č. 586/1992 Sb."),
    # konec věty za číslem, další věta začíná číslem nebo rozsahem: hranice slova zůstává
    ("Výše pokuty je uvedena v příloze 2. 3 měsíce po účinnosti se přezkoumá.", "Výše pokuty je uvedena v příloze 2."),
    ("Lhůta se počítá podle § 5. 1–3 dny se nezapočítávají.", "Lhůta se počítá podle § 5."),
])
def test_citace_cela_cisla_a_slova_projdou(doc, quote):
    assert not _has(at.public_text_errors({"quote": doc}, _caption(f"PN uvádí: „{quote}“."), 1), "R4")


# Krajní části citace s vynechávkou: první část nesmí začínat a poslední končit uvnitř čísla, rozsahu, čísla
# předpisu ani slova se spojovníkem (všechny části mají aspoň MIN_PART_WORDS slov, rozhoduje jen hranice slova)
@pytest.mark.parametrize("doc,quote", [
    ("Pokuta činí 1 000 000 Kč […] Lhůta pro zaplacení činí 30 dnů", "000 000 Kč […] Lhůta pro zaplacení činí"),
    ("Text na konci úseku […] Lhůta činí 1 000 000 Kč", "Text na konci úseku […] Lhůta činí 1 000"),
    ("Text na konci úseku […] Lhůta činí 1 000 000 Kč", "Text na konci úseku […] Lhůta činí 1"),
    ("Sazba se zvyšuje na 1,5 % základu daně […] dalšího textu tady a dál", "5 % základu daně […] dalšího textu tady"),
    ("Lhůta neběží, nejde-li o případ […] dalšího textu tady a dál", "li o případ […] dalšího textu tady"),
    ("úvodní text je zde […] Lhůta neběží, nejde-li o případ", "úvodní text je zde […] Lhůta neběží, nejde"),
    ("Trest na 1–5 let odnětí svobody […] dalšího textu tady a dál", "5 let odnětí svobody […] dalšího textu tady"),
    ("úvodní text je zde […] Trest odnětí svobody na 1–5 let", "úvodní text je zde […] Trest odnětí svobody na 1"),
    ("úvodní text je zde […] Trest odnětí svobody na 1-5 let", "úvodní text je zde […] Trest odnětí svobody na 1"),
    ("Podle zákona č. 586/1992 Sb., o daních z příjmů […] dalšího textu tady a dál",
     "1992 Sb., o daních z příjmů […] dalšího textu tady"),
    ("úvodní text je zde […] Podle zákona č. 586/1992 Sb., o daních z příjmů",
     "úvodní text je zde […] Podle zákona č. 586"),
])
def test_vynechavka_kraj_neriznuty_uvnitr_cisla_ani_slova(doc, quote):
    errs = at.public_text_errors({"quote": doc}, _caption(f"PN uvádí: „{quote}“."), 1)
    assert _has(errs, "R4"), errs


@pytest.mark.parametrize("doc,quote", [
    ("Pokuta činí 1 000 000 Kč […] Lhůta pro zaplacení činí 30 dnů", "1 000 000 Kč […] Lhůta pro zaplacení činí"),
    ("Text na konci úseku […] Lhůta činí 1 000 000 Kč ročně", "Text na konci úseku […] Lhůta činí 1 000 000"),
    ("Sazba se zvyšuje na 1,5 % základu daně […] dalšího textu tady a dál",
     "1,5 % základu daně […] dalšího textu tady"),
    ("Lhůta neběží, nejde-li o případ […] dalšího textu tady a dál", "nejde-li o případ […] dalšího textu tady"),
    ("úvodní text je zde […] Lhůta neběží, nejde-li o případ", "úvodní text je zde […] Lhůta neběží, nejde-li"),
    ("Trest na 1–5 let odnětí svobody […] dalšího textu tady a dál", "1–5 let odnětí svobody […] dalšího textu tady"),
    ("úvodní text je zde […] Trest odnětí svobody na 1–5 let podle zákona",
     "úvodní text je zde […] Trest odnětí svobody na 1–5 let"),
    ("úvodní text je zde […] Podle zákona č. 586/1992 Sb., o daních z příjmů",
     "úvodní text je zde […] Podle zákona č. 586/1992 Sb."),
    # poslední část končí s větou za číslem, další věta začíná rozsahem
    ("úvodní text je zde […] Lhůta se počítá podle § 5. 1–3 dny se nezapočítávají",
     "úvodní text je zde […] Lhůta se počítá podle § 5."),
])
def test_vynechavka_kraj_s_celym_cislem_projde(doc, quote):
    assert not _has(at.public_text_errors({"quote": doc}, _caption(f"PN uvádí: „{quote}“."), 1), "R4")


# Citace karty sama obsahuje „[…]“ (v3 zmena): popisek, který ji opíše i s vynechávkou na stejném místě, projde
# jako celek, i když má krajní část méně než MIN_PART_WORDS slov (tak to bylo před větví F2). Řez uvnitř slova
# a vynechávka jinde než v dokumentu dál neprojdou.
V3_QUOTE = "Lhůta pro zahájení řízení […] se zkracuje na 4 roky od poskytnutí dotace."


@pytest.mark.parametrize("quote", [
    "Lhůta pro zahájení řízení […] se zkracuje",
    "zahájení řízení […] se zkracuje na 4 roky",
    "Lhůta pro zahájení řízení […] se zkracuje na 4",
    "Lhůta pro zahájení řízení […] se zkracuje na 4 roky od poskytnutí dotace",
])
def test_vynechavka_z_citace_karty_projde_cela(quote):
    card = {"format": "zmena", "quote": V3_QUOTE}
    assert not _has(at.public_text_errors(card, _caption(f"Návrh uvádí: „{quote}“."), 1), "R4")


@pytest.mark.parametrize("quote", [
    "hůta pro zahájení řízení […] se zkracuje na 4",  # řez uvnitř slova
    "Lhůta pro zahájení řízení se zkracuje na 4 roky",  # vynechávka zmizela: text v dokumentu takhle nestojí
    "Lhůta pro zahájení […] se zkracuje na 4 roky",  # vynechávka jinde než v dokumentu
    "Lhůta pro zahájení řízení […] se zkracuje na 40",  # číslo, které dokument nemá
])
def test_vynechavka_z_citace_karty_jinak_neprojde(quote):
    card = {"format": "zmena", "quote": V3_QUOTE}
    assert _has(at.public_text_errors(card, _caption(f"Návrh uvádí: „{quote}“."), 1), "R4")


def test_r2_plati_v_citaci_mimo_dokument():
    card = {"quote": "Něco úplně jiného v dokumentu stojí zde"}
    errs = at.public_text_errors(card, _caption("V textu stojí: „podle slov ministryně jde o nutnost“."), 1)
    assert any(e.startswith(("R2", "R4")) for e in errs)
    assert any(e.startswith("R2") for e in errs), errs


def test_stopa_veta_o_zakonu_neni_volny_text():
    paths = dict(at.texts_of_card(_stopa_card()))
    assert not any(p.startswith("stopa.zakon.veta") or p.startswith("stopa.podnet.casti") for p in paths), paths
    assert "stopa.k_pn.co_meni" in paths


# ---------- bloky predpo a priklad (F3, posudek B2) ----------

AI_ERR = "popisek musí zmínit"


def _f3_card(name: str, **change) -> dict:
    card = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    card.update(change)
    return card


def _ai_err(card: dict, caption: str, ct: int) -> bool:
    return any(e.startswith(AI_ERR) for e in at.public_text_errors(card, caption, ct))


def test_known_people_predpo_priklad():
    assert "Test Poslanec" in at.known_people(_f3_card("predpo-pn-1796.json"))
    assert "Test Poslankyně" in at.known_people(_f3_card("priklad-pn-9702.json"))


def test_predpo_ai_bez_oznaceni():
    card = _f3_card("predpo-pn-1796.json")
    first = "PN 1796 mění ve vládním návrhu jednu částku."
    assert _ai_err(card, _caption(first), 235)
    assert not _ai_err(card, _caption(first.replace("částku.", "částku (shrnutí AI).")), 235)
    # štítek AI v šabloně chybí jen u výslovného ai: false; bez klíče ai je shrnutí od AI
    del card["predpo"]["praxe"]["ai"]
    assert _ai_err(card, _caption(first), 235)
    card["predpo"]["praxe"]["ai"] = False
    assert not _ai_err(card, _caption(first), 235)


def test_priklad_ai_bez_oznaceni():
    card = _f3_card("priklad-pn-9702.json")
    first = "PN 9702 snižuje poplatek za zkoušku."
    assert _ai_err(card, _caption(first), 999)
    assert not _ai_err(card, _caption(first.replace("zkoušku.", "zkoušku (shrnutí AI).")), 999)
    # modelový příklad má v šabloně štítek AI vždy, i s ai: false
    card["priklad"]["koho"]["ai"] = False
    card["priklad"]["priklad"]["ai"] = False
    assert _ai_err(card, _caption(first), 999)
    # bez kroků příkladu rozhoduje věta „koho se týká“: s ai: true označení AI potřebuje, s ai: false ne
    card["priklad"]["priklad"]["kroky"] = []
    card["priklad"]["koho"]["ai"] = True
    assert _ai_err(card, _caption(first), 999)
    card["priklad"]["koho"]["ai"] = False
    assert not _ai_err(card, _caption(first), 999)


@pytest.mark.parametrize("name,jmeno,klub,first", [
    ("predpo-pn-1796.json", "Test Poslanec", "Motoristé",
     "PN 1796 podle shrnutí AI mění jednu částku. Podal ho Test Poslanec (Motoristé) 22. září 2026."),
    ("priklad-pn-9702.json", "Test Poslankyně", "STAN",
     "PN 9702 podle shrnutí AI snižuje poplatek. Podala ho Test Poslankyně (STAN) 1. prosince 2026."),
])
def test_predpo_autor_bez_dalsich(name, jmeno, klub, first):
    # autor bloku má ze serveru i pn_autor (normalizace ho píše do každé varianty); spolu 3 → „a 3 další“
    card = _f3_card(name)
    block = card[card["format"]]
    card["pn_autor"] = [{"cislo": block["cislo"], "jmeno": jmeno, "klub": klub, "spolu": 3}]
    block["autor"]["spolu"] = 3
    errs = at.public_text_errors(card, _caption(first), card["ct"])
    assert any("a 3 další" in e for e in errs), errs
    ok = at.public_text_errors(card, _caption(first.replace(f"({klub})", f"({klub}) a 3 další poslanci")), card["ct"])
    assert ok == [], ok


@pytest.mark.parametrize("name,block,key", [("predpo-pn-1796.json", "predpo", "zmena"),
                                            ("priklad-pn-9702.json", "priklad", "doklad")])
def test_predpo_priklad_citace_z_bloku(name, block, key):
    # citace bloku (zmena.citace, doklad.citace) je doslovný text PN i bez pole quote na kartě
    card = _f3_card(name, quote="", quote_source="")
    citace = card[block][key]["citace"]
    assert citace in at._doc_quotes(card)
    first = f"PN podle shrnutí AI mění částku. V textu PN stojí: „{citace}“"
    assert not _has(at.public_text_errors(card, _caption(first), 999), "R4")
    changed = first.replace("nahrazuje částkou", "nahrazuje vyšší částkou")
    assert _has(at.public_text_errors(card, _caption(changed), 999), "R4")


@pytest.mark.parametrize("key,value", [("po", "poplatek za zkoušku jen 300 Kč"),
                                       ("pred", "poplatek za zkoušku celých 500 Kč")])
def test_predpo_pred_po_nejsou_citace_dokumentu(key, value):
    # predpo.zmena.pred/po zkracuje model (návrh 3.2), nejsou doslovným textem PN: v „…“ jako text PN neprojdou
    card = _f3_card("predpo-pn-9702.json")
    card["predpo"]["zmena"][key] = value
    assert value not in at._doc_quotes(card)
    errs = at.public_text_errors(card, _caption(f"PN podle shrnutí AI mění poplatek. V textu PN stojí: „{value}“."), 999)
    assert _has(errs, "R4"), errs
    # jako volný text karty se pole dál kontrolují
    assert f"predpo.zmena.{key}" in dict(at.texts_of_card(card))


def test_v3_zmena_pred_po_zustavaji_citaci_dokumentu():
    # formát zmena (v3) cituje v zmena.body[].pred/po dokument doslova: beze změny
    card = json.loads((FIXTURES / "v3-zmena-221.json").read_text(encoding="utf-8"))
    po = card["zmena"]["body"][1]["po"]
    assert len(po.split()) >= at.MIN_QUOTE_WORDS
    docs = at._doc_quotes(card)
    assert po in docs and card["zmena"]["body"][1]["pred"] in docs and card["zmena"]["body"][0]["po"] in docs
    errs = at.public_text_errors(card, _caption(f"Podle rozboru AI se mění počátek lhůty. Návrh uvádí: „{po}“."), 221)
    assert not _has(errs, "R4"), errs
    # příběh PN (pribeh.co.pred/po) také beze změny
    story = json.loads((FIXTURES / "pribeh-pn-1796.json").read_text(encoding="utf-8"))
    assert story["pribeh"]["co"]["pred"] in at._doc_quotes(story) and story["pribeh"]["co"]["po"] in at._doc_quotes(story)


def test_predpo_priklad_volne_texty():
    # model píše title, perex, zmena.pred/po/rozdil, praxe.text, znak.text, ferove, koho.veta a kroky příkladu;
    # štítky, popisky řádků, stav a fáze ze serveru se kontrolují taky (nevadí); citace, zdroje, autor, odkazy
    # a příznaky ai se přeskočí
    predpo = dict(at.texts_of_card(_f3_card("predpo-pn-9702.json")))
    for path in ("title", "perex", "predpo.zmena.pred", "predpo.zmena.po", "predpo.zmena.rozdil", "predpo.praxe.text",
                 "predpo.praxe.koho[0]", "predpo.znak.text", "predpo.ferove", "predpo.faze_text",
                 "predpo.vysledek.text", "predpo.vysledek.stanoviska", "predpo.zmena.pred_lab"):
        assert path in predpo, (path, predpo)
    assert not any(p.endswith((".citace", ".zdroj", ".url", ".typ", ".stav")) or ".autor" in p for p in predpo), predpo
    priklad = dict(at.texts_of_card(_f3_card("priklad-pn-9702.json")))
    for path in ("title", "perex", "priklad.koho.veta", "priklad.koho.stitky[0]", "priklad.priklad.kroky[0]",
                 "priklad.priklad.kroky[2]", "priklad.stav_text"):
        assert path in priklad, (path, priklad)
    assert not any(p.endswith((".citace", ".zdroj", ".url")) or ".autor" in p for p in priklad), priklad


def test_priklad_veta_je_volny_text():
    # klíč veta se přeskakuje jen jako konstanta bloku stopa (stopa.zakon.veta); koho.veta v priklad píše model
    card = _f3_card("priklad-pn-9702.json")
    card["priklad"]["koho"]["veta"] = "Ministryně tvrdí, že poplatek klesne."
    errs = at.public_text_errors(card, "", 999)
    assert any(e.startswith("R1 priklad.koho.veta") for e in errs), errs
    card["priklad"]["koho"]["veta"] = "Podle Vzorové by poplatek klesl."
    errs = at.public_text_errors(card, "", 999)
    assert any(e.startswith(("R2 priklad.koho.veta", "R8 priklad.koho.veta")) for e in errs), errs


# ---------- regresní běh nad vzory ----------

def _cards(folder: Path, pattern: str) -> list[Path]:
    return sorted(folder.glob(pattern))


@pytest.mark.parametrize("path", _cards(EXAMPLES, "*.json") + _cards(FIXTURES, "v3-*.json")
                         + _cards(FIXTURES, "pribeh-pn-*.json") + _cards(FIXTURES, "stopa-pn-*.json")
                         + _cards(FIXTURES, "predpo-pn-*.json") + _cards(FIXTURES, "priklad-pn-*.json")
                         + _cards(FIXTURES, "card-*.json"),
                         ids=lambda p: p.name)
def test_vzory_bez_nalezu(path):
    card = json.loads(path.read_text(encoding="utf-8"))
    assert at.public_text_errors(card, "", card.get("ct")) == []


@pytest.mark.parametrize("path", _cards(EXAMPLES, "caption-*.txt"), ids=lambda p: p.name)
def test_vzory_popisku_bez_nalezu(path):
    assert at.public_text_errors({}, path.read_text(encoding="utf-8").strip(), 311) == []


# skutečné karty generátoru z doby před kontrolou; nálezy jsou správné a čekané (proto pravidla vznikla)
# R8: karty z doby, kdy model směl jmenovat autory a spolupodepsané volným textem
REGRESE_EXPECTED = {
    "job7-v3-zmena.json": {"R2", "R8"},
    "job11-v2-pn.json": {"R8"},
    "job12-v2-pn.json": {"R8"},
    "job12-v3-zmena.json": {"R8"},
}


@pytest.mark.parametrize("path", _cards(REGRESE, "*.json"), ids=lambda p: p.name)
def test_regrese(path):
    card = json.loads(path.read_text(encoding="utf-8"))
    errs = at.public_text_errors(card, "", card.get("ct"))
    assert _codes(errs) == REGRESE_EXPECTED.get(path.name, set()), errs
    # „podala … spolu s Eliškou Olšákovou“ je úkon, ne výrok
    assert not any(e.startswith("R1") for e in errs)


def test_r3_dvojtecka_bez_uvozovek():
    assert "R3" in _codes(_errs("Ministryně financí: marže rafinerií vyrostly kvůli krizi."))
    assert "R3" in _codes(_errs("Schillerová: marže vyrostly."))
    assert "R3" not in _codes(_errs("Autor podle evidence psp.cz: Jan Novák (ANO)."))



# ---------- sondy z recenze PR #130 (pozitivní pravidlo: osoby jen strukturovaně) ----------

PROBE_PEOPLE = ["Jan Novák", "Alena Schillerová"]


def _probe(text: str, people=PROBE_PEOPLE) -> set[str]:
    return _codes(at.attribution_errors(text, where="x", people=people, docs=[], speeches=[]))


@pytest.mark.parametrize("text", [
    # p1: přisouzení výroku nebo hodnocení
    "Novák to označuje za nutnost.", "Schillerová míní, že daň je nízká.", "Novák se domnívá, že návrh pomůže.",
    "Ministryně financí to vidí jako chybu.", "Podle ministryně jde o krok správným směrem.",
    "Podle slov ministryně jde o chybu.", "Dle Nováka je to nutné.", "Novák píše, že návrh je špatný.",
    "Novák věří, že návrh projde.", "Novák mluvil o podvodu na voliče.",
    "Novák hovořil o tom, že daň zaplatí jedna firma.", "Novák zmínil, že jde o podvod.",
    "Novák odmítá, že by šlo o přílepek.", "Slovy Nováka jde o podvod.", "Novákovými slovy: tohle je podvod.",
    "Jan Novák (ANO): „Tohle je podvod na voliče.“", "Jan Novák (ANO) – „Tohle je podvod na voliče.“",
    "„Tohle je podvod,“ řekl Novák.", "„Tohle je podvod,“ zaznělo od Nováka.",
    "Z úst Nováka zaznělo, že jde o podvod.", "Opozice kritizuje novelu.",
    "Pirátský poslanec to odmítl jako nesmysl.", "Šéf klubu ANO to nazval skandálem.",
    "Novák: daň zaplatí jedna firma.", "V projevu J. Nováka 12. 11. zaznělo, že jde o podvod.",
    "Hrnčíř řekl, že návrh je protiústavní.", "Novák vzkazuje voličům, že daň klesne.", "Novák chválí návrh.",
    "Podle mluvčího ministerstva jde o chybu.", "Podle europoslance jde o chybu.", "Podle expertů jde o chybu.",
    "Podle opozičních poslanců jde o chybu.", "Ministerstvo financí tvrdí, že výnos bude 5 mld.",
    "Návrh ministryně tvrdí, že výnos bude 5 mld.", "Novela podle Nováka zdraží energie.",
    "Zákon, jak tvrdí Novák, zdraží energie.", "Text PN, který Novák hájí, ruší lhůtu.",
    # p3: výjimka pro dokument jen na začátku věty, věta i za číslem, jména mimo kartu
    "Babiš k návrhu řekl, že je to podvod.", "Hrnčíř o PN uvedl, že je protiústavní.",
    "Okamura k zákonu tvrdí, že daň zaplatí jedna firma.",
    "Lhůta začne v roce 2027. Hrnčíř řekl, že je protiústavní.", "Rakušan označil novelu za chybu.",
    "Novelu Rakušan označil za chybu.", "Ve Sněmovně zaznělo, že daň zaplatí jedna firma.",
    "Šebelová: tohle je chyba.", "Tom Philipp PN obhajoval.", "Philipp PN obhajoval.",
    # osoby z karty mimo strukturovaný tvar (R8)
    "Ministryně Schillerová PN podepsala.", "Jde o PN poslance Nováka.", "Novák navrhuje zrušit poplatek.",
])
def test_sondy_chyba(text):
    assert _probe(text), text


@pytest.mark.parametrize("text", [
    # p1: věcný text bez osoby
    "Sněmovna návrh zamítla 95 hlasy.", "Návrh ruší poplatek za vodu pro obce do 500 obyvatel.",
    "Vládní návrh zavádí daň z neočekávaných zisků.", "Daň se týká bank a energetických firem.",
    "Garanční výbor doporučil PN přijmout.", "Zpravodaj doporučil PN zamítnout.",
    "Výbor pro zdravotnictví PN podpořil.", "Ministerstvo vydá vyhlášku do 30 dnů.",
    "Poslanci ANO hlasovali pro, ODS proti.", "Hlasovalo 180 poslanců, pro bylo 95.",
    "Vláda návrh schválila 12. 10.", "Koalice má ve Sněmovně 108 hlasů.", "Zákon chce zrušit poplatky.",
    "Cílem změny je, aby obce platily méně.", "Návrh mění lhůtu, aby úřady stihly rozhodnout.",
    "Firmy budou muset uvádět cenu, aby ji zákazník viděl.", "Obce s rozšířenou působností budou mít nové úkoly.",
    "Zákon obchází dosavadní pravidla pro tendry.", "Kdo chce dávku, musí podat žádost do 30 dnů.",
    "Ministr zdravotnictví dostane nové pravomoci.",
    "Ministr musí do 3 měsíců vydat vyhlášku a uvést v ní seznam léků.", "Úřad musí do 30 dnů oznámit výsledek.",
    "Banka musí klienta upozornit na změnu poplatku.", "Prodejce musí uvádět původ masa.",
    "Zaměstnavatel musí zaměstnance upozornit na riziko.", "Senát návrh vrátil s pozměňovacími návrhy.",
    "Pacienti dostanou recept elektronicky, lékař jim ho vysvětlí.", "Obec pak oznámí termín voleb.",
    "Návrh v Senátu podpořili senátoři ODS.", "Lékárník musí pacienta upozornit na generikum.",
    "Exekutor dlužníkovi oznámí zahájení exekuce.", "Správce daně poplatníka vyzve k doplnění.",
    "Úprava přichází po kritice Ústavního soudu.",
    "Ústavní soud loni zrušil část zákona a uvedl, že je protiústavní.",
    "Nejvyšší kontrolní úřad upozornil na chyby v dotacích.", "ČNB varuje před inflací.",
    "Evropská komise požaduje změnu do roku 2027.",
    # p2: falešné nálezy z recenze
    "Změna reaguje na rozsudek Ústavního soudu.", "Úprava reaguje na loňskou inflaci.",
    "Firmy, které mají přerušené dodávky plynu, dostanou kompenzaci.", "Ceny dodávek elektřiny se zastropují.",
    "Návrh vlády uvádí, že výnos bude 5 mld. Kč.", "Důvodová zpráva vlády uvádí odhad 5 mld. Kč.",
    "PN ukládá vládě, aby do roku 2027 předložila zprávu.", "Sněmovna žádá vládu, aby připravila novelu.",
    "Ministr musí zajistit, aby lékárny měly zásoby.", "Novela má zabránit obcházení zákona.",
    "Cílem je zamezit obcházení pravidel přes švarcsystém.", "Úřad oznámil výsledek tendru.",
    "Banky budou muset klienty upozornit na poplatky.", "Pojišťovna musí klienta upozorňovat na změny.",
    "Podle ČSÚ je inflace 3 %.", "Podle NKÚ chybí 2 mld. Kč.", "Podle Eurostatu je dluh nízký.",
    "Podle návrhu se lhůta prodlouží na 60 dnů.", "Podle nové úpravy platí lhůta 60 dnů.",
    "Podle PN 2376 platí lhůta 60 dnů.", "Podle všeho PN projde.", "Podle Sněmovny je to v pořádku.",
    "Co to znamená pro poslance: nic.", "Hlasování: 95 pro, 40 proti.",
    "Zákon o DPH tvrdě dopadne na malé firmy.", "Novela zpřísňuje tresty, které soud uloží za krádež.",
    # reálné texty generátoru (měření 2026-11-28)
    "Podle odůvodnění návrh reaguje na požadavek ministerstva školství.",
    "K důchodům odůvodnění uvádí, že výdaje rostou o 23,3 miliardy.",
    "PN 2575 chce Technologické agentuře přidat 381 milionů korun.",
    "Ta určuje, která osoba poskytující službu se považuje za platformu.",
    "Platformová práce: PN 2570 zvyšuje horní hranice pokut.",
    "Celkové výdaje ani schodek rozpočtu se podle něj nemění.",
])
def test_sondy_bez_chyby(text):
    assert not _probe(text, people=["Jan Novák"]), (text, at.attribution_errors(
        text, where="x", people=["Jan Novák"], docs=[], speeches=[]))


def test_sonda_nazev_tisku_v_uvozovkach():
    card = {"nazev": "Vládní návrh zákona o dani z neočekávaných zisků",
            "pn_autor": [{"cislo": 2376, "jmeno": "Jan Novák", "klub": "ANO", "spolu": 0}]}
    cap = "PN 2376 k návrhu „zákona o dani z neočekávaných zisků“ podal Jan Novák (ANO).\n\nShrnutí AI."
    assert at.public_text_errors(card, cap, 311) == []


@pytest.mark.parametrize("cap,ok", [
    ("PN 2376 podal Jan Novák (ANO) a 3 další poslanci. Shrnutí AI.", True),
    ("PN 2376 podali Jan Novák (ANO) se 3 dalšími poslanci. AI.", True),
    ("PN 2376 podal Jan Novák (ANO) s dalšími 3 poslanci. AI.", True),
    ("PN Jana Nováka a 3 dalších poslanců ruší poplatek. AI.", True),
    ("PN 2376 podal Jan Novák (ANO), spolu s ním 3 další poslanci. AI.", False),
    ("Jan Novák (ANO) a 3 další poslanci podali PN 2376. Novák ho hájí. AI.", False),
    ("PN 2376 podal Jan Novák (ANO) a 3 další poslanci.\n\nNovákův PN ruší poplatek. AI.", False),
])
def test_sondy_strukturovane_jmeno(cap, ok):
    card = {"pn_autor": [{"cislo": 2376, "jmeno": "Jan Novák", "klub": "ANO", "spolu": 3}]}
    assert (at.public_text_errors(card, cap, 311) == []) is ok


def test_sonda_vicedilne_jmeno_autora():
    card = {"pn_autor": [{"cislo": 2571, "jmeno": "Irena Ferčíková Konečná", "klub": "Piráti", "spolu": 0}]}
    assert at.public_text_errors(card, "PN 2571 podala Irena Ferčíková Konečná (Piráti). AI.", 311) == []
    errs = at.public_text_errors(card, "PN 2571 podala Irena Ferčíková Konečná (Piráti) spolu s Gabrielou "
                                       "Svárovskou. AI.", 311)
    assert any("Gabrielou" in e for e in errs)


def test_sonda_pipeline_jina_osoba_v_popisku():
    card = {"pn_autor": [{"jmeno": "Jan Novák", "klub": "ANO", "spolu": 0}], "pribeh": {"titulek": "x"}}
    cap = "PN 2376 podal Jan Novák (ANO). Babiš k návrhu řekl, že jde o podvod.\n\nShrnutí AI."
    assert any(e.startswith("R1 popisek") for e in at.public_text_errors(card, cap, 311))


def test_vety_za_cislem():
    assert [s for _, s in at._sentences("Lhůta začne v roce 2027. Hrnčíř řekl ne.")] == [
        "Lhůta začne v roce 2027.", "Hrnčíř řekl ne."]
    assert len(at._sentences("V projevu J. Nováka 12. 11. zaznělo, že ne.")) == 1


# ---------- sondy z druhé recenze (p4): jednoslovné jméno, seznam příjmení ze serveru, úkony u role ----------

P4_CARD = {"pn_autor": [{"jmeno": "Jan Novák", "klub": "ANO", "spolu": 3}], "pribeh": {"titulek": "PN 2376 ruší poplatek"}}
P4_BASE = "PN 2376 podal Jan Novák (ANO) a 3 další poslanci. Shrnutí AI."


def _p4(extra: str, in_card: bool = False, card: dict | None = None) -> list[str]:
    c = dict(card or P4_CARD)
    if in_card:
        c["pribeh"] = {"titulek": "x", "co": {"text": extra}}
        return at.public_text_errors(c, P4_BASE, 311)
    return at.public_text_errors(c, P4_BASE + " " + extra, 311)


@pytest.mark.parametrize("text", [
    "Za návrhem stojí Okamura.", "Návrh podal Babiš.", "PN podpořil Babiš.", "Babiš je autorem návrhu.",
    "Babišův návrh ruší poplatek.", "Návrh ruší Babišův poplatek.", "Okamurova SPD návrh podpořila.",
    "Autorem je ve skutečnosti Okamura.", "Návrh sepsal Hrnčíř.", "Hrnčíř návrh odmítl.",
    "Babiš said, že je to podvod.", "Babiš tweetoval, že je to podvod.", "Babiš na síti X napsal, že jde o podvod.",
    "On k tomu dodal, že jde o podvod.", "Ten návrh prý zaplatí jedna firma.", "Prý jde o podvod na voliče.",
    "Ministryně: marže vyrostly.", "Ministryně financí návrh podpořila.", "Premiér návrh odmítl.",
    "Šéfka resortu to považuje za chybu.", "Poslankyně za ANO to považuje za chybu.",
    "Novák chce zrušit poplatek.", "Hlasoval pro něj i Babiš.", "Proti byl i Rakušan.",
    "Jan Novák (ANO) a 3 další poslanci. Novák je bývalý ministr.", "Novák byl odsouzen za podvod.",
])
def test_p4_chyba(text):
    assert _p4(text), text


@pytest.mark.parametrize("text", ["Návrh podal Babiš.", "Babišův návrh ruší poplatek.", "Za návrhem stojí Okamura."])
def test_p4_chyba_v_karte(text):
    assert _p4(text, in_card=True), text


P4_GOOD = [
    "PN ruší poplatek za odpad pro obce do 500 obyvatel.", "Garanční výbor PN doporučil přijmout.",
    "Sněmovna PN přijala 102 hlasy, proti bylo 40.", "Změna se týká zákona č. 586/1992 Sb., o daních z příjmů.",
    "Pro hlasovali poslanci ANO, SPD a Motoristů, proti ODS, STAN a Piráti.",
    "Novela míří do Senátu, ten má na ni 30 dnů.", "Lhůta pro podání přiznání se prodlužuje do 1. července.",
    "Ministerstvo financí bude muset do půl roku vydat vyhlášku.", "Česká národní banka dostane nové pravomoci.",
    "Dotace půjdou přes Státní fond podpory investic.", "Úprava se týká Prahy, Brna a Ostravy.",
    "Týká se to i obcí jako Lidice nebo Ležáky.", "Platí to pro Českou správu sociálního zabezpečení.",
    "Sníží se daň pro OSVČ v paušálním režimu.", "Zákon o DPH se mění od 1. ledna 2027.",
    "Evropská komise požaduje změnu do roku 2027.", "Ústavní soud zákon loni zrušil.",
    "Návrh vrací Senát s pozměňovacími návrhy.", "Návrh reaguje na rozsudek Nejvyššího správního soudu.",
    "Ministr zdravotnictví dostane nové pravomoci.", "Státní úřad pro jadernou bezpečnost vydá povolení.",
    "PN přidává do zákona o zdravotních službách nový § 45a.", "Na Facebooku a Instagramu najdete další videa.",
    "Celé znění najdete na cosepece.cz.", "Změna dopadne na Správu železnic a Ředitelství silnic a dálnic.",
    "Úprava se týká zaměstnanců Policie ČR a Hasičského záchranného sboru.",
    "Peníze dostane Národní sportovní agentura.", "Návrh se týká Vojenského zpravodajství.",
    "Dálnice D1 dostane nový úsek u Brna.", "Platí to i pro Českou televizi a Český rozhlas.",
    "Firmy jako ČEZ zaplatí vyšší daň.", "Podle Ministerstva financí to vynese 5 mld. Kč.",
    "Výbor pro sociální politiku návrh projednal 12. 11.",
]


@pytest.mark.parametrize("text", P4_GOOD + [
    # reálné texty generátoru (měření 2026-11-28)
    "Titulky napsala AI webu cosepece.cz.", "Šest poslanců navrhlo novelu trestního zákoníku.",
    "Hlasovalo 180 poslanců, pro bylo 95.", "Slovo od slova stejné znění má i PN 2481.",
    "Během kontroly se domněnka podle § 9 považuje za naplněnou.", "Klub ANO ho podpořil.",
])
def test_p4_bez_chyby(text):
    assert _p4(text) == [], (text, _p4(text))


SURNAMES = ["Babiš", "Okamura", "Rakušan", "Schillerová", "Nový", "Novák"]


@pytest.mark.parametrize("text", [
    "Babiš je bývalý premiér.", "Babišova vláda návrh připravila.", "PN se týká i Okamurovy strany.",
    "Rakušanovi návrh nevadí.", "Odhad připravilo ministerstvo Schillerové.", "Text navrhl i Nový.",
])
def test_seznam_prijmeni_ze_serveru(text):
    card = dict(P4_CARD, prijmeni_osob=SURNAMES)
    assert any("příjmení" in e for e in _p4(text, card=card)), text


def test_seznam_prijmeni_nesahne_na_strukturovane_ani_bezna_slova():
    card = dict(P4_CARD, prijmeni_osob=SURNAMES)
    assert _p4("Nová úprava platí od ledna.", card=card) == []
    assert at.public_text_errors(card, P4_BASE, 311) == []  # Novák je autor ve strukturovaném tvaru
    assert "prijmeni_osob" not in dict(at.texts_of_card(card))


def test_normalizace_prevezme_seznam_prijmeni():
    from conftest import load_fixture
    from hlidac_reels.generator.normalize import normalize
    server = dict(load_fixture("card-1-v2.json"), prijmeni_osob=["Babiš", "Okamura"])
    new, _, _ = normalize(load_fixture("v3-pn-311.json"), "x\n\nHodnotíme postup, ne politický obsah.", fmt="pn",
                          focus_info=[], server_card=server)
    assert new["prijmeni_osob"] == ["Babiš", "Okamura"]


# ---------- sondy z třetí recenze (p5): příjmení tvaru přídavného jména, postoje u jména a role ----------

P5_SN = ["Babiš", "Okamura", "Hrnčíř", "Rakušan", "Schillerová", "Nový", "Malý", "Nová", "Novák", "Šebelová",
         "Philipp", "Fiala", "Havlíček"]


def _p5(text: str, sn=P5_SN, where: str = "cap") -> list[str]:
    card = {"pn_autor": [{"jmeno": "Jan Novák", "klub": "ANO", "spolu": 3}], "pribeh": {"titulek": "PN ruší poplatek"}}
    if sn is not None:
        card["prijmeni_osob"] = sn
    if where == "card":
        card["pribeh"]["co"] = {"text": text}
        return at.public_text_errors(card, P4_BASE, 311)
    return at.public_text_errors(card, P4_BASE + " " + text, 311)


P5_BAD = [
    "Návrh podal Babiš.", "Za návrhem stojí Okamura.", "Babiš je autorem návrhu.", "Babišův návrh ruší poplatek.",
    "Okamurova SPD návrh podpořila.", "Hlasoval pro něj i Babiš.", "Proti byl i Rakušan.",
    "Babiš tweetoval, že je to podvod.", "Ministryně financí návrh podpořila.",
    "Poslankyně za ANO to považuje za chybu.", "Návrh podpořil senátor Vystrčil.", "Návrh kritizuje hejtman Kuba.",
    "Europoslanec Konečná ho odmítá.", "Za návrhem stojí Vystrčil.", "Vystrčil je autorem návrhu.",
    "Vystrčilův návrh ruší poplatek.", "Pro byl i Vystrčil.", "Kuba návrh odmítl.", "Kuba je proti.",
    "Vystrčil s návrhem nesouhlasí.", "Nová je autorkou návrhu.", "Malý návrh podal.", "Malý je proti.",
    "Nová ho odmítá.", "Ona je autorkou návrhu.", "Autorem je on.", "Ministr je proti.",
    "Premiér s ním nesouhlasí.", "Celý návrh je dílem jednoho poslance.", "Šéf hnutí ANO je proti.",
    "Předseda vlády návrh podpořil.", "Bývalý ministr financí návrh podpořil.", "Prezident zákon podepíše.",
    "Prezident zákon nepodepíše.",
]


@pytest.mark.parametrize("text", P5_BAD)
def test_p5_chyba(text):
    assert _p5(text), text
    assert _p5(text, where="card"), text


@pytest.mark.parametrize("text", ["Návrh podal Babiš.", "Proti byl i Vystrčil."])
def test_p5_prvni_odstavec(text):
    card = {"pn_autor": [{"jmeno": "Jan Novák", "klub": "ANO", "spolu": 3}], "prijmeni_osob": P5_SN}
    cap = "PN 2376 podal Jan Novák (ANO) a 3 další poslanci. " + text + "\n\nShrnutí AI. Víc na webu."
    errs = at.public_text_errors(card, cap, 311)
    assert any(e.startswith("R8 text pro X") or e.startswith("R1 text pro X") for e in errs), errs


P5_GOOD = [
    "Nová lhůta platí od ledna.", "Malý podnikatel zaplatí méně.", "Nový poplatek zavádí PN 2376.",
    "Malé obce dostanou víc peněz.", "Fialová nafta zdraží.", "Havlíčkův Brod dostane obchvat.",
    "Pro hlasovalo 102 poslanců.", "Návrh podpořil garanční výbor.", "Senát návrh vrátil.",
    "Ministerstvo financí návrh podpořilo.", "Vláda návrh podpořila.", "Poslanci PN přijali.",
    "Zákon podepsal prezident.", "Ministr zdravotnictví dostane nové pravomoci.",
    "Ministr musí vydat vyhlášku do 30 dnů.", "Úprava se týká Prahy, Brna a Ostravy.",
    "Platí to pro Českou správu sociálního zabezpečení.", "Dotace půjdou přes Státní fond podpory investic.",
    "Návrh reaguje na rozsudek Nejvyššího správního soudu.", "Peníze dostane Národní sportovní agentura.",
    "Firmy jako ČEZ zaplatí vyšší daň.", "Zákon o DPH se mění od 1. ledna 2027.",
    "Týká se to i obcí jako Lidice nebo Ležáky.", "Zdraží se služby Českých drah a Pražské plynárenské.",
    "Změna se týká Úřadu práce ČR.", "Úřad musí žadatele o změně informovat.", "Obec poplatek vybere do konce roku.",
    "Novela míří do Senátu, ten má na ni 30 dnů.", "Lhůta se prodlužuje kvůli Evropské unii.",
    "Peníze půjdou i do Moravskoslezského kraje.", "Platí to pro Masarykovu univerzitu.",
    "Úprava se týká Kunratického lesa.", "Dálnice D1 vede přes Vysočinu.",
]


@pytest.mark.parametrize("text", P5_GOOD)
def test_p5_bez_chyby(text):
    assert _p5(text) == [], (text, _p5(text))
    assert _p5(text, sn=None) == [], text


@pytest.mark.parametrize("text", P4_GOOD)
def test_p4_bez_chyby_se_seznamem(text):
    assert _p5(text) == [], (text, _p5(text))
