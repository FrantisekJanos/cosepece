<?php
// Metodika skóre závažnosti pro čtenáře. Čísla se berou z aktuálních vah (Scorer::weights),
// takže stránka vždy odpovídá tomu, jak se skóre skutečně počítá.

declare(strict_types=1);

require_once __DIR__ . '/app/bootstrap.php';

use Hlidac\Scorer;
use Hlidac\View;

$w = Scorer::weights(config());
$ai = (array)config('ai', []);
$aiOn = !empty($ai['enabled']);
$verifyMin = (int)($ai['verify_min'] ?? 6);

// skupiny signálů: název skupiny, klíč stropu, řádky [body, popis]
$groups = [
    ['Postup projednávání', 'cap_procedure', [
        [$w['mp_bill'], 'Poslanecký návrh, který postupuje projednáváním (2. čtení a dál nebo schválení v 1. čtení): text nepřipravovalo ministerstvo v meziresortním připomínkovém řízení (ministerstva, Legislativní rada vlády, odborná veřejnost).'],
        [$w['mp_bill_early'], 'Poslanecký návrh, který zatím nepostoupil do 2. čtení (většina takových návrhů nikdy neprojde).'],
        [$w['senate_bill'], 'Senátní návrh: text také nepřipravovalo ministerstvo v připomínkovém řízení.'],
        [$w['region_bill'], 'Návrh krajského zastupitelstva nebo hlavního města Prahy: text také nepřipravovalo ministerstvo v připomínkovém řízení.'],
        [$w['p90_requested'], 'Navrženo schválit už v 1. čtení podle § 90 odst. 2 jednacího řádu (jen u tisku, který se ještě projednává).'],
        [$w['p90_passed'], 'Schváleno už v 1. čtení podle § 90 odst. 2, bez 2. a 3. čtení (místo bodů za pouhý návrh).'],
        [$w['deadline_cut'], 'Zkrácená lhůta při projednávání: lhůta pro výbory kratší než 60 dní, nebo Sněmovna lhůtu změnila během projednávání.'],
        [$w['short_gap'], 'Mezi pozměňovacími návrhy a zahájením 3. čtení méně než ' . (int)$w['short_gap_days'] . ' dní.'],
        [$w['late_pn'], 'V den konce podrobné rozpravy podáno aspoň ' . (int)$w['late_pn_min'] . ' pozměňovacích návrhů a zároveň aspoň ' . (int)round(100 * (float)$w['late_pn_share']) . ' % všech pozměňovacích návrhů k tisku.'],
        [$w['surge'], 'Nával pozměňovacích návrhů: najednou jich přibylo hodně.'],
    ]],
    ['Obsah textu návrhu a pozměňovacích návrhů', 'cap_content', [
        [$w['pn_other_law'], 'Přílepek: pozměňovací návrh mění jiný zákon, než který se projednává.'],
        [$w['pn_large'], 'Rozsáhlá nová úprava zavedená pozměňovacím návrhem.'],
        [$w['retro_deadline'], 'Text mění lhůtu pro vymáhání nebo kontrolu a výslovně ji použije i na případy z doby před účinností.'],
        [$w['pn_many_flagged'], 'Aspoň ' . (int)$w['pn_many_min'] . ' problematické pozměňovací návrhy a zároveň aspoň ' . (int)round(100 * (float)$w['pn_many_share']) . ' % všech pozměňovacích návrhů k tisku (od ' . (int)$w['pn_many_abs'] . ' problematických stačí samotný počet). Problematický je návrh, který splní pravidlo (přílepek, rozsáhlá úprava), nebo ho umělá inteligence ohodnotí aspoň ' . (int)$w['pn_flag_ai_min'] . '/10.'],
        ['0–' . (10 * (int)$w['ai_multiplier']), 'Rozbor textu návrhu zákona umělou inteligencí: závažnost 0–10 × ' . (int)$w['ai_multiplier'] . ' (počítá se od závažnosti 4).'],
        ['0–' . (10 * (int)$w['ai_multiplier']), 'Rozbor nejzávažnějšího pozměňovacího návrhu umělou inteligencí: závažnost 0–10 × ' . (int)$w['ai_multiplier'] . ' (počítá se od závažnosti 4). Čím víc pozměňovacích návrhů, tím větší šance, že jeden vyjde závažně náhodou: plné body jen tehdy, když podobně závažné (aspoň ' . (int)$w['ai_pn_full_min'] . '/10, nebo jako ten nejhorší) jsou aspoň ' . (int)$w['ai_pn_full_count'] . ' návrhy, nebo aspoň ' . (int)round(100 * (float)$w['ai_pn_full_share']) . ' % všech; ojedinělý nález dostane ' . (int)round(100 * (float)$w['ai_pn_single_factor']) . ' % bodů.'],
    ]],
    ['Kontext', 'cap_context', [
        [$w['topic'], 'Citlivá oblast podle názvu tisku: ' . implode(', ', array_keys((array)$w['topics'])) . '. Jde o redakční výběr oblastí, kde mají procedurální zkratky větší dopad; proto jen malý příplatek, ne hodnocení obsahu.'],
        [$w['omnibus'], 'Souhrnná novela měnící více zákonů najednou.'],
        [$w['watched'], 'Zákon, který web výslovně sleduje.'],
    ]],
];

View::header('Jak hodnotíme', 'metodika', 'Jak se počítá skóre závažnosti legislativního postupu: signály, body, stropy a úrovně.');
?>
<section class="hero">
  <div>
    <h1>Jak hodnotíme</h1>
    <p class="lead">Skóre 0–100 měří, jak zákon prochází Sněmovnou: zda obchází připomínkové řízení, zda se zrychluje projednávání a zda se do něj vkládají nesouvisející nebo zpětné změny. Nehodnotí politický obsah zákona ani to, kdo ho předložil.</p>
  </div>
</section>

<section class="card pad" aria-label="Úrovně závažnosti">
  <h2>Úrovně</h2>
  <ul class="reasons">
    <li><?= View::scoreBadge((int)$w['level_major']) ?> <span>od <?= (int)$w['level_major'] ?> bodů: hlavní nálezy na úvodní stránce a příspěvky na sociálních sítích.</span></li>
    <li><?= View::scoreBadge((int)$w['level_watch']) ?> <span><?= (int)$w['level_watch'] ?>–<?= (int)$w['level_major'] - 1 ?> bodů: v upozorněních a v RSS.</span></li>
    <li><?= View::scoreBadge(0) ?> <span>pod <?= (int)$w['level_watch'] ?> bodů: běžná agenda, na webu skrytá za odkazem „Včetně běžné agendy“.</span></li>
  </ul>
</section>

<section class="card pad" aria-label="Jak má zákon běžně projít">
  <h2>Jak má zákon běžně projít</h2>
  <p>Skóre měří odchylky od běžného postupu, který stanoví Ústava, zákon č. 90/1995 Sb., o jednacím řádu Poslanecké sněmovny, a u vládních návrhů Legislativní pravidla vlády.</p>
  <ol class="steps">
    <li><b>Příprava.</b> Vládní návrh nejdřív připomínkují ministerstva, úřady, kraje, odbory a další, obvykle 20 pracovních dnů, a ministerstvo zpracuje rozbor dopadů. Návrh poslanců nebo Senátu tímto kolem neprochází. <span class="muted small">Legislativní pravidla vlády čl. 2 a 8 · Hlídač: poslanecký nebo senátní návrh</span></li>
    <li><b>Podání a názor vlády.</b> Návrh může podat poslanec, skupina poslanců, Senát, vláda nebo kraj. Když návrh nepodala vláda, má 30 dní na své stanovisko. <span class="muted small">Ústava čl. 41 a 44, § 86 a 87</span></li>
    <li><b>Čas na přečtení.</b> Poslanci musí mít návrh aspoň 10 dní před schůzí, na které proběhne první čtení. <span class="muted small">§ 89</span></li>
    <li><b>První čtení.</b> Sněmovna návrh zamítne, vrátí k přepracování, nebo pošle do výborů. Schválit ho hned v prvním čtení jde jen výjimečně, bez úprav a jen když to nezastaví dva poslanecké kluby nebo 50 poslanců. <span class="muted small">§ 90 · Hlídač: návrh na schválení v 1. čtení, schválení v 1. čtení</span></li>
    <li><b>Výbory.</b> Výbory mají na návrh 60 dní. Sněmovna jim tuto dobu může zkrátit, nejvýš o 30 dní. <span class="muted small">§ 91 · Hlídač: zkrácená lhůta</span></li>
    <li><b>Druhé čtení.</b> V podrobné rozpravě poslanci podávají pozměňovací návrhy, a to až do jejího konce. <span class="muted small">§ 93 a 94 · Hlídač: návrhy na poslední chvíli, přílepky, rozsáhlé změny</span></li>
    <li><b>Pauza před hlasováním.</b> Od rozeslání pozměňovacích návrhů má uplynout aspoň 14 dní, aby je všichni stihli prostudovat. Sněmovna může pauzu zkrátit nejvýš na 7 dní. <span class="muted small">§ 95 odst. 1 · Hlídač: méně než <?= (int)$w['short_gap_days'] ?> dní, zkrácená lhůta</span></li>
    <li><b>Třetí čtení.</b> Už jen opravy chyb a hlasování: o zamítnutí, o pozměňovacích návrzích a o celém zákoně. Obvykle ve středu nebo v pátek, nikdy po 21. hodině. <span class="muted small">§ 95 a 95a</span></li>
    <li><b>Senát.</b> Má 30 dní. Když zákon zamítne nebo vrátí s úpravami, Sněmovna o něm hlasuje znovu. <span class="muted small">Ústava čl. 46 a 47, § 97</span></li>
    <li><b>Prezident a Sbírka.</b> Prezident může zákon do 15 dní vrátit, Sněmovna ho pak přehlasuje 101 hlasy. Zákon platí, až když vyjde ve Sbírce zákonů. <span class="muted small">Ústava čl. 50 a 52, § 98</span></li>
  </ol>
  <p class="muted small">Výjimka: ve stavu legislativní nouze projedná Sněmovna vládní návrh bez prvního čtení a třetí čtení může následovat hned po druhém (§ 99). Podle znění jednacího řádu po novele č. 157/2026 Sb.</p>
</section>

<?php foreach ($groups as [$title, $capKey, $rows]): ?>
<section class="card" aria-label="<?= e($title) ?>">
  <div class="card-head"><h2><?= e($title) ?></h2><span class="muted small">nejvýš <?= (int)$w[$capKey] ?> bodů za skupinu</span></div>
  <div class="table-wrap">
    <table class="table-compact">
      <thead><tr><th class="num">Body</th><th>Signál</th></tr></thead>
      <tbody>
        <?php foreach ($rows as [$points, $text]): ?>
          <tr><td class="num"><b><?= e((string)$points) ?></b></td><td><?= e($text) ?></td></tr>
        <?php endforeach; ?>
      </tbody>
    </table>
  </div>
</section>
<?php endforeach; ?>

<section class="card pad" aria-label="Jak se body sčítají">
  <h2>Jak se body sčítají</h2>
  <p>Body ze všech signálů se sečtou. Každá skupina má strop, aby se příbuzné signály nesčítaly donekonečna; signál nad stropem zůstane v detailu tisku vidět s poznámkou „strop skupiny“. Celkové skóre je nejvýš 100.</p>
  <p>Upozornění na konkrétní událost (návrh na schválení v 1. čtení, zkrácená lhůta, schválení Sněmovnou, nával pozměňovacích návrhů) dostane skóre tisku a malý bonus podle typu události.</p>
  <p>U každého tisku je v detailu oddíl „Proč skóre“ se všemi body a důvody.</p>
</section>

<section class="card pad" aria-label="Rozbor textu">
  <h2>Rozbor textu</h2>
  <p>Web stahuje texty návrhů zákonů a pozměňovacích návrhů ve Wordu. Pravidla v nich hledají odkazy na jiné zákony (přílepky), zpětné použití a změny lhůt pro vymáhání. Přílepek je změna zákona, který neuvádí název projednávaného návrhu a nemění ho ani jeho text. U návrhu, který v názvu žádné číslo zákona nemá (typicky zcela nový zákon), rozhoduje jen text návrhu: dokud ho nemáme stažený, přílepek netvrdíme.</p>
  <?php if ($aiOn): ?>
  <p>Texty navíc posuzuje jazykový model Claude. Hodnotí jen formu a postup: přílepek, zpětnou účinnost, zkrácení lhůt, prospěch úzké skupiny a zásadní novou úpravu bez připomínkového řízení. Každé zjištění musí doložit doslovnou citací; citace, která v textu není, se zahodí. Zpětnost ve prospěch veřejnosti (např. nové osvobození od poplatku) má nízkou závažnost. Nálezy se závažností <?= $verifyMin ?> a víc znovu posoudí silnější model a u nálezu je pak poznámka „potvrdil druhý jazykový model (AI), ne člověk“. U pozměňovacích návrhů se takový nález do skóre počítá naplno až po tomto ověření, do té doby nejvýš jako <?= $verifyMin - 1 ?>/10. Přílepek se posuzuje proti zákonům, které mění název i text samotného návrhu. Tisk s nálezem od <?= (int)$w['finding_ai_min'] ?>/10, který ověřil silnější model a doložil citací, je v hlavních nálezech na úvodní stránce i tehdy, když celkové skóre nedosahuje <?= (int)$w['finding_min'] ?> bodů (jinak jsou tam tisky od <?= (int)$w['finding_min'] ?> bodů).</p>
  <p>U pozměňovacích návrhů připravuje model ještě vysvětlení „v praxi“: co by se změnilo, kdyby návrh prošel, jaký je stav podle projednávaného návrhu a s pozměňovacím návrhem a koho se to týká. Je to popis, ne hodnocení, a do skóre nevstupuje. Model vychází jen z textu pozměňovacího návrhu a z dotčené části návrhu zákona; dnešní znění zákonů k dispozici nemá, proto srovnává hlavně s projednávaným návrhem. Co tvrdí odůvodnění předkladatele, uvádíme zvlášť jako jeho tvrzení. Vysvětlení se zobrazí jen tehdy, když je doložené doslovnou citací z textu a všechny částky a lhůty v něm jsou v textu změn nebo v dotčené části návrhu zákona; povolen je jen součet nebo rozdíl dvou čísel z textu. Čísla, která uvádí jen odůvodnění předkladatele, smějí být jen u jeho tvrzení a v příkladu. Odhady, kolika lidí se změna dotkne nebo co udělá s trhem, neděláme. Vysvětlení ke všem návrhům nejdřív napíše rychlý model. Věcné změny a návrhy s nálezem pak přepíše silnější model; u přesunů peněz v rozpočtu a vypuštění částí návrhu zůstává vysvětlení rychlého modelu. Modelový příklad smí přidat jen silnější model a je tak označen. Hotové vysvětlení pak ještě porovná s textem návrhu jiný, nezávislý model. Když najde chybu (údaj, který v textu není, tvrzení z odůvodnění vydávané za fakt, popis jiného návrhu, obrácenou podmínku), vysvětlení se nezobrazí a silnější model ho přepíše podle výtek; nové znění jde znovu do kontroly. Za chybu bereme i středně závažnou výtku k tomu, co se mění, ke stavu před a po a k dopadu v praxi, i když ji kontrolní model sám označí jen za drobnost. Vysvětlení, které kontrolou neprojde ani po dvou přepisech, na webu není. Kontrolu zvenčí může udělat i váš AI asistent: <a href="<?= e(url('zapojte-se')) ?>">zapojte se</a>.</p>
  <?php endif; ?>
  <p>Když psp.cz text návrhu nebo pozměňovacího návrhu vymění, uloží se nové znění jako další verze a rozbor se udělá znovu. Předchozí znění i dřívější rozbory zůstávají uložené: v detailu tisku vede odkaz „Historie“ na seznam verzí, rozdíl mezi nimi a změny závažnosti rozboru. Do skóre se počítá jen poslední verze. Texty a rozbory z minulého volebního období se uchovávají v archivu, ale ke stejně očíslovaným tiskům nového období se nepoužijí.</p>
</section>

<section class="card pad" aria-label="Příprava u vlády">
  <h2>Příprava u vlády (připomínkové řízení)</h2>
  <p>U tisku ukazujeme, jak návrh prošel přípravou u vlády. Údaje bereme z otevřených dat Úřadu vlády (portál ODok/VeKLEP), aktualizují se denně.</p>
  <ul>
    <li><b>Vládní návrh:</b> meziresortní připomínkové řízení (od–do, počet připomínkových míst), kdy návrh schválila vláda, důvod předložení (např. „mimo plán legislativních prací“) a udělené výjimky. Obvyklá délka připomínek jsou 4 týdny; kratší řízení označujeme. Když připomínkové řízení v datech nenajdeme, napíšeme „nedohledáno“ – mohlo proběhnout pod jiným názvem nebo u dřívější verze návrhu.</li>
    <li><b>Poslanecký, senátní a krajský návrh:</b> text nepřipravovalo ministerstvo. Vláda k němu ale zaujímá stanovisko a k tomu si někdy vyžádá připomínky (v 10. období u většiny takových návrhů, obvykle na 1–2 týdny). Ty se týkají stanoviska vlády, ne úprav návrhu.</li>
  </ul>
  <p><b>Upozornění na připravované zákony</b> (bez čísla tisku, skóre se neodvozuje od tisku): připomínkové řízení kratší než 10 dní má <?= Hlidac\AlertBuilder::UPCOMING_KINDS['prep_velmi'] ?> bodů (Závažné, jde i na sociální sítě), kratší než 3 týdny <?= Hlidac\AlertBuilder::UPCOMING_KINDS['prep_kratke'] ?> bodů (Pozor), předložení mimo plán legislativních prací vlády <?= Hlidac\AlertBuilder::UPCOMING_KINDS['prep_plan'] ?> bodů (Pozor); schválení návrhu vládou je běžná agenda. U <a href="<?= e(url('pripravovane', ['druh' => 'narizeni'])) ?>">připravovaných nařízení vlády</a> (do Sněmovny nejdou) upozorňujeme jen na připomínkové řízení kratší než 10 dní, <?= Hlidac\AlertBuilder::UPCOMING_KINDS['prep_narizeni'] ?> bodů (Pozor); obvyklé jsou u nich 3 týdny.</p>
  <p>Ze stejných dat je i přehled <a href="<?= e(url('pripravovane')) ?>">připravovaných zákonů</a>: vládní návrhy z tohoto volebního období, které ještě nemají číslo sněmovního tisku, rozdělené podle fáze (připomínkové řízení, vypořádání, vláda, schváleno). Kratší připomínky a nedohledané připomínkové řízení označujeme stejně jako u tisků.</p>
  <p class="muted small">Tyto údaje zatím do skóre nevstupují; body za poslanecký návrh zůstávají, jen jejich popis uvádí, zda si vláda připomínky vyžádala. Po několika týdnech dat zvážíme, zda a jak je započítat. Stanovisko Legislativní rady vlády a jednotlivé připomínky jsou u materiálu ve VeKLEP.</p>
</section>

<?php
  // spolehlivost rozboru AI (#7 bod 7) z uložených rozborů; počty se mění, jak přibývají ověřené texty
  $rel = (new Hlidac\Repo(db()))->aiReliability();
  $rc = Hlidac\AiReviewer::repeatConfig(config());
  $pct = fn(int $a, int $n): string => $n > 0 ? (string)round(100 * $a / $n) . ' %' : '–';
?>
<section class="card pad" id="spolehlivost-ai" aria-label="Spolehlivost rozboru AI">
  <h2>Jak ověřujeme rozbor AI</h2>
  <ul>
    <li><b>Opakované běhy u hraničních hodnocení.</b> Text, kterému rychlý model dá závažnost <?= $rc['min'] ?>–<?= $rc['max'] ?> (tam se rozhoduje, zda dostane body), posoudí celkem <?= $rc['runs'] ?>× a platí prostřední hodnota (medián). Jedno nahodilé hodnocení tak skóre neurčí.<?php if ($rel['runs']['n'] > 0): ?>
      Zatím u <?= $rel['runs']['n'] ?> textů: běhy se lišily nejvýš o 1 bod v <?= $pct($rel['runs']['stable'], $rel['runs']['n']) ?> případů (největší rozdíl <?= $rel['runs']['max_spread'] ?>), medián změnil, zda text dostane body, u <?= $rel['runs']['changed_points'] ?>.<?php endif; ?></li>
    <li><b>Silnější model ověřuje závažné nálezy</b> (od <?= $verifyMin ?>/10) a jen ty jdou do hlavních nálezů a na sítě.<?php if ($rel['high']['n'] > 0): ?>
      U <?= $rel['high']['n'] ?> ověřených nálezů se shodl s rychlým modelem (rozdíl nejvýš 1 bod) v <?= $pct($rel['high']['agree'], $rel['high']['n']) ?> případů, závažnost výrazně snížil u <?= $rel['high']['lower'] ?> a zvýšil u <?= $rel['high']['higher'] ?>.<?php endif; ?></li>
    <li><b>Namátková kontrola nízkých hodnocení.</b> Každý <?= $rc['sample_every'] ?>. text, kterému rychlý model dal méně než <?= $rc['sample_below'] ?>/10, posoudí i silnější model, aby se ukázalo, kolik problémů rychlý model přehlíží. Když silnější model najde závažný problém, jeho rozbor platí.<?php if ($rel['sample']['n'] > 0): ?>
      Ze <?= $rel['sample']['n'] ?> zkontrolovaných textů zvýšil závažnost tak, že text dostal body, u <?= $rel['sample']['to_points'] ?> (z toho na závažný nález <?= $rel['sample']['to_finding'] ?>).<?php else: ?> Výsledky přibudou po prvním ověřovacím běhu.<?php endif; ?></li>
  </ul>
  <p class="muted small">Jména předkladatelů v hlavičce, podpisu a názvu návrhu před odesláním modelu nahrazujeme značkou; jméno jinde v textu může zůstat. Rozbory vzniklé před <?= e(date('j. n. Y', strtotime(Hlidac\PersonNames::SINCE))) ?> je vidět mohly, proto je postupně posuzujeme znovu (verze promptu 3); dokud nový rozbor nevznikne, zůstává zobrazený ten původní. Měření na 32 PN (<a href="https://github.com/FrantisekJanos/cosepece/issues/209">#209</a>) u skutečných jmen průměrný rozdíl nenašlo; při pokusné záměně podpisu za jméno známého politika vyšla závažnost asi o 0,2 bodu z 10 vyšší. Citace z textu ověřujeme strojově, nález bez ověřené citace má nejvýš 2/10. Srovnání s hodnocením lidí (ruční kalibrace) zatím neproběhlo, čísla výše porovnávají dva modely mezi sebou.</p>
  <p class="small" id="hlaseni"><b>Našli jste chybu ve vysvětlení pozměňovacího návrhu?</b> U každého vysvětlení „v praxi“ je vpravo nahoře praporek. Otevře krátký formulář, kde označíte, která část nesedí, a můžete připsat, jak to má být správně. Hlášení nejdřív roztřídí jazykový model, který vyřadí reklamu, nesmysly a pokusy ovlivnit jeho chování; názory na návrh samotný nesbíráme. Po platném hlášení vysvětlení znovu porovná s textem návrhu silnější model. Váš text přitom nedostane, jen označenou část a ustanovení, která jmenujete a která v návrhu opravdu jsou. Vysvětlení buď potvrdí, nebo opraví; oprava musí projít stejnými pojistkami jako každé vysvětlení (citace doslova z textu, čísla jen z podkladů). Výsledek je pod vysvětlením větou „Po hlášení čtenáře znovu porovnal s textem silnější jazykový model (AI)“ s datem a slovy „opraveno“ nebo „beze změny“. Kontroluje model, ne člověk. <?php if ((new Hlidac\Reports(db(), config()))->publishes()): ?>Hlášení, které třídění označí jako platné, zveřejníme i s poznámkou jako podnět na GitHubu projektu, bez údajů o vás; formulář na to upozorňuje.<?php else: ?>Poznámku nezveřejňujeme.<?php endif; ?> Vaši IP adresu neukládáme, jen na hodinu její otisk kvůli omezení počtu hlášení. Vyřazená hlášení po 30 dnech mažeme.</p>
</section>

<?php
  // vyváženost (#128, posudek v PR #196): rozložení skóre podle typu a klubu předkladatele, živě z databáze
  // (app/Balance.php); poslanecké návrhy i podle fáze, aby šlo kluby srovnat ve stejné fázi projednávání
  $bal = Hlidac\Balance::compute(db(), config());
  $num = fn(?float $v): string => $v === null ? '–' : preg_replace('~,0$~', '', number_format($v, 1, ',', ''));
  $share = fn(int $a, int $n): string => $n > 0 ? ' <span class="muted">(' . (int)round(100 * $a / $n) . ' %)</span>' : '';
  $asOf = $bal['stav_k'] !== null && strtotime($bal['stav_k']) !== false ? 'stav k ' . date('j. n. Y G:i', strtotime($bal['stav_k'])) : 'aktuální stav';
  $rules = $bal['pravidla'];
  // řádky jedné skupiny poslaneckých návrhů: fáze postoupil / nepostoupil
  $billRows = function (string $label, array $g) use ($num, $share): string {
      $html = '';
      $first = true;
      foreach (Hlidac\Balance::PHASES as $phase => $phaseLabel) {
          $s = $g[$phase];
          $html .= '<tr' . ($first ? ' class="balance-group"' : '') . '>';
          if ($first) {
              $html .= '<th scope="row" rowspan="2">' . e($label) . '<br><span class="muted">' . (int)$g['navrhu'] . ' ' . ((int)$g['navrhu'] === 1 ? 'návrh' : ((int)$g['navrhu'] >= 2 && (int)$g['navrhu'] <= 4 ? 'návrhy' : 'návrhů')) . '</span></th>';
          }
          $html .= '<td>' . e($phaseLabel) . '</td><td class="num">' . (int)$s['navrhu'] . $share((int)$s['navrhu'], (int)$g['navrhu']) . '</td>'
              . '<td class="num">' . $num($s['median_skore']) . '</td><td class="num">' . $num($s['prumer_skore']) . '</td>'
              . '<td class="num">' . (int)$s['zavazne'] . '</td><td class="num">' . (int)$s['pozor'] . '</td>';
          foreach (array_keys(Hlidac\Balance::SIGNALS) as $key) {
              $html .= '<td class="num">' . $num(isset($s['prumer_bodu'][$key]) ? (float)$s['prumer_bodu'][$key] : null) . '</td>';
          }
          $html .= '</tr>';
          $first = false;
      }
      return $html;
  };
?>
<section class="card pad" id="vyvazenost" aria-label="Vyváženost">
  <h2>Vyváženost</h2>
  <p class="balance-lead"><b>Skóre měří postup projednávání. Návrh postoupí, jen když ho většina Sněmovny pustí dál, a většina signálů skóre vzniká až u návrhu, který postupuje. Proto víc bodů sbírají návrhy toho, kdo má ve Sněmovně většinu, ať je to kdokoli.</b> Stejná pravidla platí pro každou vládu a každou většinu.</p>
  <ul>
    <li><b>Doloženo:</b> pravidla skóre nepoužívají klub ani jméno předkladatele. Hlídá to automatický test: přepíše jména a kluby všech předkladatelů, přepočítá skóre a ověří, že se nezměnilo.</li>
    <li><b>Plyne z konstrukce skóre:</b> návrh, který postupuje, může nasbírat víc bodů než návrh, který skončí v 1. čtení. Kluby proto srovnáváme i ve stejné fázi projednávání.</li>
    <li><b>Doloženo není:</b> že rozbor AI hodnotí návrhy všech klubů stejně. Jména předkladatelů v hlavičce, podpisu a názvu návrhu model nevidí, jméno jinde v textu ale zůstat může (viz <a href="#spolehlivost-ai">Spolehlivost rozboru AI</a>). Test se stejným textem a jiným jménem v podpisu proběhl jen na 32 PN (<a href="https://github.com/FrantisekJanos/cosepece/issues/209">#209</a>). Klub předkladatele ani obsah návrhu se v něm neměnil, rovné zacházení s kluby tedy nedokládá.</li>
  </ul>
  <p>Tabulky nehodnotí kluby ani poslance, ukazují, jak na jejich návrhy dopadají stejná pravidla. Čísla se počítají z aktuálních dat (<?= e($asOf) ?>), stejná jsou v <a href="<?= e(url('data', [], 'api-vyvazenost')) ?>">API</a>.</p>

  <h3>Podle předkladatele</h3>
  <div class="table-wrap">
    <table class="table-compact balance-table">
      <caption>Popis, ne srovnání: vládní návrhy skoro všechny postupují, poslanecké většinou ne. <?= e(ucfirst($asOf)) ?>.</caption>
      <thead><tr><th>Předkladatel</th><th class="num">Návrhů</th><th class="num">Medián skóre</th><th class="num">Průměr skóre</th><th class="num">Závažné</th><th class="num">Pozor</th></tr></thead>
      <tbody>
        <?php foreach ($bal['predkladatele'] as $r): ?>
          <tr><td><?= e($r['nazev']) ?></td><td class="num"><?= (int)$r['navrhu'] ?></td><td class="num"><?= $num($r['median_skore']) ?></td><td class="num"><?= $num($r['prumer_skore']) ?></td><td class="num"><?= (int)$r['zavazne'] ?></td><td class="num"><?= (int)$r['pozor'] ?></td></tr>
        <?php endforeach; ?>
      </tbody>
    </table>
  </div>
  <p class="small muted">Vládní návrhy zpravidla prošly připomínkovým řízením na ministerstvech, proto za něj body nedostávají, ani když bylo krátké (viz <a href="#omezeni">Co skóre nevidí</a>). Poslanecké, senátní a krajské body dostávají. Poslanecký návrh dostane <?= (int)$rules['body_pripominky_postupuje'] ?> bodů, když postupuje projednáváním, jinak <?= (int)$rules['body_pripominky_nepostupuje'] ?>. Vládní a poslanecké návrhy jsou v různé fázi a mají jiné signály, podobný medián proto neznamená vyváženost a rozdílný nerovnováhu.</p>

  <h3>Poslanecké návrhy podle klubu a fáze</h3>
  <div class="table-wrap">
    <table class="table-compact balance-table balance-phase">
      <caption>Návrh postoupí, jen když ho většina Sněmovny pustí dál. Srovnávejte řádky stejné fáze. <?= e(ucfirst($asOf)) ?>.</caption>
      <thead><tr><th>Klub</th><th>Fáze</th><th class="num">Návrhů</th><th class="num">Medián skóre</th><th class="num">Průměr skóre</th><th class="num">Závažné</th><th class="num">Pozor</th>
        <?php foreach (Hlidac\Balance::SIGNALS as [$label]): ?><th class="num"><?= e($label) ?></th><?php endforeach; ?></tr></thead>
      <tbody>
        <?= $billRows('Všechny poslanecké návrhy', $bal['poslanecke_celkem']) ?>
        <?php foreach ($bal['kluby_navrhy'] as $r): ?>
          <?= $billRows($r['nazev'], $r) ?>
        <?php endforeach; ?>
      </tbody>
    </table>
  </div>
  <p class="small muted">Klub prvního předkladatele ke dni předložení. Kluby jsou abecedně. Kluby s méně než <?= (int)$rules['min_skupina_navrhy'] ?> návrhy jsou „ostatní kluby“, návrhy bez určeného klubu „neurčeno“. Návrh, který podepsal i jediný poslanec jiného klubu, je „napříč kluby“. „Postoupil“ znamená, že návrh postoupil do 2. čtení nebo byl schválen už v 1. čtení. Medián, průměr a body po signálech ukazujeme až od <?= (int)$rules['min_pro_median'] ?> návrhů. Ve sloupcích za počty Pozor jsou průměrné body na návrh ve skupinách signálů (PN = pozměňovací návrhy, téma = citlivá oblast, souhrnná novela a sledovaný zákon). Rozdíly mezi kluby vznikají hlavně z fáze: postupující návrh dostane za připomínkové řízení <?= (int)$rules['body_pripominky_postupuje'] ?> bodů místo <?= (int)$rules['body_pripominky_nepostupuje'] ?> a jen u něj mohou přibýt body za pozměňovací návrhy a zrychlený postup (schválení už v 1. čtení, zkrácená lhůta).</p>

  <h3>Pozměňovací návrhy podle klubu</h3>
  <div class="table-wrap">
    <table class="table-compact balance-table">
      <caption>Popis, ne důkaz: pozměňovací návrhy klubů se liší obsahem. <?= e(ucfirst($asOf)) ?>.</caption>
      <thead><tr><th>Klub</th><th class="num">Pozměňovacích návrhů</th><th class="num">Posoudil rozbor AI</th><th class="num">Nález AI od <?= (int)$rules['ai_nalez_od'] ?>/10</th><th class="num">Přílepek</th></tr></thead>
      <tbody>
        <?php foreach ($bal['kluby_pn'] as $r): ?>
          <tr><td><?= e($r['nazev']) ?></td><td class="num"><?= (int)$r['pn'] ?></td><td class="num"><?= (int)$r['posouzeno_ai'] ?></td><td class="num"><?= (int)$r['ai_nalez'] ?><?= $share((int)$r['ai_nalez'], (int)$r['posouzeno_ai']) ?></td><td class="num"><?= (int)$r['prilepek'] ?><?= $share((int)$r['prilepek'], (int)$r['pn']) ?></td></tr>
        <?php endforeach; ?>
      </tbody>
    </table>
  </div>
  <p class="small muted">Klub předkladatele ke dni podání. Kluby s méně než <?= (int)$rules['min_skupina_pn'] ?> návrhy jsou „ostatní kluby“, návrhy bez určeného klubu „neurčeno“. Nálezy AI a přílepky počítáme stejně jako skóre: nález od <?= (int)$rules['ai_nalez_od'] ?>/10 až po ověření silnějším modelem, přílepek bez zákonů, které mění sám projednávaný návrh, a bez změn, u kterých rozbor AI potvrdil souvislost s předmětem návrhu. Tabulka je jen popis. Pozměňovací návrhy různých klubů se liší obsahem, takže rozdílný podíl nálezů zaujatost modelu nedokazuje a stejný podíl ji nevylučuje. Kluby podávají různý počet návrhů, proto porovnávejte podíly v závorce, ne samotné počty.</p>
<?php if (($vid = $bal['videa']) !== null): ?>
  <?php
    // videa na sociálních sítích (#128, podklady v #185): k čemu vznikla a podle klubu předkladatele PN
    $pct = fn(?float $v): string => $v === null ? '–' : number_format($v, 1, ',', '') . ' %';
    $day = fn(?string $d): string => $d !== null ? date('j. n. Y', strtotime($d)) : '–';
    $plural = fn(int $n, string $one, string $few, string $many): string => $n . ' ' . ($n === 1 ? $one : ($n >= 2 && $n <= 4 ? $few : $many));
    $billParts = [];
    foreach ($vid['navrhy'] as $t) {
        $part = e(mb_strtolower($t['nazev'])) . ' ' . (int)$t['videi'];
        if ($t['typ'] === 'poslanecký' && (int)$vid['navrhy_poslancu_napric'] > 0) {
            $part .= ' (z toho ' . (int)$vid['navrhy_poslancu_napric'] . ' k návrhům poslanců z více klubů)';
        }
        $billParts[] = $part;
    }
    $pick = fn(array $p): string => implode(', ', array_filter([
        $p['clovek'] > 0 ? 'člověk ' . (int)$p['clovek'] : '', $p['program'] > 0 ? 'program ' . (int)$p['program'] : '',
        $p['neuvedeno'] > 0 ? 'u ' . (int)$p['neuvedeno'] . ' data výběr neuvádějí' : '']));
    $other = array_values(array_filter($vid['kluby_pn'], fn(array $r): bool => $r['klub'] === Hlidac\Balance::OTHER))[0] ?? null;
  ?>
  <h3 id="vyvazenost-videa">Videa na sociálních sítích</h3>
  <p>Od <?= e($day($vid['od'])) ?> do <?= e($day($vid['do'])) ?> jsme zveřejnili <?= e($plural((int)$vid['videi'], 'video', 'videa', 'videí')) ?>: <?= (int)$vid['k_navrhu'] ?> k celému návrhu zákona a <?= (int)$vid['k_pn'] ?> k jednotlivým pozměňovacím návrhům.<?php if ($billParts !== []): ?> Videa k celým návrhům podle předkladatele: <?= implode(', ', $billParts) ?>.<?php endif; ?> Videa k pozměňovacím návrhům ukazuje tabulka podle klubu předkladatele ke dni podání. Vedle počtu videí je počet pozměňovacích návrhů, které klub v tomto volebním období podal, protože kluby jich nepodávají stejně.</p>
  <div class="table-wrap">
    <table class="table-compact balance-table">
      <caption>Popis, ne hodnocení: tabulka ukazuje, k návrhům kterých klubů videa vznikla. <?= e(ucfirst($asOf)) ?>.</caption>
      <thead><tr><th>Klub předkladatele</th><th class="num">Videa</th><th class="num">Podíl videí</th><th class="num">Podané PN</th><th class="num">Podíl PN</th></tr></thead>
      <tbody>
        <?php foreach ($vid['kluby_pn'] as $r): ?>
          <tr><td><?= e($r['nazev']) ?><?php if ($r['kluby'] !== []): ?> <span class="muted">(<?= e(implode(', ', $r['kluby'])) ?>)</span><?php endif; ?></td><td class="num"><?= (int)$r['videi'] ?></td><td class="num"><?= e($pct($r['podil_videi'])) ?></td><td class="num"><?= $r['pn'] > 0 ? (int)$r['pn'] : '–' ?></td><td class="num"><?= e($pct($r['podil_pn'])) ?></td></tr>
        <?php endforeach; ?>
        <tr class="balance-group"><th scope="row">celkem</th><td class="num"><?= (int)$vid['k_pn'] ?></td><td></td><td class="num"><?= (int)array_sum(array_column($vid['kluby_pn'], 'pn')) ?></td><td></td></tr>
      </tbody>
    </table>
  </div>
  <ul class="small muted">
    <li>Podíl videí počítáme z <?= e($plural((int)$vid['zaklad_podilu_videi'], 'videa', 'videí', 'videí')) ?> k pozměňovacím návrhům jednoho určeného klubu. Podané PN jsou za celé volební období (<?= e($day($vid['pn_od'])) ?> – <?= e($day($vid['pn_do'])) ?>). Videa ale vznikají až od <?= e($day($vid['od'])) ?>: kdybychom počítali jen návrhy podané od té doby, vyšly by podíly klubů jinak. Kluby jsou abecedně. Samostatně ukazujeme klub od <?= (int)Hlidac\Balance::MIN_GROUP_VIDEOS ?> videí<?= $other !== null ? ', menší jsou v řádku „ostatní kluby“' : '' ?>.</li>
    <li>Kdo vybral, k čemu video vznikne: u videí k pozměňovacím návrhům <?= e($pick($vid['vyber']['k_pn'])) ?>; u videí k celým návrhům <?= e($pick($vid['vyber']['k_navrhu'])) ?>.</li>
    <li>Počet videí se nerovná počtu návrhů: videa k pozměňovacím návrhům se týkají <?= e($plural((int)$vid['pn_ruznych'], 'návrhu', 'různých návrhů', 'různých návrhů')) ?>, k jednomu návrhu může vzniknout víc videí.<?php if ($vid['nejvic_k_tisku'] !== null && (int)$vid['k_pn'] > 0): ?> Nejvíc videí k pozměňovacím návrhům (<?= (int)$vid['nejvic_k_tisku']['videi'] ?> z <?= (int)$vid['k_pn'] ?>) se týká tisku <a href="<?= e(url('tisk', ['ct' => (int)$vid['nejvic_k_tisku']['ct']])) ?>"><?= (int)$vid['nejvic_k_tisku']['ct'] ?></a>.<?php endif; ?></li>
    <li>„Napříč kluby“ jsou videa k víc pozměňovacím návrhům předkladatelů z různých klubů. „Neurčeno“ jsou videa k návrhům, u kterých klub předkladatele v datech chybí, například protože návrh už v otevřených datech Sněmovny není. Klub nedomýšlíme z jiných zdrojů. Videa o legislativní stopě v součtech nejsou, netýkají se předkladatele.<?php if ((int)$vid['smazanych'] > 0): ?> Nepočítáme ani <?= e($plural((int)$vid['smazanych'], 'video, které', 'videa, která', 'videí, která')) ?> jsme ze všech sítí smazali.<?php endif; ?></li>
  </ul>
<?php endif; ?>
</section>

<section class="card pad" id="odpovednost" aria-label="Upozornění a omezení odpovědnosti">
  <h2>Upozornění a omezení odpovědnosti</h2>
  <ul>
    <li><b>Automatické zpracování.</b> Web vzniká automaticky z otevřených dat Poslanecké sněmovny a Úřadu vlády. Data mohou být neúplná, opožděná nebo chybná už u zdroje, nebo se mohou zkreslit při zpracování.</li>
    <li><b>Co na webu píše umělá inteligence.</b> Titulky, shrnutí, hodnocení závažnosti a jejich odůvodnění, vysvětlení „co by se změnilo v praxi“, odpovědi chatu a texty a popisky videí připravují jazykové modely (Claude od společnosti Anthropic). Výstupy AI označujeme štítkem <?= View::aiTag() ?> přímo u textu. Pokud někde štítek chybí, napište nám. Kontrolu dělá jiný jazykový model a strojové ověření citací, ne člověk. Odpovědi chatu nikdo předem nečte.</li>
    <li><b>Umělá inteligence se může mýlit.</b> Model může špatně pochopit text, přehlédnout souvislost, nadsadit nebo podcenit závažnost a převzít tvrzení předkladatele jako fakt. Při celkové kontrole 28. 11. 2026 jsme u zhruba šestiny vysvětlení „v praxi“ našli chybu a opravili ji. Rozhodující je vždy původní text na psp.cz a ve Sbírce zákonů.</li>
    <li><b>Skóre není obvinění.</b> Skóre počítají pravidla z veřejné metodiky na této stránce, část bodů dává rozbor AI. Hodnotí postup a formu projednávání, ne politický obsah zákona; netvrdí, že někdo jednal protiprávně nebo v něčím zájmu. Web informuje o postupu, neovlivňuje volby, nehodnotí osoby ani strany a neradí, koho volit.</li>
    <li><b>Není to právní rada ani oficiální informace.</b> Závazné je znění na <a href="https://www.psp.cz">psp.cz</a> a ve Sbírce zákonů (<a href="https://www.e-sbirka.cz">e-Sbírka</a>). Před citací nebo dalším použitím údaje ověřte v původním zdroji; odkazy na něj jsou u každého tisku.</li>
    <li><b>Odpovědnost.</b> Údaje poskytujeme tak, jak jsou, bez záruky úplnosti a správnosti. V rozsahu, který připouští zákon, neodpovídáme za škodu vzniklou jejich použitím.</li>
    <li><b>Opravy.</b> Chybu ve vysvětlení nahlásíte praporkem přímo u něj, jinak <?php if ((string)config('issues_url', '') !== ''): ?><a href="<?= e((string)config('issues_url', '')) ?>">na GitHubu</a><?php else: ?>na GitHubu<?php endif; ?> nebo e-mailem (viz <a href="<?= e(url('provozovatel')) ?>">Provozovatel a kontakt</a>). Opravy zveřejňujeme na stránce <a href="<?= e(url('zmeny')) ?>">Co jsme změnili</a>.</li>
    <li><b>Přebírání.</b> Kdo naše texty od AI dál zveřejňuje (z API, přes MCP nebo citací), má je označit jako texty od AI a odkázat na zdroj.</li>
    <li><b>Provozovatel.</b> Kdo web provozuje a odpovídá za obsah, je na stránce <a href="<?= e(url('provozovatel')) ?>">Provozovatel a kontakt</a>.</li>
  </ul>
</section>

<?php $ga4On = View::ga4Id((array)config('ga4', [])) !== ''; ?>
<section class="card pad" id="cookies" aria-label="Měření návštěvnosti a cookies">
  <h2>Měření návštěvnosti a cookies</h2>
  <ul>
    <li><b>Umami bez cookies.</b> Základní návštěvnost měříme nástrojem Umami na vlastním serveru. Neukládá cookies ani osobní údaje a respektuje nastavení „Do Not Track“.</li>
    <?php if ($ga4On): ?>
    <li><b>Google Analytics jen se souhlasem.</b> Pokud v liště souhlas dáte, načte se Google Analytics 4. Uloží cookies <code>_ga</code> a <code>_ga_…</code> (platí až 2 roky) a Google dostane adresu navštívené stránky, údaje o prohlížeči a přibližnou polohu. Bez souhlasu se Google Analytics vůbec nenačte. Reklamní funkce jsou vypnuté.</li>
    <li><b>Změna rozhodnutí.</b> Souhlas můžete kdykoli změnit odkazem „Nastavení cookies“ v patičce stránky. Odmítnutí smaže cookies Google Analytics. Vaši volbu si pamatujeme v prohlížeči 12 měsíců.</li>
    <?php endif; ?>
  </ul>
</section>

<section class="card pad" id="omezeni" aria-label="Omezení">
  <h2>Co skóre nevidí</h2>
  <ul>
    <li><b>Krátké nebo vynechané připomínkové řízení u vládních návrhů.</b> Údaje Úřadu vlády o připomínkovém řízení ukazujeme u připravovaných návrhů, body za krátké nebo vynechané řízení ale vládní návrh nedostává. Poslanecký návrh dostane body vždy, protože připomínkovým řízením neprochází.</li>
    <li><b>Které pozměňovací návrhy prošly.</b> U tisků po 3. čtení ukazujeme u každého písemného pozměňovacího návrhu, zda byl přijat, zamítnut, nehlasovalo se o něm (stal se nehlasovatelným), nebo ve 2. čtení vůbec nezazněl. Bereme to ze souhrnu pozměňovacích návrhů, stenozáznamu (zpravodaj před hlasováním řekne písmeno návrhu) a výsledku hlasování, bez AI. Kde to nejde přiřadit jednoznačně, uvádíme „nelze určit“. Do skóre to zatím nevstupuje: návrh se stejným skóre tedy může obsahovat přílepek, který neprošel.</li>
    <li><b>Senát a veto.</b> U tisku ukazujeme, jak návrh dopadl v Senátu (schválen, vrácen s pozměňovacími návrhy, zamítnut, Senát se jím odmítl zabývat nebo se ve lhůtě nevyjádřil), zda Sněmovna Senát nebo veto prezidenta přehlasovala, a posíláme na to upozornění. Do skóre to zatím nevstupuje: zamítnutí i přehlasování jsou běžné ústavní postupy a jejich váhu chceme nejdřív ověřit na datech.</li>
    <li>Politický obsah a dopady zákona. Velká, ale řádně připravená vládní změna může mít nízké skóre.</li>
    <li>Jak se hlasovalo a v kolik hodin.</li>
    <li>Kroky mimo Sněmovnu, např. změny jednacího řádu vlády nebo výběrová řízení.</li>
    <li>Které pozměňovací návrhy byly platně podány ve 2. čtení; Sněmovna to v otevřených datech neeviduje.</li>
  </ul>
  <p class="muted small">Váhy jsou nastavitelné a mohou se po kalibraci měnit; tato stránka vždy ukazuje aktuální hodnoty.<?php if ((string)config('issues_url', '') !== ''): ?> <a href="<?= e((string)config('issues_url', '')) ?>">Nesouhlasíte s hodnocením? Napište nám.</a><?php endif; ?></p>
</section>
<?php
View::footer();
