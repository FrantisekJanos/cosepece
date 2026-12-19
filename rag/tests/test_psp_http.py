"""Testy stahování z psp.cz (Fetcher): opakování po krátkém výpadku, bez sítě a bez čekání."""
import io
import urllib.error

import pytest

from hlidac_rag.psp import http
from hlidac_rag.psp.http import Fetcher


class Odpoved(io.BytesIO):
    pass


def chyba_http(kod: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://www.psp.cz/x", kod, "chyba", None, None)


@pytest.fixture
def sit(monkeypatch):
    """Podvržená síť: fronta výsledků (bajty nebo výjimka) a seznam pauz, které by Fetcher čekal."""
    stav = {"fronta": [], "pauzy": []}

    def urlopen(req, timeout=None):
        vysledek = stav["fronta"].pop(0)
        if isinstance(vysledek, Exception):
            raise vysledek
        return Odpoved(vysledek)

    monkeypatch.setattr(http.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(http.time, "sleep", stav["pauzy"].append)
    return stav


@pytest.mark.parametrize("chyba", [
    urllib.error.URLError(TimeoutError("timed out")),
    TimeoutError("The read operation timed out"),
    ConnectionResetError("spojení přerušeno"),
    chyba_http(408),
    chyba_http(503),
])
def test_kratky_vypadek_se_zkusi_znovu(sit, chyba):
    sit["fronta"] = [chyba, b"ok"]
    f = Fetcher(delay=0)
    assert f.get("/x") == b"ok"
    assert sit["pauzy"] == [15]
    assert f.requests == 2


def test_po_trech_pokusech_chyba(sit):
    sit["fronta"] = [TimeoutError("1"), TimeoutError("2"), TimeoutError("3")]
    with pytest.raises(TimeoutError, match="3"):
        Fetcher(delay=0).get("/x")
    assert sit["pauzy"] == [15, 60]


def test_pri_delsim_vypadku_se_dalsi_stranky_neopakuji(sit):
    f = Fetcher(delay=0)
    sit["fronta"] = [TimeoutError()] * 4
    for _ in range(2):  # první adresa vyčerpá tři pokusy, druhá má jen jeden
        with pytest.raises(TimeoutError):
            f.get("/x")
    assert f.requests == 4
    sit["fronta"] = [b"ok", TimeoutError(), b"ok"]  # po úspěchu se zase opakuje
    assert f.get("/x") == b"ok"
    assert f.get("/y") == b"ok"


@pytest.mark.parametrize("kod", [403, 500])
def test_trvala_chyba_se_neopakuje(sit, kod):
    sit["fronta"] = [chyba_http(kod)]
    with pytest.raises(urllib.error.HTTPError):
        Fetcher(delay=0).get("/x")
    assert sit["pauzy"] == []


def test_404_je_none(sit):
    sit["fronta"] = [chyba_http(404)]
    assert Fetcher(delay=0).get("/x") is None
