"""docker/eval-planovany.sh (#207): plánovaný eval chatu nikdy nevypíná chat, výsledek uloží a ohlásí.

Skript běží v dočasné kopii adresáře docker/ s falešnými příkazy docker, curl a timeout (zapisují volání do logu),
takže se nic skutečného nespustí ani neodešle. Potřebuje bash; na Windows jen s HLIDAC_TEST_BASH=1 (jako test_redeploy).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

KOREN = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")
pytestmark = [
    pytest.mark.skipif(not BASH or "system32" in BASH.lower(), reason="bez bashe (Git Bash, Linux)"),
    pytest.mark.skipif(os.name == "nt" and os.environ.get("HLIDAC_TEST_BASH") != "1",
                       reason="na Windows pomalé, zapnout HLIDAC_TEST_BASH=1"),
]

FALESNE = {
    "docker": """echo "docker $*" >> "$LOG"
case "$*" in
  "info "*)
    if [ -n "${FAKE_ROOTLESS:-}" ]; then echo "[name=seccomp,profile=builtin name=rootless]"; else echo "[name=seccomp,profile=builtin]"; fi ;;
  "compose run "*)
    echo "zrcadlo populisticka-strana: OK"
    echo "Hotovo: 68 tahů, 0 selhání, zrcadla 0 selhání a 1 s varováním, cena 0.2100 USD, kód ${FAKE_EVAL:-0}"
    exit "${FAKE_EVAL:-0}" ;;
esac""",
    "curl": 'echo "curl $*" >> "$LOG"; exit "${FAKE_CURL:-0}"',
    "timeout": 'shift; exec "$@"',
}
TOKEN = "123456:tajny-token-bota"


def _spust(tmp_path: Path, telegram: bool = True, **falesne) -> tuple[subprocess.CompletedProcess, list[str], Path]:
    docker = tmp_path / "repo/docker"
    docker.mkdir(parents=True)
    shutil.copy(KOREN / "docker/eval-planovany.sh", docker / "eval-planovany.sh")
    env_soubor = "CHAT_ZAPNUTO=1\n" + (f"CHAT_TELEGRAM_TOKEN={TOKEN}\nCHAT_TELEGRAM_CHAT=-100123\n" if telegram else "")
    (docker / ".env").write_text(env_soubor, encoding="utf-8", newline="\n")
    stare = docker / "eval-vysledky/zrcadla-2026-01-01-0330.log"
    stare.parent.mkdir()
    stare.write_text("starý běh", encoding="utf-8")
    sto_dni = time.time() - 100 * 86400
    os.utime(stare, (sto_dni, sto_dni))
    binar = tmp_path / "bin"
    binar.mkdir()
    for jmeno, telo in FALESNE.items():
        f = binar / jmeno
        f.write_text(f"#!/usr/bin/env bash\n{telo}\n", encoding="utf-8", newline="\n")
        f.chmod(0o755)
    log = tmp_path / "log.txt"
    log.touch()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CHAT_", "EVAL_"))}
    env.update(PATH=str(binar) + os.pathsep + env.get("PATH", ""), LOG=str(log), CHAT_ZAPNUTO="0", **falesne)
    r = subprocess.run([BASH, str(docker / "eval-planovany.sh")], cwd=docker, env=env, capture_output=True,
                       text=True, encoding="utf-8", timeout=120)
    return r, log.read_text(encoding="utf-8").splitlines(), docker


@pytest.mark.parametrize("kod, stav", [("0", "prošel"), ("1", "SELHÁNÍ kontrol"), ("2", "neúplný běh (kód 2)"),
                                       ("124", "nedoběhl do 3600 s")])
def test_vysledek_se_ohlasi_a_chat_se_nemeni(tmp_path, kod, stav):
    r, log, docker = _spust(tmp_path, FAKE_EVAL=kod)
    assert r.returncode == int(kod)
    beh = [x for x in log if x.startswith("docker compose run ")]
    assert len(beh) == 1
    assert all(volba in beh[0] for volba in ("--sada zrcadla", "--beta-z-prostredi", "--vypis /vypis/"))
    # chat se nikdy nevypíná, nerestartuje ani se nemění docker/.env
    assert not [x for x in log if x.startswith("docker") and x not in beh and not x.startswith("docker info ")]
    assert (docker / ".env").read_text(encoding="utf-8").startswith("CHAT_ZAPNUTO=1\n")
    zprava = [x for x in log if x.startswith("curl ")]
    assert len(zprava) == 1 and f"Eval chatu (zrcadla) {stav}" in zprava[0] and "Hotovo: 68 tahů" in zprava[0]
    assert TOKEN not in r.stdout + r.stderr            # token jde jen do URL curl, nevypisuje se


def test_vypis_se_uklada_a_stare_se_mazou(tmp_path):
    r, _, docker = _spust(tmp_path)
    soubory = sorted(p.name for p in (docker / "eval-vysledky").iterdir())
    assert len(soubory) == 1 and soubory[0].startswith("zrcadla-") and soubory[0].endswith(".log")
    assert "Hotovo: 68 tahů" in (docker / "eval-vysledky" / soubory[0]).read_text(encoding="utf-8")


def test_bez_telegramu_jen_vypis(tmp_path):
    r, log, _ = _spust(tmp_path, telegram=False)
    assert r.returncode == 0 and not [x for x in log if x.startswith("curl ")]
    assert "Eval chatu (zrcadla) prošel" in r.stdout


def test_neodeslany_telegram_neshodi_beh(tmp_path):
    r, _, _ = _spust(tmp_path, FAKE_CURL="7")
    assert r.returncode == 0 and "se nepodařilo odeslat" in r.stderr


@pytest.mark.parametrize("rootless", [False, True])
def test_uzivatel_kontejneru_podle_rootless(tmp_path, rootless):
    """Rootless Docker: root kontejneru = uživatel na serveru, jiné UID by do složky výpisu nezapsalo."""
    falesne = {"FAKE_ROOTLESS": "1"} if rootless else {}
    r, log, _ = _spust(tmp_path, **falesne)
    beh = [x for x in log if x.startswith("docker compose run ")]
    assert len(beh) == 1
    if rootless:
        assert "--user 0:0" in beh[0]
    else:
        assert f"--user {os.getuid()}:{os.getgid()}" in beh[0] if hasattr(os, "getuid") else "--user 0:0" not in beh[0]
