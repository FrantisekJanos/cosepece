"""Testy otisků odstavců (hlidac_rag.texty.otisky): co znamená „doslova stejný“ odstavec a které odstavce
se do váhy shody nepočítají. Zápis do databáze (sync_otisky) běží nad PostgreSQL, bez DATABASE_URL se přeskočí."""
from __future__ import annotations

import os

import pytest

from hlidac_rag.texty import otisky as o
from hlidac_rag.texty.parser import rozdel


def pg(test):
    """Test nad PostgreSQL: bez DATABASE_URL se přeskočí."""
    test = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="bez DATABASE_URL (PostgreSQL)")(test)
    return pytest.mark.pg(test)


# ---------------------------------------------------------------- normalizace

def test_bile_znaky_se_sjednoti():
    assert o.normalizuj("  V § 5\todst. 2 se\u00a0slovo   „a“ zrušuje. ") == "V § 5 odst. 2 se slovo „a“ zrušuje."


def test_neviditelne_znaky_se_vypusti():
    assert o.normalizuj("lobbování \u200bvykonávaly") == o.normalizuj("lobbování vykonávaly")
    assert o.normalizuj("\ufeffZákon") == "Zákon"


def test_vlastni_cislo_bodu_se_neporovnava():
    assert o.normalizuj("1.      V § 16 se slovo „a“ zrušuje.") == o.normalizuj("12. V § 16 se slovo „a“ zrušuje.")
    assert o.normalizuj("1.      V § 16 se slovo „a“ zrušuje.") == "V § 16 se slovo „a“ zrušuje."


def test_pismena_a_cisla_odstavcu_zustavaji():
    assert o.normalizuj("a) jistotu,") == "a) jistotu,"
    assert o.normalizuj("(1) Ministerstvo prověřuje.") == "(1) Ministerstvo prověřuje."
    assert o.normalizuj("X1. V § 16 se doplňuje věta.") == "X1. V § 16 se doplňuje věta."
    assert o.normalizuj("§ 12") == "§ 12"


def test_samotne_cislo_zustava():
    """Řádek jen s číslem (třeba rok v záhlaví) není bod novely."""
    assert o.normalizuj("2026") == "2026"
    assert o.normalizuj("12.") == "12."


def test_jine_zneni_ma_jiny_otisk():
    a = o.otisk(o.normalizuj("Lhůta činí 10 let."))
    assert a == o.otisk(o.normalizuj("Lhůta  činí 10 let. "))
    assert a != o.otisk(o.normalizuj("Lhůta činí 4 roky."))
    assert a != o.otisk(o.normalizuj("lhůta činí 10 let."))      # velikost písmen je součást znění
    assert a != o.otisk(o.normalizuj("Lhůta činí 10 let"))       # i interpunkce
    assert -2**63 <= a < 2**63                                    # vejde se do bigint


# ---------------------------------------------------------------- obvyklé odstavce (váha 0)

UVODNI = ("Zákon č. 40/2009 Sb., trestní zákoník, ve znění zákona č. 306/2009 Sb., zákona č. 181/2011 Sb. "
          "a zákona č. 330/2011 Sb., se mění takto:")


def test_uvodni_veta_novely_je_obvykla():
    assert o.je_uvodni_veta(UVODNI)
    assert o.je_uvodni_veta(UVODNI.replace("se mění takto:", "se mění a doplňuje takto:"))
    assert not o.je_uvodni_veta("V § 5 se za odstavec 1 vkládá nový odstavec 2, který zní:")
    assert not o.je_uvodni_veta("Zákon č. 40/2009 Sb., trestní zákoník, ve znění pozdějších předpisů, se zrušuje.")


NAZEV = ("Návrh poslanců Jana Prvního, Petra Druhého, Lucie Třetí a Karla Čtvrtého na vydání zákona, "
         "kterým se mění zákon č. 40/2009 Sb., trestní zákoník, ve znění pozdějších předpisů")


def test_nazev_tisku_v_zahlavi():
    slova = o.slova_nazvu(NAZEV)
    assert o.je_nazev("k návrhu poslanců Jana Prvního, Petra Druhého, Lucie Třetí a Karla Čtvrtého na vydání "
                      "zákona, kterým se mění zákon č. 40/2009 Sb., trestní zákoník, ve znění pozdějších předpisů", slova)
    # drobná odchylka uprostřed (v názvu chybí jméno) nevadí
    assert o.je_nazev("k návrhu poslanců Jana Prvního, Petra Druhého, Jany Nové, Lucie Třetí a Karla Čtvrtého "
                      "na vydání zákona, kterým se mění zákon č. 40/2009 Sb., trestní zákoník", slova)
    # název zalomený do dvou odstavců a číslo tisku na konci
    assert o.je_nazev("Lucie Třetí a Karla Čtvrtého na vydání zákona, kterým se mění zákon", slova)
    assert o.je_nazev("č. 40/2009 Sb., trestní zákoník, ve znění pozdějších předpisů (sněmovní tisk č. 173)", slova)
    assert not o.je_nazev("V § 5 odst. 2 trestního zákoníku se slovo „zákon“ nahrazuje slovy „jiný právní předpis“.", slova)
    assert not o.je_nazev("trestní zákoník", slova)          # pár slov názvu ještě není název
    assert not o.je_nazev("cokoli", [])


TEXT_PN = """PARLAMENT ČESKÉ REPUBLIKY
Poslanecká sněmovna
2026
Pozměňovací návrh
poslance Jana Vzorového
k vládnímu návrhu zákona o některých pravidlech pro mechanismus uhlíkového vyrovnání na hranicích (tisk 114)

1.      V § 2 odst. 1 se slova „ve formě bankovní záruky“ nahrazují slovy „ve formě bankovní záruky nebo pojištění“.
2.\tV § 3 se doplňuje odstavec 3, který zní:
„(3) Ministerstvo zveřejní výsledek prověření prohlášení způsobem umožňujícím dálkový přístup.“.

Odůvodnění
Návrh rozšiřuje formy jistoty."""
NAZEV_114 = "Vládní návrh zákona o některých pravidlech pro mechanismus uhlíkového vyrovnání na hranicích"


def _odstavce(text=TEXT_PN, druh="pn", nazev=NAZEV_114):
    cely = rozdel(text)
    return cely, o.odstavce(text, [(c.od_znaku, c.poradi) for c in cely], druh=druh, nazev=nazev)


def test_odstavce_jsou_radky_textu_s_mistem_v_celku():
    cely, ods = _odstavce()
    assert [x.poradi for x in ods] == list(range(len(ods)))
    assert len(ods) == 11                                   # prázdné řádky se neukládají
    for x in ods:                                           # posun ukazuje do textu celku (jako get_cel.offset_znaku)
        cel = cely[x.cel_poradi]
        radek = cel.text[x.od_znaku:].split("\n")[0]
        assert o.otisk(o.normalizuj(radek)) == x.otisk
        assert x.znaku == len(o.normalizuj(radek))


def test_vaha_kratke_zahlavi_a_nazev_se_nepocitaji():
    _, ods = _odstavce()
    vahy = [x.vaha for x in ods]
    assert vahy[:5] == [0, 0, 0, 0, 0]                      # krátké řádky záhlaví
    assert vahy[5] == 0                                     # název tisku, ke kterému PN patří
    assert vahy[6] == ods[6].znaku > o.MIN_ODSTAVEC         # bod novely se počítá celou délkou (bez čísla bodu)
    assert ods[6].znaku == len("V § 2 odst. 1 se slova „ve formě bankovní záruky“ nahrazují slovy „ve formě "
                               "bankovní záruky nebo pojištění“.")
    assert vahy[9] == 0 and vahy[10] == 0                   # „Odůvodnění“ a krátká věta


def test_nazev_se_hleda_jen_v_zahlavi_pn():
    """Stejná věta dál v textu nebo v textu tisku je znění, ne záhlaví."""
    veta = "k vládnímu návrhu zákona o některých pravidlech pro mechanismus uhlíkového vyrovnání na hranicích"
    text = "\n".join(["Řádek výplně číslo %d, který je dost dlouhý na to, aby se počítal." % i
                      for i in range(o.ZAHLAVI_ODSTAVCU)] + [veta])
    ods = o.odstavce(text, [(0, 0)], druh="pn", nazev=NAZEV_114)
    assert ods[-1].vaha == ods[-1].znaku
    ods = o.odstavce(veta, [(0, 0)], druh="tisk", nazev=NAZEV_114)
    assert ods[0].vaha == ods[0].znaku
    ods = o.odstavce(veta, [(0, 0)], druh="pn", nazev=NAZEV_114)
    assert ods[0].vaha == 0


def test_cele_zahlavi_pn_az_po_nazev_tisku_ma_vahu_nula():
    """Dlouhý výčet předkladatelů a oddělovací čára před názvem tisku shodu nezakládají."""
    jmena = "poslanců Jana Prvního, Petra Druhého, Marie Třetí, Evy Čtvrté, Karla Pátého a Aleny Šesté z Horní Dolní"
    zmena = "V § 2 odst. 1 se slova „ve formě bankovní záruky“ nahrazují slovy „ve formě bankovní záruky nebo pojištění“."
    text = "\n".join(["_" * 70, "Pozměňovací návrh", jmena,
                      "k vládnímu návrhu zákona o některých pravidlech pro mechanismus uhlíkového vyrovnání na hranicích",
                      zmena])
    ods = o.odstavce(text, [(0, 0)], druh="pn", nazev=NAZEV_114)
    assert [x.vaha for x in ods] == [0, 0, 0, 0, len(zmena)]
    # bez názvu tisku se záhlaví nepozná: jména váhu mají, čára bez písmen ne
    ods = o.odstavce(text, [(0, 0)], druh="pn", nazev=None)
    assert [x.vaha > 0 for x in ods] == [False, False, True, True, True]


def test_uvodni_veta_ma_vahu_nula():
    ods = o.odstavce(UVODNI, [(0, 0)], druh="tisk", nazev=None)
    assert ods[0].vaha == 0 and ods[0].znaku == len(UVODNI)


def test_dokument_bez_celku_nema_odstavce():
    assert o.odstavce("Text bez celků.", [], druh="tisk", nazev=None) == []


# ---------------------------------------------------------------- zápis do databáze

SCHEMA = "test_otisky_php"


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
    c.execute(f"INSERT INTO {SCHEMA}.tisky VALUES (1, 114, %s)", (NAZEV_114,))
    c.execute(f"SET search_path TO {SCHEMA}, public")
    c.execute("TRUNCATE texty.dokument CASCADE")
    c.commit()
    yield c
    c.rollback()
    c.execute("TRUNCATE texty.dokument CASCADE")
    c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    c.commit()
    c.close()


def _vloz(conn, druh, ct, pn, text, verze="puvodni"):
    """Dokument rozdělený na celky tak, jak ho zapisuje ingest textů."""
    did = conn.execute("""INSERT INTO texty.dokument (druh, ct, cislo_pn, verze, zdroj_textu, text, hash, znaku,
                                                      rozdeleno_at)
                          VALUES (%s, %s, %s, %s, 'vlastni_stazeni', %s, md5(%s), %s, now()) RETURNING id""",
                       (druh, ct, pn, verze, text, text, len(text))).fetchone()[0]
    for c in rozdel(text):
        conn.execute("""INSERT INTO texty.cel (dokument_id, poradi, typ, oznaceni, cesta, meni_zakon, text, znaku,
                                               od_znaku) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                     (did, c.poradi, c.typ, c.oznaceni, c.cesta, c.meni_zakon, c.text, len(c.text), c.od_znaku))
    conn.commit()
    return did


@pg
def test_sync_otisky_zapise_a_podruhe_nic_nedela(conn):
    did = _vloz(conn, "pn", 114, 5, TEXT_PN)
    assert o.sync_otisky(conn) == {"dokumentu": 1, "odstavcu": 11, "chyby": 0}
    radky = conn.execute("SELECT poradi, cel_poradi, znaku, vaha FROM texty.otisk WHERE dokument_id = %s "
                         "ORDER BY poradi", (did,)).fetchall()
    assert len(radky) == 11
    assert radky[5][3] == 0 and radky[6][3] == radky[6][2]      # název tisku z tabulky tisky váhu nemá, bod ano
    assert o.sync_otisky(conn) == {"dokumentu": 0, "odstavcu": 0, "chyby": 0}


@pg
def test_sync_otisky_prepocita_po_novem_rozdeleni_a_po_zmene_verze(conn, monkeypatch):
    did = _vloz(conn, "pn", 114, 5, TEXT_PN)
    o.sync_otisky(conn)
    # nové rozdělení (změna textu): ingest smaže celky, zapíše nové a nastaví nový čas rozdeleno_at
    conn.execute("DELETE FROM texty.cel WHERE dokument_id = %s", (did,))
    novy = "1. V § 2 odst. 1 se slova „ve formě bankovní záruky“ nahrazují slovy „v penězích“."
    conn.execute("UPDATE texty.dokument SET text = %s, rozdeleno_at = now() + interval '1 second' WHERE id = %s",
                 (novy, did))
    for c in rozdel(novy):
        conn.execute("""INSERT INTO texty.cel (dokument_id, poradi, typ, oznaceni, cesta, text, znaku, od_znaku)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                     (did, c.poradi, c.typ, c.oznaceni, c.cesta, c.text, len(c.text), c.od_znaku))
    conn.commit()
    assert o.sync_otisky(conn) == {"dokumentu": 1, "odstavcu": 1, "chyby": 0}
    assert conn.execute("SELECT count(*) FROM texty.otisk").fetchone()[0] == 1
    monkeypatch.setattr(o, "VERZE", o.VERZE + 1)                # změna pravidel = přepočet všeho
    assert o.sync_otisky(conn) == {"dokumentu": 1, "odstavcu": 1, "chyby": 0}


@pg
def test_sync_otisky_nezmeni_celky_ani_dokument(conn):
    """Otisky nesmí spustit nové embeddingy: indexer hlídá texty.cel a texty.dokument, ty zůstávají beze změny."""
    _vloz(conn, "pn", 114, 5, TEXT_PN)
    pred = conn.execute("SELECT md5(string_agg(c::text, '|' ORDER BY id)) FROM texty.cel c").fetchone()[0]
    pred_d = conn.execute("SELECT md5(string_agg(d::text, '|' ORDER BY id)) FROM texty.dokument d").fetchone()[0]
    o.sync_otisky(conn)
    assert pred == conn.execute("SELECT md5(string_agg(c::text, '|' ORDER BY id)) FROM texty.cel c").fetchone()[0]
    assert pred_d == conn.execute("SELECT md5(string_agg(d::text, '|' ORDER BY id)) FROM texty.dokument d").fetchone()[0]


@pg
def test_smazany_dokument_vezme_otisky_s_sebou(conn):
    did = _vloz(conn, "pn", 114, 5, TEXT_PN)
    o.sync_otisky(conn)
    conn.execute("DELETE FROM texty.dokument WHERE id = %s", (did,))
    conn.commit()
    assert conn.execute("SELECT count(*) FROM texty.otisk").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM texty.otisk_stav").fetchone()[0] == 0


@pg
def test_dokument_bez_celku_se_oznaci_a_neopakuje(conn):
    """Dokument, jehož dělení selhalo (rozdeleno_at je, celky nejsou), neblokuje frontu."""
    conn.execute("""INSERT INTO texty.dokument (druh, ct, cislo_pn, verze, zdroj_textu, text, hash, znaku, rozdeleno_at,
                                                chyba) VALUES ('tisk', 9, 0, 'puvodni', 'vlastni_stazeni', 'x', 'h', 1,
                                                               now(), 'dělení selhalo')""")
    conn.commit()
    assert o.sync_otisky(conn) == {"dokumentu": 1, "odstavcu": 0, "chyby": 0}
    assert o.sync_otisky(conn) == {"dokumentu": 0, "odstavcu": 0, "chyby": 0}


@pg
def test_chyba_jednoho_dokumentu_nezablokuje_ostatni(conn, monkeypatch):
    prvni = _vloz(conn, "pn", 114, 5, TEXT_PN)
    _vloz(conn, "pn", 114, 6, TEXT_PN)
    puvodni = o.odstavce

    def vadne(text, cely, **kw):
        if vadne.poprve:
            vadne.poprve = False
            raise RuntimeError("vadný dokument")
        return puvodni(text, cely, **kw)

    vadne.poprve = True
    monkeypatch.setattr(o, "odstavce", vadne)
    assert o.sync_otisky(conn) == {"dokumentu": 1, "odstavcu": 11, "chyby": 1}
    assert conn.execute("SELECT count(*) FROM texty.otisk WHERE dokument_id = %s", (prvni,)).fetchone()[0] == 0
    assert o.sync_otisky(conn) == {"dokumentu": 1, "odstavcu": 11, "chyby": 0}      # další běh ho dožene
