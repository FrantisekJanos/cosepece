<?php
// Provozovatel a kontakt (impressum): kdo web provozuje, kdo odpovídá za obsah, kam psát opravy a stížnosti
// a jak pracujeme s AI (AI Act čl. 50, GDPR čl. 13, audit #126 D8). Jména a e-mail nejsou v repozitáři,
// čtou se z config.php → provozovatel; dokud tam nejsou, stránka ukáže jen kontakt přes GitHub.

declare(strict_types=1);

require_once __DIR__ . '/app/bootstrap.php';

use Hlidac\View;

$op = (array)config('provozovatel', []);
$name = trim((string)($op['nazev'] ?? ''));
$seat = trim((string)($op['sidlo'] ?? ''));
$email = trim((string)($op['email'] ?? ''));
$email = filter_var($email, FILTER_VALIDATE_EMAIL) !== false ? $email : '';
$days = max(0, (int)($op['lhuta_dni'] ?? 0));
// odpovědné osoby: [jméno, za co odpovídá]; neúplné řádky se vynechají
$people = [];
foreach ((array)($op['osoby'] ?? []) as $p) {
    $who = trim((string)($p['jmeno'] ?? ''));
    $role = trim((string)($p['role'] ?? ''));
    if ($who !== '' && $role !== '') {
        $people[] = [$who, $role];
    }
}
$issues = (string)config('issues_url', '');
$repoUrl = 'https://github.com/FrantisekJanos/cosepece';
$filled = $name !== '' && $people !== [] && $email !== '';

View::header('Provozovatel a kontakt', 'provozovatel',
    'Kdo Hlídač zákonů provozuje, kdo odpovídá za obsah, kam psát opravy a stížnosti a jak pracujeme s umělou inteligencí.');
?>
<section class="hero">
  <div>
    <h1>Provozovatel a kontakt</h1>
    <p class="lead">Kdo web provozuje a odpovídá za obsah, kam psát opravy a stížnosti a jak pracujeme s umělou inteligencí.</p>
  </div>
</section>

<section class="card pad" aria-label="Provozovatel">
  <h2>Provozovatel</h2>
  <?php if ($filled): ?>
  <p><strong><?= e($name) ?></strong><?= $seat !== '' ? ', ' . e($seat) : '' ?></p>
  <ul>
    <?php foreach ($people as [$who, $role]): ?>
    <li>Za <?= e($role) ?> odpovídá <strong><?= e($who) ?></strong>.</li>
    <?php endforeach; ?>
  </ul>
  <p>Texty o webu (třeba na stránce <a href="<?= e(url('zmeny')) ?>">Co jsme změnili</a>) a úpravy kódu píšeme s pomocí AI. Před zveřejněním je čte a schvaluje odpovědná osoba.</p>
  <?php else: ?>
  <p>Údaje o provozovateli a odpovědných osobách doplníme. Do té doby nás kontaktujte přes GitHub (níže).</p>
  <?php endif; ?>
</section>

<section class="card pad" aria-label="Kontakt">
  <h2>Kontakt, opravy a stížnosti</h2>
  <ul>
    <?php if ($email !== ''): ?><li>E-mail: <a href="mailto:<?= e($email) ?>"><?= e($email) ?></a></li><?php endif; ?>
    <?php if ($issues !== ''): ?><li>GitHub: <a href="<?= e($issues) ?>">podněty a hlášení chyb</a> (veřejné)</li><?php endif; ?>
    <li>Chybu ve vysvětlení „co by se změnilo v praxi“ nahlásíte praporkem přímo u něj.</li>
  </ul>
  <p>Žádosti o opravu nebo odstranění údajů a stížnosti posílejte <?= $email !== '' ? 'e-mailem' : 'přes GitHub' ?><?= $days > 0 ? ', odpovídáme do ' . $days . ' dní' : '' ?>. Opravy zveřejňujeme na stránce <a href="<?= e(url('zmeny')) ?>">Co jsme změnili</a>.</p>
</section>

<section class="card pad" aria-label="Jak pracujeme s AI">
  <h2>Jak pracujeme s umělou inteligencí</h2>
  <p>Titulky, shrnutí, hodnocení závažnosti textů a jejich odůvodnění a vysvětlení „co by se změnilo v praxi“ píšou jazykové modely (Claude od společnosti Anthropic). Takové texty označujeme štítkem <?= View::aiTag() ?> přímo u textu. Kontrolu dělá jiný jazykový model a strojové ověření citací, ne člověk: texty od AI nikdo před zveřejněním ručně nečte. Proto se mohou mýlit a rozhoduje vždy původní text na psp.cz.</p>
  <p>Web informuje o postupu projednávání, neovlivňuje volby, nehodnotí osoby ani strany a neradí, koho volit. Podrobnosti jsou v <a href="<?= e(url('metodika', [], 'odpovednost')) ?>">upozornění a omezení odpovědnosti</a>.</p>
</section>

<section class="card pad" aria-label="Osobní údaje">
  <h2>Osobní údaje</h2>
  <p>Správcem osobních údajů je provozovatel<?= $filled ? '' : ' (údaje doplníme)' ?>. Zpracovateli jsou Anthropic (jazykové modely), OpenAI (vyhledávání v textech podle významu), Cloudflare (ochrana formulářů před roboty) a Google (měření návštěvnosti, jen s vaším souhlasem).</p>
</section>

<section class="card pad" aria-label="Zdrojový kód">
  <h2>Zdrojový kód</h2>
  <p>Kód webu je veřejný pod licencí AGPL-3.0: <a href="<?= e($repoUrl) ?>">github.com/FrantisekJanos/cosepece</a>. Data jsou z <a href="https://www.psp.cz/sqw/hp.sqw?k=1300">otevřených dat Poslanecké sněmovny</a> a Úřadu vlády.</p>
</section>
<?php
View::footer();
