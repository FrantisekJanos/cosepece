// Panel chatu cosepece.cz (spec 7.1, 7.3, 11.2, 11.3): otevírá ho zavaděč w.js po kliknutí na bublinu.
// Text ze serveru (hlášky, zprávy uživatele) jde do stránky jen přes textContent; odpověď bota, zdroje a náhledy
// vykresluje zdroje.mjs (markdown bez HTML z vykresleni.mjs).
// Úložiště: sessionStorage cz-chat-konv (konverzace a běžící tah této karty), cz-chat-zrcadlo (posledních 50 zpráv),
// localStorage cz-chat-panel {otevreno} (stav otevření pro další stránky a karty, spec 3.2).
// Režimy panelu podle šířky okna (rozvrzeni.mjs, spec 3.1–3.4): ukotvený vpravo, překryvný, mobil přes celou obrazovku.

import { e, tlacitko, udalost } from "./dom.mjs";
import { hlaska, zbyvaText } from "./hlasky.mjs";
import { bezPolozky, historieZastarala, nedavne, polozkyHistorie, vysledekKonverzace } from "./historie.mjs";
import { kontext } from "./kontext.mjs";
import { BUBLINA, CIP_AI, INFO_AI, NADPIS, UVOD_AI } from "./oznaceni.mjs";
import { otazkyProCil, otazkyProStranku } from "./otazky.mjs";
import { pravidlaRezimu, rezim, SIRKA_PANELU } from "./rozvrzeni.mjs";
import { obnovZeZrcadla, sledujTah, zastavTah } from "./proud.mjs";
import { Turnstile } from "./turnstile.mjs";
import { popisKontextu, popisStranky, pocatecniVolba, volbaOdpovidaCili } from "./volba.mjs";
import { zdrojeZpravy } from "./vykresleni.mjs";
import { nastav as nastavZdroje, vyplnText, doplnky, zavriNahled, prizpusobTabulky } from "./zdroje.mjs";

const API = "/chat-api";
const K_KONV = "cz-chat-konv";
const K_ZRCADLO = "cz-chat-zrcadlo";
const K_PANEL = "cz-chat-panel";
const MAX_ZRCADLO = 50;
const MAX_TURNSTILE = 2;                  // kolikrát po 428 zkusit nový token
const MAX_OBSAZENO = 2;                   // spec 11.3: obsazeno zopakuje widget 2× sám
const PREKRESLENI_MS = 80;                // spec 7.2: překreslení nejvýš jednou za 80 ms
const ULOZENI_MS = 300;
const MAX_ZNAKU = 500;
const HISTORIE_CACHE_MS = 30000;          // nedávné konverzace v prázdném panelu: seznam ze serveru nejvýš jednou za 30 s
const RE_ID = /^[0-9a-f]{32}$/;

const TRETI_STRANY = "Dotazy zpracovávají AI služby Anthropic a OpenAI. Anonymně je procházíme kvůli zlepšování. " +
  "Nepište osobní údaje.";

// ---------------------------------------------------------------- úložiště (prohlížeč může přístup odmítnout)

function cti(uloziste, klic) {
  try { return JSON.parse(uloziste.getItem(klic) || "null"); } catch { return null; }
}

function zapis(uloziste, klic, hodnota) {
  try {
    if (hodnota === null) uloziste.removeItem(klic);
    else uloziste.setItem(klic, JSON.stringify(hodnota));
  } catch { /* plné nebo zakázané úložiště: panel funguje dál bez zrcadla */ }
}

// ---------------------------------------------------------------- stav modulu

const S = {
  bublina: null, poloha: null,
  stav: null, maxZnaku: MAX_ZNAKU, sitekey: "",
  konv: {}, zpravy: [],
  volba: "stranka",       // "stranka" | "obecny" | {druh, id}; PN a hlasování jen odsud (volba.mjs)
  nabidkaCil: null,       // cíl ikonky {druh, id}, ke kterému se nad polem nabízejí otázky
  bezi: null,             // {tahId, od, bot, el, hotovo, konec: Promise, dokonci}
  odesila: false,
  blok: null,             // {kod, el, casovac}
  ts: null,               // Turnstile (turnstile.mjs)
  ctenar: false,          // čtenář s panelem něco udělal (otevřel ho, klikl do pole, poslal otázku): teprve pak Turnstile
  rezervace: false,       // inline padding-right na <html> patří panelu (rezervace z w.js nebo režim dok)
  ukladani: null, prekresleni: null,
  hlasenyLimit: null,     // kód limitu, který už šel do Umami (chat_limit jen při změně)
  rezim: null,            // poslední použitý režim panelu ("dok" | "prekryv" | "mobil")
  vratFokus: null,        // prvek, který panel otevřel (bublina, ikonka); po zavření se na něj vrátí fokus
  historie: null,         // poslední načtený seznam historie [{id, nazev, cas, kdy}] (historie.mjs), null = nenačteno
  historieKolo: 0,        // pořadí načtení pohledu historie: pozdě došlá odpověď staršího otevření se zahodí
  historieSlib: null, historieCas: 0,   // sdílené načtení pro nedávné konverzace (HISTORIE_CACHE_MS)
  konvKolo: 0,            // pořadí otevření konverzace: odpověď, kterou předběhlo jiné otevření nebo Nový chat, se zahodí
  el: {},
};

// ---------------------------------------------------------------- DOM pomocníci

function dole(el) {
  return el.scrollHeight - el.scrollTop - el.clientHeight < 40;
}

function uzke() {
  return rezim(innerWidth) === "mobil";
}

// ---------------------------------------------------------------- kontext a stránka

function zakladniKontext() {
  return kontext(document, window);
}

// Kontext otázky: PN nebo hlasování se do něj dostane jen ze S.volba (výběr čtenáře)
function aktualniKontext() {
  if (S.volba === "obecny") return {typ: "jina", uzke: uzke()};
  return kontext(document, window, typeof S.volba === "object" ? S.volba : null);
}

// Oddělovač „— teď na: tisk 300 —“, když se konverzace přenesla na jinou stránku (spec 5.5).
// Během rozepsané odpovědi se odloží až za ni (dokonciTah), ať nerozdělí odpověď z předchozí stránky.
function zkontrolujStranku() {
  if (S.bezi) return;
  const st = popisStranky(zakladniKontext());
  const maZpravy = S.zpravy.some((z) => z.role !== "oddelovac");
  if (maZpravy && S.konv.stranka && S.konv.stranka !== st) {
    const o = {role: "oddelovac", text: `— teď na: ${st} —`};
    S.zpravy.push(o);
    pripojZpravu(o);
  }
  S.konv.stranka = st;
  ulozHned();
}

// ---------------------------------------------------------------- uložení

function ulozHned() {
  clearTimeout(S.ukladani);
  S.ukladani = null;
  zapis(sessionStorage, K_KONV, S.konv);
  zapis(sessionStorage, K_ZRCADLO, S.zpravy.slice(-MAX_ZRCADLO));
}

function uloz() {
  if (S.ukladani === null) S.ukladani = setTimeout(ulozHned, ULOZENI_MS);
}

function oznacAktivitu() {
  S.konv.cas = Date.now();
}

function nactiUlozene() {
  const o = obnovZeZrcadla(cti(sessionStorage, K_KONV), cti(sessionStorage, K_ZRCADLO), Date.now());
  S.konv = o.konv;
  S.zpravy = o.zpravy;
  return o.tah;
}

// Zprávy z GET /konverzace/{id} jako zrcadlo panelu (zdroje odpovědi podle `citovane`)
function zpravyZeServeru(d) {
  return d.zpravy.map((z) => z.role === "uzivatel" ? {role: "uzivatel", text: String(z.text || "")}
    : {role: "bot", text: String(z.text || ""), kod: z.kod, stav: z.stav, zdroje: zdrojeZpravy(z.citovane, d.zdroje)})
    .slice(-MAX_ZRCADLO);
}

// ---------------------------------------------------------------- stavba panelu

function nactiCss() {
  if (document.querySelector("link[data-cz-chat]")) return;
  document.head.append(e("link", {rel: "stylesheet", href: new URL("chat.css", import.meta.url).href, "data-cz-chat": true}));
}

function postav() {
  nactiCss();
  const el = S.el;
  el.nadpis = e("h2", {id: "cz-chat-nadpis", class: "cz-chat-nadpis", text: NADPIS});
  el.cip = e("button", {type: "button", class: "cz-chat-cip", "aria-haspopup": "true", "aria-expanded": "false",
    "aria-controls": "cz-chat-volby", onclick: () => prepniVolby()});
  el.zrusitVyber = e("button", {type: "button", class: "cz-chat-tl cz-chat-zrusit",
    "aria-label": "Zrušit výběr, ptát se k celé stránce", text: "×", hidden: true, onclick: () => nastavVolbu("stranka")});
  el.volby = e("div", {id: "cz-chat-volby", class: "cz-chat-volby", role: "group", "aria-label": "K čemu se ptáte", hidden: true});
  // čip kontextu a nabídka otázek k položce jsou v patě nad polem zprávy (spec 4.2, 4.4)
  el.kontext = e("div", {class: "cz-chat-kontext"}, el.cip, el.zrusitVyber, el.volby);
  el.otazky = e("div", {class: "cz-chat-rychle", role: "group", "aria-label": "Návrhy otázek", hidden: true});
  el.historieTl = e("button", {type: "button", class: "cz-chat-tl", "aria-expanded": "false",
    "aria-controls": "cz-chat-historie", text: "Historie", onclick: () => prepniHistorii()});
  el.novy = tlacitko("Nový chat", () => novyChat());
  el.zavrit = e("button", {type: "button", class: "cz-chat-tl cz-chat-zavrit", "aria-label": "Zavřít", text: "×",
    onclick: () => zavri()});
  const hlava = e("div", {class: "cz-chat-hlava"},
    e("div", {class: "cz-chat-hlava-radek"}, el.nadpis, e("div", {class: "cz-chat-akce"}, el.historieTl, el.novy, el.zavrit)));

  el.zpravy = e("div", {class: "cz-chat-zpravy"});
  // pohled historie střídá plochu zpráv (spec 6.3)
  el.historie = e("div", {id: "cz-chat-historie", class: "cz-chat-historie", hidden: true});
  el.stav = e("div", {class: "cz-chat-stav", role: "status", "aria-live": "polite"});
  el.oznameni = e("div", {class: "cz-chat-sr", "aria-live": "polite"});

  el.ts = e("div", {class: "cz-chat-ts"});
  S.ts = new Turnstile(el.ts);
  nastavZdroje({api: API, uloz: ulozHned});
  el.tretiStrany = e("p", {class: "cz-chat-treti"}, TRETI_STRANY + " ",
    e("a", {href: `${API}/zasady`, target: "_blank", rel: "noopener", text: "Zásady chatu"}));
  el.pole = e("textarea", {class: "cz-chat-pole", rows: 2, "aria-label": "Vaše otázka", placeholder: "Zeptejte se…",
    maxlength: S.maxZnaku});
  el.pole.addEventListener("input", () => obnovCitac());
  el.pole.addEventListener("focus", () => akceCtenare());
  el.pole.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
      ev.preventDefault();
      odeslatZPole();
    }
  });
  el.citac = e("span", {class: "cz-chat-citac", "aria-live": "off"});
  el.odeslat = e("button", {type: "submit", class: "cz-chat-odeslat", text: "Odeslat"});
  el.formular = e("form", {class: "cz-chat-formular", onsubmit: (ev) => { ev.preventDefault(); odeslatNeboZastavit(); }},
    el.pole, e("div", {class: "cz-chat-formular-pata"}, el.citac, el.odeslat));
  el.zbyva = e("p", {class: "cz-chat-zbyva", hidden: true});
  const pata = e("div", {class: "cz-chat-pata"}, el.ts, el.tretiStrany, el.otazky, el.kontext, el.formular, el.zbyva,
    e("p", {class: "cz-chat-info"}, INFO_AI + " ",
      e("a", {href: `${API}/zasady`, target: "_blank", rel: "noopener", text: "Zásady"})));

  // role a aria atributy podle režimu nastavuje nastavRoli() z rozmer()
  el.panel = e("div", {id: "cz-chat-panel", class: "cz-chat-panel", hidden: true},
    hlava, el.zpravy, el.historie, el.stav, pata, el.oznameni);
  el.panel.addEventListener("keydown", klavesy);
  el.podklad = e("div", {class: "cz-chat-podklad", hidden: true, "aria-hidden": "true"});
  document.body.append(el.podklad, el.panel);

  if (window.visualViewport) {
    visualViewport.addEventListener("resize", rozmer);
    visualViewport.addEventListener("scroll", rozmer);
  }
  addEventListener("resize", rozmer);
  addEventListener("resize", () => prizpusobTabulky(el.zpravy));
  addEventListener("pagehide", ulozHned);
}

// Zámek posunu stránky pod panelem. overflow: hidden iOS nestačí: při psaní stránku posouvá k poli a obsah
// pod průhlednými lištami nad klávesnicí poskakuje. body se proto připne (position: fixed) a po zavření
// panelu se vrátí na původní místo.
function zamkniPosun() {
  if (S.zamekY != null) return;
  S.zamekY = window.scrollY || 0;
  document.documentElement.classList.add("cz-chat-zamceno");
  const b = document.body.style;
  b.position = "fixed"; b.top = `-${S.zamekY}px`; b.left = "0"; b.right = "0"; b.width = "100%";
}

function odemkniPosun() {
  document.documentElement.classList.remove("cz-chat-zamceno");
  if (S.zamekY == null) return;
  const y = S.zamekY;
  S.zamekY = null;
  const b = document.body.style;
  b.position = ""; b.top = ""; b.left = ""; b.right = ""; b.width = "";
  window.scrollTo(0, y);
}

// Rozvržení podle režimu (rozvrzeni.mjs): "dok" = třída cz-chat-dok na <html> odsune stránku o šířku panelu,
// "prekryv" = panel přes obsah, "mobil" = celá obrazovka se zámkem posunu a výškou z visualViewport
// (pole zprávy zůstane nad klávesnicí). Zavřený panel třídu cz-chat-dok nikdy nenechá.
function rozmer() {
  const p = S.el.panel;
  if (!p) return;
  const html = document.documentElement;
  if (p.hidden) {
    html.classList.remove("cz-chat-dok");
    zrusRezervaci();
    return;
  }
  const r = rezim(innerWidth);
  const pravidla = pravidlaRezimu(r);
  html.classList.toggle("cz-chat-dok", pravidla.dok);
  // V režimu dok drží místo i inline padding (jako rezervace z w.js): třída cz-chat-dok začne platit až
  // s načteným chat.css a do té doby by obsah poskočil. Mimo dok se rezervace zruší.
  if (pravidla.dok) {
    html.style.paddingRight = SIRKA_PANELU + "px";
    S.rezervace = true;
  } else zrusRezervaci();
  if (pravidla.zamekPosunu) zamkniPosun();
  else odemkniPosun();
  if (r === "mobil") {
    const vv = window.visualViewport;
    p.style.height = `${vv ? vv.height : innerHeight}px`;
    p.style.top = `${vv ? vv.offsetTop : 0}px`;
  } else {
    p.style.height = "";
    p.style.top = "";
  }
  if (r !== S.rezim) {
    S.rezim = r;
    nastavRoli(r);
    prizpusobTabulky(S.el.zpravy);    // šířka zpráv se změnou režimu mění
  }
}

// Inline padding na <html> maže jen panel, který ho nastavil (sám nebo w.js), ať nesmaže cizí styl stránky
function zrusRezervaci() {
  if (!S.rezervace) return;
  S.rezervace = false;
  document.documentElement.style.paddingRight = "";
}

// Role a aria atributy panelu podle režimu (spec 3.4): mobil = modální dialog, jinak doplňkový panel
function nastavRoli(r) {
  for (const [jmeno, hodnota] of Object.entries(pravidlaRezimu(r).atributy)) {
    if (hodnota === null) S.el.panel.removeAttribute(jmeno);
    else S.el.panel.setAttribute(jmeno, hodnota);
  }
}

// ---------------------------------------------------------------- přístupnost: fokus a Esc

function fokusovatelne() {
  return [...S.el.panel.querySelectorAll("button, a[href], textarea, input, [tabindex]:not([tabindex='-1'])")]
    .filter((x) => !x.disabled && x.getClientRects().length > 0);
}

// Vrstvy v panelu, které Esc zavře dřív než panel, od nejvyšší: {otevrena: () => boolean, zavri: () => void}
// Výběr u čipu leží nad historií (otevřít jde i při otevřené historii), proto se zavírá první.
const VRSTVY = [
  {otevrena: () => !S.el.volby.hidden, zavri: () => { prepniVolby(false); S.el.cip.focus(); }},
  {otevrena: () => !S.el.historie.hidden, zavri: () => { prepniHistorii(false); S.el.historieTl.focus(); }},
];

// Zavře nejvyšší otevřenou vrstvu; vrací, jestli nějakou zavřela
function zavriVrstvu() {
  const v = VRSTVY.find((x) => x.otevrena());
  if (!v) return false;
  v.zavri();
  return true;
}

// Esc: nejdřív otevřená vrstva, pak panel (mobil, překryv); ukotvený panel Esc nezavře (spec 3.4).
// Tab: past fokusu jen v režimu mobil, jinak jde fokus z panelu normálně na stránku.
function klavesy(ev) {
  const pravidla = pravidlaRezimu(rezim(innerWidth));
  if (ev.key === "Escape") {
    if (zavriVrstvu()) ev.preventDefault();
    else if (pravidla.escZavre) {
      ev.preventDefault();
      zavri();
    }
    return;
  }
  if (ev.key !== "Tab" || !pravidla.pastFokusu) return;
  const f = fokusovatelne();
  if (!f.length) return;
  const prvni = f[0], posledni = f[f.length - 1];
  if (ev.shiftKey && document.activeElement === prvni) {
    ev.preventDefault();
    posledni.focus();
  } else if (!ev.shiftKey && document.activeElement === posledni) {
    ev.preventDefault();
    prvni.focus();
  }
}

// ---------------------------------------------------------------- čip kontextu

function obnovCip() {
  S.el.cip.textContent = `Ptáte se k: ${popisKontextu(aktualniKontext())} ▾`;
  S.el.zrusitVyber.hidden = S.volba === "stranka";
}

// Nová volba kontextu: uloží výběr položky k této stránce (cz-chat-konv.vyber), překreslí čip a nabídku
// a změnu ohlásí čtečce. Nabídka otázek k ikonce zmizí, když nová volba k jejímu cíli nepatří.
function nastavVolbu(v, {fokus = true} = {}) {
  S.volba = v;
  if (typeof v === "object") S.konv.vyber = {stranka: popisStranky(zakladniKontext()), druh: v.druh, id: v.id};
  else delete S.konv.vyber;
  if (S.nabidkaCil && !volbaOdpovidaCili(v, S.nabidkaCil)) S.nabidkaCil = null;
  ulozHned();
  prepniVolby(false);
  obnovCip();
  obnovOtazky();
  oznam(`Ptáte se k: ${popisKontextu(aktualniKontext())}`);
  if (fokus) S.el.pole.focus();
}

// Oznámení čtečce v aria-live (spec 3.4): oblast se nejdřív vyprázdní a text přijde v dalším snímku,
// ať se ohlásí i stejný text znovu
function oznam(text) {
  const o = S.el.oznameni;
  o.textContent = "";
  const zapis = () => { o.textContent = text; };
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(zapis);
  else setTimeout(zapis, 0);
}

// Otázky k položce vybrané ikonkou, nad čipem (spec 4.4); klik otázku hned odešle
function obnovOtazky() {
  const el = S.el;
  const otazky = S.nabidkaCil ? otazkyProCil(S.nabidkaCil) : [];
  el.otazky.replaceChildren(...otazky.map((o) => tlacitkoOtazky(o)));
  el.otazky.hidden = !otazky.length;
  // prázdný panel: návrhy stránky se schovají, dokud jsou nad polem otázky k položce (ať nejsou dvoje)
  el.zpravy.querySelector(".cz-chat-prazdne")?.replaceWith(prazdnyStav());
}

function prepniVolby(ukaz) {
  const el = S.el;
  const otevrit = ukaz === undefined ? el.volby.hidden : ukaz;
  el.volby.hidden = !otevrit;
  el.cip.setAttribute("aria-expanded", String(otevrit));
  if (!otevrit) return;
  const k = zakladniKontext();
  const moznosti = [{v: "stranka", text: `celá stránka (${popisStranky(k)})`}];
  if (k.typ !== "jina") moznosti.push({v: "obecny", text: "obecný dotaz"});
  el.volby.replaceChildren(...moznosti.map((m) => {
    const vybrano = JSON.stringify(m.v) === JSON.stringify(S.volba);
    return e("button", {type: "button", class: "cz-chat-volba", "aria-pressed": String(vybrano), text: m.text,
      onclick: () => nastavVolbu(m.v)});
  }));
  el.volby.querySelector("button")?.focus();
}

// ---------------------------------------------------------------- vykreslení zpráv

function systemovyPrvek(h, navic = []) {
  const deti = [e("p", {text: h.text})];
  if (h.odkazy.length) {
    deti.push(e("ul", {class: "cz-chat-odkazy"}, ...h.odkazy.map((o) => e("li", {},
      e("a", {href: o.href, text: o.text, ...(o.href.startsWith("http") ? {target: "_blank", rel: "noopener"} : {})})))));
  }
  if (h.akce === "novy_chat") navic = [...navic, tlacitko("Nový chat", () => novyChat())];
  if (navic.length) deti.push(e("div", {class: "cz-chat-system-akce"}, ...navic));
  return e("div", {class: "cz-chat-system", role: "note"}, ...deti);
}

function prvekZpravy(z) {
  if (z.role === "oddelovac") return e("div", {class: "cz-chat-oddelovac", role: "separator", text: z.text});
  if (z.role === "uzivatel") {
    // popisek kontextu („k PN 2330 · tisk 311“) jen u otázek k položce; zprávy ze serveru ho nemají
    return e("div", {class: "cz-chat-zprava cz-chat-uzivatel", text: z.text},
      typeof z.kontext === "string" && z.kontext ? e("span", {class: "cz-chat-k", text: "k " + z.kontext}) : null);
  }
  if (z.stav === "odmitnuto") return systemovyPrvek(hlaska("odmitnuto"));
  const obal = e("div", {class: "cz-chat-zprava cz-chat-bot"});
  const text = e("div", {class: "cz-chat-text"});
  vyplnText(text, z, {streamuje: z.stav === "probiha", uzke: uzke()});
  obal.append(cipAI(), text);
  if (z.stav === "probiha" && !z.text) obal.classList.add("cz-chat-ceka");
  if (z.stav === "preruseno") obal.append(e("p", {class: "cz-chat-poznamka", text: "Odpověď jste zastavili."}));
  if (z.stav === "chyba") obal.append(systemovyPrvek(hlaska("chyba")));
  if (z.stav === "strop") obal.append(systemovyPrvek(hlaska("strop")));
  obal.append(...doplnky(z));
  return obal;
}

// Nabídnutá otázka (prázdný stav, nabídka k ikonce): klik ji hned odešle. Během odpovědi a při tvrdém limitu
// je zakázaná (odesli by ji tiše zahodil), obnovTlacitka() ji pak zase povolí.
function otazkyZakazane() {
  return Boolean(S.bezi || S.blok);
}

function tlacitkoOtazky(o) {
  const b = tlacitko(o, () => odesli(o), "cz-chat-otazka");
  b.disabled = otazkyZakazane();
  return b;
}

// Čip „AI“ nad odpovědí (audit E5): čtečka přečte celý popis, vizuálně jen zkratka. Stojí mimo .cz-chat-text,
// takže ho překreslení rozepsané odpovědi ani „Kopírovat“ nezasáhnou.
function cipAI() {
  return e("span", {class: "cz-chat-ai", title: CIP_AI.titulek},
    e("span", {"aria-hidden": "true", text: CIP_AI.text}), e("span", {class: "cz-chat-sr", text: CIP_AI.popis}));
}

// Prázdný panel začíná upozorněním, že odpovídá AI, ne člověk (AI Act čl. 50 odst. 1, audit E2)
function prazdnyStav() {
  const k = zakladniKontext();
  const otazky = S.nabidkaCil ? [] : otazkyProStranku(k.typ);
  const obal = e("div", {class: "cz-chat-prazdne"},
    e("p", {class: "cz-chat-ai-uvod", role: "note"}, cipAI(), " " + UVOD_AI),
    e("p", {class: "cz-chat-uvod", text: "Zeptejte se na tisky, pozměňovací návrhy, hlasování nebo zákony."}),
    otazky.length ? e("ul", {class: "cz-chat-otazky"},
      ...otazky.map((o) => e("li", {}, tlacitkoOtazky(o)))) : null);
  doplnNedavne(obal);
  return obal;
}

// Pod návrhy otázek nejvýš 3 nedávné konverzace (spec 6.3). Doplní se až po načtení seznamu a jen do prázdného
// stavu, který je ještě ve stránce (mezitím mohla přibýt zpráva nebo se prázdný stav překreslit).
async function doplnNedavne(obal) {
  const p = await historieProNedavne();
  if (!p || !obal.isConnected || obal.querySelector(".cz-chat-nedavne")) return;
  const s = sekceNedavnych(nedavne(p, S.konv.id));
  if (s) obal.append(s);
}

function sekceNedavnych(polozky) {
  if (!polozky.length) return null;
  return e("div", {class: "cz-chat-nedavne"},
    e("h3", {class: "cz-chat-hist-nadpis", text: "Nedávné konverzace"}),
    e("ul", {class: "cz-chat-hist"}, ...polozky.map((p) => e("li", {class: "cz-chat-hist-radek"}, tlacitkoKonverzace(p)))));
}

// Nedávné konverzace podle aktuálního S.historie (po smazání nebo po 404 položka zmizí)
function obnovNedavne() {
  const s = S.el.zpravy.querySelector(".cz-chat-nedavne");
  if (!s) return;
  const novy = sekceNedavnych(nedavne(S.historie, S.konv.id));
  if (novy) s.replaceWith(novy);
  else s.remove();
}

function vykresliVse() {
  const el = S.el;
  const zpravy = S.zpravy.filter((z) => z.role !== "oddelovac");
  el.zpravy.replaceChildren(...(zpravy.length ? S.zpravy.map(prvekZpravy) : [prazdnyStav()]));
  if (S.bezi) S.bezi.el = el.zpravy.lastElementChild;
  if (S.blok) el.zpravy.append(S.blok.el);
  el.tretiStrany.hidden = S.zpravy.some((z) => z.role === "uzivatel");
  el.zpravy.scrollTop = el.zpravy.scrollHeight;
  obnovTlacitka();
}

function pripojZpravu(z) {
  const el = S.el.zpravy;
  if (!el) return null;
  const prazdne = el.querySelector(".cz-chat-prazdne");
  if (prazdne) prazdne.remove();
  const bylDole = dole(el);
  const p = prvekZpravy(z);
  if (S.blok && S.blok.el.parentNode === el) el.insertBefore(p, S.blok.el);
  else el.append(p);
  if (bylDole) el.scrollTop = el.scrollHeight;
  return p;
}

function nahradPrvek(z, stary) {
  const novy = prvekZpravy(z);
  if (stary && stary.parentNode) stary.replaceWith(novy);
  return novy;
}

function prekresliBezici() {
  if (S.prekresleni !== null) return;
  S.prekresleni = setTimeout(() => {
    S.prekresleni = null;
    const b = S.bezi;
    if (!b || !b.el) return;
    const el = S.el.zpravy;
    const bylDole = dole(el);
    const t = b.el.querySelector(".cz-chat-text");
    if (t) vyplnText(t, b.bot, {streamuje: true, uzke: uzke()});
    b.el.classList.toggle("cz-chat-ceka", !b.bot.text);
    if (bylDole) el.scrollTop = el.scrollHeight;
  }, PREKRESLENI_MS);
}

function ukazHlasku(kod, data = {}) {
  const h = hlaska(kod, {ct: zakladniKontext().ct, ...data});
  if (h.blokuje) return zablokuj(kod, data);
  pripojSystem(systemovyPrvek(h));
}

// systémový prvek na konec zpráv; vrací funkci, která ho odstraní (přechodné hlášky: opakování, Turnstile)
function pripojSystem(p) {
  S.el.zpravy.querySelector(".cz-chat-prazdne")?.remove();
  S.el.zpravy.append(p);
  S.el.zpravy.scrollTop = S.el.zpravy.scrollHeight;
  S.el.oznameni.textContent = p.textContent;
  return () => p.remove();
}

// ---------------------------------------------------------------- tvrdé limity (pole zprávy zablokované)

function zablokuj(kod, data = {}) {
  zrusBlok();
  const d = {ct: zakladniKontext().ct, ...data};
  const el = systemovyPrvek(hlaska(kod, d));
  S.blok = {kod, el, casovac: null};
  if (S.hlasenyLimit !== kod) udalost("chat_limit", {kod});
  S.hlasenyLimit = kod;
  if (kod === "limit_hodina" && data.znovu_v) {
    // odpočet: text se obnovuje, pole se odblokuje samo
    S.blok.casovac = setInterval(() => {
      if (Date.now() >= Date.parse(data.znovu_v)) {
        zrusBlok();
        obnovStav();
      } else el.querySelector("p").textContent = hlaska(kod, d).text;
    }, 15000);
  }
  pripojSystem(el);
  obnovTlacitka();
}

function zrusBlok() {
  if (!S.blok) return;
  clearInterval(S.blok.casovac);
  S.blok.el.remove();
  S.blok = null;
  obnovTlacitka();
}

function obnovTlacitka() {
  const el = S.el;
  if (!el.pole) return;
  const zablokovano = Boolean(S.blok);
  el.pole.disabled = zablokovano;
  el.odeslat.textContent = S.bezi ? "Zastavit" : "Odeslat";
  el.odeslat.disabled = zablokovano && !S.bezi;
  el.odeslat.classList.toggle("cz-chat-zastavit", Boolean(S.bezi));
  el.novy.disabled = Boolean(S.bezi);
  // během běžící odpovědi je historie vypnutá (spec 6.3)
  el.historieTl.disabled = Boolean(S.bezi);
  for (const b of el.panel.querySelectorAll(".cz-chat-hist-polozka, .cz-chat-hist .cz-chat-mini")) b.disabled = Boolean(S.bezi);
  for (const b of el.panel.querySelectorAll(".cz-chat-otazka")) b.disabled = otazkyZakazane();
  obnovCitac();
}

function obnovCitac() {
  const el = S.el;
  const n = el.pole.value.length;
  el.citac.textContent = `${n} / ${S.maxZnaku}`;
  el.citac.classList.toggle("cz-chat-citac-plno", n >= S.maxZnaku * 0.9);
}

function obnovZbyva(n) {
  const t = zbyvaText(n);
  S.el.zbyva.textContent = t;
  S.el.zbyva.hidden = !t;
}

// ---------------------------------------------------------------- /stav a Turnstile

// Turnstile (spec 11.2 navrhu v3): skript se načte až po akci čtenáře, ne při automatickém otevření panelu
// na každé stránce (rozběhnutá odpověď, panel otevřený podle localStorage). Token po 428 řeší Turnstile.novy().
function pripravOvereni() {
  if (S.ctenar && S.sitekey) S.ts.priprav(S.sitekey);
}

// Čtenář panel otevřel nebo ho používá (pole, otázka, Nový chat): načte se Turnstile a do localStorage jde
// „otevřeno“. Tak se stav otevření zapíše i u panelu, který se předtím otevřel sám (rozběhnutá odpověď).
function akceCtenare() {
  S.ctenar = true;
  pripravOvereni();
  ulozOtevreni(true);
}

async function obnovStav() {
  let d = null, kod = null;
  try {
    const r = await fetch(`${API}/stav`, {cache: "no-store"});
    if (r.ok) d = await r.json();
    else kod = "vypnuto";       // skrytý režim bez platné cookie: asistent tu teď není
  } catch {
    kod = "spojeni";
  }
  if (d) {
    S.stav = d;
    S.maxZnaku = Number.isInteger(d.max_znaku_zpravy) && d.max_znaku_zpravy > 0 ? d.max_znaku_zpravy : MAX_ZNAKU;
    S.el.pole.maxLength = S.maxZnaku;
    S.sitekey = typeof d.turnstile_sitekey === "string" ? d.turnstile_sitekey : "";
    kod = d.kod || null;
    obnovZbyva(d.zbyva_otazek);
    pripravOvereni();
  }
  if (kod === "spojeni") return ukazHlasku(kod);
  if (kod) return zablokuj(kod, d || {});
  if (S.blok && S.blok.kod !== "limit_konverzace") zrusBlok();
  if (!S.blok) S.hlasenyLimit = null;
  obnovTlacitka();
}

// ---------------------------------------------------------------- odeslání

function odeslatZPole() {
  const text = S.el.pole.value.trim();
  if (!text) return;
  if (S.bezi) return nabidniZastaveni(text);
  odesli(text);
}

function odeslatNeboZastavit() {
  if (S.bezi) return zastav();
  odeslatZPole();
}

function nabidniZastaveni(text) {
  const p = systemovyPrvek({text: "Předchozí odpověď ještě běží.", odkazy: []}, [
    tlacitko("Zastavit předchozí a zeptat se", async () => {
      p.remove();
      const b = S.bezi;
      if (b) {
        zastav();
        await b.konec;
      }
      odesli(text);
    }),
  ]);
  pripojSystem(p);
}

const spi = (ms) => new Promise((ok) => setTimeout(ok, ms));

async function posliZpravu(text, k) {
  let tsPokusu = 0, obsazeno = 0;
  for (;;) {
    let r;
    const token = S.ts.token;
    try {
      r = await fetch(`${API}/zprava`, {
        method: "POST", headers: {"Content-Type": "application/json"}, cache: "no-store",
        body: JSON.stringify({text, konverzace_id: S.konv.id || null, kontext: k, turnstile: token || null}),
      });
    } catch {
      return {kod: "spojeni", mozna: true};
    } finally {
      if (token) S.ts.zahod();      // token je jednorázový: po každém POST, který ho nesl, se vyžádá nový
    }
    if (r.ok && (r.headers.get("content-type") || "").startsWith("text/event-stream")) return {odpoved: r};
    let d = {};
    try { d = await r.json(); } catch { /* tělo bez JSON */ }
    const kod = typeof d.kod === "string" ? d.kod : "chyba";
    if (kod === "turnstile" && S.sitekey && tsPokusu < MAX_TURNSTILE) {
      // token se spotřeboval nebo vypršel: nový token a stejná zpráva znovu, bez zásahu uživatele
      tsPokusu++;
      const skryj = pripojSystem(systemovyPrvek(hlaska("turnstile")));
      const t = await S.ts.novy();
      skryj();
      if (!t) return {kod: "overeni_nedostupne"};
      continue;
    }
    if (kod === "turnstile") return {kod: "overeni_nedostupne"};
    if (kod === "obsazeno") {
      if (obsazeno >= MAX_OBSAZENO) return {kod: "obsazeno_trvale"};
      obsazeno++;
      const s = Number(r.headers.get("retry-after"));
      const skryj = pripojSystem(systemovyPrvek(hlaska("obsazeno")));
      await spi((Number.isFinite(s) && s > 0 ? Math.min(s, 30) : 5) * 1000);
      skryj();
      continue;
    }
    return {kod, data: d};
  }
}

async function odesli(text) {
  text = String(text || "").trim().slice(0, S.maxZnaku);
  if (!text || S.blok || S.bezi || S.odesila) return;
  akceCtenare();
  if (!S.el.historie.hidden) prepniHistorii(false);     // otázka patří do plochy zpráv
  S.odesila = true;
  S.el.odeslat.disabled = true;
  zkontrolujStranku();
  const k = aktualniKontext();
  const otazka = {role: "uzivatel", text};
  if (k.pn || k.hlasovani) otazka.kontext = popisKontextu(k);
  S.nabidkaCil = null;
  obnovOtazky();
  S.zpravy.push(otazka);
  const prvek = pripojZpravu(otazka);
  S.el.tretiStrany.hidden = true;
  S.el.pole.value = "";
  obnovCitac();
  S.el.stav.textContent = "Odesílám…";
  const v = await posliZpravu(text, k);
  S.odesila = false;
  S.el.stav.textContent = "";
  if (!v.odpoved && v.mozna && S.konv.id) {
    // spojení spadlo po odeslání: odpověď mohla na serveru vzniknout, nabídne se její načtení, ne nové odeslání;
    // text se vrátí do pole, ať jde otázku poslat znovu, když odpověď nevznikla
    if (!S.el.pole.value) S.el.pole.value = text;
    ulozHned();
    obnovTlacitka();
    return nabidniNacteni("spojeni_pred_startem");
  }
  if (!v.odpoved) {
    // zpráva neodešla: zmizí z konverzace a vrátí se do pole, ať ji uživatel nemusí psát znovu
    S.zpravy.splice(S.zpravy.indexOf(otazka), 1);
    prvek?.remove();
    S.el.pole.value = text;
    S.el.tretiStrany.hidden = S.zpravy.some((z) => z.role === "uzivatel");
    ulozHned();
    obnovTlacitka();
    ukazHlasku(v.kod, v.data || {});
    return;
  }
  udalost("chat_query", {stranka: k.typ});
  const bot = {role: "bot", text: "", stav: "probiha"};
  S.zpravy.push(bot);
  zacniTah(bot, pripojZpravu(bot), null, 0);
  ulozHned();
  sleduj(S.bezi, v.odpoved);
}

// ---------------------------------------------------------------- stream tahu (čtení a připojení v proud.mjs)

function zacniTah(bot, el, tahId, od) {
  let dokonci;
  const konec = new Promise((ok) => { dokonci = ok; });
  S.bezi = {tahId, od, bot, el, hotovo: false, konec, dokonci};
  obnovTlacitka();
}

async function sleduj(b, odpoved = null) {
  const vysledek = await sledujTah(b, {odpoved, api: API, naUdalost: (u) => zpracuj(b, u)});
  if (vysledek !== "ztraceno" || S.bezi !== b || b.hotovo) return;
  if (b.tahId) return dohledejZeServeru(b);
  // spadlo před událostí `start`: odpověď mohla vzniknout, ale tah neznáme
  zahodTah(b);
  if (S.konv.id) nabidniNacteni("spojeni_pred_startem");
  else ukazHlasku("spojeni");
}

function zpracuj(b, u) {
  const d = u.data || {};
  switch (u.typ) {
    case "start":
      if (typeof d.konverzace_id === "string") S.konv.id = d.konverzace_id;
      if (typeof d.tah_id === "string") b.tahId = d.tah_id;
      oznacAktivitu();
      break;
    case "stav":
      if (typeof d.text === "string") S.el.stav.textContent = d.text;
      break;
    case "delta":
      if (typeof d.text === "string" && b.bot.stav !== "odmitnuto") {
        b.bot.text += d.text;
        if (S.el.stav.textContent !== "Píšu odpověď…") S.el.stav.textContent = "Píšu odpověď…";
        prekresliBezici();
      }
      break;
    case "overeni":
      // čipy ověření citátu kreslí zdroje.mjs po konci tahu; text „(neověřeno ve zdroji)“ vkládá server sám
      if (Array.isArray(d.citaty)) b.bot.citaty = [...(b.bot.citaty || []), ...d.citaty];
      break;
    case "zdroje":
      if (Array.isArray(d.zdroje)) b.bot.zdroje = d.zdroje;
      break;
    case "chyba":
      if (d.kod === "odmitnuto") {
        // odmítnutí uprostřed streamu: celý zobrazený text odpovědi se stáhne hned
        b.bot.text = "";
        b.bot.stav = "odmitnuto";
        b.bot.citaty = [];
        b.bot.zdroje = [];
        clearTimeout(S.prekresleni);
        S.prekresleni = null;
        b.el = nahradPrvek(b.bot, b.el);
      } else b.bot.stav = "chyba";
      break;
    case "konec":
      dokonciTah(b, d);
      return;
    default:
      return;
  }
  S.konv.tah = b.tahId ? {id: b.tahId, od: b.od} : null;
  uloz();
}

function dokonciTah(b, d) {
  b.hotovo = true;
  clearTimeout(S.prekresleni);
  S.prekresleni = null;
  if (typeof d.kod === "string") b.bot.kod = d.kod;
  if (b.bot.stav !== "odmitnuto") b.bot.stav = typeof d.stav === "string" ? d.stav : b.bot.stav;
  if (b.bot.stav === "probiha") b.bot.stav = "ok";
  b.el = nahradPrvek(b.bot, b.el);
  S.el.stav.textContent = "";
  // čtečce vykreslený text (bez značek markdownu)
  S.el.oznameni.textContent = b.bot.stav === "odmitnuto" ? hlaska("odmitnuto").text
    : b.el?.querySelector(".cz-chat-text")?.textContent || "";
  if (Number.isInteger(d.zbyva_otazek)) obnovZbyva(d.zbyva_otazek);
  if (S.bezi === b) S.bezi = null;
  S.konv.tah = null;
  oznacAktivitu();
  if (!S.el.panel.hidden) zkontrolujStranku();
  ulozHned();
  obnovTlacitka();
  b.dokonci();
}

// Rozepsaná odpověď, o které nic nevíme: zmizí z konverzace (otázka zůstává) a tah se uvolní
function zahodTah(b) {
  b.hotovo = true;
  const i = S.zpravy.indexOf(b.bot);
  if (i >= 0) S.zpravy.splice(i, 1);
  b.el?.remove();
  S.el.stav.textContent = "";
  if (S.bezi === b) S.bezi = null;
  S.konv.tah = null;
  ulozHned();
  obnovTlacitka();
  b.dokonci();
}

// Tah se nepodařilo dočíst: konečný stav odpovědi z GET /konverzace/{id} (server je zdroj pravdy)
async function dohledejZeServeru(b) {
  const d = (await nactiKonverzaci(S.konv.id)).data;
  const posledni = d && [...d.zpravy].reverse().find((z) => z.role === "bot");
  if (posledni && posledni.stav !== "probiha") {
    b.bot.text = posledni.text || "";
    b.bot.zdroje = zdrojeZpravy(posledni.citovane, d.zdroje);
    dokonciTah(b, {kod: posledni.kod, stav: posledni.stav});
    return;
  }
  dokonciTah(b, {stav: b.bot.text ? "preruseno" : "chyba"});
}

// Hláška s tlačítkem „Načíst znovu“: GET posledního stavu konverzace, nikdy nové odeslání otázky
function nabidniNacteni(kod) {
  const p = systemovyPrvek(hlaska(kod), [tlacitko("Načíst znovu", async () => {
    if (S.bezi) return;      // mezitím běží nový tah: načtení konverzace by ho přepsalo
    p.remove();
    const v = await nactiKonverzaci(S.konv.id);
    if (S.bezi) return;      // tah se rozběhl během načítání
    if (v.chyba) return nabidniNacteni("spojeni");       // výpadek sítě: načtení jde zkusit znovu
    if (!v.data) return ukazHlasku("konverzace_nedostupna");
    const d = v.data;
    S.zpravy = zpravyZeServeru(d);
    const posledni = S.zpravy[S.zpravy.length - 1];
    const vznika = posledni && posledni.role === "bot" && posledni.stav === "probiha";
    if (vznika) S.zpravy.pop();
    oznacAktivitu();
    ulozHned();
    vykresliVse();
    if (vznika || !posledni || posledni.role !== "bot") nabidniNacteni("odpoved_vznika");
  })]);
  pripojSystem(p);
}

function zastav() {
  const b = S.bezi;
  if (!b || !b.tahId) return;
  S.el.stav.textContent = "Zastavuji…";
  zastavTah(b.tahId, {api: API});
}

// ---------------------------------------------------------------- konverzace: obnova, nový chat, smazání

// {data} | {nenalezeno: true} (404) | {chyba: true} (síť, jiný stav, neplatné tělo), viz historie.mjs
async function nactiKonverzaci(id) {
  if (typeof id !== "string" || !RE_ID.test(id)) return {nenalezeno: true};
  let r;
  try {
    r = await fetch(`${API}/konverzace/${id}`, {cache: "no-store"});
  } catch {
    return {chyba: true};
  }
  let telo = null;
  if (r.ok) {
    try { telo = await r.json(); } catch { /* neplatné tělo = chyba */ }
  }
  return vysledekKonverzace(r.status, telo);
}

function vycisti() {
  S.konvKolo++;                 // rozběhnuté otevření konverzace ze seznamu už panel nepřepíše
  S.konv = {stranka: popisStranky(zakladniKontext())};
  S.zpravy = [];
  S.volba = "stranka";
  S.nabidkaCil = null;
  S.historieSlib = null;        // dokončená konverzace patří mezi nedávné: seznam se načte znovu
  odeberTecku();
  zavriNahled();
  if (S.blok && S.blok.kod === "limit_konverzace") zrusBlok();
  ulozHned();
  obnovCip();
  obnovOtazky();
  vykresliVse();
}

function novyChat() {
  if (S.bezi) return;
  akceCtenare();
  prepniHistorii(false);
  vycisti();
  obnovStav();
  S.el.pole.focus();
}

// ---------------------------------------------------------------- historie konverzací (spec 6.2, 6.3)

// Seznam konverzací relace z GET /konverzace (položky ověřuje historie.mjs); chyba nebo jiný stav než 200 = null
async function nactiHistorii() {
  try {
    const r = await fetch(`${API}/konverzace`, {cache: "no-store"});
    if (r.status !== 200) return null;
    return polozkyHistorie(await r.json(), Date.now());
  } catch {
    return null;
  }
}

function zapamatujHistorii(p) {
  S.historie = p;
  S.historieSlib = Promise.resolve(p);
  S.historieCas = Date.now();
}

// Prázdný stav se překresluje často (volba kontextu, nabídka otázek): seznam se sdílí a nejvýš jednou za
// HISTORIE_CACHE_MS načte znovu. I neúspěch (slib s null) platí do konce té doby, jinak by každé překreslení
// prázdného stavu při výpadku poslalo nový dotaz.
function historieProNedavne() {
  const ted = Date.now();
  if (historieZastarala(Boolean(S.historieSlib), S.historieCas, ted, HISTORIE_CACHE_MS)) {
    S.historieCas = ted;
    S.historieSlib = nactiHistorii().then((p) => {
      if (p) S.historie = p;
      return p;
    });
  }
  return S.historieSlib;
}

// Přepne plochu zpráv na seznam konverzací a zpět; ukaz = undefined přepne. Při otevření vždy čerstvý seznam.
async function prepniHistorii(ukaz) {
  const el = S.el;
  if (!el.historie) return;
  const otevrit = ukaz === undefined ? el.historie.hidden : ukaz;
  if (otevrit && S.bezi) return;
  if (!otevrit && el.historie.hidden) return;
  el.historie.hidden = !otevrit;
  el.zpravy.hidden = otevrit;
  el.historieTl.setAttribute("aria-expanded", String(otevrit));
  const kolo = ++S.historieKolo;
  if (!otevrit) {
    el.zpravy.scrollTop = el.zpravy.scrollHeight;
    return;
  }
  prepniVolby(false);
  el.historie.replaceChildren(e("p", {class: "cz-chat-hist-info", text: "Načítám…"}));
  const p = await nactiHistorii();
  if (kolo !== S.historieKolo || el.historie.hidden) return;
  if (p) zapamatujHistorii(p);
  else S.historie = null;
  vykresliHistorii();
}

// Obsah pohledu historie z S.historie; uvod = systémová hláška nad seznamem (smazání, nedostupná konverzace)
function vykresliHistorii(uvod = null) {
  const el = S.el;
  const deti = [e("h3", {class: "cz-chat-hist-nadpis", text: "Historie konverzací"})];
  if (uvod) deti.push(uvod);
  if (S.historie === null) deti.push(systemovyPrvek(hlaska("spojeni")));
  else if (!S.historie.length) deti.push(e("p", {class: "cz-chat-hist-info", text: "Zatím tu nejsou žádné konverzace."}));
  else deti.push(e("ul", {class: "cz-chat-hist"}, ...S.historie.map(radekHistorie)));
  el.historie.replaceChildren(...deti);
  obnovTlacitka();
}

// Tlačítko položky: název jde jen do textContent (cizí text čtenáře, spec 8), id je ověřené v historie.mjs
function tlacitkoKonverzace(p) {
  const aktualni = p.id === S.konv.id;
  return e("button", {type: "button", class: "cz-chat-hist-polozka", "aria-current": aktualni ? "true" : null,
    disabled: Boolean(S.bezi), onclick: () => otevriKonverzaci(p.id)},
    e("span", {class: "cz-chat-hist-nazev", text: p.nazev}),
    e("span", {class: "cz-chat-hist-kdy", text: aktualni ? `${p.kdy} · tato konverzace` : p.kdy}));
}

function radekHistorie(p) {
  return e("li", {class: "cz-chat-hist-radek"}, tlacitkoKonverzace(p),
    e("button", {type: "button", class: "cz-chat-tl cz-chat-mini", "aria-label": "Smazat konverzaci: " + p.nazev,
      text: "Smazat", disabled: Boolean(S.bezi), onclick: () => smazatKonverzaci(p.id)}));
}

// Hláška v právě viditelném pohledu: v historii nad seznamem, v prázdném panelu pod nedávnými konverzacemi
// (prázdný stav nezmizí). Blokující kódy (limity) jdou jako dosud přes ukazHlasku.
function hlaskaVPohledu(kod) {
  const h = hlaska(kod, {ct: zakladniKontext().ct});
  if (h.blokuje) return ukazHlasku(kod);
  const p = systemovyPrvek(h);
  if (!S.el.historie.hidden) vykresliHistorii(p);
  else {
    S.el.zpravy.append(p);
    S.el.zpravy.scrollTop = S.el.zpravy.scrollHeight;
  }
  oznam(h.text);
}

// Otevře konverzaci ze seznamu (historie, nedávné): načte ji ze serveru a vrátí se do chatu.
// Nedostupná konverzace (404: smazaná, vypršelá, jiná relace) ze seznamu zmizí; při výpadku sítě zůstane.
// Dvě otevření rychle po sobě (nebo otevření a Nový chat): platí poslední akce (S.konvKolo).
async function otevriKonverzaci(id) {
  if (S.bezi || S.odesila || typeof id !== "string" || !RE_ID.test(id)) return;
  if (id === S.konv.id && S.zpravy.length) {
    // aktuální konverzace: jen zpět do chatu
    prepniHistorii(false);
    S.el.pole.focus();
    return;
  }
  const kolo = ++S.konvKolo;
  const v = await nactiKonverzaci(id);
  if (kolo !== S.konvKolo) return;      // mezitím jiné otevření, Nový chat nebo smazání aktuální konverzace
  if (S.bezi || S.odesila) return;      // mezitím se rozběhl tah: načtená konverzace by ho přepsala
  if (v.chyba) return hlaskaVPohledu("spojeni");
  if (!v.data) {
    if (S.historie) zapamatujHistorii(bezPolozky(S.historie, id));
    obnovNedavne();
    return hlaskaVPohledu("konverzace_nedostupna");
  }
  const d = v.data;
  const vyber = S.konv.vyber;           // výběr položky patří ke stránce, ne ke konverzaci
  S.konv = {id, tah: null, stranka: popisStranky(zakladniKontext()), cas: Date.now()};
  if (vyber) S.konv.vyber = vyber;
  S.zpravy = zpravyZeServeru(d).map((z) => z.stav === "probiha" ? {...z, stav: "preruseno"} : z);
  zavriNahled();
  if (S.blok && S.blok.kod === "limit_konverzace") zrusBlok();      // limit patřil předchozí konverzaci
  ulozHned();
  prepniHistorii(false);
  vykresliVse();
  oznam("Konverzace je načtená.");
  S.el.pole.focus();
}

// Smazání konverzace ze seznamu historie (POST /smazat, s potvrzením); aktuální konverzace se i vyčistí z panelu
async function smazatKonverzaci(id) {
  if (S.bezi || typeof id !== "string" || !RE_ID.test(id)) return;
  if (!window.confirm("Smazat tuto konverzaci? Smaže se hned i na serveru.")) return;
  let r = null;
  try {
    r = await fetch(`${API}/smazat`, {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({konverzace_id: id}), cache: "no-store"});
  } catch { /* níž */ }
  if (!r || (r.status !== 204 && r.status !== 404)) {
    let kod = "chyba";
    try { kod = (await r.json()).kod || kod; } catch { /* nic */ }
    return hlaskaVPohledu(r ? kod : "spojeni");
  }
  if (id === S.konv.id) vycisti();
  if (S.historie) zapamatujHistorii(bezPolozky(S.historie, id));
  if (!S.el.historie.hidden) {
    vykresliHistorii();
    (S.el.historie.querySelector(".cz-chat-hist-polozka") || S.el.historieTl).focus();
  } else obnovNedavne();
  oznam("Konverzace je smazaná.");
}

// ---------------------------------------------------------------- otevření a zavření

function ulozOtevreni(otevreno) {
  // už samotný přístup k window.localStorage může v zakázaném úložišti vyhodit výjimku
  try { zapis(localStorage, K_PANEL, {otevreno}); } catch { /* panel funguje, jen si nepamatuje otevření */ }
}

function bublinaRozbalena(ano) {
  S.bublina?.setAttribute("aria-expanded", String(ano));
}

// Tečka rozpracované konverzace z w.js (jen mobil, spec 3.3): s otevřeným panelem (a po Novém chatu nebo
// smazání aktuální konverzace) už neplatí, bublina dostane zpět výchozí popisek
function odeberTecku() {
  const t = S.bublina?.querySelector(".cz-chat-tecka");
  if (!t) return;
  t.remove();
  S.bublina.setAttribute("aria-label", BUBLINA);
}

// zUzivatele: panel otevřel čtenář (bublina, ikonka). Jen pak jde fokus do pole, zapamatuje se prvek, na který
// se fokus po zavření vrátí, odejde chat_open, načte se Turnstile a do localStorage se zapíše „otevřeno“.
// Automatické otevření (obnova tahu, stav z localStorage) fokus nebere a stav otevření nepřepisuje: čtenářovo
// zavření ani mobil (tam po přechodu zůstává zavřeno) nesmí přebít (spec 3.2, 3.3).
export function otevri({zUzivatele = false} = {}) {
  const el = S.el;
  const aktivni = document.activeElement;
  if (zUzivatele && aktivni && aktivni !== document.body && !el.panel.contains(aktivni)) S.vratFokus = aktivni;
  if (zUzivatele) akceCtenare();
  if (!el.panel.hidden) {
    if (zUzivatele) el.pole.focus();
    return;
  }
  if (!zUzivatele) S.vratFokus = null;
  el.podklad.hidden = false;
  el.panel.hidden = false;
  S.bublina.style.display = "none";     // inline styl bubliny z w.js přebije atribut hidden
  bublinaRozbalena(true);
  odeberTecku();
  S.rezim = null;                       // rozmer() znovu nastaví roli a přizpůsobí tabulky
  rozmer();
  prizpusobTabulky(el.zpravy);      // ve skrytém panelu se šířky změřit nedaly
  zkontrolujStranku();
  obnovCip();
  obnovStav();
  el.zpravy.scrollTop = el.zpravy.scrollHeight;     // skrytý panel měl nulovou výšku, posun se dožene teď
  if (zUzivatele) {
    el.pole.focus();
    udalost("chat_open", {stranka: zakladniKontext().typ});
  }
}

// Klik na ikonku AI u položky: nastaví kontext, nabídne otázky a otevře panel. Nic neodesílá.
export function vyber(cil) {
  // položka (PN, hlasování) jen na stránce tisku; jinde platí celá stránka
  const v = cil && (cil.druh === "pn" || cil.druh === "hlasovani") && zakladniKontext().typ === "tisk"
    ? {druh: cil.druh, id: cil.id} : "stranka";
  S.nabidkaCil = cil || null;
  prepniHistorii(false);                // nabídka otázek k položce patří do plochy zpráv
  // nejdřív odkrýt panel: aria-live oblast ve skrytém panelu by změnu kontextu čtečce neohlásila
  otevri({zUzivatele: true});
  nastavVolbu(v, {fokus: false});
  udalost("chat_ikona", {druh: cil ? cil.druh : "?"});
}

export function zavri() {
  const el = S.el;
  if (el.panel.hidden) return;
  prepniVolby(false);
  prepniHistorii(false);
  zavriNahled();
  el.panel.hidden = true;
  el.podklad.hidden = true;
  odemkniPosun();
  document.documentElement.classList.remove("cz-chat-dok");
  zrusRezervaci();
  S.bublina.style.display = "flex";
  bublinaRozbalena(false);
  S.poloha?.();
  ulozOtevreni(false);
  ulozHned();
  // fokus zpět na prvek, který panel otevřel, když ještě je ve stránce; jinak na bublinu
  const zpet = S.vratFokus && S.vratFokus.isConnected ? S.vratFokus : S.bublina;
  S.vratFokus = null;
  zpet.focus();
}

// Volá w.js při prvním otevření: zUzivatele = klik na bublinu nebo ikonku (cil = {druh, id} ikonky),
// jinak automatické otevření (rozběhnutá odpověď, panel otevřený podle localStorage). Další otevření jdou
// přes export otevri({zUzivatele: true}) nebo vyber(cil).
export function spust({bublina, stav, poloha, zUzivatele = false, cil = null, rezervace = false}) {
  if (S.el.panel) {
    otevri({zUzivatele});
    if (cil) vyber(cil);
    return;
  }
  S.bublina = bublina;
  S.poloha = poloha;
  S.stav = stav || null;
  if (stav && typeof stav.turnstile_sitekey === "string") S.sitekey = stav.turnstile_sitekey;
  S.rezervace = Boolean(rezervace);     // místo pro panel rezervoval w.js; zruší ho rozmer() mimo dok nebo zavri()
  bublina.removeAttribute("aria-busy");
  bublina.removeAttribute("aria-haspopup");     // panel už není vždy dialog (spec 3.4)
  bublina.setAttribute("aria-controls", "cz-chat-panel");
  bublinaRozbalena(false);
  const tah = nactiUlozene();
  // výběr položky platí jen na stránce, kde vznikl; na tisku jinak počáteční kotva #pn-N (spec 4.1, 4.2)
  const p = pocatecniVolba(zakladniKontext(), S.konv.vyber, location.hash);
  S.volba = p.volba;
  if (p.vyber) S.konv.vyber = p.vyber;
  else delete S.konv.vyber;
  postav();
  obnovCitac();
  // rozběhnutý tah z předchozí stránky: připojí se od posledního přijatého offsetu (spec 7.3)
  if (tah) zacniTah(S.zpravy[S.zpravy.length - 1], null, tah.id, tah.od);
  vykresliVse();         // nastaví i S.bezi.el na prvek rozepsané odpovědi
  otevri({zUzivatele});
  if (cil) vyber(cil);
  if (tah) {
    S.el.stav.textContent = "Připojuji se k rozepsané odpovědi…";
    sleduj(S.bezi);
  }
}
