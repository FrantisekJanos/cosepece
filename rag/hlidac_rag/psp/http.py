"""Šetrné stahování z psp.cz: jeden požadavek za sekundu, slušný User-Agent."""
from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.request

BASE = "https://www.psp.cz"
USER_AGENT = "HlidacZakonu/1.0 (+https://cosepece.cz)"
# pauzy v sekundách před dalšími pokusy (stejně jako Source::RETRY_DELAYS v PHP): psp.cz občas krátce neodpovídá
PAUZY_OPAKOVANI = (15, 60)
PRECHODNE_STAVY = {408, 429, 502, 503, 504}


def _prechodna(e: Exception) -> bool:
    """Má smysl to zkusit znovu? Timeout, přerušené spojení a přechodné stavy HTTP ano, ostatní odpovědi serveru ne."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code in PRECHODNE_STAVY
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException))


class Fetcher:
    def __init__(self, delay: float = 1.0, timeout: float = 60.0):
        self.delay = delay
        self.timeout = timeout
        self._last = 0.0
        self.requests = 0
        self._vypadek = False

    def get(self, url: str) -> bytes | None:
        """Vrátí tělo odpovědi, None při 404. Přechodnou chybu zkusí ještě dvakrát, potom ji (a jiné hned) vyhodí.

        Když ani opakování nepomůže, další adresy mají do prvního úspěchu jen jeden pokus: při delším výpadku by
        se jinak čekalo u každé z až tisíce stránek.
        """
        if url.startswith("/"):
            url = BASE + url
        pauzy = () if self._vypadek else PAUZY_OPAKOVANI
        for pokus in range(len(pauzy) + 1):
            try:
                telo = self._stahni(url)
            except Exception as e:
                if not _prechodna(e):
                    raise
                if pokus == len(pauzy):
                    self._vypadek = True
                    raise
                time.sleep(pauzy[pokus])
            else:
                self._vypadek = False
                return telo

    def _stahni(self, url: str) -> bytes | None:
        wait = self._last + self.delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        finally:
            self._last = time.monotonic()
            self.requests += 1
