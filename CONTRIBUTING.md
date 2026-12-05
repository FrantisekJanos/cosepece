# Jak přispět

Díky, že chcete pomoct. Přispět se dá třemi způsoby a ke dvěma z nich nemusíte znát kód.

1. **Nahlásit chybu nebo nápad** v [issues](https://github.com/FrantisekJanos/cosepece/issues). U chyby
   ve vysvětlení pozměňovacího návrhu stačí kliknout na praporek přímo u něj na webu.
2. **Zkontrolovat rozbory svým AI asistentem** (Claude Code, Codex, Gemini CLI). Postup je na stránce
   [Zapojte se do kontroly](https://cosepece.cz/zapojte-se), pokyny pro asistenta jsou v [`kontrola/`](kontrola/).
3. **Upravit kód**: postup níže.

## Zásady projektu

- **Neutralita.** Skóre hodnotí postup a formu projednávání (zkrácené lhůty, přílepky, obcházení připomínkového
  řízení), nikdy politický obsah, stranu nebo poslance. Žádné váhy podle strany či jména. Každý bod skóre musí
  mít čitelný důvod, který web ukáže.
- **Jen oficiální zdroje**: otevřená data a dokumenty Sněmovny (psp.cz), VeKLEP, e-Sbírka, programové prohlášení vlády
  (vlada.gov.cz). Nic z neověřených
  nebo neveřejných zdrojů.
- **AI se mýlí.** Co napíše model, musí jít ověřit proti textu (citace se kontrolují doslova). Když měníte
  prompty, přidejte i pojistku nebo test, který chybu zachytí.

## Spuštění u sebe

Potřebujete PHP 8.1+ s rozšířeními `pdo_sqlite`, `zip`, `curl`, `iconv`, `mbstring`. Framework ani Composer
nejsou potřeba. Na macOS PHP v systému není (`brew install php`), na Debianu a Ubuntu
`sudo apt install php-cli php-sqlite3 php-zip php-curl php-mbstring`.

Do tohoto repozitáře nemůžete zapisovat přímo: na GitHubu si udělejte fork (tlačítko Fork), naklonujte
svou kopii a pull request pošlete z ní do `FrantisekJanos/cosepece`.

```bash
git clone https://github.com/VAS-UCET/cosepece.git && cd cosepece
cp config.example.php config.php        # výchozí: SQLite v data/, AI vypnutá, sítě jen na zkoušku
php bin/sync.php                        # stáhne otevřená data Sněmovny a naplní databázi (asi 10 minut)
php -S 127.0.0.1:8099 bin/router.php    # web na http://127.0.0.1:8099
```

Konfiguraci můžete mít i mimo repozitář: `HLIDAC_CONFIG=/cesta/config.php php -S …`. Rozbor AI se bez
přihlášeného `claude` CLI nebo API klíče nespustí a web funguje i bez něj.

## Testy

```bash
php tests/run.php            # musí vypsat VŠE OK
```

Test běží nad reálnými řádky z otevřených dat a nepotřebuje síť. GitHub Actions ho u každého pull requestu
spustí nad SQLite i PostgreSQL; u sebe PostgreSQL vyzkoušíte proměnnými `HLIDAC_TEST_DSN`, `HLIDAC_TEST_USER`
a `HLIDAC_TEST_PASS`. Když měníte MCP server v `rag/`: `cd rag && pip install -e ".[dev]" && python -m pytest -q tests`.

## Konvence kódu

- Komentáře česky, názvy funkcí, tříd a proměnných anglicky, texty na webu česky.
- `declare(strict_types=1)`, třídy v `app/` (namespace `Hlidac\`), stránky v kořeni.
- SQL musí fungovat v SQLite, MySQL/MariaDB i PostgreSQL (žádné `||`, `INSERT OR REPLACE`, `ON CONFLICT`).
  Nové sloupce jen přes `Db::addColumn()` v `Db::migrate()`.
- Žádné vložené skripty v HTML (web má Content-Security-Policy); JavaScript patří do `assets/site.js`.
- Podrobnější popis architektury je v [`CLAUDE.md`](CLAUDE.md), který čtou i AI asistenti.

## Pull request

- Jedna věc na jeden pull request, s popisem, co mění a jak jste to ověřili.
- Změnu logiky pokryjte testem v `tests/run.php`.
- Tokeny, hesla a `config.php` do repozitáře nepatří.
- Viditelné změny pro čtenáře zapíšeme na stránku [Co jsme změnili](https://cosepece.cz/zmeny).

Kód je pod licencí [GNU AGPL-3.0](LICENSE); posláním pull requestu souhlasíte, že váš příspěvek bude pod ní.
