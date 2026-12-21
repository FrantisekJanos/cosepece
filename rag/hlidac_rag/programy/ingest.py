"""Ingest programových dokumentů do schématu programy.

Postup `sync_programy` pro každý zdroj ze `zdroje.ZDROJE` (každý krok commituje sám):
1. zápis údajů zdroje (název, vlastník, datum, adresa) do programy.dokument
2. je-li na řadě kontrola (viz KONTROLA_PO), stažení stránky a rozdělení na body
3. první stažení body uloží; při pozdější změně bodů (jiný otisk) se body nepřepisují, zapíše se chyba ZMENA_TEXTU.
   Schválený dokument se nemá měnit, a když se změní, je původní znění cenné: nové znění se přidá ručně jako nový
   dokument (nová položka ZDROJE s vlastním klíčem a datem).

Dokument se mění zřídka, proto se stránka zdroje stahuje nejvýš jednou za KONTROLA_PO, po chybě za PO_CHYBE.
Když stažení nebo rozdělení selže (síť, 404, uříznutá stránka, jiná struktura stránky), zapíše se důvod do sloupce
chyba a body z dřívějšího stažení zůstanou.

Zdroj s datovým souborem (Zdroj.soubor: body připravené jednou z PDF, viz prevod_pdf.py, nebo z archivní kopie
stránky, viz prevod_html.py) se nestahuje. Každý běh soubor z balíku načte a porovná otisk bodů s databází: stejný
otisk nic nezapisuje, jiný body nahradí. Tady to pravidlo o nepřepisování neplatí, protože soubor nemění vlastník
dokumentu, ale commit do repozitáře, který prošel kontrolou (oprava převodu). Bod z PDF nese místo kotvy stranu
(`page=N`), bod ze stránky kotvu kapitoly; den stažení je den, kdy byl otisk předlohy ověřen, a do sloupce archiv
jde adresa její kopie ve Wayback Machine. Vadný nebo chybějící soubor je chyba zdroje a dosavadní body zůstanou.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date
from pathlib import Path

import psycopg

from hlidac_rag.programy.parser import Bod, NeuplnaStranka, dekoduj, otisk, rozdel
from hlidac_rag.programy.zdroje import ZDROJE, Zdroj
from hlidac_rag.psp.http import Fetcher

log = logging.getLogger("hlidac_rag")

KONTROLA_PO = "7 days"     # jak často se stahuje stránka dokumentu, který už body má
PO_CHYBE = "24 hours"      # další pokus po chybě nebo u dokumentu, který se ještě nepodařilo stáhnout
STRANKA_CHYBI = "stránka zdroje nenalezena"
NEUPLNA = "stránka je neúplná (článek s programem neskončil)"
ZMENA_TEXTU = ("text na stránce se změnil (jiný otisk bodů); uložené znění zůstává, nové znění přidat ručně "
               "jako nový dokument")
MAX_STRANKA = 5_000_000    # strop velikosti stažené stránky v bajtech (dnešní stránka má asi 190 kB)
ADRESAR_DAT = Path(__file__).parent / "data"    # datové soubory dokumentů připravených z PDF nebo z kopie stránky
RE_ARCHIV = re.compile(r"https://web\.archive\.org/web/\d{14}/https?://\S+")
RE_KOTVA = re.compile(r"[A-Za-z0-9_-]{1,100}")  # stejné znaky pustí do odkazu nastroje.programy

# Údaje zdroje se přepíšou jen při změně; nová adresa zruší čas kontroly, ať se stáhne hned.
ZAPIS_ZDROJE = """
INSERT INTO programy.dokument AS d (klic, nazev, vlastnik, druh, datum, url)
VALUES (%(klic)s, %(nazev)s, %(vlastnik)s, %(druh)s, %(datum)s, %(url)s)
ON CONFLICT (klic) DO UPDATE SET
  nazev = EXCLUDED.nazev, vlastnik = EXCLUDED.vlastnik, druh = EXCLUDED.druh, datum = EXCLUDED.datum,
  url = EXCLUDED.url,
  zkontrolovano_at = CASE WHEN d.url = EXCLUDED.url THEN d.zkontrolovano_at END
WHERE (d.nazev, d.vlastnik, d.druh, d.datum, d.url)
      IS DISTINCT FROM (EXCLUDED.nazev, EXCLUDED.vlastnik, EXCLUDED.druh, EXCLUDED.datum, EXCLUDED.url)
"""

NA_RADE = f"""
SELECT id, hash,
       zkontrolovano_at IS NULL
       OR zkontrolovano_at < now() - CASE WHEN chyba IS NOT NULL OR hash IS NULL THEN interval '{PO_CHYBE}'
                                          ELSE interval '{KONTROLA_PO}' END
FROM programy.dokument WHERE klic = %s
"""


def _zapis_zdroj(conn: psycopg.Connection, zdroj: Zdroj) -> tuple[int, str | None, bool]:
    """Zapíše údaje zdroje a vrátí (id dokumentu, otisk uložených bodů, je na řadě kontrola)."""
    with conn.cursor() as cur:
        cur.execute(ZAPIS_ZDROJE, {"klic": zdroj.klic, "nazev": zdroj.nazev, "vlastnik": zdroj.vlastnik,
                                   "druh": zdroj.druh, "datum": zdroj.datum, "url": zdroj.url})
        cur.execute(NA_RADE, (zdroj.klic,))
        radek = cur.fetchone()
    conn.commit()
    return radek


def _zapis_kontrolu(conn: psycopg.Connection, dokument_id: int, chyba: str | None) -> None:
    """Čas kontroly a její výsledek; body ani otisk se nemění."""
    with conn.cursor() as cur:
        cur.execute("UPDATE programy.dokument SET zkontrolovano_at = now(), chyba = %s WHERE id = %s",
                    (chyba, dokument_id))
    conn.commit()


def _uloz_body(conn: psycopg.Connection, dokument_id: int, body: list[Bod], hash_: str,
               stazeno: str | None = None, archiv: str | None = None) -> None:
    """Nahradí body dokumentu novým rozdělením; čtenář (MCP) vidí buď staré, nebo nové body, nikdy prázdno.
    `stazeno` (RRRR-MM-DD) je den stažení u bodů z datového souboru, jinak platí okamžik zápisu; `archiv` je
    adresa archivní kopie předlohy z datového souboru."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM programy.bod WHERE dokument_id = %s", (dokument_id,))
        cur.executemany(
            "INSERT INTO programy.bod (dokument_id, poradi, kapitola, text, kotva) VALUES (%s, %s, %s, %s, %s)",
            [(dokument_id, b.poradi, b.kapitola, b.text, b.kotva) for b in body])
        cur.execute("""UPDATE programy.dokument
                       SET hash = %s, zkontrolovano_at = now(), chyba = NULL, archiv = %s,
                           stazeno_at = COALESCE(%s::date::timestamp AT TIME ZONE 'Europe/Prague', now())
                       WHERE id = %s""", (hash_, archiv, stazeno, dokument_id))
    conn.commit()


def _kotva_ze_souboru(zdroj: Zdroj, bod: dict) -> str:
    """Bod z PDF má stranu (odkaz `#page=N`), bod ze stránky kotvu její kapitoly."""
    if "strana" in bod:
        return f"page={int(bod['strana'])}"
    kotva = str(bod["kotva"])
    if not RE_KOTVA.fullmatch(kotva):
        raise ValueError(f"soubor {zdroj.soubor}: kotva „{kotva[:40]}“ nemá povolený tvar")
    return kotva


def _body_ze_souboru(zdroj: Zdroj) -> tuple[list[Bod], str, str]:
    """(body, den ověření otisku předlohy, adresa její archivní kopie) z datového souboru zdroje. Předlohu popisuje
    blok `pdf`, u dokumentu z kopie stránky blok `stranka`. Soubor, který ke zdroji nepatří, je ValueError."""
    data = json.loads((ADRESAR_DAT / zdroj.soubor).read_text(encoding="utf-8"))
    if data["klic"] != zdroj.klic:
        raise ValueError(f"soubor {zdroj.soubor} patří dokumentu {data['klic']}")
    blok = next((b for b in ("pdf", "stranka") if b in data), None)
    if blok is None:
        raise ValueError(f"soubor {zdroj.soubor} nemá blok pdf ani stranka (údaje o předloze)")
    predloha = data[blok]
    if predloha["url"] != zdroj.url:
        raise ValueError(f"soubor {zdroj.soubor} je z jiné adresy, než má zdroj")
    archiv = str(predloha["archiv"])
    if not RE_ARCHIV.fullmatch(archiv):
        raise ValueError(f"soubor {zdroj.soubor}: archiv není adresa kopie ve Wayback Machine")
    body = [Bod(poradi, str(b["kapitola"]), str(b["text"]), _kotva_ze_souboru(zdroj, b))
            for poradi, b in enumerate(data["body"], start=1)]
    if len(body) < zdroj.min_bodu or not all(b.text.strip() for b in body):
        raise ValueError(f"soubor {zdroj.soubor} má {len(body)} bodů (čekám aspoň {zdroj.min_bodu}, žádný prázdný)")
    try:
        overeno = date.fromisoformat(str(predloha["overeno"])).isoformat()
    except ValueError:
        raise ValueError(f"soubor {zdroj.soubor}: {blok}.overeno není datum RRRR-MM-DD") from None
    return body, overeno, archiv


def _nacti_soubor(conn: psycopg.Connection, zdroj: Zdroj, dokument_id: int, hash_: str | None, st: dict) -> None:
    """Body z datového souboru: zapisuje jen při jiném otisku, než má databáze (první načtení, opravený soubor)."""
    body, overeno, archiv = _body_ze_souboru(zdroj)
    novy = otisk(body)
    if novy == hash_:
        # beze změny bodů: jen zruší chybu z dřívějšího vadného souboru a doplní nebo opraví adresu archivní kopie
        with conn.cursor() as cur:
            cur.execute("""UPDATE programy.dokument SET chyba = NULL, archiv = %s
                           WHERE id = %s AND (chyba IS NOT NULL OR archiv IS DISTINCT FROM %s)""",
                        (archiv, dokument_id, archiv))
        conn.commit()
        return
    _uloz_body(conn, dokument_id, body, novy, stazeno=overeno, archiv=archiv)
    log.info("program %s: %d bodů z datového souboru %s", zdroj.klic, len(body), zdroj.soubor)
    st["zmeneno"] += 1


def _stahni(conn: psycopg.Connection, fetcher: Fetcher, zdroj: Zdroj, dokument_id: int, hash_: str | None,
            st: dict) -> None:
    raw = fetcher.get(zdroj.url)
    if raw is not None and len(raw) > MAX_STRANKA:
        log.warning("program %s: stránka má %d bajtů, strop je %d", zdroj.klic, len(raw), MAX_STRANKA)
        _zapis_kontrolu(conn, dokument_id, f"stránka je větší než {MAX_STRANKA} bajtů")
        st["chyby"] += 1
        return
    if raw is None:
        _zapis_kontrolu(conn, dokument_id, STRANKA_CHYBI)
        st["chyby"] += 1
        return
    try:
        body = rozdel(dekoduj(raw), zdroj)
    except NeuplnaStranka as e:
        # uříznutá odpověď může mít bodů dost, a přesto část programu chybí
        log.warning("program %s: %s", zdroj.klic, e)
        _zapis_kontrolu(conn, dokument_id, NEUPLNA)
        st["chyby"] += 1
        return
    if len(body) < zdroj.min_bodu:
        # jiná stránka pod stejnou adresou (údržba, nový web): dosavadní body jsou cennější než trosky
        log.warning("program %s: stránka změnila strukturu (%d bodů, čekám aspoň %d)", zdroj.klic, len(body),
                    zdroj.min_bodu)
        _zapis_kontrolu(conn, dokument_id, f"stránka změnila strukturu: {len(body)} bodů, čekám aspoň "
                                           f"{zdroj.min_bodu}")
        st["chyby"] += 1
        return
    novy = otisk(body)
    if novy == hash_:
        _zapis_kontrolu(conn, dokument_id, None)
        return
    if hash_ is not None:
        # schválený dokument se změnil: původní znění nepřepisovat, nové přidá člověk jako další dokument
        log.warning("program %s: %s", zdroj.klic, ZMENA_TEXTU)
        _zapis_kontrolu(conn, dokument_id, ZMENA_TEXTU)
        st["chyby"] += 1
        return
    _uloz_body(conn, dokument_id, body, novy)
    log.info("program %s: první stažení, %d bodů", zdroj.klic, len(body))
    st["zmeneno"] += 1


def sync_programy(conn: psycopg.Connection, fetcher: Fetcher, zdroje: tuple[Zdroj, ...] = ZDROJE) -> dict:
    """Stáhne a rozdělí programové dokumenty, které jsou na řadě, a načte dokumenty z datových souborů. Vrací počty
    {zkontrolovano, zmeneno, chyby}: zkontrolovano = pokusů o stažení, zmeneno = dokumentů stažených poprvé nebo
    načtených z nového či opraveného datového souboru, chyby = zdrojů s chybou (včetně změny textu už uloženého
    dokumentu, viz ZMENA_TEXTU).

    Chyba jednoho zdroje (síť, 404, uříznutá stránka, jiná struktura stránky, výjimka při dělení, vadný datový soubor)
    se zapíše do jeho sloupce chyba a běh pokračuje dalším zdrojem; dosavadní body zůstanou.
    """
    st = {"zkontrolovano": 0, "zmeneno": 0, "chyby": 0}
    for zdroj in zdroje:
        try:
            dokument_id, hash_, na_rade = _zapis_zdroj(conn, zdroj)
        except Exception:
            conn.rollback()
            log.exception("program %s: údaje zdroje se nepodařilo zapsat", zdroj.klic)
            st["chyby"] += 1
            continue
        if zdroj.soubor:
            try:
                _nacti_soubor(conn, zdroj, dokument_id, hash_, st)
            except Exception as e:
                conn.rollback()
                log.exception("program %s: datový soubor se nepodařilo načíst", zdroj.klic)
                _zapis_kontrolu(conn, dokument_id, f"datový soubor: {type(e).__name__}: {str(e)[:150]}")
                st["chyby"] += 1
            continue
        if not na_rade:
            continue
        st["zkontrolovano"] += 1
        try:
            _stahni(conn, fetcher, zdroj, dokument_id, hash_, st)
        except OSError as e:
            conn.rollback()
            log.warning("program %s: síťová chyba %s", zdroj.klic, e)
            _zapis_kontrolu(conn, dokument_id, f"síť: {type(e).__name__}: {str(e)[:150]}")
            st["chyby"] += 1
        except Exception as e:
            conn.rollback()
            log.exception("program %s se nepodařilo zpracovat", zdroj.klic)
            _zapis_kontrolu(conn, dokument_id, f"chyba zpracování: {type(e).__name__}: {str(e)[:150]}")
            st["chyby"] += 1
    return st
