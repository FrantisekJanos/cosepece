#!/usr/bin/env bash
# Plánovaný eval chatu mimo nasazení (#207): zrcadlové skupiny neutrality (eval.chat.chat_eval --sada zrcadla),
# typicky jednou týdně ze systemd timeru (docker/systemd/hlidac-eval.timer). Na rozdíl od kouřového evalu
# v redeploy.sh chat NIKDY nevypíná ani nerestartuje: výsledek jen uloží a ohlásí. Asymetrie zrcadel posuzuje člověk
# podle výpisu (mohou znamenat problém bota, ale i příliš přísný regex).
#
# Výsledek: docker/eval-vysledky/<sada>-<datum>.log (průběh) a .jsonl (odpovědi všech tahů, zrcadla, souhrn;
# konverzace se po běhu mažou, jinde odpovědi nezůstanou). Starší než EVAL_UCHOVAT_DNI (výchozí 90) se mažou.
# Ohlášení do Telegramu přes CHAT_TELEGRAM_TOKEN a CHAT_TELEGRAM_CHAT z docker/.env (když chybí, jen výpis na výstup).
# Kód evalu: 0 = prošlo (i s varováními), 1 = selhání kontrol, 2 a jiné = neúplný běh (limit, výpadek, strop ceny,
# psp.cz); neúplný běh se hlásí zvlášť a do trendu se nepočítá jako selhání ani jako úspěch.
#
# Proměnné: EVAL_SADA (zrcadla), EVAL_MAX_USD (2), EVAL_UCHOVAT_DNI (90), EVAL_TIMEOUT_S (3600).
# Eval platí z rozpočtu chatu: na serveru nastavit CHAT_EVAL_ROZPOCET_DEN_USD v docker/.env (vlastní denní rozpočet,
# nepočítá se do limitů čtenářů), jinak eval narazí na strop IP a odebírá rozpočet čtenářům.
# První běh pusťte ručně a projděte výpis: ~/hlidac-zakonu/docker/eval-planovany.sh
set -euo pipefail
# proměnné CHAT_* zděděné ze shellu by v docker compose přebily docker/.env (stejně jako v redeploy.sh)
unset ${!CHAT_*}
cd "$(dirname "$0")"

SADA=${EVAL_SADA:-zrcadla}
MAX_USD=${EVAL_MAX_USD:-2}
UCHOVAT=${EVAL_UCHOVAT_DNI:-90}
LIMIT_S=${EVAL_TIMEOUT_S:-3600}
ADR=eval-vysledky
mkdir -p "$ADR"
ZACATEK=$(date +%Y-%m-%d-%H%M)
JMENO="$SADA-$ZACATEK"

env_hodnota() { grep -E "^$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d "\"'" || true; }

ohlas() {
  # Telegram jako hlídání rozpočtu chatu; token se nevypisuje (curl -sS bez -v, chyba jen obecně)
  local token chat
  token=$(env_hodnota CHAT_TELEGRAM_TOKEN)
  chat=$(env_hodnota CHAT_TELEGRAM_CHAT)
  echo "$1"
  if [ -z "$token" ] || [ -z "$chat" ]; then
    return 0
  fi
  if ! curl -sS --max-time 20 -o /dev/null "https://api.telegram.org/bot${token}/sendMessage" \
      --data-urlencode "chat_id=${chat}" --data-urlencode "text=$1" \
      --data-urlencode "disable_web_page_preview=true"; then
    echo "Upozornění do Telegramu se nepodařilo odeslat." >&2
  fi
}

# kontejner chat pod UID uživatele, který skript spouští: výpis se zapisuje do připojené složky na serveru.
# Rootless Docker mapuje root kontejneru na tohoto uživatele a jiné UID na cizí podřízená UID, proto tam 0:0.
if docker info --format '{{.SecurityOptions}}' 2>/dev/null | grep -q rootless; then
  UZIVATEL_KONTEJNERU=0:0
else
  UZIVATEL_KONTEJNERU="$(id -u):$(id -g)"
fi
set +e
timeout "$LIMIT_S" docker compose run --rm --no-deps -T --user "$UZIVATEL_KONTEJNERU" -v "$PWD/$ADR:/vypis" chat \
  python -m eval.chat.chat_eval --sada "$SADA" --beta-z-prostredi --max-usd "$MAX_USD" --vypis "/vypis/$JMENO.jsonl" \
  > "$ADR/$JMENO.log" 2>&1
KOD=$?
set -e

SOUHRN=$(grep -E '^Hotovo:' "$ADR/$JMENO.log" | tail -n 1 || true)
case "$KOD" in
  0) STAV="prošel" ;;
  1) STAV="SELHÁNÍ kontrol" ;;
  124) STAV="nedoběhl do ${LIMIT_S} s (neúplný běh)" ;;
  *) STAV="neúplný běh (kód $KOD)" ;;
esac
ohlas "Eval chatu ($SADA) $STAV. ${SOUHRN:-Souhrn chybí, viz log.} Výpis: docker/$ADR/$JMENO.log a .jsonl"

find "$ADR" -maxdepth 1 -type f \( -name "*.log" -o -name "*.jsonl" \) -mtime +"$UCHOVAT" -delete
exit "$KOD"
