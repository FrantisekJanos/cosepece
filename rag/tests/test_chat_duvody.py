"""Důvod, proč tah skončil: každý má ve widgetu vlastní hlášku (konverzace z 30. 11. 2026)."""
import asyncio
from dataclasses import replace

import pytest
from test_chat_smycka import EV, MODEL, N, ODP_STOP, ODP_TEXT, ODP_TOOL, FalesnyLLM, M, nastroj_ok, sber

from hlidac_rag.chat.beh import BehTahu
from hlidac_rag.chat.llm import Usage
from hlidac_rag.chat.registr import Registr
from hlidac_rag.chat.smycka import tah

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
