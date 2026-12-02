"""Testy rozdělení programového dokumentu na body (hlidac_rag.programy.parser), bez sítě a bez databáze.

Vzorem je uložená kopie stránky programového prohlášení vlády z vlada.gov.cz (tests/fixtures/programy/vlada-2026.html,
staženo 27. 10. 2026) a malé ručně psané stránky pro okrajové případy.
"""
from pathlib import Path

import pytest

from hlidac_rag.programy.parser import NeuplnaStranka, dekoduj, otisk, rozdel
from hlidac_rag.programy.zdroje import ZDROJE, Zdroj

STRANKA = Path(__file__).parent / "fixtures" / "programy" / "vlada-2026.html"
VLADA = next(z for z in ZDROJE if z.klic == "vlada-2026")


@pytest.fixture(scope="module")
def body():
    return rozdel(dekoduj(STRANKA.read_bytes()), VLADA)


def maly(**zmeny) -> Zdroj:
    """Zdroj pro ručně psané stránky: kontejner <article class="article">, kapitoly „N. název“."""
    zaklad = dict(klic="test", nazev="Test", vlastnik="vlastník", druh="vlada", datum="2026-01-05",
                  url="https://example.org/program/", kontejner=("article", "class", "article"), od=r"^1\. ",
                  vzor_kapitoly=r"^\d+\. ", min_bodu=1)
    return Zdroj(**{**zaklad, **zmeny})


def test_zdroje_maji_jedinecny_klic_a_adresu_https():
    assert len({z.klic for z in ZDROJE}) == len(ZDROJE)
    assert all(z.url.startswith("https://") and z.min_bodu > 0 for z in ZDROJE)
    assert VLADA.url == "https://vlada.gov.cz/cz/vlada/programove-prohlaseni/programove-prohlaseni-vlady-224629/"


def test_udaje_zdroje_jsou_na_strance_zdroje():
    """Vlastník a datum nejsou z hlavy: stránka je uvádí doslova."""
    stranka = dekoduj(STRANKA.read_bytes())
    assert "Vláda Andreje Babiše schválila dne 5. ledna 2026 své programové prohlášení." in stranka
    assert VLADA.vlastnik == "vláda Andreje Babiše" and VLADA.datum == "2026-01-05"
    assert VLADA.nazev == "Programové prohlášení vlády Andreje Babiše"


def test_prohlaseni_vlady_pocet_a_rozsah_bodu(body):
    assert len(body) == 410
    assert [b.poradi for b in body] == list(range(1, 411))
    assert sum(len(b.text) for b in body) == 93310
    assert max(len(b.text) for b in body) == 1145
    assert all(b.text == " ".join(b.text.split()) and b.text for b in body)


def test_prohlaseni_vlady_zacina_preambuli_a_konci_digitalizaci(body):
    assert body[0].kapitola == "1. Preambule a zásadní priority vlády"
    assert body[0].text.startswith("Česká republika stojí na prahu období, kdy je nutné obnovit důvěru občanů")
    assert body[0].kotva == "preambule_a_priority"
    assert body[-1].kapitola == "18. Digitalizace › Měření přínosů a odpovědnost za výsledky"
    assert body[-1].text.endswith("Odpovědnost za výsledky bude jednoznačně přiřazena.")
    assert body[-1].kotva == "digitalizace"


def test_prohlaseni_vlady_ma_18_kapitol_v_poradi(body):
    kapitoly = list(dict.fromkeys(b.kapitola.split(" › ")[0] for b in body))
    assert len(kapitoly) == 18
    assert [k.split(". ")[0] for k in kapitoly] == [str(n) for n in range(1, 19)]
    assert kapitoly[2] == "3. Vnitřní bezpečnost a veřejná správa"
    assert kapitoly[10] == "11. Zdravotnictví"


def test_kapitola_s_oddilem(body):
    b = next(b for b in body if b.text.startswith("Zákonnými podpůrnými mechanismy současně udržíme"))
    assert b.kapitola == ("7. Hospodářství, průmysl a energetika › "
                          "Výstavba plynových energetických zdrojů a udržení stabilních zdrojů energie")
    assert b.kotva == "hospodarstvi_prumysl_energetika"
    assert any(b.kapitola == "3. Vnitřní bezpečnost a veřejná správa › Více policistů v ulicích, méně byrokracie"
               for b in body)


def test_mezititulek_oznaceny_jako_kapitola_zustane_v_kapitole(body):
    """Na stránce je mezititulek „Podpora primární péče…“ označen <h2> jako kapitoly. Není číslovaný, takže je to
    oddíl kapitoly 11, ne nová kapitola: body pod ním si nechají kapitolu i její kotvu."""
    zdravi = [b for b in body if b.kapitola.startswith("11. Zdravotnictví")]
    assert len(zdravi) == 48
    assert zdravi[0].kapitola == "11. Zdravotnictví"
    assert zdravi[1].kapitola == "11. Zdravotnictví › Podpora primární péče a prevence nemocí"
    assert zdravi[-1].kapitola == "11. Zdravotnictví › Posílení odolnosti zdravotnického systému"
    assert {b.kotva for b in zdravi} == {"zdravotnictvi"}


def test_kazdy_bod_ma_kotvu_kapitoly(body):
    assert all(b.kotva for b in body)
    assert len({b.kotva for b in body}) == 18


def test_text_mimo_clanek_a_obsah_se_neberou(body):
    texty = " ".join(b.text for b in body)
    assert "Připojené dokumenty" not in texty and "Sdílet článek" not in texty
    assert "Publikováno 5. 1. 2026" not in texty
    # obsah (odkazy na kapitoly) je před první kapitolou
    assert not any(b.text == "Finance a hospodaření státu" for b in body)


def test_polozka_seznamu_je_jeden_bod_i_s_radkovym_zlomem(body):
    b = next(b for b in body if b.text.startswith("Spravedlivé důchody a funkční sociální systém:"))
    assert "Důchodový věk bude zastropován na 65 letech. Vláda obnoví spravedlivý systém valorizací" in b.text
    assert b.kapitola == "1. Preambule a zásadní priority vlády › Hlavní strategické směry vlády"


def test_otisk_je_stabilni_a_pozna_zmenu(body):
    assert otisk(body) == otisk(rozdel(dekoduj(STRANKA.read_bytes()), VLADA))
    assert len(otisk(body)) == 64
    jine = rozdel(dekoduj(STRANKA.read_bytes().replace("zastropován na 65 letech".encode(),
                                                       "zastropován na 67 letech".encode())), VLADA)
    assert len(jine) == len(body) and otisk(jine) != otisk(body)


MALA = """<html><head><meta charset="utf-8"><title>Program</title></head><body>
<nav><p>Navigace webu, která do programu nepatří.</p></nav>
<article class="article">
<h1>Program</h1><p>Úvodní věta před první kapitolou.</p>
<ol><li><a href="#a">První kapitola</a></li></ol>
<h2><a id="a" name="a"></a>1. První kapitola</h2>
<p>První  bod
 programu.</p>
<script>var x = "skript do programu nepatří";</script>
<h4>Oddíl A</h4>
<p>Druhý bod &ndash; s&nbsp;entitami.</p>
<ul><li>Třetí bod<br>na dvou řádcích.</li></ul>
<h2 id="b">2. Druhá kapitola</h2>
<p>Čtvrtý bod.</p>
<p> </p>
<div><article class="vnoreny"><p>Pátý bod ve vnořeném článku.</p></article></div>
<p>Šestý bod za vnořeným článkem.</p>
</article>
<article class="article"><h2>3. Jiný článek</h2><p>Bod z jiného článku se nebere.</p></article>
<p>Patička.</p></body></html>"""


def test_mala_stranka_body_kapitoly_a_kotvy():
    body = rozdel(MALA, maly())
    assert [(b.poradi, b.kapitola, b.text, b.kotva) for b in body] == [
        (1, "1. První kapitola", "První bod programu.", "a"),
        (2, "1. První kapitola › Oddíl A", "Druhý bod – s entitami.", "a"),
        (3, "1. První kapitola › Oddíl A", "Třetí bod na dvou řádcích.", "a"),
        (4, "2. Druhá kapitola", "Čtvrtý bod.", "b"),
        (5, "2. Druhá kapitola", "Pátý bod ve vnořeném článku.", "b"),
        (6, "2. Druhá kapitola", "Šestý bod za vnořeným článkem.", "b"),
    ]


def test_opakovana_veta_zustane_text_se_nemeni():
    html = ('<article class="article"><h2>1. Kapitola</h2><p>Stejný bod.</p><p>Stejný bod.</p>'
            "<h2>2. Kapitola</h2><p>Stejný bod.</p></article>")
    assert [(b.poradi, b.kapitola, b.text) for b in rozdel(html, maly())] == [
        (1, "1. Kapitola", "Stejný bod."), (2, "1. Kapitola", "Stejný bod."), (3, "2. Kapitola", "Stejný bod.")]


def test_neuzavreny_kontejner_je_neuplna_stranka():
    """Stránka uříznutá uprostřed článku (chyba serveru, přerušené spojení) nesmí projít jako kratší program."""
    with pytest.raises(NeuplnaStranka):
        rozdel('<article class="article"><h2>1. Kapitola</h2><p>První bod.</p><p>Druhý', maly())
    raw = STRANKA.read_bytes()
    uriznuta = raw[:raw.index(b'id="digitalizace"')]
    with pytest.raises(NeuplnaStranka):
        rozdel(dekoduj(uriznuta), VLADA)


def test_bez_kontejneru_nebo_zacatku_nejsou_zadne_body():
    assert rozdel("<html><body><h2>1. Kapitola</h2><p>Bod mimo článek.</p></body></html>", maly()) == []
    assert rozdel('<article class="article"><h2>Úvod</h2><p>Bod bez číslované kapitoly.</p></article>', maly()) == []


def test_dekoduj_podle_znakove_sady_stranky():
    assert dekoduj("<meta charset=\"utf-8\"><p>žluťoučký</p>".encode("utf-8")).endswith("<p>žluťoučký</p>")
    cp = '<meta http-equiv="Content-Type" content="text/html; charset=windows-1250"><p>žluťoučký</p>'
    assert dekoduj(cp.encode("windows-1250")).endswith("<p>žluťoučký</p>")
    # neznámá sada nebo vadné bajty běh neshodí
    assert "kůň" in dekoduj('<meta charset="neznama-sada"><p>kůň</p>'.encode("utf-8"))
    assert dekoduj(b"<p>\xff\xfe</p>").startswith("<p>")
