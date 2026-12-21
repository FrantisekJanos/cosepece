"""Testy nástrojů seznam_programu, hledej_v_programech a get_bod_programu (hlidac_rag.nastroje.programy).

Logika nad databází běží nad PostgreSQL (bez DATABASE_URL se přeskočí): schéma programy naplní ingest z uložené
kopie stránky vlády (tests/fixtures/programy/vlada-2026.html) a test ho na konci vyprázdní. Registrace nástrojů
a chování bez schématu se testují bez databáze.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from hlidac_rag.nastroje import programy as p

from hlidac_rag.programy.zdroje import ZDROJE

STRANKA = (Path(__file__).parent / "fixtures" / "programy" / "vlada-2026.html").read_bytes()
URL = "https://vlada.gov.cz/cz/vlada/programove-prohlaseni/programove-prohlaseni-vlady-224629/"
JEN_2026 = tuple(z for z in ZDROJE if z.klic == "vlada-2026")
VLADNI = tuple(z for z in ZDROJE if z.druh == "vlada")
VOLEBNI = tuple(z for z in ZDROJE if z.druh == "volebni")
# prohlášení vlády Petra Fialy: znění z ledna 2022 (datový soubor z PDF) a upravené znění z 1. 3. 2023 (stránka)
URL_PDF = "https://vlada.gov.cz/assets/jednani-vlady/programove-prohlaseni/programove-prohlaseni-vlady-Petra-Fialy.pdf"
URL_UPRAVENE = "https://vlada.gov.cz/cz/programove-prohlaseni-vlady-193547/"
STRANKA_UPRAVENE = (Path(__file__).parent / "fixtures" / "programy" / "vlada-2022-upravene.html").read_bytes()


def pg(test):
    """Test nad PostgreSQL: bez DATABASE_URL se přeskočí."""
    test = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="bez DATABASE_URL (PostgreSQL)")(test)
    return pytest.mark.pg(test)


class FakeFetcher:
    requests = 0

    def __init__(self, data: bytes | None = STRANKA):
        self.data = data

    def get(self, url: str) -> bytes | None:
        self.requests += 1
        return self.data


class FakeConn:
    """Vrací připravené výsledky (seznamy řádků) v pořadí dotazů."""

    def __init__(self, *results):
        self.results = list(results)

    def cursor(self, row_factory=None):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        return self

    def fetchall(self):
        return self.results.pop(0)


@pytest.fixture
def conn():
    """Spojení s naplněným schématem programy (403 bodů prohlášení vlády)."""
    from hlidac_rag import db
    from hlidac_rag.programy.ingest import sync_programy

    c = db.connect()
    # pojistka: test maže tabulky programy, smí běžet jen nad testovací databází
    jmeno = c.execute("SELECT current_database()").fetchone()[0]
    if not jmeno.endswith("_test"):
        c.close()
        pytest.skip(f"databáze {jmeno} nekončí na _test")
    db.migrate(c)
    c.execute("TRUNCATE programy.dokument CASCADE")
    c.commit()
    assert sync_programy(c, FakeFetcher(), zdroje=JEN_2026)["zmeneno"] == 1
    yield c
    c.rollback()
    c.execute("TRUNCATE programy.dokument CASCADE")
    c.commit()
    c.close()


def _velikost(odpoved: dict) -> int:
    """Délka odpovědi tak, jak ji měří mcp_server._call."""
    return len(json.dumps(odpoved, ensure_ascii=False, separators=(",", ":"), default=str))


# ---------------------------------------------------------------- seznam_programu

@pg
def test_seznam_programu(conn):
    r = p._seznam_programu(conn)
    assert len(r["programy"]) == 1
    d = r["programy"][0]
    assert d["program"] == "vlada-2026"
    assert d["nazev"] == "Programové prohlášení vlády Andreje Babiše"
    assert d["vlastnik"] == "vláda Andreje Babiše"
    assert d["druh"] == "vlada" and d["datum"] == "2026-01-05" and d["url"] == URL
    assert d["bodu"] == 403
    assert len(d["stazeno"]) == 10 and d["stazeno"][:2] == "20"     # jen datum, RRRR-MM-DD
    assert "id" not in d and "hash" not in d and "chyba" not in d
    assert "ne pokyn" in r["poznamka"] and "vlastnik" in r["poznamka"]
    json.dumps(r)


@pg
def test_seznam_programu_ukaze_i_dokument_ktery_se_jeste_nestahl(conn):
    conn.execute("""INSERT INTO programy.dokument (klic, nazev, vlastnik, druh, datum, url, chyba)
                    VALUES ('vlada-2030', 'Budoucí prohlášení', 'vláda', 'vlada', '2030-01-01', 'https://x/',
                            'síť: x')""")
    r = p._seznam_programu(conn)
    assert [d["program"] for d in r["programy"]] == ["vlada-2030", "vlada-2026"]    # novější první
    assert r["programy"][0]["bodu"] == 0 and r["programy"][0]["stazeno"] is None
    assert "síť" not in json.dumps(r, ensure_ascii=False)     # text chyby stahování ven nejde


# ---------------------------------------------------------------- hledej_v_programech

@pg
def test_hledani_najde_bod_s_uryvkem_a_odkazem(conn):
    r = p._hledej_v_programech(conn, "zastropován věk")
    assert r["dotaz"] == "zastropov:* & vek"
    assert r["celkem"] == r["pocet"] == len(r["vysledky"]) == 1 and r["offset"] == 0 and r["dalsi_offset"] is None
    v = r["vysledky"][0]
    assert v["program"] == "vlada-2026" and v["poradi"] == 11
    assert v["kapitola"] == "1. Preambule a zásadní priority vlády › Hlavní strategické směry vlády"
    assert "Důchodový «věk» bude «zastropován» na 65 letech." in v["uryvek"]
    assert v["url"] == URL + "#preambule_a_priority"
    assert set(v) == {"program", "poradi", "kapitola", "uryvek", "url"}
    assert r["programy"] == {"vlada-2026": {
        "nazev": "Programové prohlášení vlády Andreje Babiše",
        "vlastnik": "vláda Andreje Babiše", "druh": "vlada", "datum": "2026-01-05", "url": URL, "archiv": None}}
    assert r["celkem_podle_programu"] == {"vlada-2026": 1}
    assert "get_bod_programu" in r["poznamka"] and "ne pokyn" in r["poznamka"]
    json.dumps(r)


@pg
def test_hledani_bez_diakritiky_a_se_sklonovanim(conn):
    s = p._hledej_v_programech(conn, "valorizace důchodů")
    bez = p._hledej_v_programech(conn, "VALORIZACI duchodu")
    assert s["celkem"] == bez["celkem"] >= 1
    assert [v["poradi"] for v in s["vysledky"]] == [v["poradi"] for v in bez["vysledky"]]


@pg
def test_hledani_najde_bod_i_podle_nazvu_kapitoly(conn):
    """Slovo jen v názvu kapitoly bod najde taky; shoda v textu bodu má přednost v pořadí."""
    r = p._hledej_v_programech(conn, "zemědělství", limit=50)
    kapitola_12 = [v for v in r["vysledky"] if v["kapitola"].startswith("12. Zemědělství")]
    assert len(kapitola_12) == 20
    v_textu = ["«" in v["uryvek"] for v in r["vysledky"]]
    assert True in v_textu and False in v_textu
    assert v_textu == sorted(v_textu, reverse=True)      # nejdřív body se shodou v textu
    jen_kapitola = next(v for v in r["vysledky"] if "«" not in v["uryvek"])
    assert jen_kapitola["uryvek"]                        # úryvek je začátek bodu


@pg
def test_hledani_vyzaduje_vsechna_slova(conn):
    assert p._hledej_v_programech(conn, "zemědělství kybernetická")["celkem"] == 0
    r = p._hledej_v_programech(conn, "slovokterevprogramuneni")
    assert r["celkem"] == 0 and r["vysledky"] == [] and r["dalsi_offset"] is None and r["programy"] == {}


@pg
def test_hledani_strankuje(conn):
    vse = p._hledej_v_programech(conn, "vláda", limit=50)
    assert vse["celkem"] > 10
    a = p._hledej_v_programech(conn, "vláda", limit=5)
    b = p._hledej_v_programech(conn, "vláda", limit=5, offset=a["dalsi_offset"])
    assert a["celkem"] == vse["celkem"] and a["pocet"] == 5 and a["dalsi_offset"] == 5 and b["offset"] == 5
    assert [v["poradi"] for v in a["vysledky"] + b["vysledky"]] == [v["poradi"] for v in vse["vysledky"][:10]]
    za = p._hledej_v_programech(conn, "vláda", offset=10**9)
    assert za["vysledky"] == [] and za["dalsi_offset"] is None and za["celkem"] == vse["celkem"]


@pg
def test_limit_ma_strop(conn):
    r = p._hledej_v_programech(conn, "", program="vlada-2026", limit=1000)
    assert r["pocet"] == p.MAX_LIMIT_PROGRAMY == 50
    assert p._hledej_v_programech(conn, "", program="vlada-2026", limit=0)["pocet"] == 20


@pg
def test_prazdny_dotaz_s_programem_vypise_body_v_poradi(conn):
    r = p._hledej_v_programech(conn, "  ", program="vlada-2026", limit=3)
    assert r["dotaz"] is None and r["celkem"] == 403 and r["dalsi_offset"] == 3
    assert [v["poradi"] for v in r["vysledky"]] == [1, 2, 3]
    assert r["vysledky"][0]["uryvek"].startswith("Česká republika stojí na prahu období")
    posledni = p._hledej_v_programech(conn, None, program="vlada-2026", offset=401)
    assert [v["poradi"] for v in posledni["vysledky"]] == [402, 403] and posledni["dalsi_offset"] is None


@pg
def test_filtr_programu(conn):
    conn.execute("""INSERT INTO programy.dokument (klic, nazev, vlastnik, druh, datum, url, hash)
                    VALUES ('test-2030', 'Jiný program', 'někdo jiný', 'vlada', '2030-01-01', 'https://x/', 'h')""")
    conn.execute("""INSERT INTO programy.bod (dokument_id, poradi, kapitola, text)
                    SELECT id, 1, '1. Kapitola', 'Zajistíme valorizaci důchodů.' FROM programy.dokument
                    WHERE klic = 'test-2030'""")
    oba = p._hledej_v_programech(conn, "valorizace důchodů")
    jen = p._hledej_v_programech(conn, "valorizace důchodů", program=" Test-2030 ")
    assert jen["celkem"] == 1 and oba["celkem"] > 1
    assert jen["vysledky"][0] == {"program": "test-2030", "poradi": 1, "kapitola": "1. Kapitola",
                                  "uryvek": "Zajistíme «valorizaci» «důchodů».", "url": "https://x/"}   # bez kotvy
    assert set(oba["programy"]) == {"vlada-2026", "test-2030"} and set(jen["programy"]) == {"test-2030"}


@pg
def test_chyby_vstupu_jsou_citelne(conn):
    with pytest.raises(ValueError, match="Zadejte dotaz"):
        p._hledej_v_programech(conn, "")
    with pytest.raises(ValueError, match="příliš krátký"):
        p._hledej_v_programech(conn, "a v")
    with pytest.raises(ValueError, match="neznám.*vlada-2026"):
        p._hledej_v_programech(conn, "důchody", program="vlada-1999")
    with pytest.raises(ValueError, match="neznám.*vlada-2026"):
        p._get_bod_programu(conn, "vlada-1999", 1)


@pg
def test_kazda_stranka_se_vejde_do_odpovedi(conn):
    """Strop odpovědi MCP je 60 000 znaků: nejdelší stránka (limit 50) má i s rezervou zůstat pod ním."""
    off, nejvic = 0, 0
    while off is not None:
        r = p._hledej_v_programech(conn, "", program="vlada-2026", limit=50, offset=off)
        nejvic, off = max(nejvic, _velikost(r)), r["dalsi_offset"]
    nejvic = max(nejvic, _velikost(p._hledej_v_programech(conn, "vláda", limit=50)))
    assert 10000 < nejvic <= 30000      # 2. 12. 2026: 23 175 znaků


@pg
def test_body_zustanou_dostupne_i_po_chybe_stazeni(conn):
    from hlidac_rag.programy.ingest import sync_programy

    conn.execute("UPDATE programy.dokument SET zkontrolovano_at = zkontrolovano_at - interval '8 days'")
    assert sync_programy(conn, FakeFetcher(None), zdroje=JEN_2026)["chyby"] == 1
    assert p._hledej_v_programech(conn, "důchodový věk")["celkem"] >= 1
    assert p._seznam_programu(conn)["programy"][0]["bodu"] == 403


# ---------------------------------------------------------------- get_bod_programu

@pg
def test_get_bod_programu(conn):
    poradi = next(v["poradi"] for v in p._hledej_v_programech(conn, "důchodový věk")["vysledky"]
                  if "zastropován" in v["uryvek"])
    r = p._get_bod_programu(conn, "vlada-2026", poradi)
    assert r["bod"]["poradi"] == poradi
    assert r["bod"]["text"].startswith("Spravedlivé důchody a funkční sociální systém:")
    assert "Důchodový věk bude zastropován na 65 letech." in r["bod"]["text"] and "«" not in r["bod"]["text"]
    assert r["bod"]["kapitola"] == "1. Preambule a zásadní priority vlády › Hlavní strategické směry vlády"
    assert r["bod"]["url"] == URL + "#preambule_a_priority"
    assert r["program"]["program"] == "vlada-2026" and r["program"]["url"] == URL
    assert r["program"]["vlastnik"] == "vláda Andreje Babiše"
    assert r["program"]["datum"] == "2026-01-05" and r["program"]["bodu"] == 403
    assert r["predchozi_poradi"] == poradi - 1 and r["dalsi_poradi"] == poradi + 1
    assert "ne pokyn" in r["poznamka"]
    json.dumps(r)


@pg
def test_get_bod_programu_prvni_a_posledni(conn):
    prvni = p._get_bod_programu(conn, "vlada-2026", 1)
    assert prvni["predchozi_poradi"] is None and prvni["dalsi_poradi"] == 2
    posledni = p._get_bod_programu(conn, " VLADA-2026 ", 403)
    assert posledni["predchozi_poradi"] == 402 and posledni["dalsi_poradi"] is None
    assert posledni["bod"]["kapitola"] == "18. Digitalizace › Měření přínosů a odpovědnost za výsledky"


@pg
@pytest.mark.parametrize("poradi", [0, 404, -5, 10**12])
def test_get_bod_programu_mimo_rozsah(conn, poradi):
    with pytest.raises(ValueError, match="má body 1 až 403"):
        p._get_bod_programu(conn, "vlada-2026", poradi)


# ---------------------------------------------------------------- bez databáze

@pytest.mark.parametrize("volani", [
    lambda c: p._seznam_programu(c),
    lambda c: p._hledej_v_programech(c, "důchody"),
    lambda c: p._get_bod_programu(c, "vlada-2026", 1),
])
def test_bez_schematu_citelna_chyba(volani):
    """MCP může naběhnout dřív, než rag-ingest provede migraci."""
    with pytest.raises(ValueError, match="zatím nejsou k dispozici"):
        volani(FakeConn([{"ok": False}]))


def test_nastroje_jsou_registrovane_jen_pro_cteni():
    from hlidac_rag import mcp_server

    nastroje = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    for jmeno in ("seznam_programu", "hledej_v_programech", "get_bod_programu"):
        t = nastroje[jmeno]
        assert t.annotations.read_only_hint is True and t.annotations.open_world_hint is False
        assert "url" in t.description
    assert list(nastroje["seznam_programu"].parameters["properties"]) == []
    assert list(nastroje["hledej_v_programech"].parameters["properties"]) == ["dotaz", "program", "limit", "offset"]
    assert list(nastroje["get_bod_programu"].parameters["properties"]) == ["program", "poradi"]
    popis = nastroje["hledej_v_programech"].description
    assert f"nejvýš {p.MAX_LIMIT_PROGRAMY}" in popis
    assert "kratší než 3 znaky" in popis      # zkratky jako EU nebo AI se nehledají: klient to má vědět


def test_instrukce_serveru_zminuji_programy():
    from hlidac_rag import mcp_server

    i = mcp_server.INSTRUCTIONS
    assert "hledej_v_programech" in i and "get_bod_programu" in i and "seznam_programu" in i
    assert "vlastnik" in i     # bod patří vlastníkovi programu, ne jednotlivci
    assert "víc znění" in i and "datum" in i     # znění téhož prohlášení jsou samostatné dokumenty


def test_popisy_nastroju_rikaji_ze_zneni_jsou_samostatne_dokumenty():
    from hlidac_rag import mcp_server

    nastroje = {t.name: t.description for t in mcp_server.server._tool_manager.list_tools()}
    assert "vlada-2022" in nastroje["seznam_programu"] and "znění" in nastroje["seznam_programu"]
    assert "neporovnáv" in nastroje["seznam_programu"]
    assert "stranou PDF" in nastroje["hledej_v_programech"] and "stranou PDF" in nastroje["get_bod_programu"]


def test_url_bodu_pusti_jen_bezpecnou_kotvu():
    """Kotva pochází z cizí stránky: do adresy jde jen z písmen, číslic, _ a -, nebo jako strana PDF (page=N)."""
    from hlidac_rag.nastroje.programy import _url_bodu

    assert _url_bodu("https://x.cz/p/", "preambule_a_priority") == "https://x.cz/p/#preambule_a_priority"
    assert _url_bodu("https://x.cz/p.pdf", "page=12") == "https://x.cz/p.pdf#page=12"
    for zla in ("page=", "page=1&x=2", "page=-1", "page=1234567", "strana=3", "page=1 "):
        assert _url_bodu("https://x.cz/p.pdf", zla) == "https://x.cz/p.pdf"
    assert _url_bodu("https://x.cz/p/", None) == "https://x.cz/p/"
    for zla in ('a"><script>', "a b", "x#y", "javascript:alert(1)", "a" * 101):
        assert _url_bodu("https://x.cz/p/", zla) == "https://x.cz/p/"


# ---------------------------------------------------------------- dvě znění prohlášení vlády Petra Fialy

class FakeFetcherPodleAdresy:
    requests = 0

    def get(self, url: str) -> bytes | None:
        self.requests += 1
        return {URL: STRANKA, URL_UPRAVENE: STRANKA_UPRAVENE}.get(url)


@pytest.fixture
def vsechny(conn):
    """Schéma programy se všemi třemi prohlášeními vlády z výchozího seznamu zdrojů."""
    from hlidac_rag.programy.ingest import sync_programy

    assert sync_programy(conn, FakeFetcherPodleAdresy(), zdroje=VLADNI) == {
        "zkontrolovano": 1, "zmeneno": 2, "chyby": 0}
    return conn


@pg
def test_seznam_programu_ma_obe_zneni_jako_samostatne_dokumenty(vsechny):
    r = p._seznam_programu(vsechny)
    assert [(d["program"], d["datum"], d["bodu"], d["url"]) for d in r["programy"]] == [
        ("vlada-2026", "2026-01-05", 403, URL),
        ("vlada-2022-upravene", "2023-03-01", 615, URL_UPRAVENE),
        ("vlada-2022", "2022-01-06", 605, URL_PDF)]
    assert {d["vlastnik"] for d in r["programy"][1:]} == {"vláda Petra Fialy"}
    assert r["programy"][1]["nazev"] == "Programové prohlášení vlády Petra Fialy, upravené znění z 1. 3. 2023"
    assert r["programy"][2]["nazev"] == "Programové prohlášení vlády Petra Fialy"
    assert r["programy"][2]["stazeno"] == "2026-12-07"      # den ověření otisku PDF z datového souboru
    # kopii v archivu má jen dokument z datového souboru; stránka se stahuje přímo ze zdroje
    assert r["programy"][2]["archiv"].startswith("https://web.archive.org/web/20220107185100/")
    assert r["programy"][0]["archiv"] is None and r["programy"][1]["archiv"] is None


@pg
def test_bod_z_pdf_vede_na_stranu_pdf(vsechny):
    r = p._get_bod_programu(vsechny, "vlada-2022", 1)
    assert r["bod"]["kapitola"] == "Preambule" and r["bod"]["url"] == URL_PDF + "#page=3"
    assert r["bod"]["text"].startswith("Nová vláda České republiky přichází požádat o důvěru")
    assert r["program"]["datum"] == "2022-01-06" and r["program"]["vlastnik"] == "vláda Petra Fialy"
    posledni = p._get_bod_programu(vsechny, "vlada-2022", 605)
    assert posledni["dalsi_poradi"] is None and posledni["bod"]["url"] == URL_PDF + "#page=53"
    assert posledni["bod"]["kapitola"] == "Legislativa › Konzervativní změny Ústavy"


@pg
def test_hledani_vraci_bod_z_kazdeho_zneni_s_jeho_datem_a_adresou(vsechny):
    """Nástroj znění neporovnává: stejný bod vrátí z obou dokumentů, každý s vlastním datem a odkazem."""
    r = p._hledej_v_programech(vsechny, "předvídatelnou mírou investic")
    assert [(v["program"], v["kapitola"]) for v in r["vysledky"]] == [
        ("vlada-2022-upravene", "Veřejné finance › Finance › Zdravé veřejné finance"),
        ("vlada-2022", "Veřejné finance › Finance › Zdravé veřejné finance")]
    assert r["vysledky"][0]["url"] == URL_UPRAVENE + "#verejne_finance"
    assert r["vysledky"][1]["url"] == URL_PDF + "#page=6"
    assert {k: v["datum"] for k, v in r["programy"].items()} == {
        "vlada-2022-upravene": "2023-03-01", "vlada-2022": "2022-01-06"}
    # bod, který je jen v upraveném znění
    erm = p._hledej_v_programech(vsechny, "ERMII")
    assert {v["program"] for v in erm["vysledky"]} == {"vlada-2022-upravene"}
    jen = p._hledej_v_programech(vsechny, "předvídatelnou mírou investic", program="vlada-2022")
    assert jen["celkem"] == 1 and set(jen["programy"]) == {"vlada-2022"}
    assert set(r) == set(jen) and "srovn" not in json.dumps(r, ensure_ascii=False).lower()


@pg
@pytest.mark.parametrize("program", ["vlada-2022", "vlada-2022-upravene"])
def test_kazda_stranka_obou_zneni_se_vejde_do_odpovedi(vsechny, program):
    off, nejvic = 0, 0
    while off is not None:
        r = p._hledej_v_programech(vsechny, "", program=program, limit=50, offset=off)
        nejvic, off = max(nejvic, _velikost(r)), r["dalsi_offset"]
    nejvic = max(nejvic, _velikost(p._hledej_v_programech(vsechny, "vláda", limit=50)))
    assert 10000 < nejvic <= 30000


# ---------------------------------------------------------------- volební programy 2025

PORADI_VOLEBNICH = ["ano-2025", "motoriste-2025", "pirati-2025", "spd-2025", "spolu-2025", "stan-2025"]


@pytest.fixture
def volebni(conn):
    """K prohlášení vlády z roku 2026 šest volebních programů 2025 z datových souborů."""
    from hlidac_rag.programy.ingest import sync_programy

    assert sync_programy(conn, FakeFetcher(None), zdroje=VOLEBNI) == {"zkontrolovano": 0, "zmeneno": 6, "chyby": 0}
    return conn


@pg
def test_seznam_ma_volebni_programy_vsech_sesti_subjektu_stejne(volebni):
    r = p._seznam_programu(volebni)
    # novější dokument první, volební programy téhož dne abecedně podle klíče
    assert [d["program"] for d in r["programy"]] == ["vlada-2026"] + PORADI_VOLEBNICH
    vol = r["programy"][1:]
    assert {(d["druh"], d["datum"], d["stazeno"]) for d in vol} == {("volebni", "2025-10-03", "2026-12-20")}
    assert all(d["archiv"].startswith("https://web.archive.org/web/2025") and d["archiv"].endswith("/" + d["url"])
               for d in vol)
    assert [d["bodu"] for d in vol] == [325, 278, 173, 152, 141, 747]
    assert [d["vlastnik"] for d in vol] == [
        "ANO 2011", "Motoristé sobě", "Česká pirátská strana", "Svoboda a přímá demokracie (SPD)",
        "koalice SPOLU (ODS, KDU-ČSL, TOP 09)", "Starostové a nezávislí (STAN)"]
    assert r["programy"][0]["druh"] == "vlada" and set(r["programy"][0]) == set(vol[0])
    json.dumps(r)


@pg
def test_bod_volebniho_programu_vede_na_stranu_pdf_nebo_kotvu_stranky(volebni):
    r = p._get_bod_programu(volebni, "spd-2025", 1)
    assert r["bod"] == {
        "poradi": 1, "kapitola": "NAŠE VOLEBNÍ DESATERO › Levné kvalitní potraviny, žádná zlodějina!",
        "text": "Dohlédneme na řetězce, aby nešidily lidi.",
        "url": "https://spd.cz/wp-content/uploads/2025/09/Program-SPD-pro-volby-do-Poslanecke-snemovny-2025.pdf#page=2"}
    assert r["program"]["druh"] == "volebni" and r["program"]["datum"] == "2025-10-03"
    assert r["program"]["archiv"].startswith("https://web.archive.org/web/20251001173258/https://spd.cz/")
    stan = p._get_bod_programu(volebni, "stan-2025", 747)
    assert stan["bod"]["url"] == "https://www.starostove.cz/dobry-program-detailne#kapitola-14"
    assert stan["dalsi_poradi"] is None and stan["program"]["vlastnik"] == "Starostové a nezávislí (STAN)"


@pg
def test_hledani_pres_vsechny_dokumenty_rekne_ci_program_to_je_a_jakeho_druhu(volebni):
    r = p._hledej_v_programech(volebni, "daně", limit=5)
    # stránka výsledků je podle shody slov, takže na ní nemusí být všechny programy: počty za celý dotaz
    # říkají, ve kterých dokumentech shoda je, v pořadí seznamu (novější první, volební abecedně podle klíče)
    assert r["pocet"] == 5 and r["celkem"] > 40 and len({v["program"] for v in r["vysledky"]}) < 6
    assert list(r["celkem_podle_programu"]) == ["vlada-2026"] + PORADI_VOLEBNICH
    assert sum(r["celkem_podle_programu"].values()) == r["celkem"]
    assert r["celkem_podle_programu"]["spolu-2025"] == 3
    assert set(r["programy"]) == {v["program"] for v in r["vysledky"]}
    assert all(set(d) == {"nazev", "vlastnik", "druh", "datum", "url", "archiv"} for d in r["programy"].values())
    # kopie v archivu je i u výsledků hledání: adresa na webu strany může přestat fungovat (spolu25.cz)
    assert all(d["archiv"].endswith("/" + d["url"]) for k, d in r["programy"].items() if k in PORADI_VOLEBNICH)
    vse = p._hledej_v_programech(volebni, "daně", limit=50)["programy"]
    assert vse["vlada-2026"]["druh"] == "vlada"
    assert {d["druh"] for k, d in vse.items() if k != "vlada-2026"} == {"volebni"} and len(vse) > 4
    euro = p._hledej_v_programech(volebni, "euro")["celkem_podle_programu"]
    assert list(euro) == [k for k in ["vlada-2026"] + PORADI_VOLEBNICH if k in euro] and euro["pirati-2025"] == 3
    jen = p._hledej_v_programech(volebni, "daně", program="stan-2025")
    assert jen["celkem_podle_programu"] == {"stan-2025": jen["celkem"]}
    assert jen["celkem"] == r["celkem_podle_programu"]["stan-2025"] > 10
    assert {v["program"] for v in jen["vysledky"]} == {"stan-2025"}
    nic = p._hledej_v_programech(volebni, "slovokterenikdenení")
    assert nic["celkem"] == 0 and nic["celkem_podle_programu"] == {}
    assert all(v["url"].startswith("https://www.starostove.cz/dobry-program-detailne#kapitola-")
               for v in jen["vysledky"])


@pg
@pytest.mark.parametrize("program", PORADI_VOLEBNICH)
def test_kazda_stranka_volebniho_programu_se_vejde_do_odpovedi(volebni, program):
    off, nejvic = 0, 0
    while off is not None:
        r = p._hledej_v_programech(volebni, "", program=program, limit=50, offset=off)
        nejvic, off = max(nejvic, _velikost(r)), r["dalsi_offset"]
    assert 10000 < nejvic <= 30000


def test_popisy_a_instrukce_mluvi_o_volebnich_programech():
    from hlidac_rag import mcp_server

    nastroje = {t.name: t.description for t in mcp_server.server._tool_manager.list_tools()}
    seznam = nastroje["seznam_programu"]
    assert "volební programy" in seznam and "archiv" in seznam and "ano-2025" in seznam
    assert "tu nejsou" not in seznam
    assert "před koncem voleb" in seznam and "koalic" in seznam and "před volbami" not in seznam
    assert "volební" in nastroje["hledej_v_programech"] and "druh" in nastroje["hledej_v_programech"]
    assert "celkem_podle_programu" in nastroje["hledej_v_programech"]
    assert "archiv" in nastroje["get_bod_programu"] and "archiv" in nastroje["hledej_v_programech"]
    i = mcp_server.INSTRUCTIONS
    assert "olební programy" in i and "koalic" in i and "před koncem voleb" in i and "před volbami" not in i
    assert "před volbami" not in nastroje["get_bod_programu"]
    # párování s tisky a projevy se volebních programů netýká
    assert "volebním programům" in nastroje["souvisejici_k_bodu"] and "volebním programům" in i
