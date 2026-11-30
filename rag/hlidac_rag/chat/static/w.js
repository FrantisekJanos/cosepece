// Zavaděč chatu cosepece.cz (spec 3.2, 4, 7): klasický skript, ne modul. Vykreslí bublinu, načte ikonky AI u položek
// a panel (chat.mjs a chat.css) až po kliknutí nebo když má zůstat otevřený z minulé stránky. Značku hashe v adresách
// MODUL a IKONY nahradí služba otiskem statických souborů (app.ZNACKA_HASHE, všechny výskyty).
(function () {
  "use strict";
  var API = "/chat-api";
  var MODUL = API + "/s/__CHAT_HASH__/chat.mjs";
  var IKONY = API + "/s/__CHAT_HASH__/ikony.mjs";
  // Cesty bez bubliny; stejný výčet má kontext.mjs (hlídá test F38)
  var BEZ_BUBLINY = ["/revize", "/mcp"];
  var MEZERA = 16;
  // Prahy a šířka panelu: stejné hodnoty má rozvrzeni.mjs a chat.css (--cz-chat-sirka), shodu hlídá rozvrzeni.test.mjs
  var UZKE = 640;
  var SIROKE = 1280;
  var SIRKA_PANELU = 420;

  if (window.__czChat) return;
  window.__czChat = true;

  function cesta() {
    var p = location.pathname;
    return p.length > 1 ? p.replace(/\/+$/, "") || "/" : p;
  }
  if (BEZ_BUBLINY.indexOf(cesta()) >= 0) return;
  // zrušený klíč starší verze (spec 7)
  try { localStorage.removeItem("cz-chat-posledni"); } catch (e) {}

  function cti(klic) {
    try { return JSON.parse(sessionStorage.getItem(klic) || "null"); } catch (e) { return null; }
  }

  function ctiL(klic) {
    try { return JSON.parse(localStorage.getItem(klic) || "null"); } catch (e) { return null; }
  }

  // stav „otevřeno“ platí napříč stránkami i kartami (spec 3.2); zapisuje ho chat.mjs
  function panelOtevren() {
    var p = ctiL("cz-chat-panel");
    return !!p && typeof p === "object" && p.otevreno === true;
  }

  // Rezervace místa pro ukotvený panel hned při spuštění, před /stav, aby obsah po otevření neposkočil (spec 3.2).
  // Styl přes CSSOM, ne vložený do HTML (CSP, spec 8). Po postavení panelu ji převezme chat.mjs (spust: rezervace),
  // drží ji v režimu dok a zruší ji mimo dok nebo při zavření panelu.
  var rezervovano = false;
  if (panelOtevren() && innerWidth >= SIROKE) {
    document.documentElement.style.paddingRight = SIRKA_PANELU + "px";
    rezervovano = true;
  }

  function zrusRezervaci() {
    if (!rezervovano) return;
    rezervovano = false;
    document.documentElement.style.paddingRight = "";
  }

  // ?chat=<kód> odemkne skrytý režim (cookie chat_beta); parametr z adresy hned zmizí
  function beta() {
    var q = new URLSearchParams(location.search);
    var kod = q.get("chat");
    if (kod === null) return Promise.resolve();
    q.delete("chat");
    var zbytek = q.toString();
    history.replaceState(history.state, "", location.pathname + (zbytek ? "?" + zbytek : "") + location.hash);
    return fetch(API + "/beta", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({kod: kod})}).catch(function () {});
  }

  var bublina, modul;

  function poloha() {
    if (!bublina) return;
    var lista = document.querySelector("#cookie-bar:not([hidden])");
    var dole = MEZERA;
    if (lista) dole = Math.max(MEZERA, innerHeight - lista.getBoundingClientRect().top + 12);
    bublina.style.bottom = dole + "px";
  }

  // volby = {zUzivatele, cil, zdroj}: zUzivatele = otevřel čtenář (fokus do pole, chat_open), cil = {druh, id}
  // z ikonky AI, zdroj = odkud otevření přišlo ("bublina", "ikonka", "auto"; spust ho zatím nečte)
  function otevri(stav, volby) {
    volby = volby || {};
    if (!modul) {
      bublina.setAttribute("aria-busy", "true");
      modul = import(MODUL).then(function (m) {
        m.spust({bublina: bublina, stav: stav, poloha: poloha, zUzivatele: !!volby.zUzivatele,
          cil: volby.cil || null, zdroj: volby.zdroj, rezervace: rezervovano});
        return m;
      });
      modul.catch(function () { modul = null; bublina.removeAttribute("aria-busy"); zrusRezervaci(); });
    } else {
      // vyber() předpokládá postavený panel, proto až po spust
      modul.then(function (m) {
        if (volby.cil) m.vyber(volby.cil);
        else m.otevri({zUzivatele: true});
      });
    }
  }

  // tečka na bublině (jen mobil): v kartě je rozpracovaná konverzace, panel se ale sám neotevřel (spec 3.3).
  // Odebere ji chat.mjs po otevření panelu (třída cz-chat-tecka).
  function tecka() {
    var t = document.createElement("span");
    t.className = "cz-chat-tecka";
    t.setAttribute("aria-hidden", "true");
    t.style.cssText = "position:absolute;top:6px;right:6px;width:8px;height:8px;border-radius:50%;" +
      "background:#F59E0B;pointer-events:none";
    bublina.appendChild(t);
    bublina.setAttribute("aria-label", "Zeptat se AI asistenta, máte rozpracovanou konverzaci");
  }

  function vykresli(stav) {
    bublina = document.createElement("button");
    bublina.type = "button";
    bublina.className = "cz-chat-bublina";
    bublina.setAttribute("aria-label", "Zeptat se AI asistenta");
    bublina.setAttribute("aria-expanded", "false");
    bublina.setAttribute("aria-controls", "cz-chat-panel");
    bublina.title = "Zeptat se AI asistenta";
    bublina.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483000;width:56px;height:56px;" +
      "border-radius:50%;border:0;padding:0;cursor:pointer;background:#1D4ED8;color:#fff;" +
      "box-shadow:0 6px 20px rgba(21,23,28,.25);display:flex;align-items:center;justify-content:center";
    // statická ikona, žádná data ze serveru
    bublina.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/></svg>';
    bublina.addEventListener("click", function () { otevri(stav, {zUzivatele: true, zdroj: "bublina"}); });
    document.body.appendChild(bublina);
    poloha();
    // tlačítka cookie lišty ji schovají nebo znovu ukážou: poloha se přepočítá po kliknutí
    document.addEventListener("click", function (e) {
      var t = e.target;
      if (t && t.closest && (t.closest("#cookie-bar button") || t.closest("[data-cookie-settings]"))) {
        setTimeout(poloha, 0);
      }
    });
    addEventListener("resize", poloha);
    // tisk: bez bubliny i na stránce, kde se ještě nenačetl chat.css (jeho @media print ji skrývá taky)
    addEventListener("beforeprint", function () { bublina.style.visibility = "hidden"; });
    addEventListener("afterprint", function () { bublina.style.visibility = ""; });
    // Samo se otevře: rozběhnutá odpověď z předchozí stránky (všude, spec 7.3), nebo panel otevřený podle
    // localStorage, ale ne na mobilu: tam po přechodu na další stránku zůstává zavřený (spec 3.3).
    // Bez fokusu a bez chat_open (spec 3.2).
    var konv = cti("cz-chat-konv");
    if ((konv && konv.tah) || (panelOtevren() && innerWidth >= UZKE)) {
      otevri(stav, {zUzivatele: false, zdroj: "auto"});
    } else {
      zrusRezervaci();
      if (konv && typeof konv.id === "string" && innerWidth < UZKE) tecka();
    }
  }

  // ikonky AI u položek stránky; modul sám pozná, že tu žádné cíle nejsou (spec 4.3)
  function ikonky(stav) {
    import(IKONY).then(function (m) {
      m.oznac(document, window, function (cil) { otevri(stav, {zUzivatele: true, cil: cil, zdroj: "ikonka"}); });
    }).catch(function () {});
  }

  function start() {
    beta().then(function () {
      return fetch(API + "/stav", {credentials: "same-origin"});
    }).then(function (r) {
      if (!r.ok) return null;          // skrytý režim bez cookie (404) nebo výpadek: bez bubliny
      return r.json();
    }).then(function (stav) {
      if (stav && stav.kod !== "vypnuto") {
        vykresli(stav);
        ikonky(stav);
      } else {
        zrusRezervaci();               // chat se nespustí: místo pro panel zpět obsahu
      }
    }).catch(function () { zrusRezervaci(); });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
