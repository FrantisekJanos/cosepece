"""Testy datových souborů volebních programů 2025 (programy/data/<klíč>.json), bez sítě a bez databáze.

Šest subjektů zvolených do Sněmovny v říjnu 2025, všechny stejně: znění z kopie ve Wayback Machine pořízené před
koncem voleb (4. 10. 2025 ve 14.00), v souboru adresa na webu strany, adresa kopie a SHA-256. Pravidla převodu zkouší
tests/test_programy_prevod_sazba.py (PDF ze sazby) a tests/test_programy_prevod_html.py (stránka STAN).

Celý převod se zopakuje jen tam, kde je poppler a stažené kopie po ruce: proměnná PROGRAMY_VOLBY_2025 s adresářem,
ve kterém jsou soubory <klíč>.pdf a stan-2025.html; v CI se přeskočí.
"""
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import pytest

from hlidac_rag.programy import prevod_html, prevod_pdf
from hlidac_rag.programy.ingest import _body_ze_souboru
from hlidac_rag.programy.zdroje import ZDROJE

DATA = Path(prevod_pdf.__file__).parent / "data"
KONEC_VOLEB = "20251004120000"     # 4. 10. 2025 14.00 našeho času; časy kopií v archivu jsou v UTC
# klíč: (bodů, kapitola a začátek textu jednoho bodu, jeho strana PDF nebo kotva stránky)
PROGRAMY = {
    "ano-2025": (325, "FINANCE A HOSPODAŘENÍ STÁTU: POSTAVÍME EKONOMIKU NA NOHY › Naše priority:",
                 "3. Nepřijmeme euro", 4),
    "motoriste-2025": (278, "Konsolidace veřejných financí: do čtyř let vyrovnaný rozpočet › Příklady oblastí",
                       "Dotace na obnovitelné zdroje: 23 mld.", 7),
    "pirati-2025": (173, "1. PILÍŘ: NAKOPNEME PODPORU RODIN SNÍŽENÍM DANÍ › Více peněz v peněžence pro 90 % rodin",
                    "Uděláme všechno pro vyšší příjmy rodin a občanů.", 3),
    "spd-2025": (152, "NAŠE VOLEBNÍ DESATERO › Bezpečí a NE masové migraci!", "Odmítneme Migrační pakt EU.", 2),
    "spolu-2025": (141, "ZDRAVÉ ČESKO & ČISTÁ PŘÍRODA › Dostupné zdravotnictví a prevence",
                   "Zlepšíme stravování v nemocnicích.", 22),
    "stan-2025": (747, "Ekonomika a daně › Udržitelnost veřejných financí › Řešení",
                  "Zhodnotíme, zda je skutečně potřeba zachovat stávající státní fondy.", "kapitola-1"),
}
VOLEBNI = {z.klic: z for z in ZDROJE if z.druh == "volebni"}


def nacti(klic):
    return json.loads((DATA / f"{klic}.json").read_text(encoding="utf-8"))


def puvod(data):
    """Údaje o předloze: blok `pdf`, u programu vydaného jen jako stránka blok `stranka`."""
    return data.get("pdf") or data["stranka"]


def test_volebni_programy_jsou_vsech_sest_subjektu_ve_stejne_podobe():
    assert sorted(VOLEBNI) == sorted(PROGRAMY)
    for z in VOLEBNI.values():
        # jedno datum pro všechny: první den voleb, pro které byl program vydán
        assert (z.datum, z.soubor, z.kontejner) == ("2025-10-03", f"{z.klic}.json", None)
        assert z.nazev.startswith("Volební program ") and z.nazev.endswith(" pro volby do Poslanecké sněmovny 2025")
    assert len({z.vlastnik for z in VOLEBNI.values()}) == 6


@pytest.mark.parametrize("klic", sorted(PROGRAMY))
def test_datovy_soubor_uvadi_web_strany_kopii_pred_volbami_a_otisk(klic):
    data, zdroj = nacti(klic), VOLEBNI[klic]
    p = (prevod_html.PREVODY if klic == "stan-2025" else prevod_pdf.PREVODY)[klic]
    assert data["klic"] == klic and set(data) == {"klic", "stranka" if klic == "stan-2025" else "pdf", "prevod", "body"}
    assert puvod(data) == {"url": zdroj.url, "archiv": p.archiv, "sha256": p.sha256, "bajtu": p.bajtu,
                           "overeno": p.overeno}
    m = re.fullmatch(r"https://web\.archive\.org/web/(\d{14})/(https://.+)", p.archiv)
    assert m and m.group(2) == zdroj.url, "kopie v archivu je kopie adresy zdroje"
    assert "20250801000000" < m.group(1) < KONEC_VOLEB, "kopie je z doby před koncem voleb"
    assert re.fullmatch(r"[0-9a-f]{64}", p.sha256) and p.bajtu > 100_000
    assert f"{klic} <soubor." in data["prevod"]


@pytest.mark.parametrize("klic", sorted(PROGRAMY))
def test_datovy_soubor_pocet_a_rozsah_bodu(klic):
    bodu, kapitola, zacatek, misto = PROGRAMY[klic]
    body = nacti(klic)["body"]
    assert len(body) == bodu and VOLEBNI[klic].min_bodu <= bodu
    pole = {"kapitola", "text", "kotva" if klic == "stan-2025" else "strana"}
    assert all(set(b) == pole for b in body)
    assert all(b["kapitola"].strip() and b["text"] == " ".join(b["text"].split()) and b["text"] for b in body)
    assert max(len(b["text"]) for b in body) < 1500, "delší bod by znamenal slepené odstavce"
    assert not [b["text"] for b in body if re.search(r"[\uf000-\uf8ff•●→]", b["text"][:1])], "znak odrážky v textu"
    b = next(b for b in body if b["text"].startswith(zacatek))
    assert b["kapitola"].startswith(kapitola) and b.get("strana", b.get("kotva")) == misto


@pytest.mark.parametrize("klic", sorted(PROGRAMY))
def test_ingest_datovy_soubor_prijme(klic):
    body, overeno, archiv = _body_ze_souboru(VOLEBNI[klic])
    assert len(body) == PROGRAMY[klic][0] and [b.poradi for b in body] == list(range(1, len(body) + 1))
    assert overeno == "2026-12-20" and archiv.startswith("https://web.archive.org/web/2025")
    vzor = r"kapitola-\d+" if klic == "stan-2025" else r"page=\d+"
    assert all(re.fullmatch(vzor, b.kotva) for b in body)


def test_samostatne_body_nejsou_slepene():
    """Body, které nekončí tečkou, zůstávají samostatné (priority ANO jsou číslované řádky bez tečky)."""
    texty = [b["text"] for b in nacti("ano-2025")["body"]]
    i = texty.index("2. Zatočíme s šedou ekonomikou a snížíme daně")
    assert texty[i + 1] == "3. Nepřijmeme euro"
    stan = [b["text"] for b in nacti("stan-2025")["body"]]
    assert stan[0].endswith(".") and len(stan[0]) < 300


def test_heslo_bez_rozvedeni_je_samostatny_bod():
    """Nadpis, pod kterým v programu není žádný text, nesmí z dat zmizet (hledání ho musí najít)."""
    spd = {b["text"]: b for b in nacti("spd-2025")["body"]}
    assert spd["ZESTÁTNĚNÍ EXEKUTORŮ"] == {
        "kapitola": "9) STOP CENZUŘE, SPRAVEDLNOST A SVOBODA PROJEVU", "text": "ZESTÁTNĚNÍ EXEKUTORŮ", "strana": 17}
    assert spd["DÁME VÁM ŠANCI ZASTAVIT ŠPATNÉ KROKY POLITIKŮ"]["kapitola"] == "10) ZÁKON O REFERENDU"
    # nadpis nad skupinou oddílů zůstává v cestě prvního z nich
    rozpocet = next(b for b in nacti("spd-2025")["body"] if b["kapitola"].endswith("› VYROVNANÝ ROZPOČET"))
    assert " › KLÍČOVÉ ÚKOLY K PROSPERITĚ NÁRODNÍ EKONOMIKY › " in rozpocet["kapitola"]
    zeleznice = next(b for b in nacti("motoriste-2025")["body"] if b["text"].startswith("Železniční doprava je"))
    assert zeleznice["kapitola"].endswith("› ŽELEZNICE › Moderní železnice jako součást funkční dopravy")


def test_podpis_pod_uvodem_je_u_vsech_programu_bod():
    """Stejné zacházení: podpis lídra pod úvodním textem se nevynechává u nikoho."""
    assert [b["kapitola"] for b in nacti("ano-2025")["body"] if b["text"] == "Váš Andrej Babiš"] == ["ÚVOD"]
    assert [b["kapitola"] for b in nacti("spd-2025")["body"] if b["text"] == "Tomio Okamura"] == [
        "NAŠE VOLEBNÍ DESATERO"]


def test_odstavec_za_pododdilem_patri_oddilu():
    pirati = nacti("pirati-2025")["body"]
    b = next(b for b in pirati if b["text"].startswith("Budeme apelovat na ostatní strany"))
    assert b["kapitola"] == "POVOLEBNÍ STRATEGIE PRO VOLBY DO POSLANECKÉ SNĚMOVNY 2025 › Vztah k vládě"
    opozice = next(b for b in pirati if b["text"].startswith("Pokud nebudeme součástí vlády"))
    assert opozice["kapitola"].endswith("› Vztah k vládě › Konstruktivní opoziční práce")


def test_veta_rozdelena_sazbou_je_jeden_bod():
    pirati = nacti("pirati-2025")["body"]
    b = next(b for b in pirati if "Nízké poplatky nesmí motivovat" in b["text"])
    assert "nesmí motivovat k čerpání podzemní vody místo využívání vody povrchové – to musí přestat!" in b["text"]
    assert b["text"].startswith("Toto chceme: ") and b["kapitola"] == "PODROBNÝ PROGRAM › 30. PITNÁ VODA JE ŽIVOT"


@pytest.mark.skipif(not (shutil.which("pdftohtml") and os.environ.get("PROGRAMY_VOLBY_2025")),
                    reason="bez poppleru (pdftohtml) nebo bez stažených kopií v PROGRAMY_VOLBY_2025")
@pytest.mark.parametrize("klic", sorted(PROGRAMY))
def test_prevod_z_kopie_da_stejny_datovy_soubor(klic):
    data = nacti(klic)
    modul, pripona = (prevod_html, "html") if klic == "stan-2025" else (prevod_pdf, "pdf")
    cesta = Path(os.environ["PROGRAMY_VOLBY_2025"]) / f"{klic}.{pripona}"
    assert hashlib.sha256(cesta.read_bytes()).hexdigest() == puvod(data)["sha256"]
    znovu = modul.preved(klic, cesta)
    assert znovu["body"] == data["body"] and puvod(znovu) == puvod(data) and znovu["klic"] == klic
