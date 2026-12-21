"""Agentní smyčka jednoho tahu (spec 8.2, 11.1): volání modelu, nástroje, stropy kol, ceny a výsledků.

`tah` je asynchronní generátor událostí pro službu: `stav` (co se děje), `text` (kousek odpovědi),
`volani_llm` (usage a cena jednoho volání), `volani_nastroje`, a vždy jako poslední `konec`
{text, stav, duvod, cena_usd, kol, model}. Výjimka z modelu ani z nástroje do volajícího nepropadne: skončí
stavem `chyba` a cenou volání, která proběhla.

Důvod (`duvod`, jinak None) říká widgetu, proč tah skončil: u `strop` `delka` (text je useknutý), `kola`, `cena`,
`data` nebo `cas` (hledání skončilo dřív, odpověď je celá) a `prazdna` (model nenapsal žádný text, typicky
`max_tokens` spotřebované přemýšlením); u `chyba` `pretizeno`. Důvod `preruseno` zná služba.

Když běžné volání (nástroje ještě povolené) skončí na `max_tokens` a tah nemá žádný text, proběhne jedno
záchranné závěrečné volání bez nástrojů a bez přemýšlení (`_zachrana`): useknutá odpověď se zahodí a zpět se
neposílá (API odmítá zprávu asistenta končící blokem přemýšlení, prefill také), stejné zprávy dostanou pokyn
k závěru. Jen když to model umí, vejde se do `strop_tahu` a do zbývajícího času tahu; důvod `premysleni`.
Useknutý text, který čtenář už vidí, se nezachraňuje (druhá odpověď by ho zdvojila), zůstává `delka`.

Závěrečná odpověď bez nástrojů (`posledni`) jde bez přemýšlení, kde to model umí (`llm.umi_bez_premysleni`,
vypínač `Nastaveni.zaver_bez_premysleni`): `max_tokens` platí pro přemýšlení i text dohromady a na produkci
přemýšlení spotřebovalo celý limit (#271). Takové volání nečte zprávy z cache, odhady ceny s tím počítají.

Stavy: `ok`; `strop` (strop kol, ceny tahu nebo rozpočtu výsledků, poslední odpověď bez nástrojů, nebo
odpověď useknutá na `max_tokens`); `odmitnuto` (stop_reason `refusal`); `chyba` (`Pretizeno` i jiná chyba);
`preruseno` (`prerusit` nastavený, tah skončí po rozběhnutém kole). `pause_turn` (jen serverové nástroje,
které tah nemá) je `chyba`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

from .cenik import CENY, Cena, cena_usd
from .config import Nastaveni
from .historie import ZNAKU_NA_TOKEN, odhad_tokenu
from .llm import LLM, CasVyprsel, Odpoved, Pretizeno, Usage, umi_bez_premysleni
from .nastroje import SCHEMATA, Polozka, Vysledek
from .prompt import SYSTEM
from .registr import Registr, Zdroj

log = logging.getLogger("hlidac_rag.chat.smycka")

SOUBEH_NASTROJU = 2            # spec 8.2: pevně nejvýš 2 souběžná volání nástrojů v kole
# Druhá věta (#271): závěrečná odpověď má jen max_tokens a zbytek času tahu, dlouhý výčet by skončil useknutý.
POKYN_STROP = ("Další nástroje už nevolej. Odpověz z toho, co máš, a řekni, co jsi nestihl prohledat. "
               "Piš rovnou odpověď a stručně: nejdůležitější napřed, dlouhé výčty zkrať a řekni, co jsi vynechal.")
ROZPOCET_VYCERPAN = ("Rozpočet výsledků nástrojů pro tuto odpověď je vyčerpaný, výsledek se nevrátil. "
                     "Odpověz z toho, co už máš.")
ZKRACENO_ROZPOCTEM = "\n[zkráceno: rozpočet výsledků nástrojů pro tuto odpověď je vyčerpaný]"
MIN_ZBYTEK_TOKENU = 50         # menší zbytek rozpočtu už nemá smysl plnit useknutým výsledkem
# Záchranné závěrečné volání: na text nechá jen tolik tokenů, kolik se stihne do konce tahu. Rychlost je opatrný
# odhad (na produkci 8 000 tokenů za 31–34 s, tedy asi 250 za sekundu); pod MIN_TOKENU_ZACHRANY nemá smysl volat.
ZACHRANA_REZERVA_S = 5.0
# Limit přemýšlení (Nastaveni.limit_premysleni_s) se zkrátí, když do konce tahu zbývá málo: po zrušeném volání má
# zbýt aspoň tolik sekund na záchranné závěrečné volání. Pod MIN_LIMIT_PREMYSLENI_S se ale neruší nikdy.
CAS_NA_ZACHRANU_S = 15.0
MIN_LIMIT_PREMYSLENI_S = 5.0


# stop_reason, po kterém je odpověď useknutá (limit výstupu nebo kontextového okna)
USEKNUTO = frozenset({"max_tokens", "model_context_window_exceeded"})


class _PrilisPremysli(Exception):
    """Volání do limitu nevydalo žádný text ani nedoběhlo; smyčka ho zrušila."""
ZACHRANA_TOKENU_ZA_S = 150
MIN_TOKENU_ZACHRANY = 1500
NASTROJ_SELHAL = "Nástroj {nazev} selhal na chybě serveru. Zkuste jiný dotaz nebo jiný nástroj."

_POPIS = {
    "get_tisk": "detail tisku", "seznam_tisku": "seznam tisků", "tisky_menici_zakon": "tisky měnící zákon",
    "tisk_podle_sbirky": "tisk podle Sbírky", "pn_k_tisku": "pozměňovací návrhy", "get_pn": "pozměňovací návrh",
    "osnova_textu": "osnova textu", "get_cel": "text návrhu", "hledej_v_textech": "hledání v textech",
    "rozprava": "rozprava", "projevy_k_tisku": "projevy k tisku", "projevy_recnika": "projevy řečníka",
    "get_projev": "projev", "hledej_v_projevech": "hledání v projevech", "najdi_osobu": "osoba",
    "hlasovani_k_tisku": "hlasování k tisku", "get_hlasovani": "hlasování", "upozorneni": "upozornění",
    "pripravovane": "připravované zákony", "nacti_zdroj": "zdroj konverzace",
}


@dataclass
class Udalost:
    typ: str
    data: dict


def _ocen(model: str, vstup: int, vystup: int, cteni: int, zapis: int, cenik: dict[str, Cena] | None) -> float:
    """Cena podle ceníku. Model mimo ceník je chyba konfigurace: zaloguje se a ocení nejdražší cenou
    z ceníku, ať se rozpočet nikdy nepodhodnotí."""
    try:
        return cena_usd(model, vstup, vystup, cteni, zapis, cenik)
    except KeyError:
        log.error("model %s není v ceníku, cena podle nejdražšího modelu", model)
        ceny = cenik if cenik is not None else CENY
        return max(cena_usd(m, vstup, vystup, cteni, zapis, ceny) for m in ceny)


def _cena(odp: Odpoved, cenik: dict[str, Cena] | None) -> float:
    """Cena volání podle modelu, který odpověděl."""
    u = odp.usage
    return _ocen(odp.model, u.vstup, u.vystup, u.cache_cteni, u.cache_zapis, cenik)


def _odhad_volani(usage: Usage, novych_tokenu: int, model: str, n: Nastaveni,
                  cenik: dict[str, Cena] | None) -> float:
    """Odhad dalšího volání: celý vstup posledního volání jako čtení cache, jeho výstup a nové výsledky nástrojů
    (s pokynem) jako zápis do cache a plných max_tokenu_odpovedi výstupu."""
    cteni = usage.vstup + usage.cache_cteni + usage.cache_zapis
    zapis = usage.vystup + novych_tokenu
    return _ocen(model, 0, n.max_tokenu_odpovedi, cteni, zapis, cenik)


def _odhad_zaveru_bez_cache(usage: Usage, novych_tokenu: int, model: str, n: Nastaveni,
                            cenik: dict[str, Cena] | None) -> float:
    """Horní odhad závěrečné odpovědi bez přemýšlení, která přijde až po dalším kole s nástroji: nečte nic
    z cache, takže celý dosavadní vstup, výstup posledního volání, nové výsledky a plný výstup dalšího kola
    platí nejdražší sazbou vstupu (zápis do cache), k tomu plných max_tokenu_odpovedi výstupu. Výsledky
    dalšího kola do odhadu nepatří, ty omezí `_tokenu_za_zbytek`."""
    vstup = (usage.vstup + usage.cache_cteni + usage.cache_zapis + usage.vystup + novych_tokenu
             + n.max_tokenu_odpovedi)
    return _ocen(model, 0, n.max_tokenu_odpovedi, 0, vstup, cenik)


def _int(s: str) -> int | None:
    return int(s) if s.isdigit() else None


def preloz_zdroj(z: Zdroj) -> tuple[str, dict] | None:
    """Kanonický klíč zdroje (spec 9.1) → volání nástroje, které zdroj znovu načte; neznámý tvar = None.

    Celek textu se načítá přes poradi z meta, je-li (klíč s označením není jednoznačný, např. „bod 1“ ve dvou
    článcích); jinak podle označení z klíče."""
    druh, _, zbytek = z.klic.partition(":")
    if druh == "tisk" and _int(zbytek) is not None:
        return "get_tisk", {"ct": int(zbytek)}
    if druh == "pn" and _int(zbytek) is not None:
        return "get_pn", {"cislo": int(zbytek)}
    if druh == "cel":
        dok, _, zbytek = zbytek.partition(":")
        if dok == "tisk":
            ct, verze, oznaceni = (zbytek.split(":", 2) + ["", ""])[:3]
            if _int(ct) is None:
                return None
            args: dict = {"ct": int(ct)}
            if verze in ("puvodni", "schvalene"):
                args["verze"] = verze
        elif dok == "pn":
            pn, _, oznaceni = zbytek.partition(":")
            if _int(pn) is None:
                return None
            args = {"pn": int(pn)}
        else:
            return None
        poradi = z.meta.get("poradi")
        if isinstance(poradi, int):
            args["poradi"] = poradi
        elif oznaceni.startswith("poradi ") and _int(oznaceni[7:]) is not None:
            args["poradi"] = int(oznaceni[7:])
        elif oznaceni:
            args["oznaceni"] = oznaceni
        else:
            return None
        return "get_cel", args
    if druh == "projev" and zbytek:
        return "get_projev", {"klic": zbytek}
    if druh == "hlas" and _int(zbytek) is not None:
        return "get_hlasovani", {"id_hlasovani": int(zbytek)}
    if druh == "zakon" and zbytek:
        return "tisky_menici_zakon", {"sb": zbytek}
    if druh == "rozbor":
        typ, _, cislo = zbytek.partition(":")
        if _int(cislo) is None:
            return None
        if typ == "tisk":
            return "get_tisk", {"ct": int(cislo), "vcetne": ["rozbor"]}
        if typ == "pn":
            return "get_pn", {"cislo": int(cislo)}
        return None
    if druh == "upoz":
        casti = zbytek.split(":")
        ct = _int(casti[1]) if len(casti) > 1 else None
        return "upozorneni", ({"ct": ct} if ct else {})
    if druh == "prip" and zbytek:
        return "pripravovane", {"pid": zbytek}
    return None


async def _proved(blok: dict, spust_nastroj: Callable[[str, dict], Awaitable[Vysledek]], registr: Registr,
                  sem: asyncio.Semaphore) -> tuple[str | None, dict | None, Vysledek, int]:
    """(skutečný nástroj, jeho argumenty, výsledek, ms) pro jeden blok tool_use; nikdy nevyhodí výjimku."""
    nazev, vstup = blok.get("name", ""), blok.get("input") or {}
    if nazev == "nacti_zdroj":
        n = vstup.get("n")
        z = registr.podle_n(n) if isinstance(n, int) else None
        preklad = preloz_zdroj(z) if z is not None else None
        if preklad is None:
            return None, None, Vysledek(f"Zdroj [{n}] v seznamu zdrojů konverzace není.", [], True), 0
        nazev, vstup = preklad
    async with sem:
        zacatek = time.monotonic()
        try:
            v = await spust_nastroj(nazev, vstup)
        except Exception:
            log.exception("nástroj %s selhal", nazev)
            v = Vysledek(NASTROJ_SELHAL.format(nazev=nazev), [], True)
        return nazev, vstup, v, int((time.monotonic() - zacatek) * 1000)


_CISLA = "Čísla zdrojů pro citaci: "


def _cisla(registr: Registr, polozky: list[Polozka]) -> tuple[str, list[int]]:
    """Položky do registru; řádek s čísly [N], ať je model může citovat."""
    cisla = [registr.pridej(p) for p in polozky]
    if not cisla:
        return "", []
    return _CISLA + ", ".join(f"[{c}] {p.klic}" for c, p in zip(cisla, polozky)) + "\n", cisla


def _v_hlavicce(klic: str, text: str) -> bool:
    """Klíč má v ponechaném textu celý řádek hlavičky adaptéru `- klíč | titulek` (ne jen podřetězec:
    `tisk:1` nesmí projít kvůli `tisk:10`)."""
    return re.search(rf"(?m)^- {re.escape(klic)}(?: \||$)", text) is not None


def _tokenu_za_zbytek(usage: Usage, cena: float, bloku: int, model: str, n: Nastaveni,
                      cenik: dict[str, Cena] | None, zaver_bez_cache: bool = False) -> int:
    """Kolik tokenů výsledků nástrojů se ještě vejde do strop_tahu: strop − cena dosud − výstup posledního
    volání (max_tokenu_odpovedi) − čtení prefixu z cache − zápis výstupu tohoto volání, pokynu a rezervy na
    hlášku o vyčerpaném rozpočtu u každého bloku; zbytek děleno cenou zápisu do cache.
    `zaver_bez_cache` = závěrečná odpověď půjde bez přemýšlení a prefix z cache nepřečte: i prefix se počítá
    sazbou zápisu do cache (nejdražší sazba vstupu)."""
    prefix = usage.vstup + usage.cache_cteni + usage.cache_zapis
    pevne = usage.vystup + odhad_tokenu(POKYN_STROP) + bloku * odhad_tokenu(ROZPOCET_VYCERPAN)
    if zaver_bez_cache:
        prefix, pevne = 0, prefix + pevne
    zbytek = n.strop_tahu - cena

    def vejde(tokenu: int) -> bool:
        return _ocen(model, 0, n.max_tokenu_odpovedi, prefix, pevne + tokenu, cenik) <= zbytek

    # Sazby rostou s délkou promptu (cenik.DLOUHY_PROMPT), cena proto není lineární: největší počet tokenů,
    # který se vejde, se hledá půlením (cena s počtem tokenů neklesá).
    if not vejde(0):
        return 0
    lo, hi = 0, 10_000_000
    if vejde(hi):
        return hi
    while lo < hi - 1:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if vejde(mid) else (lo, mid)
    return lo


def _do_rozpoctu(registr: Registr, v: Vysledek, zbyva: int) -> tuple[str, list[int], bool]:
    """(obsah pro model, čísla zdrojů, oříznuto) do zbývajícího rozpočtu výsledků v tokenech.

    Celý výsledek: do registru všechny položky. Oříznutý: jen položky, jejichž klíč zůstal v ponechaném textu
    (hlavička adaptéru je na začátku), ať model necituje nic, co nedostal. Řádek s čísly má rezervu
    s pětimístnými čísly, takže se vždy vejde. Když se nevejde ani kus, vrátí ROZPOCET_VYCERPAN."""
    rezerva = (len(_CISLA) + sum(len(f"[99999] {p.klic}, ") for p in v.polozky) + 1) if v.polozky else 0
    if math.ceil((len(v.text) + rezerva) / ZNAKU_NA_TOKEN) <= zbyva:
        hlavicka, cisla = _cisla(registr, v.polozky)
        return hlavicka + v.text, cisla, False
    k = math.floor(zbyva * ZNAKU_NA_TOKEN) - rezerva - len(ZKRACENO_ROZPOCTEM)
    if k < MIN_ZBYTEK_TOKENU * ZNAKU_NA_TOKEN:
        return ROZPOCET_VYCERPAN, [], False
    ponechano = v.text[:k]
    hlavicka, cisla = _cisla(registr, [p for p in v.polozky if _v_hlavicce(p.klic, ponechano)])
    return hlavicka + ponechano + ZKRACENO_ROZPOCTEM, cisla, True


def _s_pokynem(zprava: dict) -> dict:
    """Kopie uživatelské zprávy s pokynem k závěrečné odpovědi jako posledním blokem."""
    obsah = zprava["content"]
    bloky = [{"type": "text", "text": obsah}] if isinstance(obsah, str) else list(obsah)
    return {**zprava, "content": [*bloky, {"type": "text", "text": POKYN_STROP}]}


def _zachrana(usage: Usage, cena: float, model: str, n: Nastaveni, cenik: dict[str, Cena] | None,
              zbyva_s: Callable[[], float] | None) -> int | None:
    """max_tokens záchranného závěrečného volání, nebo None, když se nevejde do stropu ceny nebo času tahu.
    Volání jde bez přemýšlení a bez cache zpráv: celý vstup se počítá sazbou zápisu do cache (horní mez)."""
    tokenu = n.max_tokenu_odpovedi
    if zbyva_s is not None:
        tokenu = min(tokenu, int((zbyva_s() - ZACHRANA_REZERVA_S) * ZACHRANA_TOKENU_ZA_S))
    if tokenu < min(MIN_TOKENU_ZACHRANY, n.max_tokenu_odpovedi):
        return None
    vstup = usage.vstup + usage.cache_cteni + usage.cache_zapis + odhad_tokenu(POKYN_STROP)
    if cena + _ocen(model, 0, tokenu, 0, vstup, cenik) > n.strop_tahu:
        return None
    return tokenu


async def _volani(llm: LLM, n: Nastaveni, model: str, zpravy: list[dict], tool_choice: dict | None,
                  oddelit: bool, bez_premysleni: bool = False, max_tokens: int | None = None,
                  limit_bez_textu: float | None = None) -> AsyncIterator[tuple[str, object]]:
    """Jedno volání modelu: ("text", kousek) průběžně, nakonec ("odpoved", Odpoved). Text z `na_text`
    jde přes frontu, ať ho generátor může vydávat během streamu. `oddelit` = před prvním kouskem odstavec.
    `bez_premysleni` = volání s `premysleni=False` (jen závěrečná odpověď, viz docstring modulu)."""
    fronta: asyncio.Queue[str] = asyncio.Queue()
    prvni = True

    async def na_text(t: str) -> None:
        nonlocal prvni
        if not t:
            return
        if prvni and oddelit:
            fronta.put_nowait("\n\n")
        prvni = False
        fronta.put_nowait(t)

    uloha = asyncio.ensure_future(llm.volej(model=model, effort=n.effort, system=SYSTEM, tools=SCHEMATA,
                                            messages=zpravy, max_tokens=max_tokens or n.max_tokenu_odpovedi,
                                            na_text=na_text,
                                            tool_choice=tool_choice,
                                            **({"premysleni": False} if bez_premysleni else {})))
    konec_limitu = None if limit_bez_textu is None else time.monotonic() + limit_bez_textu
    try:
        while not uloha.done() or not fronta.empty():
            if not fronta.empty():
                yield "text", fronta.get_nowait()
                continue
            cteni = asyncio.ensure_future(fronta.get())
            # limit platí jen do prvního kousku textu: volání, které už píše, se neruší
            cekat = max(0.0, konec_limitu - time.monotonic()) if konec_limitu is not None and prvni else None
            await asyncio.wait({uloha, cteni}, timeout=cekat, return_when=asyncio.FIRST_COMPLETED)
            if cteni.done():
                yield "text", cteni.result()
            else:
                cteni.cancel()
                if cekat is not None and prvni and not uloha.done() and time.monotonic() >= konec_limitu:
                    raise _PrilisPremysli()
        yield "odpoved", uloha.result()
    finally:
        if not uloha.done():
            uloha.cancel()
            # počkat, až zrušení doběhne (spojení s API se zavře dřív, než začne další volání); nejvýš sekundu
            await asyncio.wait({uloha}, timeout=1.0)


async def tah(llm: LLM, spust_nastroj: Callable[[str, dict], Awaitable[Vysledek]], messages: list[dict],
              registr: Registr, n: Nastaveni, model: str, prerusit: asyncio.Event,
              cenik: dict[str, Cena] | None = None,
              dochazi_cas: asyncio.Event | None = None,
              zbyva_s: Callable[[], float] | None = None) -> AsyncIterator[Udalost]:
    """Jeden tah konverzace nad `messages` (z historie.sestav); seznam volajícího se nemění.
    Nastavený `dochazi_cas` = po rozběhnutém kole už jen závěrečná odpověď bez nástrojů.
    `zbyva_s()` = kolik sekund zbývá do tvrdého limitu tahu (pro záchranné závěrečné volání); None = neomezeno."""
    zpravy = list(messages)
    cena, kol, zbyva_vysledku = 0.0, 0, n.rozpocet_vysledku_tokenu
    text: list[str] = []
    posledni_model, stav, posledni = model, "ok", False
    duvod: str | None = None
    # Závěrečná odpověď bez přemýšlení (a tedy bez čtení zpráv z cache), kde to model a effort dovolí.
    # `zaver_bez` se po každém kole přepočítá: když by se dražší závěr bez cache nevešel do strop_tahu,
    # jde závěr s přemýšlením a z cache jako dřív (strop tahu má přednost před neprázdnou odpovědí).
    umi_bez = n.zaver_bez_premysleni and umi_bez_premysleni(model, n.effort)
    zaver_bez = False
    max_zaveru: int | None = None      # max_tokens záchranného závěrečného volání (jinak max_tokenu_odpovedi)
    # odhad vstupu příštího volání v tokenech (pro cenu volání, které nedoběhne a usage nevrátí)
    vstup_pristi = odhad_tokenu(SYSTEM + json.dumps(SCHEMATA, ensure_ascii=False)
                                + json.dumps(zpravy, ensure_ascii=False, default=str))

    def limit_premysleni() -> float | None:
        """Kolik sekund smí běžné volání mlčet, než ho smyčka zruší; None = neruší se (závěrečné volání, model
        bez závěru bez přemýšlení, vypnuto)."""
        if posledni or not umi_bez or n.limit_premysleni_s <= 0:
            return None
        limit = n.limit_premysleni_s
        if zbyva_s is not None:
            limit = min(limit, zbyva_s() - CAS_NA_ZACHRANU_S)
        # ke konci tahu už by na záchranu čas nezbyl: volání se nechá doběhnout (hlídá ho časový limit volání)
        return limit if limit >= min(MIN_LIMIT_PREMYSLENI_S, n.limit_premysleni_s) else None

    def konec() -> Udalost:
        return Udalost("konec", {"text": "".join(text), "stav": stav, "duvod": duvod, "cena_usd": cena, "kol": kol,
                                 "model": posledni_model})

    if prerusit.is_set():
        stav = "preruseno"
        yield konec()
        return
    yield Udalost("stav", {"text": "Přemýšlím…"})
    sem = asyncio.Semaphore(SOUBEH_NASTROJU)
    while True:
        odp: Odpoved | None = None
        volani = _volani(llm, n, model, zpravy, {"type": "none"} if posledni else None, bool(text),
                         posledni and zaver_bez, max_zaveru if posledni else None, limit_premysleni())
        nedobehlo: str | None = None       # zruseno (limit přemýšlení) | timeout (časový limit volání)
        psal = False                       # toto volání už vydalo text (čtenář ho vidí ve streamu)
        try:
            async for druh, hodnota in volani:
                if druh == "text":
                    psal = psal or bool(hodnota.strip())
                    text.append(hodnota)
                    yield Udalost("text", {"text": hodnota})
                else:
                    odp = hodnota
        except _PrilisPremysli:
            nedobehlo = "zruseno"
        except CasVyprsel as e:
            # tichý stream přes limit čtení: model přemýšlel (nebo spojení viselo), přetížení to není
            log.warning("volání modelu nedoběhlo v časovém limitu: %s", e)
            nedobehlo = "timeout" if not getattr(e, "pred_streamem", False) else "neodeslano"
        except Pretizeno as e:
            log.warning("model přetížený: %s", e)
            stav, duvod = "chyba", "pretizeno"
            break
        except Exception:
            log.exception("volání modelu selhalo")
            stav, duvod = "chyba", None
            break
        finally:
            await volani.aclose()     # zavřený tah (odpojený klient) zruší i rozběhnuté volání modelu
        if nedobehlo:
            # Nedoběhlé volání mohlo být účtováno a usage nevrátilo: do ceny tahu jde horní odhad (celý vstup
            # sazbou zápisu do cache, plný výstup). U zrušeného volání ho služba zapíše podle události
            # `volani_zruseno`, u časového limitu ho zapsala sama (app._LLMVTahu).
            odhad = 0.0 if nedobehlo == "neodeslano" else _ocen(model, 0, n.max_tokenu_odpovedi, 0, vstup_pristi,
                                                                 cenik)
            cena += odhad
            if nedobehlo == "zruseno":
                log.warning("volání zrušeno: do %.0f s žádný text (limit přemýšlení), závěrečné %s",
                            n.limit_premysleni_s, posledni)
                yield Udalost("volani_zruseno", {"model": model, "cena_usd": odhad, "kolo": kol + 1})
            # Záchrana jen když toto volání nic nenapsalo: text z dřívějších kol (úvodní věta před nástrojem)
            # nevadí, závěr na něj naváže; rozepsanou odpověď by druhé volání zdvojilo.
            if not posledni and umi_bez and not psal:
                max_zaveru = _zachrana(Usage(vstup_pristi, 0, 0, 0), cena, model, n, cenik, zbyva_s)
                if max_zaveru is not None:
                    zpravy = [*zpravy[:-1], _s_pokynem(zpravy[-1])]
                    posledni, zaver_bez, duvod = True, True, "premysleni"
                    yield Udalost("stav", {"text": "Píšu odpověď z toho, co mám…"})
                    continue
            stav, duvod = "chyba", "cas"
            break
        cena_volani = _cena(odp, cenik)
        cena += cena_volani
        posledni_model = odp.model
        u = odp.usage
        yield Udalost("volani_llm", {"model": odp.model, "stop_reason": odp.stop_reason, "vstup": u.vstup,
                                     "vystup": u.vystup, "cache_cteni": u.cache_cteni, "cache_zapis": u.cache_zapis,
                                     "premysleni": u.premysleni, "cena_usd": cena_volani, "ms": odp.ms,
                                     "kolo": kol + 1})
        if odp.stop_reason in USEKNUTO:
            # do logu, ať je příště vidět, co limit spotřebovalo (typy bloků, ne jejich obsah)
            log.warning("volání skončilo na max_tokens: výstup %s tokenů, z toho přemýšlení %s, bloky %s, "
                        "závěrečné %s", u.vystup, u.premysleni,
                        [b.get("type") for b in odp.content], posledni)
        if odp.stop_reason == "refusal":
            stav, duvod = "odmitnuto", None
            break
        if odp.stop_reason in USEKNUTO and not posledni and umi_bez and not psal:
            # Limit odpovědi spotřebovalo přemýšlení dřív, než model napsal text nebo dokončil volání nástroje.
            # Jedno záchranné závěrečné volání: useknutá odpověď se zahodí (do zpráv nejde), nástroje i přemýšlení
            # jsou vypnuté. Další pokus už není: `posledni` je nastavené.
            max_zaveru = _zachrana(u, cena, model, n, cenik, zbyva_s)
            if max_zaveru is not None:
                zpravy = [*zpravy[:-1], _s_pokynem(zpravy[-1])]
                posledni, zaver_bez, duvod = True, True, "premysleni"
                yield Udalost("stav", {"text": "Píšu odpověď z toho, co mám…"})
                continue
        if posledni or odp.stop_reason in USEKNUTO:
            stav = "strop"      # tool_use v posledním volání se nevykoná
            if odp.stop_reason in USEKNUTO:
                duvod = "delka"
            break
        if odp.stop_reason == "pause_turn":
            # nastává jen u serverových nástrojů, které tah nemá; pokračování by bylo prefillem (400)
            log.error("neočekávaný stop_reason pause_turn")
            stav = "chyba"
            break
        bloky = [b for b in odp.content if b.get("type") == "tool_use"]
        if odp.stop_reason != "tool_use" or not bloky:
            break

        zpravy.append({"role": "assistant", "content": odp.content})
        yield Udalost("stav", {"text": "Hledám v datech: " + ", ".join(
            dict.fromkeys(_POPIS.get(b.get("name"), "data") for b in bloky)) + "…"})
        hotove = await asyncio.gather(*(_proved(b, spust_nastroj, registr, sem) for b in bloky))
        # Výsledky kola jsou omezené i penězi: poslední volání (s nimi jako zápisem do cache) proběhne vždy,
        # musí se tedy vejít do strop_tahu.
        zbyva_penez = _tokenu_za_zbytek(u, cena, len(bloky), model, n, cenik, umi_bez)
        zaver_bez = umi_bez and zbyva_penez >= MIN_ZBYTEK_TOKENU
        if umi_bez and not zaver_bez:
            zbyva_penez = _tokenu_za_zbytek(u, cena, len(bloky), model, n, cenik)
        vysledky: list[dict] = []
        for blok, (nastroj, argumenty, v, ms) in zip(bloky, hotove):
            orezano, cisla = False, []
            limit = min(zbyva_vysledku, zbyva_penez)
            if v.chyba:
                obsah, chyba = v.text, True
            elif limit < MIN_ZBYTEK_TOKENU:
                obsah, chyba = ROZPOCET_VYCERPAN, True
            else:
                obsah, cisla, orezano = _do_rozpoctu(registr, v, limit)
                chyba = obsah == ROZPOCET_VYCERPAN
                if not chyba:
                    zbyva_vysledku -= odhad_tokenu(obsah)
            if obsah != ROZPOCET_VYCERPAN:     # jeho cenu kryje rezerva v _tokenu_za_zbytek
                zbyva_penez -= odhad_tokenu(obsah)
            vysledek = {"type": "tool_result", "tool_use_id": blok["id"], "content": obsah}
            if chyba:
                vysledek["is_error"] = True
            vysledky.append(vysledek)
            yield Udalost("volani_nastroje", {"nazev": blok.get("name"), "argumenty": blok.get("input") or {},
                                              "nastroj": nastroj, "argumenty_nastroje": argumenty, "chyba": chyba,
                                              "chyba_text": obsah if chyba else None,
                                              "ms": ms, "tokenu": odhad_tokenu(obsah), "orezano": orezano,
                                              "polozky": cisla})
        kol += 1
        if prerusit.is_set():
            stav = "preruseno"
            break
        # Strop ceny: další kolo s nástroji jen když se vejde ono i závěrečná odpověď bez nástrojů (2× odhad),
        # jinak by tah přetekl přes strop_tahu a den by přestal být tvrdý (spec 11.1).
        novych = sum(odhad_tokenu(b["content"]) for b in vysledky) + odhad_tokenu(POKYN_STROP)
        odhad = _odhad_volani(u, novych, model, n, cenik)
        odhad_zaveru = _odhad_zaveru_bez_cache(u, novych, model, n, cenik) if zaver_bez else odhad
        if zbyva_vysledku < MIN_ZBYTEK_TOKENU:
            duvod = "data"
        elif cena + odhad + odhad_zaveru > n.strop_tahu or zbyva_penez < MIN_ZBYTEK_TOKENU:
            duvod = "cena"
        elif kol >= n.max_kol:
            duvod = "kola"
        elif dochazi_cas is not None and dochazi_cas.is_set():
            duvod = "cas"
        if duvod:
            vysledky.append({"type": "text", "text": POKYN_STROP})
            posledni = True
        zpravy.append({"role": "user", "content": vysledky})
        vstup_pristi = u.vstup + u.cache_cteni + u.cache_zapis + u.vystup + novych
    if stav in ("ok", "strop") and duvod in (None, "delka", "premysleni") and not "".join(text).strip():
        # Model nenapsal žádný text (max_tokens spotřebované přemýšlením nebo useknutým voláním nástroje,
        # případně prázdná odpověď). Není to „useknutý text“: čtenář dostane vlastní hlášku, ne prázdnou bublinu
        # s radou „napište pokračuj“. Důvody kola, cena, data a cas zůstávají, widget k nim doplní „nestihl“.
        stav, duvod = "strop", "prazdna"
    yield konec()
