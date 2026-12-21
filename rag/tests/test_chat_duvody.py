"""Důvod, proč tah skončil: každý má ve widgetu vlastní hlášku (konverzace z 30. 11. 2026)."""
import asyncio
from dataclasses import replace

import pytest
from test_chat_smycka import (EV, MALA, MODEL, N, ODP_STOP, ODP_TEXT, ODP_TOOL, ODP_TOOLS, FalesnyLLM, M, nastroj_ok,
                               sber)

from hlidac_rag.chat.beh import BehTahu
from hlidac_rag.chat.config import nacti
from hlidac_rag.chat.historie import odhad_tokenu
from hlidac_rag.chat.llm import Odpoved, Usage
from hlidac_rag.chat.nastroje import Vysledek
from hlidac_rag.chat.registr import Registr
from hlidac_rag.chat.smycka import POKYN_STROP, tah

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def _konec(odpovedi, n=N, **kw):
    u = await sber(tah(FalesnyLLM(odpovedi), nastroj_ok, M, Registr(), n, MODEL, EV(), **kw))
    return u[-1].data


async def test_duvody_stropu():
    hledani = ODP_TOOL("get_tisk", {"ct": 1})
    k = await _konec([hledani, ODP_TEXT("Celá odpověď.")], replace(N, max_kol=1))
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "kola", "Celá odpověď.")
    k = await _konec([ODP_TOOL("get_tisk", {"ct": 1}, usage=Usage(20000, 500, 0, 0)), ODP_TEXT("x")],
                     replace(N, strop_tahu=0.06))
    assert (k["stav"], k["duvod"]) == ("strop", "cena")
    k = await _konec([hledani, ODP_TEXT("x")], replace(N, rozpocet_vysledku_tokenu=20))
    assert (k["stav"], k["duvod"]) == ("strop", "data")
    k = await _konec([ODP_STOP("max_tokens", "Useknutá")])
    assert (k["stav"], k["duvod"]) == ("strop", "delka")
    k = await _konec([hledani, ODP_STOP("max_tokens", "Useknutá")], replace(N, max_kol=1))
    assert k["duvod"] == "delka"
    assert (await _konec([ODP_TEXT("x")]))["duvod"] is None


async def test_dochazejici_cas_da_zaverecnou_odpoved():
    cas = asyncio.Event()
    cas.set()
    k = await _konec([ODP_TOOL("get_tisk", {"ct": 1}), ODP_TEXT("Našel jsem zatím…")], dochazi_cas=cas)
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "cas", "Našel jsem zatím…")


async def test_prvni_duvod_preruseni_plati():
    b = BehTahu("t", "r", 1)
    b.prerus("uzivatel")
    b.prerus("odpojeni")
    assert b.prerusit.is_set() and b.duvod_preruseni == "uzivatel"


def test_odpoved_se_stropem_se_obnovuje():
    from hlidac_rag.chat.uloziste import STAVY_PRO_OBNOVU
    assert "strop" in STAVY_PRO_OBNOVU


# ---------------------------------------------------------------- prázdná odpověď (#271)
# Závěrečné volání (tool_choice none) na produkci 2× ze 3 skončilo na max_tokens bez jediného textového bloku:
# max_tokens platí pro přemýšlení i text dohromady a přemýšlení limit spotřebovalo.

HAIKU = "claude-haiku-5-5"
NH = nacti({"CHAT_MODEL": HAIKU})


class ZaznamLLM(FalesnyLLM):
    """FalesnyLLM, který si pamatuje, která volání šla bez přemýšlení."""

    def __init__(self, odpovedi):
        super().__init__(odpovedi)
        self.premysleni = []

    async def volej(self, *, premysleni=True, **kw):
        self.premysleni.append(premysleni)
        return await super().volej(**kw)


async def _tah(f, n, model, **kw):
    return await sber(tah(f, nastroj_ok, M, Registr(), n, model, EV(), **kw))


async def test_zaverecne_volani_haiku_jde_bez_premysleni():
    f = ZaznamLLM([ODP_TOOL("get_tisk", {"ct": 1}), ODP_TEXT("Odpověď.")])
    u = await _tah(f, replace(NH, max_kol=1), HAIKU)
    assert f.premysleni == [True, False] and f.prijate_tool_choice == [None, {"type": "none"}]
    assert u[-1].data["text"] == "Odpověď."


async def test_bezne_volani_a_jine_modely_premysleji_dal():
    f = ZaznamLLM([ODP_TOOL("get_tisk", {"ct": 1}), ODP_TEXT("x")])
    await _tah(f, NH, HAIKU)                       # žádný strop: i druhé volání smí volat nástroje
    assert f.premysleni == [True, True]
    f = ZaznamLLM([ODP_TOOL("get_tisk", {"ct": 1}), ODP_TEXT("x")])
    await _tah(f, replace(N, max_kol=1), MODEL)    # Sonnet 5.5 vypnuté přemýšlení odmítá (400)
    assert f.premysleni == [True, True]
    f = ZaznamLLM([ODP_TOOL("get_tisk", {"ct": 1}), ODP_TEXT("x")])
    await _tah(f, replace(NH, max_kol=1, effort="xhigh"), HAIKU)    # nad high je disabled 400
    assert f.premysleni == [True, True]
    f = ZaznamLLM([ODP_TOOL("get_tisk", {"ct": 1}), ODP_TEXT("x")])
    await _tah(f, replace(NH, max_kol=1, zaver_bez_premysleni=False), HAIKU)   # vypínač v nastavení
    assert f.premysleni == [True, True]


async def test_prazdna_odpoved_ma_vlastni_duvod():
    hledani = ODP_TOOL("get_tisk", {"ct": 1})
    # přesně případ z produkce: strop kol, závěrečné volání na max_tokens bez textu
    k = (await _tah(FalesnyLLM([hledani, ODP_STOP("max_tokens")]), replace(N, max_kol=1), MODEL))[-1].data
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "prazdna", "")
    k = await _konec([ODP_STOP("max_tokens")])                 # i hned první volání
    assert (k["stav"], k["duvod"]) == ("strop", "prazdna")
    k = await _konec([ODP_STOP("end_turn")])                   # model skončil normálně, ale nic nenapsal
    assert (k["stav"], k["duvod"]) == ("strop", "prazdna")
    k = await _konec([ODP_STOP("max_tokens", " \n")])          # jen bílé znaky nejsou odpověď
    assert (k["stav"], k["duvod"]) == ("strop", "prazdna")


async def test_prazdna_nezakryje_jiny_duvod_ani_text():
    hledani = ODP_TOOL("get_tisk", {"ct": 1})
    # strop kol a model pak nic nenapsal: důvod kola zůstává (widget k němu doplní „Odpovědět už nestihl“)
    k = (await _tah(FalesnyLLM([hledani, ODP_STOP("end_turn")]), replace(N, max_kol=1), MODEL))[-1].data
    assert (k["stav"], k["duvod"]) == ("strop", "kola")
    k = await _konec([ODP_STOP("max_tokens", "Useknutá")])     # useknutý text zůstává delka
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "delka", "Useknutá")
    for stop in ("refusal", "pause_turn"):                     # odmítnutí a chyba se nemění
        assert (await _konec([ODP_STOP(stop)]))["duvod"] is None
    ev = EV()
    ev.set()
    u = await sber(tah(FalesnyLLM([]), nastroj_ok, M, Registr(), N, MODEL, ev))
    assert (u[-1].data["stav"], u[-1].data["duvod"]) == ("preruseno", None)


async def test_volani_llm_nese_tokeny_premysleni():
    u = await _tah(FalesnyLLM([ODP_STOP("max_tokens", usage=Usage(1000, 8000, 0, 0, premysleni=7900))]), N, MODEL)
    v = next(x for x in u if x.typ == "volani_llm").data
    assert v["premysleni"] == 7900 and v["vystup"] == 8000


class NejhorsiLLM:
    """Jako RealistickyLLM v test_chat_smycka, navíc závěrečné volání bez přemýšlení nečte nic z cache:
    celý prefix platí nejdražší sazbou vstupu (zápis do cache), výstup je plný max_tokens."""

    def __init__(self, odpovedi, prvni_usage):
        self.odpovedi, self.prvni_usage, self.prijate = list(odpovedi), prvni_usage, []

    async def volej(self, *, messages, max_tokens, tool_choice=None, premysleni=True, **kw):
        self.prijate.append((tool_choice, premysleni))
        o = replace(self.odpovedi.pop(0), model=HAIKU)
        if len(self.prijate) == 1:
            return replace(o, usage=self.prvni_usage)
        p = self.prvni_usage
        prefix = p.vstup + p.cache_cteni + p.cache_zapis
        nove = sum(odhad_tokenu(b.get("content") or b.get("text") or "") for b in messages[-1]["content"])
        if premysleni:
            return replace(o, usage=Usage(0, max_tokens, prefix, p.vystup + nove))
        return replace(o, usage=Usage(0, max_tokens, 0, prefix + p.vystup + nove))


@pytest.mark.parametrize("strop, bez", [(0.02, False), (0.025, True)])
async def test_zaver_bez_cache_se_vejde_do_stropu_tahu(strop, bez):
    # Haiku s provozním nastavením (8 000 tokenů odpovědi): velký prefix a nástroje vracejí víc, než se vejde.
    # První volání stojí 0,010 USD. Závěr bez cache (68 000 tokenů vstupu plnou sazbou, 0,0125 USD) se do 0,025
    # vejde i s částí výsledků, do 0,02 ne: tam jde závěr s přemýšlením a z cache jako dřív (strop má přednost).
    # V obou případech výsledky nástrojů omezí peníze, takže tah skončí těsně pod stropem.
    async def nastroj(nazev, argumenty):
        return Vysledek("x" * 88000, [], False)     # 40 000 tokenů

    n = replace(NH, strop_tahu=strop, max_tokenu_odpovedi=8000)
    f = NejhorsiLLM([ODP_TOOLS(("get_tisk", {"ct": 1}), ("get_tisk", {"ct": 2})), ODP_TEXT("x")],
                    Usage(60000, 8000, 0, 0))
    u = await sber(tah(f, nastroj, M, Registr(), n, HAIKU, EV()))
    ceny = [x.data["cena_usd"] for x in u if x.typ == "volani_llm"]
    assert ceny[0] == pytest.approx(0.010) and len(ceny) == 2
    assert f.prijate[-1] == ({"type": "none"}, not bez)
    assert u[-1].data["stav"] == "strop" and u[-1].data["cena_usd"] <= strop
    assert u[-1].data["cena_usd"] > 0.9 * strop         # test opravdu jde ke stropu


class RostouciLLM:
    """Model, který chce nástroje, dokud smí. Usage roste se zprávami jako u skutečného API: předchozí vstup
    se čte z cache, výstup minulého volání a nové výsledky se zapisují, výstup je vždy plný max_tokens.
    Závěr bez přemýšlení nečte nic: celý vstup platí sazbou zápisu do cache."""

    def __init__(self, prvni_vstup):
        self.vstup, self.vystup, self.prijate = prvni_vstup, 0, []

    async def volej(self, *, messages, max_tokens, tool_choice=None, premysleni=True, **kw):
        self.prijate.append((tool_choice, premysleni))
        nove = sum(odhad_tokenu(b.get("content") or b.get("text") or "") for b in messages[-1]["content"]
                   if isinstance(b, dict)) if len(self.prijate) > 1 else 0
        cteni, zapis = (self.vstup, self.vystup + nove) if len(self.prijate) > 1 else (0, 0)
        usage = (Usage(self.vstup, max_tokens, 0, 0) if len(self.prijate) == 1 else
                 Usage(0, max_tokens, cteni, zapis) if premysleni else Usage(0, max_tokens, 0, cteni + zapis))
        self.vstup, self.vystup = self.vstup + (zapis if len(self.prijate) > 1 else 0), max_tokens
        if tool_choice == {"type": "none"}:
            return replace(ODP_TEXT("x", usage), model=HAIKU)
        return replace(ODP_TOOL("get_tisk", {"ct": 1}, usage), model=HAIKU)


@pytest.mark.parametrize("strop", [0.012, 0.02, 0.03, 0.06, 0.1])
@pytest.mark.parametrize("znaku", [2200, 22000, 88000])
async def test_strop_tahu_drzi_i_pres_vic_kol(strop, znaku):
    async def nastroj(nazev, argumenty):
        return Vysledek("x" * znaku, [], False)

    n = replace(NH, strop_tahu=strop, max_tokenu_odpovedi=8000, max_kol=10)
    f = RostouciLLM(20000)
    u = await sber(tah(f, nastroj, M, Registr(), n, HAIKU, EV()))
    assert u[-1].data["stav"] == "strop" and f.prijate[-1][0] == {"type": "none"}
    assert u[-1].data["cena_usd"] <= strop, (u[-1].data, f.prijate)
    # Kde se závěr bez cache vejde po prvním kole (0,006 + 0,0075 USD), smyčka přestane hledat včas, aby na něj
    # zbylo: další kolo nesmí závěr vrátit k přemýšlení, které umí limit odpovědi spotřebovat.
    assert f.prijate[-1][1] is (strop < 0.02), f.prijate


# ---------------------------------------------------------------- záchranné závěrečné volání (#271, druhý běh)
# Log z produkce: „volání skončilo na max_tokens: výstup 8000 tokenů, z toho přemýšlení 7999, bloky ['thinking'],
# závěrečné False“. Limit spotřebovalo přemýšlení v běžném volání (nástroje ještě povolené), závěr bez přemýšlení
# se tedy vůbec nespustil.

JEN_PREMYSLENI = Odpoved([{"type": "thinking", "thinking": "", "signature": "useknuty"}], "max_tokens",
                         Usage(1000, 8000, 0, 0, premysleni=7999), HAIKU, 10)


async def test_beznemu_volani_bez_textu_nasleduje_jedno_zaverecne_bez_premysleni():
    f = ZaznamLLM([JEN_PREMYSLENI, replace(ODP_TEXT("Odpověď z toho, co mám."), model=HAIKU)])
    u = await _tah(f, NH, HAIKU)
    k = u[-1].data
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "premysleni", "Odpověď z toho, co mám.")
    assert f.premysleni == [True, False] and f.prijate_tool_choice == [None, {"type": "none"}]
    # useknutá odpověď (neúplný blok přemýšlení) se zpět neposílá: API odmítá zprávu asistenta končící přemýšlením
    assert [m["role"] for m in f.prijate[1]] == ["user"]
    assert f.prijate[1][0]["content"] == [{"type": "text", "text": M[0]["content"]}, {"type": "text", "text": POKYN_STROP}]
    assert M == [{"role": "user", "content": "Prošel PN 2329?"}]          # zprávy volajícího se nemění
    assert len([x for x in u if x.typ == "volani_llm"]) == 2 and k["cena_usd"] > 0


async def test_zachrana_po_kole_s_nastroji_necha_vysledky_a_vynecha_useknutou_odpoved():
    f = ZaznamLLM([replace(ODP_TOOL("get_tisk", {"ct": 1}), model=HAIKU), JEN_PREMYSLENI,
                   replace(ODP_TEXT("Shrnutí."), model=HAIKU)])
    u = await _tah(f, NH, HAIKU)
    assert (u[-1].data["duvod"], u[-1].data["text"], u[-1].data["kol"]) == ("premysleni", "Shrnutí.", 1)
    zpravy = f.prijate[2]
    assert [m["role"] for m in zpravy] == ["user", "assistant", "user"]
    assert [b["type"] for b in zpravy[-1]["content"]] == ["tool_result", "text"]
    assert zpravy[-1]["content"][-1]["text"] == POKYN_STROP
    assert not any(b.get("type") == "thinking" for m in zpravy if isinstance(m["content"], list) for b in m["content"])
    # zprávy druhého volání (na kterém limit došel) zůstaly beze změny
    assert [b["type"] for b in f.prijate[1][-1]["content"]] == ["tool_result"]


async def test_zachrana_jen_jednou_a_bez_textu_konci_prazdna():
    f = ZaznamLLM([JEN_PREMYSLENI, replace(ODP_STOP("max_tokens"), model=HAIKU)])
    k = (await _tah(f, NH, HAIKU))[-1].data
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "prazdna", "") and len(f.premysleni) == 2
    f = ZaznamLLM([JEN_PREMYSLENI, replace(ODP_STOP("max_tokens", "Začátek"), model=HAIKU)])
    k = (await _tah(f, NH, HAIKU))[-1].data
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "delka", "Začátek")


async def test_useknuty_text_se_nezachranuje_ctenar_ho_uz_vidi():
    # přemýšlení 7253 z 8000 a pár vět textu: druhé volání by text zdvojilo, pokračovat nejde (prefill API odmítá)
    cast = Odpoved([{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": "Tisk 67 prošel"}],
                   "max_tokens", Usage(1000, 8000, 0, 0, premysleni=7253), HAIKU, 10)
    f = ZaznamLLM([cast])
    k = (await _tah(f, NH, HAIKU))[-1].data
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "delka", "Tisk 67 prošel") and len(f.premysleni) == 1


async def test_zachrana_jen_kdyz_model_umi_bez_premysleni_a_neni_vypnuta():
    f = ZaznamLLM([ODP_STOP("max_tokens")])
    assert (await _tah(f, N, MODEL))[-1].data["duvod"] == "prazdna" and len(f.premysleni) == 1     # Sonnet
    f = ZaznamLLM([JEN_PREMYSLENI])
    k = (await _tah(f, replace(NH, zaver_bez_premysleni=False), HAIKU))[-1].data
    assert k["duvod"] == "prazdna" and len(f.premysleni) == 1


async def test_zachrana_se_musi_vejit_do_stropu_tahu():
    # první volání 0,005 USD (10 000 vstup + 8 000 výstup); záchrana bez cache nejvýš 0,00125 + 0,004
    drahe = replace(JEN_PREMYSLENI, usage=Usage(10000, 8000, 0, 0, premysleni=7999))
    n = replace(NH, max_tokenu_odpovedi=8000)
    f = ZaznamLLM([drahe])
    k = (await _tah(f, replace(n, strop_tahu=0.010), HAIKU))[-1].data
    assert (k["duvod"], len(f.premysleni)) == ("prazdna", 1) and k["cena_usd"] <= 0.010
    # nejhorší případ záchrany: celý vstup sazbou zápisu do cache a plný výstup
    f = ZaznamLLM([drahe, Odpoved([{"type": "text", "text": "x"}], "end_turn", Usage(0, 8000, 0, 10100), HAIKU, 10)])
    k = (await _tah(f, replace(n, strop_tahu=0.0105), HAIKU))[-1].data
    assert (k["duvod"], len(f.premysleni)) == ("premysleni", 2) and k["cena_usd"] <= 0.0105


async def test_zachrana_se_musi_vejit_do_casu_tahu():
    n = replace(NH, max_tokenu_odpovedi=8000)
    f = ZaznamLLM([JEN_PREMYSLENI])
    k = (await _tah(f, n, HAIKU, zbyva_s=lambda: 12.0))[-1].data       # na odpověď by zbylo pod 1 500 tokenů
    assert (k["duvod"], len(f.premysleni)) == ("prazdna", 1)
    f = ZaznamLLM([JEN_PREMYSLENI, replace(ODP_TEXT("Stručně."), model=HAIKU)])
    k = (await _tah(f, n, HAIKU, zbyva_s=lambda: 25.0))[-1].data
    assert k["duvod"] == "premysleni" and f.prijate_max == [8000, 3000]      # (25 − 5) s × 150 tokenů/s
    f = ZaznamLLM([JEN_PREMYSLENI, replace(ODP_TEXT("Celá."), model=HAIKU)])
    await _tah(f, n, HAIKU, zbyva_s=lambda: 300.0)
    assert f.prijate_max == [8000, 8000]                                # nikdy víc než max_tokenu_odpovedi


# ---------------------------------------------------------------- limit přemýšlení jednoho volání (#271, třetí kolo)
# Na produkci třetí podoba téže příčiny: model po velkých výsledcích nástrojů přemýšlel přes 30 s, stream byl celou
# dobu tichý a volání skončilo ReadTimeoutem (stav chyba, hláška „přetížený“). Volání, které do limitu nevydá
# žádný text ani nedoběhne, se proto ruší a následuje stejné záchranné závěrečné volání jako po max_tokens.

from hlidac_rag.chat.llm import CasVyprsel, Pretizeno  # noqa: E402

NHL = replace(NH, limit_premysleni_s=0.05)
VISI = "visi"


class PomalyLLM(ZaznamLLM):
    """ZaznamLLM; odpověď VISI = volání, které přemýšlí bez konce (stream mlčí), dokud ho smyčka nezruší."""

    def __init__(self, odpovedi):
        super().__init__(odpovedi)
        self.zruseno = 0

    async def volej(self, *, premysleni=True, **kw):
        if self.odpovedi and self.odpovedi[0] == VISI:
            self.odpovedi.pop(0)
            self.premysleni.append(premysleni)
            self.prijate_tool_choice.append(kw.get("tool_choice"))
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                self.zruseno += 1
                raise
        return await super().volej(premysleni=premysleni, **kw)


async def test_volani_ktere_jen_premysli_se_zrusi_a_nasleduje_zachrana():
    f = PomalyLLM([replace(ODP_TOOL("get_tisk", {"ct": 1}), model=HAIKU), VISI, replace(ODP_TEXT("Shrnutí."), model=HAIKU)])
    u = await _tah(f, NHL, HAIKU)
    k = u[-1].data
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "premysleni", "Shrnutí.")
    assert f.zruseno == 1 and f.premysleni == [True, True, False]
    assert f.prijate_tool_choice == [None, None, {"type": "none"}]
    # zrušené volání mohlo být účtováno: horní odhad jde do ceny tahu a služba se o něm dozví
    zruseno = [x for x in u if x.typ == "volani_zruseno"]
    ceny = [x.data["cena_usd"] for x in u if x.typ == "volani_llm"]
    assert len(zruseno) == 1 and zruseno[0].data["cena_usd"] > 0
    assert k["cena_usd"] == pytest.approx(sum(ceny) + zruseno[0].data["cena_usd"])


async def test_zrusene_volani_bez_mista_na_zachranu_konci_chybou_cas_ne_pretizenim():
    f = PomalyLLM([VISI])
    k = (await _tah(f, replace(NHL, strop_tahu=0.0001), HAIKU))[-1].data
    assert (k["stav"], k["duvod"], k["text"]) == ("chyba", "cas", "") and f.zruseno == 1
    casy = iter([40.0, 9.0])                       # při volání zbývá dost, po zrušení už na záchranu ne
    f = PomalyLLM([VISI])
    k = (await _tah(f, NHL, HAIKU, zbyva_s=lambda: next(casy)))[-1].data
    assert (k["stav"], k["duvod"]) == ("chyba", "cas") and f.zruseno == 1


async def test_ke_konci_tahu_se_volani_nerusi_a_uvodni_veta_zachrane_nevadi():
    # do konce tahu zbývá míň než na záchranu: volání se nechá doběhnout
    class Pozde:
        async def volej(self, *, na_text, **kw):
            await asyncio.sleep(0.2)
            await na_text("Stihl jsem to.")
            return replace(ODP_TEXT("Stihl jsem to."), model=HAIKU)

    k = (await _tah(Pozde(), NHL, HAIKU, zbyva_s=lambda: 15.01))[-1].data      # 0,01 s nad rezervou na záchranu
    assert (k["stav"], k["text"]) == ("ok", "Stihl jsem to.")
    # úvodní věta před nástrojem z dřívějšího kola: záchrana proběhne a naváže na ni
    uvod = Odpoved([{"type": "text", "text": "Podívám se do dat."},
                    {"type": "tool_use", "id": "tu_u", "name": "get_tisk", "input": {"ct": 1}}], "tool_use", MALA, HAIKU, 10)
    f = PomalyLLM([uvod, VISI, replace(ODP_TEXT("Shrnutí."), model=HAIKU)])
    k = (await _tah(f, NHL, HAIKU))[-1].data
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "premysleni", "Podívám se do dat.\n\nShrnutí.")
    f = ZaznamLLM([uvod, JEN_PREMYSLENI, replace(ODP_TEXT("Shrnutí."), model=HAIKU)])      # totéž po max_tokens
    assert (await _tah(f, NH, HAIKU))[-1].data["text"] == "Podívám se do dat.\n\nShrnutí."
    useknuto = replace(JEN_PREMYSLENI, stop_reason="model_context_window_exceeded")
    f = ZaznamLLM([useknuto, replace(ODP_TEXT("x"), model=HAIKU)])
    assert (await _tah(f, NH, HAIKU))[-1].data["duvod"] == "premysleni"


async def test_limit_premysleni_se_netyka_volani_ktere_uz_pise_ani_jinych_modelu():
    class PiseLLM:
        async def volej(self, *, na_text, **kw):
            await na_text("První věta. ")
            await asyncio.sleep(0.2)                    # déle než limit, ale text už teče
            await na_text("Druhá.")
            return replace(ODP_TEXT(""), content=[{"type": "text", "text": "První věta. Druhá."}], model=HAIKU)

    k = (await _tah(PiseLLM(), NHL, HAIKU))[-1].data
    assert (k["stav"], k["text"]) == ("ok", "První věta. Druhá.")

    class PomalySonnet:
        async def volej(self, *, na_text, **kw):
            await asyncio.sleep(0.2)
            await na_text("Odpověď.")
            return ODP_TEXT("Odpověď.")

    n = replace(N, limit_premysleni_s=0.05)             # Sonnet neumí závěr bez přemýšlení: rušit nemá smysl
    assert (await _tah(PomalySonnet(), n, MODEL))[-1].data["stav"] == "ok"
    f = PomalyLLM([replace(ODP_TEXT("x"), model=HAIKU)])
    assert (await _tah(f, replace(NH, limit_premysleni_s=0.0), HAIKU))[-1].data["stav"] == "ok"   # 0 = vypnuto


async def test_casovy_limit_volani_bez_textu_vede_k_zachrane_jinak_chyba_cas():
    # ReadTimeout tichého streamu (llm.CasVyprsel): není to přetížení, ale přemýšlení přes limit čtení
    f = ZaznamLLM([CasVyprsel("časový limit ve streamu: ReadTimeout"), replace(ODP_TEXT("Stručně."), model=HAIKU)])
    k = (await _tah(f, NH, HAIKU))[-1].data
    assert (k["stav"], k["duvod"], k["text"]) == ("strop", "premysleni", "Stručně.") and f.premysleni == [True, False]
    assert k["cena_usd"] > 0.0009                      # i odhad nedoběhlého volání (služba ho už zapsala sama)
    f = ZaznamLLM([CasVyprsel("x")])
    k = (await _tah(f, N, MODEL))[-1].data             # Sonnet: bez záchrany, hláška o čase
    assert (k["stav"], k["duvod"]) == ("chyba", "cas")
    k = await _konec([Pretizeno("529")])               # skutečné přetížení zůstává přetížením
    assert (k["stav"], k["duvod"]) == ("chyba", "pretizeno")
