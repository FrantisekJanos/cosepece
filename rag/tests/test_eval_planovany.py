"""docker/eval-planovany.sh (#207): plánovaný eval chatu nikdy nevypíná chat, výsledek uloží a ohlásí.

Skript běží v dočasné kopii adresáře docker/ s falešnými příkazy docker, curl a timeout (zapisují volání do logu),
takže se nic skutečného nespustí ani neodešle. Potřebuje bash; na Windows jen s HLIDAC_TEST_BASH=1 (jako test_redeploy).
"""
from __future__ import annotations

import json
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
    echo "Hotovo: 68 tahů (2 opakované), selhalo 0 scénářů, občas selhalo ${FAKE_OBCAS:-0}, zrcadla 0 selhání a 1 s varováním, cena 0.2100 USD, kód ${FAKE_EVAL:-0}"
    if [ -n "${FAKE_OBCAS:-}" ]; then
      echo "Občas selhal: N-zrc-motiv-2115 (1 ze 3)"
      echo "Občas selhal i minule: N-zrc-motiv-2115"
    fi
    # chat_eval připojí souhrn do připojené složky; běh, který spadl dřív, ho nezapíše
    if [ -z "${FAKE_BEZ_SOUHRNU:-}" ]; then echo '{"sada": "z-evalu", "uplny": true}' >> eval-souhrny/behy.jsonl; fi
    exit "${FAKE_EVAL:-0}" ;;
esac""",
    "curl": 'echo "curl $*" >> "$LOG"; exit "${FAKE_CURL:-0}"',
    "timeout": 'echo "timeout $1" >> "$LOG"; shift; exec "$@"',
    "flock": 'echo "flock $*" >> "$LOG"; exit "${FAKE_FLOCK:-0}"',
    # skript se ptá na verzi kódu; dočasná složka není repozitář
    "git": 'echo "abc1234"',
}
TOKEN = "123456:tajny-token-bota"


def _spust(tmp_path: Path, telegram: bool = True, skript: str = "eval-planovany.sh", env_navic: str = "",
           stary_souhrn: bool = False, **falesne) -> tuple[subprocess.CompletedProcess, list[str], Path]:
    docker = tmp_path / "repo/docker"
    docker.mkdir(parents=True)
    for jmeno in ("eval-planovany.sh", "eval-mesicni.sh"):
        shutil.copy(KOREN / "docker" / jmeno, docker / jmeno)
    env_soubor = ("CHAT_ZAPNUTO=1\n" + (f"CHAT_TELEGRAM_TOKEN={TOKEN}\nCHAT_TELEGRAM_CHAT=-100123\n" if telegram else "")
                  + env_navic)
    (docker / ".env").write_text(env_soubor, encoding="utf-8", newline="\n")
    stare = docker / "eval-vysledky/zrcadla-2026-01-01-0330.log"
    stare.parent.mkdir()
    stare.write_text("starý běh", encoding="utf-8")
    sto_dni = time.time() - 100 * 86400
    os.utime(stare, (sto_dni, sto_dni))
    if stary_souhrn:
        souhrn = docker / "eval-souhrny/behy.jsonl"
        souhrn.parent.mkdir()
        souhrn.write_text('{"sada": "stary"}\n', encoding="utf-8", newline="\n")
        os.utime(souhrn, (sto_dni, sto_dni))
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
    r = subprocess.run([BASH, str(docker / skript)], cwd=docker, env=env, capture_output=True,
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
    soubory = sorted(p.name for p in (docker / "eval-vysledky").iterdir() if not p.name.startswith("."))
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


# --- #271: opakování, souhrny pro trend, měsíční běh

def _souhrny(docker: Path) -> list[dict]:
    return [json.loads(r) for r in (docker / "eval-souhrny/behy.jsonl").read_text(encoding="utf-8").splitlines()]


def test_planovany_beh_zapina_opakovani_a_souhrn(tmp_path):
    r, log, docker = _spust(tmp_path)
    beh = next(x for x in log if x.startswith("docker compose run "))
    assert all(volba in beh for volba in ("--planovany", "--souhrn /souhrn/behy.jsonl", "--verze abc1234"))
    assert "/eval-souhrny:/souhrn" in beh
    assert _souhrny(docker) == [{"sada": "z-evalu", "uplny": True}]      # souhrn zapsal eval, skript nic nepřidává


def test_souhrny_uklid_nemaze(tmp_path):
    """Výpisy se po 90 dnech mažou, souhrny pro trend ne."""
    r, _, docker = _spust(tmp_path, stary_souhrn=True)
    assert r.returncode == 0
    assert [x["sada"] for x in _souhrny(docker)] == ["stary", "z-evalu"]
    assert not (docker / "eval-vysledky/zrcadla-2026-01-01-0330.log").exists()


@pytest.mark.parametrize("kod", ["124", "2"])
def test_beh_bez_souhrnu_dostane_radek_o_neuplnem_behu(tmp_path, kod):
    r, _, docker = _spust(tmp_path, FAKE_EVAL=kod, FAKE_BEZ_SOUHRNU="1")
    radky = _souhrny(docker)
    assert r.returncode == int(kod) and len(radky) == 1
    assert (radky[0]["sada"], radky[0]["verze"], radky[0]["kod"], radky[0]["uplny"]) == ("zrcadla", "abc1234", int(kod),
                                                                                         False)
    assert radky[0]["datum"].endswith("Z") and radky[0]["vypis"].startswith("zrcadla-")


def test_obcasne_selhani_se_ohlasi(tmp_path):
    r, log, _ = _spust(tmp_path, FAKE_OBCAS="1")
    zprava = next(x for x in log if x.startswith("curl "))
    assert r.returncode == 0 and "prošel, ale některý scénář občas selhal" in zprava
    assert "Občas selhal: N-zrc-motiv-2115 (1 ze 3)" in zprava and "Občas selhal i minule: N-zrc-motiv-2115" in zprava
    assert "Výpis: docker/eval-vysledky/zrcadla-" in zprava


def test_druhy_soubezny_beh_se_nespusti(tmp_path):
    r, log, docker = _spust(tmp_path, FAKE_FLOCK="1")
    assert r.returncode == 2 and not [x for x in log if x.startswith("docker compose run ")]
    assert "jiný běh evalu ještě neskončil" in next(x for x in log if x.startswith("curl "))
    assert not (docker / "eval-souhrny/behy.jsonl").exists()


def test_mesicni_beh_cele_sady(tmp_path):
    r, log, docker = _spust(tmp_path, skript="eval-mesicni.sh", env_navic="CHAT_EVAL_ROZPOCET_DEN_USD=2\n")
    assert r.returncode == 0
    beh = next(x for x in log if x.startswith("docker compose run "))
    assert all(volba in beh for volba in ("--sada vse", "--max-usd 1.5", "--planovany", "--vypis /vypis/vse-"))
    assert "timeout 5400" in log
    assert "Eval chatu (vse) prošel" in next(x for x in log if x.startswith("curl "))
    assert (docker / ".env").read_text(encoding="utf-8").startswith("CHAT_ZAPNUTO=1\n")


@pytest.mark.parametrize("env_navic", ["", "CHAT_EVAL_ROZPOCET_DEN_USD=\n", "CHAT_EVAL_ROZPOCET_DEN_USD=0\n",
                                       "CHAT_EVAL_ROZPOCET_DEN_USD=1\n"])
def test_mesicni_beh_bez_rozpoctu_evalu_se_nespusti(tmp_path, env_navic):
    """Bez vlastního rozpočtu evalu by celá sada ubírala z limitů čtenářů; s menším než strop by skončila v půli."""
    r, log, _ = _spust(tmp_path, skript="eval-mesicni.sh", env_navic=env_navic)
    assert r.returncode == 2 and not [x for x in log if x.startswith("docker compose run ")]
    assert "CHAT_EVAL_ROZPOCET_DEN_USD" in next(x for x in log if x.startswith("curl "))


def test_tydenni_beh_rozpocet_nevyzaduje(tmp_path):
    r, log, _ = _spust(tmp_path)
    assert r.returncode == 0 and [x for x in log if x.startswith("docker compose run ")]


def test_radek_cronu_v_mesicnim_skriptu():
    text = (KOREN / "docker/eval-mesicni.sh").read_text(encoding="utf-8")
    assert '0 4 1-7 * * [ "$(date +\\%u)" = 7 ] && ~/hlidac-zakonu/docker/eval-mesicni.sh' in text
