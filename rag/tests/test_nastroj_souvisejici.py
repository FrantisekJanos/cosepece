"""Testy nástroje souvisejici_k_bodu (hlidac_rag.nastroje.souvisejici).

Čisté funkce (slovník názvů zákonů, fráze názvu, slova bodu) se testují bez databáze. Logika nad databází běží nad
PostgreSQL (bez DATABASE_URL se přeskočí): tabulky PHP webu si test vytvoří ve vlastním schématu, texty a projevy
vloží do schémat texty a steno a úseky zaindexuje falešným klientem embeddingů.
"""
from __future__ import annotations

import json
import math
import os

import pytest

from hlidac_rag import tools
from hlidac_rag.embed import hledani
from hlidac_rag.nastroje import souvisejici as s

NAZEV_376 = ("Vládní návrh zákona, kterým se mění zákon č. 40/2009 Sb., trestní zákoník, ve znění pozdějších předpisů, "
             "zákon č. 141/1961 Sb., o trestním řízení soudním (trestní řád), ve znění pozdějších předpisů, a další "
             "související zákony")
NAZEV_322 = "Vládní návrh zákona, kterým se mění zákon č. 115/2001 Sb., o podpoře sportu, ve znění pozdějších předpisů"
NAZEV_67 = ("Návrh poslanců Jana Nováka a dalších na vydání zákona, kterým se mění zákon č. 283/2021 Sb., stavební "
            "zákon, ve znění pozdějších předpisů")
NAZEV_24 = "Návrh poslanců na vydání zákona, kterým se mění zákon č. 128/2000 Sb., o obcích (obecní zřízení), ve znění"


# ---------------------------------------------------------------- slovník názvů zákonů

def test_slovnik_zakonu_z_nazvu_tisku():
    sl = s.slovnik_zakonu([NAZEV_376, NAZEV_322, NAZEV_67, NAZEV_24, None, ""])
    assert sl["40/2009"] == ["trestní zákoník"]
    assert sl["115/2001"] == ["o podpoře sportu"]
    assert sl["283/2021"] == ["stavební zákon"]
    assert sl["128/2000"] == ["o obcích"]


def test_slovnik_zakonu_kratky_nazev_v_zavorce_patri_svemu_cislu():
    """„(trestní řád)“ je krátký název zákona 141/1961, ne zákona 40/2009 jmenovaného dřív v téže větě."""
    sl = s.slovnik_zakonu([NAZEV_376])
    assert sl["141/1961"] == ["o trestním řízení soudním", "trestní řád"]
    assert "trestní řád" not in sl["40/2009"]


def test_slovnik_zakonu_vynecha_co_neni_nazev():
    sl = s.slovnik_zakonu(["Vládní návrh zákona, kterým se mění zákon č. 1/2000 Sb., ve znění pozdějších předpisů, "
                           "a zákon č. 2/2000 Sb., kterým se mění některé zákony"])
    assert sl == {}


def test_slovnik_zakonu_nejcastejsi_nazev_prvni():
    sl = s.slovnik_zakonu([NAZEV_322, NAZEV_322,
                           "Návrh zákona, kterým se mění zákon č. 115/2001 Sb., o podpoře sportů, ve znění"])
    assert sl["115/2001"] == ["o podpoře sportu", "o podpoře sportů"]


# ---------------------------------------------------------------- fráze názvu zákona

def test_fraze_zakona_sklonovani():
    """Slova od 5 znaků se zkrátí o koncovku a hledají se jako předpona: „trestního zákona“ najde trestní zákoník."""
    assert s.fraze_zakona("trestní zákoník") == "trest:* <-> zakon:*"
    assert s.fraze_zakona("stavební zákon") == "staveb:* <-> zako:*"
    assert s.fraze_zakona("občanský soudní řád") == "obcans:* <-> soudn:* <-> (rad | radu | radem)"


def test_fraze_zakona_kratky_nazev_s_radem_se_hleda_bez_slova_zakon():
    """„trestní řád“ má jediné delší slovo, ale je to celý krátký název zákona: nikdo nepíše „zákon trestní řád“.
    Slovo řád se hledá ve tvarech řád, řádu, řádem; „rada“ a „rady“ k němu nepatří."""
    assert s.fraze_zakona("trestní řád") == "trest:* <-> (rad | radu | radem)"
    assert s.fraze_zakona("daňový řád") == "danov:* <-> (rad | radu | radem)"


def test_fraze_zakona_bez_uvodni_predlozky():
    """Název „o podpoře sportu“ se v bodu najde i jako „podpory sportu“: úvodní předložka do fráze nepatří."""
    assert s.fraze_zakona("o podpoře sportu") == "podpo:* <-> sport:*"
    assert s.fraze_zakona("na ochranu zvířat proti týrání") == "ochra:* <-> zvira:* <-> prot:* <-> tyran:*"


def test_fraze_zakona_jedno_slovo_jen_za_slovem_zakon():
    """Název s jediným delším slovem („o obcích“) by našel každý bod o obcích: musí mu předcházet slovo zákon."""
    assert s.fraze_zakona("o obcích") == "zakon:* <-> o <-> obcic:*"
    assert s.fraze_zakona("o cenách") == "zakon:* <-> o <-> cenac:*"


def test_fraze_zakona_nepouzitelny_nazev():
    assert s.fraze_zakona("o dani") is None                     # žádné slovo od 5 znaků
    assert s.fraze_zakona("") is None
    assert s.fraze_zakona("o " + "velmi dlouhém názvu zákona " * 3) is None     # víc než 8 slov


# ---------------------------------------------------------------- slova bodu

def test_slova_bodu():
    """Slova od 5 znaků bez diakritiky, zkrácená o koncovku jako v _tsquery, každé jednou, v pořadí bodu."""
    assert s.slova_bodu("Zvýšíme tresty za týrání zvířat, tresty za množírny a 15 % DPH.") == [
        "zvysi:*", "trest:*", "tyran:*", "zvira:*", "mnozir:*"]
    assert s.slova_bodu("EU a AI") == []


def test_slova_bodu_bez_vyrazu_ktery_zacina_jinym_vyrazem_bodu():
    """„sportu“ a „sportovních“ dávají sport:* a sportov:*; oba by splnilo jediné slovo „sportovní“, zůstane kratší."""
    assert s.slova_bodu("Zvýšíme financování sportu a sportovních klubů.") == [
        "zvysi:*", "financova:*", "sport:*", "klub:*"]
    assert s.slova_bodu("Podpora sportovních klubů a sportu.") == ["podpo:*", "klub:*", "sport:*"]


# ---------------------------------------------------------------- nad PostgreSQL

SCHEMA = "test_souvisejici_php"
PHP_TABULKY = f"""
CREATE SCHEMA {SCHEMA};
CREATE TABLE {SCHEMA}.tisky (
  id_tisk int PRIMARY KEY, ct int NOT NULL, druh int NOT NULL DEFAULT 1, typ_navrhu varchar(20) NOT NULL,
  navrhovatel varchar(255), nazev varchar(255), uplny_nazev text, predlozeno varchar(19), faze varchar(60),
  zakony text);
CREATE TABLE {SCHEMA}.kroky (
  id_hist int PRIMARY KEY, id_tisk int NOT NULL, ct int NOT NULL, datum varchar(19),
  typ_stavu int, stav varchar(120), akce_id int, akce varchar(120), id_hlasovani int);
CREATE TABLE {SCHEMA}.hlasovani (
  id_hlasovani int PRIMARY KEY, ct int NOT NULL, schuze int, cislo int, datum varchar(16),
  pro int, proti int, zdrzel int, nehlasoval int, prihlaseno int, kvorum int,
  vysledek varchar(1), nazev varchar(255), krok int NOT NULL DEFAULT 0);
"""
URL_PROGRAMU = "https://vlada.gov.cz/cz/vlada/programove-prohlaseni/programove-prohlaseni-vlady-224629/"
# výplň, aby slova „zákon“, „novela“ a „návrh“ byla ve více tiscích, než kolik smí mít významné slovo
VYPLN = "Tento návrh zákona je novela a upravuje některá ustanovení."


def pg(test):
    """Test nad PostgreSQL: bez DATABASE_URL se přeskočí."""
    test = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="bez DATABASE_URL (PostgreSQL)")(test)
    return pytest.mark.pg(test)


@pytest.fixture
def conn(monkeypatch):
    """Prázdná schémata texty, steno, rag a programy, tabulky webu ve vlastním schématu a jeden program
    vlada-2026 ze dne 5. 1. 2026 bez bodů; období začíná 3. 11. 2025. Hledání podle významu je vypnuté,
    dokud ho test nezapne přes vyznam()."""
    from hlidac_rag import db

    c = db.connect()
    # pojistka: test maže tabulky, smí běžet jen nad testovací databází
    jmeno = c.execute("SELECT current_database()").fetchone()[0]
    if not jmeno.endswith("_test"):
        c.close()
        pytest.skip(f"databáze {jmeno} nekončí na _test")
    db.migrate(c)

    def uklid():
        with c.cursor() as cur:
            cur.execute("TRUNCATE rag.usek, steno.projev, steno.bod, steno.osoba, steno.schuze CASCADE")
            cur.execute("TRUNCATE texty.dokument, programy.dokument CASCADE")
            cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        c.commit()

    uklid()
    with c.cursor() as cur:
        cur.execute(PHP_TABULKY)
        cur.execute(f"SET search_path TO {SCHEMA}, public")
        cur.execute("INSERT INTO steno.schuze (obdobi, schuze, od) VALUES (10, 1, '2025-11-03 14:00')")
        cur.execute("""INSERT INTO programy.dokument (klic, nazev, vlastnik, druh, datum, url, hash, stazeno_at)
                       VALUES ('vlada-2026', 'Programové prohlášení vlády', 'vláda', 'vlada', '2026-01-05', %s, 'h',
                               now())""", (URL_PROGRAMU,))
    c.commit()
    monkeypatch.setattr(hledani, "je_zapnuto", lambda: False)
    yield c
    c.rollback()
    uklid()
    c.close()


def bod(conn, poradi: int, text: str, kapitola: str = "1. Kapitola", program: str = "vlada-2026") -> None:
    conn.execute("""INSERT INTO programy.bod (dokument_id, poradi, kapitola, text, kotva)
                    SELECT id, %s, %s, %s, 'kapitola-1' FROM programy.dokument WHERE klic = %s""",
                 (poradi, kapitola, text, program))
    conn.commit()


def tisk(conn, ct: int, nazev: str, celky: list[tuple[str, str]] = (), uplny_nazev: str | None = None,
         zakony: str = "", typ_navrhu: str = "vládní", navrhovatel: str = "ministr financí",
         predlozeno: str = "2026-03-01", faze: str = "1. čtení") -> list[int]:
    """Tisk v tabulce webu a jeho text po celcích (typ, text) ve schématu texty; vrátí id celků."""
    from test_embed_indexer import _dokument

    conn.execute("""INSERT INTO tisky (id_tisk, ct, typ_navrhu, navrhovatel, nazev, uplny_nazev, predlozeno, faze,
                                       zakony)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                 (1000 + ct, ct, typ_navrhu, navrhovatel, nazev, uplny_nazev or nazev, predlozeno, faze, zakony))
    conn.commit()
    return _dokument(conn, [*celky, ("clanek", VYPLN)], ct=ct)[:len(celky)] if celky is not None else []


def vyznam(conn, monkeypatch, vzdalenosti: dict[int, float], sloupec: str = "cel_id") -> None:
    """Zaindexuje úseky falešným klientem a zapne hledání podle významu: dotaz má od prvního úseku zdroje
    s daným id (celku nebo projevu) právě zadanou kosinovou vzdálenost, od všech ostatních úseků 1."""
    from hlidac_rag.embed.indexer import indexuj
    from test_embed_indexer import FalesnyKlient

    indexuj(conn, FalesnyKlient())
    with conn.cursor() as cur:
        daleko = "[" + ",".join(["0", "0", "1"] + ["0"] * 1021) + "]"
        cur.execute("UPDATE rag.usek SET embedding = (%s)::halfvec", (daleko,))
        for zdroj_id, d in vzdalenosti.items():
            v = [1 - d, math.sqrt(1 - (1 - d) ** 2)] + [0.0] * 1022
            cur.execute(f"UPDATE rag.usek SET embedding = (%s)::halfvec WHERE {sloupec} = %s AND poradi = 0",
                        ("[" + ",".join(f"{x:.6f}" for x in v) + "]", zdroj_id))
    conn.commit()
    monkeypatch.setattr(hledani, "je_zapnuto", lambda: True)
    monkeypatch.setattr(hledani, "vektor_dotazu", lambda dotaz: [1.0] + [0.0] * 1023)


def _velikost(odpoved: dict) -> int:
    """Délka odpovědi tak, jak ji měří mcp_server._call."""
    return len(json.dumps(odpoved, ensure_ascii=False, separators=(",", ":"), default=str))


def _duvody(t: dict) -> list[str]:
    return [d["duvod"] for d in t["duvody"]]


# ---------------------------------------------------------------- bod a program

@pg
def test_vraci_bod_doslova_s_programem_a_poznamkou(conn):
    bod(conn, 7, "Připravíme nový zákon o sportu.", kapitola="16. Sport › Změna legislativy")
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 7)
    assert r["bod"] == {"poradi": 7, "kapitola": "16. Sport › Změna legislativy",
                        "text": "Připravíme nový zákon o sportu.", "url": URL_PROGRAMU + "#kapitola-1"}
    assert r["program"]["program"] == "vlada-2026" and r["program"]["vlastnik"] == "vláda"
    assert r["tisky"] == [] and r["projevy"] == []
    assert "není důkaz" in r["poznamka"] and "neznamená" in r["poznamka"]
    json.dumps(r, default=str)


@pg
def test_neznamy_program_a_bod(conn):
    bod(conn, 1, "Bod.")
    with pytest.raises(ValueError, match="vlada-2026"):
        s._souvisejici_k_bodu(conn, "vlada-1999", 1)
    with pytest.raises(ValueError, match="má body 1 až 1"):
        s._souvisejici_k_bodu(conn, "vlada-2026", 2)
    with pytest.raises(ValueError, match="tisky.*projevy.*vse"):
        s._souvisejici_k_bodu(conn, "vlada-2026", 1, zdroj="hlasovani")


# ---------------------------------------------------------------- důvod zakon

@pg
def test_duvod_zakon_tisk_meni_zakon_jmenovany_v_bodu(conn):
    bod(conn, 1, "V návaznosti na nový stavební zákon zajistíme digitalizaci stavebního řízení.")
    tisk(conn, 67, "Novela z. - stavební zákon", uplny_nazev=NAZEV_67, zakony="283/2021", typ_navrhu="poslanecký",
         navrhovatel="Novák J. a další", predlozeno="2025-12-12", faze="Vyhlášeno")
    tisk(conn, 322, "Novela z. o podpoře sportu", uplny_nazev=NAZEV_322, zakony="115/2001")
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 1)
    assert [t["ct"] for t in r["tisky"]] == [67]
    t = r["tisky"][0]
    assert t["duvody"] == [{"duvod": "zakon", "zakon": "283/2021", "nazev_zakona": "stavební zákon"}]
    assert (t["nazev"], t["predkladatel"], t["typ_navrhu"], t["faze"], t["predlozeno"]) == (
        "Novela z. - stavební zákon", "Novák J. a další", "poslanecký", "Vyhlášeno", "2025-12-12")
    assert t["url_psp"].endswith("historie.sqw?o=10&t=67") and t["url_web"].endswith("/tisk/67")


@pg
def test_duvod_zakon_jen_podle_nazvu_tisku(conn):
    """Zákon jmenovaný v bodu musí být v názvu tisku; tisk, který ho mění jen v jedné ze svých částí, se nevrací."""
    bod(conn, 1, "Předložíme novelu trestního zákona.")
    tisk(conn, 376, "Novela z. - trestní zákoník", uplny_nazev=NAZEV_376, zakony="40/2009,141/1961")
    tisk(conn, 77, "Návrh zákona o státních zaměstnancích - související", zakony="",
         celky=[("cast", "ČÁST PRVNÍ Změna trestního zákoníku")])
    tisk(conn, 400, "Novela z. o dani z přidané hodnoty", celky=[("clanek", "Sazba daně se mění.")])
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 1)
    assert [(t["ct"], _duvody(t)) for t in r["tisky"]] == [(376, ["zakon"])]
    assert r["tisky"][0]["duvody"][0]["zakon"] == "40/2009"


# ---------------------------------------------------------------- důvody vyznam a slova u tisků

SPORT = "Podpora sportu z veřejných rozpočtů je veřejná služba a stát ji poskytuje sportovním organizacím."
ZVIRATA = "Zakazuje se týrání zvířat v chovech a provozování množíren."
BOD_ZVIRATA = "Zvýšíme tresty za týrání zvířat a předložíme návrh zákona."


@pg
def test_duvod_zakon_kratky_nazev_ze_zavorky_se_v_bodu_najde(conn):
    """Bod jmenuje „trestní řád“; tisk mění zákon č. 141/1961 Sb., o trestním řízení soudním (trestní řád)."""
    bod(conn, 1, "Zmodernizujeme trestní řád, aby odpovídal potřebám praxe.")
    bod(conn, 2, "Předložíme novelu trestního řádu.")
    tisk(conn, 376, "Novela trestních předpisů", uplny_nazev=NAZEV_376, zakony="40/2009,141/1961")
    tisk(conn, 322, "Novela z. o podpoře sportu", uplny_nazev=NAZEV_322, zakony="115/2001")
    for poradi in (1, 2):
        t = s._souvisejici_k_bodu(conn, "vlada-2026", poradi)["tisky"]
        assert [(x["ct"], x["duvody"]) for x in t] == [
            (376, [{"duvod": "zakon", "zakon": "141/1961", "nazev_zakona": "trestní řád"}])], poradi


@pg
def test_jedno_slovo_textu_se_nepocita_jako_dve_slova_bodu(conn):
    """V celku je z bodu jen slovo „sportovní“: to nejsou dvě významná slova, i když bod má „sportu“ i „sportovních“."""
    bod(conn, 1, "Zvýšíme financování sportu a sportovních klubů.")
    tisk(conn, 1, "Novela 1", [("paragraf", "Ministerstvo hradí sportovní reprezentaci.")])
    tisk(conn, 2, "Novela 2", [("clanek", "Sazba daně se mění.")])
    tisk(conn, 3, "Novela 3", [("clanek", "Ceny se mění.")])
    assert s._souvisejici_k_bodu(conn, "vlada-2026", 1)["tisky"] == []


@pg
def test_tisk_s_mnoha_celky_se_slovy_nevytlaci_jiny_tisk(conn):
    bod(conn, 1, "Zvýšíme tresty za týrání zvířat.")
    tisk(conn, 600, "Velký tisk", [("paragraf", f"Týrání zvířat, odstavec {i}.") for i in range(520)])
    tisk(conn, 100, "Malý tisk", [("paragraf", "Zakazuje se týrání zvířat.")])
    tisk(conn, 101, "Jiný", [("clanek", "Sazba daně se mění.")])
    tisk(conn, 102, "Jiný 2", [("clanek", "Ceny se mění.")])
    assert sorted(s._tisky_podle_slov(conn, s._vyznamna_slova(conn, "Zvýšíme tresty za týrání zvířat."))) == [100, 600]


@pg
def test_tisk_s_mnoha_blizkymi_celky_nevytlaci_jiny_tisk_z_vyznamu(conn, monkeypatch):
    """Hledání podle významu vrací úseky, ne tisky: šedesát blízkých celků jednoho tisku nesmí zabrat celý výsledek."""
    bod(conn, 1, "Bod.")
    velky = tisk(conn, 1, "Velký tisk", [("paragraf", f"Ustanovení číslo {i} o něčem jiném.") for i in range(60)])
    maly = tisk(conn, 2, "Malý tisk", [("paragraf", "Docela jiné ustanovení.")])
    vyznam(conn, monkeypatch, {**{c: 0.30 for c in velky}, maly[0]: 0.35})
    assert [x["ct"] for x in s._souvisejici_k_bodu(conn, "vlada-2026", 1)["tisky"]] == [1, 2]


def _tri_tisky(conn) -> dict[int, int]:
    """Tisky 322 (sport), 174 (zvířata) a 400 (nesouvisející); vrátí ct → id prvního celku."""
    return {322: tisk(conn, 322, "Novela z. o podpoře sportu", [("duvodova_zprava", SPORT)])[0],
            174: tisk(conn, 174, "Novela z. na ochranu zvířat proti týrání", [("paragraf", ZVIRATA)])[0],
            400: tisk(conn, 400, "Novela z. o dani z přidané hodnoty", [("clanek", "Sazba daně se mění.")])[0]}


@pg
def test_duvod_vyznam_tesna_vzdalenost_staci_sama(conn, monkeypatch):
    bod(conn, 1, "Připravíme nový komplexní zákon.", kapitola="16. Sport")
    cel = _tri_tisky(conn)
    dotazy = []
    vyznam(conn, monkeypatch, {cel[322]: 0.30})
    monkeypatch.setattr(hledani, "vektor_dotazu", lambda d: dotazy.append(d) or [1.0] + [0.0] * 1023)
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 1)
    assert [t["ct"] for t in r["tisky"]] == [322]
    assert r["tisky"][0]["duvody"] == [{"duvod": "vyznam", "verze": "puvodni", "poradi": 0,
                                        "cesta": "ČÁST TŘETÍ / Čl. 1", "uryvek": SPORT}]
    assert dotazy == ["16. Sport\nPřipravíme nový komplexní zákon."]       # embeduje se kapitola i text bodu
    assert "vzdalenost" not in json.dumps(r, default=str)                  # číslo podobnosti se nevrací


@pg
def test_duvod_vyznam_volnejsi_vzdalenost_sama_nestaci(conn, monkeypatch):
    bod(conn, 1, "Připravíme nový komplexní zákon.")
    cel = _tri_tisky(conn)
    vyznam(conn, monkeypatch, {cel[322]: 0.44})
    assert s._souvisejici_k_bodu(conn, "vlada-2026", 1)["tisky"] == []


@pg
def test_duvod_vyznam_volnejsi_vzdalenost_staci_se_slovy(conn, monkeypatch):
    """Dvě významná slova bodu (jsou v textech nejvýš dvou tisků) v jednom celku podpoří volnější podobnost."""
    bod(conn, 1, BOD_ZVIRATA)
    cel = _tri_tisky(conn)
    vyznam(conn, monkeypatch, {cel[174]: 0.44})
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 1)
    assert [(t["ct"], _duvody(t)) for t in r["tisky"]] == [(174, ["vyznam", "slova"])]
    slova = r["tisky"][0]["duvody"][1]
    assert slova == {"duvod": "slova", "slova": ["týrání", "zvířat"], "verze": "puvodni", "poradi": 0,
                     "cesta": "ČÁST TŘETÍ / Čl. 1",
                     "uryvek": "Zakazuje se «týrání» «zvířat» v chovech a provozování množíren."}


@pg
def test_slova_sama_nestaci_kdyz_hledani_podle_vyznamu_bezi(conn, monkeypatch):
    bod(conn, 1, BOD_ZVIRATA)
    cel = _tri_tisky(conn)
    vyznam(conn, monkeypatch, {cel[174]: 0.55})
    assert s._souvisejici_k_bodu(conn, "vlada-2026", 1)["tisky"] == []


@pg
def test_bez_hledani_podle_vyznamu_staci_slova_a_poznamka_to_rekne(conn):
    bod(conn, 1, BOD_ZVIRATA)
    _tri_tisky(conn)
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 1)
    assert [(t["ct"], _duvody(t)) for t in r["tisky"]] == [(174, ["slova"])]
    assert hledani.DUVOD_BEZ_KLICE in r["poznamka"]


@pg
def test_jedno_vyznamne_slovo_nestaci(conn):
    bod(conn, 1, "Zvýšíme tresty za týrání.")
    _tri_tisky(conn)
    assert s._souvisejici_k_bodu(conn, "vlada-2026", 1)["tisky"] == []


@pg
def test_slovo_ve_vice_nez_dvou_tiscich_neni_vyznamne(conn):
    """„návrh“ a „zákona“ jsou v textu všech tří tisků, takže bod se k žádnému nepřiřadí."""
    bod(conn, 1, "Předložíme návrh zákona.")
    _tri_tisky(conn)
    assert s._souvisejici_k_bodu(conn, "vlada-2026", 1)["tisky"] == []


@pg
def test_poradi_podle_poctu_duvodu_a_limit(conn, monkeypatch):
    bod(conn, 1, "V návaznosti na nový stavební zákon zvýšíme tresty za týrání zvířat.")
    cel = _tri_tisky(conn)
    tisk(conn, 67, "Novela z. - stavební zákon", uplny_nazev=NAZEV_67, zakony="283/2021")
    vyznam(conn, monkeypatch, {cel[322]: 0.20, cel[174]: 0.35})
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 1)
    # 174 má dva důvody, proto je první, i když je 322 podobnější; zákon bez podobnosti jde za podobné
    assert [(t["ct"], _duvody(t)) for t in r["tisky"]] == [(174, ["vyznam", "slova"]), (322, ["vyznam"]),
                                                           (67, ["zakon"])]
    assert [t["ct"] for t in s._souvisejici_k_bodu(conn, "vlada-2026", 1, limit=2)["tisky"]] == [174, 322]
    assert len(s._souvisejici_k_bodu(conn, "vlada-2026", 1, limit=500)["tisky"]) == 3
    assert s._souvisejici_k_bodu(conn, "vlada-2026", 1, zdroj="projevy")["tisky"] == []


# ---------------------------------------------------------------- hlasování u tisku

def hlasovani(conn, id_hlasovani: int, ct: int, krok: int, datum: str = "2026-05-06", stav: str = "3. čtení",
              akce: str = "schválen") -> None:
    conn.execute("""INSERT INTO hlasovani (id_hlasovani, ct, schuze, cislo, datum, pro, proti, zdrzel, nehlasoval,
                                           prihlaseno, kvorum, vysledek, nazev, krok)
                    VALUES (%s, %s, 12, %s, %s, 101, 80, 5, 14, 186, 94, 'A', 'Novela z. - stavební zákon', %s)""",
                 (id_hlasovani, ct, id_hlasovani % 1000, datum, krok))
    if krok:
        conn.execute("""INSERT INTO kroky (id_hist, id_tisk, ct, datum, stav, akce, id_hlasovani)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                     (id_hlasovani, 1000 + ct, ct, datum, stav, akce, id_hlasovani))
    conn.commit()


@pg
def test_hlasovani_jen_s_krokem_bez_vysledku_a_celkovy_pocet(conn):
    """Pod tiskem jsou jen hlasování, která jsou krokem jeho historie, bez výsledku a počtů hlasů; procedurální
    hlasování se jen spočítají a výsledky dá hlasovani_k_tisku."""
    bod(conn, 1, "Připravíme nový stavební zákon.")
    tisk(conn, 67, "Novela z. - stavební zákon", uplny_nazev=NAZEV_67, zakony="283/2021")
    hlasovani(conn, 88001, 67, krok=1, datum="2026-02-11", stav="1. čtení", akce="přikázán výborům")
    hlasovani(conn, 88002, 67, krok=0)
    hlasovani(conn, 88003, 67, krok=0)
    hlasovani(conn, 88004, 67, krok=1, datum="2026-05-06")
    hlasovani(conn, 88005, 999, krok=1)
    t = s._souvisejici_k_bodu(conn, "vlada-2026", 1)["tisky"][0]
    assert t["hlasovani_celkem"] == 4
    assert t["hlasovani"] == [
        {"id_hlasovani": 88001, "datum": "2026-02-11", "krok": "1. čtení / přikázán výborům",
         "url_psp": "https://www.psp.cz/sqw/hlasy.sqw?g=88001"},
        {"id_hlasovani": 88004, "datum": "2026-05-06", "krok": "3. čtení / schválen",
         "url_psp": "https://www.psp.cz/sqw/hlasy.sqw?g=88004"}]
    assert not {"vysledek", "pro", "proti", "kluby"} & set(json.dumps(t).replace('"', " ").split())


@pg
def test_tisk_bez_hlasovani_a_databaze_bez_tabulky_hlasovani(conn):
    bod(conn, 1, "Připravíme nový stavební zákon.")
    tisk(conn, 67, "Novela z. - stavební zákon", uplny_nazev=NAZEV_67, zakony="283/2021")
    t = s._souvisejici_k_bodu(conn, "vlada-2026", 1)["tisky"][0]
    assert t["hlasovani"] == [] and t["hlasovani_celkem"] == 0
    conn.execute("DROP TABLE hlasovani")
    conn.commit()
    t = s._souvisejici_k_bodu(conn, "vlada-2026", 1)["tisky"][0]
    assert t["ct"] == 67 and "hlasovani" not in t and "hlasovani_celkem" not in t


# ---------------------------------------------------------------- program z doby před začátkem období

@pg
def test_program_starsi_nez_obdobi_nic_nehleda_a_rekne_proc(conn, monkeypatch):
    """Rozhoduje datum dokumentu proti začátku období (první schůze), ne klíč programu."""
    conn.execute("""INSERT INTO programy.dokument (klic, nazev, vlastnik, druh, datum, url, hash, stazeno_at)
                    VALUES ('vlada-nova-podle-klice', 'Starší prohlášení', 'vláda', 'vlada', '2023-03-01',
                            'https://vlada.gov.cz/x', 'h', now())""")
    bod(conn, 1, "Připravíme nový stavební zákon.", program="vlada-nova-podle-klice")
    tisk(conn, 67, "Novela z. - stavební zákon", uplny_nazev=NAZEV_67, zakony="283/2021")
    monkeypatch.setattr(hledani, "je_zapnuto", lambda: True)
    monkeypatch.setattr(hledani, "vektor_dotazu", lambda d: pytest.fail("embedding se nemá volat"))
    r = s._souvisejici_k_bodu(conn, "vlada-nova-podle-klice", 1)
    assert r["tisky"] == [] and r["projevy"] == []
    assert r["bod"]["text"] == "Připravíme nový stavební zákon."
    assert r["bez_vysledku"] == ("Program je z 2023-03-01, tedy z doby před začátkem 10. volebního období "
                                 "(2025-11-03). Tisky a projevy mám jen za 10. období, proto k němu nic nehledám.")


@pg
def test_k_volebnimu_programu_se_nic_nehleda(conn, monkeypatch):
    """K volebním programům nástroj nic nepáruje, ani kdyby v databázi chyběl začátek období (pravidlo podle data
    by pak neplatilo)."""
    from hlidac_rag.programy.zdroje import ZDROJE

    volebni = [z for z in ZDROJE if z.druh == "volebni"]
    assert len(volebni) == 6
    for z in volebni:
        conn.execute("""INSERT INTO programy.dokument (klic, nazev, vlastnik, druh, datum, url, hash, stazeno_at)
                        VALUES (%s, %s, %s, %s, %s, %s, 'h', now())""",
                     (z.klic, z.nazev, z.vlastnik, z.druh, z.datum, z.url))
        bod(conn, 1, "Připravíme nový stavební zákon.", program=z.klic)
    tisk(conn, 67, "Novela z. - stavební zákon", uplny_nazev=NAZEV_67, zakony="283/2021")
    monkeypatch.setattr(hledani, "je_zapnuto", lambda: True)
    monkeypatch.setattr(hledani, "vektor_dotazu", lambda d: pytest.fail("embedding se nemá volat"))
    for znamy_zacatek in (True, False):
        if not znamy_zacatek:
            conn.execute("TRUNCATE steno.schuze CASCADE")
            conn.commit()
        for z in volebni:
            r = s._souvisejici_k_bodu(conn, z.klic, 1)
            assert r["tisky"] == [] and r["projevy"] == [] and r["bod"]["text"] == "Připravíme nový stavební zákon."
            assert r["bez_vysledku"] == ("Je to volební program. Související tisky a projevy hledám jen "
                                         "k programovým prohlášením vlády, k volebním programům nic nepáruji.")


@pg
def test_bez_znameho_zacatku_obdobi_se_hleda(conn):
    conn.execute("TRUNCATE steno.schuze CASCADE")
    bod(conn, 1, "Připravíme nový stavební zákon.")
    tisk(conn, 67, "Novela z. - stavební zákon", uplny_nazev=NAZEV_67, zakony="283/2021")
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 1)
    assert [t["ct"] for t in r["tisky"]] == [67] and "bez_vysledku" not in r


# ---------------------------------------------------------------- projevy

P_ZVIRATA = ("Vážené kolegyně a kolegové, týrání zvířat v množírnách je problém, který řešíme roky. " * 4).strip()
P_JINY = ("Vážené kolegyně a kolegové, rozpočet na příští rok počítá s vyššími výdaji na dopravu. " * 4).strip()


def _tri_projevy(conn, **kw) -> dict[str, int]:
    """Projevy o zvířatech, o rozpočtu a dva další o rozpočtu, aby běžná slova byla ve více projevech."""
    from test_embed_indexer import _projev

    ids = {"zvirata": _projev(conn, 1, P_ZVIRATA, tisky=(174,), klub="STAN", **kw), "jiny": _projev(conn, 2, P_JINY)}
    _projev(conn, 3, P_JINY + " Děkuji.")
    _projev(conn, 4, P_JINY + " Děkuji vám.")
    return ids


@pg
def test_projev_duvod_vyznam_s_klubem_a_autorizaci(conn, monkeypatch):
    bod(conn, 1, "Zlepšíme podmínky chovu.")
    p = _tri_projevy(conn)
    vyznam(conn, monkeypatch, {p["zvirata"]: 0.30}, sloupec="projev_id")
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 1)
    assert r["tisky"] == [] and len(r["projevy"]) == 1
    pr = r["projevy"][0]
    assert pr == {"klic": "10/36/100/1", "datum": "2026-11-13", "recnik": "Poslanec Jan Novák", "klub": "STAN",
                  "autorizovano": False, "url": "https://x", "poznamka": tools.NOTE_UNAUTH,
                  "duvody": [{"duvod": "vyznam", "uryvek": tools._excerpt(P_ZVIRATA, 298)}]}
    assert 250 < len(pr["duvody"][0]["uryvek"]) <= s.MAX_URYVEK == 300


@pg
def test_projev_volnejsi_vzdalenost_se_nevraci_ani_se_slovy_bodu(conn, monkeypatch):
    """U projevů platí jen těsná podobnost: dlouhý projev obsahuje skoro každé slovo, slova tu nic nepotvrdí."""
    p = _tri_projevy(conn)
    bod(conn, 1, BOD_ZVIRATA)
    vyznam(conn, monkeypatch, {p["zvirata"]: 0.44}, sloupec="projev_id")
    assert s._souvisejici_k_bodu(conn, "vlada-2026", 1)["projevy"] == []


@pg
def test_projevy_bez_hledani_podle_vyznamu_nevraci_a_poznamka_rekne_proc(conn):
    bod(conn, 1, BOD_ZVIRATA)
    _tri_projevy(conn)
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 1, zdroj="projevy")
    assert r["projevy"] == []
    assert f"Projevy hledám jen podle významu a to teď nejde ({hledani.DUVOD_BEZ_KLICE})" in r["poznamka"]
    assert "hledej_v_projevech" in r["poznamka"]


@pg
def test_projev_predsedajiciho_a_zruseny_se_nevraci(conn, monkeypatch):
    from test_embed_indexer import _projev

    bod(conn, 1, "Zlepšíme podmínky chovu.")
    p = _tri_projevy(conn)
    pred = _projev(conn, 5, P_ZVIRATA + " Přerušuji schůzi.", predsedajici=True)
    zrus = _projev(conn, 6, P_ZVIRATA + " Konec.")
    vyznam(conn, monkeypatch, {p["zvirata"]: 0.30, pred: 0.20, zrus: 0.25}, sloupec="projev_id")
    conn.execute("UPDATE steno.projev SET zruseno = now() WHERE id = %s", (zrus,))
    conn.commit()
    assert [x["klic"] for x in s._souvisejici_k_bodu(conn, "vlada-2026", 1)["projevy"]] == ["10/36/100/1"]


@pg
def test_zdroj_tisky_projevy_nehleda_a_limit_plati_pro_projevy(conn, monkeypatch):
    from test_embed_indexer import _projev

    bod(conn, 1, "Zlepšíme podmínky chovu.")
    ids = [_projev(conn, 10 + i, f"{P_ZVIRATA} Projev číslo {i}.") for i in range(12)]
    vyznam(conn, monkeypatch, {pid: 0.20 + i / 100 for i, pid in enumerate(ids)}, sloupec="projev_id")
    assert s._souvisejici_k_bodu(conn, "vlada-2026", 1, zdroj="tisky")["projevy"] == []
    pr = s._souvisejici_k_bodu(conn, "vlada-2026", 1)["projevy"]
    assert [x["klic"] for x in pr] == [f"10/36/100/{10 + i}" for i in range(10)]     # od nejpodobnějšího, nejvýš 10
    assert len(s._souvisejici_k_bodu(conn, "vlada-2026", 1, zdroj="projevy", limit=3)["projevy"]) == 3


# ---------------------------------------------------------------- velikost odpovědi a registrace

@pg
def test_nejhorsi_pripad_se_vejde_do_stropu_odpovedi(conn, monkeypatch):
    """Deset tisků se všemi třemi důvody, nejdelšími údaji, jaké sloupce webu dovolí, a s hlasováními nad strop,
    k tomu deset projevů a bod o délce nejdelšího bodu prohlášení se čtyřiceti různými slovy. Úryvky jsou plné
    uvozovek, které JSON zdvojí. Odpověď se musí vejít pod 60 000 znaků."""
    from test_embed_indexer import _projev

    monkeypatch.setattr(s, "PODIL_VYZNAMNEHO_SLOVA", 0.5)     # deset tisků z třiceti smí sdílet významné slovo
    abeceda = "abcdefghijklmnopqrstuvwxyz"
    slova = [f"{abeceda[i // 26]}{abeceda[i % 26]}nejdelšítvarslova" for i in range(40)]
    text_bodu = (("V návaznosti na nový stavební zákon " + " ".join(slova) + " ") * 2)[:1145]
    assert len(s.slova_bodu(text_bodu)) >= s.MAX_SLOV_BODU
    bod(conn, 1, text_bodu, kapitola="12. Zemědělství, potravinářství a venkov › " + "Ochrana zvířat a chovů " * 5)
    cel = {}
    for ct in range(1, 11):
        cel[ct] = tisk(conn, ct, "N" * 255, [("paragraf", " ".join(slova) + " " + '"' * 400)], uplny_nazev=NAZEV_67,
                       zakony="283/2021", navrhovatel="P" * 255, typ_navrhu="T" * 20, predlozeno="D" * 19,
                       faze="F" * 60)[0]
        for i in range(s.MAX_HLASOVANI_TISKU + 3):
            hlasovani(conn, ct * 100 + i, ct, krok=1, stav="S" * 120, akce="A" * 120)
    for ct in range(11, 31):        # ostatní tisky, aby slova bodu zůstala významná
        tisk(conn, ct, f"Novela {ct}", [("clanek", "Sazba daně se mění.")])
    conn.execute("UPDATE texty.cel SET cesta = repeat('ČÁST / ', 60)")
    projevy = [_projev(conn, i, '"' * 400 + f" Projev číslo {i}.", klub="K" * 30) for i in range(1, 11)]
    for i in range(11, 31):
        _projev(conn, i, P_JINY + f" Projev {i}.")
    vyznam(conn, monkeypatch, {c: 0.30 for c in cel.values()})
    with conn.cursor() as cur:
        v = "[" + ",".join(["0.7", "0.714143"] + ["0"] * 1022) + "]"
        cur.execute("UPDATE rag.usek SET embedding = (%s)::halfvec WHERE projev_id = ANY(%s) AND poradi = 0",
                    (v, projevy))
    conn.commit()
    r = s._souvisejici_k_bodu(conn, "vlada-2026", 1, limit=500)
    assert len(r["tisky"]) == 10 and len(r["projevy"]) == 10
    assert all(_duvody(t) == ["zakon", "vyznam", "slova"] for t in r["tisky"])
    assert all(_duvody(x) == ["vyznam"] for x in r["projevy"])
    assert all(len(t["hlasovani"]) == s.MAX_HLASOVANI_TISKU and t["hlasovani_celkem"] == s.MAX_HLASOVANI_TISKU + 3
               for t in r["tisky"])
    assert all(len(d.get("uryvek", "")) <= 300 for x in r["tisky"] + r["projevy"] for d in x["duvody"])
    assert all(len(d["slova"]) == s.MAX_SLOV_DUVODU == 10 for t in r["tisky"] for d in t["duvody"] if "slova" in d)
    assert _velikost(r) < 55_000, _velikost(r)


def test_nastroj_je_registrovany_jen_pro_cteni_a_popis_rika_jak_hleda():
    from hlidac_rag import mcp_server

    t = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}["souvisejici_k_bodu"]
    assert t.annotations.read_only_hint is True and t.annotations.open_world_hint is False
    assert list(t.parameters["properties"]) == ["program", "poradi", "zdroj", "limit"]
    popis = t.description
    for slovo in ("zakon", "slova", "vyznam", "duvody", "není důkaz", "neznamená", "podle počtu důvodů",
                  "hlasovani_k_tisku", "hlasovani_celkem", "neautorizov", f"nejvýš {s.MAX_LIMIT_SOUVISEJICI}",
                  "úplných názvů tisků", f"aspoň {s.MIN_SLOV}", "bez počtů hlasů", "U projevů jen důvod vyznam",
                  f"prvních {s.MAX_SLOV_BODU} slov", "odvozuje web", "od nejnovějšího"):
        assert slovo in popis, slovo
    assert "doslova z dat Sněmovny" not in popis     # typ návrhu a fázi odvozuje web, nejsou to data Sněmovny


def test_instrukce_serveru_rikaji_ze_souvislost_neni_dukaz():
    from hlidac_rag import mcp_server

    i = mcp_server.INSTRUCTIONS
    assert "souvisejici_k_bodu" in i and "není důkaz" in i and "neznamená" in i


@pg
def test_bez_tabulky_tisku_citelna_chyba_a_projevy_jdou_dal(conn, monkeypatch):
    """Databáze bez tabulek webu (služba rag bez webu): tisky hledat nejde, projevy ano."""
    bod(conn, 1, BOD_ZVIRATA)
    p = _tri_projevy(conn)
    vyznam(conn, monkeypatch, {p["zvirata"]: 0.30}, sloupec="projev_id")
    conn.execute("DROP TABLE tisky")
    conn.commit()
    with pytest.raises(ValueError, match="Tisky nejsou v databázi"):
        s._souvisejici_k_bodu(conn, "vlada-2026", 1)
    assert len(s._souvisejici_k_bodu(conn, "vlada-2026", 1, zdroj="projevy")["projevy"]) == 1


@pg
def test_poznamka_rika_ze_nalezy_je_treba_overit_v_textu(conn):
    bod(conn, 1, "Bod.")
    p = s._souvisejici_k_bodu(conn, "vlada-2026", 1)["poznamka"]
    assert "get_cel" in p and "get_projev" in p and "nemus" in p and "hlasovani_k_tisku" in p
