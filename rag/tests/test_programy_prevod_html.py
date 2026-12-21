"""Testy převodu volebního programu z uložené kopie webové stránky (prevod_html.body_ze_stranky), bez sítě.

Pravidla se zkouší na malé ručně psané stránce se stejnou stavbou, jakou má program STAN 2025; datový soubor
zkouší tests/test_programy_volby_2025.py.
"""
import pytest

from hlidac_rag.programy.prevod_html import body_ze_stranky

ZACATEK = """<!DOCTYPE html><html><head><title>Program</title><style>p { color: red }</style></head><body>
<div id="page"><div id="header"><p>Menu webu</p></div>
<h1><span>Dobrý program</span></h1>
<div><h2><strong>Volební program pro volby 2025</strong></h2><p>Hnutí Starostové a nezávislí</p></div>
"""
KONEC = """<div id="paticka"><h4>PŘIHLASTE SE K ODBĚRU NOVINEK</h4><p>Text patičky.</p><ul><li>Odkaz</li></ul></div>
</div><script>var x = "<p>Text ve skriptu.</p>";</script></body></html>
"""


def kapitola(cislo, nazev, *oddily):
    return (f'<div id="kapitola-{cislo}" class="block block-spacer"><div class="block-spacer-element"></div></div>\n'
            f'<div class="flex__item"><h2><strong>{nazev}</strong></h2></div>\n'
            f'<div class="block block-accordion">{"".join(oddily)}</div>\n')


def oddil(nazev, obsah):
    return (f'<div class="accordion"><div class="accordion__title"><span class="accordion__title-label">{nazev}</span>'
            '<span class="accordion__title-action"><span class="accordion__title-icon"></span></span></div>'
            f'<div class="container accordion__content">{obsah}</div></div>\n')


def body(*kapitoly):
    return [(b.kapitola, b.text, b.kotva) for b in body_ze_stranky(ZACATEK + "".join(kapitoly) + KONEC)]


def test_body_jsou_polozky_seznamu_s_kapitolou_oddilem_a_navestim():
    assert body(
        kapitola(1, "Ekonomika a daně", oddil(
            "Veřejné finance",
            "<p>Cíle:</p><ul><li><p><strong>Udržitelné finance.</strong></p></li>"
            "<li><p>Druhý&nbsp;cíl<br>na dvou\n   řádcích.</p></li></ul>"
            "<p>Řešení:</p><ul><li><p>Zhodnotíme <strong>státní fondy</strong>.</p></li></ul>")),
        kapitola(2, "Školství", oddil("Učitelé", "<p>Cíle:</p><ul><li>Položka bez odstavce.</li></ul>")),
    ) == [("Ekonomika a daně › Veřejné finance › Cíle", "Udržitelné finance.", "kapitola-1"),
          ("Ekonomika a daně › Veřejné finance › Cíle", "Druhý cíl na dvou řádcích.", "kapitola-1"),
          ("Ekonomika a daně › Veřejné finance › Řešení", "Zhodnotíme státní fondy.", "kapitola-1"),
          ("Školství › Učitelé › Cíle", "Položka bez odstavce.", "kapitola-2")]


def test_text_pred_prvni_kapitolou_paticka_a_skripty_se_neberou():
    texty = [t for _k, t, _a in body(kapitola(1, "Ekonomika", oddil("Daně", "<ul><li><p>Jediný bod.</p></li></ul>")))]
    assert texty == ["Jediný bod."]


def test_navesti_a_tucny_podnadpis_plati_do_dalsiho_nebo_do_konce_oddilu():
    assert body(kapitola(
        1, "Ekonomika",
        oddil("Daně",
              "<p>Úvodní odstavec oddílu.</p><p>Cíle:&nbsp;</p><ul><li><p>První cíl.</p></li></ul>"
              "<ul><li>Druhý seznam.</li></ul>"
              "<p>Řešení:</p><p><strong>Podnadpis&nbsp;</strong></p><ul><li>Bod pod podnadpisem.</li></ul>"
              "<p><strong>Další podnadpis</strong></p><ul><li>Bod.</li></ul>"
              "<p>Odstavec <strong>zčásti</strong> tučně.</p>"
              "<p>Cíle:</p><ul><li>Cíl bez podnadpisu.</li></ul>"),
        oddil("Rozpočet", "<ul><li>Seznam bez návěští.</li></ul>"),
        "<p>Odstavec kapitoly mimo oddíl.</p>"),
    ) == [("Ekonomika › Daně", "Úvodní odstavec oddílu.", "kapitola-1"),
          ("Ekonomika › Daně › Cíle", "První cíl.", "kapitola-1"),
          ("Ekonomika › Daně › Cíle", "Druhý seznam.", "kapitola-1"),
          ("Ekonomika › Daně › Řešení › Podnadpis", "Bod pod podnadpisem.", "kapitola-1"),
          ("Ekonomika › Daně › Řešení › Další podnadpis", "Bod.", "kapitola-1"),
          ("Ekonomika › Daně › Řešení › Další podnadpis", "Odstavec zčásti tučně.", "kapitola-1"),
          ("Ekonomika › Daně › Cíle", "Cíl bez podnadpisu.", "kapitola-1"),
          ("Ekonomika › Rozpočet", "Seznam bez návěští.", "kapitola-1"),
          ("Ekonomika", "Odstavec kapitoly mimo oddíl.", "kapitola-1")]


def test_polozka_s_vice_odstavci_je_jeden_bod():
    # stránka má i větu rozdělenou do dvou odstavců jedné položky
    assert body(kapitola(1, "Zdravotnictví", oddil(
        "Prevence", "<p>Řešení:</p><ul><li><p>Podpoříme benefity v oblasti pohybových</p><p>a sportovních aktivit.</p>"
                    "<p>Druhý odstavec položky.</p></li></ul>")),
    ) == [("Zdravotnictví › Prevence › Řešení",
           "Podpoříme benefity v oblasti pohybových a sportovních aktivit. Druhý odstavec položky.", "kapitola-1")]


def test_prazdne_odstavce_a_polozky_se_vynechaji():
    assert body(kapitola(1, "Ekonomika", oddil(
        "Daně", "<p> </p><p>Cíle:</p><ul><li><p>&nbsp;</p></li><li><p>Bod.</p></li></ul><p></p>")),
    ) == [("Ekonomika › Daně › Cíle", "Bod.", "kapitola-1")]


def test_vnorena_polozka_je_samostatny_bod_stejne_jako_text_nadrazene():
    assert body(kapitola(1, "Průmysl", oddil(
        "Podnikání",
        "<p>Řešení:</p><ul><li><strong>Zjednodušíme administrativu.</strong>"
        "<ul><li><strong>Snížíme byrokracii: </strong>"
        "Odstraníme překážky.</li><li>Druhá vnořená.</li></ul></li><li><p>Další položka.</p></li></ul>")),
    ) == [("Průmysl › Podnikání › Řešení", "Zjednodušíme administrativu.", "kapitola-1"),
          ("Průmysl › Podnikání › Řešení", "Snížíme byrokracii: Odstraníme překážky.", "kapitola-1"),
          ("Průmysl › Podnikání › Řešení", "Druhá vnořená.", "kapitola-1"),
          ("Průmysl › Podnikání › Řešení", "Další položka.", "kapitola-1")]


def test_stranka_bez_kapitol_je_chyba():
    with pytest.raises(ValueError, match="žádný bod"):
        body_ze_stranky(ZACATEK + "<p>Jen text.</p>" + KONEC)
