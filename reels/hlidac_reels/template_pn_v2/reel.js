// Šablona Reelu „kotva a panel“ (template_pn_v2) pro nové formáty k jednomu PN (návrh reels-iterace-2026-12, oddíl 2).
// Kotva (rubrika, číslo PN, titulek, autor, tisk) je v úvodu velká uprostřed, po 3 s se jedním pohybem zmenší nahoru
// a od 4. s se nemění ani nehýbe. Mění se jen panel (nejvýš 3 kroky, kroky se odhalují a zůstávají); přechod panelu
// = starý obsah zeslábne (0,2 s), nový vyjede o 24 px zdola (0,3 s). Pod panelem průběh (tečky a nadpisy panelů),
// dole stálá patka. Stěrka přes celou obrazovku se nepoužívá.
// Vizuální styly (karta.styl, majitel 2026-12-11): zaklad = popsaný vzhled; podpis = podpis značky podle posudku Fabla
// (reels-iterace-2026-12/08, doporučení 1–3): úvodní úder (číslo PN v úvodu zvětšené, pop + hit, blikající čtverec
// rubriky), zvuk ke každému prvku panelu, červený závěr jako template_pn_v1 (červená stěrka přes posledních 0,2 s
// před závěrem, celý snímek #E4002B, kotva zůstane na místě a ztmavne, logo padá po písmenech) a „Hlídač zákonů“
// v patce. Červená a stěrka jen v závěru; délka videa je v obou stylech stejná.
// Rozhraní shodné s v1–v3: loadCard(card, orientation), fit(), seek(t), duration(), sceneIds(), measureBlocks(),
// audioCues(), coverTime(); navíc panelTimes() (délky panelů pro test). Stav obrazu závisí jen na t.
// Formáty (FORMATS): F2 = stopa, F3 = predpo a priklad; F4 přidá jen další položku s vlastními panely.
// Karta stopa: format = "stopa", reasons = [], score = 0, data v karta.stopa:
//   cislo, druh (stopa | dodatek), autor {jmeno, klub, spolu}, podano ("RRRR-MM-DD HH:MM"), url
//   k_pn {cislo, co_meni, ai, citace, zdroj, stav, stav_text, url}
//   podnet {rezim: citace | obecne, casti: [doslovné části bez jména fyzické osoby], zdroj}
//   zakon {cislo, nazev, veta, veta_oduvodneni}   (null u dodatku: krok o zákonu vypadne)
// Karta predpo („Co by se změnilo“, F3): data v karta.predpo:
//   cislo, autor, podano, url
//   zmena {pred_lab, pred, po_lab, po, rozdil, citace, zdroj}   (bez pred a po se formát nestaví)
//   praxe {text, ai, koho: [≤ 3 štítky]}
//   vysledek {stav, text, hlasovani: [{cislo, datum, pro, proti, zdrzel, url, …}], stanoviska}, faze_text
//   (stav PN: rozhodnutý výsledek jen s doloženým hlasováním, nerozhodující stav pevným textem NEUTRAL, pnState)
//   znak {typ, text, zdroj}, ferove   (férová věta jen spolu se znakem)
// Karta priklad („Pozměňovák na příkladu“, F3): data v karta.priklad:
//   cislo, autor, podano, url, koho {stitky, veta, ai}, priklad {kroky: [2–3 věty], ai}, doklad {citace, zdroj},
//   vysledek {stav, hlasovani}, stav_text   (bez kroků příkladu se formát nestaví; stav_text jen u nerozhodujícího
//   stavu, rozhodnutý výsledek jen s doloženým hlasováním, pnState)
// Kotva: volitelně karta.pn_autor = [{cislo, jmeno, klub, spolu}] ze serveru (klub ke dni podání) má přednost.
(function () {
  'use strict';

  // záloha pro zkratky psp.cz; server posílá už popisek z Clubs::label() (PHP), páry se musí shodovat
  var KLUBY = { ANO2011: 'ANO', TOP09: 'TOP 09', MS: 'Motoristé', 'Nezařaz': 'nezařazení', 'Nezařazení': 'nezařazení' };
  var KOTVA = 4;          // úvodní scéna s2-kotva (s)
  var SHRINK_AT = 3;      // velká kotva do 3. s, pak zmenšení nahoru
  var SHRINK = 0.5;
  var COVER = 2.8;        // obálka (snímek 0): velká kotva po náběhu, před zmenšením
  var END = 3;            // závěr s2-end
  var MIN_TOTAL = 15;
  var FADE = 0.2;         // starý obsah panelu zeslábne
  var SLIDE = 0.3;        // nový obsah vyjede
  var RISE = 24;          // o kolik px zdola
  var MAX_STEPS = 3;
  // délka panelu = max(7, 1,5 + slova / 2,8 + 0,6 × kroky) s, strop 12 s (slova = všechna slova panelu i s citací)
  var PANEL_MIN = 7, PANEL_MAX = 12;
  // kotva: k = měřítko po zmenšení (v úvodu 1), x a y = levý horní roh po zmenšení (na šířku svisle na střed mid),
  // safe = bezpečná zóna [vlevo, nahoře, vpravo, dole], do jejíhož středu se kotva v úvodu postaví
  var GEO = {
    portrait: { k: 0.8, x: 60, y: 150, safe: [60, 150, 1020, 1580] },
    landscape: { k: 0.8, x: 80, mid: 520, safe: [60, 60, 1860, 1020] }
  };
  var BANNER_GAP = 24;    // mezera mezi velkou kotvou a štítkem AI pod ní
  // styl podpis
  var WIPE = 0.2;         // červená stěrka přes konec posledního panelu (s)
  var INTRO_ZOOM = 1.6;   // zvětšení řádku s číslem PN v úvodu (zmenší se, když by se kotva nevešla)
  var BLINK = 2.5;        // blikání čtverce rubriky v úvodu (Hz), po SHRINK_AT stojí
  var LOGO = 'cosepece.cz';

  // pevné texty formátu stopa (model ani karta je nepíší; {cislo} = číslo dokumentu)
  var STOPA = {
    notNew: 'Není to nový pozměňovací návrh. Text zákona nemění.',
    registered: 'Sněmovna ho eviduje mezi pozměňovacími návrhy pod číslem {cislo}.',
    lead: 'V textu stojí:',
    omitted: 'Jméno fyzické osoby vynecháváme.',
    general: 'Text uvádí, že podnět a návrh znění poskytl subjekt mimo Sněmovnu.',
    fullText: 'Celé znění: psp.cz, dokument {cislo}.'
  };
  var GAP = ' […], ';     // místo vynechané fyzické osoby mezi doslovnými částmi citace

  // pevné texty formátů predpo a priklad
  var F3 = {
    waiting: 'Čeká na hlasování ve 3. čtení',
    koho: 'Koho se týká',
    aiSummary: 'shrnutí AI',
    aiExample: 'příklad AI, ne skutečný případ'
  };
  // verdikt v pruhu hlasování (predpo) a ve štítku stavu (priklad); jen stavy s doloženým hlasováním
  var VERDIKT = { prijat: 'PŘIJAT', zamitnut: 'ZAMÍTNUT', castecne: 'PŘIJAT ZČÁSTI' };
  var VERDIKT_SHORT = { prijat: 'přijat', zamitnut: 'zamítnut', castecne: 'přijat zčásti' };
  // nerozhodující stavy PN: text stavu v predpo (priklad bere stav_text z karty, normalizace ho dá jen k těmto stavům)
  var NEUTRAL = { ceka: F3.waiting, nehlasovatelny: 'Nehlasovalo se o něm', nezaznel: 'Nezazněl ve 2. čtení' };
  var SEATS = 200;        // pruh hlasování = 200 poslanců
  var PAPER = [244, 241, 234], GREY = [138, 141, 145];

  var FORMATS = {
    stopa: { rubrika: stopaRubrika, data: stopaData, anchor: stopaAnchor, panels: stopaPanels },
    predpo: { rubrika: function () { return 'Co by se změnilo'; }, data: predpoData, anchor: pnAnchor, panels: predpoPanels },
    priklad: { rubrika: function () { return 'Pozměňovák na příkladu'; }, data: prikladData, anchor: pnAnchor, panels: prikladPanels }
  };

  var scenes = [];        // [{id, kind: kotva | panel | end, el, start, end, dur, words, steps}]
  var SC = {};            // id scény -> {beats: [fn(L)], cues: []}
  var total = 0;
  var LAND = false;
  var PODPIS = false;     // styl podpis (karta.styl === 'podpis'); jinak zaklad
  var geo = null;         // spočtená poloha kotvy a štítku AI (layoutAnchor)

  function $(id) { return document.getElementById(id); }
  function clamp(x) { return x < 0 ? 0 : x > 1 ? 1 : x; }
  function P(local, t0, d) { return clamp((local - t0) / d); }
  function out3(x) { return 1 - Math.pow(1 - x, 3); }
  function inOut(x) { return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; }
  function back(x) { var c = 1.70158; return 1 + (c + 1) * Math.pow(x - 1, 3) + c * Math.pow(x - 1, 2); }

  function mk(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function add(parent) {
    for (var i = 1; i < arguments.length; i++) if (arguments[i]) parent.appendChild(arguments[i]);
    return parent;
  }

  function has(x) { return x != null && String(x).trim() !== ''; }
  function isNum(x) { return has(x) && isFinite(+x); }
  function fmt(s, cislo) { return s.replace('{cislo}', String(cislo)); }

  function czDate(iso) {
    var p = String(iso || '').slice(0, 10).split('-');
    return p.length === 3 ? (+p[2]) + '. ' + (+p[1]) + '. ' + p[0] : '';
  }

  function cutWords(text, max) {
    // zkrátí na celé slovo a přidá „…“
    if (text.length <= max) return text;
    var cut = text.slice(0, max);
    var sp = cut.lastIndexOf(' ');
    if (sp > max * 0.5) cut = cut.slice(0, sp);
    return cut.replace(/[\s,;:–-]+$/, '') + '…';
  }

  function countWords(el) {
    // slova po textových uzlech (sousední bloky se neslijí): úsek bez mezer s písmenem nebo číslicí
    var n = 0;
    var walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) {
      n += walk.currentNode.nodeValue.split(/\s+/).filter(function (w) { return /[\p{L}\p{N}]/u.test(w); }).length;
    }
    return n;
  }

  // ---------- autoři a kluby (stejně jako template_pn_v1) ----------

  function klubLabel(k) { return KLUBY[k] || String(k || ''); }

  function klubChip(k, small) {
    // kluby jen šedým štítkem, žádné stranické barvy
    return mk('span', 'klub' + (small ? ' sm' : ''), klubLabel(k));
  }

  function pnAuthors(list) {
    // autoři PN (karta.pn_autor = [{cislo, jmeno, klub, spolu}] ze serveru) seskupení podle jména a klubu;
    // záznam bez jména nebo čísla se vynechá, spolu = nejvyšší počet spolupodepsaných ve skupině
    var groups = [];
    (Array.isArray(list) ? list : []).forEach(function (x) {
      if (!x || !x.jmeno || x.cislo == null || String(x.cislo) === '') return;
      var jmeno = String(x.jmeno), klub = x.klub ? String(x.klub) : '';
      var g = groups.filter(function (y) { return y.jmeno === jmeno && y.klub === klub; })[0];
      if (!g) groups.push(g = { jmeno: jmeno, klub: klub, cisla: [], spolu: 0 });
      g.cisla.push(String(x.cislo));
      g.spolu = Math.max(g.spolu, +x.spolu || 0);
    });
    return groups;
  }

  function othersSuffix(n) {
    // „ a 2 další“, „ a 5 dalších“: spolupodepsaní PN; jméno se nezkracuje
    n = +n || 0;
    return n > 0 ? ' a ' + n + (n <= 4 ? ' další' : ' dalších') : '';
  }

  function fillPnAuthors(row, list) {
    // „PN 9775 · Jan Novák“ a za ním šedý štítek klubu; text a štítek jednoho autora drží jeden obal
    var groups = pnAuthors(list);
    row.innerHTML = '';
    groups.slice(0, 2).forEach(function (g) {
      var nums = g.cisla.slice(0, 2).join(', ') + (g.cisla.length > 2 ? ' a další' : '');
      var pna = add(mk('span', 'pna'), mk('span', 'm', 'PN ' + nums + ' · ' + g.jmeno + othersSuffix(g.spolu)));
      if (g.klub) add(pna, document.createTextNode(' '), klubChip(g.klub, true));
      row.appendChild(pna);
    });
    if (groups.length > 2) row.appendChild(mk('span', 'm', 'a další'));
    row.style.display = groups.length ? '' : 'none';
    return groups.length > 0;
  }

  // ---------- texty: plnění a vměstnání ----------

  function fill(el, text, setter) {
    el._set = setter;
    el.dataset.fit = '1';
    el.dataset.full = text;
    delete el.dataset.truncated;
    el.style.fontSize = '';
    setter(text);
    return el;
  }

  function glue(text) {
    // jednopísmenné předložky a spojky (v, z, k, s, o, u, a, i) drží nezlomitelnou mezerou u dalšího slova;
    // doslovné citace se tak neupravují (setParts)
    return String(text).replace(/(^|\s)([A-Za-zÀ-ž]) +(?=\S)/g, '$1$2 ');
  }

  function fillPlain(el, text) {
    fill(el, glue(text || ''), function (t) { el.textContent = t; el.dataset.shown = t; });
    el.style.display = text ? '' : 'none';
    return el;
  }

  function setParts(el, text) {
    // doslovné části citace (.qp) a značky vynechávky (.qx) mezi nimi; odhalují se po částech
    el.innerHTML = '';
    el.dataset.shown = text;
    String(text).split(GAP).forEach(function (part, i) {
      if (i) el.appendChild(mk('span', 'qx', GAP));
      el.appendChild(mk('span', 'qp', part));
    });
  }

  // ---------- bloky panelu ----------

  function block(cls, text, m) {
    var el = fillPlain(mk('div', cls), text);
    if (m) el.dataset.m = m;
    return el;
  }

  function para(text, m, extra) { return block('pt' + (extra ? ' ' + extra : ''), text, m); }
  function note(text, m) { return block('pn', text, m); }
  function chip(text, m) { return block('chip', text, m); }

  function badge(text, m) {
    var el = mk('span', 'aibadge', text);
    if (m) el.dataset.m = m;
    return el;
  }

  function clip(parts, label, m) {
    // výstřižek s doslovnou citací; části se odhalují postupně („napíše se po částech“)
    var paper = mk('div', 'paper');
    var q = mk('div', 'q');
    q.dataset.m = m;
    fill(q, parts.join(GAP), function (t) { setParts(q, t); });
    add(paper, mk('div', 'zlab', label), q);
    paper._reveal = function (a, t0) {
      a.show(paper, t0);
      var n = q.querySelectorAll('.qp').length;
      if (PODPIS) {
        // podpis: psaní po řádcích (3–5 úderů podle délky citace) přes celé odhalování
        var lines = Math.max(3, Math.min(5, Math.round(q.dataset.full.length / 40)));
        for (var j = 0; j < lines; j++) {
          a.cue(t0 + 0.25 + j * (n * 0.6) / lines, 'type', 0.5, { pos: lines > 1 ? j / (lines - 1) : 0.5 });
        }
      } else {
        for (var i = 0; i < n; i++) a.cue(t0 + 0.25 + i * 0.6, 'type', 0.5, { pos: n > 1 ? i / (n - 1) : 0.5 });
      }
      a.at(t0, 0.25 + n * 0.6, function (p, L) {
        var k = -1;
        Array.prototype.forEach.call(q.children, function (ch) {
          if (ch.className === 'qp') k++;
          // značka vynechávky přichází s následující částí
          var idx = ch.className === 'qp' ? k : k + 1;
          ch.style.opacity = clamp((L - (t0 + 0.25 + idx * 0.6)) / 0.3);
        });
      });
    };
    return paper;
  }

  function panel(id, title, steps, label) {
    // panel = nadpis a nejvýš 3 kroky; krok = seznam bloků, které se odhalí spolu (prázdné vypadnou);
    // label = volitelný štítek AI v nadpisu (platí pro celý panel)
    var list = (steps || []).map(function (s) { return (s || []).filter(Boolean); })
      .filter(function (s) { return s.length; }).slice(0, MAX_STEPS);
    return list.length ? { id: id, title: title, steps: list, label: label || null } : null;
  }

  function tags(list, m) {
    // štítky „koho se týká“ vedle sebe (nejvýš 3), odhalují se po jednom
    var items = (Array.isArray(list) ? list : []).filter(has).slice(0, 3);
    if (!items.length) return null;
    var box = mk('div', 'tags');
    var els = items.map(function (x, i) { return box.appendChild(block('tag', String(x), m + '.' + i)); });
    box._reveal = function (a, t0) {
      els.forEach(function (e, i) {
        a.show(e, t0 + i * 0.35);
        if (PODPIS) a.cue(t0 + i * 0.35, 'pop', 0.5, { pos: (i + 1) / 3 });
        else a.cue(t0 + i * 0.35, 'tick', 0.35, { pos: (i + 1) / 3 });
      });
    };
    return box;
  }

  function cmpRow(lab, val, m, cls) {
    // řádek srovnání: popisek (Vládní návrh, Po PN) nad hodnotou
    return add(mk('div', 'crow' + (cls ? ' ' + cls : '')), has(lab) ? mk('div', 'clab', String(lab)) : null,
      block('cval', String(val), m));
  }

  function mix(a, b, p) {
    return 'rgb(' + a.map(function (x, i) { return Math.round(x + (b[i] - x) * p); }).join(', ') + ')';
  }

  function firstVote(v) {
    // hlasování se ukáže jen s počty a odkazem na psp.cz (jako template_pn_v1); platí první doložené
    var list = v && Array.isArray(v.hlasovani) ? v.hlasovani : [];
    return list.filter(function (h) {
      return h && has(h.url) && isNum(h.pro) && isNum(h.proti) && +h.pro + +h.proti > 0;
    })[0] || null;
  }

  function pnState(v) {
    // stav PN ve videu, jedno pravidlo pro predpo i priklad (jako pribeh): rozhodnutý výsledek (přijat, zčásti,
    // zamítnut) jen s doloženým hlasováním {vote}, bez něj nic; nerozhodující stav (čeká, nehlasovatelný, nezazněl)
    // {neutral}; neurčený, neznámý nebo chybějící stav nic (null). Stav do karty dává jen server (normalizace).
    if (!v || !has(v.stav)) return null;
    if (VERDIKT[v.stav]) {
      var h = firstVote(v);
      return h ? { vote: h } : null;
    }
    return NEUTRAL[v.stav] ? { neutral: v.stav } : null;
  }

  function abstainLabel(n) { return n === 1 ? 'zdržel se' : n >= 2 && n <= 4 ? 'zdrželi se' : 'zdrželo se'; }

  function voteBlock(stav, h, m) {
    // verdikt, „hlasování č. N, datum“ a pruh 200 poslanců (pro, proti, zdrželi se) s počty;
    // #E4002B jen úsek proti, kluby bez barev; pruh se plní zleva, počty dobíhají spolu s ním
    var pro = +h.pro, proti = +h.proti, abst = isNum(h.zdrzel) ? +h.zdrzel : 0;
    var seats = Math.max(SEATS, pro + proti + abst);
    var meta = isNum(h.cislo) ? 'hlasování č. ' + h.cislo : 'hlasování';
    if (czDate(h.datum)) meta += ', ' + czDate(h.datum);
    var res = mk('span', 'vres ' + stav, VERDIKT[stav]);
    res.dataset.m = m;
    var head = add(mk('div', 'vhead'), res, mk('span', 'vmeta', meta));
    var bar = mk('div', 'vbar');
    bar.dataset.seats = String(seats);
    var segs = [['vpro', pro], ['vproti', proti], ['vzdr', abst]].map(function (s) {
      var d = mk('div', s[0]), i = mk('i');
      d.style.width = (100 * s[1] / seats) + '%';
      bar.appendChild(d).appendChild(i);
      return i;
    });
    var nums = mk('div', 'vnums');
    function num(cls, val, label) {
      var b = mk('b', '', '0');
      nums.appendChild(add(mk('div', 'vn ' + cls), b, document.createTextNode(' '), mk('span', '', label)));
      return { el: b, val: val };
    }
    var counters = [num('pro', pro, 'pro'), num('proti', proti, 'proti')];
    if (abst > 0) counters.push(num('zdr', abst, abstainLabel(abst)));
    var el = add(mk('div', 'vote'), head, bar, nums);
    var starts = [0.3, 0.7, 0.95], durs = [0.5, 0.35, 0.3];
    el._reveal = function (a, t0) {
      a.show(head, t0).cue(t0 + 0.1, 'pop', 0.7);
      a.show(bar, t0 + 0.2).show(nums, t0 + 0.3);
      a.at(t0 + 0.3, 1.0, function (q, L) {
        segs.forEach(function (s, k) { s.style.transform = 'scaleX(' + out3(P(L, t0 + starts[k], durs[k])) + ')'; });
        counters.forEach(function (c, k) { c.el.textContent = Math.round(c.val * out3(P(L, t0 + starts[k], durs[k]))); });
      });
      for (var k = 1; k <= 6; k++) a.cue(t0 + 0.3 + 0.5 * k / 6, 'tick', 0.5, { pos: k / 6 });
    };
    return el;
  }

  function pnAnchor(c, d) {
    // kotva predpo a priklad: číslo samotného PN, tisk a den podání
    var when = ['tisk ' + c.ct];
    if (czDate(d.podano)) when.push('podáno ' + czDate(d.podano));
    return { pre: 'PN', big: String(d.cislo), cislo: d.cislo, autor: d.autor, when: when.join(' · ') };
  }

  // ---------- formát stopa ----------

  function stopaRubrika(d) { return d && d.druh === 'dodatek' ? 'Doplnění k návrhu' : 'Legislativní stopa'; }

  function stopaData(c) {
    // stopa se staví jen s číslem dokumentu a číslem PN, ke kterému patří
    var d = c.stopa;
    if (!d || !isNum(d.cislo) || !d.k_pn || !isNum(d.k_pn.cislo)) return null;
    return d;
  }

  function stopaAnchor(c, d) {
    var when = ['tisk ' + c.ct];
    if (czDate(d.podano)) when.push('podáno ' + czDate(d.podano));
    return { pre: 'K PN', big: String(d.k_pn.cislo), cislo: d.cislo, autor: d.autor, when: when.join(' · ') };
  }

  function stopaPanels(c, d) {
    var k = d.k_pn, z = d.zakon;
    var out = [];
    // 1 co je to za dokument: dva pevné kroky, třetí věta o zákonu (u dodatku bez bloku zakon vypadne)
    out.push(panel('s2-st-coje', 'Co je to za dokument', [
      [para(STOPA.notNew, 'sablona.coje_1')],
      [para(fmt(STOPA.registered, d.cislo), 'sablona.coje_2')],
      z && has(z.veta) ? [para(z.veta, 'stopa.zakon.veta', 'law'),
        has(z.veta_oduvodneni) ? note(z.veta_oduvodneni, 'stopa.zakon.veta_oduvodneni') : null] : null
    ]));
    // 2 ke kterému návrhu patří: shrnutí (AI), doslovná citace se zdrojem, stav cílového PN
    var sum = has(k.co_meni) ? add(mk('div', 'pblock'), para(k.co_meni, 'stopa.k_pn.co_meni'),
      k.ai !== false ? badge('shrnutí AI', 'stopa.k_pn.ai') : null) : null;
    out.push(panel('s2-st-kpn', 'Ke kterému návrhu patří', [
      [sum],
      has(k.citace) && has(k.zdroj) ? [clip([String(k.citace)], 'doslova z PN ' + k.cislo, 'stopa.k_pn.citace'),
        chip('zdroj: ' + k.zdroj, 'stopa.k_pn.zdroj')] : null,
      has(k.stav_text) ? [block('state', k.stav_text, 'stopa.k_pn.stav_text')] : null
    ]));
    // 3 co dokument uvádí: doslovné části (fyzická osoba = „[…]“), v režimu obecne pevný text bez jmen
    var p = d.podnet || {};
    var parts = (Array.isArray(p.casti) ? p.casti : []).filter(has).map(String);
    if (p.rezim !== 'obecne' && parts.length) {
      out.push(panel('s2-st-podnet', 'Co dokument uvádí', [
        [note(STOPA.lead), clip(parts, 'doslova z PN ' + d.cislo, 'stopa.podnet.casti')],
        [has(p.zdroj) ? chip('zdroj: ' + p.zdroj, 'stopa.podnet.zdroj') : null,
          parts.length > 1 ? note(STOPA.omitted, 'sablona.osoba') : null]
      ]));
    } else {
      out.push(panel('s2-st-podnet', 'Co dokument uvádí', [
        [para(STOPA.general, 'sablona.obecne_1')],
        [para(fmt(STOPA.fullText, d.cislo), 'sablona.obecne_2')]
      ]));
    }
    return out.filter(Boolean);
  }

  // ---------- formát predpo („Co by se změnilo“) ----------

  function predpoData(c) {
    // staví se jen s číslem PN a se stavem před i po
    var d = c.predpo;
    if (!d || !isNum(d.cislo) || !d.zmena || !has(d.zmena.pred) || !has(d.zmena.po)) return null;
    return d;
  }

  function predpoPanels(c, d) {
    var z = d.zmena, out = [];
    // 1 změna: před, pak rozdíl a po (hodnota před zešedne), doslovná citace se zdrojem; řádky zůstávají
    var pred = cmpRow(z.pred_lab, z.pred, 'predpo.zmena.pred');
    var po = cmpRow(z.po_lab, z.po, 'predpo.zmena.po', 'now');
    var predVal = pred.lastChild;
    po._reveal = function (a, t0) {
      a.show(po, t0);
      a.at(t0, 0.4, function (p) { predVal.style.color = mix(PAPER, GREY, p); });
      // podpis: hodnota před zešedne se zvukem škrtu, žlutá hodnota po se zvýrazní
      if (PODPIS) a.cue(t0, 'strike', 0.5).cue(t0 + 0.15, 'highlight', 0.6);
    };
    out.push(panel('s2-pp-zmena', 'Změna', [
      [pred],
      [has(z.rozdil) ? block('cdiff', z.rozdil, 'predpo.zmena.rozdil') : null, po],
      has(z.citace) ? [clip([String(z.citace)], 'doslova z PN ' + d.cislo, 'predpo.zmena.citace'),
        has(z.zdroj) ? chip('zdroj: ' + z.zdroj, 'predpo.zmena.zdroj') : null] : null
    ]));
    // 2 v praxi: shrnutí AI, pak štítky „koho se týká“ (bez štítků krok vypadne)
    var pr = d.praxe || {};
    var koho = tags(pr.koho, 'predpo.praxe.koho');
    out.push(panel('s2-pp-praxe', 'V praxi', [
      [has(pr.text) ? para(pr.text, 'predpo.praxe.text') : null],
      koho ? [note(F3.koho), koho] : null
    ], pr.ai !== false ? badge(F3.aiSummary, 'predpo.praxe.ai') : null));
    // 3 jak dopadl: verdikt s pruhem hlasování (jen s doloženým hlasováním) nebo text nerozhodujícího stavu
    // (čeká, nehlasovalo se, nezazněl; pnState); stanovisko a fáze; procedurální znak jako poslední řádek, férová věta
    // jen k němu
    var v = d.vysledek || {}, st = pnState(v);
    var verdict = st && st.vote ? voteBlock(v.stav, st.vote, 'predpo.vysledek.stav')
      : st ? block('state', NEUTRAL[st.neutral], 'predpo.vysledek.stav') : null;
    var zn = d.znak && has(d.znak.text) ? d.znak : null;
    out.push(panel('s2-pp-stav', 'Jak dopadl', [
      [verdict],
      [has(v.stanoviska) ? note(v.stanoviska, 'predpo.vysledek.stanoviska') : null,
        has(d.faze_text) ? para(d.faze_text, 'predpo.faze_text', 'sm') : null],
      zn ? [para(zn.text, 'predpo.znak.text', 'law sm'), has(zn.zdroj) ? chip('zdroj: ' + zn.zdroj, 'predpo.znak.zdroj') : null,
        has(d.ferove) ? note(d.ferove, 'predpo.ferove') : null] : null
    ]));
    return out.filter(Boolean);
  }

  // ---------- formát priklad („Pozměňovák na příkladu“) ----------

  function prikladData(c) {
    // staví se jen s číslem PN a aspoň jedním krokem modelového příkladu
    var d = c.priklad;
    if (!d || !isNum(d.cislo) || !d.priklad || !Array.isArray(d.priklad.kroky) || !d.priklad.kroky.filter(has).length) return null;
    return d;
  }

  function prikladState(d) {
    // štítek stavu (pnState): přijat / zamítnut s doloženým hlasováním „přijat 120 : 30, hlasování č. 97“ (bez
    // pruhu), rozhodnutý výsledek bez hlasování nic (ani stav_text karty); nerozhodující stav = stav_text ze serveru;
    // bez stavu, u neurčeného nebo neznámého nic (null)
    var v = d.vysledek || {}, st = pnState(v);
    if (st && st.vote) {
      var h = st.vote;
      return block('state', VERDIKT_SHORT[v.stav] + ' ' + (+h.pro) + ' : ' + (+h.proti) +
        (isNum(h.cislo) ? ', hlasování č. ' + h.cislo : ''), 'priklad.vysledek.hlasovani');
    }
    return st && has(d.stav_text) ? block('state', String(d.stav_text), 'priklad.stav_text') : null;
  }

  function prikladPanels(c, d) {
    var out = [], k = d.koho || {};
    // 1 koho se týká: štítky po jednom, pak věta (shrnutí AI)
    out.push(panel('s2-pr-koho', 'Koho se týká', [
      [tags(k.stitky, 'priklad.koho.stitky')],
      [has(k.veta) ? para(k.veta, 'priklad.koho.veta') : null]
    ], k.ai !== false ? badge(F3.aiSummary, 'priklad.koho.ai') : null));
    // 2 modelový příklad: štítek AI vždy, kroky zůstávají, poslední zvýrazněný
    var kroky = d.priklad.kroky.filter(has).slice(0, MAX_STEPS);
    out.push(panel('s2-pr-priklad', 'Modelový příklad', kroky.map(function (x, i) {
      return [para(x, 'priklad.priklad.kroky.' + i, i === kroky.length - 1 ? 'hl' : '')];
    }), badge(F3.aiExample, 'priklad.priklad.ai')));
    // 3 kde to v textu je: doslovná citace se zdrojem, pak štítek stavu
    var dk = d.doklad || {};
    out.push(panel('s2-pr-doklad', 'Kde to v textu je', [
      has(dk.citace) ? [clip([String(dk.citace)], 'doslova z PN ' + d.cislo, 'priklad.doklad.citace'),
        has(dk.zdroj) ? chip('zdroj: ' + dk.zdroj, 'priklad.doklad.zdroj') : null] : null,
      [prikladState(d)]
    ]));
    return out.filter(Boolean);
  }

  // ---------- stavitel scény: pohyb i zvuk z jednoho popisu ----------

  function rise(el, p) {
    el.style.opacity = p;
    el.style.transform = 'translateY(' + (RISE * (1 - out3(p))) + 'px)';
  }

  function A(id) {
    var s = { beats: [], cues: [] };
    SC[id] = s;
    var a = {
      at: function (t, d, fn) {
        s.beats.push(function (L) { fn(P(L, t, d), L); });
        return a;
      },
      cue: function (t, type, gain, extra) {
        var c = { t: t, type: type, gain: gain == null ? 1 : gain };
        for (var k in (extra || {})) c[k] = extra[k];
        s.cues.push(c);
        return a;
      },
      show: function (el, t) {
        return a.at(t, SLIDE, function (p) { rise(el, p); });
      }
    };
    return a;
  }

  function blockCue(a, el, t) {
    // podpis: zvuk ke každému bloku panelu bez vlastního odhalení (posudek Fabla 08, doporučení 2): odstavec line,
    // zvýrazněný poslední krok a rozdíl highlight, poznámka tiše line, zdroj tick, stav pop
    var cl = el.classList;
    if (cl.contains('pt')) a.cue(t, cl.contains('hl') ? 'highlight' : 'line', 0.6, { pos: 0.4 });
    else if (cl.contains('cdiff')) a.cue(t, 'highlight', 0.6);
    else if (cl.contains('pn') || cl.contains('crow') || cl.contains('pblock')) a.cue(t, 'line', cl.contains('pn') ? 0.4 : 0.6, { pos: 0.6 });
    else if (cl.contains('chip')) a.cue(t, 'tick', 0.4, { pos: 0.8 });
    else if (cl.contains('state')) a.cue(t, 'pop', 0.6);
  }

  // ---------- kotva ----------

  function fillAnchor(c, rub, info) {
    $('hk-rub').textContent = rub;
    $('hk-row').style.display = info.big ? '' : 'none';
    $('hk-pre').textContent = info.pre || '';
    $('hk-big').textContent = info.big || '';
    // vedle čísla bez data-fit: řádek zmenšuje fitRow, ne fitBox
    $('hk-when').textContent = info.when || '';
    fillPlain($('hk-title'), c.title || c.nazev || '');
    // klub ke dni podání posílá server v pn_autor (generátor); bez něj platí autor z karty
    var own = (Array.isArray(c.pn_autor) ? c.pn_autor : []).filter(function (x) {
      return info.cislo != null && x && String(x.cislo) === String(info.cislo);
    });
    var au = info.autor;
    var fallback = info.cislo != null && au && au.jmeno ? [{ cislo: info.cislo, jmeno: au.jmeno, klub: au.klub, spolu: au.spolu }] : [];
    var authors = fillPnAuthors($('hk-pn'), own.length ? own : fallback);
    fillPlain($('hk-meta'), c.nazev || '');

    var a = A('s2-kotva');
    a.show($('anchor').querySelector('.k-rub'), 0);
    if (info.big && PODPIS) {
      // úvodní úder: číslo PN přijde s překmitem, pop a hit jako v template_pn_v1
      a.at(0.1, 0.35, function (p) {
        var r = $('hk-row');
        r.style.opacity = clamp(p * 3);
        r.style.transform = 'scale(' + (p <= 0 ? 0 : back(p)) + ')';
      }).cue(0.1, 'pop', 0.9).cue(0.34, 'hit', 0.8);
    } else if (info.big) {
      a.show($('hk-row'), 0.15).cue(0.15, 'pop', 0.7);
    }
    if (PODPIS) {
      // čtverec rubriky bliká do zmenšení kotvy, pak stojí (kotva se od 4. s nemění)
      a.at(0, 1, function (p, L) {
        $('anchor').querySelector('.sq').style.opacity = L < SHRINK_AT && Math.floor(Math.max(0, L) * BLINK) % 2 ? 0.25 : 1;
      });
    }
    a.show($('hk-title'), 0.45).cue(0.45, 'slide', 0.6, { dur: 0.6 });
    if (authors) a.show($('hk-pn'), 1.0).cue(1.0, 'line', 0.6, { pos: 0.3 });
    a.show($('hk-meta'), 1.2);
    // podpis: zvuk i ke štítku AI a názvu tisku
    if (PODPIS) a.cue(0.2, 'pop', 0.45, { pos: 0.5 }).cue(1.2, 'tick', 0.4, { pos: 0.7 });
    // štítek AI pod velkou kotvou (poloha z layoutAnchor): objeví se hned, zmizí před zmenšením kotvy
    a.at(0.2, SLIDE, function (p, L) {
      var b = $('hk-ai');
      b.style.opacity = p * (1 - P(L, SHRINK_AT - 0.1, 0.3));
      b.style.transform = 'translate(' + geo.bx + 'px,' + (geo.by + RISE * (1 - out3(p))) + 'px)';
    });
    a.cue(SHRINK_AT, 'slide', 0.5, { dur: SHRINK });
  }

  function setIntroZoom(z) {
    // podpis: řádek s číslem PN zvětšený přes CSS zoom (mění rozvržení kotvy, proto bez max-height); z = 1 = konečný stav
    var row = $('hk-row'), el = $('anchor');
    row.style.zoom = z === 1 ? '' : String(z);
    el.style.maxHeight = z === 1 ? '' : 'none';
  }

  function layoutAnchor() {
    // poloha kotvy v úvodu (velká, uprostřed bezpečné zóny, štítek AI pod ní) a po zmenšení; počítá se z rozměrů
    // bez transformací (offset*), proto po fit() znovu. Podpis: v úvodu větší číslo PN (zoom z), jen pokud se
    // kotva se štítkem vejde do bezpečné zóny a řádek do šířky; jinak menší zoom (až 1).
    var g = GEO[LAND ? 'landscape' : 'portrait'];
    var el = $('anchor'), banner = $('hk-ai'), row = $('hk-row');
    var s = g.safe;
    setIntroZoom(1);
    var w = el.offsetWidth, h = el.offsetHeight, hb = banner.offsetHeight;
    var z = 1, hi = h;
    if (PODPIS && row.style.display !== 'none') {
      for (z = INTRO_ZOOM; z > 1.001; z = Math.round((z - 0.1) * 10) / 10) {
        setIntroZoom(z);
        hi = el.offsetHeight;
        if (hi + BANNER_GAP + hb <= s[3] - s[1] && row.scrollWidth <= row.clientWidth + 1) break;
      }
      if (z <= 1.001) { z = 1; hi = h; }
      setIntroZoom(1);
    }
    var yi = (s[1] + s[3]) / 2 - (hi + BANNER_GAP + hb) / 2;
    geo = {
      k: g.k, z: z,
      xi: (s[0] + s[2]) / 2 - w / 2, yi: yi,
      xn: g.x, yn: g.y != null ? g.y : g.mid - h * g.k / 2,
      bx: (s[0] + s[2]) / 2 - w / 2, by: yi + hi + BANNER_GAP
    };
  }

  function placeAnchor(t) {
    var p = inOut(P(t, SHRINK_AT, SHRINK));
    var x = geo.xi + (geo.xn - geo.xi) * p, y = geo.yi + (geo.yn - geo.yi) * p, k = 1 + (geo.k - 1) * p;
    // podpis: zvětšené číslo se zmenšuje spolu s kotvou, od konce zmenšení je kotva stejná jako v zaklad
    setIntroZoom(geo.z > 1 && p < 1 ? 1 + (geo.z - 1) * (1 - p) : 1);
    $('anchor').style.transform = 'translate(' + x + 'px,' + y + 'px) scale(' + k + ')';
  }

  // ---------- panely, závěr, průběh ----------

  function buildPanel(def) {
    var sec = mk('section', 'panel');
    sec.id = def.id;
    sec.dataset.panel = def.id;
    var body = mk('div', 'pbody');
    // štítek AI (predpo, priklad) v nadpisu vedle názvu panelu; stopa ho nemá
    var head = def.label ? add(mk('div', 'ph lab'), mk('span', '', def.title), def.label) : mk('div', 'ph', def.title);
    body.appendChild(head);
    var stepEls = def.steps.map(function (blocks) {
      var st = add.apply(null, [mk('div', 'step')].concat(blocks));
      body.appendChild(st);
      return st;
    });
    sec.appendChild(body);
    $('panels').appendChild(sec);
    var words = countWords(sec);
    var dur = Math.min(PANEL_MAX, Math.max(PANEL_MIN, 1.5 + words / 2.8 + 0.6 * stepEls.length));

    // kroky se odhalují podle podílu slov (čas na přečtení předchozích), první hned po přechodu; zůstávají
    var a = A(def.id);
    // výměna panelu: zaklad tiché ťuknutí, podpis krátký přesun
    if (PODPIS) a.cue(0, 'slide', 0.4, { dur: 0.3 });
    else a.cue(0, 'tick', 0.45, { pos: 0.5 });
    a.show(head, FADE);
    if (PODPIS && def.label) a.cue(FADE + 0.1, 'pop', 0.45, { pos: 0.8 });
    var budget = dur - FADE - 0.6, read = countWords(head), last = -1;
    stepEls.forEach(function (st, i) {
      var t0 = i ? Math.min(dur - 1.2, Math.max(last + 0.8, FADE + budget * read / words)) : FADE;
      Array.prototype.forEach.call(st.children, function (b, j) {
        if (b._reveal) b._reveal(a, t0 + j * 0.15);
        else {
          a.show(b, t0 + j * 0.15);
          if (PODPIS) blockCue(a, b, t0 + j * 0.15);
        }
      });
      a.cue(t0, 'tick', PODPIS ? 0.55 : 0.35, { pos: (i + 1) / MAX_STEPS });
      read += countWords(st);
      last = t0;
    });
    return { id: def.id, kind: 'panel', el: sec, dur: dur, words: words, steps: stepEls.length };
  }

  function buildEnd(c) {
    var sec = mk('section', 'panel end');
    sec.id = 's2-end';
    sec.dataset.panel = 's2-end';
    var body = mk('div', 'pbody');
    var logo = mk('div', 'logo', PODPIS ? null : LOGO);
    // podpis: logo po písmenech (padají jako v template_pn_v1)
    if (PODPIS) LOGO.split('').forEach(function (ch) { logo.appendChild(mk('span', '', ch)); });
    var url = add(mk('div', 'url'), mk('span', '', cutWords(String(c.url || ('cosepece.cz/tisk/' + c.ct)).replace(/^https?:\/\//, ''), 60)),
      mk('i', 'cursor'));
    url.id = 'end-url-box';
    var motto = mk('div', 'motto', 'Hodnotíme postup, ne politický obsah.');
    motto.id = 'end-motto';
    // AI Act čl. 50 odst. 4: patka vždy s „AI“ a „může se mýlit“, karta nesmí tvrdit „bez AI“
    var noteText = c.ai_note && /(^|[^\w])AI([^\w]|$)/.test(String(c.ai_note)) && !/bez\s+(\S+\s+){0,2}AI/i.test(String(c.ai_note))
      ? String(c.ai_note) : 'Data: psp.cz · popisky: shrnutí AI';
    if (!/může se mýlit/.test(noteText)) noteText += ' · může se mýlit';
    var ai = mk('div', PODPIS ? 'chip dark' : 'chip', cutWords(noteText, 90));
    ai.id = 'ai-note';
    ai.dataset.m = 'ai_note';
    var src = block('src', cutWords(String(c.zdroje || 'Zdroj: psp.cz, sněmovní dokumenty'), 110), 'zdroje');
    src.id = 'end-src';
    add(body, logo, url, motto, ai, src);
    sec.appendChild(body);
    $('panels').appendChild(sec);

    var a = A('s2-end');
    a.at(0, 1, function (p, L) { url.lastChild.style.opacity = Math.floor(Math.max(0, L) * 2.5) % 2 ? 0 : 1; });
    if (PODPIS) {
      // červený závěr: písmena loga padají shora s překmitem (drop u každého), pak adresa, motto, štítek AI a zdroje;
      // whoosh stěrky patří ke konci předchozí scény (loadCard)
      a.cue(0, 'outro');
      var letters = logo.children;
      a.at(0.05, 0.9, function (q, L) {
        for (var i = 0; i < letters.length; i++) {
          var r = P(L, 0.05 + i * 0.04, 0.4);
          letters[i].style.opacity = clamp(r * 3);
          letters[i].style.transform = 'translateY(' + (-140 * (1 - (r <= 0 ? 0 : back(r)))) + 'px)';
        }
      });
      for (var e = 0; e < letters.length; e++) {
        a.cue(0.05 + e * 0.04 + 0.26, 'drop', e === letters.length - 1 ? 1 : 0.7, { pos: e / (letters.length - 1) });
      }
      a.show(url, 0.75).cue(0.75, 'pop', 0.7);
      a.show(motto, 0.95).cue(0.95, 'line', 0.6).show(ai, 1.15).cue(1.15, 'tick', 0.4, { pos: 0.3 })
        .show(src, 1.3).cue(1.3, 'tick', 0.35, { pos: 0.7 });
    } else {
      a.cue(0, 'outro').cue(0, 'tick', 0.45, { pos: 0.5 });
      a.show(logo, FADE).show(url, FADE + 0.15).cue(FADE + 0.15, 'pop', 0.6);
      a.show(motto, FADE + 0.35).show(ai, FADE + 0.55).show(src, FADE + 0.7);
    }
    return { id: 's2-end', kind: 'end', el: sec, dur: END };
  }

  function buildProgress(defs) {
    var prog = $('prog');
    prog.innerHTML = '';
    defs.forEach(function (def) {
      prog.appendChild(add(mk('div', 'pi'), mk('i', 'pd'), mk('span', 'pl', def.title)));
    });
  }

  function setProgress(idx, t) {
    // idx = pořadí aktuálního panelu (-1 úvod, počet panelů = závěr); průběh se objeví po zmenšení kotvy
    var prog = $('prog');
    prog.style.opacity = P(t, SHRINK_AT + SHRINK, 0.3);
    Array.prototype.forEach.call(prog.children, function (pi, k) {
      pi.className = 'pi' + (k < idx ? ' done' : k === idx ? ' now' : '');
    });
  }

  // ---------- naplnění karty ----------

  function setOrientation(o) {
    LAND = o === 'landscape';
    document.documentElement.classList.toggle('landscape', LAND);
  }

  window.loadCard = function (c, orientation) {
    if (orientation) setOrientation(orientation);
    PODPIS = c.styl === 'podpis';
    SC = {};
    var f = FORMATS[c.format] || null;
    var d = f ? f.data(c) : null;
    var info = d ? f.anchor(c, d) : { when: 'tisk ' + c.ct };
    fillAnchor(c, d ? f.rubrika(d) : 'Hlídač zákonů', info);
    // podpis: jméno značky v patce (psp.cz zůstává v závěru ve zdrojích a štítku AI)
    $('footer').textContent = (PODPIS ? 'Hlídač zákonů · tisk ' + c.ct + ' · cosepece.cz' : 'tisk ' + c.ct + ' · cosepece.cz · psp.cz')
      + ' · data k ' + czDate(c.data_date);

    $('panels').innerHTML = '';
    var defs = d ? f.panels(c, d) : [];
    scenes = [{ id: 's2-kotva', kind: 'kotva', el: null, dur: KOTVA }];
    defs.forEach(function (def) { scenes.push(buildPanel(def)); });
    var end = buildEnd(c);
    var before = KOTVA;
    scenes.forEach(function (s) { if (s.kind === 'panel') before += s.dur; });
    end.dur = Math.max(END, MIN_TOTAL - before);
    if (PODPIS) {
      // whoosh stěrky do červené: posledních WIPE s scény před závěrem
      var prev = scenes[scenes.length - 1];
      SC[prev.id].cues.push({ t: prev.dur - WIPE, type: 'whoosh', gain: 1, pos: 0 });
    }
    scenes.push(end);
    buildProgress(defs);

    var t = 0;
    scenes.forEach(function (s, i) {
      s.index = i;
      s.start = t;
      s.end = t + s.dur;
      t = s.end;
    });
    total = Math.round(t * 30) / 30;
    layoutAnchor();
    window.seek(0);
  };

  window.duration = function () { return total; };
  window.coverTime = function () { return scenes.length ? COVER : 0; };
  window.sceneIds = function () { return scenes.map(function (s) { return s.id; }); };
  window.panelTimes = function () {
    return scenes.filter(function (s) { return s.kind === 'panel'; }).map(function (s) {
      return { id: s.id, start: s.start, dur: s.dur, words: s.words, steps: s.steps };
    });
  };

  // ---------- vměstnání textů ----------

  function overflows(box) {
    return box.scrollHeight > box.clientHeight + 1 || box.scrollWidth > box.clientWidth + 1;
  }

  function fitRow(row) {
    // řádek [data-fit-row] (velké číslo v kotvě, průběh) zmenšuje po 4 % (nejvýš na 60 %), dokud se obsah
    // nevejde do šířky; děti mají vlastní velikost písma, zmenšují se stejným poměrem
    if (row.offsetParent === null) return;
    var kids = Array.prototype.slice.call(row.children);
    kids.forEach(function (k) {
      k.style.fontSize = '';
      k.dataset.base = parseFloat(getComputedStyle(k).fontSize);
    });
    for (var step = 1; step <= 10 && row.scrollWidth > row.clientWidth + 1; step++) {
      kids.forEach(function (k) { k.style.fontSize = (k.dataset.base * (1 - 0.04 * step)) + 'px'; });
    }
  }

  function fitBox(box) {
    // písmo textů [data-fit] po 4 % dolů (nejvýš na 50 %), potom zkracování od nejdelšího textu na celá slova;
    // měří se bez animačních posunů (transformace by zkreslily scrollHeight)
    Array.prototype.forEach.call(box.querySelectorAll('*'), function (e) { e.style.transform = ''; });
    var els = Array.prototype.filter.call(box.querySelectorAll('[data-fit]'), function (el) {
      return el.dataset.full && el.offsetParent !== null;
    });
    els.forEach(function (el) {
      el.style.fontSize = '';
      el.dataset.base = parseFloat(getComputedStyle(el).fontSize);
    });
    Array.prototype.forEach.call(box.querySelectorAll('[data-fit-row]'), fitRow);
    var scale = 1;
    while (overflows(box) && scale > 0.5) {
      scale -= 0.04;
      els.forEach(function (el) { el.style.fontSize = (el.dataset.base * scale) + 'px'; });
    }
    els.slice().sort(function (x, y) { return y.dataset.full.length - x.dataset.full.length; }).forEach(function (el) {
      var full = el.dataset.full;
      var max = full.length;
      while (overflows(box) && max > 20) {
        max = Math.floor(max * 0.92);
        el._set(cutWords(full, max));
        el.dataset.truncated = '1';
      }
    });
  }

  window.fit = function () {
    setIntroZoom(1);   // vměstnání měří kotvu v konečném stavu (bez úvodního zvětšení)
    fitBox($('anchor'));
    scenes.forEach(function (s) {
      if (!s.el) return;
      s.el.style.display = 'block';
      s.el.style.opacity = 1;
      fitBox(s.el.querySelector('.pbody'));
      s.el.style.display = 'none';
    });
    $('prog').style.opacity = 1;
    fitRow($('prog'));
    layoutAnchor();
    window.seek(0);
  };

  function midWord(el) {
    if (el.dataset.truncated !== '1') return false;
    var full = el.dataset.full || '', shown = el.dataset.shown || '';
    var next = full.charAt(shown.replace(/…$/, '').length);
    return next !== '' && !/[\s,;:.–-]/.test(next);
  }

  function overflowInfo(box) {
    // kolik px celek (kotva nebo panel) přetéká a které texty za to můžou (zpětná vazba generátoru);
    // jméno = data-m (pole karty), délka = celý text karty, ne zkrácený
    function excess(d) { return d > 1 ? d : 0; }
    var px = Math.max(excess(box.scrollHeight - box.clientHeight), excess(box.scrollWidth - box.clientWidth));
    var over = [], seen = {};
    Array.prototype.forEach.call(box.querySelectorAll('[data-m]'), function (el) {
      var name = el.dataset.m;
      if (seen[name] || el.offsetParent === null || el.dataset.truncated !== '1') return;
      seen[name] = true;
      over.push({ m: name, len: (el.dataset.full || el.textContent || '').trim().length });
    });
    return { px: Math.ceil(px), over: over, overflow: overflows(box) };
  }

  function opacityChain(el) {
    var o = 1;
    for (var e = el; e; e = e.parentElement) o *= +getComputedStyle(e).opacity;
    return o;
  }

  window.measureBlocks = function () {
    // Ustálený stav každé scény: kotva v úvodu jako obálka (velká), panely těsně před koncem (všechny kroky),
    // závěr na konci. Obdélníky prvků s data-m a obálka scény "scene:<id>" = sjednocení všech viditelných prvků
    // snímku (kotva, štítek, panel, průběh, patka) s přetečením celku a zkrácením uprostřed slova.
    var out = {};
    scenes.forEach(function (s, i) {
      window.seek(i === 0 ? COVER : i === scenes.length - 1 ? total - 0.05 : s.end - 0.1);
      var roots = [$('anchor'), $('hk-ai'), s.el, $('prog'), $('footer')].filter(Boolean);
      var u = { top: 1e9, left: 1e9, bottom: -1e9, right: -1e9 };
      var cut = false;
      roots.forEach(function (root) {
        [root].concat(Array.prototype.slice.call(root.querySelectorAll('*'))).forEach(function (el) {
          if (el.offsetParent === null || /\b(panel|pbody)\b/.test(el.className) || opacityChain(el) < 0.01) return;
          var r = el.getBoundingClientRect();
          if (r.width <= 0 || r.height <= 0) return;
          u.top = Math.min(u.top, r.top); u.left = Math.min(u.left, r.left);
          u.bottom = Math.max(u.bottom, r.bottom); u.right = Math.max(u.right, r.right);
          if (el.dataset.fit && midWord(el)) cut = true;
          if (el.dataset.m) {
            out[el.dataset.m] = { top: r.top, bottom: r.bottom, left: r.left, right: r.right, cut_mid_word: midWord(el),
              visible: +getComputedStyle(el).opacity > 0.99, text: el.textContent, truncated: el.dataset.truncated === '1' };
          }
        });
      });
      var info = overflowInfo(s.el ? s.el.querySelector('.pbody') : $('anchor'));
      out['scene:' + s.id] = { top: u.top, bottom: u.bottom, left: u.left, right: u.right, cut_mid_word: cut,
        overflow: info.overflow, overflow_px: info.px, over: info.over };
    });
    window.seek(0);
    return out;
  };

  // ---------- zvukové události ----------

  window.audioCues = function () {
    // {t, type, gain?, pos?, dur?} podle časové osy karty; bez stěrky (žádný whoosh), ve stopa bez razítek
    var cues = [];
    scenes.forEach(function (s) {
      SC[s.id].cues.forEach(function (c) {
        if (c.t < 0 || c.t > s.dur - 0.05) return;   // po konci scény už není co slyšet
        var o = {};
        for (var k in c) o[k] = c[k];
        o.t = Math.round((s.start + c.t) * 1000) / 1000;
        cues.push(o);
      });
    });
    cues.sort(function (a, b) { return a.t - b.t; });
    return cues;
  };

  // ---------- přehrávání ----------

  window.seek = function (t) {
    if (!scenes.length) return;
    var cur = scenes[scenes.length - 1];
    for (var i = 0; i < scenes.length; i++) if (t < scenes[i].end) { cur = scenes[i]; break; }

    // kotva: náběh v úvodu, pak zmenšení nahoru; od 4. s všechny pohyby kotvy ve výsledném stavu
    SC['s2-kotva'].beats.forEach(function (b) { b(t); });
    placeAnchor(t);

    // panel: aktuální; předchozí panel během FADE zeslábne (v hotovém stavu)
    scenes.forEach(function (s) { if (s.el) s.el.style.display = 'none'; });
    if (cur.el) {
      var L = t - cur.start;
      cur.el.style.display = 'block';
      cur.el.style.opacity = 1;
      SC[cur.id].beats.forEach(function (b) { b(L); });
      var prev = scenes[cur.index - 1];
      // podpis: do závěru vede stěrka, předchozí panel na červené nedoznívá
      if (prev && prev.el && L < FADE && !(PODPIS && cur.kind === 'end')) {
        prev.el.style.display = 'block';
        prev.el.style.opacity = 1 - L / FADE;
        SC[prev.id].beats.forEach(function (b) { b(prev.dur); });
      }
    }
    setProgress(cur.kind === 'kotva' ? -1 : cur.kind === 'end' ? Infinity : cur.index - 1, t);

    // podpis: červená stěrka přes posledních WIPE s před závěrem, v závěru celý snímek červený a kotva, průběh
    // a patka tmavé (#frame.end); v zaklad nic z toho
    var endScene = scenes[scenes.length - 1], wipe = $('wipe'), d = t - endScene.start;
    $('frame').classList.toggle('end', PODPIS && d >= 0);
    if (PODPIS && d >= -WIPE && d < 0) {
      wipe.style.display = 'block';
      wipe.style.transform = 'scaleX(' + inOut((d + WIPE) / WIPE) + ')';
    } else {
      wipe.style.display = 'none';
    }

    // pozadí v pomalém pohybu
    $('dots').style.transform = 'translate(' + (-(t * 6) % 54) + 'px,' + (-(t * 9) % 54) + 'px)';
    $('ring').style.transform = 'rotate(' + (t * 3) + 'deg)';
  };
})();
