"""Testy převodu sázeného PDF na body (prevod_pdf.body_podle_pisem), bez sítě, databáze a poppleru.

Volební programy stran jsou PDF ze sazby: roli řádku (kapitola, oddíl, text) určuje písmo. Pravidla se zkouší na
malém ručně psaném výstupu `pdftohtml -xml`; datové soubory programů zkouší tests/test_programy_volby_2025.py.
"""
import pytest

from hlidac_rag.programy import prevod_pdf
from hlidac_rag.programy.prevod_pdf import (KAPITOLA, NAVESTI, ODDIL, PODODDIL, TEXT, TEXT_KAPITOLY, VYNECH, Sazba,
                                             body_podle_pisem)

# písma: 0 kapitola, 1 oddíl, 2 text, 3 pata strany, 4 úvod kapitoly, 5 návěští, 6 text tučně, 7 bez role,
# 8 velký text
HLAVICKA = """<?xml version="1.0" encoding="UTF-8"?>
<pdf2xml producer="poppler" version="26.06.0">
<page number="1" position="absolute" top="0" left="0" height="1262" width="892">
\t<fontspec id="0" size="40" family="ABCDEF+Sans-Black" color="#000000"/>
\t<fontspec id="1" size="20" family="ABCDEF+Sans-Black" color="#000000"/>
\t<fontspec id="2" size="16" family="ABCDEF+Sans" color="#000000"/>
\t<fontspec id="3" size="9" family="ABCDEF+Sans" color="#000000"/>
\t<fontspec id="4" size="18" family="GHIJKL+Sans-Medium" color="#000000"/>
\t<fontspec id="5" size="16" family="GHIJKL+Sans-Bold" color="#000000"/>
\t<fontspec id="6" size="16" family="ABCDEF+Sans" color="#ff0000"/>
\t<fontspec id="7" size="12" family="ABCDEF+Serif" color="#000000"/>
\t<fontspec id="8" size="27" family="ABCDEF+Sans-Heavy" color="#000000"/>
"""
SAZBA = Sazba(pisma={("Sans-Black", 40): KAPITOLA, ("Sans-Black", 20): ODDIL, ("Sans", 16): TEXT, ("Sans", 9): VYNECH,
                     ("Sans-Medium", 18): TEXT_KAPITOLY, ("Sans-Bold", 16): NAVESTI},
              radkovani=1.4)
STRANA_2 = '</page>\n<page number="2" position="absolute" top="0" left="0" height="1262" width="892">\n'


def text(top, left, sirka, pismo, obsah):
    return f'<text top="{top}" left="{left}" width="{sirka}" height="16" font="{pismo}">{obsah}</text>\n'


def body(*casti, sazba=SAZBA, od_strany=1):
    return [(b.kapitola, b.text, b.strana)
            for b in body_podle_pisem(HLAVICKA + "".join(casti) + "</page>\n</pdf2xml>\n", sazba, od_strany)]


def test_roli_radku_urcuje_pismo():
    # nadpis kapitoly je v souboru až za textem strany, jak ho vydává poppler u sázených PDF: rozhoduje poloha
    assert body(
        text(200, 100, 300, 1, "<b>DANĚ</b>"),
        text(230, 100, 600, 2, "Daně nezvýšíme. "),
        text(1200, 100, 80, 3, "Program 2025"),
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
    ) == [("EKONOMIKA › DANĚ", "Daně nezvýšíme.", 1)]


def test_nadpis_na_vice_radcich_je_jeden():
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA </b>"),
        text(110, 100, 500, 0, "<b>A DANĚ</b>"),
        text(200, 100, 300, 1, "<b>Nižší daně </b>"),
        text(228, 100, 300, 1, "<b>pro rodiny</b>"),
        text(260, 100, 600, 2, "Daně snížíme."),
    ) == [("EKONOMIKA A DANĚ › Nižší daně pro rodiny", "Daně snížíme.", 1)]


def test_dalsi_oddil_nahradi_predchozi_a_kapitola_oddily_zrusi():
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 300, 1, "<b>DANĚ</b>"),
        text(230, 100, 600, 2, "První."),
        text(300, 100, 300, 1, "<b>ROZPOČET</b>"),
        text(330, 100, 600, 2, "Druhý."),
        STRANA_2,
        text(60, 100, 500, 0, "<b>ŠKOLSTVÍ</b>"),
        text(200, 100, 600, 2, "Třetí."),
    ) == [("EKONOMIKA › DANĚ", "První.", 1), ("EKONOMIKA › ROZPOČET", "Druhý.", 1), ("ŠKOLSTVÍ", "Třetí.", 2)]


def test_pododdil_je_treti_uroven_a_konci_s_oddilem():
    sazba = Sazba(pisma={**SAZBA.pisma, ("Sans-Bold", 16): PODODDIL}, radkovani=1.4)
    assert body(
        text(60, 100, 500, 0, "<b>STRATEGIE</b>"),
        text(200, 100, 300, 1, "<b>Vztah k vládě</b>"),
        text(230, 100, 600, 2, "Různé scénáře:"),
        text(270, 100, 200, 5, "<b>Účast </b>"),
        text(291, 100, 200, 5, "<b>na vládě</b>"),
        text(330, 100, 600, 2, "Budeme jednat."),
        text(370, 100, 200, 5, "<b>Opozice</b>"),
        text(400, 100, 600, 2, "Budeme kontrolovat."),
        text(500, 100, 300, 1, "<b>Po volbách</b>"),
        text(530, 100, 600, 2, "Sejde se klub."),
        sazba=sazba,
    ) == [("STRATEGIE › Vztah k vládě", "Různé scénáře:", 1),
          ("STRATEGIE › Vztah k vládě › Účast na vládě", "Budeme jednat.", 1),
          ("STRATEGIE › Vztah k vládě › Opozice", "Budeme kontrolovat.", 1),
          ("STRATEGIE › Po volbách", "Sejde se klub.", 1)]


def test_pododdil_plati_jen_pro_odsazeny_text():
    """Pododdíl je položka seznamu s odsazeným textem; odstavec, který začíná zpátky na okraji, patří oddílu."""
    sazba = Sazba(pisma={**SAZBA.pisma, ("Sans-Bold", 16): PODODDIL}, radkovani=1.4)
    assert body(
        text(60, 100, 500, 0, "<b>STRATEGIE</b>"),
        text(200, 100, 300, 1, "<b>Vztah k vládě</b>"),
        text(270, 100, 10, 2, "•"),
        text(270, 116, 200, 5, "<b>Opozice</b>"),
        text(300, 115, 600, 2, "Budeme kontrolovat vládu "),
        text(320, 115, 600, 2, "ve výborech."),
        text(360, 100, 600, 2, "Budeme apelovat na ostatní strany."),
        text(400, 100, 600, 2, "Lídr předloží návrh."),
        sazba=sazba,
    ) == [("STRATEGIE › Vztah k vládě › Opozice", "Budeme kontrolovat vládu ve výborech.", 1),
          ("STRATEGIE › Vztah k vládě", "Budeme apelovat na ostatní strany.", 1),
          ("STRATEGIE › Vztah k vládě", "Lídr předloží návrh.", 1)]


def test_oddil_bez_textu_pred_dalsi_kapitolou_je_samostatny_bod():
    """Nadpis, pod kterým nic není (heslo programu bez rozvedení), nesmí z dat zmizet."""
    assert body(
        text(60, 100, 500, 0, "<b>SPRAVEDLNOST</b>"),
        text(200, 100, 300, 1, "<b>SOUDY</b>"),
        text(230, 100, 600, 2, "Zrychlíme soudy."),
        text(1000, 100, 20, 2, "•"),
        text(1000, 130, 300, 1, "<b>ZESTÁTNĚNÍ EXEKUTORŮ</b>"),
        STRANA_2,
        text(60, 100, 500, 0, "<b>SVOBODA</b>"),
        text(200, 100, 600, 2, "Žádná cenzura."),
    ) == [("SPRAVEDLNOST › SOUDY", "Zrychlíme soudy.", 1), ("SPRAVEDLNOST", "ZESTÁTNĚNÍ EXEKUTORŮ", 1),
          ("SVOBODA", "Žádná cenzura.", 2)]


def test_oddil_bez_textu_na_konci_dokumentu_a_pred_textem_kapitoly_je_samostatny_bod():
    assert body(
        text(60, 100, 500, 0, "<b>DOPRAVA</b>"),
        text(200, 100, 300, 1, "<b>SILNICE</b>"),
        text(260, 100, 600, 4, "Úvod kapitoly."),
        text(400, 100, 300, 1, "<b>ŽELEZNICE</b>"),
    ) == [("DOPRAVA", "SILNICE", 1), ("DOPRAVA", "Úvod kapitoly.", 1), ("DOPRAVA", "ŽELEZNICE", 1)]


def test_dva_oddily_po_sobe_bez_textu_se_v_ceste_skladaji():
    """Nadřazený nadpis nad prvním oddílem zůstane v jeho cestě; další oddíl s textem už ho nahradí."""
    assert body(
        text(60, 100, 500, 0, "<b>DOPRAVA</b>"),
        text(200, 100, 300, 1, "<b>ŽELEZNICE</b>"),
        text(260, 100, 300, 1, "<b>Moderní železnice</b>"),
        text(290, 100, 600, 2, "Opravíme tratě."),
        text(400, 100, 300, 1, "<b>Rychlá spojení</b>"),
        text(430, 100, 600, 2, "Postavíme je."),
    ) == [("DOPRAVA › ŽELEZNICE › Moderní železnice", "Opravíme tratě.", 1),
          ("DOPRAVA › Rychlá spojení", "Postavíme je.", 1)]


def test_oddil_s_odrazkou_bez_textu_pred_dalsim_oddilem_s_odrazkou_je_samostatny_bod():
    """Nadpisy s odrážkou jsou položky jednoho seznamu, ne nadpis a podnadpis: heslo bez rozvedení se do cesty
    dalšího hesla neskládá."""
    assert body(
        text(60, 100, 500, 0, "<b>SPRAVEDLNOST</b>"),
        text(200, 100, 20, 2, "•"),
        text(200, 130, 300, 1, "<b>ZESTÁTNĚNÍ EXEKUTORŮ</b>"),
        text(260, 100, 20, 2, "•"),
        text(260, 130, 300, 1, "<b>SOUKROMÍ</b>"),
        text(290, 100, 600, 2, "Soukromé zůstane soukromým."),
        text(400, 100, 300, 1, "<b>ÚKOLY</b>"),
        text(460, 100, 20, 2, "•"),
        text(460, 130, 300, 1, "<b>ROZPOČET</b>"),
        text(490, 100, 600, 2, "Vyrovnaný."),
    ) == [("SPRAVEDLNOST", "ZESTÁTNĚNÍ EXEKUTORŮ", 1), ("SPRAVEDLNOST › SOUKROMÍ", "Soukromé zůstane soukromým.", 1),
          ("SPRAVEDLNOST › ÚKOLY › ROZPOČET", "Vyrovnaný.", 1)]


def test_pododdil_bez_textu_pred_dalsim_oddilem_je_samostatny_bod():
    sazba = Sazba(pisma={**SAZBA.pisma, ("Sans-Bold", 16): PODODDIL}, radkovani=1.4)
    assert body(
        text(60, 100, 500, 0, "<b>STRATEGIE</b>"),
        text(200, 100, 300, 1, "<b>Vztah k vládě</b>"),
        text(270, 100, 200, 5, "<b>Opozice</b>"),
        text(500, 100, 300, 1, "<b>Po volbách</b>"),
        text(530, 100, 600, 2, "Sejde se klub."),
        sazba=sazba,
    ) == [("STRATEGIE › Vztah k vládě", "Opozice", 1), ("STRATEGIE › Po volbách", "Sejde se klub.", 1)]


def test_kapitola_bez_textu_je_chyba():
    with pytest.raises(ValueError, match="kapitola „PRÁZDNÁ“ nemá žádný bod"):
        body(
            text(60, 100, 500, 0, "<b>PRÁZDNÁ</b>"),
            STRANA_2,
            text(60, 100, 500, 0, "<b>DALŠÍ</b>"),
            text(200, 100, 600, 2, "Text."),
        )


def test_radky_tesne_pod_sebou_jsou_jeden_bod_a_vetsi_rozestup_zacina_novy():
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 600, 2, "První odstavec má "),
        text(221, 100, 300, 2, "dva řádky. "),
        text(263, 100, 600, 2, "Druhý odstavec."),
    ) == [("EKONOMIKA", "První odstavec má dva řádky.", 1), ("EKONOMIKA", "Druhý odstavec.", 1)]


def test_rozestup_radku_se_meri_velikosti_pisma():
    # rozestup 33 je u písma velikosti 27 další řádek odstavce, u písma velikosti 16 nový odstavec
    sazba = Sazba(pisma={**SAZBA.pisma, ("Sans-Heavy", 27): TEXT}, radkovani=1.4)
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 600, 8, "<b>Velký text úvodu </b>"),
        text(233, 100, 600, 8, "<b>na dvou řádcích.</b>"),
        text(400, 100, 600, 2, "Běžný odstavec."),
        text(433, 100, 600, 2, "Další běžný odstavec."),
        sazba=sazba,
    ) == [("EKONOMIKA", "Velký text úvodu na dvou řádcích.", 1), ("EKONOMIKA", "Běžný odstavec.", 1),
          ("EKONOMIKA", "Další běžný odstavec.", 1)]


def test_oddil_muze_koncit_se_stranou():
    # program, kde každý oddíl má jeden odstavec: odstavec bez nadpisu nahoře na další straně k oddílu nepatří
    sazba = Sazba(pisma=SAZBA.pisma, radkovani=1.4, oddil_konci_stranou=True)
    casti = (
        text(60, 100, 500, 0, "<b>BEZPEČNOST</b>"),
        text(200, 100, 300, 1, "<b>ARMÁDA</b>"),
        text(1050, 100, 600, 2, "Zvýšíme platy vojáků."),
        text(1100, 100, 300, 1, "<b>POLICIE</b>"),
        STRANA_2,
        text(60, 100, 500, 0, "<b>BEZPEČNOST</b>"),
        text(200, 100, 600, 2, "Policisté budou v ulicích, "),
        text(221, 100, 600, 2, "kde je lidé potřebují."),
        '</page>\n<page number="3" position="absolute" top="0" left="0" height="1262" width="892">\n',
        text(60, 100, 500, 0, "<b>BEZPEČNOST</b>"),
        text(200, 100, 600, 2, "Úvodní odstavec další strany."),
        text(300, 100, 300, 1, "<b>HRANICE</b>"),
        text(330, 100, 600, 2, "Hranice ochráníme"),
        '</page>\n<page number="4" position="absolute" top="0" left="0" height="1262" width="892">\n',
        text(200, 100, 600, 2, "společně se sousedy."),
    )
    assert body(*casti, sazba=sazba) == [
        ("BEZPEČNOST › ARMÁDA", "Zvýšíme platy vojáků.", 1),
        ("BEZPEČNOST › POLICIE", "Policisté budou v ulicích, kde je lidé potřebují.", 2),
        ("BEZPEČNOST", "Úvodní odstavec další strany.", 3),
        ("BEZPEČNOST › HRANICE", "Hranice ochráníme společně se sousedy.", 3)]
    assert body(*casti)[2] == ("BEZPEČNOST › POLICIE", "Úvodní odstavec další strany.", 3)


def test_odstavec_ukonceny_v_pulce_vety_pokracuje_dalsim():
    # sazba občas rozdělí větu do dvou odstavců; spojí se jen pokračování malým písmenem bez odrážky
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 400, 2, "Nízké poplatky nesmí motivovat"),
        text(242, 100, 600, 2, "k čerpání podzemní vody."),
        text(300, 100, 600, 2, "1. Nepřijmeme euro"),
        text(342, 100, 600, 2, "Zmrazíme platy politiků"),
        text(384, 100, 10, 2, "•"),
        text(384, 120, 600, 2, "bez zvyšování daní"),
        text(426, 100, 300, 1, "<b>DANĚ</b>"),
        text(456, 100, 600, 2, "a tohle je první odstavec oddílu."),
    ) == [("EKONOMIKA", "Nízké poplatky nesmí motivovat k čerpání podzemní vody.", 1),
          ("EKONOMIKA", "1. Nepřijmeme euro", 1), ("EKONOMIKA", "Zmrazíme platy politiků", 1),
          ("EKONOMIKA", "bez zvyšování daní", 1), ("EKONOMIKA › DANĚ", "a tohle je první odstavec oddílu.", 1)]


def test_cast_radku_jinym_pismem_stejne_role_do_bodu_patri():
    # zvýrazněná slova uprostřed věty: jiné písmo, stejná role; mezera mezi částmi se neztratí
    sazba = Sazba(pisma={**SAZBA.pisma, ("Sans-Bold", 16): TEXT}, radkovani=1.4)
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 200, 2, "Chceme, aby "),
        text(200, 300, 100, 5, "<b>daně</b>"),
        text(200, 400, 8, 2, " "),
        text(200, 408, 200, 2, "klesly."),
        sazba=sazba,
    ) == [("EKONOMIKA", "Chceme, aby daně klesly.", 1)]


def test_odrazka_zacina_novy_bod_a_do_textu_nepatri():
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 10, 2, "•"),
        text(200, 120, 600, 2, " První odrážka přes "),
        text(221, 120, 300, 2, "dva řádky."),
        text(242, 100, 600, 2, "•  Druhá odrážka má znak v textu."),
        text(263, 100, 12, 1, "<b>→</b>"),            # šipka písmem nadpisů je pořád odrážka, ne oddíl
        text(266, 120, 600, 2, " Třetí odrážka."),
    ) == [("EKONOMIKA", "První odrážka přes dva řádky.", 1), ("EKONOMIKA", "Druhá odrážka má znak v textu.", 1),
          ("EKONOMIKA", "Třetí odrážka.", 1)]


def test_znak_symboloveho_pisma_je_odrazka():
    # odrážky ze symbolových písem vydá poppler jako znaky z oblasti pro soukromé použití (tady U+F097)
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(202, 100, 12, 2, "\uf097"),
        text(200, 120, 600, 2, "První odrážka."),
        text(223, 100, 12, 2, "\uf097"),
        text(221, 120, 600, 2, "Druhá odrážka."),
    ) == [("EKONOMIKA", "První odrážka.", 1), ("EKONOMIKA", "Druhá odrážka.", 1)]


def test_casti_radku_daleko_od_sebe_oddeli_mezera():
    # řádek tabulky: popis a částka jsou samostatné části bez mezery v textu
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 200, 2, "Ukončení inkluze:"),
        text(200, 400, 100, 2, "cca 20 mld."),
        text(260, 100, 60, 2, "Slovo roz"),
        text(260, 161, 60, 2, "dělené změnou písma."),
    ) == [("EKONOMIKA", "Ukončení inkluze: cca 20 mld.", 1), ("EKONOMIKA", "Slovo rozdělené změnou písma.", 1)]


def test_sipka_uprostred_radku_je_text():
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 40, 2, "2026"),
        text(197, 142, 12, 1, "<b> →</b>"),
        text(200, 156, 400, 2, " Nástup nové vlády."),
    ) == [("EKONOMIKA", "2026 → Nástup nové vlády.", 1)]


def test_slovo_rozdelene_na_konci_radku_se_spoji():
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 600, 2, "Zrušíme dotace pro oligar-"),
        text(221, 100, 600, 2, "chy. Rozpětí 2–3 % udržíme i v letech 2026 -"),
        text(242, 100, 600, 2, "2029, spojení sever –"),
        text(263, 100, 600, 2, "jih dostavíme."),
    ) == [("EKONOMIKA", "Zrušíme dotace pro oligarchy. Rozpětí 2–3 % udržíme i v letech 2026 - 2029, spojení sever – "
                        "jih dostavíme.", 1)]


def test_pres_hranici_strany_pokracuje_jen_nedokoncena_veta():
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(1100, 100, 600, 2, "Věta na konci strany nekončí,"),
        STRANA_2,
        text(60, 100, 600, 2, "ale pokračuje na další. "),
        text(1100, 100, 600, 2, "Tahle věta na konci strany končí."),
        '</page>\n<page number="3" position="absolute" top="0" left="0" height="1262" width="892">\n',
        text(60, 100, 600, 2, "Další strana začíná novým bodem."),
    ) == [("EKONOMIKA", "Věta na konci strany nekončí, ale pokračuje na další.", 1),
          ("EKONOMIKA", "Tahle věta na konci strany končí.", 2),
          ("EKONOMIKA", "Další strana začíná novým bodem.", 3)]


def test_zahlavi_kapitoly_opakovane_na_dalsi_strane_oddil_ani_bod_neprerusi():
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 300, 1, "<b>DANĚ</b>"),
        text(1100, 100, 600, 2, "Daně budeme snižovat"),
        STRANA_2,
        text(1200, 100, 80, 3, "Program 2025"),
        text(200, 100, 600, 2, "každý rok."),
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
    ) == [("EKONOMIKA › DANĚ", "Daně budeme snižovat každý rok.", 1)]


def test_text_kapitoly_patri_primo_kapitole():
    # úvodní odstavec kapitoly vysázený pod seznamem priorit: k oddílu „Naše priority“ nepatří
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(150, 100, 300, 1, "<b>Naše priority:</b>"),
        text(180, 100, 600, 2, "1. Nezvýšíme daně."),
        text(300, 100, 600, 4, "Vláda selhala v boji "),
        text(322, 100, 600, 4, "s inflací."),
        text(400, 100, 300, 1, "<b>DANĚ</b>"),
        text(430, 100, 600, 2, "Daně snížíme."),
    ) == [("EKONOMIKA › Naše priority:", "1. Nezvýšíme daně.", 1), ("EKONOMIKA", "Vláda selhala v boji s inflací.", 1),
          ("EKONOMIKA › DANĚ", "Daně snížíme.", 1)]


def test_navesti_zacina_novy_bod_a_zustava_v_textu():
    assert body(
        text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(200, 100, 120, 5, "<b>Zde je problém: </b>"),
        text(200, 220, 480, 2, "Mzdy stagnují "),
        text(221, 100, 600, 2, "už pátý rok."),
        text(242, 100, 110, 5, "<b>Toto chceme:</b>"),
        text(242, 210, 490, 2, " Mzdy porostou."),
    ) == [("EKONOMIKA", "Zde je problém: Mzdy stagnují už pátý rok.", 1),
          ("EKONOMIKA", "Toto chceme: Mzdy porostou.", 1)]


def test_text_pred_prvni_kapitolou_vynechane_pismo_a_strany_mimo_rozsah_se_neberou():
    sazba = Sazba(pisma=SAZBA.pisma, radkovani=1.4, do_strany=2)
    assert body(
        text(300, 100, 600, 2, "Titulní strana."),
        STRANA_2,
        text(100, 100, 600, 2, "Text před první kapitolou."),
        text(200, 100, 500, 0, "<b>EKONOMIKA</b>"),
        text(300, 100, 600, 2, "Bod programu."),
        text(1200, 100, 80, 3, "Program 2025"),
        '</page>\n<page number="3" position="absolute" top="0" left="0" height="1262" width="892">\n',
        text(100, 100, 600, 2, "Zadní strana obálky."),
        sazba=sazba, od_strany=2,
    ) == [("EKONOMIKA", "Bod programu.", 2)]


def test_pismo_bez_role_je_chyba():
    with pytest.raises(ValueError, match=r"Serif.*12.*strana 1.*Neznámý text"):
        body(text(60, 100, 500, 0, "<b>EKONOMIKA</b>"), text(200, 100, 600, 7, "Neznámý text."))


def test_radek_slozeny_z_nadpisu_a_textu_je_chyba():
    with pytest.raises(ValueError, match=r"strana 1.*dvě role"):
        body(text(60, 100, 500, 0, "<b>EKONOMIKA</b>"),
             text(200, 100, 200, 1, "<b>DANĚ</b>"), text(203, 320, 300, 2, "a text na stejném řádku"))


def test_pdf_bez_bodu_je_chyba():
    with pytest.raises(ValueError, match="žádný bod"):
        body(text(60, 100, 500, 0, "<b>EKONOMIKA</b>"))


def test_skryty_text_se_cte_jen_na_pozadani(monkeypatch, tmp_path):
    # nadpisy vysázené přechodem barev má PDF jako „skrytý“ text: pdftohtml je vydá jen s -hidden
    volani = []

    def run(prikaz, **kwargs):
        volani.append(prikaz)
        return type("Vysledek", (), {"stdout": b"<pdf2xml/>", "stderr": b"pdftohtml version 26.06.0"})()

    monkeypatch.setattr(prevod_pdf.subprocess, "run", run)
    assert prevod_pdf._poppler(tmp_path / "a.pdf") == ("<pdf2xml/>", "26.06.0")
    assert "-hidden" not in volani[0]
    prevod_pdf._poppler(tmp_path / "a.pdf", skryty_text=True)
    assert "-hidden" in volani[2] and volani[2][-1] == str(tmp_path / "a.pdf")
