"""Rozdělení stránky programového dokumentu na body.

Bod je odstavec nebo položka seznamu uvnitř kontejneru zdroje, od první kapitoly dál. Nadpisy body nejsou: nadpis
odpovídající `Zdroj.vzor_kapitoly` začíná kapitolu, každý jiný nadpis její oddíl (ať má na stránce jakoukoli úroveň).
Stránka, která oddíly nepíše nadpisy, ale odstavci celými tučně (`Zdroj.tucny_odstavec_je_oddil`), má oddíl z takového
odstavce; dva po sobě bez bodu mezi nimi se skládají („Finance › Zdravé veřejné finance“), další za bodem cestu
oddílů nahradí. Tučný odstavec, za kterým žádný bod nejde (konec kapitoly nebo programu), zůstane jako bod.
Bod nese cestu „kapitola › oddíl“ a kotvu kapitoly, tedy místo na stránce zdroje, kam vede jeho odkaz.
Odstavec, ve kterém věta neskončila (nekončí tečkou ani jinou interpunkcí konce věty), není celý bod: stránka má
větu rozdělenou do dvou odstavců a bod pokračuje dalším odstavcem téhož oddílu. Položky seznamu a odstavce celé
tučně (mezititulek psaný odstavcem) se nespojují.
Text bodu se nemění, jen se sjednotí mezery a vypustí neviditelné znaky (mezera nulové šířky, měkký rozdělovník:
slovo s nimi by fulltext nenašel). Stránka, na které kontejner neskončil (uříznutá odpověď serveru), je chyba
NeuplnaStranka, ne kratší program. Funkce jsou čisté: bez sítě a bez databáze.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from html.parser import HTMLParser

from .zdroje import Zdroj

NADPISY = {"h1", "h2", "h3", "h4", "h5", "h6"}
# značky, jejichž text je samostatný blok (bod nebo nadpis)
TEXTOVE = NADPISY | {"p", "li", "td", "th", "dd", "dt", "blockquote"}
# značky, které rozdělují text na bloky
BLOKOVE = TEXTOVE | {"div", "ul", "ol", "table", "tr", "section", "article", "main", "header"}
# značky vynechané i s obsahem
VYNECHANE = {"script", "style", "noscript", "svg", "nav", "form", "button", "select", "iframe", "footer"}
TUCNE = {"strong", "b"}
ODDELOVAC = " › "
RE_ZNAKOVA_SADA = re.compile(rb"charset=[\"']?([\w-]+)", re.I)
RE_NEVIDITELNE = re.compile("[\u200b\xad]")    # mezera nulové šířky a měkký rozdělovník (&shy;)
# konec věty na konci odstavce, i s uvozovkou nebo závorkou za ním; dvojtečka uvozuje výčet, bod s ní je celý
RE_KONEC_VETY = re.compile(r"[.!?:;…][\"“”’')\]]*$")


class NeuplnaStranka(ValueError):
    """Kontejner s programem na stránce začal, ale neskončil: stránka je uříznutá."""


@dataclass(frozen=True)
class Bod:
    poradi: int          # od 1, v pořadí na stránce
    kapitola: str        # „3. Vnitřní bezpečnost a veřejná správa › Více policistů v ulicích, méně byrokracie“
    text: str
    kotva: str | None    # id kotvy kapitoly na stránce zdroje


@dataclass(frozen=True)
class _Blok:
    nadpis: bool
    text: str
    kotva: str | None    # jen u nadpisu: jeho id, nebo id či name odkazu uvnitř něj
    tucny: bool = False  # odstavec, jehož celý text je tučně
    odstavec: bool = False    # blok je odstavec <p> (ne položka seznamu ani buňka tabulky)


class _Bloky(HTMLParser):
    """Textové bloky prvního prvku stránky, který odpovídá kontejneru, v pořadí na stránce."""

    def __init__(self, kontejner: tuple[str, str, str]):
        super().__init__(convert_charrefs=True)
        self.kontejner = kontejner
        self.hloubka = 0                  # > 0 uvnitř kontejneru (počítá i vnořené prvky se stejnou značkou)
        self.hotovo = False               # kontejner skončil, další prvek se stejnou třídou se nečte
        self.vynechane: list[str] = []    # otevřené značky z VYNECHANE
        self.otevrene: list[str] = []     # otevřené značky z TEXTOVE
        self.text: list[str] = []
        self.tucne = 0                    # otevřené značky z TUCNE v rozepsaném bloku
        self.netucny_text = False         # rozepsaný blok má i text mimo tučné značky
        self.kotva: str | None = None
        self.bloky: list[_Blok] = []

    def handle_starttag(self, tag, attrs):
        atributy = dict(attrs)
        znacka, atribut, cast = self.kontejner
        if not self.hloubka:
            if not self.hotovo and tag == znacka and cast in (atributy.get(atribut) or ""):
                self.hloubka = 1
            return
        if tag == znacka:
            self.hloubka += 1
        if self.vynechane or tag in VYNECHANE:
            if tag in VYNECHANE:
                self.vynechane.append(tag)
            return
        if tag == "br":
            self.text.append(" ")
        elif tag in TUCNE:
            self.tucne += 1
        elif tag == "a":
            if self.otevrene and self.otevrene[-1] in NADPISY and not self.kotva:
                self.kotva = atributy.get("id") or atributy.get("name")
        elif tag in BLOKOVE:
            self._uzavri()
            if tag in TEXTOVE:
                self.otevrene.append(tag)
                if tag in NADPISY:
                    self.kotva = atributy.get("id")

    def handle_endtag(self, tag):
        if not self.hloubka:
            return
        if tag == self.kontejner[0]:
            self.hloubka -= 1
            if not self.hloubka:
                self._uzavri()
                self.hotovo = True
                return
        if self.vynechane:
            if tag == self.vynechane[-1]:
                self.vynechane.pop()
            return
        if tag in TUCNE:
            self.tucne = max(0, self.tucne - 1)
        elif tag in BLOKOVE:
            self._uzavri()
            if tag in TEXTOVE and tag in self.otevrene:
                # zavře i neuzavřené značky uvnitř (stránka má např. <p><h2>…</h2> bez </p>)
                del self.otevrene[len(self.otevrene) - 1 - self.otevrene[::-1].index(tag):]

    def handle_data(self, data):
        if self.hloubka and not self.vynechane:
            self.text.append(data)
            if not self.tucne and RE_NEVIDITELNE.sub("", data).strip():
                self.netucny_text = True

    def close(self):
        super().close()
        self._uzavri()

    def _uzavri(self) -> None:
        text = " ".join(RE_NEVIDITELNE.sub("", "".join(self.text)).split())
        # tučná značka přes hranici bloku neplatí: neuzavřená by z dalších odstavců udělala oddíly
        vse_tucne, self.text, self.tucne, self.netucny_text = not self.netucny_text, [], 0, False
        if not text:
            return
        znacka = self.otevrene[-1] if self.otevrene else None
        nadpis = znacka in NADPISY
        self.bloky.append(_Blok(nadpis, text, self.kotva if nadpis else None, tucny=vse_tucne and znacka == "p",
                                odstavec=znacka == "p"))
        if nadpis:
            self.kotva = None


def dekoduj(raw: bytes) -> str:
    """Bajty stránky na text podle znakové sady z její hlavičky (výchozí UTF-8); vadné znaky běh neshodí."""
    m = RE_ZNAKOVA_SADA.search(raw[:4000])
    try:
        return raw.decode(m.group(1).decode("ascii") if m else "utf-8")
    except (LookupError, UnicodeDecodeError):
        return raw.decode("utf-8", errors="replace")


def rozdel(html: str, zdroj: Zdroj) -> list[Bod]:
    """Body programu ze stránky zdroje v pořadí na stránce; uříznutá stránka = NeuplnaStranka."""
    bloky = _Bloky(zdroj.kontejner)
    bloky.feed(html)
    bloky.close()
    if bloky.hloubka:
        raise NeuplnaStranka(f"prvek <{zdroj.kontejner[0]}> s programem na stránce neskončil")
    od, vzor_kapitoly = re.compile(zdroj.od), re.compile(zdroj.vzor_kapitoly)
    zacalo = False
    kapitola = kotva = None
    oddily: list[str] = []
    za_oddilem = False       # poslední blok byl tučný odstavec s oddílem: další takový se k němu přidá
    nedokonceny = False      # poslední bod je odstavec, ve kterém věta neskončila: další odstavec je jeho pokračování
    body: list[Bod] = []

    def oddily_bez_bodu() -> None:
        """Tučné odstavce, za kterými nepřišel žádný bod, nejsou nadpisy oddílů, ale text programu."""
        if za_oddilem:
            for text in oddily:
                body.append(Bod(len(body) + 1, kapitola or "", text, kotva))

    for b in bloky.bloky:
        if b.nadpis:
            if not zacalo and not od.search(b.text):
                continue
            zacalo = True
            oddily_bez_bodu()
            if vzor_kapitoly.search(b.text):
                kapitola, oddily, kotva = b.text, [], b.kotva
            else:
                oddily = [b.text]
            za_oddilem = nedokonceny = False
            continue
        if not zacalo:
            continue
        if zdroj.tucny_odstavec_je_oddil and b.tucny:
            oddily = oddily + [b.text] if za_oddilem else [b.text]
            za_oddilem, nedokonceny = True, False
            continue
        za_oddilem = False
        veta = b.odstavec and not b.tucny     # odstavec běžného textu: jen ten může větu začít nebo dokončit
        if nedokonceny and veta:
            posledni = body[-1]
            body[-1] = Bod(posledni.poradi, posledni.kapitola, f"{posledni.text} {b.text}", posledni.kotva)
        else:
            cesta = ODDELOVAC.join(c for c in (kapitola, *oddily) if c)
            body.append(Bod(len(body) + 1, cesta, b.text, kotva))
        nedokonceny = veta and not RE_KONEC_VETY.search(body[-1].text)
    oddily_bez_bodu()
    return body


def otisk(body: list[Bod]) -> str:
    """Otisk obsahu dokumentu (kapitoly, texty a kotvy bodů v pořadí): změna = nové rozdělení v databázi.

    Počítá se z bodů, ne ze stažené stránky: ta se mění i tím, co k programu nepatří (menu, novinky v patičce)."""
    h = hashlib.sha256()
    for b in body:
        h.update(f"{b.kapitola}\t{b.text}\t{b.kotva or ''}\n".encode("utf-8"))
    return h.hexdigest()
