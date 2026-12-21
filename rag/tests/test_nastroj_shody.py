"""Testy nástroje shody_textu (hlidac_rag.nastroje.shody): doslova stejný text v jiných dokumentech Sněmovny (#268).

Hledání pasáží a třídění vztahů se testují bez databáze. Celý nástroj běží nad PostgreSQL (bez DATABASE_URL se
přeskočí): texty si test rozdělí parserem a otiskne stejně jako ingest, na konci schéma texty vyprázdní.
"""
from __future__ import annotations

import json
import os

import pytest

from hlidac_rag.nastroje import shody as s
from hlidac_rag.texty import otisky
from hlidac_rag.texty.parser import rozdel


def pg(test):
    """Test nad PostgreSQL: bez DATABASE_URL se přeskočí."""
    test = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="bez DATABASE_URL (PostgreSQL)")(test)
    return pytest.mark.pg(test)


# ---------------------------------------------------------------- pasáže (bez databáze)

def test_beh_se_rozsiri_pres_odstavce_ktere_shodu_nezalozi():
    moje = [10, 11, 12, 13, 14]
    cizi = {5: 11, 6: 12, 7: 13, 9: 14}
    # semínko je jen odstavec 2 (otisk 12); sousední 11 a 13 se přidají, 14 nenavazuje (u něj je mezera)
    assert s.najdi_behy(moje, [2], cizi) == [(1, 5, 3)]


def test_kazda_pasaz_jen_jednou_i_s_vice_seminky():
    moje = [1, 2, 3]
    assert s.najdi_behy(moje, [0, 1, 2], {0: 1, 1: 2, 2: 3}) == [(0, 0, 3)]


def test_text_ktery_je_v_cizim_dokumentu_dvakrat_da_dve_pasaze():
    moje = [1, 2]
    assert s.najdi_behy(moje, [0], {0: 1, 1: 2, 7: 1, 8: 2}) == [(0, 0, 2), (0, 7, 2)]


def test_beh_neprekroci_odstavec_mimo_porovnani():
    moje = [1, None, 3]
    assert s.najdi_behy(moje, [0, 2], {0: 1, 1: 2, 2: 3}) == [(0, 0, 1), (2, 2, 1)]


def test_orez_krajnich_odstavcu_bez_vahy():
    assert s._orez(0, 10, 5, [0, 0, 50, 0, 60, 0, 0]) == (2, 12, 3)
    assert s._orez(0, 10, 2, [0, 0]) [2] == 0


def test_vztah_rozlisuje_druhy_shody():
    tisk, schvalene = {"druh": "tisk", "ct": 100}, {"druh": "tisk", "ct": 100}
    pn1, pn2, cizi_pn = {"druh": "pn", "ct": 100}, {"druh": "pn", "ct": 100}, {"druh": "pn", "ct": 200}
    assert s.vztah(tisk, schvalene) == "jina_verze_tisku"
    assert s.vztah(pn1, pn2) == "pn_tehoz_tisku"
    assert s.vztah(tisk, pn1) == s.vztah(pn1, tisk) == "tisk_a_jeho_pn"
    assert s.vztah(pn1, cizi_pn) == s.vztah(tisk, cizi_pn) == "jiny_tisk"
    assert s.vztah({"druh": "tisk", "ct": 100}, {"druh": "tisk", "ct": 200}) == "jiny_tisk"


# ---------------------------------------------------------------- registrace

def test_nastroj_je_registrovany_jen_pro_cteni_a_popisuje_pravidla():
    from hlidac_rag import mcp_server

    t = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}["shody_textu"]
    assert t.annotations.read_only_hint is True and t.annotations.open_world_hint is False
    assert list(t.parameters["properties"]) == ["ct", "pn", "verze", "poradi", "vztah", "vcetne_duvodove", "limit",
                                                "offset", "pasazi"]
    popis = t.description
    # popis říká čísla, která platí v kódu
    assert f"nejméně {s.MIN_SHODA} znaků" in popis and f"do {otisky.MIN_ODSTAVEC} znaků" in popis
    assert f"více než {s.BEZNY_TISKU} tiscích" in popis and f"nejvýš {s.MAX_LIMIT_SHODY} na" in popis
    assert f"(1–{s.MAX_PASAZI})" in popis
    assert "číslo bodu" in popis and "bílé znaky" in popis
    for v in s.VZTAHY:
        assert f'"{v}"' in popis
    assert "nic nehodnotí" in popis and "kdo text napsal" in popis
    assert "Prázdný výsledek neznamená" in popis


def test_instrukce_serveru_zminuji_shody():
    from hlidac_rag import mcp_server

    i = mcp_server.INSTRUCTIONS
    assert "shody_textu" in i and "nic nehodnotí" in i and "jiny_tisk" in i


def test_chat_nastroj_nema():
    """První verze je jen v MCP (#268): chat má vlastní výčet nástrojů, nový modul se do něj sám nedostane."""
    from pathlib import Path

    import hlidac_rag.chat as chat

    for soubor in Path(chat.__file__).parent.glob("*.py"):
        text = soubor.read_text(encoding="utf-8")
        assert "shody_textu" not in text and "nastroje.shody" not in text and "texty.otisk" not in text, soubor.name


def test_poznamka_rika_co_shoda_neznamena():
    assert "nic nehodnotí" in s.POZNAMKA and "kdo text napsal" in s.POZNAMKA
    assert "Prázdný výsledek neznamená, že text jinde není" in s.POZNAMKA
    assert "get_cel" in s.POZNAMKA and "url_psp" in s.POZNAMKA


# ---------------------------------------------------------------- nástroj nad PostgreSQL

SCHEMA = "test_shody_php"
BOD1 = ("V § 16 se na konci odstavce 1 doplňují věty „Rozdílné zacházení je přípustné, pokud je odůvodněno odlišnou "
        "povahou práce nebo jinými objektivními okolnostmi. Zaměstnavatel je povinen tyto okolnosti doložit.“.")
BOD2 = ("V § 16 odst. 4 se na konci doplňuje věta „Ustanovení odstavce 1 věty třetí se použije obdobně i pro agenturní "
        "zaměstnance, kteří u uživatele vykonávají stejnou práci nebo práci stejné hodnoty jako jeho kmenoví "
        "zaměstnanci ve srovnatelném postavení.“.")
ZAHLAVI = """PARLAMENT ČESKÉ REPUBLIKY
Poslanecká sněmovna
Pozměňovací návrh
poslance Jana Vzorového
k vládnímu návrhu zákona, kterým se mění zákon č. 262/2006 Sb., zákoník práce, ve znění pozdějších předpisů (tisk {ct})
"""
ODUVODNENI = """
Odůvodnění
Navrhuje se doplnit pravidla rovného zacházení tak, aby zaměstnavatel musel objektivní důvody rozdílného zacházení doložit; úprava vychází z dosavadní judikatury a reaguje na připomínky sociálních partnerů k původnímu návrhu a k jeho důvodové zprávě."""
PN1 = ZAHLAVI.format(ct=100) + f"1. {BOD1}\n2. {BOD2}" + ODUVODNENI
# varianta téhož PN: společná část se stejným zněním, jiná čísla bodů a mezery, vlastní bod navíc
PN2 = (ZAHLAVI.format(ct=100) + "1.\tV § 5 se slovo „může“ nahrazuje slovem „musí“.\n"
       + f"2.   {BOD1.replace('přípustné, pokud', 'přípustné,  pokud')}\n3.   {BOD2}" + ODUVODNENI)
# PN k jinému tisku: jen první bod, druhý je skoro stejný (jiné slovo)
PN3 = ZAHLAVI.format(ct=200) + f"1. {BOD1}\n2. {BOD2.replace('obdobně', 'přiměřeně')}"
UVODNI = ("Zákon č. 262/2006 Sb., zákoník práce, ve znění zákona č. 585/2006 Sb., zákona č. 181/2007 Sb., zákona "
          "č. 261/2007 Sb., zákona č. 296/2007 Sb., zákona č. 357/2007 Sb., zákona č. 121/2008 Sb., zákona "
          "č. 126/2008 Sb. a zákona č. 294/2008 Sb., se mění takto:")
TISK100 = f"""Vládní návrh
ZÁKON
ze dne … 2026,
kterým se mění zákon č. 262/2006 Sb., zákoník práce, ve znění pozdějších předpisů
Parlament se usnesl na tomto zákoně České republiky:
Čl. I
{UVODNI}
1. V § 34 odst. 1 se na konci písmene b) doplňují slova „včetně údaje o rozvržení pracovní doby a o délce vyrovnávacího období, o rozsahu práce přesčas a o způsobu, jakým zaměstnavatel zaměstnance s rozvrhem směn předem seznamuje“.
2. V § 77 odst. 2 se slova „dohoda o provedení práce“ nahrazují slovy „dohoda o provedení práce nebo dohoda o pracovní činnosti“.
Čl. II
Účinnost
Tento zákon nabývá účinnosti dnem 1. ledna 2027."""
# schválené znění: bod 1 beze změny (jiné číslo), bod 2 pozměněn
TISK100_SCHVALENE = TISK100.replace("1. V § 34", "3. V § 34").replace("nebo dohoda o pracovní činnosti", "anebo dohoda")
# jiný tisk mění týž zákon: shodná je jen úvodní věta, účinnost a nadpisy
TISK200 = f"""Návrh
ZÁKON
ze dne … 2026,
kterým se mění zákon č. 262/2006 Sb., zákoník práce, ve znění pozdějších předpisů
Parlament se usnesl na tomto zákoně České republiky:
Čl. I
{UVODNI}
1. V § 109 odst. 3 se slova „plat přísluší“ nahrazují slovy „plat nebo mzda přísluší podle sjednaných podmínek“.
Čl. II
Účinnost
Tento zákon nabývá účinnosti dnem 1. ledna 2027."""


def _vloz(conn, druh, ct, pn, text, verze="puvodni"):
    did = conn.execute("""INSERT INTO texty.dokument (druh, ct, cislo_pn, verze, docx_url, zdroj_textu, text, hash,
                                                      znaku, rozdeleno_at)
                          VALUES (%s, %s, %s, %s, %s, 'vlastni_stazeni', %s, md5(%s), %s, now()) RETURNING id""",
                       (druh, ct, pn, verze, f"https://www.psp.cz/sqw/text/orig2.sqw?idd={ct}{pn}", text, text,
                        len(text))).fetchone()[0]
    for c in rozdel(text):
        conn.execute("""INSERT INTO texty.cel (dokument_id, poradi, typ, oznaceni, cesta, meni_zakon, text, znaku,
                                               od_znaku) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                     (did, c.poradi, c.typ, c.oznaceni, c.cesta, c.meni_zakon, c.text, len(c.text), c.od_znaku))
    return did


@pytest.fixture
def conn():
    import psycopg
    from hlidac_rag import db

    assert os.environ["DATABASE_URL"].rsplit("/", 1)[-1].split("?")[0].endswith("_test")
    c = psycopg.connect(os.environ["DATABASE_URL"])
    db.migrate(c)
    c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    c.execute(f"CREATE SCHEMA {SCHEMA}")
    c.execute(f"CREATE TABLE {SCHEMA}.tisky (id_tisk int PRIMARY KEY, ct int NOT NULL, uplny_nazev text)")
    nazev = "Vládní návrh zákona, kterým se mění zákon č. 262/2006 Sb., zákoník práce, ve znění pozdějších předpisů"
    c.execute(f"INSERT INTO {SCHEMA}.tisky VALUES (1, 100, %s), (2, 200, %s)", (nazev, nazev))
    c.execute(f"SET search_path TO {SCHEMA}, public")
    c.execute("TRUNCATE texty.dokument CASCADE")
    _vloz(c, "tisk", 100, 0, TISK100)
    _vloz(c, "tisk", 100, 0, TISK100_SCHVALENE, "schvalene")
    _vloz(c, "tisk", 200, 0, TISK200)
    _vloz(c, "pn", 100, 1, PN1)
    _vloz(c, "pn", 100, 2, PN2)
    _vloz(c, "pn", 200, 3, PN3)
    c.commit()
    otisky.sync_otisky(c)
    yield c
    c.rollback()
    c.execute("TRUNCATE texty.dokument CASCADE")
    c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    c.commit()
    c.close()


def _podle(r, **kde):
    return [x for x in r["shody"] if all(x[k] == v for k, v in kde.items())]


def _cel(conn, ct=None, pn=None, verze="puvodni", poradi=0):
    druh, cislo = ("pn", pn) if pn is not None else ("tisk", 0)
    return conn.execute("""SELECT c.text FROM texty.cel c JOIN texty.dokument d ON d.id = c.dokument_id
                           WHERE d.druh = %s AND (d.ct = %s OR d.cislo_pn = %s) AND d.verze = %s AND c.poradi = %s""",
                        (druh, ct, cislo if pn is not None else -1, verze, poradi)).fetchone()[0]


@pg
def test_varianta_pn_a_pn_k_jinemu_tisku(conn):
    r = s._shody_textu(conn, pn=1)
    assert r["dokument"]["pn"] == 1 and "id" not in r["dokument"]
    assert r["souhrn"] == {"jiny_tisk": 1, "tisk_a_jeho_pn": 0, "pn_tehoz_tisku": 1, "jina_verze_tisku": 0}
    assert r["celkem"] == 2 and r["dalsi_offset"] is None
    assert [x["vztah"] for x in r["shody"]] == ["jiny_tisk", "pn_tehoz_tisku"]     # jiný tisk napřed
    jiny, varianta = r["shody"]
    # PN 3 k tisku 200: jen první bod, druhý má jiné slovo
    assert (jiny["druh"], jiny["ct"], jiny["pn"]) == ("pn", 200, 3)
    assert jiny["url_psp"] == "https://www.psp.cz/sqw/sd.sqw?cd=3&o=10" and jiny["url_docx"].endswith("idd=2003")
    assert jiny["pasazi"] == 1 and jiny["pasaze"][0]["odstavcu"] == 1
    # varianta PN 2: oba body, i když mají jiná čísla a jiné mezery
    assert (varianta["ct"], varianta["pn"]) == (100, 2)
    p = varianta["pasaze"][0]
    assert p["odstavcu"] == 2 and p["znaku"] == varianta["znaku"]
    assert p["zde"]["oznaceni"] == "bod 1" and p["zde"]["do_poradi"] == p["zde"]["poradi"] + 1
    assert p["tam"]["oznaceni"] == "bod 2" and p["tam"]["typ"] == "bod"
    assert p["uryvek"].startswith("1. V § 16 se na konci odstavce 1")
    assert r["poznamka"] == s.POZNAMKA


@pg
def test_misto_shody_ukazuje_do_textu_celku_na_obou_stranach(conn):
    """poradi a offset_znaku jdou rovnou do get_cel: na obou místech začíná stejné znění."""
    r = s._shody_textu(conn, pn=1)
    p = _podle(r, pn=2)[0]["pasaze"][0]
    zde = _cel(conn, pn=1, poradi=p["zde"]["poradi"])[p["zde"]["offset_znaku"]:]
    tam = _cel(conn, pn=2, poradi=p["tam"]["poradi"])[p["tam"]["offset_znaku"]:]
    assert otisky.normalizuj(zde.split("\n")[0]) == otisky.normalizuj(tam.split("\n")[0])
    assert zde.startswith("1. V § 16") and tam.startswith("2.   V § 16")


@pg
def test_zahlavi_a_oduvodneni_shodu_nezalozi(conn):
    """PN 1 a PN 2 mají stejné záhlaví i odůvodnění; pasáž začíná až prvním shodným bodem a odůvodnění se bez
    vcetne_duvodove neporovnává."""
    r = s._shody_textu(conn, pn=1)
    assert all(p["zde"]["typ"] != "duvodova_zprava" and "PARLAMENT" not in p["uryvek"]
               for x in r["shody"] for p in x["pasaze"])
    s_duvodovou = s._shody_textu(conn, pn=1, vcetne_duvodove=True)
    varianta = _podle(s_duvodovou, pn=2)[0]
    assert varianta["znaku"] > _podle(r, pn=2)[0]["znaku"]
    assert s_duvodovou["porovnano_odstavcu"] > r["porovnano_odstavcu"]


@pg
def test_verze_tehoz_tisku_a_jiny_tisk_se_stejnou_uvodni_vetou(conn):
    r = s._shody_textu(conn, ct=100, verze="puvodni")
    # úvodní věta novely, „Parlament se usnesl“, nadpisy a účinnost jsou i v tisku 200: shoda to není
    assert r["souhrn"] == {"jiny_tisk": 0, "tisk_a_jeho_pn": 0, "pn_tehoz_tisku": 0, "jina_verze_tisku": 1}
    x = r["shody"][0]
    assert (x["vztah"], x["druh"], x["ct"], x["pn"], x["verze"]) == ("jina_verze_tisku", "tisk", 100, None, "schvalene")
    assert x["url_psp"] == "https://www.psp.cz/sqw/historie.sqw?o=10&t=100"
    # shodný je úvod zákona a bod 1 (ve schváleném znění s číslem 3); bod 2 byl pozměněn
    p = x["pasaze"][0]
    assert x["pasazi"] == 1 and p["uryvek"].startswith("kterým se mění zákon č. 262/2006 Sb.")
    assert p["odstavcu"] == 5 and p["zde"]["typ"] == "odstavec_volny"
    posledni = conn.execute("""SELECT c.oznaceni FROM texty.cel c JOIN texty.dokument d ON d.id = c.dokument_id
                               WHERE d.ct = 100 AND d.verze = 'schvalene' AND c.poradi = %s""",
                            (p["tam"]["do_poradi"],)).fetchone()[0]
    assert posledni == "bod 3"


@pg
def test_vychozi_verze_tisku_je_schvalene_zneni(conn):
    r = s._shody_textu(conn, ct=100)
    assert r["dokument"]["verze"] == "schvalene" and r["shody"][0]["verze"] == "puvodni"


@pg
def test_prazdny_vysledek_ma_poznamku(conn):
    r = s._shody_textu(conn, ct=200)
    assert r["shody"] == [] and r["celkem"] == 0 and r["souhrn"]["jiny_tisk"] == 0
    assert "Prázdný výsledek neznamená, že text jinde není" in r["poznamka"]


@pg
def test_filtr_vztahu_strankovani_a_celek(conn):
    r = s._shody_textu(conn, pn=1, vztah_filtr="pn_tehoz_tisku")
    assert r["celkem"] == 1 and r["souhrn"]["jiny_tisk"] == 1      # souhrn je vždy celý
    assert [x["pn"] for x in r["shody"]] == [2]
    r = s._shody_textu(conn, pn=1, limit=1)
    assert len(r["shody"]) == 1 and r["dalsi_offset"] == 1
    assert [x["pn"] for x in s._shody_textu(conn, pn=1, limit=1, offset=1)["shody"]] == [2]
    # jen bod 2 PN 1: v PN 3 stojí s jiným slovem, najde se jen varianta
    bod2 = conn.execute("""SELECT c.poradi FROM texty.cel c JOIN texty.dokument d ON d.id = c.dokument_id
                           WHERE d.cislo_pn = 1 AND c.oznaceni = 'bod 2'""").fetchone()[0]
    r = s._shody_textu(conn, pn=1, poradi=bod2)
    assert [x["pn"] for x in r["shody"]] == [2] and r["shody"][0]["pasaze"][0]["odstavcu"] == 1
    duvodova = conn.execute("""SELECT c.poradi FROM texty.cel c JOIN texty.dokument d ON d.id = c.dokument_id
                               WHERE d.cislo_pn = 1 AND c.typ = 'duvodova_zprava' LIMIT 1""").fetchone()[0]
    with pytest.raises(ValueError, match="vcetne_duvodove=true"):
        s._shody_textu(conn, pn=1, poradi=duvodova)
    assert [x["pn"] for x in s._shody_textu(conn, pn=1, poradi=duvodova, vcetne_duvodove=True)["shody"]] == [2]
    with pytest.raises(ValueError, match="poradi 99 v textu není"):
        s._shody_textu(conn, pn=1, poradi=99)
    with pytest.raises(ValueError, match="jiny_tisk"):
        s._shody_textu(conn, pn=1, vztah_filtr="cokoli")
    with pytest.raises(ValueError, match="právě jedno"):
        s._shody_textu(conn)


@pg
def test_text_ve_vice_tiscich_je_obvykly(conn):
    """Stejný odstavec v textech více než BEZNY_TISKU tisků (vzorová ustanovení) shodu nezakládá."""
    for ct in range(301, 301 + s.BEZNY_TISKU):
        _vloz(conn, "pn", ct, ct, f"1. {BOD1}")
    conn.commit()
    otisky.sync_otisky(conn)
    assert s._shody_textu(conn, pn=3)["shody"] == []            # PN 3 měl s PN 1 společný jen tento bod
    assert [x["pn"] for x in s._shody_textu(conn, pn=1)["shody"]] == [2]   # druhý bod variant zůstává shodou


@pg
def test_dokument_bez_textu_a_otisky_ktere_jeste_nejsou(conn):
    with pytest.raises(ValueError, match="zatím nemám"):
        s._shody_textu(conn, pn=999)
    # text už je rozdělený, otisky ještě ne (běh ingestu mezi kroky) nebo patří ke staršímu rozdělení
    did = _vloz(conn, "pn", 100, 7, PN1)
    conn.commit()
    with pytest.raises(ValueError, match="Otisky tohoto textu se teprve počítají"):
        s._shody_textu(conn, pn=7)
    otisky.sync_otisky(conn)
    assert s._shody_textu(conn, pn=7)["celkem"] == 3
    conn.execute("UPDATE texty.dokument SET rozdeleno_at = now() + interval '1 hour' WHERE id = %s", (did,))
    with pytest.raises(ValueError, match="Otisky tohoto textu se teprve počítají"):
        s._shody_textu(conn, pn=7)
    # dokument se zastaralými otisky se nenabízí ani jako protějšek
    assert {x["pn"] for x in s._shody_textu(conn, pn=1)["shody"]} == {2, 3}


@pg
def test_bez_tabulky_otisku_citelna_chyba(conn):
    """MCP může naběhnout dřív, než rag-ingest provede migraci."""
    conn.execute("DROP TABLE texty.otisk_stav, texty.otisk")
    try:
        with pytest.raises(ValueError, match="Otisky textů zatím nejsou k dispozici"):
            s._shody_textu(conn, pn=1)
    finally:
        conn.rollback()


@pg
def test_odpoved_se_vejde_do_limitu_i_s_nejvice_dokumenty(conn):
    """Nejvíc dokumentů a pasáží na stránku, dlouhé cesty celků: odpověď musí být pod stropem 60 000 znaků."""
    from hlidac_rag.mcp_server import MAX_ODPOVED

    body = "\n".join(f"{i}. V § {i} se slova „dosavadní znění číslo {i} tohoto ustanovení“ nahrazují slovy „nové "
                     f"znění číslo {i} tohoto ustanovení, které je záměrně dlouhé, aby se počítalo do prahu shody a "
                     f"aby pasáž měla přes dvě stě znaků a každá byla jiná“." for i in range(1, 9))
    for k in range(s.MAX_LIMIT_SHODY + 2):
        # každý dokument má stejné body proložené vlastním (jiným) bodem: osm samostatných pasáží
        text = "\n".join(f"{b}\n{i}. V § {900 + i} se slovo „dokument{k}“ zrušuje." for i, b in enumerate(body.split("\n")))
        _vloz(conn, "pn", 500, 500 + k, "ČÁST PRVNÍ\nZměna zákona " + "o velmi dlouhém názvu " * 12 + "\nČl. I\n"
              + text)
    conn.commit()
    otisky.sync_otisky(conn)
    r = s._shody_textu(conn, pn=500, limit=99, pasazi=99)
    assert r["celkem"] == s.MAX_LIMIT_SHODY + 1 and len(r["shody"]) == s.MAX_LIMIT_SHODY
    assert all(len(x["pasaze"]) == s.MAX_PASAZI and x["pasazi"] == 8 for x in r["shody"])
    assert len(json.dumps(r, ensure_ascii=False, separators=(",", ":"), default=str)) < MAX_ODPOVED // 2
