// Ikonky „AI“ u tisku, PN, hlasování a zákona (spec 4.3, 3.4 a 8, issue #163). Widget je vloží ze stávajících
// značek šablon (h1, li.pn-item, li.vote), šablony se nemění. Cíl nese atribut data-cz-chat-cil, který se při
// kliknutí přísně rozebere: jen známý druh a čísla, žádný text z DOM. innerHTML jen pro konstantní SVG.

import { cislo, kontext, polozkyStranky } from "./kontext.mjs";

const ATRIBUT = "data-cz-chat-cil";
const SVG_JISKRA = '<svg aria-hidden="true" focusable="false" width="14" height="14" viewBox="0 0 24 24" fill="currentColor">'
  + '<path d="M12 2l2.2 6.6L21 11l-6.8 2.4L12 20l-2.2-6.6L3 11l6.8-2.4z"/><path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z"/></svg>';

// "pn:2330" → {druh, id}; zákon jako "C/RRRR" (bez úvodních nul, jako zCesty v kontext.mjs); jinak null
export function cilZAtributu(a) {
  if (typeof a !== "string") return null;
  let m = /^(tisk|pn|hlasovani):([0-9]+)$/.exec(a);
  if (m) {
    const id = cislo(m[2]);
    return id ? {druh: m[1], id} : null;
  }
  m = /^zakon:([1-9][0-9]{0,3})\/([0-9]{4})$/.exec(a);
  return m ? {druh: "zakon", id: `${m[1]}/${m[2]}`} : null;
}

export function atributCile(c) {
  return `${c.druh}:${c.id}`;
}

export function popisCile(c) {
  switch (c.druh) {
    case "pn": return `Zeptat se AI na pozměňovací návrh ${c.id}`;
    case "hlasovani": return "Zeptat se AI na toto hlasování";
    case "tisk": return `Zeptat se AI na tisk ${c.id}`;
    case "zakon": return `Zeptat se AI na zákon ${c.id}`;
    default: return "Zeptat se AI";
  }
}

// Kam na stránce přijdou ikonky: [{druh, id, kam, kde: "za" | "do"}]; k je výsledek kontext(document, window)
export function cile(document, k) {
  const out = [];
  if (!k || (k.typ !== "tisk" && k.typ !== "zakon")) return out;
  const h1 = document.querySelector("main h1, h1");
  if (k.typ === "zakon") {
    if (h1 && k.z) out.push({druh: "zakon", id: k.z, kam: h1, kde: "za"});
    return out;
  }
  if (h1 && k.ct) out.push({druh: "tisk", id: k.ct, kam: h1, kde: "za"});
  for (const {druh, id, el} of polozkyStranky(document)) {
    const kam = druh === "pn" ? el.querySelector(":scope > span") : el.querySelector(".vote-head");
    if (kam) out.push({druh, id, kam, kde: "do"});
  }
  return out;
}

function nactiCss(document) {
  if (document.querySelector("link[data-cz-chat-ikony]")) return;
  const l = document.createElement("link");
  l.rel = "stylesheet";
  l.href = new URL("ikony.css", import.meta.url).href;
  l.setAttribute("data-cz-chat-ikony", "");
  document.head.append(l);
}

function tlacitko(document, c) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "cz-chat-ikona";
  b.setAttribute(ATRIBUT, atributCile(c));
  b.setAttribute("aria-label", popisCile(c));
  b.title = "Zeptat se AI";
  b.innerHTML = SVG_JISKRA; // konstantní řetězec, nic z dat
  const t = document.createElement("span");
  t.textContent = "AI";
  b.append(t);
  return b;
}

// Vloží ikonky jednou za stránku; naKlik(cil, tlacitko) volá jeden delegovaný posluchač na document
export function oznac(document, window, naKlik) {
  const koren = document.documentElement;
  if (koren.dataset.czChatIkony) return;
  koren.dataset.czChatIkony = "1";
  const seznam = cile(document, kontext(document, window));
  if (!seznam.length) return;
  nactiCss(document);
  for (const c of seznam) {
    const b = tlacitko(document, c);
    if (c.kde === "za") c.kam.after(b);
    else c.kam.append(" ", b);
  }
  document.addEventListener("click", (ev) => {
    const b = ev.target && typeof ev.target.closest === "function" ? ev.target.closest(`[${ATRIBUT}]`) : null;
    const cil = b && cilZAtributu(b.getAttribute(ATRIBUT));
    if (!cil) return;
    ev.preventDefault();
    naKlik(cil, b);
  });
}
