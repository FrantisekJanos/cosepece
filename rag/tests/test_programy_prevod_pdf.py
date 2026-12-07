"""Testy převodu programového dokumentu z PDF na datový soubor (hlidac_rag.programy.prevod_pdf), bez sítě a databáze.

Pravidla skládání bodů se zkouší na malém ručně psaném výstupu `pdftohtml -xml`, datový soubor vlada-2022.json proti
tomu, co o něm víme. Celý převod z PDF se zopakuje jen tam, kde je poppler a PDF po ruce (proměnná
PROGRAMY_PDF_VLADA_2022 s cestou k souboru); v CI se přeskočí.
"""
import hashlib
import json
import os
import shutil
import tomllib
from pathlib import Path

import pytest

from hlidac_rag.programy import prevod_pdf
from hlidac_rag.programy.parser import dekoduj, rozdel
from hlidac_rag.programy.zdroje import ZDROJE

KOREN = Path(__file__).parent.parent
DATA = KOREN / "hlidac_rag" / "programy" / "data" / "vlada-2022.json"
VLADA_2022 = next(z for z in ZDROJE if z.klic == "vlada-2022")
UPRAVENE = next(z for z in ZDROJE if z.klic == "vlada-2022-upravene")


def text(top, left, sirka, pismo, obsah):
    return f'<text top="{top}" left="{left}" width="{sirka}" height="16" font="{pismo}">{obsah}</text>\n'


# písma: 0 titul, 1 kapitola (tučně), 2 běžný text, 3 odrážka (Symbol), 4 oddíl (tučná kurziva)
HLAVICKA = """<?xml version="1.0" encoding="UTF-8"?>
<pdf2xml producer="poppler" version="26.06.0">
<page number="1" position="absolute" top="0" left="0" height="1262" width="892">
\t<fontspec id="0" size="46" family="ABCDEE+Calibri" color="#000000"/>
\t<fontspec id="1" size="24" family="ABCDEE+Calibri,Bold" color="#000000"/>
\t<fontspec id="2" size="16" family="ABCDEE+Calibri" color="#000000"/>
\t<fontspec id="3" size="16" family="Symbol" color="#000000"/>
\t<fontspec id="4" size="16" family="ABCDEE+Calibri,BoldItalic" color="#000000"/>
"""
MALE = (
    HLAVICKA
    + text(300, 106, 400, 0, "Titulní strana")
    + text(600, 106, 300, 2, "Text před programem se nebere.")
    + '</page>\n<page number="2" position="absolute" top="0" left="0" height="1262" width="892">\n'
    + text(1173, 442, 12, 2, "1 ")
    + text(111, 106, 114, 1, "<b>První kapitola </b>")
    + text(148, 106, 685, 2, "První  odstavec  má  dva  řádky  a  sahá  až  k  pravému ")
    + text(168, 106, 300, 2, "okraji &amp; dál. ")
    + text(198, 106, 400, 2, "Druhý odstavec. ")
    + text(240, 106, 60, 4, "<i><b>Finance</b></i>")
    + text(240, 166, 8, 2, "<i>  </i>")
    + text(269, 106, 200, 4, "<i><b>Zdravé veřejné </b></i>")
    + text(289, 106, 80, 4, "<i><b>finance </b></i>")
    + text(315, 133, 8, 3, "\uf0b7")
    + text(320, 141, 5, 2, " ")
    + text(319, 160, 630, 2, "První odrážka přes ")
    + text(339, 160, 200, 2, "dva řádky. ")
    + text(365, 133, 10, 2, "●")
    + text(365, 160, 630, 2, "Druhá odrážka pokračuje na další straně, protože její řádek sahá k okraji ")
    + '</page>\n<page number="3" position="absolute" top="0" left="0" height="1262" width="892">\n'
    + text(1173, 442, 12, 2, "2 ")
    + text(110, 160, 300, 2, "a tady končí. ")
    + text(136, 133, 8, 3, "\uf0b7")
    + text(140, 160, 200, 2, "Krátká odrážka na konci strany. ")
    + '</page>\n<page number="4" position="absolute" top="0" left="0" height="1262" width="892">\n'
    + text(1173, 442, 12, 2, "3 ")
    + text(110, 160, 300, 2, "Nový bod na nové straně, předchozí řádek k okraji nesahal. ")
    + text(150, 106, 200, 4, "<i><b>Další oddíl</b></i>")
    + text(180, 106, 300, 2, "Odstavec pod dalším oddílem. ")
    + text(230, 106, 114, 1, "<b>Druhá kapitola </b>")
    + text(270, 106, 300, 2, "Bod druhé kapitoly bez oddílu. ")
    + "</page>\n</pdf2xml>\n")


def test_body_z_maleho_xml():
    body = prevod_pdf.body_z_xml(MALE, od_strany=2)
    assert [(b.kapitola, b.text, b.strana) for b in body] == [
        ("První kapitola", "První odstavec má dva řádky a sahá až k pravému okraji & dál.", 2),
        ("První kapitola", "Druhý odstavec.", 2),
        ("První kapitola › Finance › Zdravé veřejné finance", "První odrážka přes dva řádky.", 2),
        ("První kapitola › Finance › Zdravé veřejné finance",
         "Druhá odrážka pokračuje na další straně, protože její řádek sahá k okraji a tady končí.", 2),
        ("První kapitola › Finance › Zdravé veřejné finance", "Krátká odrážka na konci strany.", 3),
        ("První kapitola › Finance › Zdravé veřejné finance",
         "Nový bod na nové straně, předchozí řádek k okraji nesahal.", 4),
        ("První kapitola › Další oddíl", "Odstavec pod dalším oddílem.", 4),
        ("Druhá kapitola", "Bod druhé kapitoly bez oddílu.", 4),
    ]


def test_cislo_strany_a_text_pred_prvni_kapitolou_se_neberou():
    texty = " ".join(b.text for b in prevod_pdf.body_z_xml(MALE, od_strany=1))
    assert "Titulní strana" not in texty and "Text před programem" not in texty
    assert not any(b.text in ("1", "2", "3") for b in prevod_pdf.body_z_xml(MALE, od_strany=1))


def test_jine_odsazeni_tesne_pod_radkem_je_novy_bod():
    """Řádek s jiným odsazením k rozepsanému bodu nepatří, i když je hned pod ním."""
    xml = (HLAVICKA + text(111, 106, 114, 1, "<b>Kapitola</b>") + text(148, 106, 300, 2, "Odstavec od okraje. ")
           + text(168, 160, 300, 2, "Odsazený řádek hned pod ním. ") + text(188, 160, 300, 2, "pokračuje tady. ")
           + "</page>\n</pdf2xml>\n")
    assert [b.text for b in prevod_pdf.body_z_xml(xml)] == [
        "Odstavec od okraje.", "Odsazený řádek hned pod ním. pokračuje tady."]


def test_xml_bez_textu_je_chyba():
    with pytest.raises(ValueError):
        prevod_pdf.body_z_xml(HLAVICKA + "</page>\n</pdf2xml>\n", od_strany=1)


# ---- datový soubor vlada-2022.json

@pytest.fixture(scope="module")
def data():
    return json.loads(DATA.read_text(encoding="utf-8"))


def test_datovy_soubor_uvadi_zdroj_archiv_a_otisk(data):
    p = prevod_pdf.PREVODY["vlada-2022"]
    assert data["klic"] == "vlada-2022"
    assert data["pdf"] == {"url": VLADA_2022.url, "archiv": p.archiv, "sha256": p.sha256, "bajtu": p.bajtu,
                           "overeno": p.overeno}
    assert data["pdf"]["url"].startswith("https://vlada.gov.cz/") and data["pdf"]["url"].endswith(".pdf")
    assert data["pdf"]["archiv"].startswith("https://web.archive.org/web/20220107185100/")
    assert len(data["pdf"]["sha256"]) == 64 and data["pdf"]["bajtu"] == 1061933
    assert "pdftohtml" in data["prevod"] and "prevod_pdf" in data["prevod"]


def test_datovy_soubor_pocet_a_rozsah_bodu(data):
    body = data["body"]
    assert len(body) == 605 >= VLADA_2022.min_bodu
    assert all(set(b) == {"kapitola", "text", "strana"} for b in body)
    assert all(b["text"] == " ".join(b["text"].split()) and b["text"] for b in body)
    assert [b["strana"] for b in body] == sorted(b["strana"] for b in body)
    assert body[0]["strana"] == 3 and body[-1]["strana"] == 53
    assert not any(z in b["text"] for b in body for z in ("\uf0b7", "●", "\u200b", "\xad"))
    assert sum(len(b["text"]) for b in body) == 127721
    assert max(len(b["text"]) for b in body) == 901


def test_datovy_soubor_ma_stejne_kapitoly_jako_upravene_zneni(data):
    """Obě znění mají stejných 19 kapitol; cesty oddílů skládá převod z PDF stejně jako parser stránky."""
    upravene = rozdel(dekoduj((KOREN / "tests" / "fixtures" / "programy" / "vlada-2022-upravene.html").read_bytes()),
                      UPRAVENE)
    kapitoly = lambda cesty: list(dict.fromkeys(c.split(" › ")[0] for c in cesty))   # noqa: E731
    assert kapitoly(b["kapitola"] for b in data["body"]) == kapitoly(b.kapitola for b in upravene)
    assert data["body"][0]["kapitola"] == "Preambule"
    assert data["body"][0]["text"].startswith("Nová vláda České republiky přichází požádat o důvěru")
    assert data["body"][-1]["kapitola"] == "Legislativa › Konzervativní změny Ústavy"
    b = next(b for b in data["body"] if b["text"].startswith("Zodpovědné hospodaření a ekonomický růst"))
    assert b == {"kapitola": "Veřejné finance › Finance › Zdravé veřejné finance", "strana": 6,
                 "text": "Zodpovědné hospodaření a ekonomický růst podpoříme předvídatelnou mírou investic."}


def test_vetsina_bodu_je_doslova_i_v_upravenem_zneni(data):
    """Nezávislá kontrola hranic bodů: co vláda v roce 2023 nezměnila, má stránka jako stejný odstavec nebo položku."""
    upravene = {b.text for b in rozdel(
        dekoduj((KOREN / "tests" / "fixtures" / "programy" / "vlada-2022-upravene.html").read_bytes()), UPRAVENE)}
    stejne = sum(b["text"] in upravene for b in data["body"])
    assert stejne == 523
    # a znění se opravdu liší: bod o ERM II přibyl až v roce 2023
    assert not any("ERM" in b["text"] for b in data["body"]) and any("ERM" in t for t in upravene)


def test_bod_pres_hranici_strany_je_jeden(data):
    b = next(b for b in data["body"] if b["text"].startswith("Přispějeme k rehabilitaci fotovoltaiky"))
    assert b["strana"] == 10 and b["text"].endswith(".") and len(b["text"]) > 200


def test_datovy_soubor_se_instaluje_s_balikem():
    """Obraz služby se staví přes `pip install .`: bez package-data by datový soubor na serveru chyběl."""
    nastaveni = tomllib.loads((KOREN / "pyproject.toml").read_text(encoding="utf-8"))
    assert "programy/data/*.json" in nastaveni["tool"]["setuptools"]["package-data"]["hlidac_rag"]


@pytest.mark.skipif(not (shutil.which("pdftohtml") and os.environ.get("PROGRAMY_PDF_VLADA_2022")),
                    reason="bez poppleru (pdftohtml) nebo bez PDF v PROGRAMY_PDF_VLADA_2022")
def test_prevod_z_pdf_da_stejny_datovy_soubor(data):
    cesta = Path(os.environ["PROGRAMY_PDF_VLADA_2022"])
    assert hashlib.sha256(cesta.read_bytes()).hexdigest() == data["pdf"]["sha256"]
    znovu = prevod_pdf.preved("vlada-2022", cesta)
    assert znovu["body"] == data["body"] and znovu["pdf"] == data["pdf"] and znovu["klic"] == data["klic"]


def test_prevod_odmitne_jiny_soubor(tmp_path):
    jiny = tmp_path / "jiny.pdf"
    jiny.write_bytes(b"%PDF-1.7 jiny soubor")
    with pytest.raises(ValueError, match="SHA-256"):
        prevod_pdf.preved("vlada-2022", jiny)
