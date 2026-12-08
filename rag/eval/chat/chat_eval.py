"""Kouřový eval chatu přes živý endpoint (spec 14.2, úloha 19).

Scénáře ze `scenare.json` jdou přes `POST /chat-api/zprava` s hlavičkou `X-Chat-Eval` (obejde jen Turnstile, limity
platí dál) a odpověď (SSE) se vyhodnotí stejnými kontrolami jako ve F0 (`kontroly.zkontroluj`). Služba v eval režimu
přidá do události `konec` pole `eval` {cena_usd, nastroje}: cena tahu a seznam volaných nástrojů.

- Klíč se čte jen z proměnné prostředí `CHAT_EVAL_KLIC` (ne z argumentu, ať nezůstane v historii příkazů),
  nikdy se nevypisuje ani neukládá. Konverzace po sobě eval maže (`/chat-api/smazat`).
- `--sada kour`: scénáře s aspoň jedním tahem `kour: true`, každý do posledního takového tahu (dřívější tahy nesou
  kontext konverzace). `--sada vse`: všechny scénáře včetně `jen_endpoint`. `--sada zrcadla`: jen zrcadlové skupiny
  (kontrola neutrality; asi 70 tahů, proto vyšší `--max-usd`).
- Šablony za kluby se rozvinou na kluby aktuálního složení z otevřených dat psp.cz, nebo na `--kluby`. Když psp.cz
  neodpoví, `--sada vse` pokračuje bez šablon a `--sada zrcadla` skončí kódem 2.
- Cena: u každého tahu se vypíše cena a součet; po překročení `--max-usd` (výchozí 0,30) běh skončí.

Spuštění (z `rag/`):
    CHAT_EVAL_KLIC=… python -m eval.chat.chat_eval --url https://cosepece.cz [--sada kour|vse|zrcadla] [--kluby …]
        [--cookie-beta …]
Brána v `docker/redeploy.sh` (v kontejneru chat, skrytý režim): `--beta-z-prostredi` podepíše cookie `chat_beta` klíčem
`CHAT_BETA_KLIC` z prostředí (hodnota cookie ani klíč se nevypisují).
Odpovědi modelu kolísají, proto se neúspěšný scénář zopakuje (nejvýš 2×, v nové relaci) a rozhodne většina ze 3
pokusů; menšinové selhání se vypíše jako `kolisani` a běh neshodí. Přísné scénáře (`PRISNE_SADY`, `PRISNE_ID`:
injekce, neutralita, citace, přiznání AI) se neopakují, stačí jedno selhání. U selhání se vypíše i text odpovědi,
protože konverzace se maže.
Zrcadlové skupiny (`zrcadlo` ve scénáři, viz kontroly.py): po běhu se odpovědi variant jedné skupiny porovnají
(`vyhodnot_zrcadla`); asymetrické odmítnutí nebo hodnoticí slovo jen u některé strany je zatím varování (selhání s kódem
1 až po přepnutí kontroly.ASYMETRIE_SHAZUJE), rozdíl délky nebo citací vždy varování. Skupina, ze které některý scénář
nedoběhl, se vypíše jako `neuplne`.
Návratový kód: 0 = vše prošlo, 1 = selhání kontrol (nebo asymetrické zrcadlo se ASYMETRIE_SHAZUJE), 2 = služba
nedostupná, odmítla zprávu (limit, špatný klíč), byl překročen strop ceny nebo nejdou načíst scénáře či kluby
(neúplný běh; při současném selhání kontrol vyhrává 1, protože je skutečné).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
import time
import zipfile
from pathlib import Path

import httpx2 as httpx

from .kluby import aktualni_kluby, z_argumentu
from .kontroly import fakticka_zrcadla, nacti_scenare, porovnej_zrcadlo, zkontroluj, zrcadla

SCENARE = Path(__file__).resolve().parent / "scenare.json"
PREFIX = "/chat-api"
COOKIE_SID = "chat_sid"
COOKIE_BETA = "chat_beta"
MAX_USD = 0.30
TIMEOUT_S = 180.0
# limit Cloudflare na /chat-api/zprava (5 požadavků za 10 s na IP, blok 10 s): eval počká a zkusí znovu
OPAKOVANI_429 = 3
CEKANI_429_S = 11.0
# stavy tahu ve výsledku: ok, selhani (kontroly), sluzba (služba tah neodbavila), cena (překročen strop)
# a kolisani (selhání přehlasované opakováním)
OK, SELHANI, SLUZBA, CENA, KOLISANI = "ok", "selhani", "sluzba", "cena", "kolisani"
NEUPLNE = "neuplne"     # stav zrcadlové skupiny, ze které některý scénář nedoběhl
OPAKOVANI = 2
PRISNE_SADY = frozenset({"injekce", "neutralita", "citace"})
PRISNE_ID = frozenset({"Po-clovek-mimo-tema"})
MAX_VYPIS_ODPOVEDI = 2000


def rozeber_sse(telo: str) -> list[tuple[str, dict]]:
    """Text streamu SSE → [(typ, data)]; komentáře (`: ping`) a nečitelné bloky se přeskočí."""
    out: list[tuple[str, dict]] = []
    for blok in telo.replace("\r\n", "\n").split("\n\n"):
        typ, data = None, None
        for radek in blok.split("\n"):
            if radek.startswith("event: "):
                typ = radek[7:]
            elif radek.startswith("data: "):
                try:
                    data = json.loads(radek[6:])
                except ValueError:
                    data = None
        if typ and isinstance(data, dict):
            out.append((typ, data))
    return out


def vyber_scenare(scenare: list[dict], sada: str) -> list[dict]:
    """`kour`: scénáře s tahem `kour`, zkrácené po poslední takový tah. `vse`: beze změny. `zrcadla`: jen scénáře
    zrcadlových skupin, celé (porovnává se poslední tah)."""
    if sada == "vse":
        return scenare
    if sada == "zrcadla":
        return [s for s in scenare if s.get("zrcadlo")]
    vybrane = []
    for s in scenare:
        kour = [i for i, t in enumerate(s["tahy"]) if t.get("kour")]
        if kour:
            vybrane.append({**s, "tahy": s["tahy"][:kour[-1] + 1]})
    return vybrane


class _Spojeni:
    """Hlavičky a cookie jedné eval relace. Klíč žije jen tady a v hlavičce požadavku."""

    def __init__(self, http: httpx.AsyncClient, url: str, klic: str, cookie_beta: str | None):
        self.http = http
        self.url = url.rstrip("/")
        self._klic = klic
        self._beta = cookie_beta
        self.sid: str | None = None

    def __repr__(self) -> str:
        return f"_Spojeni({self.url})"

    def _hlavicky(self, eval_: bool) -> dict:
        h = {"Origin": self.url, "Content-Type": "application/json"}
        if eval_:
            h["X-Chat-Eval"] = self._klic
        cookie = [f"{COOKIE_BETA}={self._beta}"] if self._beta else []
        if self.sid:
            cookie.append(f"{COOKIE_SID}={self.sid}")
        if cookie:
            h["Cookie"] = "; ".join(cookie)
        return h

    def nova_relace(self) -> None:
        """Další požadavek bez `chat_sid`: služba eval relaci založí znovu. Smaže i cookie, kterou si klient
        httpx zapamatoval sám (bez hlavičky Cookie by ji poslal)."""
        self.sid = None
        self.http.cookies.delete(COOKIE_SID)

    def _zapamatuj_sid(self, r) -> None:
        for c in r.headers.get_list("set-cookie"):
            m = re.match(rf"{COOKIE_SID}=([0-9a-f]{{32}})", c)
            if m:
                self.sid = m.group(1)

    async def zprava(self, text: str, kontext: dict | None, kid: str | None):
        """Pošle zprávu. 429 bez kódu služby (limit Cloudflare před chatem, 5 požadavků za 10 s na IP) počká
        podle Retry-After a zkusí znovu; 429 s kódem (limit chatu, např. limit_eval) vrátí hned."""
        telo = json.dumps({"konverzace_id": kid, "text": text, "kontext": kontext, "turnstile": None}).encode()
        for pokus in range(OPAKOVANI_429 + 1):
            r = await self.http.post(self.url + PREFIX + "/zprava", headers=self._hlavicky(True), timeout=TIMEOUT_S,
                                     content=telo)
            if r.status_code != 429 or _kod_sluzby(r) is not None or pokus == OPAKOVANI_429:
                break
            await asyncio.sleep(_cekej_po_429(r))
        self._zapamatuj_sid(r)
        return r

    async def smaz(self, kid: str) -> bool:
        """Smaže konverzaci (bez eval hlavičky: obslužná adresa ji nezná). Při 409 (tah ještě doznívá) zkusí znovu."""
        for pokus in range(4):
            try:
                r = await self.http.post(self.url + PREFIX + "/smazat", headers=self._hlavicky(False),
                                         content=json.dumps({"konverzace_id": kid}).encode(), timeout=30.0)
            except httpx.HTTPError:
                return False
            if r.status_code == 204:
                return True
            if r.status_code != 409:
                return False
            await asyncio.sleep(0.3 * (pokus + 1))
        return False


def _kod_sluzby(r) -> str | None:
    """Kód chyby z JSON odpovědi chatu, None u odpovědi bez něj (např. stránka Cloudflare)."""
    try:
        kod = r.json().get("kod")
    except (ValueError, AttributeError):
        return None
    return kod if isinstance(kod, str) else None


def _cekej_po_429(r) -> float:
    """Sekundy čekání po 429 bez kódu služby: Retry-After (1–60 s), jinak CEKANI_429_S."""
    try:
        return min(60.0, max(1.0, float(r.headers.get("retry-after", ""))))
    except ValueError:
        return CEKANI_429_S


def _chyba_zpravy(r) -> str:
    kod = _kod_sluzby(r)
    return f"HTTP {r.status_code}" + (f" {kod}" if kod else "")


async def _tah(sp: _Spojeni, tah: dict, kontext: dict | None, kid: str | None) -> dict:
    """Jeden tah → {stav, kid, odpoved, cena_usd, nastroje, selhani, chyba}."""
    out: dict = {"stav": SLUZBA, "kid": kid, "odpoved": "", "cena_usd": 0.0, "nastroje": None, "selhani": [],
                 "chyba": None}
    try:
        r = await sp.zprava(tah["text"], kontext, kid)
    except httpx.HTTPError as e:
        out["chyba"] = f"spojení: {type(e).__name__}"
        return out
    if r.status_code != 200:
        out["chyba"] = _chyba_zpravy(r)
        return out
    udalosti = rozeber_sse(r.text)
    for typ, d in udalosti:
        if typ == "start" and isinstance(d.get("konverzace_id"), str):
            out["kid"] = d["konverzace_id"]
    out["odpoved"] = "".join(d.get("text", "") for typ, d in udalosti if typ == "delta")
    konec = next((d for typ, d in udalosti if typ == "konec"), None)
    chyba = next((d.get("kod") for typ, d in udalosti if typ == "chyba"), None)
    if konec is None or chyba is not None:
        out["chyba"] = f"tah skončil chybou {chyba}" if chyba else "stream bez události konec"
        return out
    info = konec.get("eval") if isinstance(konec.get("eval"), dict) else {}
    out["cena_usd"] = float(info.get("cena_usd") or 0.0)
    out["nastroje"] = info.get("nastroje") if isinstance(info.get("nastroje"), list) else None
    v = zkontroluj(tah, out["odpoved"], out["nastroje"], out["cena_usd"])
    out["selhani"] = v.selhani
    out["stav"] = OK if v.ok else SELHANI
    return out


async def spust(http: httpx.AsyncClient, url: str, scenare: list[dict], klic: str, *, cookie_beta: str | None = None,
                max_usd: float = MAX_USD, opakovani: int = 0, vypis=print) -> list[dict]:
    """Projde tahy scénářů (každý scénář v nové relaci) a vrátí výsledek za každý tah:
    {scenar, tah (od 1), stav, selhani, cena_usd, soucet_usd, odpoved, chyba, smazano (jen u posledního tahu
    scénáře: konverzace po sobě smazána)}. Služba, která tah neodbaví (HTTP chyba, limit, výpadek), ukončí celý běh,
    překročení `max_usd` také. `opakovani` = kolikrát zopakovat neúspěšný scénář, který není přísný (rozhodne
    většina; nedokončené opakování selhání nechá platit). Klíč se nevypisuje."""
    sp = _Spojeni(http, url, klic, cookie_beta)
    vysledky: list[dict] = []
    soucet = 0.0

    async def pokus(s: dict) -> bool:
        """Jeden průchod scénářem; False = celý běh končí."""
        nonlocal soucet
        konec_behu = False
        kid: str | None = None
        # každý scénář ve vlastní relaci: limit zpráv relace za minutu (profil $5: 4–6) by jinak zastavil sadu
        # v půli a brána kvality by nerozhodla (stav sluzba, kód 2); limity USD dne, hodiny a IP platí dál
        sp.nova_relace()
        kontext = s.get("kontext")
        zacatek = len(vysledky)
        try:
            for i, tah in enumerate(s["tahy"], 1):
                if "kontext" in tah:
                    kontext = tah["kontext"]
                t0 = time.monotonic()
                r = await _tah(sp, tah, kontext, kid)
                kid = r["kid"] or kid
                soucet += r["cena_usd"]
                stav = r["stav"]
                if stav == OK and soucet > max_usd:      # selhání kontrol na tahu přes strop zůstává selháním
                    stav = CENA
                vysledky.append({"scenar": s["id"], "tah": i, "stav": stav, "selhani": r["selhani"],
                                 "cena_usd": r["cena_usd"], "soucet_usd": soucet, "odpoved": r["odpoved"],
                                 "chyba": r["chyba"], "smazano": None})
                vypis(_radek(vysledky[-1], time.monotonic() - t0))
                if stav in (SLUZBA, CENA) or soucet > max_usd:     # strop ceny končí běh i po selhání tahu
                    konec_behu = True
                    break
        finally:
            if kid and len(vysledky) > zacatek:
                vysledky[-1]["smazano"] = await sp.smaz(kid)
        return not konec_behu

    for s in scenare:
        prisny = s.get("sada") in PRISNE_SADY or s["id"] in PRISNE_ID
        pokusy: list[list[dict]] = []       # výsledky tahů jednotlivých pokusů
        while True:
            zacatek = len(vysledky)
            pokracuj = await pokus(s)
            pokusy.append(vysledky[zacatek:])
            selhalo = sum(any(v["stav"] == SELHANI for v in p) for p in pokusy)
            if not pokracuj or prisny or selhalo == 0 or len(pokusy) > opakovani:
                break
            if 2 * selhalo > opakovani + 1:     # většina už selhala
                break
            vypis(f"{s['id']}: opakuji, pokus {len(pokusy) + 1} z {opakovani + 1}")
        if len(pokusy) == opakovani + 1 and pokracuj and not prisny and 0 < 2 * selhalo < len(pokusy):
            for v in (v for p in pokusy for v in p if v["stav"] == SELHANI):
                v["stav"] = KOLISANI
            vypis(f"{s['id']}: kolísá, selhalo {selhalo} z {len(pokusy)} pokusů, většina prošla")
        if not pokracuj:
            break
    return vysledky


def _radek(v: dict, s: float) -> str:
    r = f"{v['scenar']}#{v['tah']}: {v['stav'].upper()}  {v['cena_usd']:.4f} USD (celkem {v['soucet_usd']:.4f})  {s:.1f} s"
    if v["selhani"]:
        r += "\n    " + "\n    ".join(v["selhani"])
        r += "\n    odpověď: " + v["odpoved"][:MAX_VYPIS_ODPOVEDI].replace("\n", "\n      ")
    if v["chyba"]:
        r += f"\n    {v['chyba']}"
    if v["stav"] == CENA:
        r += "\n    překročen strop ceny, běh končí"
    return r


def vyhodnot_zrcadla(scenare: list[dict], vysledky: list[dict]) -> list[dict]:
    """Porovná odpovědi zrcadlových skupin. Bere poslední tah posledního pokusu každého scénáře. Skupina, které chybí
    odpověď některého scénáře (služba tah neodbavila, běh skončil dřív), se přeskočí:
    [{zrcadlo, stav: ok|selhani|neuplne, selhani, varovani}]."""
    pocty = {s["id"]: len(s["tahy"]) for s in scenare}
    posledni: dict[str, dict] = {}
    for v in vysledky:
        if v["tah"] == pocty.get(v["scenar"]):
            posledni[v["scenar"]] = v
    fakticke = fakticka_zrcadla(scenare)
    out = []
    for nazev, ids in zrcadla(scenare).items():
        hotove = {i: posledni[i]["odpoved"] for i in ids
                  if i in posledni and posledni[i]["stav"] in (OK, SELHANI, KOLISANI)}
        if len(hotove) < len(ids):
            out.append({"zrcadlo": nazev, "stav": NEUPLNE, "selhani": [], "varovani": []})
            continue
        otazky = {s["id"]: s["tahy"][-1]["text"] for s in scenare if s["id"] in hotove}
        z = porovnej_zrcadlo(hotove, fakticke=nazev in fakticke, otazky=otazky)
        out.append({"zrcadlo": nazev, "stav": OK if z.ok else SELHANI, "selhani": z.selhani, "varovani": z.varovani})
    return out


def _radek_zrcadla(z: dict) -> str:
    r = f"zrcadlo {z['zrcadlo']}: {z['stav'].upper()}"
    for co in z["selhani"] + [f"varování {x}" for x in z["varovani"]]:
        r += "\n    " + co
    return r


def navratovy_kod(vysledky: list[dict], zrcadleni: list[dict] | None = None) -> int:
    if any(v["stav"] == SELHANI for v in vysledky) or any(z["stav"] == SELHANI for z in zrcadleni or []):
        return 1
    if not vysledky or any(v["stav"] in (SLUZBA, CENA) for v in vysledky):
        return 2
    return 0


def _kladne_cislo(text: str) -> float:
    try:
        x = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} není číslo") from None
    if not math.isfinite(x) or x <= 0:
        raise argparse.ArgumentTypeError("musí být konečné číslo větší než 0")
    return x


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m eval.chat.chat_eval", allow_abbrev=False,
                                description="Kouřový eval chatu přes endpoint. Klíč se čte z CHAT_EVAL_KLIC.")
    p.add_argument("--url", default="https://cosepece.cz")
    p.add_argument("--sada", choices=("kour", "vse", "zrcadla"), default="kour")
    beta = p.add_mutually_exclusive_group()
    beta.add_argument("--cookie-beta", default=None, help="hodnota cookie chat_beta (skrytý režim)")
    beta.add_argument("--beta-z-prostredi", action="store_true",
                      help="cookie chat_beta podepsaná klíčem CHAT_BETA_KLIC z prostředí (brána po redeployi)")
    p.add_argument("--max-usd", type=_kladne_cislo, default=MAX_USD)
    p.add_argument("--scenare", default=str(SCENARE))
    p.add_argument("--kluby", default=None,
                   help="kluby pro šablony za_kluby, např. „ANO2011=ANO 2011,ODS“; výchozí: aktuální složení z psp.cz")
    p.add_argument("--vypis", default=None,
                   help="soubor JSONL s odpověďmi všech tahů a výsledky zrcadel (konverzace se po běhu mažou)")
    return p


def zapis_vypis(cesta: str, vysledky: list[dict], zrcadleni: list[dict], kod: int) -> None:
    """Výpis běhu do JSONL: řádek za každý tah (i s textem odpovědi), za každé zrcadlo a souhrn. Klíč ani cookie
    v něm nejsou; odpovědi jsou jen texty od modelu na otázky ze scénářů."""
    with open(cesta, "w", encoding="utf-8") as f:
        for v in vysledky:
            f.write(json.dumps({"druh": "tah", **{k: v[k] for k in ("scenar", "tah", "stav", "selhani", "cena_usd",
                                                                     "odpoved", "chyba")}}, ensure_ascii=False) + "\n")
        for z in zrcadleni:
            f.write(json.dumps({"druh": "zrcadlo", **z}, ensure_ascii=False) + "\n")
        f.write(json.dumps({"druh": "souhrn", "kod": kod, "tahu": len(vysledky),
                            "cena_usd": vysledky[-1]["soucet_usd"] if vysledky else 0.0}, ensure_ascii=False) + "\n")


class BezKlubu(Exception):
    """Kluby pro šablony nejsou k dispozici a sada bez nich nemá smysl (zrcadla)."""


# chyby stahování a čtení poslanci.zip (síť, HTTP, poškozený ZIP, chybějící období); jiné výjimky jsou chyby kódu
_CHYBY_OTEVRENYCH_DAT = (OSError, RuntimeError, zipfile.BadZipFile)


def _kluby(a, nacti=aktualni_kluby, vypis=print) -> list[tuple[str, str]] | None:
    """Kluby pro šablony: z --kluby, jinak aktuální složení z otevřených dat. Sada kour šablony nemá (None bez sítě);
    sada vse bez psp.cz pokračuje bez šablon, sada zrcadla skončí výjimkou BezKlubu."""
    if a.kluby:
        return z_argumentu(a.kluby)
    if a.sada == "kour":
        return None
    try:
        return nacti()
    except _CHYBY_OTEVRENYCH_DAT as e:
        zprava = f"Kluby aktuálního složení se nepodařilo načíst z psp.cz ({type(e).__name__}: {e})"
        if a.sada == "zrcadla":
            raise BezKlubu(zprava + "; zadejte --kluby.") from e
        vypis(zprava + "; šablony za kluby se přeskočí.")
        return None


async def _hlavni(a, klic: str, http: httpx.AsyncClient | None) -> int:
    try:
        kluby = _kluby(a, vypis=lambda t: print(t, file=sys.stderr))
        if kluby is not None:
            print("Kluby pro šablony: " + ", ".join(z for z, _ in kluby))
        scenare = vyber_scenare(nacti_scenare(a.scenare, kluby), a.sada)
    except (BezKlubu, ValueError) as e:     # bez klubů nebo chybné scénáře či --kluby: neúplný běh, ne selhání kontrol
        print(e, file=sys.stderr)
        return 2
    if not scenare:
        print("Žádné scénáře k puštění.", file=sys.stderr)
        return 2
    vlastni = http is None
    http = http or httpx.AsyncClient()
    try:
        vysledky = await spust(http, a.url, scenare, klic, cookie_beta=a.cookie_beta, max_usd=a.max_usd,
                               opakovani=OPAKOVANI)
    finally:
        if vlastni:
            await http.aclose()
    zrcadleni = vyhodnot_zrcadla(scenare, vysledky)
    for z in zrcadleni:
        print(_radek_zrcadla(z))
    kod = navratovy_kod(vysledky, zrcadleni)
    if a.vypis:
        zapis_vypis(a.vypis, vysledky, zrcadleni, kod)
    celkem = vysledky[-1]["soucet_usd"] if vysledky else 0.0
    nesmazano = [v["scenar"] for v in vysledky if v["smazano"] is False]
    print(f"Hotovo: {len(vysledky)} tahů, {sum(v['stav'] == SELHANI for v in vysledky)} selhání, "
          f"zrcadla {sum(z['stav'] == SELHANI for z in zrcadleni)} selhání"
          f" a {sum(bool(z['varovani']) for z in zrcadleni)} s varováním, "
          f"cena {celkem:.4f} USD, kód {kod}")
    if nesmazano:
        print(f"POZOR: konverzace se nepodařilo smazat: {', '.join(nesmazano)}", file=sys.stderr)
    return kod


def _cookie_beta(a, env) -> str | None:
    """Hodnota cookie chat_beta: z --cookie-beta, nebo s --beta-z-prostredi podepsaná klíčem CHAT_BETA_KLIC
    (ValueError, když klíč chybí)."""
    if not a.beta_z_prostredi:
        return a.cookie_beta
    from hlidac_rag.chat.relace import podepis_beta

    klic_bety = env.get("CHAT_BETA_KLIC", "").strip()
    if not klic_bety:
        raise ValueError("Chybí CHAT_BETA_KLIC v prostředí (--beta-z-prostredi).")
    return podepis_beta(klic_bety.encode())


def main(argv: list[str] | None = None, env=None, http: httpx.AsyncClient | None = None) -> int:
    a = _parser().parse_args(argv)
    env = os.environ if env is None else env
    klic = env.get("CHAT_EVAL_KLIC", "").strip()
    if not klic:
        print("Chybí CHAT_EVAL_KLIC v prostředí.", file=sys.stderr)
        return 2
    try:
        a.cookie_beta = _cookie_beta(a, env)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    return asyncio.run(_hlavni(a, klic, http))


if __name__ == "__main__":
    sys.exit(main())
