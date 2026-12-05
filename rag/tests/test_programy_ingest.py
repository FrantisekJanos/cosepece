"""Testy ingestu programových dokumentů (schéma programy) nad PostgreSQL. Bez DATABASE_URL se přeskočí.

Síť nahrazuje FakeFetcher s uloženou kopií stránky vlády (tests/fixtures/programy/vlada-2026.html). Schéma programy
patří jen tomuto ingestu a test ho vyprázdní.
"""
import os
import urllib.error
from dataclasses import replace
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.pg,
    pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="bez DATABASE_URL (PostgreSQL)"),
]

STRANKA = (Path(__file__).parent / "fixtures" / "programy" / "vlada-2026.html").read_bytes()
URL = "https://vlada.gov.cz/cz/vlada/programove-prohlaseni/programove-prohlaseni-vlady-224629/"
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
    st = sync_programy(conn, f)
    assert st == {"zkontrolovano": 1, "zmeneno": 1, "chyby": 0}
    assert f.urls == [URL]
    d = sql(conn, "SELECT klic, nazev, vlastnik, druh, datum::text, url, chyba FROM programy.dokument")
    assert d == [("vlada-2026", "Programové prohlášení vlády Andreje Babiše",
                  "vláda Andreje Babiše", "vlada", "2026-01-05", URL, None)]
    bodu, hash_, stazeno, zkontrolovano, chyba = stav(conn)
    assert bodu == 410 and len(hash_) == 64 and stazeno is not None and zkontrolovano is not None and chyba is None
    prvni = sql(conn, "SELECT poradi, kapitola, kotva, left(text, 22) FROM programy.bod ORDER BY poradi LIMIT 1")
    assert prvni == [(1, "1. Preambule a zásadní priority vlády", "preambule_a_priority", "Česká republika stojí ")]
    assert sql(conn, "SELECT min(poradi), max(poradi), count(DISTINCT poradi) FROM programy.bod") == [(1, 410, 410)]


def test_druhy_beh_hned_nic_nestahuje(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f)
    pred = stav(conn)
    assert sync_programy(conn, f) == {"zkontrolovano": 0, "zmeneno": 0, "chyby": 0}
    assert f.requests == 1
    assert stav(conn) == pred


def test_po_lhute_beze_zmeny_body_neprepisuje(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f)
    po_lhute(conn)
    ids = sql(conn, "SELECT id FROM programy.bod ORDER BY poradi")
    _, hash_, stazeno, zkontrolovano, _ = stav(conn)
    assert sync_programy(conn, f) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 0}
    assert f.requests == 2
    assert sql(conn, "SELECT id FROM programy.bod ORDER BY poradi") == ids
    po = stav(conn)
    assert po[1] == hash_ and po[2] == stazeno and po[3] > zkontrolovano


def test_kontrola_po_sesti_dnech_jeste_nestahuje(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f)
    po_lhute(conn, 6)
    assert sync_programy(conn, f)["zkontrolovano"] == 0
    assert f.requests == 1


def test_zmena_textu_body_neprepise_a_zapise_chybu(conn):
    """Schválený dokument se nemá měnit: při jiném otisku zůstane uložené znění a změnu ohlásí sloupec chyba."""
    from hlidac_rag.programy.ingest import ZMENA_TEXTU, sync_programy

    f = FakeFetcher()
    sync_programy(conn, f)
    po_lhute(conn)
    sql(conn, "UPDATE programy.dokument SET stazeno_at = stazeno_at - interval '8 days'")
    _, hash_, stazeno, _, _ = stav(conn)
    f.odpovedi[URL] = ZMENENA
    assert sync_programy(conn, f) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 1}
    bodu, novy_hash, nove_stazeno, _, chyba = stav(conn)
    assert bodu == 410 and novy_hash == hash_ and nove_stazeno == stazeno and chyba == ZMENA_TEXTU
    assert sql(conn, "SELECT count(*) FROM programy.bod WHERE text LIKE '%%zastropován na 67 letech%%'") == [(0,)]
    assert sql(conn, "SELECT count(*) FROM programy.bod WHERE text LIKE '%%zastropován na 65 letech%%'") == [(1,)]


def test_prilis_velka_stranka_je_chyba(conn):
    from hlidac_rag.programy import ingest

    f = FakeFetcher({URL: STRANKA + b" " * ingest.MAX_STRANKA})
    assert ingest.sync_programy(conn, f) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 1}
    bodu, hash_, _, _, chyba = stav(conn)
    assert bodu == 0 and hash_ is None and "větší" in chyba


def test_zmena_jen_mimo_program_neni_zmena(conn):
    """Stránka se mění i tím, co k programu nepatří (menu, novinky): otisk se počítá z bodů, ne ze stránky."""
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f)
    po_lhute(conn)
    f.odpovedi[URL] = STRANKA.replace("Připojené dokumenty".encode(), "Přílohy článku".encode())
    assert f.odpovedi[URL] != STRANKA
    assert sync_programy(conn, f) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 0}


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
    sync_programy(conn, f)
    bodu, hash_, stazeno, _, _ = stav(conn)
    po_lhute(conn)
    f.odpovedi[URL] = odpoved
    assert sync_programy(conn, f) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 1}
    po = stav(conn)
    assert po[:3] == (bodu, hash_, stazeno)
    assert cast_chyby in po[4]
    # spojení zůstalo použitelné a další běh hned po chybě stránku znovu nezkouší
    assert sync_programy(conn, f) == {"zkontrolovano": 0, "zmeneno": 0, "chyby": 0}
    assert f.requests == 2


def test_po_chybe_se_zkusi_znovu_za_den_a_chyba_zmizi(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher({URL: None})
    assert sync_programy(conn, f) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 1}
    assert stav(conn)[:3] == (0, None, None)
    po_lhute(conn, 2)
    f.odpovedi[URL] = STRANKA
    assert sync_programy(conn, f) == {"zkontrolovano": 1, "zmeneno": 1, "chyby": 0}
    bodu, hash_, stazeno, _, chyba = stav(conn)
    assert bodu == 410 and hash_ and stazeno is not None and chyba is None


def test_po_chybe_u_dokumentu_s_body_se_zkusi_znovu_za_den(conn):
    from hlidac_rag.programy.ingest import sync_programy

    f = FakeFetcher()
    sync_programy(conn, f)
    po_lhute(conn)
    f.odpovedi[URL] = None
    assert sync_programy(conn, f)["chyby"] == 1
    f.odpovedi[URL] = STRANKA
    po_lhute(conn, 2)       # den po chybě, ne týden
    assert sync_programy(conn, f) == {"zkontrolovano": 1, "zmeneno": 0, "chyby": 0}
    assert stav(conn)[0] == 410 and stav(conn)[4] is None


def test_chyba_zapisu_zdroje_nezastavi_dalsi(conn):
    """Zdroj, který nejde ani zapsat (vadné datum), se započte jako chyba a další zdroj se zpracuje."""
    from hlidac_rag.programy.ingest import sync_programy
    from hlidac_rag.programy.zdroje import ZDROJE

    vadny = replace(ZDROJE[0], klic="vadne-datum", datum="letos")
    f = FakeFetcher()
    assert sync_programy(conn, f, zdroje=(vadny, ZDROJE[0])) == {"zkontrolovano": 1, "zmeneno": 1, "chyby": 1}
    assert sql(conn, "SELECT klic FROM programy.dokument") == [("vlada-2026",)]
    assert stav(conn)[0] == 410


def test_chyba_jednoho_zdroje_nezastavi_dalsi(conn):
    from hlidac_rag.programy.ingest import sync_programy
    from hlidac_rag.programy.zdroje import ZDROJE

    vlada = ZDROJE[0]
    prvni = replace(vlada, klic="vadny-zdroj", url="https://example.org/vadny/")
    f = FakeFetcher({prvni.url: OSError("spojení odmítnuto"), URL: STRANKA})
    assert sync_programy(conn, f, zdroje=(prvni, vlada)) == {"zkontrolovano": 2, "zmeneno": 1, "chyby": 1}
    assert f.urls == [prvni.url, URL]
    assert stav(conn, "vadny-zdroj")[0] == 0 and "síť: OSError" in stav(conn, "vadny-zdroj")[4]
    assert stav(conn)[0] == 410


def test_zmena_udaju_zdroje_se_propise_a_nova_adresa_se_stahne_hned(conn):
    from hlidac_rag.programy.ingest import sync_programy
    from hlidac_rag.programy.zdroje import ZDROJE

    vlada = ZDROJE[0]
    f = FakeFetcher()
    sync_programy(conn, f)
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

    sync_programy(conn, FakeFetcher())
    v_textu = sql(conn, "SELECT count(*) FROM programy.bod WHERE tsv @@ to_tsquery('simple', 'valorizac:*')")[0][0]
    assert v_textu >= 1
    kapitola = sql(conn, """SELECT count(*), count(*) FILTER (WHERE unaccent_simple(text) LIKE '%%zemedelstvi%%')
                            FROM programy.bod WHERE tsv @@ to_tsquery('simple', 'zemedelstvi')""")[0]
    v_kapitole = sql(conn, "SELECT count(*) FROM programy.bod WHERE kapitola LIKE '12. Zemědělství%%'")[0][0]
    assert kapitola[0] >= v_kapitole == 20 and kapitola[1] < kapitola[0]
