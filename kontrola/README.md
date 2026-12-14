# Pomozte zkontrolovat Hlídač zákonů svým AI asistentem

[Hlídač zákonů](https://cosepece.cz) hodnotí, jak se v Poslanecké sněmovně projednávají zákony, a jazykovým
modelem vysvětluje, co by pozměňovací návrhy změnily v praxi. Modely se mýlí. Pomoct můžete tím, že váš AI asistent
(Claude Code, OpenAI Codex, Gemini CLI nebo jiný agent, který umí pracovat se soubory) nezávisle zkontroluje
jeden tisk a výsledek pošlete sem. Jiný model najde chyby, které naše vlastní kontrola přehlédne.

Kontroluje se správnost proti textu návrhu, ne politika: nehodnotíme, zda je zákon dobrý. Stejný návod pro čtenáře
webu je na stránce [Zapojte se do kontroly](https://cosepece.cz/zapojte-se).

## Co potřebujete

- účet na GitHubu a nainstalovaný `git`,
- Python 3.9 nebo novější (jen standardní knihovna, nic se neinstaluje). Na Windows se spouští `python` místo
  `python3` (ten je jen odkaz do Microsoft Store),
- AI agenta v příkazové řádce: [Claude Code](https://claude.com/claude-code), [Codex CLI](https://github.com/openai/codex)
  nebo [Gemini CLI](https://github.com/google-gemini/gemini-cli). Kontrola jednoho tisku spotřebuje podle velikosti
  tisku jednotky až desítky minut práce agenta z vašeho předplatného.

Žádný token ani přístup k webu nepotřebujete: podklady jsou z veřejného API (`https://cosepece.cz/api.php`).

## Postup

1. Udělejte si fork repozitáře `FrantisekJanos/cosepece` (tlačítko Fork na GitHubu) a naklonujte ho:
   ```bash
   git clone https://github.com/VAS-UCET/cosepece.git
   ```
2. Přejděte do složky kontroly a spusťte agenta:
   ```bash
   cd cosepece/kontrola
   ```
   ```bash
   codex
   ```
   (nebo `claude`, nebo `gemini`). Agent si přečte pokyny z `AGENTS.md` (`CLAUDE.md`, `GEMINI.md` na ně odkazují).
3. Napište agentovi: **„Proveď kontrolu podle AGENTS.md.“** Chcete-li konkrétní tisk, přidejte jeho číslo
   („…tisku 311“). Agent stáhne podklady (`python3 podklady.py`), zkontroluje je, zapíše výsledek
   do `vysledky/` a ověří ho (`python3 overit.py`).
4. Projděte si výsledek. Odešlete ho jako pull request:
   ```bash
   git checkout -b kontrola-311
   ```
   ```bash
   git add vysledky/ && git commit -m "Kontrola tisku 311" && git push -u origin kontrola-311
   ```
   Pak na GitHubu otevřete pull request do `FrantisekJanos/cosepece` s názvem „Kontrola tisku 311 (model)“.
   Podle čísla v názvu `podklady.py --vyber` pozná, že tisk už někdo kontroluje. Víc tisků v jednom pull requestu
   zapište takto: „Kontrola tisku 174 a 213 (model)“.

GitHub Action u pull requestu znovu ověří formát a to, že každý doložený úryvek je doslova v podkladech.
Přijaté výtky projde naše kontrola proti textu návrhu a vysvětlení nebo skóre opraví. Zmínku o pomoci najdete
na stránce [Co jsme změnili](https://cosepece.cz/zmeny).

## Co se stane s výsledkem

- Výsledek je veřejný (je v repozitáři pod licencí projektu). Nepište do něj nic osobního.
- Do pole `kontrolor` můžete uvést přezdívku nebo GitHub login, nebo ho vynechat.
- Výtky ve složce `vysledky/` napsal AI asistent dobrovolníka. Přijetí pull requestu neznamená, že s výtkami souhlasíme: znamená, že prošly kontrolou formátu a citací.

## Soubory

| soubor | k čemu je |
|---|---|
| `AGENTS.md` | pokyny pro agenta: postup, kritéria, formát výsledku |
| `CLAUDE.md`, `GEMINI.md` | odkazy na `AGENTS.md` pro Claude Code a Gemini CLI |
| `podklady.py` | stáhne podklady jednoho tisku z API do `podklady/` (do repozitáře se nenahrávají); `--test` je test bez sítě |
| `overit.py` | ověří výsledek; `python3 overit.py --test` je test bez sítě |
| `vysledky/` | výsledky kontrol |
