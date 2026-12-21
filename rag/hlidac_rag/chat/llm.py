"""Rozhraní k modelu (spec 8.2, 10.1). Jediné místo, které importuje `anthropic`.

Volání jde přes `client.beta.messages.stream`: text se streamuje přes `na_text`, výsledek je z
`stream.get_final_message()`. Systémový prompt a poslední blok poslední zprávy nesou `cache_control`
(posuvná zarážka: další volání tahu čte celou předchozí konverzaci z cache). Bez `thinking` (modely 5.5
přemýšlejí adaptivně), bez `temperature`, `top_p`, `top_k`; hloubku řídí `effort`. Výjimka je volání
s `premysleni=False` (závěrečná odpověď tahu, #271): `max_tokens` platí pro přemýšlení i text dohromady
a přemýšlení umí limit spotřebovat celý, takže odpověď nemá žádný text. Kde to API přijme
(`umi_bez_premysleni`), jde takové volání s `thinking: disabled`.
Opakování při 429, 5xx a výpadku spojení dělá SDK (`max_retries`, výchozí 2); co nevyjde ani potom,
je `Pretizeno`. Ostatní chyby API (400, 401…) se propustí, smyčka z nich udělá stav `chyba`.
"""
from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

import anthropic
import httpx2 as httpx

# Server-side fallback (`fallbacks`) se záměrně neposílá, odchylka od spec 10.1: fallback by tiše přepnul na model
# mimo ceník (u Sonnetu 5.5 na claude-sonnet-5 s dražším čtením cache), odmítnutý pokus by byl jen v
# usage.iterations a routing by zůstal na fallbacku ~1 h. Při malém rozpočtu musí být cena tahu přesná a model
# jen CHAT_MODEL nebo CHAT_MODEL_NOUZOVY; odmítnutí je stav `odmitnuto` se systémovou hláškou.
_CACHE = {"type": "ephemeral"}
# Chyba ve streamu (událost `error`) přijde se stavem HTTP 200; o přetížení rozhoduje typ chyby v těle.
_TYPY_PRETIZENI = frozenset({"overloaded_error", "rate_limit_error", "api_error"})


# Kde API přijme `thinking: {"type": "disabled"}` (dokumentace Anthropic, Thinking configuration, tabulka
# „Thinking types by model“, stav 21. 12. 2026): Haiku 5.5 při effortu high a nižším. Sonnet 5.5 a Opus 5.5
# vracejí 400, neznámý model sem nepatří. Nový model přidej až podle té tabulky.
_BEZ_PREMYSLENI: dict[str, frozenset[str]] = {
    "claude-haiku-5-5": frozenset({"low", "medium", "high"}),
}


def umi_bez_premysleni(model: str, effort: str) -> bool:
    """Přijme API pro tento model a effort volání s vypnutým přemýšlením?"""
    return effort in _BEZ_PREMYSLENI.get(model, ())


class Pretizeno(Exception):
    """API je přetížené nebo nedostupné (429, 529, 5xx, výpadek spojení) i po opakování v SDK."""


class CasVyprsel(Pretizeno):
    """Volání nedoběhlo v časovém limitu. Mohlo být účtováno, cenu nikdo nezná (služba zapíše horní odhad)."""


def _cteni_po_odeslani(e: BaseException) -> bool:
    """Vypršelo čtení po odeslání požadavku (čekání na hlavičky nebo data)? Pak API mohlo začít generovat
    a účtovat. Timeout spojení, poolu i zápisu požadavku znamená, že požadavek API nedostalo celý."""
    return isinstance(e, httpx.ReadTimeout) or (isinstance(e, anthropic.APITimeoutError)
                                               and isinstance(e.__cause__, httpx.ReadTimeout))


def _preloz(e: Exception) -> Exception:
    """Výjimka SDK nebo transportu → `CasVyprsel` / `Pretizeno`; chyby API (400…) a ostatní beze změny."""
    if isinstance(e, anthropic.RateLimitError):
        return Pretizeno(f"429: {e}")
    if isinstance(e, anthropic.APIStatusError):
        return Pretizeno(f"{e.status_code}: {e}") if _pretizeni(e) else e
    if isinstance(e, anthropic.APITimeoutError):
        return CasVyprsel(f"časový limit: {e}")
    if isinstance(e, anthropic.APIConnectionError):
        return Pretizeno(f"spojení: {e}")
    # SDK chyby transportu uprostřed streamu nepřebalí (anthropic/_streaming.py)
    if isinstance(e, httpx.TimeoutException):
        return CasVyprsel(f"časový limit ve streamu: {type(e).__name__}")
    if isinstance(e, httpx.TransportError):
        return Pretizeno(f"spojení ve streamu: {type(e).__name__}")
    return e


def mozna_uctovano(e: BaseException) -> bool:
    """Mohlo nedoběhlé volání stát peníze? Jen chyba API nebo přetížení/výpadek (`Pretizeno`) bez příznaku
    `pred_streamem`. Chyba v kódu (TypeError…) ani výjimka před odesláním požadavku se neúčtuje."""
    return isinstance(e, (Pretizeno, anthropic.APIError)) and not getattr(e, "pred_streamem", False)


@dataclass(frozen=True)
class Usage:
    vstup: int
    vystup: int
    cache_cteni: int
    cache_zapis: int
    premysleni: int = 0   # část `vystup` spotřebovaná přemýšlením (usage.output_tokens_details), cena je ve vystup


@dataclass(frozen=True)
class Odpoved:
    content: list[dict]   # bloky odpovědi beze změny (thinking s podpisem, tool_use) k vrácení do messages
    stop_reason: str
    usage: Usage
    model: str            # model, který skutečně odpověděl (z odpovědi API)
    ms: int


class LLM(Protocol):
    async def volej(self, *, model: str, effort: str, system: str, tools: list[dict], messages: list[dict],
                    max_tokens: int, na_text: Callable[[str], Awaitable[None]],
                    tool_choice: dict | None = None, timeout_s: float | None = None,
                    premysleni: bool = True) -> Odpoved: ...


def _se_zarazkou(messages: list[dict]) -> list[dict]:
    """Kopie zpráv s `cache_control` na posledním bloku poslední zprávy; zprávy volajícího se nemění."""
    if not messages:
        return []
    posledni = dict(messages[-1])
    obsah = posledni["content"]
    if isinstance(obsah, str):
        bloky = [{"type": "text", "text": obsah}]
    else:
        bloky = [dict(b) for b in obsah]
    if bloky:
        bloky[-1] = {**bloky[-1], "cache_control": dict(_CACHE)}
    posledni["content"] = bloky
    return list(messages[:-1]) + [posledni]


def _pretizeni(e: anthropic.APIStatusError) -> bool:
    if e.status_code == 429 or e.status_code >= 500:
        return True
    typ = getattr(e, "type", None)
    if typ is None and isinstance(e.body, dict):
        typ = (e.body.get("error") or {}).get("type")
    return str(typ) in _TYPY_PRETIZENI


_POLE_USAGE = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def _cisla_usage(u) -> list[int]:
    return [int(getattr(u, pole, 0) or 0) for pole in _POLE_USAGE]


def _usage(u) -> Usage:
    """Usage volání. Když API vrátí `usage.iterations` (pokusy uvnitř jednoho volání, např. odmítnutý pokus
    a fallback), platí po polích větší z hodnot: horní úroveň, nebo součet pokusů (pojistka, ať cena nikdy
    nevyjde nižší, než co API účtuje)."""
    horni = _cisla_usage(u)
    pokusy = getattr(u, "iterations", None) or []
    if pokusy:
        soucet = [sum(c) for c in zip(*(_cisla_usage(p) for p in pokusy))]
        horni = [max(a, b) for a, b in zip(horni, soucet)]
    podrobnosti = getattr(u, "output_tokens_details", None)
    return Usage(*horni, premysleni=int(getattr(podrobnosti, "thinking_tokens", 0) or 0))


TIMEOUT_VOLANI_S = 30   # výchozí strop jednoho pokusu; služba posílá timeout_s ze zbývajícího času tahu
MAX_OPAKOVANI = 1       # SDK opakuje nejvýš jednou: volání trvá nejvýš (1 + MAX_OPAKOVANI) × timeout


class AnthropicLLM:
    def __init__(self, client: anthropic.AsyncAnthropic):
        self.client = client

    @classmethod
    def z_prostredi(cls) -> "AnthropicLLM":
        """Klient s klíčem z ANTHROPIC_API_KEY (ve službě chat vlastní klíč CHAT_ANTHROPIC_API_KEY z compose)."""
        return cls(anthropic.AsyncAnthropic(timeout=TIMEOUT_VOLANI_S, max_retries=MAX_OPAKOVANI))

    async def volej(self, *, model: str, effort: str, system: str, tools: list[dict], messages: list[dict],
                    max_tokens: int, na_text: Callable[[str], Awaitable[None]],
                    tool_choice: dict | None = None, timeout_s: float | None = None,
                    premysleni: bool = True) -> Odpoved:
        """`timeout_s` = strop jednoho pokusu (SDK opakuje nejvýš MAX_OPAKOVANI); vypršení = `CasVyprsel`.
        `premysleni=False` vypne přemýšlení tam, kde to API přijme (`umi_bez_premysleni`), jinde se nic nemění.
        Změna `thinking.type` uprostřed tahu podle dokumentace nevrací chybu, ale zneplatní cache zpráv: volání
        proto jde bez zarážky na zprávách (zápis do cache by už nikdo nepřečetl) a platí vstup plnou sazbou."""
        bez = not premysleni and umi_bez_premysleni(model, effort)
        kwargs: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": dict(_CACHE)}],
            "messages": list(messages) if bez else _se_zarazkou(messages),
            "output_config": {"effort": effort},
        }
        if bez:
            kwargs["thinking"] = {"type": "disabled"}
        if tools:
            kwargs["tools"] = tools
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice
        klient = self.client if timeout_s is None else self.client.with_options(timeout=max(1.0, timeout_s))
        zacatek = time.monotonic()
        stream_bezi = False
        try:
            async with klient.beta.messages.stream(**kwargs) as stream:
                stream_bezi = True
                async for udalost in stream:
                    if udalost.type == "content_block_delta" and getattr(udalost.delta, "type", None) == "text_delta":
                        await na_text(udalost.delta.text)
                zprava = await stream.get_final_message()
        except Exception as e:
            chyba = _preloz(e)
            # před začátkem streamu (bez hlaviček odpovědi) API nic negenerovalo; výjimkou je timeout čtení
            # po odeslání požadavku, tam API už mohlo začít
            if not stream_bezi and not _cteni_po_odeslani(e):
                chyba.pred_streamem = True
            elif not stream_bezi:
                # Timeout čtení před začátkem streamu SDK opakuje (MAX_OPAKOVANI): požadavek mohl odejít
                # a být účtován víckrát. Služba podle toho zapíše horní odhad za každý pokus.
                chyba.pokusu = 1 + MAX_OPAKOVANI
            if chyba is e:
                raise
            raise chyba from e
        ms = int((time.monotonic() - zacatek) * 1000)
        content = [b.model_dump(mode="json", exclude_none=True) for b in zprava.content]
        return Odpoved(content, str(zprava.stop_reason), _usage(zprava.usage), str(zprava.model or model), ms)
