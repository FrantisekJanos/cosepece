"""Druh dokumentu PN po pojistce shody, jak ho vidí server (port PnKind::verify a pravidel ReelJobs::pnInfo).

Druh z textu (pn_text.druh_dokumentu) a signály (druh_signaly) počítá a ukládá jen PHP (app/PnKind.php). Bot
podle druhu rozhoduje ve /pn a /pnnew, a proto musí brát druh stejně jako server v claimu: po pojistce shody
s ostatními údaji o PN. Shodu obou implementací hlídá sdílený kontrakt tests/contract/pn-kind.json
(PHP tests/run.php, Python tests/test_pn_kind.py); změna pojistky patří do obou.
"""
from __future__ import annotations

import json
import math
import re

# PHP trim() bez druhého parametru: mezera, \n, \r, \t, \v, \0 (ne nezlomitelná mezera)
_PHP_TRIM = " \n\r\t\v\0"
# úvodní číslo řetězce, které PHP (int) přečte („5“, „ 4.5“, „1e3“, „5abc“)
_PHP_NUMERIC = re.compile(r"[ \t\n\r\v\f]*[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def _empty(value) -> bool:
    """empty() z PHP: None, False, 0, „“, „0“, prázdný seznam či slovník."""
    return not value or value == "0"


def verify(druh: str, praxe: dict | list | None, laws: list[str], zavaznost: int | None, signals: dict) -> str:
    """Pojistka shody s ostatními údaji o PN (ne úsudek), řádek po řádku podle PnKind::verify.

    Stopa nebo doplnění, ke kterým existuje vysvětlení „v praxi“, čísla dotčených zákonů nebo rozbor AI se
    závažností ≥ 4, se chovají jako skutečný PN, a tak jsou nejasné. Běžný PN, který odkazuje na jiný PN tisku,
    je nejasný, když nemá vysvětlení „v praxi“ nebo když text zmiňuje lobbing (signál lobby). Prázdné
    a bílé položky `laws` se nepočítají."""
    has_laws = any(str(law).strip(_PHP_TRIM) != "" for law in laws)
    severity = zavaznost if zavaznost is not None else 0
    if druh in ("stopa", "dodatek") and (praxe is not None or has_laws or severity >= 4):
        return "nejasny"
    if druh == "bezny" and not _empty(signals.get("odkaz_pn")) and (praxe is None or not _empty(signals.get("lobby"))):
        return "nejasny"
    return druh


def _decode(value):
    """JSON ze sloupce text (už dekódovaná hodnota projde); nečitelný nebo prázdný = None (json_decode v PHP)."""
    if value is None or isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _php_int(value) -> int:
    """(int) z PHP pro hodnotu z JSON: číslo, bool, řetězec podle úvodního čísla (jinak 0), pole 0 nebo 1."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else 0
    if isinstance(value, str):
        m = _PHP_NUMERIC.match(value)
        number = float(m.group(0)) if m else 0.0
        return int(number) if math.isfinite(number) else 0
    return 1 if value else 0


def _is_true(value) -> bool:
    """ReelJobs::isTrue: 1, True, „1“, „t“, „true“ (PostgreSQL boolean i integer)."""
    return value is True or (not isinstance(value, bool) and value in (1, "1", "t", "true"))


def verified_kind(has_row: bool, has_text: bool, druh: str | None, druh_signaly, laws: str | None, praxe_json,
                  praxe_zobrazit, ai_json) -> str | None:
    """Druh PN pro bota podle pravidel ReelJobs::pnInfo (sloupce řádky pn_text, has_text = text není prázdný).

    Řádka pn_text bez textu = bez_textu; text bez uloženého druhu = nejasny; jinak verify(uložený druh,
    vysvětlení „v praxi“ jen zobrazené (praxe_zobrazit = 1), zákony ze sloupce laws (čárkami), závažnost
    z ai_json, signály z druh_signaly). Záměrný rozdíl proti serveru: bez řádky pn_text (text ještě není
    stažený) vrací None a bot se chová jako dřív (PN čeká na shrnutí AI), místo aby tvrdil, že PN text nemá."""
    if not has_row:
        return None
    if not has_text:
        return "bez_textu"
    if not druh:
        return "nejasny"
    praxe = _decode(praxe_json) if _is_true(praxe_zobrazit) else None
    ai = _decode(ai_json)
    zavaznost = _php_int(ai["zavaznost"]) if isinstance(ai, dict) and ai.get("zavaznost") is not None else None
    praxe = praxe if isinstance(praxe, (dict, list)) else None
    signals = _decode(druh_signaly)
    return verify(druh, praxe, (laws or "").split(","), zavaznost, signals if isinstance(signals, dict) else {})
