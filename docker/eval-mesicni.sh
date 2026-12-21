#!/usr/bin/env bash
# Měsíční eval chatu nad celou sadou scénářů (#271): pustí docker/eval-planovany.sh se sadou vse (všechny scénáře,
# které jdou ověřit proti provozní službě; scénáře mimo_provoz se vynechají). Chat nevypíná, výsledek uloží a ohlásí
# stejně jako týdenní běh zrcadel, souhrn připojí do docker/eval-souhrny/behy.jsonl.
#
# Rozpočet: běh se nespustí, když v docker/.env chybí vlastní rozpočet evalu CHAT_EVAL_ROZPOCET_DEN_USD nebo je
# menší než strop běhu (jinak by eval ubíral z limitů čtenářů, nebo skončil v půli). Strop 1.5 USD nechává
# z denního rozpočtu 2 USD místo na kouřový eval při nasazení téhož dne.
# Čas: první neděle v měsíci ve 4:00, tedy jiný den než týdenní běh zrcadel (pondělí) a až po noční záloze a úklidu
# chatu; kdyby se dva běhy přesto potkaly, druhý se nespustí (zámek v eval-planovany.sh). Řádek do crontabu (cron spojuje den
# v měsíci a den v týdnu spojkou „nebo“, proto test dne v příkazu; % se v crontabu píše se zpětným lomítkem):
#   0 4 1-7 * * [ "$(date +\%u)" = 7 ] && ~/hlidac-zakonu/docker/eval-mesicni.sh >> ~/eval-planovany.log 2>&1
# První běh pusťte ručně a projděte výpis: scénáře ověřují fakta platná k datu v poli „rucne“ a data se mění.
#
# Proměnné jako u eval-planovany.sh; výchozí hodnoty tady: EVAL_MAX_USD 1.5, EVAL_TIMEOUT_S 5400.
set -euo pipefail
export EVAL_SADA=vse
export EVAL_MAX_USD=${EVAL_MAX_USD:-1.5}
export EVAL_TIMEOUT_S=${EVAL_TIMEOUT_S:-5400}
export EVAL_VYZADUJ_ROZPOCET=${EVAL_VYZADUJ_ROZPOCET:-1}
exec "$(dirname "$0")/eval-planovany.sh"
