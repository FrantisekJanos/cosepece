"""Jednorázový převod volebního programu z uložené kopie webové stránky na datový soubor (programy/data/<klíč>.json).

Pro program, který strana vydala jen jako stránku svého webu (STAN 2025). Platí znění z archivní kopie pořízené
před volbami, ne dnešní stránka: server stránku nestahuje, body z kopie připraví člověk tímto skriptem jednou
a ingest datový soubor jen načte (stejně jako u PDF, viz prevod_pdf). Výsledek jde zopakovat a zkontrolovat:

    1. stáhnout archivní kopii beze změn, které do stránky jinak doplňuje archiv, tedy z adresy v PREVODY
       s `id_` za časem kopie: https://web.archive.org/web/<čas>id_/<adresa stránky>
    2. python -m hlidac_rag.programy.prevod_html stan-2025 cesta/k/souboru.html

Skript ověří SHA-256 souboru, rozdělí stránku na body a přepíše datový soubor. Čte jen standardní knihovnou.

Pravidla dělení (stavba stránky starostove.cz/dobry-program-detailne):
- čte se od prvního prvku s id `kapitola-N` po prvek s id `paticka`; id kapitoly je kotva bodů (odkaz `#kapitola-N`)
- `h2` je kapitola, `span.accordion__title-label` (název rozbalovacího bloku `div.accordion`) je oddíl a platí
  do konce svého bloku
- bod je položka seznamu `li` nebo odstavec `p` mimo seznam; prázdné se vynechají
- odstavec mimo seznam končící dvojtečkou („Cíle:“, „Řešení:“) není bod, ale návěští: jeho text bez dvojtečky se
  přidá do cesty dalších bodů („Ekonomika a daně › Znovuoživení ekonomiky › Cíle“) a platí do dalšího návěští
- odstavec mimo seznam, který je celý tučně, je podnadpis: přidá se do cesty za návěští a platí do dalšího
  podnadpisu nebo návěští; návěští i podnadpis končí s oddílem
- položka s více odstavci je jeden bod, odstavce se spojí mezerou
- položka seznamu vnořeného v jiné položce je samostatný bod se stejnou cestou, stejně jako text nadřazené položky
- text se nemění, jen se sjednotí mezery
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from hlidac_rag.programy.parser import ODDELOVAC
from hlidac_rag.programy.zdroje import ZDROJE

ADRESAR_DAT = Path(__file__).parent / "data"
RE_KAPITOLA_ID = re.compile(r"kapitola-\d+")
ID_KONCE = "paticka"
TRIDA_BLOKU = "accordion"
TRIDA_ODDILU = "accordion__title-label"
BEZ_TEXTU = {"script", "style", "noscript", "svg", "template"}


@dataclass(frozen=True)
class PrevodStranky:
    archiv: str          # kopie stránky ve Wayback Machine pořízená před koncem voleb
    sha256: str          # otisk kopie stažené beze změn archivu (adresa s `id_`)
    bajtu: int
    overeno: str         # RRRR-MM-DD: kdy byl otisk archivní kopie ověřen


PREVODY: dict[str, PrevodStranky] = {
    # Poslední kopie před volbami 3. a 4. 10. 2025. Kopie ze 6. 10. 2025 i stránka stažená 20. 12. 2026 dávají
    # stejné body (jiný je jen kód stránky kolem programu, proto se otisky stránek liší).
    "stan-2025": PrevodStranky(
        archiv="https://web.archive.org/web/20250929140343/https://www.starostove.cz/dobry-program-detailne",
        sha256="65b8ad729c0c0e3c5ce101b6a5dd1c4fdcb4c317da3c83d4615270367e59599c",
        bajtu=391032,
        overeno="2026-12-20",
    ),
}


@dataclass(frozen=True)
class BodStranky:
    kapitola: str
    text: str
    kotva: str


class _Stranka(HTMLParser):
    """Projde stránku a skládá body podle pravidel z popisu modulu."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.body: list[BodStranky] = []
        self.cte = False               # mezi první kapitolou a patičkou
        self.konec = False
        self.kotva = ""
        self.kapitola = ""
        self.oddil = ""
        self.navesti = ""
        self.podnadpis = ""
        self.blok: str | None = None   # značka prvku, jehož text se sbírá (h2, span oddílu, p, li)
        self.text: list[str] = []
        self.cely_tucne = True         # všechen text sbíraného prvku je zatím v <strong> nebo <b>
        self.tucne = 0
        self.polozky = 0               # hloubka zanoření li
        self.divy = 0                  # hloubka zanoření div
        self.div_oddilu: int | None = None   # hloubka, ve které je otevřený blok oddílu
        self.bez_textu = 0

    def _zacni(self, tag: str) -> None:
        self.blok, self.text, self.cely_tucne = tag, [], True

    def _ukonci(self) -> None:
        if self.blok is None:
            return
        tag, text = self.blok, " ".join("".join(self.text).split())
        self.blok, self.text = None, []
        if tag == "h2":
            self.kapitola, self.oddil, self.navesti, self.podnadpis = text, "", "", ""
        elif tag == "span":
            self.oddil, self.navesti, self.podnadpis = text, "", ""
        elif not text:
            return
        elif tag == "p" and text.endswith(":"):
            self.navesti, self.podnadpis = text[:-1].rstrip(), ""
        elif tag == "p" and self.cely_tucne:
            self.podnadpis = text
        else:
            cesta = [c for c in (self.kapitola, self.oddil, self.navesti, self.podnadpis) if c]
            self.body.append(BodStranky(ODDELOVAC.join(cesta), text, self.kotva))

    def handle_starttag(self, tag, attrs):
        atributy = dict(attrs)
        id_prvku = atributy.get("id") or ""
        if id_prvku == ID_KONCE:
            self._ukonci()
            self.cte, self.konec = False, True
        elif RE_KAPITOLA_ID.fullmatch(id_prvku) and not self.konec:
            self.cte, self.kotva = True, id_prvku
        if tag in BEZ_TEXTU:
            self.bez_textu += 1
        if not self.cte:
            return
        tridy = (atributy.get("class") or "").split()
        if tag == "div":
            self.divy += 1
            if TRIDA_BLOKU in tridy:
                self.div_oddilu = self.divy
        elif tag in ("strong", "b"):
            self.tucne += 1
        elif tag == "br" or (tag == "p" and self.polozky):
            self.text.append(" ")      # zalomení řádku a hranice odstavců uvnitř položky
        elif tag == "h2" or (tag == "span" and TRIDA_ODDILU in tridy):
            self._ukonci()
            self._zacni(tag)
        elif tag in ("ul", "ol"):
            self._ukonci()             # text položky před seznamem, který je v ní vnořený
        elif tag == "li":
            self._ukonci()
            self.polozky += 1
            self._zacni("li")
        elif tag == "p" and not self.polozky:
            self._ukonci()
            self._zacni("p")

    def handle_endtag(self, tag):
        if tag in BEZ_TEXTU:
            self.bez_textu = max(0, self.bez_textu - 1)
        if not self.cte:
            return
        if tag == "div":
            if self.divy == self.div_oddilu:
                self._ukonci()
                self.oddil, self.navesti, self.podnadpis, self.div_oddilu = "", "", "", None
            self.divy -= 1
        elif tag in ("strong", "b"):
            self.tucne = max(0, self.tucne - 1)
        elif tag in ("ul", "ol"):
            self._ukonci()
            if self.polozky:
                self._zacni("li")      # text nadřazené položky za vnořeným seznamem
        elif tag == "li":
            self._ukonci()
            self.polozky = max(0, self.polozky - 1)
        elif tag == self.blok and tag in ("h2", "p", "span"):
            self._ukonci()

    def handle_data(self, data):
        if self.cte and self.blok is not None and not self.bez_textu:
            self.text.append(data.replace("\xa0", " "))
            if data.strip() and not self.tucne:
                self.cely_tucne = False


def body_ze_stranky(html: str) -> list[BodStranky]:
    """Body programu z HTML stránky podle pravidel z popisu modulu; stránka bez bodů je chyba."""
    stranka = _Stranka()
    stranka.feed(html)
    stranka.close()
    stranka._ukonci()
    if not stranka.body:
        raise ValueError("ve stránce není podle pravidel žádný bod (jiná stavba stránky?)")
    return stranka.body


def preved(klic: str, cesta: Path) -> dict:
    """Obsah datového souboru dokumentu `klic` z uložené stránky v `cesta`; soubor s jiným otiskem odmítne."""
    p = PREVODY[klic]
    zdroj = next(z for z in ZDROJE if z.klic == klic)
    raw = Path(cesta).read_bytes()
    sha256 = hashlib.sha256(raw).hexdigest()
    if sha256 != p.sha256:
        raise ValueError(f"soubor má SHA-256 {sha256}, dokument {klic} má mít {p.sha256}")
    body = body_ze_stranky(raw.decode("utf-8"))
    return {
        "klic": klic,
        "stranka": {"url": zdroj.url, "archiv": p.archiv, "sha256": p.sha256, "bajtu": len(raw),
                    "overeno": p.overeno},
        "prevod": f"python -m hlidac_rag.programy.prevod_html {klic} <soubor.html>",
        "body": [{"kapitola": b.kapitola, "text": b.text, "kotva": b.kotva} for b in body],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Převod volebního programu z uložené stránky na datový soubor s body.")
    ap.add_argument("klic", choices=sorted(PREVODY), help="klíč dokumentu ze zdroje.ZDROJE")
    ap.add_argument("html", type=Path, help="stažená archivní kopie stránky (otisk se ověří proti PREVODY)")
    args = ap.parse_args(argv)
    data = preved(args.klic, args.html)
    cil = ADRESAR_DAT / f"{args.klic}.json"
    cil.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{cil}: {len(data['body'])} bodů")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
