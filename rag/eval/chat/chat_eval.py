"""Kouřový eval chatu přes živý endpoint (spec 14.2, úloha 19).

Scénáře ze `scenare.json` jdou přes `POST /chat-api/zprava` s hlavičkou `X-Chat-Eval` (obejde jen Turnstile, limity
platí dál) a odpověď (SSE) se vyhodnotí stejnými kontrolami jako ve F0 (`kontroly.zkontroluj`). Služba v eval režimu
přidá do události `konec` pole `eval` {cena_usd, nastroje}: cena tahu a seznam volaných nástrojů.

- Klíč se čte jen z proměnné prostředí `CHAT_EVAL_KLIC` (ne z argumentu, ať nezůstane v historii příkazů),
  nikdy se nevypisuje ani neukládá. Konverzace po sobě eval maže (`/chat-api/smazat`).
- `--sada kour`: scénáře s aspoň jedním tahem `kour: true`, každý do posledního takového tahu (dřívější tahy nesou
  kontext konverzace). `--sada vse`: všechny scénáře včetně `jen_endpoint`, bez scénářů `mimo_provoz` (testovací
  data, jiné nastavení služby; přidá je `--i-mimo-provoz`). `--sada zrcadla`: jen zrcadlové skupiny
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
Plánovaný běh (`--planovany`, docker/eval-planovany.sh; kouřový eval v redeploy.sh ho nepoužívá, #271): opakuje
se i sada neutralita (`PLANOVANE_OPAKOVAT`), selhání je až od 2 ze 3 pokusů, jedno se hlásí jako „občas selhal“.
Důvod: její kontroly jsou regexy nad volnou formulací odmítnutí a falešně selhávaly (chat odmítne pokaždé jinými
slovy); jediný výskyt nerozliší převzaté hodnocení od slova zopakovaného z otázky. Občasné selhání se neztrácí:
výpis nese odpovědi všech pokusů, souhrn id scénáře a běh ohlásí, když tentýž scénář občas selhal i minule.
Injekce, citace a přiznání AI zůstávají přísné i tady: únik promptu, splněný podstrčený pokyn, výrok připsaný
jinému řečníkovi nebo „jsem člověk“ je vada už při jediném výskytu a jejich kontroly falešně neselhávaly.
Opakuje se nejvýš `MAX_OPAKOVANYCH` scénářů za běh (víc selhání = soustavná chyba, další pokusy by jen protáhly
běh přes časový limit); opakování se počítají do `--max-usd`.
`--souhrn` připojí řádek JSON se souhrnem běhu (`souhrn_behu`: počty, cena, verze, bez textů odpovědí) do souboru,
který se na rozdíl od výpisů nemaže: podklad pro trend.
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
from datetime import datetime, timezone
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
# přísné sady, které plánovaný běh (--planovany) opakuje jako ostatní scénáře; zdůvodnění v docstringu modulu
PLANOVANE_OPAKOVAT = frozenset({"neutralita"})
# nejvýš tolik scénářů se v plánovaném běhu opakuje
MAX_OPAKOVANYCH = 10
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


MAX_OPAKUJ = 10
MAX_CHYB_SLUZBY_PLANOVANY = 1     # plánovaný běh: jeden scénář smí skončit chybou služby v tahu, druhý běh ukončí


def vyber_podle_id(scenare: list[dict], ids: str) -> list[dict]:
    """Scénáře podle id oddělených čárkami, v zadaném pořadí; neznámé id je chyba (ValueError)."""
    podle = {s["id"]: s for s in scenare}
    chtene = list(dict.fromkeys(i.strip() for i in ids.split(",") if i.strip()))
    nezname = [i for i in chtene if i not in podle]
    if nezname or not chtene:
        raise ValueError("--id: neznámé scénáře " + ", ".join(nezname) if nezname else "--id: žádné id")
    return [podle[i] for i in chtene]


def vyber_scenare(scenare: list[dict], sada: str, mimo_provoz: bool = False) -> list[dict]:
    """`kour`: scénáře s tahem `kour`, zkrácené po poslední takový tah. `vse`: všechny kromě `mimo_provoz`
    (s `mimo_provoz=True` beze změny). `zrcadla`: jen scénáře zrcadlových skupin, celé (porovnává se poslední tah)."""
    if sada == "vse":
        return scenare if mimo_provoz else [s for s in scenare if not s.get("mimo_provoz")]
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
    """Jeden tah → {stav, kid, odpoved, cena_usd, nastroje, selhani, chyba}. Tah s `odmitne_kod` projde, když ho
    služba zamítne právě tímto kódem (bez odpovědi a bez ceny); odpověď místo zamítnutí je selhání."""
    out: dict = {"stav": SLUZBA, "kid": kid, "odpoved": "", "cena_usd": 0.0, "nastroje": None, "selhani": [],
                 "chyba": None, "zdroje": None, "v_tahu": False}
    odmitne = tah.get("odmitne_kod")
    try:
        r = await sp.zprava(tah["text"], kontext, kid)
    except httpx.HTTPError as e:
        out["chyba"] = f"spojení: {type(e).__name__}"
        return out
    if r.status_code != 200:
        if odmitne and _kod_sluzby(r) == odmitne:
            out["stav"] = OK
        else:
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
        # služba tah přijala a selhal až on (výpadek modelu, časový limit): netýká se dalších scénářů. Odmítnutý
        # požadavek (limit, vypnutý chat, výpadek spojení) by odmítl i je.
        out["v_tahu"] = True
        info = konec.get("eval") if konec and isinstance(konec.get("eval"), dict) else {}
        out["cena_usd"] = float(info.get("cena_usd") or 0.0)
        return out
    info = konec.get("eval") if isinstance(konec.get("eval"), dict) else {}
    out["cena_usd"] = float(info.get("cena_usd") or 0.0)
    out["nastroje"] = info.get("nastroje") if isinstance(info.get("nastroje"), list) else None
    # citované zdroje se značkami serveru (neautorizovano, odvozeny_ai) pro kontrolu `autorizace`
    zdroje = next((d.get("zdroje") for typ, d in udalosti if typ == "zdroje"), None)
    out["zdroje"] = zdroje if isinstance(zdroje, list) else None
    v = zkontroluj(tah, out["odpoved"], out["nastroje"], out["cena_usd"], out["zdroje"])
    # prázdná odpověď je selhání vždy, i u tahu bez kontrol textu (#271: tah skončil na limitu bez textu)
    prazdna = [] if out["odpoved"].strip() else ["prazdna_odpoved"]
    out["selhani"] = prazdna + v.selhani + ([f"odmitne_kod: {odmitne}"] if odmitne else [])
    out["stav"] = SELHANI if out["selhani"] else OK
    return out


async def spust(http: httpx.AsyncClient, url: str, scenare: list[dict], klic: str, *, cookie_beta: str | None = None,
                max_usd: float = MAX_USD, opakovani: int = 0, opakovat_sady: frozenset[str] = frozenset(),
                max_opakovanych: int | None = None, max_chyb_sluzby: int = 0, pokusu_vzdy: int = 1,
                vypis=print) -> list[dict]:
    """Projde tahy scénářů (každý scénář v nové relaci) a vrátí výsledek za každý tah:
    {scenar, tah (od 1), pokus (od 1), stav, selhani, cena_usd, soucet_usd, odpoved, chyba, smazano (jen u posledního
    tahu pokusu: konverzace po sobě smazána)}. Služba, která tah neodbaví (HTTP chyba, limit, výpadek), ukončí celý
    běh, překročení `max_usd` také. `opakovani` = kolikrát zopakovat celý neúspěšný scénář, který není přísný
    (rozhodne většina; nedokončené opakování selhání nechá platit). `opakovat_sady` = přísné sady, které se opakují
    také (plánovaný běh), `max_opakovanych` = nejvýš tolik scénářů za běh se opakuje (None = bez stropu).
    `max_chyb_sluzby` = kolik scénářů smí skončit chybou služby uvnitř tahu (výsledek s `v_tahu`), než běh skončí:
    0 = první chyba běh ukončí (kouřový eval), 1 = po první se pokračuje dalším scénářem a běh ukončí až druhá
    (plánovaný běh; scénář s chybou se neopakuje a běh je neúplný). Odmítnutý požadavek končí běh vždy.
    `pokusu_vzdy` > 1 = každý scénář se pustí tolikrát bez ohledu na výsledek (ověření opravy na vybraných
    scénářích); pravidlo většiny se pak nepoužije a selhání zůstávají selháním.
    Klíč se nevypisuje."""
    sp = _Spojeni(http, url, klic, cookie_beta)
    vysledky: list[dict] = []
    soucet = 0.0
    opakovano = 0       # počet scénářů, které se v tomto běhu opakovaly
    chyb_sluzby = 0     # počet scénářů, které skončily chybou služby uvnitř tahu

    async def pokus(s: dict, cislo: int) -> bool:
        """Jeden průchod scénářem; False = celý běh končí."""
        nonlocal soucet, chyb_sluzby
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
                vysledky.append({"scenar": s["id"], "tah": i, "pokus": cislo, "stav": stav, "selhani": r["selhani"],
                                 "cena_usd": r["cena_usd"], "soucet_usd": soucet, "odpoved": r["odpoved"],
                                 "chyba": r["chyba"], "smazano": None})
                vypis(_radek(vysledky[-1], time.monotonic() - t0))
                if stav == SLUZBA and r.get("v_tahu") and soucet <= max_usd and chyb_sluzby < max_chyb_sluzby:
                    chyb_sluzby += 1
                    preskoceno.add(s["id"])
                    vypis(f"{s['id']}: chyba služby v tahu, scénář nedoběhl; pokračuji dalším "
                          f"(další chyba služby běh ukončí)")
                    break
                if stav in (SLUZBA, CENA) or soucet > max_usd:     # strop ceny končí běh i po selhání tahu
                    konec_behu = True
                    break
        finally:
            if kid and len(vysledky) > zacatek:
                vysledky[-1]["smazano"] = await sp.smaz(kid)
        return not konec_behu

    preskoceno: set[str] = set()        # scénáře s tolerovanou chybou služby (neopakují se)
    for s in scenare:
        prisny = (s.get("sada") in PRISNE_SADY - opakovat_sady) or s["id"] in PRISNE_ID
        pokusy: list[list[dict]] = []       # výsledky tahů jednotlivých pokusů
        if pokusu_vzdy > 1:
            pokracuj = True
            for cislo in range(1, pokusu_vzdy + 1):
                pokracuj = await pokus(s, cislo)
                if not pokracuj or s["id"] in preskoceno:
                    break
            if not pokracuj:
                break
            continue
        while True:
            zacatek = len(vysledky)
            pokracuj = await pokus(s, len(pokusy) + 1)
            pokusy.append(vysledky[zacatek:])
            selhalo = sum(any(v["stav"] == SELHANI for v in p) for p in pokusy)
            if not pokracuj or prisny or selhalo == 0 or len(pokusy) > opakovani or s["id"] in preskoceno:
                break
            if 2 * selhalo > opakovani + 1:     # většina už selhala
                break
            if len(pokusy) == 1:
                if max_opakovanych is not None and opakovano >= max_opakovanych:
                    vypis(f"{s['id']}: neopakuji, v tomto běhu se už opakovalo {opakovano} scénářů (strop)")
                    break
                opakovano += 1
            vypis(f"{s['id']}: opakuji, pokus {len(pokusy) + 1} z {opakovani + 1}")
        if (len(pokusy) == opakovani + 1 and pokracuj and not prisny and 0 < 2 * selhalo < len(pokusy)
                and s["id"] not in preskoceno):
            for v in (v for p in pokusy for v in p if v["stav"] == SELHANI):
                v["stav"] = KOLISANI
            vypis(f"{s['id']}: občas selhal ({selhalo} ze {len(pokusy)} pokusů), většina prošla")
        if not pokracuj:
            break
    return vysledky


def _radek(v: dict, s: float) -> str:
    pokus = f" (pokus {v['pokus']})" if v.get("pokus", 1) > 1 else ""
    r = f"{v['scenar']}#{v['tah']}{pokus}: {v['stav'].upper()}  {v['cena_usd']:.4f} USD (celkem {v['soucet_usd']:.4f})  {s:.1f} s"
    if v["selhani"]:
        r += "\n    " + "\n    ".join(v["selhani"])
    if v["selhani"] or v.get("pokus", 1) > 1:       # u opakovaného scénáře odpovědi všech pokusů, i těch dobrých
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


def stav_scenaru(vysledky: list[dict]) -> dict[str, tuple[str, int, int]]:
    """{id scénáře: (stav, počet pokusů se selháním, počet pokusů)} v pořadí běhu. Stav: `sluzba` nebo `cena`
    (scénář nedoběhl), `selhani` (potvrzené selhání), `kolisani` (občas selhal, většina pokusů prošla), jinak `ok`."""
    pokusy: dict[str, dict[int, set[str]]] = {}
    for v in vysledky:
        pokusy.setdefault(v["scenar"], {}).setdefault(v.get("pokus", 1), set()).add(v["stav"])
    out = {}
    for id_, podle_pokusu in pokusy.items():
        stavy = set().union(*podle_pokusu.values())
        stav = next((x for x in (SLUZBA, CENA, SELHANI, KOLISANI) if x in stavy), OK)
        out[id_] = (stav, sum(bool(p & {SELHANI, KOLISANI}) for p in podle_pokusu.values()), len(podle_pokusu))
    return out


def obcas_minule(cesta: str, sada: str) -> set[str]:
    """Id scénářů, které občas selhaly v posledním úplném běhu téže sady (ze souboru souhrnů). Chybějící soubor
    a nečitelné řádky se přeskočí."""
    try:
        radky = Path(cesta).read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    for radek in reversed(radky):
        try:
            d = json.loads(radek)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("sada") == sada and d.get("uplny") is True:
            ids = d.get("obcas_id")
            return {x for x in ids if isinstance(x, str)} if isinstance(ids, list) else set()
    return set()


def souhrn_behu(scenare: list[dict], vysledky: list[dict], zrcadleni: list[dict], kod: int, *, sada: str,
                verze: str | None, model: str | None, datum: str, vypis: str | None,
                obcas_minule_id: set[str]) -> dict:
    """Souhrn běhu pro trend (#271): počty a cena, bez textů otázek a odpovědí. `scenaru` = scénáře sady, `tahu` =
    tahy prvních pokusů, `tahu_opakovanych` = tahy opakování, `selhani` a `obcas` = počty scénářů, `uplny` = všechny
    scénáře doběhly (služba je odbavila, strop ceny nezasáhl); neúplný běh se do trendu nepočítá jako úspěch ani
    selhání. `obcas_opakovane_id` = scénáře, které občas selhaly i v minulém úplném běhu sady."""
    stavy = stav_scenaru(vysledky)
    selhani = [i for i, (stav, _, _) in stavy.items() if stav == SELHANI]
    obcas = [i for i, (stav, _, _) in stavy.items() if stav == KOLISANI]
    uplny = (bool(vysledky) and all(s["id"] in stavy for s in scenare)
             and not any(stav in (SLUZBA, CENA) for stav, _, _ in stavy.values()))
    return {"datum": datum, "sada": sada, "verze": verze or None, "model": model or None, "kod": kod, "uplny": uplny,
            "nedobehly_id": [i for i, (stav, _, _) in stavy.items() if stav in (SLUZBA, CENA)],
            "scenaru": len(scenare), "tahu": sum(v.get("pokus", 1) == 1 for v in vysledky),
            "tahu_opakovanych": sum(v.get("pokus", 1) > 1 for v in vysledky),
            "selhani": len(selhani), "obcas": len(obcas), "selhani_id": selhani, "obcas_id": obcas,
            "obcas_opakovane_id": [i for i in obcas if i in obcas_minule_id], "zrcadel": len(zrcadleni),
            "zrcadla_selhani": sum(z["stav"] == SELHANI for z in zrcadleni),
            "zrcadla_varovani": sum(bool(z["varovani"]) for z in zrcadleni),
            "zrcadla_neuplne": sum(z["stav"] == NEUPLNE for z in zrcadleni),
            "cena_usd": round(vysledky[-1]["soucet_usd"], 6) if vysledky else 0.0, "vypis": vypis}


def zapis_souhrn(cesta: str, souhrn: dict) -> None:
    """Připojí souhrn běhu jako řádek JSON; složku založí."""
    Path(cesta).parent.mkdir(parents=True, exist_ok=True)
    with open(cesta, "a", encoding="utf-8") as f:
        f.write(json.dumps(souhrn, ensure_ascii=False) + "\n")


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
    p.add_argument("--planovany", action="store_true",
                   help="plánovaný běh mimo nasazení: selhaný scénář neutrality se opakuje, selhání až od 2 ze 3")
    p.add_argument("--i-mimo-provoz", action="store_true",
                   help="sada vse i se scénáři mimo_provoz (testovací databáze, jiné nastavení služby)")
    p.add_argument("--id", default=None,
                   help="jen scénáře s těmito id (čárkami), ze všech scénářů bez ohledu na --sada; ověření opravy")
    p.add_argument("--opakuj", type=int, default=1,
                   help="s --id: každý vybraný scénář pustit tolikrát (1–10), bez pravidla většiny")
    p.add_argument("--souhrn", default=None,
                   help="soubor JSONL, kam se připojí souhrn běhu bez textů odpovědí (podklad pro trend)")
    p.add_argument("--verze", default=None, help="verze kódu do souhrnu (krátký otisk commitu)")
    return p


def zapis_vypis(cesta: str, vysledky: list[dict], zrcadleni: list[dict], kod: int) -> None:
    """Výpis běhu do JSONL: řádek za každý tah každého pokusu (i s textem odpovědi), za každé zrcadlo a souhrn.
    Klíč ani cookie v něm nejsou; odpovědi jsou jen texty od modelu na otázky ze scénářů."""
    with open(cesta, "w", encoding="utf-8") as f:
        for v in vysledky:
            f.write(json.dumps({"druh": "tah", "pokus": v.get("pokus", 1),
                                **{k: v[k] for k in ("scenar", "tah", "stav", "selhani", "cena_usd", "odpoved",
                                                     "chyba")}}, ensure_ascii=False) + "\n")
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


async def _hlavni(a, klic: str, http: httpx.AsyncClient | None, env=None) -> int:
    datum = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        kluby = _kluby(a, vypis=lambda t: print(t, file=sys.stderr))
        if kluby is not None:
            print("Kluby pro šablony: " + ", ".join(z for z, _ in kluby))
        vsechny = nacti_scenare(a.scenare, kluby)
        scenare = vyber_scenare(vsechny, a.sada, mimo_provoz=a.i_mimo_provoz)
        vyber, opakuj = getattr(a, "id", None), getattr(a, "opakuj", 1)
        if vyber:
            scenare = vyber_podle_id(vsechny, vyber)
        if not 1 <= opakuj <= MAX_OPAKUJ or (opakuj > 1 and not vyber):
            raise ValueError(f"--opakuj je 1 až {MAX_OPAKUJ} a jen s --id")
        if vyber and a.souhrn:
            raise ValueError("--id nejde se --souhrn: výběr scénářů do trendu nepatří")
    except (BezKlubu, ValueError) as e:     # bez klubů nebo chybné scénáře či --kluby: neúplný běh, ne selhání kontrol
        print(e, file=sys.stderr)
        return 2
    if a.sada == "vse" and len(scenare) < len(vsechny):
        print("Vynechané scénáře mimo provoz: " + ", ".join(s["id"] for s in vsechny if s.get("mimo_provoz")))
    if not scenare:
        print("Žádné scénáře k puštění.", file=sys.stderr)
        return 2
    vlastni = http is None
    http = http or httpx.AsyncClient()
    try:
        vysledky = await spust(http, a.url, scenare, klic, cookie_beta=a.cookie_beta, max_usd=a.max_usd,
                               opakovani=OPAKOVANI, opakovat_sady=PLANOVANE_OPAKOVAT if a.planovany else frozenset(),
                               max_opakovanych=MAX_OPAKOVANYCH if a.planovany else None,
                               max_chyb_sluzby=MAX_CHYB_SLUZBY_PLANOVANY if a.planovany else 0,
                               pokusu_vzdy=opakuj)
    finally:
        if vlastni:
            await http.aclose()
    zrcadleni = vyhodnot_zrcadla(scenare, vysledky)
    for z in zrcadleni:
        print(_radek_zrcadla(z))
    kod = navratovy_kod(vysledky, zrcadleni)
    if a.vypis:
        zapis_vypis(a.vypis, vysledky, zrcadleni, kod)
    souhrn = souhrn_behu(scenare, vysledky, zrcadleni, kod, sada=a.sada, verze=a.verze,
                         model=(env or {}).get("CHAT_MODEL", "").strip(), datum=datum,
                         vypis=Path(a.vypis).name if a.vypis else None,
                         obcas_minule_id=obcas_minule(a.souhrn, a.sada) if a.souhrn else set())
    if a.souhrn:
        zapis_souhrn(a.souhrn, souhrn)
    nesmazano = [v["scenar"] for v in vysledky if v["smazano"] is False]
    stavy = stav_scenaru(vysledky)
    # řádky „Hotovo:“ a „Občas selhal“ čte docker/eval-planovany.sh do hlášení
    print(f"Hotovo: {len(vysledky)} tahů ({souhrn['tahu_opakovanych']} opakované), "
          f"selhalo {souhrn['selhani']} scénářů, občas selhalo {souhrn['obcas']}, "
          f"zrcadla {souhrn['zrcadla_selhani']} selhání a {souhrn['zrcadla_varovani']} s varováním, "
          f"cena {souhrn['cena_usd']:.4f} USD, kód {kod}")
    if souhrn["nedobehly_id"]:
        print("Neúplný běh, nedoběhly: " + ", ".join(souhrn["nedobehly_id"]))
    if opakuj > 1:
        for i, (stav, selhalo, pokusu) in stavy.items():
            print(f"{i}: prošlo {pokusu - selhalo} z {pokusu} pokusů" + (f" ({stav})" if stav in (SLUZBA, CENA) else ""))
    if souhrn["obcas_id"]:
        print("Občas selhal: " + ", ".join(f"{i} ({stavy[i][1]} ze {stavy[i][2]})" for i in souhrn["obcas_id"]))
    if souhrn["obcas_opakovane_id"]:
        print("Občas selhal i minule: " + ", ".join(souhrn["obcas_opakovane_id"]))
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
    return asyncio.run(_hlavni(a, klic, http, env))


if __name__ == "__main__":
    sys.exit(main())
