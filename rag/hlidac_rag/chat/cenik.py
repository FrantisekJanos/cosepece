"""Ceník modelů a výpočet ceny volání z `usage` (USD za milion tokenů)."""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import NamedTuple


class Cena(NamedTuple):
    """Ceny v USD za milion tokenů."""

    vstup: float
    vystup: float
    cache_cteni: float
    cache_zapis: float  # zápis do cache s TTL 5 minut


# Tabulka 10.1 ze spec (2026-11-03). Ceny cache u Haiku jsou dopočítané z násobků.
CENY: dict[str, Cena] = {
    "claude-sonnet-5-5": Cena(2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": Cena(0.10, 0.50, 0.01, 0.125),
}


# Sazby podle délky promptu (přehled modelu Claude Haiku 5.5 v dokumentaci Anthropic, 21. 12. 2026): nad
# 100 000 tokenů promptu platí pětinásobek u vstupu, výstupu i cache. Prompt = vstup + čtení cache + zápis do cache.
# Chat se nad hranici dostat může (historie 60 000, výsledky nástrojů 40 000, prefix 6 000 a výstupy dřívějších kol
# tahu včetně přemýšlení), stropy útraty proto musí počítat s vyšší sazbou.
DLOUHY_PROMPT: dict[str, tuple[int, float]] = {"claude-haiku-5-5": (100_000, 5.0)}


def nasobek_delky(model: str, prompt_tokenu: int) -> float:
    """Násobek sazeb pro prompt této délky (1.0 = základní sazby)."""
    prah, nasobek = DLOUHY_PROMPT.get(model, (0, 1.0))
    return nasobek if prah and prompt_tokenu > prah else 1.0


def nacti_cenik(env: Mapping[str, str]) -> dict[str, Cena]:
    """Vestavěný ceník s přepisem z `CHAT_CENIK` (JSON `{model: [vstup, výstup, čtení, zápis]}`)."""
    cenik = dict(CENY)
    surove = env.get("CHAT_CENIK", "").strip()
    if not surove:
        return cenik
    try:
        data = json.loads(surove)
        if not isinstance(data, dict):
            raise TypeError("očekáván objekt")
        for model, ceny in data.items():
            if not isinstance(ceny, (list, tuple)) or len(ceny) != 4:
                raise TypeError(f"{model}: očekány 4 ceny")
            cenik[str(model)] = Cena(*(float(c) for c in ceny))
    except (ValueError, TypeError) as e:
        raise ValueError(f"CHAT_CENIK: neplatná hodnota ({e})") from e
    return cenik


def cena_usd(
    model: str,
    vstup: int,
    vystup: int,
    cache_cteni: int = 0,
    cache_zapis: int = 0,
    cenik: dict[str, Cena] | None = None,
) -> float:
    """Cena volání v USD. Neznámý model = `KeyError` (cenu nikdy neodhadujeme). Delší prompt má vyšší sazby
    (`DLOUHY_PROMPT`)."""
    c = (cenik if cenik is not None else CENY)[model]
    return nasobek_delky(model, vstup + cache_cteni + cache_zapis) * (
        vstup * c.vstup
        + vystup * c.vystup
        + cache_cteni * c.cache_cteni
        + cache_zapis * c.cache_zapis
    ) / 1_000_000
