# Reels (hlidac_reels)

Krátká videa z hlavních nálezů Hlídače zákonů na Facebook, Instagram a Threads. Video se vyrenderuje lokálně,
na serveru se zařadí do fronty a člověk ho v Telegramu schválí. Teprve potom ho bot zveřejní.

- `reels-enqueue`: zkontroluje video (ffprobe), zkopíruje ho do `/media/videos/` a zařadí do fronty (tabulka v PostgreSQL webu).
- `reels-bot`: pošle čekající video do Telegramu ke schválení, po schválení ho zveřejní na FB, IG a Threads (když je nastavené) a výsledek ohlásí.
- `reels-threads-backfill --id N`: doplní na Threads položku, která už vyšla jen na FB a IG (viz Threads níže).
- Render (`render.py`, Playwright a numpy) do kontejneru nepatří, běží lokálně: `pip install -e ".[render,dev]"`.

## Kontejner

Služba `reels` v `docker/docker-compose.yml` (obraz z `reels/Dockerfile`, výchozí příkaz `reels-bot`).
Data jsou ve volume `reelsmedia`, v kontejneru `/media`:

- `videos/`: videa ve frontě (název = sha256 obsahu),
- `public/`: dočasná veřejná kopie pod náhodným tokenem, jen po dobu publikace na Instagram a Threads. Obě sítě si video
  stahuje sám z veřejné adresy, proto web připojuje stejný volume jen pro čtení a vydává
  `https://cosepece.cz/reels-media/<token>.mp4` (jen soubory `*.mp4`, bez výpisu složky). Po publikaci se kopie smaže;
  `Cache-Control: no-store` brání tomu, aby ji CDN vydávala i potom.

Volume `reelsmedia` musí vytvořit compose prázdný: Docker do něj při prvním připojení zkopíruje `/media` z obrazu
i s vlastníkem (uid 10001). Předem vytvořený nebo rootem naplněný volume zápis bota rozbije.
Před prvním `docker/redeploy.sh` s touto službou musí být proměnné `META_*` a `REELS_*` v `docker/.env`,
jinak kontejner `reels` skončí chybou a stále se restartuje.

## Proměnné prostředí

Hodnoty patří jen do `docker/.env` na serveru (vzor `docker/.env.example`), nikdy do gitu.

| Proměnná | Význam |
|---|---|
| `META_SYSTEM_TOKEN` | systémový token Meta (Business portfolio) s oprávněními stránky a Instagramu |
| `META_PAGE_ID` | id stránky na Facebooku |
| `META_IG_USER_ID` | id účtu Instagram |
| `META_GRAPH_VERSION` | verze Graph API, výchozí `v23.0` |
| `META_IG_AI_LABEL` | `0` vypne štítek „AI info“ na IG (`is_ai_generated`), výchozí zapnuto |
| `REELS_C2PA_CERT`, `REELS_C2PA_KEY` | jen na PC s generátorem: řetěz certifikátů a klíč (PEM) pro podpis C2PA ve videu; bez nich jen XMP |
| `REELS_TELEGRAM_TOKEN` | token Telegram bota |
| `REELS_TELEGRAM_CHAT_ID` | id soukromého chatu vlastníka s botem (číslo); skupina ne, tam by Schválit mohl zmáčknout kdokoli z členů |
| `REELS_PUBLIC_BASE` | veřejná adresa složky s kopiemi, výchozí `https://cosepece.cz/reels-media` |
| `REELS_MEDIA_DIR` | složka s daty, v kontejneru `/media` |
| `THREADS_USER_ID` | id účtu Threads; prázdné = Threads vypnuté, bot publikuje jen na FB a IG |
| `THREADS_TOKEN` | počáteční dlouhodobý token Threads, bot si ho při prvním startu uloží do databáze |
| `THREADS_GRAPH_VERSION` | verze Threads API, výchozí `v1.0` |
| `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPASSWORD` | databáze webu (nastaví compose), lokálně stačí `DATABASE_URL` |

Bez povinných proměnných bot skončí s chybou a vypíše, které chybí (hodnoty nevypisuje).

## Zařazení videa do fronty

Video a text popisku musí být uvnitř kontejneru, například přes `docker compose cp`:

```bash
cd ~/hlidac-zakonu
docker compose -f docker/docker-compose.yml cp reel.mp4 reels:/tmp/reel.mp4
docker compose -f docker/docker-compose.yml cp popisek.txt reels:/tmp/popisek.txt
docker compose -f docker/docker-compose.yml exec reels \
  reels-enqueue --video /tmp/reel.mp4 --caption-file /tmp/popisek.txt --ct 221 --format v3
```

`--ct` (číslo sněmovního tisku) a `--format` (označení formátu videa) jsou nepovinné údaje pro přehled ve frontě. Stejné video (stejný sha256) se do fronty
nezařadí dvakrát. `docker compose cp` ukládá soubory jako root, uživatel `app` je musí umět číst (práva aspoň 0644).
Po zařazení je smaž: `docker compose -f docker/docker-compose.yml exec -u root reels rm /tmp/reel.mp4 /tmp/popisek.txt`.

Volitelné video na šířku (16:9, H.264 + AAC, 3–90 s, do 50 MB) pro Threads: `reels-enqueue ... --video-landscape /tmp/reel-sirka.mp4`.
Doplnit nebo vyměnit ho u položky, která je ještě `queued` nebo `pending`, jde příkazem
`reels-add-landscape --id N --video /tmp/reel-sirka.mp4` (video na šířku, které už ve frontě je, se odmítne).

## Telegram

Bot posílá do nastaveného chatu video ke schválení s popiskem a tlačítky:

- **Schválit**: zveřejní video na FB, IG a Threads a pošle odkazy (řádek za každou síť),
- **Upravit popisek**: nový text se pošle jako odpověď na zprávu (funguje i odpověď přímo na video nebo náhled),
- **Zamítnout**: video se nezveřejní,
- **Zkusit znovu**: u položky, jejíž publikace selhala nebo skončila nejistě (nejdřív dohledá, co už na sítích je).
  Dohledání porovná prvních 80 znaků popisku a čas od odeslání ke schválení.
  Když selže jen Threads, FB a IG zůstanou zveřejněné a Zkusit znovu zkusí jen Threads.

Příkazy:

- `/fronta`: přehled po oddílech (co na co čeká, u odložených a `held` kdy a proč), k čekajícím znovu náhled
  s tlačítky, k neúspěšným tlačítko Zkusit znovu, pod přehledem tlačítko „Poslat tlačítka znovu“ (obnoví ztracená
  tlačítka), schválené čekající na restart a zveřejňování starší 15 minut jen vypíše,
- `/dalsi`: pošle další video ze fronty ke schválení.

Nově zařazené video bot pošle sám do minuty. Video, které Telegram odmítne (např. přes 50 MB) nebo jehož soubor chybí,
vyřadí (stav rejected) a ohlásí. Zprávy z jiných chatů bot ignoruje.

### Zadání a události (F3, F5)

- Vyžádané zadání bez autopilota má jednu stavovou zprávu „Zadání #N · …“, kterou bot přepisuje (`editMessageText`,
  `reel_state` `job_status:<id>`): přijato, fáze generování, hotovo. Tlačítko Zrušit (`jobcancel:<id>`), příkaz `/zrus <číslo>`.
- Selhání vyžádaného zadání: zpráva s důvodem, Zkusit znovu (`jobretry:<id>`, jen jednou na úlohu, `job_retried:<id>`,
  ne pro úlohu starší 30 dní) a Zahodit. Selhání a vypršení automatických úloh (`fresh`) jen v denním souhrnu.
- Události jsou v tabulce `reel_events` (`kind`, `detail` JSON, `urgency` 0 historie / 1 hned / 2 souhrn, `dedupe`,
  `notified_at` až po odeslání). Zapisuje je PHP při přechodu úlohy i bot; bot je posílá každých 60 s v pořadí `id`
  (`maybe_events`), po výpadku delším než 6 h sloučené do jedné zprávy. Druhy: `accepted`, `claimed`, `stage`,
  `waiting`, `requeued`, `lease`, `done`, `failed`, `expired`, `worker_paused`, `worker_resumed`, `silent`, `cancelled`.
- Pozastavení PC jedna zpráva, obnovení jedna zpráva. Propadlé vydání vyžádané úlohy: „PC neodpovídá od HH:MM“.
- `/fronta` má sekce Generuje se (fáze, stáří) a Ve frontě zadání (důvod čekání, další pokus) a řádek PC; po 30 min
  bez heartbeatu „PC neodpovídá od …“ (u pauzy až po `until + 30 min`). Dlouhý přehled se ořezává od Hotových,
  Problémy a řádek PC zůstanou.
- Zpráva sady uvádí nevzniklé varianty a vadné video na šířku (`set_warnings:<set_id>`). Připomínka nedotčené
  automatické sady po 12 h přijde jako zpráva sady s Vybrat/Hotovo. Vícedílný náhled si pamatuje odeslané části
  (`preview_sent:<id>`). `/pn` ukazuje klub za jménem autora.
- Živost bota: `reel_state.bot_seen_at` po každém průchodu smyčky bez výjimky (nejvýš 1× za 60 s); hodinová
  synchronizace pošle při stáří nad 15 min událost do Sentry.
- Úklid (`uklid.py`, hodinově): klíče `reel_state` u položek, sad a úloh v konečném stavu starších 30 dní,
  `reel_events` starší 90 dní (neodeslané urgency 1/2 zůstávají), složky zrušených úloh bez manifestu po 1 dni.

## Threads

Threads je volitelné: bez `THREADS_USER_ID` bot publikuje jen na FB a IG a o Threads nepíše. S ním ukáže náhled
i blok „Threads:“ s přesným textem a po zveřejnění řádek Threads. Když Threads selže (třeba chybí nebo neplatí token),
položka skončí `failed` s FB a IG venku, výsledek napíše „Threads: nepublikováno – důvod“ a nabídne Zkusit znovu.
Po prvním startu se zapnutým Threads pošle bot čekajícím položkám nový náhled (i s textem pro Threads) a starému
vezme tlačítka, aby Schválit nezveřejnil text, který vlastník neviděl (`reel_state.preview_has_threads`). Totéž
(nový náhled, starý bez tlačítek) dělá `/fronta`.

**Text pro Threads** (limit 500 znaků): první odstavec popisku (do prázdného řádku), zkrácený na celou větu do 440 znaků
(když věta nestačí, na slovo a „…“), za ním `Celý rozbor: https://cosepece.cz/tisk/N` (bez čísla tisku jen
`https://cosepece.cz`). FB a IG dostávají celý popisek beze změny. Úprava popisku změní i text pro Threads.

**Token:** dlouhodobý uživatelský token účtu Threads (60 dní) z jednorázového přihlášení OAuth. Do `docker/.env` patří
`THREADS_USER_ID` a `THREADS_TOKEN`; bot si token při prvním startu uloží do tabulky `reel_state` (`threads_token`)
a dál používá jen ten. Jednou denně zkontroluje stáří a token starší než 7 dní prodlouží (`th_refresh_token`).
Když prodloužení selže, platí dosavadní token, bot pošle do Telegramu jednu zprávu a zkusí to další den.
Token se nevypisuje do logu ani do zpráv. Nový token (třeba po vypršení) se nasadí smazáním uloženého
a restartem bota s novým `THREADS_TOKEN`:

```bash
docker compose -f docker/docker-compose.yml exec db \
  psql -U hlidac -d hlidac -c "DELETE FROM reel_state WHERE key LIKE 'threads_token%'"
docker compose -f docker/docker-compose.yml up -d reels
```

**Doplnění starších videí:** položku, která vyšla jen na FB a IG (stav `published` bez Threads), doplní

```bash
docker compose -f docker/docker-compose.yml exec reels reels-threads-backfill --id N
```

Příkaz nejdřív dohledá, zda příspěvek na Threads už není (prvních 80 znaků textu, od času zveřejnění), a když je,
jen uloží jeho id. Jinak video zveřejní jen na Threads přes dočasnou veřejnou kopii a vypíše odkaz. FB a IG se nedotkne
a stav položky nemění. Jiný stav, položka už na Threads nebo chybějící `THREADS_USER_ID` či token = chyba s kódem 1. Dvě souběžná spuštění pro stejnou položku
nehrozí: příkaz drží zámek v PostgreSQL (`pg_try_advisory_lock`), druhé skončí „backfill už běží“.

## Generátor Reels (worker na PC)

Sady variant k tiskům generuje `reels-worker` na počítači s přihlášeným Claude Code (předplatné, žádný API klíč).
Server mu jen vydává úlohy a přebírá výsledky, sám nic negeneruje.

Postup jedné úlohy: heartbeat → `claim` (úloha s kartou tisku) → `generate()` (`claude -p` napíše 3 varianty, render
v2/v3, kontrola videa) → nahrání platných videí (`PUT`, každé nejvýš 30 MB; větší varianta vypadne) → `result`.
Sada s 1–3 platnými variantami projde (i jediná platná se pošle), bez platné varianty worker nahlásí `fail`.
Nevzniklé varianty jdou v `result` jako `skipped: [{n, format, errors}]`: server je zapíše do manifestu a jako
poznámku do `reel_jobs.error` (úloha je přesto `done`). Úloha autopilota (`autopilot` v claimu, z `/pn`) má jen
2 varianty: v2 a v3 `pn`. Úloha s jedním PN má jedinou variantu podle scénáře ze serveru (`pribeh`, `predpo`,
`priklad`, `stopa`; viz Příběh jednoho PN a Kotva a panel níže, ručně i s autopilotem). Bez úlohy nebo po chybě sítě čeká
5 minut. Worker zpracuje vždy jen jednu úlohu a druhá instance (třeba naplánovaná úloha plus ruční spuštění) hned
skončí se zprávou (zámek `worker.lock` v pracovní složce).

Ke každé platné variantě vyrenderuje generátor i video na šířku 16:9 (šablony s `landscape.css`, soubor `…-sirka.mp4`,
kontrola `media.validate(..., "landscape")`), worker ho nahraje jako `PUT ?action=video&orientation=landscape`
(před videem na výšku, stejný limit 30 MB) a bot ho při převzetí sady uloží do `video_landscape_path`, takže Threads
dostane šířku. Vadná nebo chybějící šířka variantu nevyřadí, jen se zaloguje; `reels-generate --no-landscape` ji vypne.

**Citace a autorství (`hlidac_reels/attribution.py`):**

- Osoby jen strukturovaně (R8): volný text nesmí jmenovat osobu; výjimka je autor PN nebo předkladatel celým jménem se značkou „a N dalších“ podle serveru a řečník v úvodu projevu s `citace_projevu`. Za jméno se bere slovo s velkým písmenem mimo začátek věty, které není zkratka, instituce, místo ani dokument.
- Výrok se osobě nepřisuzuje. Sloveso mluvení nebo hodnocení smí jen s dokumentem či institucí jako podmětem na začátku věty a bez osoby ve větě. Kontrola odmítne sloveso mluvení u osoby, role nebo klubu („Novák řekl“, „opozice
  tvrdí“; R1), „podle X“ u osoby (R2), „Jméno: …“ (R3), uvozovky, které nejsou doslovnou citací dokumentu z karty
  (R4), a motiv („obešli“, „potichu“, „vláda chce“; R7). Text z projevu jen ve tvaru „V projevu J. Nováka 12. 11.
  zaznělo: „…““ nebo „…, že …“ s položkou v poli karty `citace_projevu` (`klic`, `recnik`, `datum`, `url`
  stenozáznamu, `autorizovano`, `doslovne`, `text`; R5), ne v titulku, háčku ani v prvním odstavci popisku (R6).
- U navrhovatelů vždy „a N dalších“: `pn_autor[].spolu` (spolupodepsaní z hlavičky textu PN, server
  `Proposers::pnCosigners`; null = nejde určit, pak „podle evidence psp.cz“) a `predkladatel.vice` / `dalsi` /
  `dalsi_text` u poslaneckého návrhu. Normalizace značku za celé jméno v popisku doplní, `kdo` (v3, příběh) skládá
  z předkladatele ze serveru, `spolu` bere jen ze serveru, zdroj bodu rozpravy skládá z `recnik` a `datum`
  („projev: A. Schillerová · 13. 10.“), maže `predkladatel.citace` a `pribeh.vysledek.stanoviska` od modelu
  (stanovisko garančního výboru doplní ze serveru).
- Popisek videa z rozboru AI (v2, `pn.top`, znaky a dopad AI) musí obsahovat „AI“; „přílepek“ nebo „závažnost“
  v prvním odstavci jen s „AI“ v témže odstavci.
- Kontrola běží nad kartou, popiskem i texty pro Threads a X (`caption.threads_text`, `x_text`: useknutá citace
  nebo značka je chyba). Chyba jde do opravného běhu, nic se strojově nepřepisuje.
- Jednorázový průchod frontou: `reels-audit-atribuce` (čekající položky), `--vse` i zveřejněná videa; nic nemění.

**Kontrola a oprava variant (generátor):**

- Před kontrolou projde karta a popisek normalizací (`generator/normalize.py`): `hook.big` zapsané jako „číslo + jednotka“
  se rozdělí na číslo a jednotku, body formátu `zmena` bez citace se vynechají (jen když aspoň jeden bod citaci má),
  popisku bez závěrečné věty se věta doplní. Fakta se nemění. Každý zásah je věta v `variant-N/normalize.json`
  (prázdný seznam = bez zásahu) a upravená karta se zapíše zpět do `card.json`.
- Chyba rozvržení říká, o kolik pixelů a které pole přetéká (`přetéká o N px`, např. `title 120 znaků`). Šablona v3
  vměstná i dlouhou částku a jméno v háčku: jednotka se zalomí pod číslo a `fit()` zmenšuje podtitulek a meta
  (`hk-sub`, `hk-meta`), případně je zkrátí na celá slova, aniž by vznikla chyba rozvržení.
- `claude -p` vrací druh běhu (`ClaudeRun.kind`): `ok`, `env` (nenulový kód nebo `is_error`, třeba vyčerpaný limit
  předplatného) a `timeout`. Chyba prostředí bez jakéhokoli zápisu vyhodí `EnvError` a opravu nespustí. Běh, který
  vadnou variantu nezměnil (otisk `card.json` a `caption.txt`), dostane chybu „běh modelu nic nezapsal“.
- Stav úlohy je v `<out>/state.json` (stav variant `chybi|vadna|platna|vyrenderovana`, otisk vstupu a verzí promptů,
  počet běhů modelu). Opakované spuštění nad stejnou složkou pokračuje: hotová videa se nerenderují znovu, platné
  varianty se jen vyrenderují. Jiný vstup nebo prompt začne od nuly. „Stejný vstup“ je stejná karta z webu (bez `data_date`), takže hodinová synchronizace dat, která kartu změní, spustí úlohu znovu od nuly. Rozpočet je 4 běhy modelu na úlohu (generování
  plus nejvýš 3 cílené opravy jen vadných variant, s doslovnými chybami); běh přerušený chybou prostředí se nepočítá.
  Hotové platné varianty se renderují hned, takže je pozdější chyba prostředí nezahodí.
- Video k PN bez textu PN a úloha autopilota dostanou jen formát `pn`, sada má pak 2 varianty (neplatí pro úlohu
  s jedním PN, ta dostane `pribeh`, viz níže).

**Worker při chybě a výpadku:**

- Před každým claimem `check_tools` ověří `claude`, Chromium Playwrightu, `ffmpeg`, `ffprobe` a soubor `--mcp-config`;
  chybí-li něco, loguje chybu a úlohy nebere (čeká 5 minut).
- `EnvError` nahlásí úlohu jako `fail` („prostředí: …“) a worker se pozastaví, aby nespálil frontu (každý `fail`
  stojí úloze jeden z 3 pokusů). Odstup před sondou je 15 min, 1 h, pak 3 h. Sonda je krátké `claude -p` („odpověz OK“,
  bez nástrojů, timeout 120 s); po úspěchu worker pokračuje claimem, po neúspěchu čeká o stupeň déle. Heartbeat
  posílá i při pozastavení, na začátku každé smyčky (tedy jednou za krok pauzy).
- Nahrání videa (na výšku i na šířku) a `result` se při výpadku (chyba sítě, odpověď ≥ 500) opakují po 1, 5 a 15 minutách,
  4xx včetně 409 ne. Šířka po vyčerpání pokusů jen varuje, výška úlohu ukončí.

```bash
pip install -e ".[render]"
reels-worker --env <soubor .env> --root <pracovní složka> --mcp-config <mcp.json> [--once]
```

| Volba | Význam |
|---|---|
| `--env` | soubor `KEY=VALUE` mimo repo: `REELS_API_URL` (adresa `reels_api.php`, jen https), `REELS_WORKER_TOKEN`, volitelně `REELS_MODEL` (jinak výchozí model generátoru) a `REELS_X_DIR` (složka `Pro X`, viz Reels na X) |
| `--root` | pracovní složka: podsložka na úlohu, `worker.lock`, `worker.log` |
| `--mcp-config` | JSON s MCP serverem cosepece pro `claude -p` (mimo repo) |
| `--once` | jeden průchod bez čekání, na zkoušku |

**Web (`reels_api.php`, `app/ReelsApi.php`):** v `config.php` klíč `reels`:

- `worker_token`: stejný token jako `REELS_WORKER_TOKEN` workeru (hlavička `X-Hlidac-Token`). Prázdný nebo `ZMENTE…`
  = rozhraní vypnuté (403). Token umí jen `claim`, `video`, `result`, `fail` a `heartbeat`.
- `inbox_dir`: mezisložka, kam web ukládá videa a `manifest.json` (v kontejneru `/srv/reels-inbox`). Když chybí nebo
  do ní nejde zapisovat, `claim` úlohu nevydá a vrátí 500.

Mezisložka je volume `reelsinbox`: web do něj zapisuje, služba `reels` ho čte (`REELS_INBOX_DIR`, v kontejneru
`/inbox`) a po převzetí sady složku úlohy maže. Bot bere jen složky s `manifest.json`, který web zapíše jako poslední.

**Příkazy bota:**

- `/video <číslo tisku> [cesta|pn|zmena|rozprava]`: ruční zadání (formát je jen nápověda pro generátor),
- `/vyber`: tisk vybere automatika z hlavních nálezů (nikdy formát `rozprava`),
- `/pn`: video k vybraným pozměňovacím návrhům (ruční úloha, viz níže),
- `/autopilot on|off` (bez argumentu stav): zveřejňování videí z `/pn` bez schválení (viz Autopilot níže, výchozí vypnuto),
- `/fronta`: kromě položek ke schválení i zadání ve frontě (u úloh k PN i čísla PN) a kdy bylo PC naposledy vidět,
- `/stav`: stav dat (viz Hlídání dat níže).

**Video k PN (`/pn`):**

- `/pn` bez čísla: PN podané za posledních 48 h (podle `pn.cas`), nejvýš 10, nejnovější první, s autorem, časem
  a titulkem rozboru AI. U každého tlačítko „Video k PN N“, při dvou a víc PN navíc „Všechny zvlášť (N videí)“
  (`pnall:`): ke každému PN seznamu samostatná úloha, jako `/pn 2376 2377`. Jedno společné video jen příkazem,
- Tlačítko „Video k PN“ a „Všechny zvlášť“ jen u PN se shrnutím AI (titulek rozboru); `/pn <číslo>` k PN bez shrnutí
  zadání nezaloží a odkáže na `/pnnew`,
- `/pnnew [dní]`: seznam za poslední 4 dny (po víkendu s vynechaným pátkem nic neuteče), `/pnnew 7` za 7 dní (1–14), jen PN se shrnutím AI a bez videa (ostatní jen počtem na konci) (ne v běžícím zadání ani v hotové sadě, ze které nezůstalo jen
  zamítnuté, propadlé či stažené; selhané a zrušené zadání video nemá),
- `/pn 2376`: úloha k jednomu PN; `/pn 2376 2377 2378`: tři samostatné úlohy (každá vlastní sada),
- `/pn 2376+2377`: jedno video o obou PN; všechny musí patřit k jednomu tisku, nejvýš 5,
- neznámý PN (ještě nedorazil synchronizací) i kombinaci PN z různých tisků bot odmítne s vysvětlením,
- druh dokumentu PN (po pojistce, `hlidac_reels/pn_kind.py`, port `PnKind::verify`): stažený, bez textu a doplnění
  → `/pn` video nedělá (`PN_SKIP_KINDS`, odmítne se celé zadání, dřív než chybějící shrnutí AI); oprava, nejasný
  a legislativní stopa → úloha bez autopilota s poznámkou „PN N – <druh>: půjde ke schválení“ (`PN_MANUAL_KINDS`).
  Stopa jen samostatně (`PN_ALONE_KINDS`): `/pn` se stopou spolu s jinými PN se odmítne celé.
  `/pnnew` PN bez videa nevypisuje, ukáže jen jejich počet; `/pn` bez čísla je vypíše se štítkem a bez tlačítka.
  Zpráva sady má řádek „Druh: …“.
- `/pn 2376 pribeh|predpo|priklad`: video jednoho PN ve zvoleném scénáři (slovo jen na konci, velikost písmen nevadí;
  jiné slovo nebo slovo s diakritikou = nápověda). Scénář jde do `reel_jobs.format_hint`; server ho v claimu použije,
  když má data, jinak vybere sám a v důvodu napíše „vynucený scénář X nemá data“. U víc PN bot odpoví „Scénář jde
  zvolit jen u jednoho PN.“ Legislativní stopa má vždy formát `stopa`: jiný scénář bot odmítne, `/pn N stopa` u stopy
  = `/pn N`, u jiného druhu odmítnutí. Druh bez videa má přednost, kontrola scénáře běží před kontrolou shrnutí AI.

Úloha je ruční (`manual`, denní limit sad se jí netýká), tisk se vezme z tabulky `pn` a čísla PN se uloží seřazená
do `reel_jobs.focus_pn` (NULL = celý tisk). `claim` je vrátí jako `focus_pn` a k nim `focus_pn_info` (autor, čas,
titulek AI, odkaz na psp.cz). Generátor zapíše `podklady/zadani.md` a vezme pevně formáty v3 `pn` a `zmena` (formát
`cesta` ani `rozprava` o obsahu PN nevypráví a `/pn` formát nezadává). Návody staví hlavní fakt, titulek a háček
všech variant na zadaných PN, tisk je jen kontext; kontrola vyřadí variantu, jejíž karta nebo popisek číslo žádného
zadaného PN nezmíní. Ručně: `reels-generate … --pn 2376,2377`.

**Příběh jednoho PN (formát `pribeh`, šablona `template_pn_v1`):** úloha s právě jedním PN (`/pn 2376`, tlačítko
„Video k PN“, „Všechny zvlášť“ i tlačítka `/pnnew`, ručně i s autopilotem) dostane místo v2 + v3 jedinou variantu
`n = 1` s šablonou `template_pn_v1`, na výšku i na šířku (`formats.story_variant`). Podmínky: server u PN posílá
ve `focus_pn_info` klíč `vysledek` (i `null`; starší server ho nemá a `template_pn_v1` by odmítl) a PN má text
(`has_text`, příběh stojí na doslovné citaci). Jinak a u společného videa víc PN (`/pn 2376+2377`) zůstává v2 + v3.
Server od F3 posílá scénář (`scenar`, viz Kotva a panel níže): `pribeh` je pak jeden z možných scénářů a záloha
ostatních.
- `vysledek` = výsledek PN ve 3. čtení z `pn_vysledek` (`app/PnOutcome.php`): `{stav, pismena, stanovisko,
  hlasovani: [{cislo, schuze, datum, vysledek prijato|zamitnuto, pro, proti, zdrzel, nehlasoval, pismeno, varianta,
  url_psp, kluby: [{klub, pro, proti, zdrzel}]}]}`, bez výsledku `null`. Zadání `zadani.md` ho modelu vypíše.
- Návod `generator/prompts/pribeh.md`, vzory karty `generator/examples/pribeh-<ct>.json` (`podklady/vzor-pribeh.json`).
- Normalizace: `pribeh.vysledek` platí ze serveru (stav, hlasování s počty, kluby a odkazem; od modelu zůstane `o_cem`
  u stejného čísla hlasování, `text` jen ke stejnému stavu); bez výsledku ze serveru zůstane nejvýš „čeká“, `neurceno`
  vypadne. Znaky bez zdroje vypadnou, znak `typ: ai` dostane `ai: true`.
- Kontrola (autopilot zveřejní bez schválení): `pribeh.cislo` = zadaný PN, autor, `co` s citací, zdrojem a `po`,
  znaky se zdrojem a hodnocení AI se štítkem, verdikt přijat / zamítnut / zčásti jen s hlasováním s počty a odkazem
  `https://www.psp.cz/sqw/hlasy.sqw?g=…`, stav shodný se serverem, dopad bez štítku AI jen se zdrojem; dál jako u v3
  (důvody skóre, číslo PN v kartě i popisku, autor a klub v popisku, závěrečná věta, rozvržení).
- V otisku vstupu úlohy je i `pribeh.md` a výsledek ze serveru: po hlasování úloha začne znovu. Telegram formát
  píše jako „příběh PN“, autopilot hlásí „varianta pribeh (příběh PN)“.

**Kotva a panel (šablona `template_pn_v2`, formáty `stopa`, `predpo`, `priklad`, `prehled`):** kotva s číslem PN,
titulkem a autorem je v úvodu velká uprostřed, ve 3. s se zmenší nahoru a od 4. s se nemění; pod ní se střídají
panely (nadpis a nejvýš 3 kroky, délka `max(7, 1,5 + slova / 2,8 + 0,6 × kroky)` s, strop 12 s), průběh a patka.
Video 15–45 s, na výšku i na šířku, rozhraní šablony stejné jako u ostatních (`loadCard`, `fit`, `seek`, …).
Server přijme `template_pn_v2` jen s formátem z tohoto výčtu (`ReelsApi`, `inbox._check_variant`); úloha druhu
`stopa` (`reel_jobs.druh_dokumentu`) přijme jen `template_pn_v2` ve formátu `stopa` (starší worker by ke stopě
vyrobil příběh PN).
- **`stopa` (legislativní stopa):** dokument vedený jako PN, který text zákona nemění, jen doplňuje odůvodnění jiného
  PN údajem, od koho přišel podnět. Úloha s jedním PN druhu `stopa` dostane formát `stopa`, když server u PN pošle
  klíč `k_pn` (cílový PN: číslo, stav, text změn) a `text_dokumentu` (oba texty nejvýš 20 000 znaků,
  `ReelJobs::TEXT_MAX`); `k_pn` null nebo cílový PN bez textu změn = chyba dat, úloha skončí bez běhu modelu (nikdy
  `pribeh`), starší server bez klíče = postaru. Panely: co je to za dokument (pevné věty a věta o zákonu o regulaci
  lobbování), ke kterému návrhu patří (shrnutí AI, doslovná citace cílového PN, stav), co dokument uvádí (doslovné
  části věty o podnětu, fyzická osoba vynechaná „[…]“; bez dvou subjektů s právní formou obecný text bez jmen).
  Video nic nehodnotí: `reasons = []`, `score = 0`, bez razítek a červené. Návod `generator/prompts/stopa.md`,
  vzor `generator/examples/stopa-9775.json` (syntetický), fixtures `tests/fixtures/stopa-pn-9775*.json`.
  Kontrola (`validate._stopa_block`): titulek ≤ 60 znaků, `k_pn.co_meni` ≤ 110, citace doslova proti textu, části
  citace podnětu v textu po sobě v téže větě (vynechané místo nejvýš 6 slov, bez záporu a firmy), firma jen
  v doslovné citaci s oběma subjekty (ne v titulku, perexu, `co_meni`, prvním odstavci popisku ani hashtagu; názvy
  firem z částí citace a z věty podnětu, ne z nadpisu), bez počtu dní, „pozdě“, „dodatečně“ a slov „lobb…“ mimo
  pevnou větu o zákonu. Normalizace ponechá v kartě jen pole schématu stopy. Vynechávka „[…]“ v citaci popisku
  projde, když citace i s ní stojí v dokumentu celá, jinak jen na předělu dokumentu.
- **Scénář videa k jednomu PN (F3, `app/ReelScenario.php`):** server ho vybere při `claim` a pošle `scenar`
  a `scenar_duvod` (null u víc PN, celého tisku a druhu bez videa). Kandidáti: `stopa` → `stopa`; `nejasny`,
  `oprava` → `pribeh`; `dodatek`, `stazeny`, `bez_textu` → žádný; `bezny` → `predpo` (vysvětlení v praxi typu
  věcná změna, vypuštění části návrhu nebo technická úprava se stavem před, po a citací; PN do 6 000 znaků bez
  příznaku `large`), `priklad` (modelový příklad, koho se týká, citace) a vždy `pribeh`. Procedurální nález (příznak
  `other_laws`, `large`, `retro`, `deadline`, `retro_deadline` nebo závažnost AI ≥ 5) začíná `pribeh`, jinak
  `predpo`. Střídání: ne dvakrát po sobě stejný scénář, u téhož tisku jiný než poslední 2. Další vydání téže úlohy
  drží scénář, dokud je kandidátem. `predpo` a `priklad` server nabídne jen workeru, který je ohlásí
  (`claim&scenare=predpo,priklad`, `formats.WORKER_SCENARIOS`); worker se starším serverem bez `scenar` volí
  postaru. Položky `focus_pn_info` nesou `v_praxi` (zobrazované vysvětlení v praxi, jinak null) a `priznaky`
  (signály pravidel z textu PN, prázdné `{}`; `other_laws` jen zákony, které jako přílepek počítá skóre: bez zákonů
  měněných samotným návrhem a nic, když rozbor AI potvrdil souvislost). Nasazení: nejdřív migrace `scenar`, `scenar_duvod`, `scenar_tried`
  (`schema_reels.sql`, migruje bot při startu) a kontrola sloupců, pak kód serveru, nakonec worker.
- `fail` s `kind` `scenar_data` (scénáři chybí data): server zkusí další scénář bez odkladu a pokus nespotřebuje;
  nejvýš 2 náhrady, `pribeh` a `stopa` skončí `failed` (`data`). Generátor u `stopa`, `predpo` a `priklad` skončí
  po prvním opravném běhu, když zbyly jen chyby `data:` (`GenResult.data_only`): chybí vysvětlení v praxi nebo jeho
  pole (zjistí se před během modelu), citace mimo ověřené citace vysvětlení, stav před nebo po nad 90 znaků,
  přetečení textu v šabloně. Worker pošle `scenar_data` jen u úlohy se `scenar` z claimu, jinak `content`.
- **`predpo` (co by se změnilo):** panely změna (stav před a po, rozdíl, doslovná citace se zdrojem), v praxi
  (shrnutí AI, štítky „koho se týká“), jak dopadl (verdikt s pruhem hlasování jen s doloženým hlasováním, jinak
  text nerozhodujícího stavu; stanovisko výboru, fáze, znak „Mění i jiný zákon“). Model píše titulek, perex, stav
  před a po (≤ 90 znaků), rozdíl, citaci z ověřených citací vysvětlení, zdroj „PN N[, místo]“ a shrnutí (≤ 200
  znaků); popisky řádků, štítky, znak, výsledek a fázi doplní normalizace ze serveru. Návod
  `generator/prompts/predpo.md`, vzor `generator/examples/predpo-1796.json`, fixtures `tests/fixtures/predpo-pn-*.json`.
- **`priklad` (pozměňovák na příkladu):** panely koho se týká (štítky, věta se štítkem AI), modelový příklad (2–3
  věty se štítkem „příklad AI, ne skutečný případ“, čísla se slovem „například“, bez jmen firem, osob a míst),
  kde to v textu je (doslovná citace, stav). Popisek musí obsahovat „Modelový příklad od AI, ne skutečný případ:“.
  Návod `generator/prompts/priklad.md`, vzor `generator/examples/priklad-9702.json` (syntetický), fixture
  `tests/fixtures/priklad-pn-9702.json`. U `predpo` i `priklad` je stav PN jen ze serveru, rozhodnutý výsledek jen
  s doloženým hlasováním; video má kotvu 4 s, nejvýš 3 panely a závěr, celkem nejvýš 43 s.
- Telegram píše formáty česky (`messages.FORMAT_NAMES`: „legislativní stopa“, „co by se změnilo“, „pozměňovák
  na příkladu“, „přehled PN s kotvou“). Zprávy o položce nového formátu (`messages.NEW_FORMATS`) nesou řádek
  „🆕 NOVÝ FORMÁT: <název>“: zpráva sady, popisky videí, hlášení autopilota a hlášení, proč autopilot sadu
  nezveřejnil. Náhled popisku, výsledek zveřejnění a zpráva o neodeslané jednotce ho nemají. Zpráva sady má za
  řádkem „Druh: …“ řádek „Scénář: <scénář> – <důvod>“ (`reel_queue.scenar_duvod`, `messages.scenario_line`), např.
  „Scénář: predpo – věcná změna, poslední video bylo pribeh“; stavová zpráva zadání při náhradě scénáře „scénáři
  chybí data, server zkusí jiný“.
- **Vizuální styl šablony `template_pn_v2` (`zaklad`, `podpis`; majitel 2026-12-11):** `zaklad` je dosavadní
  vzhled, `podpis` přidá podpis značky podle posudku Fabla (`reels-iterace-2026-12/08`, doporučení 1–3): v úvodu
  zvětšené číslo PN s `pop` a `hit` a blikajícím čtverečkem rubriky, zvuk ke každému prvku panelu (45–60 událostí
  místo 20–27), červený závěr jako v `template_pn_v1` (červená stěrka přes posledních 0,2 s před závěrem s `whoosh`,
  celý snímek `#E4002B`, kotva zůstane na místě a ztmavne, logo padá po písmenech s `drop`) a „Hlídač zákonů“
  v patce. Délka videa, scény i kotva od 4. s jsou v obou stylech stejné. Styl vybírá server při `claim`
  (`ReelScenario::style`): u scénáře `stopa`, `predpo` nebo `priklad` opak stylu posledního videa šablony v2
  (střídání 50/50, celkem `pribeh` 50 %, v2 `zaklad` 25 %, v2 `podpis` 25 %), uložený styl drží jako scénář.
  Claim vrací `styl` (null mimo šablonu v2) a ukládá ho do `reel_jobs.styl`; `podpis` dostane jen worker, který
  ho ohlásí (`claim&styly=podpis`, `formats.WORKER_STYLES`), starší worker dostane `zaklad`. Worker předá styl
  do kontroly rozvržení a renderu jako `styl` karty (do `card.json` se nezapisuje); jiný styl při dalším vydání
  = nový render bez běhu modelu. Bot ho při převzetí sady uloží do `reel_queue.styl` (u šablony v2 bez stylu
  `zaklad`) a zpráva sady má pod řádkem „Scénář:“ řádek „Styl: <styl>“; `podpis` nese příznak „🆕 NOVÝ FORMÁT:
  styl podpis“ a jeho první video jde ke schválení i s autopilotem (`inbox.FIRST_MANUAL_STYLES`), dokud žádné
  nevyšlo. Testy šablony `tests/test_pn_v2_podpis.py` (červená a stěrka jen od stěrky do konce, pravidla
  `zaklad` dál v `test_pn_v2.py`). Nasazení: migrace `reel_jobs.styl`, `reel_queue.styl` (`schema_reels.sql`),
  pak server, nakonec worker.

Ze sady pošle bot všechny varianty a pod ně jednu zprávu s tlačítky Vybrat N a Hotovo, zbytek zamítnout. Vybrat N
pošle variantě vlastní náhled se Schválit / Upravit popisek / Zamítnout (jako samostatné video) a zpráva sady přijde
jen o její tlačítko, takže jde vybrat víc variant. Hotovo zamítne zbylé nevybrané varianty (před výběrem celou sadu);
starší zprávy sad s tlačítkem Zamítnout vše fungují stejně. Schválit ani úprava popisku nejde u nevybrané varianty,
odpověď na zprávu sady nemění žádnou. `/fronta` pošle znovu zprávu sady se zbylými variantami a náhledy vybraných.
Popisek videa, náhled a „Zveřejňuji…“ říkají, které video to je (číslo, sada, varianta) a o čem: název tisku a titulek
z karty (`messages.topic_text`). Náhled se Schválit je odpovědí na video, ťuknutí na citaci k němu v chatu skočí.
Během zveřejňování (asi 1,5 min) bot nové stisky tlačítek hned potvrdí hláškou a vyřídí je po něm ve stejném pořadí
(`Bot._answer_while_busy`: vlákno jen čte `getUpdates` bez posunu offsetu, na databázi nesahá).
Každá zpráva o zamítnutí (Zamítnout, Hotovo), vypršení lhůty nebo stažení sady vypíše, která videa to byla, a má
u každého tlačítko **Přesto schválit**. Stisk pošle znovu video a náhled se Schválit (`Bot._restore`, stav zpět
`pending`, varianta se bere jako vybraná); zveřejní až Schválit. Video, které Telegram odmítl, tlačítko nemá.
Po rozhodnutí poslední vybrané varianty bot napíše „Zbývá varianta N“ (co ještě čeká na výběr). Sada s jedinou
variantou se bere jako samostatné video.

**Limity:**

- výdej úloh: nejdřív `manual`, pak `auto_pick`, pak `fresh` (čerstvé nálezy), uvnitř podle stáří; pro jeden tisk
  a jednu množinu PN nejvýš jedna aktivní úloha (index `reel_jobs_active_ct_pn`; úloha k celému tisku a úlohy
  k jeho PN běží vedle sebe),
- úloha `fresh` vzniká, když se mezi hlavními nálezy objeví nový tisk nebo nový důvod skóre; nejvýš 2 nové úlohy
  `fresh` za den (Europe/Prague), zbylé nálezy přijdou na řadu další dny; první běh detektoru jen uloží výchozí stav,
- vydaná úloha bez výsledku se po 60 minutách vrátí do fronty, po 3 pokusech skončí `failed`; `fresh` starší než
  7 dní se už nevydá (`expired`),
- pravidla doručení: vyžádané jednotky (`manual`, `auto_pick`, `ukazka`, tedy `/video`, `/pn`, `/vyber`) odejdou
  hned a bez ohledu na jiné nerozhodnuté jednotky, denní limit na ně neplatí; automatická (`fresh`) smí denně
  nejvýš 2 sady (Europe/Prague) a nejdéle 12 h ji brzdí jiná nedotčená automatická sada; `/dalsi` limit i brzdu
  obchází; za jeden 50s cyklus odejde nejvýš jedna jednotka; když automatická sada čeká, bot to jednou ohlásí
  (s odkazem na `/dalsi`),
- přechodná chyba odeslání (Telegram 5xx, 429, výpadek sítě) jednotku odloží s prodlevou 1, 5, 15, 60 min; po
  5 pokusech přejde do stavu `held` a bot nabídne Zkusit znovu / Zahodit; chyba obsahu (soubor chybí, příliš velké
  video) se automaticky neopakuje a položka se vyřadí (`rejected`). Výjimka při publikaci položku označí `unknown`
  s tlačítkem Zkusit znovu; uvízlé `approved` a `publishing` bot obnoví každý cyklus,
- každé čekání má lhůtu (`queue.expire`, jednou za hodinu) a vypršení bot ohlásí zprávou a odebere tlačítka; lhůty běží
  od odeslání do Telegramu (`sent_at`), neodeslaná sada nevyprší, autopilot se nepočítá:
  nedotčená automatická sada (`fresh`) 7 dní, nedotčená vyžádaná (`manual`, `auto_pick`, `ukazka`) 14 dní,
  vybraná nerozhodnutá varianta 14 dní od výběru (`picked_at`), nevybrané varianty dotčené sady 24 h od posledního
  rozhodnutí (dokud žádná vybraná nečeká na schválení) → `expired`; `held` 7 dní od posledního pokusu → `rejected`.
  Vypršení jen zamítá, nikdy neschvaluje. Nedotčená automatická sada po 12 h přestane brzdit další a přijde jedna
  připomínka (`reel_state` `reminded:<set_id>`),
- sada `fresh` nebo `auto_pick` bez výběru, jejíž tisk vypadl z hlavních nálezů, se stáhne (`withdrawn`, `fresh.retire`).
- denní souhrn (8:00) má oddíl „Fronta Reels“ (`queue.summary_lines`): vypršelé nevybrané varianty a stažené sady za
  24 h a vybrané varianty, kterým lhůta vyprší zítra.

### Protokol úloh, druhy chyb a stav workeru (F3–F5)

- Worker hlásí fázi (`model`, `kontrola`, `oprava`, `render`, `upload`) vláknem `Progress` přes akci `progress`
  (každých 120 s a při změně); lhůta vydání `lease_until` se prodlouží o 15 min, bez hlášení platí 60 min.
  409 na `progress` nebo nahrávání = zrušeno nebo propadlo, worker skončí bez `fail`, práce zůstane ve složce;
  400 = starý server, `progress` se přestane volat.
- `fail` s `kind`: `content`/`timeout` konečné; `env` (limit, přihlášení) vrací pokus a odkládá úlohu (`not_before`);
  `infra` (síť, 5xx, 4xx mimo 400/413/422) odklad 15 min; po 5 návratech `failed`. Bez `kind` = 3 pokusy.
- `heartbeat` nese stav workeru (`running`/`paused`, `reason` `limit`/`login`/`mcp`/`nastroje`/`env`, `until`), server
  ho drží v `reel_state` `worker_state`. Limit předplatného: čekání do času obnovení z hlášky (strop 6 h).
- Úloha k tisku nebo PN bez rozboru AI čeká (`wait_reason = ai_title`, pokus za 30 min), po 6 h `failed` (`data`).
- Klub autora PN: `claim` posílá ve `focus_pn_info` `id_osoba`, `klub`, `klub_ke_dni`, `has_text` (smlouva
  `tests/contract/focus-pn-info.json`). Normalizace zapíše `pn_autor`, přepíše autora a klub zadaných PN v `pn.top`
  a `pn.autori`, do popisku vloží „ (ANO)“ za jméno (u jména v závorce „(Jan Novák, ANO)“). Kontrola chce příjmení
  a klub jako první údaj za jménem. Šablony ukazují „PN 2376 · Jan Novák“ se šedým štítkem.
- Kdo to přináší (šablona v2, varianta 1 každé sady): karta `card_v2` z `claim` nese `predkladatel` a u titulku
  z PN i `pn_autor`. Obojí skládá server z dat Sněmovny (`ReelJobs::proposerCard`, `app/Proposers.php`), ne model:
  - vládní návrh: `{typ: "Vládní návrh", jmeno: "Ministerstvo financí", predlozeno}`, celý název ministerstva
    ze zkratky `tisky.navrhovatel` („min. financí“, „ministr vnitra“, „min. zdrav., min. fin.“); neznámý tvar
    zůstane jako v datech („Předseda vlády“),
  - poslanecký: první navrhovatel celým jménem a jeho klub ke dni předložení (`tisky.navrhovatele` z Importeru,
    bez jména v `osoby.unl` zkrácené „Babiš A.“), u skupiny `skupina.count` z úplného názvu tisku („Návrh
    poslanců Radka Vondráčka, … a Filipa Turka“) a `skupina.kluby` jen tehdy, když se jednoznačně určil každý
    jmenovaný poslanec i jeho klub ke dni předložení; název s „a dalších“ počet nemá („a další poslanci“),
  - senátní: Senát a senátoři z navrhovatele, krajský: zastupitelstvo z úplného názvu,
  - `pn_autor`: když titulek karty pochází z PN (`quote_source` „pozměňovací návrh č. N“, i bez zadaných PN),
    `[{cislo, jmeno, klub}]` s klubem ke dni podání (`pn.klub`), jako u `/pn`.
  Normalizace varianty v2 (`normalize(..., server_card=card_v2)`) tato pole vezme ze serveru a model je nepřepíše;
  bez nich je od modelu smaže. Zadané PN (`/pn`) mají v `pn_autor` přednost. v3 autora z titulku nebere (jiný úhel).
  Kontrola pak chce v popisku autora PN a jeho klub. Starší worker pole ignoruje, nový worker se starším serverem
  scénu jen vynechá.
- Generátor: vyrenderovaná varianta se použije jen se stejným `card_sha`; render nejvýš 2× na variantu
  (`RENDER_TRIES`, pak stav `render_selhal`); log `claude-<n>.log` na vydání (posledních 5); rozvržení na šířku se
  kontroluje před renderem (chyba vyřadí jen šířku); „10 z dvanácti“ zůstane v háčku celé.

## Autopilot (`/pn` bez schválení)

Přepínač `autopilot` (tabulka `reel_state`, výchozí vypnuto) mění jen chování `/pn`. Zapnutý autopilot nastaví nové
úloze z `/pn` příznak `reel_jobs.autopilot`; worker pro ni vygeneruje 2 varianty (v2 a v3 `pn`), u úlohy s jedním PN
jedinou variantu podle scénáře ze serveru. Sada smí mít u všech
úloh 1 až 3 platné varianty (minimum 1): nevzniklé varianty jdou v manifestu jako `skipped` a jako poznámka do
`reel_jobs.error`, sada s jedinou platnou variantou se pošle.

- Při převzetí sady bot založí položky rovnou jako `approved` s `reel_queue.autopilot` jen tehdy, když má úloha příznak
  a přepínač je zapnutý a úloha má druh dokumentu `bezny` (`reel_jobs.druh_dokumentu`). Jinak jde sada ke schválení
  jako obvykle; když brzdil jen druh (i NULL u úlohy převzaté před F1), bot pošle „⚠️ Sada #N: autopilot nezveřejnil, …“
  (`messages.kind_hold_text`, u nového formátu s řádkem příznaku).
- První video každého nového formátu (`inbox.FIRST_MANUAL_FORMATS`: `stopa`, `predpo`, `priklad`, `prehled`) jde
  ke schválení i se zapnutým autopilotem, dokud v `reel_queue` není žádné video toho formátu ve stavu `published`
  (`inbox._format_published`; zamítnuté ani nezveřejněné se nepočítá, drží se i další sady). Bot pošle
  „🆕 Sada #N: první video formátu „…“, autopilot ho nezveřejnil. Jde ke schválení.“
  (`messages.first_format_hold_text`, `IngestResult.first_format_hold`). Brzda druhu má přednost.
- Bot zveřejní v jednom cyklu nejvýš jednu položku autopilota a pošle odkazy na FB, IG a Threads. Selhání dostane
  tlačítko Zkusit znovu.
- `/autopilot off` zastaví zveřejňování hned a ještě nezveřejněné položky autopilota přesune do běžného schvalování.
  Zároveň smaže příznak úlohám, které ještě čekají ve frontě nebo je má worker (`queued`, `claimed`): jejich sady
  půjdou ke schválení, i když se autopilot před převzetím sady znovu zapne. Odpověď uvede počty videí i úloh.
- `/video`, `/vyber` a `fresh` autopilot nikdy nepoužijí.
- Pořadí nasazení: nejdřív server (web a bot společně přes redeploy), potom worker na PC.
- Kontrola atribuce (`hlidac_reels/attribution.py`, níže) běží při převzetí sady autopilota i těsně před zveřejněním:
  sada s nálezem jde celá ke schválení a bot pošle výstrahu s chybami. Ručně schválená položka s nálezem se vrátí
  do `pending` s tlačítky (Upravit popisek). Karta varianty autopilota se při převzetí uloží do `reel_state`
  (`card:<id>`), aby brána hlídala i „a N dalších“ a citace projevů.
- Autopilot u PN bez autora v evidenci psp.cz video nevyrobí (model se nespustí), cituje jen autorizované projevy
  a u autorů, jejichž klub ke dni podání server nepotvrdil (`pn.top`, `pn.autori`), klub neukáže. Formát `rozprava`
  autopilot nedělá.
- **Autopilot nezapínat, dokud není aktualizovaný worker na PC.** Starý worker pole `autopilot` v claimu ignoruje
  a vygeneruje 3 varianty včetně formátu `zmena`, které by pak šly ven bez schválení.
- Hned po redeployi serveru může API workeru několik sekund vracet 500, dokud bot nevytvoří nové sloupce
  (`autopilot` v `reel_jobs` a `reel_queue`). Worker počká a zkusí to znovu, zásah není potřeba.

## Reels na X (složka `Pro X`, poloautomat)

Na X se nepostuje automaticky (API zdarma nestačí, ovládání prohlížeče porušuje podmínky X). Vlastník vybraná videa
dává na X ručně v prohlížeči na PC, bot a worker mu připraví video a text.

1. Zpráva o zveřejnění (ruční schválení i autopilot) položky ze sady generátoru (`set_id`) má tlačítko **Na X**
   (`x:<id>`). Ručně nahraná videa (`reels-enqueue`) na PC nejsou, tlačítko nedostanou.
2. Klik nastaví `reel_queue.x_status = 'wanted'` a bot odpoví „Na X #NNNN: čekám na PC“. Opakovaný klik nic nemění.
3. Worker (vlákno `x_sync`, `generator/xsync.py`, každých 60 s, vedle generování) si přes `GET x_pending` řekne
   o čekající položky, zkopíruje video ze složky sady (`<root>/<set_id>/variant-<n>/`, přednost má `*-sirka.mp4`)
   do složky `Pro X` jako `NNNN-tiskCT.mp4` (kopie přes `.part`) a nahlásí `POST x_ready` `ready`, bez videa `missing`.
4. Bot (`maybe_events`, každou minutu) pošle u `ready` zprávu „Pro X: #NNNN · tisk CT“ s celým textem příspěvku
   a tlačítky **Otevřít X** (`https://x.com/intent/post?text=…`), **Hotovo na X** (`xdone:`), **Zrušit** (`xskip:`).
   Když Telegram tlačítko s odkazem odmítne, odkaz je v textu zprávy. U `missing` „Video #NNNN na PC není“ s tlačítkem
   **Zkusit znovu**. Každá zpráva odejde jednou (`x_msg_id`).
5. Hotovo / Zrušit nastaví `done` / `skipped`; worker soubor při dalším běhu smaže (`x_pending.remove`: done, skipped
   a missing za posledních 14 dní).

Text pro X (`caption.x_text`): první odstavec popisku zkrácený (jako `threads_text`) tak, aby celek
s „Celý rozbor: odkaz“ měl nejvýš 280 znaků podle počítání X (`x_length`: odkaz 23, latinka 1, emoji a CJK 2).

Stavy `x_status`: NULL → `wanted` → `ready` | `missing` → `done` | `skipped`; z `missing` a `skipped` jde znovu Na X.
Server `x_ready` mění jen položku ve stavu `wanted`. Sloupce `x_status`, `x_requested_at`, `x_ready_at`, `x_msg_id`
přidá bot při startu (`schema_reels.sql`).

- Složka: `REELS_X_DIR` v `--env` workeru (volitelné), jinak `Videos\Pro X` v profilu uživatele; worker ji založí.
- Pořadí nasazení: server (web a bot), potom worker. Starý worker položky `wanted` nezpracuje (čekají). Nový worker
  se starým serverem (400 Neznámá akce) to jednou zapíše do logu a zkusí znovu za hodinu; generování běží dál.
- Chyby vlákna `x_sync` (síť, disk) jdou jen do `worker.log` (stejná chyba jednou), generování nezdrží.
- Když PC spí nebo worker neběží, položka čeká ve stavu `wanted`.

## Označení AI (AI Act čl. 50 odst. 2 a 4)

Texty karet i popisků píše model, proto je označení AI u každého videa a na každé síti, bez výjimky podle formátu.

- **Ve videu** (šablony `template_v2`, `template_v3`, `template_pn_v1`): štítek „Shrnutí AI z dat Sněmovny“ v úvodní
  scéně (je i obálkou, snímek 0), trvalý čip `AI` v horní liště po celé video a patka závěru s „AI“ a „může se mýlit“
  (formát `cesta` a `pn` bez titulků: „Text: AI z dat psp.cz · může se mýlit · ověřte na cosepece.cz“).
  `ai_note` z karty se použije, jen když obsahuje „AI“ a netvrdí „bez AI“. Hlídá `tests/test_ai_oznaceni.py`.
- **Popisek** (`caption.py`): text pro FB, IG, Threads i X začíná `AI_HEAD` („🤖 Shrnutí AI z dat Sněmovny: …“),
  FB a IG mají na konci patku `AI_FOOTER`. Doplňuje je systém při publikaci a v náhledu, model je psát nemusí.
  `attribution.public_text_errors` odmítne text, který tvrdí „bez AI“, a text pro síť bez „AI“ v prvním řádku.
  `CAPTION_LIMIT` je 2 000 znaků (rezerva 200 na hlavičku, patku a konec sítě).
- **Metadata MP4** (`provenance.py`, volá ho `render.render_reel`): XMP s IPTC `DigitalSourceType` =
  `compositeWithTrainedAlgorithmicMedia` vždy; manifest C2PA (akce `c2pa.created` se stejným typem), když jsou
  nastavené `REELS_C2PA_CERT` (řetěz PEM) a `REELS_C2PA_KEY` (klíč PEM, ES256) a je nainstalované extra `c2pa`
  (`pip install -e '.[render,c2pa]'`). Vlastní certifikát: `reels-provenance --make-cert SLOŽKA` (mimo repozitář).
  Ověření: `exiftool -XMP:all -G1 video.mp4`, `c2patool video.mp4` (vlastní certifikát hlásí
  `signingCredential.untrusted`, podpis i otisk jsou platné). Sítě metadata při převodu obvykle zahodí.
- **Štítek „AI info“ platforem:** IG dostane při založení kontejneru `is_ai_generated=true` (Content Publishing API
  od 22. 6. 2026; kdyby ho IG odmítal, vypne se `META_IG_AI_LABEL=0`). Pro Reels stránky FB (`video_reels`)
  a pro Threads takový parametr API nemá; Meta štítek odvozuje z metadat C2PA/IPTC, jinak jen ručně v aplikaci.
- **Starší příspěvky:** `reels-oznaceni-ai` (v kontejneru `reels`) vypíše, co by se změnilo (dry-run, `--fetch`
  přidá dnešní popis z FB). Přepsat jde jen popis na FB (`--apply-fb --ids 12,15`, hromadně nikdy). Popisek IG
  ani příspěvek Threads API změnit neumí, proto `--apply-ig` přidá pod Reel komentář a `--apply-threads` pod
  příspěvek odpověď „🤖 Shrnutí AI z dat Sněmovny, může se mýlit.“ (`AI_MARK`). Jen s `--ids`, mezi položkami
  pauza `--pause` (výchozí 15 s), chyba limitu sítě běh zastaví (kód 3). Podruhé se nepřidají: id komentáře
  nebo odpovědi je v `reel_state` (`ai_oznaceni:ig:<id>`, `ai_oznaceni:threads:<id>`) a před odesláním se
  kontroluje, jestli stejný text pod příspěvkem už není. Komentář na IG potřebuje u tokenu oprávnění
  `instagram_manage_comments`, odpověď na Threads `threads_manage_replies`.

## Hlídání dat

Bot hlídá, že se data, ze kterých čerpá generátor a MCP, obnovují (`hlidac_reels/hlidani.py`, jen čtení z databáze
webu). Každou hodinu pošle jednou výstrahu při novém problému a jednou „Obnoveno“, když problém zmizí; stav drží
`reel_state` (`hlidani_aktivni`). V 8:00 Europe/Prague pošle denní souhrn (`hlidani_souhrn_den`), `/stav` ho pošle
na požádání. Poslední výsledek kontroly ukládá do `reel_state` `hlidani_vystrahy`, MCP `stav_dat` ho vrací jako `vystrahy`.

| Kontrola | Práh | Zdroj |
|---|---|---|
| synchronizace s psp.cz | poslední úspěšný běh > 2 h | `sync_beh` (dřív meta `last_sync`) |
| stenoprotokoly (`rag-ingest`) | poslední úspěšný běh > 3 h (chyba a nedokončený běh se nepočítají) | `steno.beh` |
| AI rozbor | nejstarší čekající nový text > 12 h, nebo poslední výsledek > 24 h a klient AI se na frontu 24 h neptal | `tisk_text`, `pn_text` (jako `ai_api.php?action=queue`), meta `ai_queue_seen_at` |
| schůze bez `rec` | > 7 dní po posledním dni jednání | `steno.schuze`, `steno.rec` |
| tisk Vyhlášeno bez čísla Sbírky | > 14 dní od kroku Sbírka | `tisky`, `kroky` |
| tisk mění jednací řád 90/1995 nebo Ústavu 1/1993 | fáze 3. čtení a dál; nová výstraha při každé změně fáze, bez „Obnoveno“ | jako MCP `tisky_menici_zakon`; pak zkontrolovat `generator/examples/lhuty.md` a `pravidla.md` |
| PC s generátorem | `worker_seen_at` > 24 h, jen v denním souhrnu | `reel_state` |
| Reels: nerozhodnutá jednotka, `held`, pozastavený worker, vydání bez známky života | jen denní souhrn a `/stav` | `reel_queue`, `reel_jobs`, `reel_state` |
| Reels: neodeslané události | > 1 h, výstraha a obnovení | `reel_events` |
| Reels: PC neodpovídá a čeká vyžádané zadání | heartbeat > 30 min (u pauzy po `until + 30 min`), výstraha a obnovení | `reel_state`, `reel_jobs` |

Výstrahy Reels se nezapisují do `hlidani_vystrahy` (MCP `stav_dat` hlásí jen čerstvost dat). `/stav` a souhrn procházejí `_scrub`.

## Testy

```bash
pip install -e ".[dev]"
pytest -q -m "not render"                       # bez Chromia
DATABASE_URL=postgresql://… REELS_TEST_DB=1 pytest -q   # i testy nad PostgreSQL
```

## Předkladatelé a kluby (#184)

Ke každému zveřejněnému videu se ukládá snímek do tabulky `reel_predkladatele`: řádek pro tisk a řádek pro každý PN
videa (`reel_jobs.focus_pn`), typ předkladatele (`vlada`, `poslanci`, `senat`, `kraj`, `neurceno`) a klub ke dni
předložení (`napric_kluby` u skupiny z více klubů). Zapisuje ho `publish.py` při přechodu do `published`
(`predkladatele.snapshot_safe`; chyba se jen zaloguje do `reel_events` jako `predkladatele_chyba`). Co nejde určit,
je `neurceno`. Video formátu `stopa` snímek nemá (`predkladatele.MIMO_SOUCTY`): do součtů klubů nevstupuje.

Kontrola na vyžádání: příkaz bota `/prepocet [nanecisto]` nebo `reels-prepocet [--nanecisto]`. Ověří přes API, zda
příspěvky na FB, IG a Threads ještě existují (`reel_queue.fb_exists`, `ig_exists`, `threads_exists`,
`exists_checked_at`; `false` jen při odpovědi „neexistuje“), a doplní chybějící snímky (`zdroj = backfill`; video
`stopa` se bere jako video se snímkem a nedoplňuje se).
Limit Meta kontrolu zastaví. X se nekontroluje (příspěvky jdou ručně).
