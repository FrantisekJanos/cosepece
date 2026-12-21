#!/usr/bin/env bash
# Plánovaný eval chatu mimo nasazení (#207): zrcadlové skupiny neutrality (eval.chat.chat_eval --sada zrcadla),
# typicky jednou týdně ze systemd timeru (docker/systemd/hlidac-eval.timer). Na rozdíl od kouřového evalu
# v redeploy.sh chat NIKDY nevypíná ani nerestartuje: výsledek jen uloží a ohlásí. Asymetrie zrcadel posuzuje člověk
# podle výpisu (mohou znamenat problém bota, ale i příliš přísný regex).
#
# Výsledek: docker/eval-vysledky/<sada>-<datum>.log (průběh) a .jsonl (odpovědi všech tahů, zrcadla, souhrn;
# konverzace se po běhu mažou, jinde odpovědi nezůstanou). Starší než EVAL_UCHOVAT_DNI (výchozí 90) se mažou.
# Souhrn každého běhu (počty, cena, verze kódu, bez textů odpovědí) se připojí do docker/eval-souhrny/behy.jsonl;
# ten se nemaže, je to podklad pro trend (#271).
# Opakování (#271, chat_eval --planovany): selhaný scénář neutrality se zopakuje dvakrát a selháním je až od 2 ze 3
# pokusů; jedno selhání se hlásí jako „občas selhal“ (odpovědi všech pokusů jsou ve výpisu). Injekce, citace
# a přiznání AI se neopakují, tam stačí jediné selhání.
# Ohlášení do Telegramu přes CHAT_TELEGRAM_TOKEN a CHAT_TELEGRAM_CHAT z docker/.env (když chybí, jen výpis na výstup).
# Kód evalu: 0 = prošlo (i s varováními), 1 = selhání kontrol, 2 a jiné = neúplný běh (limit, výpadek, strop ceny,
# psp.cz); neúplný běh se hlásí zvlášť a do trendu se nepočítá jako selhání ani jako úspěch.
#
# Proměnné: EVAL_SADA (zrcadla), EVAL_MAX_USD (2), EVAL_UCHOVAT_DNI (90), EVAL_TIMEOUT_S (3600),
# EVAL_VYZADUJ_ROZPOCET (0; 1 = bez vlastního rozpočtu evalu v docker/.env, který pokryje EVAL_MAX_USD, se nespustí).
# Dva běhy zároveň se nepustí (zámek docker/eval-vysledky/.zamek): druhý skončí kódem 2.
# Měsíční běh celé sady: docker/eval-mesicni.sh.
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
SOUHRNY=eval-souhrny
mkdir -p "$ADR" "$SOUHRNY"
ZACATEK=$(date +%Y-%m-%d-%H%M)
JMENO="$SADA-$ZACATEK"
# verze kódu do souhrnu: krátký otisk commitu, který je na serveru vybalený
VERZE=$(git -C .. rev-parse --short HEAD 2>/dev/null || true)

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

# jen jeden eval najednou (týdenní a měsíční běh sdílejí rozpočet evalu a limit požadavků z jedné IP)
exec 9>"$ADR/.zamek"
if command -v flock >/dev/null 2>&1 && ! flock -n 9; then
  ohlas "Eval chatu ($SADA) se nespustil: jiný běh evalu ještě neskončil."
  exit 2
fi

# celá sada stojí víc: bez vlastního rozpočtu evalu by ubírala z limitů čtenářů, s menším by běh skončil v půli
if [ "${EVAL_VYZADUJ_ROZPOCET:-0}" = 1 ]; then
  ROZPOCET=$(env_hodnota CHAT_EVAL_ROZPOCET_DEN_USD)
  if ! awk -v r="${ROZPOCET:-0}" -v m="$MAX_USD" 'BEGIN { exit !(r + 0 > 0 && m + 0 <= r + 0) }'; then
    ohlas "Eval chatu ($SADA) se nespustil: CHAT_EVAL_ROZPOCET_DEN_USD v docker/.env chybí nebo je menší než strop běhu $MAX_USD USD."
    exit 2
  fi
fi

radku_souhrnu() { if [ -f "$SOUHRNY/behy.jsonl" ]; then wc -l < "$SOUHRNY/behy.jsonl"; else echo 0; fi; }
RADKU_PRED=$(radku_souhrnu)
# kontejner chat pod UID uživatele, který skript spouští: výpis se zapisuje do připojené složky na serveru.
# Rootless Docker mapuje root kontejneru na tohoto uživatele a jiné UID na cizí podřízená UID, proto tam 0:0.
if docker info --format '{{.SecurityOptions}}' 2>/dev/null | grep -q rootless; then
  UZIVATEL_KONTEJNERU=0:0
else
  UZIVATEL_KONTEJNERU="$(id -u):$(id -g)"
fi
set +e
timeout "$LIMIT_S" docker compose run --rm --no-deps -T --user "$UZIVATEL_KONTEJNERU" -v "$PWD/$ADR:/vypis" \
  -v "$PWD/$SOUHRNY:/souhrn" chat \
  python -m eval.chat.chat_eval --sada "$SADA" --beta-z-prostredi --max-usd "$MAX_USD" --vypis "/vypis/$JMENO.jsonl" \
  --planovany --souhrn /souhrn/behy.jsonl --verze "$VERZE" \
  > "$ADR/$JMENO.log" 2>&1
KOD=$?
set -e

# běh, který souhrn nezapsal sám (časový limit, pád, chybějící kluby), dostane aspoň řádek o neúplném běhu
RADKU_PO=$(radku_souhrnu)
if [ "$RADKU_PO" -le "$RADKU_PRED" ]; then
  printf '{"datum": "%s", "sada": "%s", "verze": "%s", "kod": %d, "uplny": false, "vypis": "%s"}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$SADA" "$VERZE" "$KOD" "$JMENO.jsonl" >> "$SOUHRNY/behy.jsonl"
fi

SOUHRN=$(grep -E '^Hotovo:' "$ADR/$JMENO.log" | tail -n 1 || true)
# „Občas selhal: …“, „Občas selhal i minule: …“ a „Neúplný běh, nedoběhly: …“ z chat_eval, na jeden řádek
OBCAS=$(grep -E '^(Občas selhal|Neúplný běh, nedoběhly)' "$ADR/$JMENO.log" | tr '\n' ' ' || true)
case "$KOD" in
  0) if [ -n "$OBCAS" ]; then STAV="prošel, ale některý scénář občas selhal (přečtěte odpovědi ve výpisu)"; else STAV="prošel"; fi ;;
  1) STAV="SELHÁNÍ kontrol" ;;
  124) STAV="nedoběhl do ${LIMIT_S} s (neúplný běh)" ;;
  *) STAV="neúplný běh (kód $KOD)" ;;
esac
ohlas "Eval chatu ($SADA) $STAV. ${SOUHRN:-Souhrn chybí, viz log.} ${OBCAS}Výpis: docker/$ADR/$JMENO.log a .jsonl"

find "$ADR" -maxdepth 1 -type f \( -name "*.log" -o -name "*.jsonl" \) -mtime +"$UCHOVAT" -delete
exit "$KOD"
