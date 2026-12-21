"""Testy nástrojů hlasovani_k_tisku a get_hlasovani (hlidac_rag.nastroje.hlasovani).

Logika nad databází běží nad PostgreSQL (bez DATABASE_URL se přeskočí): tabulky PHP webu (tisky, kroky,
hlasovani, hlasovani_kluby) si test vytvoří ve vlastním dočasném schématu podle app/Db.php a nastaví na něj
search_path, takže tabulky v public nečte ani nemění. Velikost odpovědi a registrace se testují bez databáze.
"""
from __future__ import annotations

import json
import os

import pytest

from hlidac_rag.nastroje import hlasovani as h

SCHEMA = "test_hlasovani_php"

PHP_TABULKY = f"""
CREATE SCHEMA {SCHEMA};
CREATE TABLE {SCHEMA}.tisky (
  id_tisk int PRIMARY KEY, ct int NOT NULL, druh int NOT NULL, typ_navrhu varchar(20) NOT NULL,
  nazev varchar(255));
CREATE TABLE {SCHEMA}.kroky (
  id_hist int PRIMARY KEY, id_tisk int NOT NULL, ct int NOT NULL, datum varchar(19),
  typ_stavu int, stav varchar(120), akce_id int, akce varchar(120), id_hlasovani int);
CREATE TABLE {SCHEMA}.hlasovani (
  id_hlasovani int PRIMARY KEY, ct int NOT NULL, schuze int, cislo int, datum varchar(16),
  pro int, proti int, zdrzel int, nehlasoval int, prihlaseno int, kvorum int,
  vysledek varchar(1), nazev varchar(255), krok int NOT NULL DEFAULT 0);
CREATE TABLE {SCHEMA}.hlasovani_kluby (
  id_hlasovani int NOT NULL, klub varchar(40) NOT NULL, pro int, proti int, zdrzel int, nepritomen int);
CREATE TABLE {SCHEMA}.hlasovani_poslanci (
  id_hlasovani int NOT NULL, id_osoba int NOT NULL, klub varchar(40), hlas varchar(1) NOT NULL,
  PRIMARY KEY (id_hlasovani, id_osoba));
"""

NAZEV_231 = "Novela z. o daních z příjmů"


def pg(test):
    """Test nad PostgreSQL: bez DATABASE_URL se přeskočí."""
    test = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="bez DATABASE_URL (PostgreSQL)")(test)
    return pytest.mark.pg(test)


@pytest.fixture
def conn():
    from hlidac_rag import db

    c = db.connect()
    # pojistka: test zakládá a maže schéma, smí běžet jen nad testovací databází
    jmeno = c.execute("SELECT current_database()").fetchone()[0]
    if not jmeno.endswith("_test"):
        c.close()
        pytest.skip(f"databáze {jmeno} nekončí na _test")
    with c.cursor() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        cur.execute(PHP_TABULKY)
        cur.execute(f"SET search_path TO {SCHEMA}, public")
    c.commit()
    yield c
    c.rollback()
    with c.cursor() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    c.commit()
    c.close()


@pytest.fixture
def steno(conn):
    """Tabulka steno.projev (vytvoří ji db.migrate, když chybí); vložené řádky se na konci vrátí zpět rollbackem."""
    from hlidac_rag import db

    if conn.execute("SELECT to_regclass('steno.projev')").fetchone()[0] is None:
        db.migrate(conn)
    return conn


def projev(conn, schuze: int, turn: int, aname: int, poradi: int, hlasovani: list[int] | None,
           recnik: str = "Poslanec Test", obdobi: int = 10, zruseno: bool = False,
           datum: str = "2026-10-24") -> None:
    conn.execute("""INSERT INTO steno.projev (obdobi, schuze, turn, aname, datum, poradi, recnik, text, znaku, hash,
                                              url, hlasovani, zruseno)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'text', 4, 'h', 'u', %s,
                            CASE WHEN %s THEN now() END)""",
                 (obdobi, schuze, turn, aname, datum, poradi, recnik, hlasovani, zruseno))


def tisk(conn, ct: int, nazev: str) -> None:
    conn.execute("INSERT INTO tisky (id_tisk, ct, druh, typ_navrhu, nazev) VALUES (%s, %s, 1, 'vládní', %s)",
                 (1000 + ct, ct, nazev))


def hlas(conn, id_hlasovani: int, ct: int, schuze: int, cislo: int, datum: str, vysledek: str | None = "A",
         krok: int = 0, nazev: str = NAZEV_231, pro: int = 100, proti: int = 50, zdrzel: int = 5,
         nehlasoval: int = 2, prihlaseno: int = 157, kvorum: int = 79) -> None:
    conn.execute("""INSERT INTO hlasovani (id_hlasovani, ct, schuze, cislo, datum, pro, proti, zdrzel, nehlasoval,
                                           prihlaseno, kvorum, vysledek, nazev, krok)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                 (id_hlasovani, ct, schuze, cislo, datum, pro, proti, zdrzel, nehlasoval, prihlaseno, kvorum,
                  vysledek, nazev, krok))


def klub(conn, id_hlasovani: int, zkratka: str, pro: int, proti: int, zdrzel: int, nepritomen: int) -> None:
    conn.execute("INSERT INTO hlasovani_kluby (id_hlasovani, klub, pro, proti, zdrzel, nepritomen) "
                 "VALUES (%s, %s, %s, %s, %s, %s)", (id_hlasovani, zkratka, pro, proti, zdrzel, nepritomen))


def krok_historie(conn, id_hist: int, ct: int, stav: str, akce: str | None, id_hlasovani: int | None) -> None:
    conn.execute("""INSERT INTO kroky (id_hist, id_tisk, ct, datum, typ_stavu, stav, akce_id, akce, id_hlasovani)
                    VALUES (%s, %s, %s, '2026-10-24', 64, %s, 1, %s, %s)""",
                 (id_hist, 1000 + ct, ct, stav, akce, id_hlasovani))


# ---------------------------------------------------------------- nad databází

@pg
def test_radek_a_hlavicka(conn):
    tisk(conn, 231, NAZEV_231)
    hlas(conn, 88876, 231, 34, 287, "2026-10-24 04:39", vysledek="R", pro=81, proti=96, zdrzel=0, nehlasoval=0,
         prihlaseno=177, kvorum=89)
    klub(conn, 88876, "ODS", 23, 0, 0, 11)
    klub(conn, 88876, "ANO2011", 0, 69, 0, 11)
    klub(conn, 88876, "TOP09", 7, 0, 0, 2)

    out = h._hlasovani_k_tisku(conn, 231)

    assert out["ct"] == 231
    assert out["nazev"] == NAZEV_231
    assert out["url_psp"] == "https://www.psp.cz/sqw/historie.sqw?o=10&t=231"
    assert out["url_web"] == "https://cosepece.cz/tisk/231"
    assert out["celkem"] == 1 and out["offset"] == 0 and out["dalsi_offset"] is None and out["pocet"] == 1
    assert out["kluby_sloupce"] == ["pro", "proti", "zdrzel", "nepritomen"]
    assert "poznamka" not in out
    assert out["hlasovani"] == [{
        "id_hlasovani": 88876, "schuze": 34, "cislo": 287, "datum": "2026-10-24 04:39", "vysledek": "zamítnuto",
        "pro": 81, "proti": 96, "zdrzel": 0, "nehlasoval": 0, "prihlaseno": 177, "kvorum": 89, "krok": None,
        "url_psp": "https://www.psp.cz/sqw/hlasy.sqw?g=88876",
        "kluby": {"ANO2011": [0, 69, 0, 11], "ODS": [23, 0, 0, 11], "TOP09": [7, 0, 0, 2]},
    }]
    # kluby od největšího (součet sloupců = počet členů), při shodě abecedně
    assert list(out["hlasovani"][0]["kluby"]) == ["ANO2011", "ODS", "TOP09"]


@pg
def test_vysledek_textem_ne_z_kvora(conn):
    tisk(conn, 231, NAZEV_231)
    # zmatečné hlasování: pro >= kvórum, a přesto R; výsledek se bere z dat, ne z počtů
    hlas(conn, 1, 231, 30, 1, "2026-09-01 10:00", vysledek="A")
    hlas(conn, 2, 231, 30, 2, "2026-09-01 10:01", vysledek="R", pro=51, kvorum=33)
    hlas(conn, 3, 231, 30, 3, "2026-09-01 10:02", vysledek="X")
    hlas(conn, 4, 231, 30, 4, "2026-09-01 10:03", vysledek=None)

    vysledky = [r["vysledek"] for r in h._hlasovani_k_tisku(conn, 231)["hlasovani"]]

    assert vysledky == ["přijato", "zamítnuto", "neznámý", "neznámý"]


@pg
def test_krok_jen_u_hlasovani_z_historie(conn):
    tisk(conn, 231, NAZEV_231)
    hlas(conn, 10, 231, 34, 300, "2026-10-24 05:00", krok=1)
    hlas(conn, 11, 231, 34, 301, "2026-10-24 05:01", krok=0)
    hlas(conn, 12, 231, 34, 302, "2026-10-24 05:02", krok=1)
    hlas(conn, 13, 231, 34, 303, "2026-10-24 05:03", krok=1)
    # stav i akce: přehlasování Senátu se nesmí plést s hlasováním o vetu („Prezident“)
    krok_historie(conn, 500, 231, "Prezident", "setrváno", 10)
    # krok 0: i kdyby na hlasování odkazoval řádek kroků, krok zůstane None
    krok_historie(conn, 501, 231, "2. čtení", "vrácen", 11)
    # bez akce (NULL i prázdná) jen stav
    krok_historie(conn, 502, 231, "Odesíláno do Senátu", None, 12)
    krok_historie(conn, 503, 231, "Odesíláno do Senátu", "", 13)

    radky = h._hlasovani_k_tisku(conn, 231)["hlasovani"]

    assert [(r["id_hlasovani"], r["krok"]) for r in radky] == [
        (10, "Prezident / setrváno"), (11, None), (12, "Odesíláno do Senátu"), (13, "Odesíláno do Senátu")]


@pg
def test_krok_jen_z_kroku_stejneho_tisku(conn):
    tisk(conn, 231, NAZEV_231)
    hlas(conn, 10, 231, 34, 300, "2026-10-24 05:00", krok=1)
    krok_historie(conn, 400, 232, "Odesíláno do Senátu", "souhlas", 10)
    krok_historie(conn, 500, 231, "Prezident", "setrváno", 10)

    radky = h._hlasovani_k_tisku(conn, 231)["hlasovani"]

    assert [r["krok"] for r in radky] == ["Prezident / setrváno"]


@pg
def test_obrovsky_offset_dava_prazdnou_stranku(conn):
    tisk(conn, 231, NAZEV_231)
    hlas(conn, 10, 231, 34, 300, "2026-10-24 05:00")

    out = h._hlasovani_k_tisku(conn, 231, offset=10**20)

    assert out["hlasovani"] == [] and out["celkem"] == 1 and out["dalsi_offset"] is None


@pg
def test_prazdny_nazev_tisku_vezme_nazev_z_hlasovani(conn):
    conn.execute("INSERT INTO tisky (id_tisk, ct, druh, typ_navrhu, nazev) VALUES (1999, 999, 1, 'vládní', '')")
    hlas(conn, 7, 999, 20, 1, "2026-06-01 10:00", nazev="Název z hlasování")

    assert h._hlasovani_k_tisku(conn, 999)["nazev"] == "Název z hlasování"


@pg
def test_vic_kroku_k_jednomu_hlasovani(conn):
    tisk(conn, 231, NAZEV_231)
    hlas(conn, 10, 231, 34, 300, "2026-10-24 05:00", krok=1)
    krok_historie(conn, 602, 231, "Prezident", "souhlas", 10)
    krok_historie(conn, 601, 231, "Odesíláno do Senátu", "souhlas", 10)

    out = h._hlasovani_k_tisku(conn, 231)

    # jeden řádek hlasování (žádné násobení přes kroky), krok z řádku s nižším id_hist
    assert out["celkem"] == 1
    assert [(r["id_hlasovani"], r["krok"]) for r in out["hlasovani"]] == [(10, "Odesíláno do Senátu / souhlas")]


@pg
def test_razeni_datum_cislo_id(conn):
    tisk(conn, 231, NAZEV_231)
    hlas(conn, 30, 231, 35, 2, "2026-10-25 09:00")
    hlas(conn, 22, 231, 34, 5, "2026-10-24 10:00")
    hlas(conn, 21, 231, 33, 5, "2026-10-24 10:00")
    hlas(conn, 20, 231, 34, 7, "2026-10-24 10:00")
    hlas(conn, 40, 231, 34, 1, "2026-10-23 18:00")

    ids = [r["id_hlasovani"] for r in h._hlasovani_k_tisku(conn, 231)["hlasovani"]]

    assert ids == [40, 21, 22, 20, 30]


@pg
def test_strankovani(conn):
    tisk(conn, 231, NAZEV_231)
    for i in range(5):
        hlas(conn, 100 + i, 231, 34, i + 1, f"2026-10-24 10:0{i}")

    prvni = h._hlasovani_k_tisku(conn, 231, limit=2)
    posledni = h._hlasovani_k_tisku(conn, 231, limit=2, offset=4)

    assert (prvni["celkem"], prvni["offset"], prvni["pocet"], prvni["dalsi_offset"]) == (5, 0, 2, 2)
    assert [r["id_hlasovani"] for r in prvni["hlasovani"]] == [100, 101]
    assert (posledni["celkem"], posledni["offset"], posledni["pocet"], posledni["dalsi_offset"]) == (5, 4, 1, None)
    assert [r["id_hlasovani"] for r in posledni["hlasovani"]] == [104]


@pg
def test_limit_nad_strop_se_orizne(conn):
    tisk(conn, 231, NAZEV_231)
    n = h.MAX_LIMIT_HLASOVANI + 5
    for i in range(n):
        hlas(conn, 1000 + i, 231, 34, i + 1, "2026-10-24 10:00")

    out = h._hlasovani_k_tisku(conn, 231, limit=10_000)

    assert out["celkem"] == n
    assert out["pocet"] == h.MAX_LIMIT_HLASOVANI
    assert out["dalsi_offset"] == h.MAX_LIMIT_HLASOVANI


@pg
def test_vychozi_limit_50(conn):
    tisk(conn, 231, NAZEV_231)
    for i in range(55):
        hlas(conn, 1000 + i, 231, 34, i + 1, "2026-10-24 10:00")

    assert h._hlasovani_k_tisku(conn, 231)["pocet"] == 50


@pg
def test_sledovany_tisk_bez_hlasovani(conn):
    tisk(conn, 88, "Novela z. o státní sociální podpoře")

    out = h._hlasovani_k_tisku(conn, 88)

    assert out["hlasovani"] == []
    assert out["celkem"] == 0 and out["pocet"] == 0 and out["dalsi_offset"] is None
    assert out["nazev"] == "Novela z. o státní sociální podpoře"
    assert out["poznamka"]


@pg
def test_tisk_jen_v_hlasovani_ma_nazev_z_hlasovani(conn):
    # varianty názvu s „**“ na konci i uprostřed místo mezery: vybere se ta bez hvězdiček
    hlas(conn, 7, 999, 20, 1, "2026-06-01 10:00", nazev="Vl.n.z. o něčem**")
    hlas(conn, 8, 999, 20, 2, "2026-06-01 10:01", nazev="Vl.n.z. o**něčem")
    hlas(conn, 9, 999, 20, 3, "2026-06-01 10:02", nazev="Vl.n.z. o něčem")

    out = h._hlasovani_k_tisku(conn, 999)

    assert out["celkem"] == 3
    assert out["nazev"] == "Vl.n.z. o něčem"


@pg
def test_neznamy_tisk_je_valueerror(conn):
    tisk(conn, 231, NAZEV_231)

    with pytest.raises(ValueError, match="Tisk 12345 v 10. období nesleduji"):
        h._hlasovani_k_tisku(conn, 12345)


@pg
def test_chybejici_tabulka_je_citelna_chyba(conn):
    tisk(conn, 231, NAZEV_231)
    conn.execute("DROP TABLE hlasovani")
    # jen dočasné schéma, ať tabulku nenajde ani v public
    conn.execute(f"SET LOCAL search_path TO {SCHEMA}")

    with pytest.raises(ValueError, match="hlasovani"):
        h._hlasovani_k_tisku(conn, 231)


# ---------------------------------------------------------------- get_hlasovani

def _detail_s_kluby(conn):
    tisk(conn, 231, NAZEV_231)
    hlas(conn, 1000001, 231, 34, 287, "2026-10-24 04:39", vysledek="R", pro=81, proti=96, zdrzel=0, nehlasoval=0,
         prihlaseno=177, kvorum=89, krok=1)
    krok_historie(conn, 500, 231, "Odesíláno do Senátu", "souhlas", 1000001)
    klub(conn, 1000001, "ODS", 23, 0, 0, 11)
    klub(conn, 1000001, "ANO2011", 0, 69, 0, 11)
    klub(conn, 1000001, "TOP09", 7, 0, 0, 2)


@pg
def test_get_hlasovani_plny_detail(steno):
    _detail_s_kluby(steno)

    out = h._get_hlasovani(steno, 1000001)

    assert out == {
        "id_hlasovani": 1000001, "ct": 231, "nazev": NAZEV_231, "url_web": "https://cosepece.cz/tisk/231",
        "schuze": 34, "cislo": 287, "datum": "2026-10-24 04:39", "vysledek": "zamítnuto",
        "pro": 81, "proti": 96, "zdrzel": 0, "nehlasoval": 0, "prihlaseno": 177, "kvorum": 89,
        "krok": "Odesíláno do Senátu / souhlas", "url_psp": "https://www.psp.cz/sqw/hlasy.sqw?g=1000001",
        "kluby": [{"klub": "ANO2011", "pro": 0, "proti": 69, "zdrzel": 0, "nepritomen": 11},
                  {"klub": "ODS", "pro": 23, "proti": 0, "zdrzel": 0, "nepritomen": 11},
                  {"klub": "TOP09", "pro": 7, "proti": 0, "zdrzel": 0, "nepritomen": 2}],
        "projevy": [], "projevu_celkem": 0, "poslanci": [],
    }


@pg
def test_get_hlasovani_hlasy_poslancu(steno):
    """Díra 9 auditu: hlasy jednotlivých poslanců se jménem ze steno.osoba, klubem a hlasem textem."""
    _detail_s_kluby(steno)
    for id_osoba, jmeno, prijmeni in ((9001, "Jana", "Zelená"), (9002, "Adam", "Bílý")):
        steno.execute("INSERT INTO steno.osoba (id_osoba, jmeno, prijmeni) VALUES (%s, %s, %s) "
                      "ON CONFLICT (id_osoba) DO NOTHING", (id_osoba, jmeno, prijmeni))
    for id_osoba, klub_p, kod in ((9001, "ODS", "A"), (9002, "ANO2011", "B"), (9003, None, "M")):
        steno.execute("INSERT INTO hlasovani_poslanci VALUES (1000001, %s, %s, %s)", (id_osoba, klub_p, kod))

    out = h._get_hlasovani(steno, 1000001)

    assert out["poslanci"] == [
        {"id_osoba": 9002, "jmeno": "Adam Bílý", "klub": "ANO2011", "hlas": "proti"},
        {"id_osoba": 9001, "jmeno": "Jana Zelená", "klub": "ODS", "hlas": "pro"},
        {"id_osoba": 9003, "jmeno": None, "klub": None, "hlas": "omluven"},
    ]


@pg
def test_get_hlasovani_bez_tabulky_hlasu_poslancu(conn):
    _detail_s_kluby(conn)
    conn.execute("DROP TABLE hlasovani_poslanci")
    conn.execute(f"SET LOCAL search_path TO {SCHEMA}")

    assert h._get_hlasovani(conn, 1000001)["poslanci"] == []


@pg
def test_nesparovane_hlasovani(steno):
    """Hlasování bez tisku (web ho ukládá s ct 0): detail ano, ale bez tisku; hlasovani_k_tisku(0) ne."""
    hlas(steno, 1000020, 0, 30, 1, "2026-09-01 10:00", nazev="Pořad schůze")

    out = h._get_hlasovani(steno, 1000020)

    assert out["ct"] is None and out["url_web"] is None and out["nazev"] == "Pořad schůze"
    assert "nepodařilo spárovat" in out["poznamka"]
    with pytest.raises(ValueError, match="nesleduji"):
        h._hlasovani_k_tisku(steno, 0)


def test_hlasy_poslancu_nejhorsi_pripad_pod_60000_znaku():
    # 200 poslanců s nejdelším hlasem, dlouhým jménem a klubem, 50 projevů, 10 klubů
    poslanci = [{"id_osoba": 999999, "jmeno": "Ž" * 40, "klub": "Ž" * 40, "hlas": max(h.HLAS.values(), key=len)}] * 200
    projevy = [{"klic": "10/999/9999/99", "datum": "2026-12-31", "recnik": "Ž" * 120}] * h.MAX_PROJEVU
    kluby = [{"klub": "Ž" * 40, "pro": 200, "proti": 200, "zdrzel": 200, "nepritomen": 200}] * 10
    out = {"id_hlasovani": 999999, "ct": 99999, "nazev": "Ř" * 255, "url_web": "https://cosepece.cz/tisk/99999",
           "krok": "Ž" * 243, "kluby": kluby, "projevy": projevy, "projevu_celkem": 999, "poslanci": poslanci}
    assert _velikost(out) < 60000


@pg
def test_get_hlasovani_nazev_z_hlasovani_pro_nesledovany_tisk(steno):
    hlas(steno, 1000007, 999, 20, 1, "2026-06-01 10:00", nazev="Vl.n.z. o něčem**")
    hlas(steno, 1000009, 999, 20, 3, "2026-06-01 10:02", nazev="Vl.n.z. o něčem")

    out = h._get_hlasovani(steno, 1000007)

    assert out["ct"] == 999 and out["nazev"] == "Vl.n.z. o něčem" and out["kluby"] == []


@pg
def test_get_hlasovani_projevy(steno):
    tisk(steno, 231, NAZEV_231)
    hlas(steno, 1000001, 231, 34, 287, "2026-10-24 04:39")
    hlas(steno, 1000002, 231, 34, 288, "2026-10-24 04:40")
    # řazení podle schůze a pořadí, ne podle turn/aname
    projev(steno, 9991, 40, 2, 5, [1000001], recnik="Poslanec Druhý")
    projev(steno, 9990, 90, 9, 7, [1000001, 1000002], recnik="Poslanec První")
    projev(steno, 9990, 10, 1, 3, [1000002, 1000001], recnik="Poslankyně Nultá")
    # nepatří: zrušený, jiné období, jiné hlasování, bez hlasování
    projev(steno, 9990, 11, 1, 4, [1000001], zruseno=True)
    projev(steno, 9990, 12, 1, 5, [1000001], obdobi=9)
    projev(steno, 9990, 13, 1, 6, [1000002])
    projev(steno, 9990, 14, 1, 8, None)

    out = h._get_hlasovani(steno, 1000001)

    assert out["projevu_celkem"] == 3
    assert [(p["klic"], p["recnik"]) for p in out["projevy"]] == [
        ("10/9990/10/1", "Poslankyně Nultá"), ("10/9990/90/9", "Poslanec První"),
        ("10/9991/40/2", "Poslanec Druhý")]
    assert out["projevy"][0]["datum"] == "2026-10-24"
    assert "poznamka" not in out


@pg
def test_get_hlasovani_projevy_nejdriv_schuze_hlasovani(steno):
    tisk(steno, 231, NAZEV_231)
    # schůze se překrývají: hlasování na 35. schůzi, projevy 34. schůze s dřívějším i pozdějším datem
    hlas(steno, 1000001, 231, 9992, 1, "2026-10-14 10:00")
    projev(steno, 9991, 1, 1, 1, [1000001], recnik="Dřívější cizí schůze", datum="2026-10-10")
    projev(steno, 9991, 2, 1, 2, [1000001], recnik="Pozdější cizí schůze", datum="2026-10-24")
    projev(steno, 9992, 3, 1, 1, [1000001], recnik="Schůze hlasování", datum="2026-10-14")

    out = h._get_hlasovani(steno, 1000001)

    assert [p["recnik"] for p in out["projevy"]] == [
        "Schůze hlasování", "Dřívější cizí schůze", "Pozdější cizí schůze"]


@pg
def test_get_hlasovani_projevy_se_orezou_na_50(steno):
    tisk(steno, 231, NAZEV_231)
    hlas(steno, 1000001, 231, 34, 287, "2026-10-24 04:39")
    for i in range(h.MAX_PROJEVU + 3):
        projev(steno, 9990, 100 + i, 1, i, [1000001])

    out = h._get_hlasovani(steno, 1000001)

    assert out["projevu_celkem"] == h.MAX_PROJEVU + 3
    assert len(out["projevy"]) == h.MAX_PROJEVU
    assert out["projevy"][0]["klic"] == "10/9990/100/1"


@pg
def test_get_hlasovani_bez_tabulky_projevu(conn, monkeypatch):
    tisk(conn, 231, NAZEV_231)
    hlas(conn, 1000001, 231, 34, 287, "2026-10-24 04:39")
    # skutečnou tabulku nechat být: nástroj se nasměruje na neexistující
    monkeypatch.setattr(h, "PROJEVY_TABULKA", "steno.neexistujici_tabulka")

    out = h._get_hlasovani(conn, 1000001)

    assert out["projevy"] == [] and out["projevu_celkem"] == 0
    assert out["poznamka"]
    assert out["ct"] == 231


@pg
def test_get_hlasovani_neznamy_id_je_valueerror(conn):
    tisk(conn, 231, NAZEV_231)
    hlas(conn, 1000001, 231, 34, 287, "2026-10-24 04:39")

    with pytest.raises(ValueError, match=r"Hlasování 1 neznám.*hlasovani_k_tisku\(ct\)"):
        h._get_hlasovani(conn, 1)


@pg
def test_get_hlasovani_chybejici_tabulka_je_citelna_chyba(conn):
    conn.execute("DROP TABLE hlasovani_kluby")
    conn.execute(f"SET LOCAL search_path TO {SCHEMA}")

    with pytest.raises(ValueError, match="hlasovani_kluby"):
        h._get_hlasovani(conn, 1000001)


@pg
def test_get_hlasovani_nazev_tisku_null_vezme_nazev_z_hlasovani(steno):
    steno.execute("INSERT INTO tisky (id_tisk, ct, druh, typ_navrhu, nazev) VALUES (1999, 999, 1, 'vládní', NULL)")
    hlas(steno, 1000001, 999, 20, 1, "2026-06-01 10:00", nazev="Název z hlasování")

    assert h._get_hlasovani(steno, 1000001)["nazev"] == "Název z hlasování"


# ---------------------------------------------------------------- bez databáze

def _velikost(obj) -> int:
    """Délka odpovědi tak, jak ji měří mcp_server._call."""
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str))


def test_nejhorsi_pripad_se_vejde_pod_54000_znaku():
    # řádek s nejdelšími hodnotami podle schématu webu: šestimístné id, trojciferné počty, datum 16 znaků,
    # krok „stav / akce“ = 120 + 3 + 120 znaků (kroky.stav a kroky.akce jsou varchar(120)), 10 klubů
    # (vedle „Nezařaz“ i „Nezařazení“) s trojmístnými počty; názvy klubů jsou skutečné (sloupec připouští 40 znaků)
    krok = "Ž" * 120 + " / " + "Ž" * 120
    radek_db = dict(id_hlasovani=999999, schuze=999, cislo=9999, datum="2026-12-31 23:59", vysledek="R",
                    pro=200, proti=200, zdrzel=200, nehlasoval=200, prihlaseno=200, kvorum=200, krok=krok)
    kluby = {k: [200, 200, 200, 200]
             for k in ("ANO2011", "MS", "SPD", "STAN", "Piráti", "TOP09", "ODS", "KDU-ČSL", "Nezařaz", "Nezařazení")}
    radek = h._radek_hlasovani(radek_db, kluby)

    odpoved = h._odpoved(99999, "Ř" * 255, 99999, 99999, [radek] * h.MAX_LIMIT_HLASOVANI)

    assert odpoved["pocet"] == h.MAX_LIMIT_HLASOVANI
    assert _velikost(odpoved) <= 54000
    # strop není zbytečně nízký: o řádek víc by limit překročilo
    assert _velikost(h._odpoved(99999, "Ř" * 255, 99999, 99999, [radek] * (h.MAX_LIMIT_HLASOVANI + 1))) > 54000


def test_nastroj_je_registrovany_jen_pro_cteni():
    from hlidac_rag import mcp_server

    nastroje = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}

    assert "hlasovani_k_tisku" in nastroje
    t = nastroje["hlasovani_k_tisku"]
    assert t.annotations.read_only_hint is True and t.annotations.open_world_hint is False
    assert f"nejvýš {h.MAX_LIMIT_HLASOVANI}" in t.description


def test_get_hlasovani_je_registrovany_jen_pro_cteni():
    from hlidac_rag import mcp_server

    nastroje = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}

    assert "get_hlasovani" in nastroje
    t = nastroje["get_hlasovani"]
    assert t.annotations.read_only_hint is True and t.annotations.open_world_hint is False
    assert list(t.parameters["properties"]) == ["id_hlasovani"]


# ---------------------------------------------------------------- klíčová hlasování, význam kroku, projevy (#271)

def _krok(conn, id_hist: int, ct: int, datum: str, typ_stavu: int, akce_id: int, stav: str, akce: str,
          id_hlasovani: int | None = None) -> None:
    conn.execute("""INSERT INTO kroky (id_hist, id_tisk, ct, datum, typ_stavu, stav, akce_id, akce, id_hlasovani)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                 (id_hist, 1000 + ct, ct, datum, typ_stavu, stav, akce_id, akce, id_hlasovani))


def _tisk_76(conn):
    """Zákon zamítnutý Senátem, přehlasovaný, vetovaný a znovu přehlasovaný; jako tisk 76: přehlasování Senátu
    je s krokem spojené (88449), přehlasování veta ne (88666, v datech psp.cz krok bez hlasování)."""
    tisk(conn, 76, "Návrh zákona o státních zaměstnancích")
    hlas(conn, 86571, 76, 6, 3, "2026-01-29 12:27")
    hlas(conn, 87958, 76, 24, 117, "2026-06-26 13:39", krok=1)
    hlas(conn, 88448, 76, 30, 31, "2026-09-08 19:26", prihlaseno=179, kvorum=90)
    hlas(conn, 88449, 76, 30, 32, "2026-09-08 20:26", krok=1, pro=104, proti=68, prihlaseno=173, kvorum=101)
    hlas(conn, 88666, 76, 35, 4, "2026-10-14 14:06", pro=104, proti=66, prihlaseno=173, kvorum=101)
    _krok(conn, 1, 76, "2026-06-26", 11, 1, "Odesíláno do Senátu", "souhlas", 87958)
    _krok(conn, 2, 76, "2026-07-10", 12, 3, "Senát", "doručen")
    _krok(conn, 3, 76, "2026-08-24", 14, 27, "Sněmovna (Senát)", "zamítnut")
    _krok(conn, 4, 76, "2026-09-08", 8, 20, "Prezident", "setrváno", 88449)
    _krok(conn, 5, 76, "2026-09-17", 13, 7, "Sněmovna (prezident)", "nepodepsal")
    _krok(conn, 6, 76, "2026-10-14", 10, 20, "Sbírka zákonů", "setrváno")


@pg
def test_klicova_hlasovani_jsou_na_kazde_strance_s_vyznamem(conn):
    _tisk_76(conn)

    prvni = h._hlasovani_k_tisku(conn, 76, limit=1)                 # stránka s jediným, nejstarším hlasováním

    assert [r["id_hlasovani"] for r in prvni["hlasovani"]] == [86571] and prvni["dalsi_offset"] == 1
    klicova = {k["id_hlasovani"]: k for k in prvni["klicova"]}
    assert list(klicova) == [87958, 88449, 88666]
    assert klicova[87958]["krok"] == "Odesíláno do Senátu / souhlas" and "vyznam" not in klicova[87958]
    # krok se jmenuje „Prezident / setrváno“, ale je to přehlasování Senátu
    assert klicova[88449]["krok"] == "Prezident / setrváno"
    assert klicova[88449]["vyznam"] == "Sněmovna přehlasovala Senát: setrvala na původním znění návrhu"
    assert (klicova[88449]["pro"], klicova[88449]["proti"], klicova[88449]["kvorum"]) == (104, 68, 101)
    assert "vyznam_odhad" not in klicova[88449]
    # přehlasování veta psp.cz s krokem nespojuje: určí se podle dne a kvóra 101 a je to přiznané
    assert klicova[88666]["krok"] is None and klicova[88666]["vyznam_odhad"] is True
    assert klicova[88666]["vyznam"] == "Sněmovna přehlasovala veto prezidenta: setrvala na vráceném zákonu"
    assert h._hlasovani_k_tisku(conn, 76, limit=1, offset=4)["klicova"] == prvni["klicova"]
    # řádky stránky zůstávají beze změny (strop 70 řádků je spočítaný na jejich tvar)
    assert "vyznam" not in prvni["hlasovani"][0] and "projev" not in prvni["hlasovani"][0]


@pg
def test_odhad_vyznamu_jen_kdyz_je_jednoznacny(conn):
    tisk(conn, 163, "Novela z. o cenách")
    _krok(conn, 1, 163, "2026-04-15", 12, 3, "Senát", "doručen")
    _krok(conn, 2, 163, "2026-04-22", 14, 27, "Sněmovna (Senát)", "zamítnut")
    _krok(conn, 3, 163, "2026-04-24", 8, 20, "Prezident", "setrváno")
    hlas(conn, 87297, 163, 14, 193, "2026-04-24 14:28", pro=102, proti=45, prihlaseno=147, kvorum=101)
    hlas(conn, 87298, 163, 14, 194, "2026-04-24 14:30", prihlaseno=145, kvorum=73)
    assert [(k["id_hlasovani"], k.get("vyznam_odhad")) for k in h._hlasovani_k_tisku(conn, 163)["klicova"]] == [
        (87297, True)]
    assert h._get_hlasovani(conn, 87297)["vyznam"].startswith("Sněmovna přehlasovala Senát")
    assert "vyznam" not in h._get_hlasovani(conn, 87298)
    # druhé hlasování téhož dne s kvórem 101: není jasné, které to bylo, nic se netvrdí
    hlas(conn, 87299, 163, 14, 195, "2026-04-24 14:40", prihlaseno=150, kvorum=101)
    assert "klicova" not in h._hlasovani_k_tisku(conn, 163)


@pg
def test_odhad_vyznamu_nebere_zamitnute_ani_bezne_kvorum(conn):
    tisk(conn, 163, "Novela z. o cenách")
    _krok(conn, 1, 163, "2026-04-15", 12, 3, "Senát", "doručen")
    _krok(conn, 2, 163, "2026-04-22", 14, 27, "Sněmovna (Senát)", "zamítnut")
    _krok(conn, 3, 163, "2026-04-24", 8, 20, "Prezident", "setrváno")
    hlas(conn, 1, 163, 14, 1, "2026-04-24 14:00", vysledek="R", prihlaseno=147, kvorum=101)      # nepřijato
    hlas(conn, 2, 163, 14, 2, "2026-04-24 14:10", prihlaseno=200, kvorum=101)      # polovina přihlášených + 1
    hlas(conn, 3, 163, 14, 3, "2026-04-23 14:10", prihlaseno=147, kvorum=101)      # jiný den
    assert "klicova" not in h._hlasovani_k_tisku(conn, 163)


@pg
def test_projevy_rikaji_kde_zaznelo_o_cem_se_hlasuje(steno):
    tisk(steno, 231, NAZEV_231)
    for i, cislo in enumerate((285, 286, 287, 288)):
        hlas(steno, 88874 + i, 231, 34, cislo, f"2026-10-24 04:3{i}")
    hlas(steno, 88900, 231, 34, 300, "2026-10-24 05:00")                       # bez projevu
    projev(steno, 34, 477, 11, 100, [88874, 88875, 88876, 88877])
    projev(steno, 34, 480, 2, 200, [88876])                                    # pozdější zmínka
    projev(steno, 35, 1, 1, 50, [88876], datum="2026-10-20")                   # jiná schůze, i když dřív
    projev(steno, 34, 470, 1, 90, [88874], zruseno=True)

    out = h._hlasovani_k_tisku(steno, 231)

    assert out["projevy"] == {"10/34/477/11": [285, 286, 287, 288]}
    assert h._hlasovani_k_tisku(steno, 231, limit=1, offset=4).get("projevy") is None


def test_nejhorsi_pripad_s_klicovymi_a_projevy_se_vejde_do_limitu_odpovedi():
    # k nejhorší stránce (test výše, do 54 000 znaků) nejhorší klíčová hlasování a jeden projev na každé hlasování
    krok = "Ž" * 120 + " / " + "Ž" * 120
    radek_db = dict(id_hlasovani=999999, schuze=999, cislo=9999, datum="2026-12-31 23:59", vysledek="R",
                    pro=200, proti=200, zdrzel=200, nehlasoval=200, prihlaseno=200, kvorum=200, krok=krok)
    kluby = {k: [200, 200, 200, 200]
             for k in ("ANO2011", "MS", "SPD", "STAN", "Piráti", "TOP09", "ODS", "KDU-ČSL", "Nezařaz", "Nezařazení")}
    radky = [h._radek_hlasovani(radek_db, kluby)] * h.MAX_LIMIT_HLASOVANI
    klicove = {"id_hlasovani": 999999, "schuze": 999, "cislo": 9999, "datum": "2026-12-31 23:59",
               "vysledek": "zamítnuto", "pro": 200, "proti": 200, "kvorum": 200, "krok": krok[:h.MAX_KROK_KLICOVE],
               "vyznam": "Sněmovna přehlasovala veto prezidenta: setrvala na vráceném zákonu", "vyznam_odhad": True}
    projevy = {f"10/999/9999/{900 + i}": [9999] for i in range(h.MAX_LIMIT_HLASOVANI)}

    odpoved = h._odpoved(99999, "Ř" * 255, 99999, 99999, radky, [klicove] * h.MAX_KLICOVYCH, projevy)

    assert _velikost(odpoved) < 59000          # limit odpovědi serveru je 60 000 znaků


# ---------------------------------------------------------------- zaznelo: co řekl předsedající před hlasováním (#271)
# Texty jsou zkrácené skutečné projevy (MCP get_projev 21. 12. 2026). Chat dvakrát vydal za hlasování o zamítnutí
# tisku 231 jiné hlasování (č. 273 a 283), protože data neříkají, o čem se hlasovalo.

PROJEV_477 = (
    "Budeme hlasovat o otevření, znovuotevření rozpravy.\n\nZahajuji hlasování. Kdo je pro? Kdo je proti?\n\n"
    "Hlasování číslo 285, přihlášeno 177 poslanců, pro 81, proti 96. Návrh byl zamítnut.\n\n"
    "Nyní tedy nebyl zájem o závěrečná slova, takže budeme hlasovat o návrzích – nejprve na vrácení předloženého "
    "návrhu navrhovateli k dopracování, což navrhl pan poslanec Baxa a přidal se pan poslanec Hladík.\n\n"
    "Takže kdo je pro vrácení předloženého návrhu navrhovateli k dopracování? Zahajuji hlasování. Kdo je pro? "
    "Kdo je proti?\n\nHlasování číslo 286, přihlášeno 177 poslanců, pro 81, proti 96. Návrh byl zamítnut.\n\n"
    "Mám tady další návrh na zamítnutí předloženého návrhu, podal ho pan poslanec Jakob a pan poslanec Hladík také.\n\n"
    "Kdo je pro zamítnutí předloženého návrhu? Zahajuji hlasování. Kdo je proti?\n\n"
    "Hlasování číslo 287, přihlášeno 177 poslanců, pro 81, proti 96. Návrh byl zamítnut. ***")
PROJEV_426 = (
    "Takže přistoupíme k hlasování o protinávrzích.\n\nPan poslanec Benda nejprve navrhuje, aby pevné hlasování bylo "
    "po vyčerpání všech vystoupení, nejdříve však 6. 11. ve 12 hodin. Zahajuji hlasování. Kdo s tím souhlasí? "
    "Hlasujte pro... (Potíže s hlasovacím zařízením.) No, ono to nejde asi. Jde to. Kdo je pro? Tak zmatečné "
    "hlasování (číslo 273).\n\nTakže prosím vás, hlasujeme návrh pana poslance Bendy.\n\n"
    "Tak hlasování číslo 274, přihlášeno 152 poslanců, pro 46, proti 98. Tento protinávrh byl zamítnut.")
PROJEV_470 = (
    "Takže námitka proti postupu předsedajícího, tedy proti – tím byl předsedající, pan místopředseda Barták.\n\n"
    "Zahajuji hlasování. Kdo je pro námitku? Kdo je proti námitce?\n\n"
    "Hlasování číslo 283, přihlášeno 142 poslanců, proti 47... Pardon, 140 poslanců, pro 47, proti 93. Návrh byl zamítnut.")


def test_zaznelo_rekne_ktere_hlasovani_bylo_o_zamitnuti():
    z287 = h._zaznelo(PROJEV_477, 287)
    assert z287.startswith("Mám tady další návrh na zamítnutí předloženého návrhu") and "Kdo je pro zamítnutí" in z287
    assert "Zahajuji hlasování" not in z287 and "Návrh byl zamítnut" not in z287      # ne výsledek jiného hlasování
    assert "vrácení předloženého návrhu navrhovateli k dopracování" in h._zaznelo(PROJEV_477, 286)
    assert "zamítnutí" not in h._zaznelo(PROJEV_477, 286)
    assert h._zaznelo(PROJEV_477, 285) == "Budeme hlasovat o otevření, znovuotevření rozpravy."
    # hlasování, která chat za zamítnutí vydal: úryvek říká, že šlo o pevný čas a o námitku
    z273 = h._zaznelo(PROJEV_426, 273)
    assert "pevné hlasování" in z273 and "zmatečné" in z273 and len(z273) <= h.MAX_ZAZNELO + 1
    dlouhy = "Omluvy. " * 80 + "Padl zde návrh na zkrácení lhůty pro třetí čtení na 7 dní.\n\nHlasování číslo 3, pro 77."
    z3 = h._zaznelo(dlouhy, 3)        # dlouhý úvod (omluvy): bere se konec, od začátku věty
    assert z3.startswith("…Omluvy.") and z3.endswith("na 7 dní.") and len(z3) <= h.MAX_ZAZNELO + 1
    assert h._zaznelo(PROJEV_470, 283).startswith("Takže námitka proti postupu předsedajícího")
    assert "návrh pana poslance Bendy" in h._zaznelo(PROJEV_426, 274)


def test_zaznelo_radeji_nic_nez_cizi_vysledek():
    assert h._zaznelo(PROJEV_477, 999) is None and h._zaznelo(None, 1) is None and h._zaznelo("", 1) is None
    # předchozí ohlášení ve stejném odstavci: úryvek by začínal výsledkem jiného hlasování
    assert h._zaznelo("Hlasování číslo 1, pro 5. Návrh byl zamítnut. Teď návrh na zamítnutí. Hlasování číslo 2, pro 9.", 2) is None
    assert h._zaznelo("Kdo je pro? Kdo je proti?\n\nHlasování číslo 5, pro 1.", 5) is None       # jen vata
    assert h._zaznelo("Hlasování číslo 12 bylo zmatečné.", 1) is None                           # 12 není 1


@pg
def test_zaznelo_jen_na_pozadani_a_s_mensi_strankou(steno):
    tisk(steno, 231, NAZEV_231)
    for i, cislo in enumerate((285, 286, 287)):
        hlas(steno, 88874 + i, 231, 34, cislo, f"2026-10-24 04:3{i}", vysledek="R")
    projev(steno, 34, 477, 11, 100, [88874, 88875, 88876])
    steno.execute("UPDATE steno.projev SET text = %s WHERE schuze = 34 AND turn = 477", (PROJEV_477,))

    bez = h._hlasovani_k_tisku(steno, 231)
    se = h._hlasovani_k_tisku(steno, 231, zaznelo=True)

    assert "zaznelo" not in bez and bez["projevy"] == {"10/34/477/11": [285, 286, 287]}
    assert list(se["zaznelo"]) == ["285", "286", "287"] and "zamítnutí" in se["zaznelo"]["287"]
    assert se["hlasovani"] == bez["hlasovani"]                      # řádky se nemění
    for i in range(50):
        hlas(steno, 90000 + i, 231, 35, i + 1, "2026-11-01 10:00")
    assert h._hlasovani_k_tisku(steno, 231, limit=70)["pocet"] == 53
    assert h._hlasovani_k_tisku(steno, 231, limit=70, zaznelo=True)["pocet"] == h.MAX_LIMIT_SE_ZAZNELO


def test_nejhorsi_pripad_se_zaznelo_se_vejde_do_limitu_odpovedi():
    krok = "Ž" * 120 + " / " + "Ž" * 120
    radek_db = dict(id_hlasovani=999999, schuze=999, cislo=9999, datum="2026-12-31 23:59", vysledek="R",
                    pro=200, proti=200, zdrzel=200, nehlasoval=200, prihlaseno=200, kvorum=200, krok=krok)
    kluby = {k: [200, 200, 200, 200]
             for k in ("ANO2011", "MS", "SPD", "STAN", "Piráti", "TOP09", "ODS", "KDU-ČSL", "Nezařaz", "Nezařazení")}
    n = h.MAX_LIMIT_SE_ZAZNELO
    klicove = {"id_hlasovani": 999999, "schuze": 999, "cislo": 9999, "datum": "2026-12-31 23:59",
               "vysledek": "zamítnuto", "pro": 200, "proti": 200, "kvorum": 200, "krok": krok[:h.MAX_KROK_KLICOVE],
               "vyznam": "Sněmovna přehlasovala veto prezidenta: setrvala na vráceném zákonu", "vyznam_odhad": True}
    odpoved = h._odpoved(99999, "Ř" * 255, 99999, 99999, [h._radek_hlasovani(radek_db, kluby)] * n,
                         [klicove] * h.MAX_KLICOVYCH, {f"10/999/9999/{900 + i}": [9999] for i in range(n)},
                         {str(9000 + i): "…" + '"' * h.MAX_ZAZNELO for i in range(n)})   # uvozovky se v JSON zdvojí
    assert _velikost(odpoved) < 59000
