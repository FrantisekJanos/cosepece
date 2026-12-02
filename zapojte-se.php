<?php
// Zapojte se do kontroly: proč je nezávislá kontrola rozborů důležitá, jak ji dobrovolník udělá svým AI asistentem
// (pokyny ve složce kontrola/ v repozitáři, AGENTS.md) a co udělat, když kontrola doběhne. Jen popis, nic se tu neukládá.

declare(strict_types=1);

require_once __DIR__ . '/app/bootstrap.php';

use Hlidac\View;

$repo = 'https://github.com/FrantisekJanos/cosepece';
$folder = $repo . '/tree/main/kontrola';
// kolik tisků má vysvětlení „v praxi“, která lze zkontrolovat (stejný výběr jako api.php?kontrola=1)
$bills = (int)db()->value('SELECT COUNT(DISTINCT x.ct) FROM pn_text x WHERE x.praxe_json IS NOT NULL AND x.praxe_zobrazit = 1');
$explanations = (int)db()->value('SELECT COUNT(*) FROM pn_text WHERE praxe_json IS NOT NULL AND praxe_zobrazit = 1');
$prompt = 'Proveď kontrolu podle AGENTS.md.';

View::header('Zapojte se do kontroly', 'zapojte',
    'Zkontrolujte rozbory Hlídače zákonů svým AI asistentem (Claude Code, Codex, Gemini CLI): proč na nezávislé kontrole záleží, jak na to a co udělat s výsledkem.');
?>
<section class="hero">
  <div>
    <h1>Zapojte se do kontroly</h1>
    <p class="lead">Rozbory a vysvětlení na tomto webu píše umělá inteligence a ta se mýlí. Pomoct můžete tím, že je váš AI asistent nezávisle zkontroluje proti textu návrhu a výsledek nám pošlete. Teď je ke kontrole <?= $explanations ?> vysvětlení u <?= $bills ?> tisků.</p>
  </div>
</section>

<div class="docs">
  <nav class="docs-toc card pad" aria-label="Obsah">
    <strong>Obsah</strong>
    <ol>
      <li><a href="#proc">Proč nezávislá kontrola</a></li>
      <li><a href="#co-se-kontroluje">Co se kontroluje</a></li>
      <li><a href="#potrebujete">Co budete potřebovat</a></li>
      <li><a href="#jak-na-to">Jak na to</a></li>
      <li><a href="#po-kontrole">Až kontrola doběhne</a></li>
      <li><a href="#co-dal">Co se stane s výsledkem</a></li>
      <li><a href="#zasady">Zásady</a></li>
    </ol>
  </nav>

  <div class="docs-body">
    <section class="card pad" id="proc">
      <h2>Proč nezávislá kontrola</h2>
      <p>Hlídač zákonů upozorňuje na sporné postupy ve Sněmovně. Aby mu šlo věřit, musí být jeho vlastní údaje správné. Vysvětlení, co by pozměňovací návrh změnil v praxi, i rozbory textů ale připravují jazykové modely, a ty se pletou: doplní údaj z paměti, převezmou tvrzení předkladatele jako fakt nebo popíšou jiný návrh.</p>
      <p>Kontrolujeme se sami: každé vysvětlení před zobrazením porovná s textem návrhu další model. Všechny naše modely jsou ale ze stejné rodiny (Claude), takže mohou mít stejná slepá místa. Model od jiné firmy, třeba GPT nebo Gemini, najde jiné chyby. Proto vítáme kontrolu zvenčí.</p>
      <p>Že to má smysl, ukázala naše první celková kontrola 28. 11. 2026: z 596 vysvětlení jich zhruba 90 čtenáře mylně informovalo. Uváděla třeba pokuty nebo lhůty, které v textu nejsou, nebo popisovala jiný pozměňovací návrh. Taková vysvětlení jsme skryli a nechali přepsat. Podrobnosti jsou na stránce <a href="<?= e(url('zmeny')) ?>">Co jsme změnili</a>.</p>
    </section>

    <section class="card pad" id="co-se-kontroluje">
      <h2>Co se kontroluje</h2>
      <p>Kontrola se týká jednoho tisku (návrhu zákona) a jeho pozměňovacích návrhů. Kontroluje se správnost proti textu, ne politika: nehodnotíme, zda je zákon dobrý, ani strany a poslance.</p>
      <ul>
        <li><b>Vysvětlení „v praxi“</b>: sedí čísla, lhůty a směr změny, nestala se z možnosti („může“) povinnost, je každé tvrzení doložené textem změn, nepopisuje vysvětlení jiný návrh?</li>
        <li><b>Důvody skóre</b>: sedí každý bod na podklady (zkrácená lhůta v krocích projednávání, přílepek v textu návrhu…)? Pravidla jsou na stránce <a href="<?= e(url('metodika')) ?>">Jak hodnotíme</a>.</li>
        <li><b>Rozbor AI</b>: jsou citace doslova v textu a odpovídá závažnost tomu, co text opravdu dělá?</li>
      </ul>
      <p>Každou výtku musí asistent doložit doslovným úryvkem z textu. Že tam úryvek opravdu je, ověří skript automaticky, takže vymyšlená výtka neprojde.</p>
    </section>

    <section class="card pad" id="potrebujete">
      <h2>Co budete potřebovat</h2>
      <ul>
        <li><b>AI asistenta v příkazové řádce</b>, který umí pracovat se soubory: <a href="https://claude.com/claude-code">Claude Code</a>, <a href="https://github.com/openai/codex">OpenAI Codex CLI</a> nebo <a href="https://github.com/google-gemini/gemini-cli">Gemini CLI</a>. Kontrola běží na vašem účtu; jeden tisk zabere jednotky až desítky minut práce asistenta podle počtu pozměňovacích návrhů.</li>
        <li><b>Účet na GitHubu</b> a nainstalovaný <code>git</code>: výsledek se posílá jako pull request.</li>
        <li><b>Python 3.9 nebo novější</b>: dva malé skripty stáhnou podklady a ověří výsledek. Nic dalšího se neinstaluje. Na Windows se spouští <code>python</code> místo <code>python3</code> (ten je jen odkaz do Microsoft Store).</li>
      </ul>
      <p>Žádný token ani registrace u nás nejsou potřeba: podklady jsou z veřejného <a href="<?= e(url('data', [], 'api-pn')) ?>">API</a>.</p>
    </section>

    <section class="card pad" id="jak-na-to">
      <h2>Jak na to</h2>
      <ol class="steps">
        <li>Na GitHubu si udělejte <a href="<?= e($repo) ?>/fork">fork repozitáře</a> a naklonujte ho (místo <code>VAS-UCET</code> doplňte svůj účet):
          <div class="token-row"><code id="cmd-clone">git clone https://github.com/VAS-UCET/cosepece.git</code><button type="button" class="btn btn-ghost" data-copy="cmd-clone">Kopírovat</button></div></li>
        <li>Přejděte do složky kontroly a spusťte svého asistenta (<code>codex</code>, <code>claude</code> nebo <code>gemini</code>):
          <div class="token-row"><code id="cmd-cd">cd cosepece/kontrola</code><button type="button" class="btn btn-ghost" data-copy="cmd-cd">Kopírovat</button></div>
          <span class="small muted">Asistent si sám přečte pokyny ze souboru <a href="<?= e($folder) ?>/AGENTS.md">AGENTS.md</a> (Claude Code a Gemini CLI přes CLAUDE.md a GEMINI.md, které na něj odkazují).</span></li>
        <li>Napište asistentovi:
          <div class="token-row"><code id="cmd-prompt"><?= e($prompt) ?></code><button type="button" class="btn btn-ghost" data-copy="cmd-prompt">Kopírovat</button></div>
          <span class="small muted">Chcete-li konkrétní tisk, přidejte jeho číslo („…pro tisk 311“). Jinak asistent vybere tisk, který ještě nikdo nezkontroloval.</span></li>
        <li>Nechte asistenta pracovat. Stáhne podklady (<code>python3 podklady.py</code>), projde je, zapíše výsledek do složky <code>vysledky/</code> a ověří ho (<code>python3 overit.py</code>). Pokud se ptá na povolení, smí spouštět jen tyto dva skripty a zapisovat do <code>vysledky/</code>.</li>
      </ol>
    </section>

    <section class="card pad" id="po-kontrole">
      <h2>Až kontrola doběhne</h2>
      <ol class="steps">
        <li><b>Přečtěte si výsledek.</b> Asistent shrne, co našel; soubor je ve <code>vysledky/</code> (např. <code>311-2026-11-29-gpt-5.json</code>). Posíláte ho vy, tak se podívejte, jestli výtky dávají smysl. Výtku, které nevěříte, klidně smažte.</li>
        <li><b>Ověřte ho</b>, hlavně pokud jste v něm něco měnili:
          <div class="token-row"><code id="cmd-check">python3 overit.py vysledky/*.json</code><button type="button" class="btn btn-ghost" data-copy="cmd-check">Kopírovat</button></div>
          <span class="small muted">Musí vypsat <code>OK</code>. Varování, že se vysvětlení mezitím změnilo, nevadí.</span></li>
        <li><b>Odešlete ho jako pull request.</b> Do repozitáře patří jen soubor ve <code>vysledky/</code>, ne stažené podklady (ty git sám ignoruje):
          <div class="token-row"><code id="cmd-pr">git checkout -b kontrola &amp;&amp; git add vysledky/ &amp;&amp; git commit -m "Kontrola tisku" &amp;&amp; git push -u origin kontrola</code><button type="button" class="btn btn-ghost" data-copy="cmd-pr">Kopírovat</button></div>
          Pak na GitHubu otevřete pull request do <a href="<?= e($repo) ?>/pulls"><code>FrantisekJanos/cosepece</code></a>. Do názvu dejte číslo tisku a model, třeba „Kontrola tisku 311 (GPT-5)“.</li>
        <li><b>Počkejte na automatickou kontrolu.</b> U pull requestu se spustí stejné ověření (GitHub Action <code>kontrola-vysledku</code>). Když neprojde, oprava je popsaná přímo v jejím výpisu.</li>
      </ol>
    </section>

    <section class="card pad" id="co-dal">
      <h2>Co se stane s výsledkem</h2>
      <ul>
        <li>Pull request, který projde ověřením, přijmeme do repozitáře. Výtky v něm napsal AI asistent dobrovolníka. Přijetí znamená, že jsou doložené citacemi, ne že s nimi souhlasíme.</li>
        <li>Doložené výtky projde naše kontrola proti textu návrhu. Když sedí, vysvětlení skryjeme a necháme přepsat, nebo opravíme skóre či rozbor.</li>
        <li>Opravy podle vašich výtek uvedeme na stránce <a href="<?= e(url('zmeny')) ?>">Co jsme změnili</a>. Když vyplníte pole <code>kontrolor</code> (přezdívka nebo GitHub login), poděkujeme jmenovitě.</li>
      </ul>
    </section>

    <section class="card pad" id="zasady">
      <h2>Zásady</h2>
      <ul>
        <li><b>Jen správnost, ne politika.</b> Výtka typu „tento návrh je špatný“ nebo hodnocení strany do kontroly nepatří a neprojde.</li>
        <li><b>Výsledek je veřejný.</b> Soubor je v repozitáři pod licencí projektu. Nepište do něj nic osobního.</li>
        <li><b>Šetrnost k serveru.</b> Podklady stahuje jen skript <code>podklady.py</code>, který drží limit dotazů. Nespouštějte víc kontrol najednou.</li>
        <li>Máte otázku nebo nápad, co dalšího kontrolovat? <?php $issues = (string)config('issues_url', ''); if ($issues !== ''): ?><a href="<?= e($issues) ?>">Napište nám na GitHubu</a>.<?php else: ?>Napište nám.<?php endif; ?> Pokyny pro asistenta i oba skripty najdete ve složce <a href="<?= e($folder) ?>">kontrola</a> v repozitáři.</li>
      </ul>
    </section>
  </div>
</div>
<?php
View::footer();
