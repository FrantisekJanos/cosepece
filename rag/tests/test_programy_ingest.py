"""Testy ingestu programových dokumentů (schéma programy) nad PostgreSQL. Bez DATABASE_URL se přeskočí.

Síť nahrazuje FakeFetcher s uloženými kopiemi stránek vlády (tests/fixtures/programy/). Schéma programy
patří jen tomuto ingestu a test ho vyprázdní.
"""
import json
import os
import urllib.error
from dataclasses import replace
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.pg,
    pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="bez DATABASE_URL (PostgreSQL)"),
]

from hlidac_rag.programy.zdroje import ZDROJE

STRANKA = (Path(__file__).parent / "fixtures" / "programy" / "vlada-2026.html").read_bytes()
URL = "https://vlada.gov.cz/cz/vlada/programove-prohlaseni/programove-prohlaseni-vlady-224629/"
# dosavadní testy zkouší stahování na jednom dokumentu; ostatní zdroje mají vlastní testy na konci souboru
JEN_2026 = tuple(z for z in ZDROJE if z.klic == "vlada-2026")
VLADA_2022 = next(z for z in ZDROJE if z.klic == "vlada-2022")
UPRAVENE = next(z for z in ZDROJE if z.klic == "vlada-2022-upravene")
STRANKA_UPRAVENE = (Path(__file__).parent / "fixtures" / "programy" / "vlada-2022-upravene.html").read_bytes()
ZMENENA = STRANKA.replace("zastropován na 65 letech".encode(), "zastropován na 67 letech".encode())


class FakeFetcher:
    """Vrací bajty podle adresy (None = 404), výjimku vyhodí; pamatuje si volané adresy."""

    def __init__(self, odpovedi: dict | None = None):
        self.odpovedi = odpovedi if odpovedi is not None else {URL: STRANKA}
        self.urls: list[str] = []
        self.requests = 0

    def get(self, url: str) -> bytes | None:
        self.urls.append(url)
        self.requests += 1
        odpoved = self.odpovedi.get(url)
        if isinstance(odpoved, Exception):
            raise odpoved
        return odpoved


@pytest.fixture
def conn():
    from hlidac_rag import db

    c = db.connect()
    # pojistka: test maže tabulky programy, smí běžet jen nad testovací databází
    jmeno = c.execute("SELECT current_database()").fetchone()[0]
    if not jmeno.endswith("_test"):
        c.close()
        pytest.skip(f"databáze {jmeno} nekončí na _test")
    db.migrate(c)
    c.execute("TRUNCATE programy.dokument CASCADE")
    c.commit()
    yield c
    c.rollback()
    c.execute("TRUNCATE programy.dokument CASCADE")
    c.commit()
    c.close()


def sql(conn, q: str, params=()):
    with conn.cursor() as cur:
        cur.execute(q, params)
        rows = cur.fetchall() if cur.description else None
    conn.commit()
    return rows


def po_lhute(conn, dni: int = 8) -> None:
    """Posune čas poslední kontroly do minulosti, jako by od ní uběhlo `dni` dní."""
    sql(conn, "UPDATE programy.dokument SET zkontrolovano_at = zkontrolovano_at - make_interval(days => %s)", (dni,))


def stav(conn, klic: str = "vlada-2026"):
    """(počet bodů, hash, stazeno_at, zkontrolovano_at, chyba) dokumentu."""
    return sql(conn, """SELECT (SELECT count(*) FROM programy.bod b WHERE b.dokument_id = d.id), d.hash,
                               d.stazeno_at, d.zkontrolovano_at, d.chyba
                        FROM programy.dokument d WHERE d.klic = %s""", (klic,))[0]


def test_migrace_je_idempotentni(conn):
    from hlidac_rag import db

    db.migrate(conn)
    db.migrate(conn)
    assert "schema_programy.sql" in db.schema_files()
    tabulky = sql(conn, "SELECT to_regclass('programy.dokument') IS NOT NULL, to_regclass('programy.bod') IS NOT NULL")
    assert tabulky == [(True, True)]


def test_prvni_beh_stahne_a_rozdeli(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    st = sync_programy(conn, f, zdroje=JEN_2026)
    assert st == {"zkontrolovano": 1, "zmeneno": 1, "chyby": 0}
    assert f.urls == [URL]
    d = sql(conn, "SELECT klic, nazev, vlastnik, druh, datum::text, url, chyba FROM programy.dokument")
    assert d == [("vlada-2026", "Programové prohlášení vlády Andreje Babiše",
                  "vláda Andreje Babiše", "vlada", "2026-01-05", URL, None)]
    bodu, hash_, stazeno, zkontrolovano, chyba = stav(conn)
    assert bodu == 403 and len(hash_) == 64 and stazeno is not None and zkontrolovano is not None and chyba is None
    prvni = sql(conn, "SELECT poradi, kapitola, kotva, left(text, 22) FROM programy.bod ORDER BY poradi LIMIT 1")
    assert prvni == [(1, "1. Preambule a zásadní priority vlády", "preambule_a_priority", "Česká republika stojí ")]
    assert sql(conn, "SELECT min(poradi), max(poradi), count(DISTINCT poradi) FROM programy.bod") == [(1, 403, 403)]


def test_druhy_beh_hned_nic_nestahuje(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f, zdroje=JEN_2026)
    pred = stav(conn)
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 0, "zmeneno": 0, "chyby": 0}
    assert f.requests == 1
    assert stav(conn) == pred


def test_po_lhute_beze_zmeny_body_neprepisuje(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f, zdroje=JEN_2026)
    po_lhute(conn)
    ids = sql(conn, "SELECT id FROM programy.bod ORDER BY poradi")
    _, hash_, stazeno, zkontrolovano, _ = stav(conn)
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 0}
    assert f.requests == 2
    assert sql(conn, "SELECT id FROM programy.bod ORDER BY poradi") == ids
    po = stav(conn)
    assert po[1] == hash_ and po[2] == stazeno and po[3] > zkontrolovano


def test_kontrola_po_sesti_dnech_jeste_nestahuje(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f, zdroje=JEN_2026)
    po_lhute(conn, 6)
    assert sync_programy(conn, f, zdroje=JEN_2026)["zkontrolovano"] == 0
    assert f.requests == 1


def test_zmena_textu_body_neprepise_a_zapise_chybu(conn):
    """Schválený dokument se nemá měnit: při jiném otisku zůstane uložené znění a změnu ohlásí sloupec chyba."""
    from hlidac_rag.programy.ingest import ZMENA_TEXTU, sync_programy

    f = FakeFetcher()
    sync_programy(conn, f, zdroje=JEN_2026)
    po_lhute(conn)
    sql(conn, "UPDATE programy.dokument SET stazeno_at = stazeno_at - interval '8 days'")
    _, hash_, stazeno, _, _ = stav(conn)
    f.odpovedi[URL] = ZMENENA
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 1}
    bodu, novy_hash, nove_stazeno, _, chyba = stav(conn)
    assert bodu == 403 and novy_hash == hash_ and nove_stazeno == stazeno and chyba == ZMENA_TEXTU
    assert sql(conn, "SELECT count(*) FROM programy.bod WHERE text LIKE '%%zastropován na 67 letech%%'") == [(0,)]
    assert sql(conn, "SELECT count(*) FROM programy.bod WHERE text LIKE '%%zastropován na 65 letech%%'") == [(1,)]


def test_dokument_s_jinym_otiskem_se_po_vynulovani_otisku_rozdeli_znovu(conn):
    """Změna rozdělení (jiný otisk téže stránky) se k uloženému dokumentu sama nedostane, ohlásí se jako změna textu.
    Nové rozdělení pustí člověk: vynuluje otisk a čas kontroly a další běh body uloží jako při prvním stažení."""
    from hlidac_rag.programy.ingest import ZMENA_TEXTU, sync_programy

    f = FakeFetcher()
    sync_programy(conn, f, zdroje=JEN_2026)
    # stav před změnou rozdělení: jiný otisk a jeden bod rozdělený na dva
    sql(conn, "UPDATE programy.dokument SET hash = 'otisk-stareho-rozdeleni'")
    sql(conn, """INSERT INTO programy.bod (dokument_id, poradi, kapitola, text, kotva)
                 SELECT dokument_id, 404, kapitola, 'zbytek věty ze starého rozdělení.', kotva
                 FROM programy.bod WHERE poradi = 403""")
    po_lhute(conn)
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 1}
    assert stav(conn)[0] == 404 and stav(conn)[4] == ZMENA_TEXTU
    sql(conn, "UPDATE programy.dokument SET hash = NULL, zkontrolovano_at = NULL WHERE klic = 'vlada-2026'")
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 1, "zmeneno": 1, "chyby": 0}
    bodu, hash_, _, _, chyba = stav(conn)
    assert bodu == 403 and len(hash_) == 64 and chyba is None
    assert sql(conn, "SELECT count(*) FROM programy.bod WHERE text LIKE 'zbytek věty%%'") == [(0,)]


def test_prilis_velka_stranka_je_chyba(conn):
    from hlidac_rag.programy import ingest

    f = FakeFetcher({URL: STRANKA + b" " * ingest.MAX_STRANKA})
    assert ingest.sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 1}
    bodu, hash_, _, _, chyba = stav(conn)
    assert bodu == 0 and hash_ is None and "větší" in chyba


def test_zmena_jen_mimo_program_neni_zmena(conn):
    """Stránka se mění i tím, co k programu nepatří (menu, novinky): otisk se počítá z bodů, ne ze stránky."""
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f, zdroje=JEN_2026)
    po_lhute(conn)
    f.odpovedi[URL] = STRANKA.replace("Připojené dokumenty".encode(), "Přílohy článku".encode())
    assert f.odpovedi[URL] != STRANKA
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 0}


@pytest.mark.parametrize("odpoved, cast_chyby", [
    (None, "nenalezena"),
    (b"<html><body><article class=\"article\"><h2>1. Preambule</h2><p>Jediny bod.</p></article></body></html>",
     "změnila strukturu: 1 bodů"),
    (b"<html><body><p>Probiha udrzba.</p></body></html>", "změnila strukturu: 0 bodů"),
    # uříznutá stránka má bodů dost (přes 380), ale článek neskončil
    (STRANKA[:STRANKA.index(b'id="digitalizace"')], "stránka je neúplná"),
    (urllib.error.HTTPError(URL, 503, "Service Unavailable", None, None), "síť: HTTPError"),
    (urllib.error.URLError(TimeoutError("timed out")), "síť: URLError"),
    (RuntimeError("nečekaná chyba"), "chyba zpracování: RuntimeError"),
])
def test_chyba_stazeni_necha_dosavadni_body(conn, odpoved, cast_chyby):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f, zdroje=JEN_2026)
    bodu, hash_, stazeno, _, _ = stav(conn)
    po_lhute(conn)
    f.odpovedi[URL] = odpoved
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 1}
    po = stav(conn)
    assert po[:3] == (bodu, hash_, stazeno)
    assert cast_chyby in po[4]
    # spojení zůstalo použitelné a další běh hned po chybě stránku znovu nezkouší
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 0, "zmeneno": 0, "chyby": 0}
    assert f.requests == 2


def test_po_chybe_se_zkusi_znovu_za_den_a_chyba_zmizi(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher({URL: None})
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 1}
    assert stav(conn)[:3] == (0, None, None)
    po_lhute(conn, 2)
    f.odpovedi[URL] = STRANKA
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 1, "zmeneno": 1, "chyby": 0}
    bodu, hash_, stazeno, _, chyba = stav(conn)
    assert bodu == 403 and hash_ and stazeno is not None and chyba is None


def test_po_chybe_u_dokumentu_s_body_se_zkusi_znovu_za_den(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f, zdroje=JEN_2026)
    po_lhute(conn)
    f.odpovedi[URL] = None
    assert sync_programy(conn, f, zdroje=JEN_2026)["chyby"] == 1
    f.odpovedi[URL] = STRANKA
    po_lhute(conn, 2)       # den po chybě, ne týden
    assert sync_programy(conn, f, zdroje=JEN_2026) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 0}
    assert stav(conn)[0] == 403 and stav(conn)[4] is None


def test_chyba_zapisu_zdroje_nezastavi_dalsi(conn):
    """Zdroj, který nejde ani zapsat (vadné datum), se započte jako chyba a další zdroj se zpracuje."""
    from hlidac_rag.programy.ingest import sync_programy
    from hlidac_rag.programy.zdroje import ZDROJE

    vadny = replace(ZDROJE[0], klic="vadne-datum", datum="letos")
    f = FakeFetcher()
    assert sync_programy(conn, f, zdroje=(vadny, ZDROJE[0])) == {"zkontrolovano": 1, "zmeneno": 1, "chyby": 1}
    assert sql(conn, "SELECT klic FROM programy.dokument") == [("vlada-2026",)]
    assert stav(conn)[0] == 403


def test_chyba_jednoho_zdroje_nezastavi_dalsi(conn):
    from hlidac_rag.programy.ingest import sync_programy
    from hlidac_rag.programy.zdroje import ZDROJE

    vlada = ZDROJE[0]
    prvni = replace(vlada, klic="vadny-zdroj", url="https://example.org/vadny/")
    f = FakeFetcher({prvni.url: OSError("spojení odmítnuto"), URL: STRANKA})
    assert sync_programy(conn, f, zdroje=(prvni, vlada)) == {"zkontrolovano": 2, "zmeneno": 1, "chyby": 1}
    assert f.urls == [prvni.url, URL]
    assert stav(conn, "vadny-zdroj")[0] == 0 and "síť: OSError" in stav(conn, "vadny-zdroj")[4]
    assert stav(conn)[0] == 403


def test_zmena_udaju_zdroje_se_propise_a_nova_adresa_se_stahne_hned(conn):
    from hlidac_rag.programy.ingest import sync_programy
    from hlidac_rag.programy.zdroje import ZDROJE

    vlada = ZDROJE[0]
    f = FakeFetcher()
    sync_programy(conn, f, zdroje=JEN_2026)
    # jen název: údaj se přepíše, stránka se znovu nestahuje
    sync_programy(conn, f, zdroje=(replace(vlada, nazev="Programové prohlášení vlády"),))
    assert sql(conn, "SELECT nazev FROM programy.dokument") == [("Programové prohlášení vlády",)]
    assert f.requests == 1
    # nová adresa: stáhne se hned, bez čekání na lhůtu
    nova = "https://vlada.gov.cz/cz/nova-adresa/"
    f.odpovedi[nova] = STRANKA
    assert sync_programy(conn, f, zdroje=(replace(vlada, url=nova),)) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 0}
    assert f.urls[-1] == nova
    assert sql(conn, "SELECT url, count(*) FROM programy.dokument GROUP BY url") == [(nova, 1)]


def test_fulltext_najde_slovo_z_textu_i_z_kapitoly(conn):
    """tsv bodu obsahuje text (váha A) i kapitolu (váha B); obojí bez diakritiky jako u texty.cel."""
    from hlidac_rag.programy.ingest import sync_programy

    sync_programy(conn, FakeFetcher(), zdroje=JEN_2026)
    v_textu = sql(conn, "SELECT count(*) FROM programy.bod WHERE tsv @@ to_tsquery('simple', 'valorizac:*')")[0][0]
    assert v_textu >= 1
    kapitola = sql(conn, """SELECT count(*), count(*) FILTER (WHERE unaccent_simple(text) LIKE '%%zemedelstvi%%')
                            FROM programy.bod WHERE tsv @@ to_tsquery('simple', 'zemedelstvi')""")[0]
    v_kapitole = sql(conn, "SELECT count(*) FROM programy.bod WHERE kapitola LIKE '12. Zemědělství%%'")[0][0]
    assert kapitola[0] >= v_kapitole == 20 and kapitola[1] < kapitola[0]


# ---- dokument z datového souboru (body připravené jednou z PDF) a druhá stránka

def bod(conn, klic: str, poradi: int):
    return sql(conn, """SELECT b.kapitola, b.text, b.kotva FROM programy.bod b JOIN programy.dokument d
                        ON d.id = b.dokument_id WHERE d.klic = %s AND b.poradi = %s""", (klic, poradi))[0]


def test_datovy_soubor_se_nacte_bez_stahovani(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher({})
    assert sync_programy(conn, f, zdroje=(VLADA_2022,)) == {"zkontrolovano": 0, "zmeneno": 1, "chyby": 0}
    assert f.requests == 0
    pocet, hash_, stazeno, _, chyba = stav(conn, "vlada-2022")
    assert pocet == 605 and len(hash_) == 64 and chyba is None
    # den stažení = den, kdy byl otisk PDF ověřen (z datového souboru), ne okamžik načtení do databáze
    assert sql(conn, """SELECT (stazeno_at AT TIME ZONE 'Europe/Prague')::date::text FROM programy.dokument
                        WHERE klic = 'vlada-2022'""") == [("2026-12-07",)]
    assert sql(conn, "SELECT nazev, vlastnik, datum::text, url FROM programy.dokument WHERE klic = 'vlada-2022'") == [(
        "Programové prohlášení vlády Petra Fialy", "vláda Petra Fialy", "2022-01-06",
        "https://vlada.gov.cz/assets/jednani-vlady/programove-prohlaseni/programove-prohlaseni-vlady-Petra-Fialy.pdf")]
    kapitola, text, kotva = bod(conn, "vlada-2022", 1)
    assert kapitola == "Preambule" and text.startswith("Nová vláda České republiky") and kotva == "page=3"
    assert bod(conn, "vlada-2022", 605)[0::2] == ("Legislativa › Konzervativní změny Ústavy", "page=53")
    # adresa archivní kopie předlohy z datového souboru
    assert sql(conn, "SELECT archiv FROM programy.dokument WHERE klic = 'vlada-2022'")[0][0].startswith(
        "https://web.archive.org/web/20220107185100/https://www.vlada.cz/")

    # další běhy nic nezapisují
    idcka = sql(conn, "SELECT min(id), max(id) FROM programy.bod")
    radek = sql(conn, "SELECT xmin::text FROM programy.dokument WHERE klic = 'vlada-2022'")
    assert sync_programy(conn, f, zdroje=(VLADA_2022,)) == {"zkontrolovano": 0, "zmeneno": 0, "chyby": 0}
    assert sql(conn, "SELECT min(id), max(id) FROM programy.bod") == idcka
    assert sql(conn, "SELECT xmin::text FROM programy.dokument WHERE klic = 'vlada-2022'") == radek
    assert f.requests == 0


def jiny_soubor(tmp_path, monkeypatch, uprav) -> None:
    """Datový soubor vlada-2022.json upravený funkcí `uprav` v dočasném adresáři, který ingest čte místo balíku."""
    from hlidac_rag.programy import ingest

    data = json.loads((ingest.ADRESAR_DAT / "vlada-2022.json").read_text(encoding="utf-8"))
    uprav(data)
    (tmp_path / "vlada-2022.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(ingest, "ADRESAR_DAT", tmp_path)


def test_den_stazeni_je_den_overeni_otisku_z_datoveho_souboru(conn, tmp_path, monkeypatch):
    from hlidac_rag.programy.ingest import sync_programy

    jiny_soubor(tmp_path, monkeypatch, lambda d: d["pdf"].update(overeno="2025-03-09"))
    assert sync_programy(conn, FakeFetcher({}), zdroje=(VLADA_2022,)) == {"zkontrolovano": 0, "zmeneno": 1, "chyby": 0}
    assert sql(conn, """SELECT (stazeno_at AT TIME ZONE 'Europe/Prague')::date::text FROM programy.dokument
                        WHERE klic = 'vlada-2022'""") == [("2025-03-09",)]


def test_opraveny_datovy_soubor_body_nahradi(conn, tmp_path, monkeypatch):
    """Datový soubor se mění jen commitem do repozitáře (oprava převodu): nové body platí, na rozdíl od stránky,
    kterou mění její vlastník."""
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher({})
    sync_programy(conn, f, zdroje=(VLADA_2022,))
    puvodni = stav(conn, "vlada-2022")[1]

    def uprav(data):
        data["body"][0]["text"] += " Dovětek."
        del data["body"][-1]
    jiny_soubor(tmp_path, monkeypatch, uprav)
    assert sync_programy(conn, f, zdroje=(VLADA_2022,)) == {"zkontrolovano": 0, "zmeneno": 1, "chyby": 0}
    pocet, hash_, _, _, chyba = stav(conn, "vlada-2022")
    assert pocet == 604 and hash_ != puvodni and chyba is None
    prvni = bod(conn, "vlada-2022", 1)[1]
    assert prvni.startswith("Nová vláda České republiky") and prvni.endswith(" Dovětek.")
    assert sql(conn, "SELECT max(poradi) FROM programy.bod b JOIN programy.dokument d ON d.id = b.dokument_id "
                     "WHERE d.klic = 'vlada-2022'") == [(604,)]


@pytest.mark.parametrize("uprav, cast_chyby", [
    (lambda d: d.update(klic="jiny-dokument"), "patří dokumentu"),
    (lambda d: d.update(body=d["body"][:100]), "100 bodů"),
    (lambda d: d["body"][5].pop("text"), "KeyError"),
    (lambda d: d["pdf"].update(url="https://vlada.gov.cz/jiny.pdf"), "jiné adresy"),
    (lambda d: (d["pdf"].update(overeno="7. 12. 2026"), d["body"][0].update(text="Jiný text.")), "overeno"),
])
def test_vadny_datovy_soubor_necha_dosavadni_body(conn, tmp_path, monkeypatch, uprav, cast_chyby):
    from hlidac_rag.programy import ingest

    f = FakeFetcher()
    ingest.sync_programy(conn, f, zdroje=(VLADA_2022,))
    puvodni_adresar = ingest.ADRESAR_DAT
    jiny_soubor(tmp_path, monkeypatch, uprav)
    # chyba datového souboru nezastaví další zdroj
    assert ingest.sync_programy(conn, f, zdroje=(VLADA_2022, *JEN_2026)) == {
        "zkontrolovano": 1, "zmeneno": 1, "chyby": 1}
    pocet, _, _, _, chyba = stav(conn, "vlada-2022")
    assert pocet == 605 and chyba.startswith("datový soubor: ") and cast_chyby in chyba
    assert stav(conn)[0] == 403
    # po opravě souboru chyba zmizí a body zůstávají
    monkeypatch.setattr(ingest, "ADRESAR_DAT", puvodni_adresar)
    assert ingest.sync_programy(conn, f, zdroje=(VLADA_2022,)) == {"zkontrolovano": 0, "zmeneno": 0, "chyby": 0}
    assert stav(conn, "vlada-2022")[0::4] == (605, None)


def test_chybejici_datovy_soubor_je_chyba_zdroje(conn, tmp_path, monkeypatch):
    from hlidac_rag.programy import ingest

    monkeypatch.setattr(ingest, "ADRESAR_DAT", tmp_path)
    assert ingest.sync_programy(conn, FakeFetcher({}), zdroje=(VLADA_2022,)) == {
        "zkontrolovano": 0, "zmeneno": 0, "chyby": 1}
    pocet, hash_, _, _, chyba = stav(conn, "vlada-2022")
    assert pocet == 0 and hash_ is None and "FileNotFoundError" in chyba


def test_vsechny_zdroje_prvni_beh(conn):
    """Výchozí seznam zdrojů: dvě stránky se stáhnou, datové soubory se načtou."""
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher({URL: STRANKA, UPRAVENE.url: STRANKA_UPRAVENE})
    assert sync_programy(conn, f) == {"zkontrolovano": 2, "zmeneno": 9, "chyby": 0}
    assert sorted(f.urls) == sorted([URL, UPRAVENE.url])
    assert sql(conn, """SELECT d.klic, d.datum::text, count(b.id) FROM programy.dokument d
                        LEFT JOIN programy.bod b ON b.dokument_id = d.id GROUP BY d.id ORDER BY d.datum, d.klic""") == [
        ("vlada-2022", "2022-01-06", 605), ("vlada-2022-upravene", "2023-03-01", 615),
        ("ano-2025", "2025-10-03", 325), ("motoriste-2025", "2025-10-03", 278), ("pirati-2025", "2025-10-03", 173),
        ("spd-2025", "2025-10-03", 152), ("spolu-2025", "2025-10-03", 141), ("stan-2025", "2025-10-03", 747),
        ("vlada-2026", "2026-01-05", 403)]
    assert sync_programy(conn, f) == {"zkontrolovano": 0, "zmeneno": 0, "chyby": 0}


def test_upravene_zneni_ze_stranky(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher({UPRAVENE.url: STRANKA_UPRAVENE})
    assert sync_programy(conn, f, zdroje=(UPRAVENE,)) == {"zkontrolovano": 1, "zmeneno": 1, "chyby": 0}
    assert stav(conn, "vlada-2022-upravene")[0] == 615
    kapitola, text, kotva = sql(conn, """SELECT b.kapitola, b.text, b.kotva FROM programy.bod b
                                         WHERE b.text LIKE 'Prověříme přínosy a rizika vstupu ČR do ERMII%%'""")[0]
    assert kapitola == "Veřejné finance › Finance › Zdravé veřejné finance" and kotva == "verejne_finance"


# ---- volební programy 2025: datové soubory z PDF ze sazby a z archivní kopie stránky

VOLEBNI = tuple(z for z in ZDROJE if z.druh == "volebni")


def test_volebni_programy_se_nactou_z_datovych_souboru(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher({})
    assert sync_programy(conn, f, zdroje=VOLEBNI) == {"zkontrolovano": 0, "zmeneno": 6, "chyby": 0}
    assert f.requests == 0
    radky = sql(conn, """SELECT klic, druh, datum::text, archiv, chyba,
                                (stazeno_at AT TIME ZONE 'Europe/Prague')::date::text
                         FROM programy.dokument ORDER BY klic""")
    assert [r[0] for r in radky] == ["ano-2025", "motoriste-2025", "pirati-2025", "spd-2025", "spolu-2025",
                                     "stan-2025"]
    assert {r[1:3] for r in radky} == {("volebni", "2025-10-03")} and {r[4:] for r in radky} == {(None, "2026-12-20")}
    # kopie v archivu je kopie adresy zdroje a je z doby před koncem voleb
    for z, r in zip(VOLEBNI, radky):
        assert r[3].startswith("https://web.archive.org/web/2025") and r[3].endswith("/" + z.url)
    # bod z PDF odkazuje na stranu, bod ze stránky na kotvu kapitoly
    assert bod(conn, "spd-2025", 1) == ("NAŠE VOLEBNÍ DESATERO › Levné kvalitní potraviny, žádná zlodějina!",
                                         "Dohlédneme na řetězce, aby nešidily lidi.", "page=2")
    kapitola, text, kotva = bod(conn, "stan-2025", 747)
    assert kapitola.startswith("Ústava a justice › ") and kotva == "kapitola-14" and text.endswith(".")
    assert sync_programy(conn, f, zdroje=VOLEBNI) == {"zkontrolovano": 0, "zmeneno": 0, "chyby": 0}


def test_archiv_se_doplni_i_dokumentu_ktery_uz_body_ma(conn):
    """Dokument načtený dřív, než sloupec archiv přibyl, ho dostane při dalším běhu; body se nemění."""
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher({})
    sync_programy(conn, f, zdroje=(VLADA_2022,))
    sql(conn, "UPDATE programy.dokument SET archiv = NULL WHERE klic = 'vlada-2022' RETURNING 1")
    conn.commit()
    idcka = sql(conn, "SELECT min(id), max(id) FROM programy.bod")
    assert sync_programy(conn, f, zdroje=(VLADA_2022,)) == {"zkontrolovano": 0, "zmeneno": 0, "chyby": 0}
    assert sql(conn, "SELECT archiv FROM programy.dokument WHERE klic = 'vlada-2022'")[0][0].startswith(
        "https://web.archive.org/web/2022")
    assert sql(conn, "SELECT min(id), max(id) FROM programy.bod") == idcka


@pytest.mark.parametrize("uprav, cast_chyby", [
    (lambda d: d["stranka"].update(archiv="http://example.org/kopie"), "archiv"),
    (lambda d: d["body"][0].update(kotva="kapitola 1"), "kotva"),
    (lambda d: d["body"][0].pop("kotva"), "kotva"),
    (lambda d: d["stranka"].update(overeno="20. 12. 2026"), "stranka.overeno není datum"),
    (lambda d: d.pop("stranka"), "nemá blok pdf ani stranka"),
])
def test_vadny_datovy_soubor_ze_stranky_je_chyba_zdroje(conn, tmp_path, monkeypatch, uprav, cast_chyby):
    from hlidac_rag.programy import ingest

    stan = next(z for z in VOLEBNI if z.klic == "stan-2025")
    data = json.loads((ingest.ADRESAR_DAT / "stan-2025.json").read_text(encoding="utf-8"))
    uprav(data)
    (tmp_path / "stan-2025.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(ingest, "ADRESAR_DAT", tmp_path)
    assert ingest.sync_programy(conn, FakeFetcher({}), zdroje=(stan,)) == {"zkontrolovano": 0, "zmeneno": 0, "chyby": 1}
    pocet, _, _, _, chyba = stav(conn, "stan-2025")
    assert pocet == 0 and chyba.startswith("datový soubor: ") and cast_chyby in chyba
