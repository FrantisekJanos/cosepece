"""Otisky odstavců textů tisků a PN: podklad nástroje shody_textu (doslova stejný text v jiném dokumentu).

Odstavec je neprázdný řádek textu dokumentu (odstavec Wordu po převodu). „Doslova stejný“ znamená stejný po
`normalizuj`: bílé znaky se sjednotí na jednu mezeru, neviditelné znaky se vypustí a vlastní číslo bodu na začátku
odstavce („12. V § 5 …“; čísluje ho Word podle pořadí v dokumentu) se neporovnává. Nic dalšího se neupravuje:
velikost písmen, interpunkce, uvozovky, písmena a čísla odstavců („a)“, „(1)“) jsou součást znění.

Váha odstavce říká, kolik znaků se počítá do prahu shody. Nulu mají odstavce, které se opakují z povahy věci
a o převzetí textu nic neříkají: krátké (pod MIN_ODSTAVEC znaků: nadpisy, „Účinnost“, „zrušuje se“) a skoro bez
písmen (oddělovací čáry), úvodní věta novely („Zákon č. …, ve znění zákona č. …, se mění takto:“) a záhlaví
pozměňovacího návrhu (hlavička Sněmovny, jména předkladatelů a název tisku, ke kterému PN patří).
Odstavec s nulovou váhou shodu sám nezaloží, ale souvislou shodnou pasáž prodlužuje.

Po změně pravidel zvyš VERZE: další běh ingestu otisky všech dokumentů přepočítá (bez sítě, tabulky texty.cel
a texty.dokument se nemění, embeddingy se nepřepočítávají).
"""
from __future__ import annotations

import hashlib
import logging
import re
from bisect import bisect_right
from dataclasses import dataclass
from difflib import SequenceMatcher

import psycopg

log = logging.getLogger("hlidac_rag")

VERZE = 1
MIN_ODSTAVEC = 40       # kratší odstavec má váhu 0
MIN_PISMEN = 20         # stejně tak odstavec s méně písmeny (oddělovací čára, řádek čísel)
ZAHLAVI_ODSTAVCU = 30   # název tisku se hledá jen v tolika prvních odstavcích PN
MIN_SLOV_NAZVU = 5      # tolik slov musí mít odstavec záhlaví společných s názvem tisku
PODIL_NAZVU = 0.6       # a musí tvořit aspoň tento podíl jeho slov

_NEVIDITELNE = re.compile("[\u00ad\u200b\u200c\u200d\u2060\ufeff]")
_BILE = re.compile(r"\s+")
_CISLO_BODU = re.compile(r"^\d{1,3}\.\s+(?=\S)")
_UVODNI_VETA = re.compile(r"\bve znění\b.*\btakto:$")
_SLOVO = re.compile(r"\w+")


@dataclass(frozen=True)
class Odstavec:
    poradi: int       # pořadí odstavce v dokumentu
    cel_poradi: int   # celek, ve kterém odstavec začíná
    od_znaku: int     # posun začátku odstavce v textu celku
    znaku: int        # délka normalizovaného znění
    vaha: int
    otisk: int


def normalizuj(radek: str) -> str:
    """Znění odstavce, jak se porovnává: sjednocené bílé znaky, bez neviditelných znaků a bez vlastního čísla bodu."""
    s = _BILE.sub(" ", _NEVIDITELNE.sub("", radek)).strip()
    return _CISLO_BODU.sub("", s)


def otisk(zneni: str) -> int:
    """Prvních 8 bajtů sha256 jako číslo pro sloupec bigint (se znaménkem)."""
    return int.from_bytes(hashlib.sha256(zneni.encode("utf-8")).digest()[:8], "big", signed=True)


def je_uvodni_veta(zneni: str) -> bool:
    """Úvodní věta novely s výčtem dosavadních novel: je stejná v každém návrhu, který mění týž zákon."""
    return bool(_UVODNI_VETA.search(zneni))


def slova_nazvu(nazev: str | None) -> list[str]:
    return [s.lower() for s in _SLOVO.findall(nazev or "")]


def je_nazev(zneni: str, nazev: list[str]) -> bool:
    """Odstavec záhlaví PN opakuje název tisku („k vládnímu návrhu zákona, kterým se mění …“, i zalomený do více
    odstavců nebo s drobnou odchylkou): slova, která má s názvem společná v souvislých řadách aspoň po třech,
    je jich aspoň MIN_SLOV_NAZVU a tvoří aspoň PODIL_NAZVU odstavce."""
    slova = [s.lower() for s in _SLOVO.findall(zneni)]
    if not nazev or len(slova) < MIN_SLOV_NAZVU:
        return False
    bloky = SequenceMatcher(None, slova, nazev, autojunk=False).get_matching_blocks()
    spolecne = sum(b.size for b in bloky if b.size >= 3)
    return spolecne >= MIN_SLOV_NAZVU and spolecne >= PODIL_NAZVU * len(slova)


def odstavce(text: str, cely: list[tuple[int, int]], *, druh: str, nazev: str | None) -> list[Odstavec]:
    """Odstavce dokumentu s otiskem, vahou a místem v celku. `cely` = (od_znaku, poradi) celků podle pořadí,
    `nazev` = úplný název tisku, ke kterému dokument patří (u PN se podle něj pozná záhlaví).

    Záhlaví PN (hlavička Sněmovny, jména předkladatelů, název tisku) = všechno až po poslední odstavec s názvem
    tisku mezi prvními ZAHLAVI_ODSTAVCU odstavci; má váhu 0. PN bez rozpoznaného názvu záhlaví nemá."""
    if not cely:
        return []
    zacatky = [od for od, _ in cely]
    radky: list[tuple[int, str]] = []       # (pozice začátku v textu, znění)
    pozice = 0
    for radek in text.split("\n"):
        zneni = normalizuj(radek)
        if zneni:
            radky.append((pozice + len(radek) - len(radek.lstrip()), zneni))
        pozice += len(radek) + 1
    zahlavi = 0
    slova = slova_nazvu(nazev) if druh == "pn" else []
    if slova:
        for n, (_, zneni) in enumerate(radky[:ZAHLAVI_ODSTAVCU]):
            if je_nazev(zneni, slova):
                zahlavi = n + 1
    out: list[Odstavec] = []
    for n, (od, zneni) in enumerate(radky):
        i = max(bisect_right(zacatky, od) - 1, 0)
        vaha = len(zneni)
        if (n < zahlavi or vaha < MIN_ODSTAVEC or sum(z.isalpha() for z in zneni) < MIN_PISMEN
                or je_uvodni_veta(zneni)):
            vaha = 0
        out.append(Odstavec(n, cely[i][1], max(od - zacatky[i], 0), len(zneni), vaha, otisk(zneni)))
    return out


def sync_otisky(conn: psycopg.Connection) -> dict:
    """Spočítá otisky dokumentů, které byly nově rozděleny na celky nebo mají otisky starší verze pravidel.

    Každý dokument commituje zvlášť; chyba u jednoho se započítá a pokračuje se dalším. Vrací {dokumentu, odstavcu,
    chyby}. Nic nestahuje a nemění celky ani dokumenty."""
    with conn.cursor() as cur:
        cur.execute("""SELECT d.id FROM texty.dokument d LEFT JOIN texty.otisk_stav s ON s.dokument_id = d.id
                       WHERE d.text IS NOT NULL AND d.rozdeleno_at IS NOT NULL
                         AND (s.dokument_id IS NULL OR s.rozdeleno_at <> d.rozdeleno_at OR s.verze <> %s)
                       ORDER BY d.id""", (VERZE,))
        fronta = [r[0] for r in cur.fetchall()]
        nazvy: dict[int, str] = {}
        if fronta:
            cur.execute("SELECT ct, max(uplny_nazev) FROM tisky GROUP BY ct")
            nazvy = {ct: nazev for ct, nazev in cur.fetchall() if nazev}
    conn.commit()
    st = {"dokumentu": 0, "odstavcu": 0, "chyby": 0}
    for dokument_id in fronta:
        try:
            n = _otiskni(conn, dokument_id, nazvy)
        except Exception:
            # jeden dokument nesmí zablokovat ostatní; zkusí se znovu při dalším běhu
            conn.rollback()
            log.exception("otisky dokumentu %s se nepodařilo spočítat", dokument_id)
            st["chyby"] += 1
            continue
        if n is not None:
            st["dokumentu"] += 1
            st["odstavcu"] += n
    return st


def _otiskni(conn: psycopg.Connection, dokument_id: int, nazvy: dict[int, str]) -> int | None:
    """Přepíše otisky jednoho dokumentu a zapíše, ke kterému rozdělení patří; vrací počet odstavců (None, když
    dokument mezitím zmizel nebo přišel o text)."""
    with conn.cursor() as cur:
        cur.execute("SELECT druh, ct, text, rozdeleno_at FROM texty.dokument WHERE id = %s", (dokument_id,))
        radek = cur.fetchone()
        if not radek or radek[2] is None or radek[3] is None:
            conn.commit()
            return None
        druh, ct, text, rozdeleno_at = radek
        cur.execute("SELECT od_znaku, poradi FROM texty.cel WHERE dokument_id = %s ORDER BY poradi", (dokument_id,))
        ods = odstavce(text, cur.fetchall(), druh=druh, nazev=nazvy.get(ct))
        cur.execute("DELETE FROM texty.otisk WHERE dokument_id = %s", (dokument_id,))
        with cur.copy("COPY texty.otisk (dokument_id, poradi, cel_poradi, od_znaku, znaku, vaha, otisk) "
                      "FROM STDIN") as copy:
            for x in ods:
                copy.write_row((dokument_id, x.poradi, x.cel_poradi, x.od_znaku, x.znaku, x.vaha, x.otisk))
        cur.execute("""INSERT INTO texty.otisk_stav (dokument_id, rozdeleno_at, verze, odstavcu)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (dokument_id) DO UPDATE SET rozdeleno_at = EXCLUDED.rozdeleno_at,
                         verze = EXCLUDED.verze, odstavcu = EXCLUDED.odstavcu""",
                    (dokument_id, rozdeleno_at, VERZE, len(ods)))
    conn.commit()
    return len(ods)
