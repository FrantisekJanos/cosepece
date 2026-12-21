"""Jednorázový převod programového dokumentu z PDF na datový soubor s body (programy/data/<klíč>.json).

Server PDF nestahuje ani nečte. Body z něj připraví člověk tímto skriptem jednou, datový soubor je v repozitáři
a ingest ho jen načte (ingest.sync_programy, Zdroj.soubor). Soubor uvádí adresu PDF, jeho archivní kopii a SHA-256,
takže výsledek jde zopakovat a zkontrolovat:

    1. stáhnout PDF z adresy zdroje (Zdroj.url, v datovém souboru pdf.url) nebo jeho archivní kopii
       (PREVODY, v datovém souboru pdf.archiv); mají stejný otisk
    2. python -m hlidac_rag.programy.prevod_pdf vlada-2022 cesta/k/souboru.pdf

Skript ověří SHA-256 souboru, pustí `pdftohtml -xml -i -q -stdout` (poppler-utils; vydá řádky textu s polohou,
velikostí a řezem písma), složí z řádků body a přepíše datový soubor. Poppler je potřeba jen k tomuto převodu,
služba ho nepoužívá. Verzi poppleru, kterou soubor vznikl, uvádí jeho pole `prevod`; jiná verze může dělit řádky
jinak, proto rozdíl po opakovaném převodu nejdřív porovnat s touto verzí.

Pravidla skládání (psaná pro PDF z Wordu: jeden sloupec, odstavce do bloku, odrážky):
- čte se od strany `od_strany` (před ní je titul a obsah) a od první kapitoly; číslo strany v patě se vynechá
- řádek celý tučně písmem velikosti `kapitola_od` a větším je kapitola, jiný řádek celý tučně je oddíl; dva oddíly
  po sobě bez bodu mezi nimi se skládají („Finance › Zdravé veřejné finance“), stejně jako v parser.rozdel;
  nadpis zalomený na dva řádky se spojí
- nový bod začíná odrážkou, větší mezerou mezi řádky než řádkování (nový odstavec) nebo jiným odsazením
- přes hranici strany bod pokračuje, jen když poslední řádek na straně sahal k pravému okraji a nový řádek nezačíná
  odrážkou (poslední řádek odstavce k okraji nesahá)
- text se nemění: řádky se spojí mezerou a sjednotí se mezery; znak odrážky do textu nepatří

PDF ze sazby (volební programy 2025: víc písem, sloupce, barevné nadpisy) má v převodu `sazba` a skládá se jinak,
podle písem (body_podle_pisem):
- každé písmo (řez a velikost) má v Sazba.pisma roli: kapitola, oddíl, pododdíl, text, úvodní text kapitoly, návěští
  (tučný začátek bodu) nebo vynechat (záhlaví a paty stran, čísla stran, obsah); písmo bez role je chyba, takže se
  žádný text neztratí bez povšimnutí
- čte se od první kapitoly na stranách `od_strany` až `do_strany`, části řádku zleva doprava; nadpis na víc řádků
  se spojí, cesta bodu je „kapitola › oddíl › pododdíl“
- nový bod začíná odrážkou nebo šipkou, návěštím, po nadpisu nebo po mezeře mezi řádky větší než
  `radkovani` × velikost písma
- odstavec, který nekončí interpunkcí konce věty, pokračuje dalším, když ten začíná malým písmenem (věta rozdělená
  sazbou); přes hranici strany bod pokračuje, jen když věta neskončila
- slovo rozdělené na konci řádku spojovníkem se spojí; části řádku daleko od sebe (tabulka) dělí mezera
- `skryty_text` přidá `pdftohtml -hidden`: text, který PDF nekreslí písmem (nadpis s barevným přechodem, odrážky
  jako tvary), by jinak ve výstupu chyběl
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from hlidac_rag.programy.parser import ODDELOVAC, RE_KONEC_VETY
from hlidac_rag.programy.zdroje import ZDROJE

ADRESAR_DAT = Path(__file__).parent / "data"
ODRAZKY = {"\uf0b7", "●", "•"}    # U+F0B7: odrážka písma Symbol, jak ji vydá poppler
STEJNY_RADEK = 7                  # části textu s horním okrajem do tolika bodů od sebe jsou jeden řádek
RE_PISMO = re.compile(r'<fontspec id="(\d+)" size="(\d+)" family="([^"]*)"')
RE_STRANA = re.compile(r'<page number="(\d+)"[^>]*>')
RE_TEXT = re.compile(r'<text top="(\d+)" left="(\d+)" width="(\d+)" height="\d+" font="(\d+)">(.*?)</text>', re.S)
RE_ZNACKA = re.compile(r"<[^>]+>")

# role písma v sázeném PDF (Sazba.pisma)
KAPITOLA = "kapitola"
ODDIL = "oddil"
PODODDIL = "pododdil"             # nadpis o úroveň níž; další oddíl ho ruší
TEXT = "text"
TEXT_KAPITOLY = "text_kapitoly"   # odstavec přímo pod kapitolou (její úvod): rozepsaný oddíl pro něj neplatí
NAVESTI = "navesti"               # písmo slov, kterými začíná nový bod („Toto chceme:“); slova v textu bodu zůstávají
VYNECH = "vynech"                 # záhlaví a pata strany, obsah, obálka
ODRAZKY_SAZBY = ODRAZKY | {"→"}


@dataclass(frozen=True)
class Sazba:
    """Pravidla pro PDF ze sazby (InDesign): co je řádek zač, říká jeho písmo, viz body_podle_pisem."""
    pisma: dict[tuple[str, int], str]   # (řez písma, velikost ve výstupu poppleru) → role; písmo bez role je chyba
    radkovani: float                    # největší rozestup řádků jednoho odstavce v násobcích velikosti písma
    do_strany: int | None = None        # poslední strana s textem programu (za ní je obálka)
    oddil_konci_stranou: bool = False   # odstavec nahoře na další straně, který nepokračuje ve větě, k oddílu nepatří


@dataclass(frozen=True)
class Prevod:
    archiv: str          # kopie PDF ve Wayback Machine se stejným otiskem
    sha256: str
    bajtu: int
    overeno: str         # RRRR-MM-DD: kdy byl otisk PDF na adrese zdroje i v archivu ověřen
    od_strany: int       # první strana s textem programu
    kapitola_od: int = 24     # velikost písma kapitoly ve výstupu poppleru (16 b. v PDF)
    pravy_okraj: int = 780    # řádek končící za touto souřadnicí sahá k pravému okraji
    pata_od: int = 1150       # níž je na straně jen její číslo
    sazba: Sazba | None = None    # sázené PDF: body se skládají podle písem, ne podle pravidel výše
    skryty_text: bool = False     # pdftohtml -hidden: nadpisy vysázené přechodem barev a odrážky kreslené jako tvar


PREVODY: dict[str, Prevod] = {
    # Znění, se kterým vláda Petra Fialy žádala Sněmovnu o důvěru (PDF z Wordu vytvořené 7. 1. 2022, 53 stran).
    # Otisk je stejný na vlada.gov.cz, na uv.gov.cz i v archivní kopii ze 7. 1. 2022.
    "vlada-2022": Prevod(
        archiv="https://web.archive.org/web/20220107185100/https://www.vlada.cz/assets/jednani-vlady/"
               "programove-prohlaseni/programove-prohlaseni-vlady-Petra-Fialy.pdf",
        sha256="ce02e52c456ed072e9d172a2bb78856b1f46feabd7834c53c965c43275ee95df",
        bajtu=1061933,
        overeno="2026-12-07",
        od_strany=3,
    ),
    # Volební programy 2025 (volby do Sněmovny 3. a 4. 10. 2025): PDF ze sazby, body se skládají podle písem (Sazba).
    # Kopie v archivu je poslední pořízená před koncem voleb; stejný otisk má soubor na webu strany i 20. 12. 2026.
    # Písma s rolí VYNECH jsou záhlaví a paty stran, čísla stran a obsah; strany mimo rozsah jsou obálky.
    "ano-2025": Prevod(
        archiv="https://web.archive.org/web/20251004092237/https://www.anobudelip.cz/file/edee/ke-stazeni/"
               "volebni-program-2025.pdf",
        sha256="62e87d136ff8ed780a0a48ca09e0fdf0be80b38e8af61fa5bd55eacdb72f46ea",
        bajtu=591387,
        overeno="2026-12-20",
        od_strany=2,                # strana 1 je obálka; úvodní dopis (kapitola ÚVOD) k programu patří
        sazba=Sazba(radkovani=1.45, do_strany=37, pisma={
            ("LoosExtraWide-Black", 20): KAPITOLA,
            ("CodecPro-Heavy", 18): ODDIL,              # „Naše priority:“
            ("LoosExtraWide-Black", 12): ODDIL,
            ("CodecPro-ExtraBold", 14): TEXT_KAPITOLY,  # úvodní odstavec kapitoly, vysázený pod prioritami
            ("CodecPro-News", 13): TEXT,
            ("CodecPro-Heavy", 16): TEXT,               # číslované priority a podpis úvodu
            ("CodecPro-Heavy", 27): TEXT,               # začátek úvodního dopisu
            ("CodecPro-ExtraBold", 12): TEXT, ("CodecPro-ExtraBold", 13): TEXT,     # pět bodů v úvodu
            ("CodecPro-ExtraBold", 11): VYNECH, ("CodecPro", 11): VYNECH, ("Gotham", 11): VYNECH,
            ("CodecPro", 15): VYNECH, ("CodecPro-Light", 15): VYNECH,              # obsah na straně 2
        }),
    ),
    "motoriste-2025": Prevod(
        archiv="https://web.archive.org/web/20250925231750/https://motoristesobe.cz/wp-content/uploads/"
               "Volebni_program-2025_MOTORISTE-SOBE.pdf",
        sha256="1c51d2b9a129fd218da7f809951c8776232c2f8a93b81f03cb7a3509337f1b22",
        bajtu=407923,
        overeno="2026-12-20",
        od_strany=1,
        sazba=Sazba(radkovani=1.45, pisma={
            ("Montserrat-ExtraBold", 66): KAPITOLA,     # název programu na straně 1, pod ním úvodní dopis
            ("Montserrat-ExtraBold", 45): KAPITOLA, ("Montserrat", 45): KAPITOLA,
            ("Montserrat", 17): ODDIL, ("Montserrat", 21): ODDIL,
            ("Montserrat-Medium", 24): TEXT_KAPITOLY,
            ("Montserrat", 13): TEXT, ("Montserrat", 11): TEXT,
            ("Montserrat-Medium", 13): TEXT, ("Montserrat-Medium", 17): TEXT,       # úvodní dopis
            ("Montserrat-ExtraBold", 19): VYNECH,       # název kapitoly opakovaný v rohu dalších stran
            ("Montserrat-ExtraBold", 26): VYNECH, ("Montserrat-ExtraBold", 16): VYNECH,
            ("Montserrat-ExtraBold", 10): VYNECH, ("Montserrat-ExtraBold", 9): VYNECH,
            ("Montserrat-Medium", 9): VYNECH,
            ("Montserrat", 9): VYNECH,                  # pata; na straně 18 i zapomenutý výplňový text sazby
        }),
    ),
    # Adresa je úložiště dokumentů strany, na které vede odkaz ze stránky pirati.cz/program; tentýž soubor byl před
    # volbami i na webu kampaně nakopnemeto.pirati.cz, který už neexistuje. Názvy pilířů a odrážky kreslí PDF jako
    # tvary, proto skryty_text.
    "pirati-2025": Prevod(
        archiv="https://web.archive.org/web/20250925231042/https://majak.pirati.cz/documents/506/"
               "PROGRAM_PIRATU_2025.pdf",
        sha256="7916a67620577490c7856b0968c56d82aa7898cb73d589440c9764bf86c2649a",
        bajtu=189160,
        overeno="2026-12-20",
        od_strany=3,
        skryty_text=True,
        sazba=Sazba(radkovani=1.3, do_strany=29, pisma={
            ("BebasNeuePro", 95): KAPITOLA, ("BebasNeuePro-SmEBdIt", 95): KAPITOLA,   # „1. PILÍŘ:“ a jeho název
            ("BebasNeuePro-SmEBdIt", 78): KAPITOLA,     # „POVOLEBNÍ STRATEGIE…“
            ("BebasNeuePro-SmEEb", 33): ODDIL,
            ("BebasNeuePro-SmEBd", 21): PODODDIL,
            ("BebasNeuePro-SmEEbIt", 21): NAVESTI, ("BebasNeuePro-SmEEb", 21): NAVESTI,   # „Zde je problém:“
            ("BebasNeuePro-SmERg", 21): TEXT, ("BebasNeuePro-SmEIt", 21): TEXT,
            ("BebasNeuePro-SmERg", 23): TEXT, ("BebasNeuePro-SmEBd", 23): TEXT,
            ("BebasNeuePro-SmEBd", 15): VYNECH, ("BebasNeuePro-SmEBd", 17): VYNECH,
        }),
    ),
    "spd-2025": Prevod(
        archiv="https://web.archive.org/web/20251001173258/https://spd.cz/wp-content/uploads/2025/09/"
               "Program-SPD-pro-volby-do-Poslanecke-snemovny-2025.pdf",
        sha256="b74bfc6f6ba755e6d2ac390fad2ff4db56adf789083f69efe8c2db38c09c0a88",
        bajtu=557024,
        overeno="2026-12-20",
        od_strany=2,
        # každý oddíl má jeden odstavec; odstavec bez nadpisu nahoře na straně 15 uvádí další část kapitoly
        sazba=Sazba(radkovani=1.45, do_strany=27, oddil_konci_stranou=True, pisma={
            ("Montserrat-Black", 51): KAPITOLA,         # „NAŠE VOLEBNÍ DESATERO“
            ("Montserrat-ExtraBold", 20): KAPITOLA,     # název kapitoly v záhlaví každé její strany
            ("Montserrat-Black", 24): ODDIL, ("Montserrat-Thin", 20): ODDIL,
            ("Montserrat-Black", 16): NAVESTI,          # „SUVERÉNNÍ STÁT“ a další hesla v preambuli
            ("Montserrat-Black", 29): TEXT_KAPITOLY,    # heslo pod desaterem
            ("Montserrat", 16): TEXT, ("Montserrat", 19): TEXT,
            ("Montserrat", 18): TEXT,                   # podpis pod heslem
            ("Montserrat-Thin", 14): VYNECH,
        }),
    ),
    "spolu-2025": Prevod(
        archiv="https://web.archive.org/web/20250925230252/https://spolu25.cz/pdf/SPOLU-program-2025.pdf",
        sha256="892814e6fd356477d515c4338889c0ef9bd974fa9d8e83b96459b20c5c3fd3f3",
        bajtu=179648,
        overeno="2026-12-20",
        od_strany=3,
        sazba=Sazba(radkovani=1.45, do_strany=30, pisma={
            ("National2Compressed", 47): KAPITOLA,
            ("FeatureDeck", 21): ODDIL,
            ("FeatureDeck", 17): TEXT,
            ("National2Compressed", 26): VYNECH,        # „Sekce programu“ nad názvem kapitoly
            ("FeatureDeck", 11): VYNECH,
        }),
    ),
}


@dataclass(frozen=True)
class Radek:
    strana: int
    top: int             # horní okraj řádku
    left: int            # levý okraj textu (bez odrážky)
    pravy: int           # pravý okraj textu
    velikost: int
    tucne: bool          # celý text řádku je tučně
    odrazka: bool        # řádek začíná odrážkou
    text: str


@dataclass(frozen=True)
class BodPdf:
    kapitola: str        # „Veřejné finance › Finance › Zdravé veřejné finance“
    text: str
    strana: int          # strana PDF, na které bod začíná


def radky_z_xml(xml: str) -> list[Radek]:
    """Řádky textu z výstupu `pdftohtml -xml` v pořadí na stranách; prázdné řádky se vynechají."""
    velikosti = {m.group(1): int(m.group(2)) for m in RE_PISMO.finditer(xml)}
    casti = RE_STRANA.split(xml)[1:]
    radky: list[Radek] = []
    for cislo, obsah in zip(casti[0::2], casti[1::2]):
        kusy = []
        for m in RE_TEXT.finditer(obsah):
            top, left, sirka, pismo, vnitrek = m.groups()
            text = html.unescape(RE_ZNACKA.sub("", vnitrek)).replace("\xa0", " ")
            kusy.append({"top": int(top), "left": int(left), "pravy": int(left) + int(sirka),
                         "velikost": velikosti[pismo], "tucne": "<b>" in vnitrek, "text": text,
                         "odrazka": text.strip() in ODRAZKY})
        kusy.sort(key=lambda k: (k["top"], k["left"]))
        skupiny: list[list[dict]] = []
        for k in kusy:
            if skupiny and abs(k["top"] - skupiny[-1][0]["top"]) <= STEJNY_RADEK:
                skupiny[-1].append(k)
            else:
                skupiny.append([k])
        for skupina in skupiny:
            skupina.sort(key=lambda k: k["left"])
            pismena = [k for k in skupina if k["text"].strip() and not k["odrazka"]]
            if not pismena:
                continue
            radky.append(Radek(
                strana=int(cislo), top=pismena[0]["top"], left=pismena[0]["left"],
                pravy=max(k["pravy"] for k in pismena), velikost=max(k["velikost"] for k in pismena),
                tucne=all(k["tucne"] for k in pismena), odrazka=any(k["odrazka"] for k in skupina),
                text=" ".join("".join(k["text"] for k in skupina if not k["odrazka"]).split())))
    return radky


def body_z_xml(xml: str, od_strany: int = 1, kapitola_od: int = 24, pravy_okraj: int = 780,
               pata_od: int = 1150) -> list[BodPdf]:
    """Body dokumentu z výstupu `pdftohtml -xml` podle pravidel v záhlaví modulu."""
    radky = radky_z_xml(xml)
    if not radky:
        raise ValueError("ve výstupu pdftohtml není žádný text (PDF jen z obrázků?)")
    kapitola: str | None = None
    oddily: list[str] = []
    body: list[dict] = []
    rozepsany: dict | None = None      # bod, ke kterému se přidávají řádky
    predchozi: Radek | None = None
    za_oddilem = False                 # předchozí řádek byl nadpis oddílu

    def radkovani(r: Radek) -> float:
        """Největší rozestup řádků téhož odstavce (v PDF 20 bodů u písma 16, 22 u písma 18)."""
        return r.velikost * 1.25 + 3.5

    for r in radky:
        if r.strana < od_strany or (r.top >= pata_od and r.text.isdigit()):
            continue
        tesne_pod = predchozi is not None and predchozi.strana == r.strana and r.top - predchozi.top <= radkovani(r)
        if r.tucne and r.velikost >= kapitola_od:
            kapitola, oddily, rozepsany, za_oddilem = r.text, [], None, False
        elif kapitola is None:
            continue                   # text před první kapitolou (zbytek obsahu)
        elif r.tucne:
            if za_oddilem and tesne_pod:
                oddily[-1] += " " + r.text       # nadpis zalomený na dva řádky
            elif za_oddilem:
                oddily.append(r.text)
            else:
                oddily = [r.text]
            rozepsany, za_oddilem = None, True
        else:
            za_oddilem = False
            pres_stranu = predchozi is not None and predchozi.strana != r.strana and predchozi.pravy >= pravy_okraj
            if (rozepsany is not None and not r.odrazka and abs(r.left - rozepsany["left"]) <= 3
                    and (tesne_pod or pres_stranu)):
                rozepsany["text"] += " " + r.text
            else:
                rozepsany = {"kapitola": ODDELOVAC.join([kapitola, *oddily]), "text": r.text, "strana": r.strana,
                             "left": r.left}
                body.append(rozepsany)
        predchozi = r
    return [BodPdf(b["kapitola"], b["text"], b["strana"]) for b in body]


@dataclass(frozen=True)
class _RadekSazby:
    strana: int
    top: int
    velikost: int
    role: str            # KAPITOLA, ODDIL, PODODDIL, TEXT nebo TEXT_KAPITOLY
    novy: bool           # řádek začíná odrážkou nebo návěštím: nový bod
    text: str
    left: int = 0        # levý okraj prvního písmene řádku (bez odrážky)


def _radky_sazby(xml: str, sazba: Sazba, od_strany: int) -> list[_RadekSazby]:
    """Řádky sázeného PDF s rolí podle písma, na každé straně shora dolů (nadpis strany bývá v souboru až za textem)."""
    pisma = {m.group(1): (m.group(3).split("+")[-1], int(m.group(2))) for m in RE_PISMO.finditer(xml)}
    casti = RE_STRANA.split(xml)[1:]
    radky: list[_RadekSazby] = []
    for cislo, obsah in zip(casti[0::2], casti[1::2]):
        strana = int(cislo)
        if strana < od_strany or (sazba.do_strany is not None and strana > sazba.do_strany):
            continue
        kusy = []
        for m in RE_TEXT.finditer(obsah):
            top, left, sirka, pismo, vnitrek = m.groups()
            text = html.unescape(RE_ZNACKA.sub("", vnitrek)).replace("\xa0", " ")
            znak = text.strip()
            if znak in ODRAZKY_SAZBY or (len(znak) == 1 and unicodedata.category(znak) == "Co"):
                role = "odrazka"           # i když je vysázená písmem nadpisů
            elif not znak:
                role = None                # mezera mezi částmi řádku
            else:
                rez, velikost = pisma[pismo]
                role = sazba.pisma.get((rez, velikost))
                if role is None:
                    raise ValueError(f"písmo {rez} velikosti {velikost} nemá v pravidlech roli "
                                     f"(strana {strana}: „{znak[:40]}“)")
                if role == VYNECH:
                    continue
            kusy.append({"top": int(top), "left": int(left), "pravy": int(left) + int(sirka),
                         "velikost": pisma[pismo][1], "role": role, "text": text})
        kusy.sort(key=lambda k: (k["top"], k["left"]))
        skupiny: list[list[dict]] = []
        for k in kusy:
            if skupiny and abs(k["top"] - skupiny[-1][0]["top"]) <= STEJNY_RADEK:
                skupiny[-1].append(k)
            else:
                skupiny.append([k])
        odrazka_ceka = False               # odrážka na vlastním řádku patří k řádku pod ní
        for skupina in skupiny:
            skupina.sort(key=lambda k: k["left"])
            while skupina and skupina[0]["role"] is None:
                skupina.pop(0)
            if not skupina:
                continue
            odrazka = skupina[0]["role"] == "odrazka"
            if odrazka:
                skupina.pop(0)
            pismena = [k for k in skupina if k["role"] not in (None, "odrazka")]
            if not pismena:
                odrazka_ceka = odrazka_ceka or odrazka
                continue
            navesti = pismena[0]["role"] == NAVESTI
            role_radku = {TEXT if k["role"] == NAVESTI else k["role"] for k in pismena}
            text = " ".join(_spoj_casti(skupina).split())
            if len(role_radku) > 1:
                raise ValueError(f"strana {strana}: řádek „{text[:60]}“ má dvě role ({', '.join(sorted(role_radku))})")
            if text[0] in ODRAZKY_SAZBY:   # odrážka napsaná v textu řádku
                odrazka, text = True, text[1:].strip()
            radky.append(_RadekSazby(strana, pismena[0]["top"], max(k["velikost"] for k in pismena), role_radku.pop(),
                                     odrazka or odrazka_ceka or navesti, text, pismena[0]["left"]))
            odrazka_ceka = False
    return radky


def _spoj_casti(casti: list[dict]) -> str:
    """Text řádku z jeho částí zleva doprava; části, které jsou v sazbě daleko od sebe (tabulka), dělí mezera."""
    text = ""
    for predchozi, cast in zip([None, *casti], casti):
        if (predchozi is not None and cast["left"] - predchozi["pravy"] > cast["velikost"] / 4
                and text[-1:].strip() and cast["text"][:1].strip()):
            text += " "
        text += cast["text"]
    return text


def _spoj_radky(zacatek: str, pokracovani: str) -> str:
    """Další řádek odstavce; slovo rozdělené na konci řádku („oligar-“ + „chy“) se složí zpět."""
    if len(zacatek) > 1 and zacatek[-1] == "-" and zacatek[-2].isalpha() and pokracovani[:1].islower():
        return zacatek[:-1] + pokracovani
    return f"{zacatek} {pokracovani}"


def body_podle_pisem(xml: str, sazba: Sazba, od_strany: int = 1) -> list[BodPdf]:
    """Body sázeného PDF (volební programy stran) z výstupu `pdftohtml -xml`. Pravidla:

    - roli řádku určuje jeho písmo (`sazba.pisma`): kapitola, oddíl, pododdíl, text, text přímo pod kapitolou; písmo
      bez role je chyba, ať o každém písmu rozhodne člověk; řádek složený z nadpisu a textu je taky chyba
    - řádky se čtou na straně shora dolů; čte se od první kapitoly a jen strany od `od_strany` do `sazba.do_strany`
    - nadpis na víc řádcích se spojí; oddíl nahradí předchozí oddíl i s pododdílem, pododdíl předchozí pododdíl,
      kapitola zruší obojí; kapitola opakovaná v záhlaví dalších stran nic nemění
    - pododdíl platí pro odsazený text pod sebou: odstavec, který začíná víc vlevo než nadpis pododdílu, patří
      zpátky oddílu
    - nadpis, pod kterým není žádný text, se neztratí: dva oddíly (pododdíly) po sobě se v cestě skládají (nadpis
      a podnadpis), a když nadpis z cesty mizí (další kapitola, vyšší nadpis, úvodní text kapitoly, konec
      dokumentu), zůstane jako samostatný bod; stejně tak nadpis s odrážkou, za kterým jde další nadpis s odrážkou
      (položky jednoho seznamu, heslo bez rozvedení); kapitola bez jediného bodu je chyba
    - nový bod začíná odrážkou (i šipkou), návěštím, po nadpisu a po větším rozestupu řádků, než je
      `sazba.radkovani` krát velikost písma
    - odstavec, který nekončí interpunkcí konce věty, pokračuje dalším odstavcem, když ten začíná malým písmenem
    - přes hranici strany bod pokračuje, jen když na předchozí straně věta neskončila; se `sazba.oddil_konci_stranou`
      patří odstavec, který takhle nepokračuje a nemá na své straně nadpis, přímo kapitole
    - text se nemění: řádky se spojí mezerou, sjednotí se mezery a složí se slova rozdělená na konci řádku
    """
    kapitola: str | None = None
    oddily: list[str] = []
    pocet_oddilu = 0                   # kolik položek `oddily` jsou oddíly (zbytek jsou pododdíly)
    body: list[dict] = []
    bodu_pred_kapitolou = 0
    rozepsany: dict | None = None      # bod, ke kterému se přidávají řádky
    nadpis: list | None = None         # [role, text, strana, odrážka, levý okraj] nadpisu, může pokračovat řádkem
    okraj_pododdilu: int | None = None # levý okraj nadpisu pododdílu, dokud pododdíl platí
    prazdny: dict | None = None        # poslední oddíl nebo pododdíl, pod kterým zatím není žádný bod
    predchozi: _RadekSazby | None = None

    def bod_z_nadpisu() -> None:
        """Nadpis bez textu, který z cesty mizí, zapíše jako samostatný bod."""
        nonlocal prazdny
        if prazdny is not None:
            body.append({"kapitola": prazdny["kapitola"], "text": prazdny["text"], "strana": prazdny["strana"]})
            prazdny = None

    def uzavri_nadpis() -> bool:
        """Zapíše rozepsaný nadpis; True = začala nová kapitola nebo oddíl."""
        nonlocal nadpis, kapitola, oddily, pocet_oddilu, rozepsany, prazdny, bodu_pred_kapitolou, okraj_pododdilu
        if nadpis is None:
            return False
        role, text, strana, odrazka, okraj = nadpis
        nadpis = None
        okraj_pododdilu = okraj if role == PODODDIL else None
        if role == KAPITOLA:
            if text == kapitola:
                return False           # záhlaví s názvem kapitoly na další straně
            bod_z_nadpisu()
            if kapitola is not None and len(body) == bodu_pred_kapitolou:
                raise ValueError(f"kapitola „{kapitola}“ nemá žádný bod: je to opravdu nadpis kapitoly?")
            kapitola, oddily, pocet_oddilu, bodu_pred_kapitolou = text, [], 0, len(body)
        else:
            # nadpis stejné úrovně hned po nadpisu bez textu se k němu v cestě přidá (nadpis a podnadpis), jen dva
            # nadpisy s odrážkou jsou položky jednoho seznamu; jinak nový nadpis ten předchozí nahradí
            sklada = (prazdny is not None and prazdny["role"] == role
                      and not (odrazka and prazdny["odrazka"]))
            if not sklada and (role == ODDIL or (prazdny is not None and prazdny["role"] == role)):
                bod_z_nadpisu()        # nadpis bez textu, který s novým nadpisem z cesty mizí
            if role == ODDIL:
                oddily = [*oddily, text] if sklada else [text]
                pocet_oddilu = len(oddily)
            else:
                oddily = [*oddily, text] if sklada else [*oddily[:pocet_oddilu], text]
            prazdny = {"role": role, "text": text, "strana": strana, "odrazka": odrazka,
                       "kapitola": ODDELOVAC.join([kapitola or "", *oddily[:-1]])}
        rozepsany = None
        return True

    for r in _radky_sazby(xml, sazba, od_strany):
        if r.role in (KAPITOLA, ODDIL, PODODDIL):
            if (nadpis is not None and nadpis[0] == r.role and not r.novy and predchozi.role == r.role
                    and predchozi.strana == r.strana and r.top - predchozi.top <= 2 * r.velikost):
                nadpis[1] += " " + r.text
            else:
                uzavri_nadpis()
                nadpis = [r.role, r.text, r.strana, r.novy, r.left]
            predchozi = r
            continue
        za_nadpisem = uzavri_nadpis()
        predchozi = r
        if kapitola is None:
            continue                   # text před první kapitolou
        if r.role == TEXT_KAPITOLY:
            bod_z_nadpisu()
            oddily, pocet_oddilu = [], 0
        if rozepsany is not None and not za_nadpisem and not r.novy and rozepsany["role"] == r.role:
            nedokoncena = not RE_KONEC_VETY.search(rozepsany["text"])
            if rozepsany["konci"] == r.strana:
                pokracuje = (r.top - rozepsany["top"] <= sazba.radkovani * r.velikost
                             or (nedokoncena and r.text[0].islower()))
            else:
                pokracuje = nedokoncena
        else:
            pokracuje = False
        if pokracuje:
            rozepsany["text"] = _spoj_radky(rozepsany["text"], r.text)
        else:
            if okraj_pododdilu is not None and r.left < okraj_pododdilu - r.velikost / 2:
                oddily, okraj_pododdilu = oddily[:pocet_oddilu], None      # odstavec zpátky na okraji oddílu
            if (sazba.oddil_konci_stranou and not za_nadpisem and rozepsany is not None
                    and rozepsany["konci"] != r.strana):
                oddily, pocet_oddilu = [], 0
            rozepsany = {"kapitola": ODDELOVAC.join([kapitola, *oddily]), "text": r.text, "strana": r.strana,
                         "role": r.role}
            body.append(rozepsany)
            prazdny = None
        rozepsany["konci"], rozepsany["top"] = r.strana, r.top
    uzavri_nadpis()
    bod_z_nadpisu()
    if not body:
        raise ValueError("ve výstupu pdftohtml není podle pravidel žádný bod (jiná písma, PDF jen z obrázků?)")
    return [BodPdf(b["kapitola"], b["text"], b["strana"]) for b in body]


def _poppler(cesta: Path, skryty_text: bool = False) -> tuple[str, str]:
    """(výstup `pdftohtml -xml`, verze poppleru); `skryty_text` přidá text, který PDF na straně nekreslí písmem."""
    prikaz = ["pdftohtml", "-xml", "-i", "-q", *(["-hidden"] if skryty_text else []), "-stdout", str(cesta)]
    try:
        xml = subprocess.run(prikaz, check=True, capture_output=True, timeout=120).stdout.decode("utf-8")
        verze = subprocess.run(["pdftohtml", "-v"], capture_output=True, timeout=30).stderr.decode("utf-8", "replace")
    except FileNotFoundError as e:
        raise RuntimeError("chybí pdftohtml (balík poppler-utils, na macOS `brew install poppler`)") from e
    m = re.search(r"pdftohtml version (\S+)", verze)
    return xml, m.group(1) if m else "neznámá verze"


def preved(klic: str, cesta: Path) -> dict:
    """Obsah datového souboru dokumentu `klic` z PDF v `cesta`; soubor s jiným otiskem odmítne."""
    p = PREVODY[klic]
    zdroj = next(z for z in ZDROJE if z.klic == klic)
    raw = Path(cesta).read_bytes()
    sha256 = hashlib.sha256(raw).hexdigest()
    if sha256 != p.sha256:
        raise ValueError(f"soubor má SHA-256 {sha256}, dokument {klic} má mít {p.sha256}")
    xml, verze = _poppler(Path(cesta), p.skryty_text)
    if p.sazba is not None:
        body = body_podle_pisem(xml, p.sazba, p.od_strany)
    else:
        body = body_z_xml(xml, p.od_strany, p.kapitola_od, p.pravy_okraj, p.pata_od)
    return {
        "klic": klic,
        "pdf": {"url": zdroj.url, "archiv": p.archiv, "sha256": p.sha256, "bajtu": len(raw), "overeno": p.overeno},
        "prevod": f"python -m hlidac_rag.programy.prevod_pdf {klic} <soubor.pdf> (pdftohtml {verze})",
        "body": [{"kapitola": b.kapitola, "text": b.text, "strana": b.strana} for b in body],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Převod programového dokumentu z PDF na datový soubor s body.")
    ap.add_argument("klic", choices=sorted(PREVODY), help="klíč dokumentu ze zdroje.ZDROJE")
    ap.add_argument("pdf", type=Path, help="stažené PDF (otisk se ověří proti PREVODY)")
    args = ap.parse_args(argv)
    data = preved(args.klic, args.pdf)
    cil = ADRESAR_DAT / f"{args.klic}.json"
    cil.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{cil}: {len(data['body'])} bodů")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
