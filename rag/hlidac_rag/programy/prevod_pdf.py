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
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from hlidac_rag.programy.parser import ODDELOVAC
from hlidac_rag.programy.zdroje import ZDROJE

ADRESAR_DAT = Path(__file__).parent / "data"
ODRAZKY = {"\uf0b7", "●", "•"}    # U+F0B7: odrážka písma Symbol, jak ji vydá poppler
STEJNY_RADEK = 7                  # části textu s horním okrajem do tolika bodů od sebe jsou jeden řádek
RE_PISMO = re.compile(r'<fontspec id="(\d+)" size="(\d+)" family="([^"]*)"')
RE_STRANA = re.compile(r'<page number="(\d+)"[^>]*>')
RE_TEXT = re.compile(r'<text top="(\d+)" left="(\d+)" width="(\d+)" height="\d+" font="(\d+)">(.*?)</text>', re.S)
RE_ZNACKA = re.compile(r"<[^>]+>")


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


def _poppler(cesta: Path) -> tuple[str, str]:
    """(výstup `pdftohtml -xml`, verze poppleru)."""
    try:
        xml = subprocess.run(["pdftohtml", "-xml", "-i", "-q", "-stdout", str(cesta)], check=True,
                             capture_output=True, timeout=120).stdout.decode("utf-8")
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
    xml, verze = _poppler(Path(cesta))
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
