"""Testy rozdělení programového dokumentu na body (hlidac_rag.programy.parser), bez sítě a bez databáze.

Vzorem je uložená kopie stránky programového prohlášení vlády z vlada.gov.cz (tests/fixtures/programy/vlada-2026.html,
staženo 27. 10. 2026) a malé ručně psané stránky pro okrajové případy.
"""
from pathlib import Path

import pytest

from hlidac_rag.programy import prevod_html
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


def test_kazdy_zdroj_je_uplny():
    """Údaje stránky i `min_bodu` mají výchozí hodnotu: zdroj, kterému chybí, by spadl až za běhu, nebo by přišel
    o pojistku proti jiné stránce pod stejnou adresou."""
    for z in ZDROJE:
        assert z.min_bodu >= 100, z.klic
        if z.soubor:
            # datový soubor je z PDF, nebo z archivní kopie stránky, a pak má převod v prevod_html
            assert z.url.endswith(".pdf") != (z.klic in prevod_html.PREVODY), z.klic
            assert z.soubor == f"{z.klic}.json" and z.kontejner is None and not z.tucny_odstavec_je_oddil, z.klic
        else:
            assert z.kontejner and z.od and z.vzor_kapitoly, z.klic
    assert VLADA.url == "https://vlada.gov.cz/cz/vlada/programove-prohlaseni/programove-prohlaseni-vlady-224629/"


def test_udaje_zdroje_jsou_na_strance_zdroje():
    """Vlastník a datum nejsou z hlavy: stránka je uvádí doslova."""
    stranka = dekoduj(STRANKA.read_bytes())
    assert "Vláda Andreje Babiše schválila dne 5. ledna 2026 své programové prohlášení." in stranka
    assert VLADA.vlastnik == "vláda Andreje Babiše" and VLADA.datum == "2026-01-05"
    assert VLADA.nazev == "Programové prohlášení vlády Andreje Babiše"


def test_prohlaseni_vlady_pocet_a_rozsah_bodu(body):
    assert len(body) == 403
    assert [b.poradi for b in body] == list(range(1, 404))
    assert sum(len(b.text) for b in body) == 93317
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


def test_prohlaseni_vlady_veta_rozdelena_do_dvou_odstavcu_je_jeden_bod(body):
    """Stránka má sedm vět rozdělených do dvou odstavců (<p>…při řízení</p><p>pod vlivem alkoholu…</p>).
    Odstavec, ve kterém věta neskončila, není celý bod: pokračuje dalším odstavcem."""
    assert all(b.text[-1] in ".:" for b in body)
    b = next(b for b in body if b.text.startswith("Předložíme protidrogovou novelu trestního zákona"))
    assert "Zpřísníme tresty osobám, které při řízení pod vlivem alkoholu nebo drog způsobí těžkou újmu" in b.text
    assert b.text.endswith(".") and b.kapitola == "6. Právo a spravedlnost" and b.kotva == "pravo_a_spravedlnost"
    b = next(b for b in body if b.text.startswith("Zmodernizujeme trestní řád a občanský soudní řád"))
    assert "aby odpovídaly potřebám 21. století a zajistily spravedlnost všem stranám." in b.text
    assert sum("jejich využívání však musí být vždy se souhlasem vyučujícího." in b.text for b in body) == 1
    assert not any(b.text.startswith(("pod vlivem alkoholu", "21. století", "souhlasem vyučujícího")) for b in body)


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


# ---- upravené znění prohlášení vlády Petra Fialy z 1. 3. 2023 (stránka bez číslovaných kapitol)

UPRAVENE = next(z for z in ZDROJE if z.klic == "vlada-2022-upravene")
STRANKA_UPRAVENE = STRANKA.with_name("vlada-2022-upravene.html")     # staženo 4. 12. 2026


@pytest.fixture(scope="module")
def upravene():
    return rozdel(dekoduj(STRANKA_UPRAVENE.read_bytes()), UPRAVENE)


def test_rozsireni_parseru_nemeni_body_prohlaseni_2026(body):
    """Dokument vlada-2026 je v produkci uložený: jiný otisk by ingest odmítl jako změnu textu. Otisk se změnil
    jednou, spojením sedmi vět rozdělených do dvou odstavců (410 → 403 bodů); do té doby platil e78ec1c9…"""
    assert otisk(body) == "4bd94ee5ca83b1b514d702becff68fd591f6048812046099faac5d306eb26d47"


def test_upravene_zneni_udaje_zdroje_jsou_na_strance():
    stranka = dekoduj(STRANKA_UPRAVENE.read_bytes())
    assert ("Vláda Petra Fialy schválila 6. ledna 2022 Programové prohlášení vlády České republiky. Jeho upravenou "
            "podobu schválil kabinet na jednání ve středu 1. března 2023.") in stranka
    assert UPRAVENE.vlastnik == "vláda Petra Fialy" and UPRAVENE.datum == "2023-03-01"
    assert UPRAVENE.url == "https://vlada.gov.cz/cz/programove-prohlaseni-vlady-193547/"
    assert "1. 3. 2023" in UPRAVENE.nazev and UPRAVENE.nazev.startswith("Programové prohlášení vlády Petra Fialy")


def test_upravene_zneni_pocet_a_rozsah_bodu(upravene):
    assert len(upravene) == 615
    assert [b.poradi for b in upravene] == list(range(1, 616))
    assert max(len(b.text) for b in upravene) == 901
    assert all(b.text == " ".join(b.text.split()) and b.text for b in upravene)
    assert not any(z in b.text or z in b.kapitola for b in upravene for z in ("\u200b", "\xad"))
    # stránka má ve třech slovech měkký rozdělovník (&shy;): v textu bodu by slovo nešlo najít
    assert sum("&shy;" in r for r in dekoduj(STRANKA_UPRAVENE.read_bytes()).splitlines()) == 3
    assert any("systém podpory" in b.text for b in upravene) and any("totalitních" in b.text for b in upravene)


def test_upravene_zneni_ma_19_kapitol_s_kotvami(upravene):
    kapitoly = list(dict.fromkeys(b.kapitola.split(" › ")[0] for b in upravene))
    assert kapitoly == [
        "Preambule", "Veřejné finance", "Průmysl a obchod", "Sociální a rodinná politika", "Zdravotnictví",
        "Vzdělávání a sport", "Věda, výzkum a inovace", "Kultura", "Zahraniční politika", "Evropské záležitosti",
        "Obrana", "Vnitřní bezpečnost a veřejná správa", "Digitalizace", "Regionální a místní rozvoj", "Doprava",
        "Zemědělství", "Životní prostředí", "Spravedlnost a právo", "Legislativa"]
    assert len({b.kotva for b in upravene}) == 19 and all(b.kotva for b in upravene)
    assert {b.kotva for b in upravene if b.kapitola.startswith("Zahraniční politika")} == {"zahranicni_politika"}


def test_upravene_zneni_zacatek_a_konec(upravene):
    assert upravene[0].kapitola == "Preambule" and upravene[0].kotva == "preambule"
    assert upravene[0].text.startswith("Nová vláda České republiky přichází požádat o důvěru Poslaneckou sněmovnu")
    assert upravene[-1].kapitola == "Legislativa › Konzervativní změny Ústavy"
    assert upravene[-1].text.startswith("Budeme uplatňovat konzervativní přístup k Ústavě ČR")
    texty = " ".join(b.text for b in upravene)
    assert "Publikováno 1. 3. 2023" not in texty and "Jeho upravenou podobu schválil kabinet" not in texty


def test_upravene_zneni_tucny_odstavec_je_oddil_ne_bod(upravene):
    """Oddíly na stránce nejsou nadpisy, ale odstavce psané celé tučně."""
    assert not any(b.text in ("Stabilizace veřejných financí", "Preambule", "Finance", "Konzervativní změny Ústavy")
                   for b in upravene)
    b = next(b for b in upravene if b.text.startswith("Naše země potřebuje odpovědnou rozpočtovou politiku"))
    assert b.kapitola == "Preambule › Stabilizace veřejných financí"
    b = next(b for b in upravene if b.text.startswith("Ozdravení veřejných financí a obnovení důvěry občanů"))
    assert b.kapitola == "Veřejné finance › Preambule" and b.kotva == "verejne_finance"


def test_upravene_zneni_dva_oddily_po_sobe_se_skladaji(upravene):
    """Za nadpisem „Finance“ stojí hned další („Zdravé veřejné finance“): žádný se neztratí, cesta nese oba.
    Další oddíl za bodem už nahrazuje celou cestu oddílů."""
    b = next(b for b in upravene if b.text.startswith("Ve spolupráci s Národní rozpočtovou radou (NRR)"))
    assert b.kapitola == "Veřejné finance › Finance › Zdravé veřejné finance"
    b = next(b for b in upravene if b.text.startswith("Zvýšíme limit pro povinnou registraci k DPH"))
    assert b.kapitola == "Veřejné finance › Podpora zaměstnanců a podnikání"


def test_tucny_odstavec_je_oddil_jen_kdyz_to_zdroj_rika():
    html = ('<article class="article"><h2>1. Kapitola</h2><p><strong>Tučný odstavec</strong></p><p>Bod.</p>'
            "<p><b>Celý</b> <strong><em>tučně</em></strong></p><p><strong>Zčásti</strong> tučný bod.</p>"
            "<ul><li><strong>Tučná položka seznamu je bod.</strong></li></ul><p>Poslední.</p></article>")
    assert [(b.kapitola, b.text) for b in rozdel(html, maly())] == [
        ("1. Kapitola", "Tučný odstavec"), ("1. Kapitola", "Bod."), ("1. Kapitola", "Celý tučně"),
        ("1. Kapitola", "Zčásti tučný bod."), ("1. Kapitola", "Tučná položka seznamu je bod."),
        ("1. Kapitola", "Poslední.")]
    assert [(b.kapitola, b.text) for b in rozdel(html, maly(tucny_odstavec_je_oddil=True))] == [
        ("1. Kapitola › Tučný odstavec", "Bod."), ("1. Kapitola › Celý tučně", "Zčásti tučný bod."),
        ("1. Kapitola › Celý tučně", "Tučná položka seznamu je bod."), ("1. Kapitola › Celý tučně", "Poslední.")]


def test_neuzavrena_tucna_znacka_nezmeni_dalsi_odstavce_na_oddily():
    html = ('<article class="article"><h2>1. Kapitola</h2><p><strong>Oddíl</p><p>První bod.</p>'
            "<p>Druhý bod.</p></article>")
    assert [(b.kapitola, b.text) for b in rozdel(html, maly(tucny_odstavec_je_oddil=True))] == [
        ("1. Kapitola › Oddíl", "První bod."), ("1. Kapitola › Oddíl", "Druhý bod.")]


def test_neviditelne_znaky_se_z_textu_vypousti():
    """Měkký rozdělovník a mezera nulové šířky nejsou text: slovo s nimi by fulltext nenašel."""
    html = ('<article class="article"><h2>1. Kapi&shy;tola&#8203;</h2><p>Pod&shy;pory a&#8203; pod\xadmínky.</p>'
            "<ul><li>&#8203;</li><li>Druhý bod.</li></ul></article>")
    assert [(b.kapitola, b.text) for b in rozdel(html, maly())] == [
        ("1. Kapitola", "Podpory a podmínky."), ("1. Kapitola", "Druhý bod.")]


def test_tucny_odstavec_bez_bodu_pod_sebou_se_neztrati():
    """Tučný odstavec, za kterým nejde žádný bod (konec kapitoly nebo programu), není nadpis oddílu, ale text:
    zůstane jako bod, ať z programu nic nezmizí."""
    html = ('<article class="article"><h2>1. První</h2><p><strong>Oddíl</strong></p><p>Bod.</p>'
            "<p><strong>Tučná věta na konci kapitoly.</strong></p><h2>2. Druhá</h2>"
            "<p><strong>A</strong></p><p><strong>B</strong></p></article>")
    assert [(b.poradi, b.kapitola, b.text) for b in rozdel(html, maly(tucny_odstavec_je_oddil=True))] == [
        (1, "1. První › Oddíl", "Bod."), (2, "1. První", "Tučná věta na konci kapitoly."),
        (3, "2. Druhá", "A"), (4, "2. Druhá", "B")]


def nedokoncena(telo: str) -> str:
    return f'<article class="article"><h2 id="a">1. Kapitola</h2>{telo}</article>'


def test_odstavec_bez_konce_vety_pokracuje_dalsim_odstavcem():
    """Věta rozdělená do dvou i tří odstavců je jeden bod; spojuje se mezerou a text se jinak nemění."""
    body = rozdel(nedokoncena("<p>První bod.</p><p>Zpřísníme tresty osobám, které při řízení</p>"
                              "<p>pod vlivem alkoholu,</p><p>nebo drog způsobí újmu. Druhá věta.</p><p>Třetí bod.</p>"),
                  maly())
    assert [(b.poradi, b.text) for b in body] == [
        (1, "První bod."),
        (2, "Zpřísníme tresty osobám, které při řízení pod vlivem alkoholu, nebo drog způsobí újmu. Druhá věta."),
        (3, "Třetí bod.")]
    assert {(b.kapitola, b.kotva) for b in body} == {("1. Kapitola", "a")}


def test_odstavec_ukonceny_interpunkci_se_nespojuje():
    """Tečka, dvojtečka, středník, otazník, vykřičník a výpustka větu končí, i když za nimi stojí uvozovka nebo
    závorka; bod uvozující výčet dvojtečkou zůstává samostatný."""
    texty = ["Zajistíme:", "více peněz;", "Proč?", "Hotovo!", "A tak dále…", "Program „Trenéři do škol.“",
             "Zákon (viz kapitola 2.)", "Poslední bod."]
    body = rozdel(nedokoncena("".join(f"<p>{x}</p>" for x in texty)), maly())
    assert [b.text for b in body] == texty


def test_polozka_seznamu_bez_tecky_se_nespojuje():
    """Položky výčtu se často píšou bez tečky: spojují se jen odstavce, ne položky seznamu ani odstavec s položkou."""
    body = rozdel(nedokoncena("<p>Odstavec bez tečky</p><ul><li>první položka</li><li>druhá položka</li></ul>"
                              "<p>odstavec za seznamem.</p>"), maly())
    assert [b.text for b in body] == ["Odstavec bez tečky", "první položka", "druhá položka", "odstavec za seznamem."]


def test_nedokonceny_odstavec_se_pres_nadpis_nespojuje():
    """Odstavec bez konce věty před nadpisem oddílu nebo kapitoly zůstane sám: text pod jiným nadpisem je jiný bod."""
    body = rozdel(nedokoncena("<p>Odstavec bez tečky</p><h4>Oddíl</h4><p>bod oddílu bez tečky</p>"
                              '<h2 id="b">2. Druhá</h2><p>bod druhé kapitoly.</p>'), maly())
    assert [(b.kapitola, b.text) for b in body] == [
        ("1. Kapitola", "Odstavec bez tečky"), ("1. Kapitola › Oddíl", "bod oddílu bez tečky"),
        ("2. Druhá", "bod druhé kapitoly.")]


def test_odstavec_cely_tucne_se_nespojuje_ani_kdyz_neni_oddil():
    """Odstavec celý tučně je mezititulek psaný odstavcem: větu nezačíná ani nedokončuje, i když ho zdroj za oddíl
    nepovažuje. Odstavec tučný jen zčásti je běžný text."""
    body = rozdel(nedokoncena("<p>Odstavec bez tečky</p><p><strong>Mezititulek</strong></p><p>Bod pod ním.</p>"
                              "<p><strong>Zčásti</strong> tučný bez tečky</p><p>s pokračováním.</p>"), maly())
    assert [b.text for b in body] == ["Odstavec bez tečky", "Mezititulek", "Bod pod ním.",
                                      "Zčásti tučný bez tečky s pokračováním."]


def test_nedokonceny_odstavec_se_s_tucnym_oddilem_nespojuje():
    """Na stránce s oddíly z tučných odstavců je tučný odstavec nadpis oddílu, ne pokračování věty, a jeho text se
    k dalšímu bodu nepřipojí; tučný odstavec bez bodu pod sebou zůstane samostatný bod."""
    body = rozdel(nedokoncena("<p>Odstavec bez tečky</p><p><strong>Finance</strong></p><p>Bod financí.</p>"
                              "<p><strong>Oddíl bez bodu</strong></p>"), maly(tucny_odstavec_je_oddil=True))
    assert [(b.kapitola, b.text) for b in body] == [
        ("1. Kapitola", "Odstavec bez tečky"), ("1. Kapitola › Finance", "Bod financí."),
        ("1. Kapitola", "Oddíl bez bodu")]
