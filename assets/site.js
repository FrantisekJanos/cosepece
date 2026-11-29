// Drobné chování stránek bez vložených skriptů (Content-Security-Policy povoluje jen skripty ze souborů).
// Každá část běží jen tam, kde je její prvek; bez JavaScriptu stránky fungují dál (odkazy, otevřené menu).
(function () {
  'use strict';

  // telefon: tlačítko Menu otevírá a zavírá menu (třída nav-open na hlavičce). Bez skriptu funguje jako
  // odkaz na kotvu #menu, kterou CSS otevře přes :target; zbylou kotvu z adresy proto převezmeme do třídy.
  var toggle = document.querySelector('.nav-toggle');
  var header = toggle && toggle.closest('.top');
  if (header) {
    var setMenu = function (open) {
      header.classList.toggle('nav-open', open);
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      toggle.setAttribute('aria-label', open ? 'Zavřít menu' : 'Otevřít menu');
    };
    if (location.hash === '#menu') {
      history.replaceState(null, '', location.pathname + location.search);
      setMenu(true);
    }
    toggle.addEventListener('click', function (ev) {
      ev.preventDefault();
      setMenu(!header.classList.contains('nav-open'));
    });
    // odkaz s rolí tlačítka: mezerník jako u skutečného tlačítka
    toggle.addEventListener('keydown', function (ev) {
      if (ev.key === ' ') { ev.preventDefault(); toggle.click(); }
    });
    document.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && header.classList.contains('nav-open')) { setMenu(false); toggle.focus(); }
    });
  }

  // přehled: odkryje další 3 nálezy bez načtení stránky (bez JS funguje odkaz ?n=)
  var more = document.getElementById('findings-more');
  if (more) {
    more.addEventListener('click', function (ev) {
      ev.preventDefault();
      var hidden = document.querySelectorAll('#nalezy .finding[hidden]');
      for (var i = 0; i < 3 && i < hidden.length; i++) { hidden[i].hidden = false; }
      var left = hidden.length - Math.min(3, hidden.length);
      if (left === 0) { more.parentNode.remove(); } else { more.querySelector('span').textContent = '(zbývá ' + left + ')'; }
    });
  }

  // stránka MCP: kopírování tokenu do schránky
  document.querySelectorAll('[data-copy]').forEach(function (b) {
    b.addEventListener('click', function () {
      var t = document.getElementById(b.getAttribute('data-copy')).textContent;
      (navigator.clipboard ? navigator.clipboard.writeText(t) : Promise.reject()).then(
        function () { b.textContent = 'Zkopírováno'; },
        function () { b.textContent = 'Označte a zkopírujte ručně'; });
    });
  });

  // detail tisku: odkaz na konkrétní PN (#pn-123, např. z hledání) rozbalí skryté návrhy a posune se na něj;
  // i při změně kotvy na téže stránce (výběr z našeptávače stránku znovu nenačte)
  function showAmendment() {
    var el = location.hash.indexOf('#pn-') === 0 ? document.getElementById(location.hash.slice(1)) : null;
    var box = el && el.closest('details');
    if (box && !box.open) { box.open = true; el.scrollIntoView(); }
  }
  if (document.querySelector('.pn-item')) {
    showAmendment();
    window.addEventListener('hashchange', showAmendment);
  }
})();
