import test from "node:test";
import assert from "node:assert/strict";
import { cilZAtributu, atributCile, popisCile, cile } from "../../hlidac_rag/chat/static/ikony.mjs";
import { kontext } from "../../hlidac_rag/chat/static/kontext.mjs";

// minimální DOM: prvek odpoví na querySelector podle mapy selektor → prvek
function prvek(jmeno, mapa = {}) {
  return {jmeno, ...mapa.vlastnosti, querySelector: (s) => mapa[s] ?? null};
}
function pnLi(id, span) { return prvek("li.pn-item", {vlastnosti: {id}, ":scope > span": span}); }
function voteLi(href, head) {
  const a = href ? {getAttribute: () => href} : null;
  return prvek("li.vote", {'a[href*="hlasy.sqw?g="]': a, ".vote-head": head});
}
function dok({h1 = null, pn = [], vote = []} = {}) {
  return {
    querySelectorAll: (s) => (s.startsWith("li.pn-item") ? pn : s === "li.vote" ? vote : []),
    querySelector: (s) => (s === "main h1, h1" ? h1 : null),
  };
}
const okno = (pathname) => ({location: {pathname, hash: ""}, innerWidth: 1200, innerHeight: 800});
const cileNa = (d, cesta) => cile(d, kontext(d, okno(cesta)));

test("cíl z atributu: jen známý druh a číslo", () => {
  assert.deepEqual(cilZAtributu("pn:2330"), {druh: "pn", id: 2330});
  assert.deepEqual(cilZAtributu("hlasovani:88876"), {druh: "hlasovani", id: 88876});
  assert.deepEqual(cilZAtributu("tisk:311"), {druh: "tisk", id: 311});
  assert.deepEqual(cilZAtributu("zakon:159/2006"), {druh: "zakon", id: "159/2006"});
  for (const a of [null, "", "pn:", "pn:abc", "pn:0", "pn:99999999999", "osoba:5", "pn:5;x", "zakon:159", "tisk:1 ",
       "zakon:0159/2006", "zakon:159/20061"])
    assert.equal(cilZAtributu(a), null);
});

test("atribut a popis cíle", () => {
  assert.equal(atributCile({druh: "pn", id: 2330}), "pn:2330");
  assert.equal(popisCile({druh: "pn", id: 2330}), "Zeptat se AI na pozměňovací návrh 2330");
  assert.equal(popisCile({druh: "hlasovani", id: 1}), "Zeptat se AI na toto hlasování");
  assert.equal(popisCile({druh: "tisk", id: 311}), "Zeptat se AI na tisk 311");
  assert.equal(popisCile({druh: "zakon", id: "159/2006"}), "Zeptat se AI na zákon 159/2006");
});

test("cíle na stránce tisku: nadpis, PN, hlasování", () => {
  const h1 = prvek("h1"), span = prvek("span"), head = prvek(".vote-head");
  const d = dok({h1, pn: [pnLi("pn-12", span), pnLi("pn-x", prvek("span"))],
    vote: [voteLi("https://www.psp.cz/sqw/hlasy.sqw?g=777", head)]});
  assert.deepEqual(cileNa(d, "/tisk/311"), [
    {druh: "tisk", id: 311, kam: h1, kde: "za"},
    {druh: "pn", id: 12, kam: span, kde: "do"},
    {druh: "hlasovani", id: 777, kam: head, kde: "do"},
  ]);
});

test("cíle na stránce zákona jen nadpis; jinde nic", () => {
  const h1 = prvek("h1");
  const d = dok({h1, pn: [pnLi("pn-1", prvek("span"))], vote: [voteLi("hlasy.sqw?g=5", prvek(".vote-head"))]});
  assert.deepEqual(cileNa(d, "/zakon/159/2006"), [{druh: "zakon", id: "159/2006", kam: h1, kde: "za"}]);
  for (const cesta of ["/tisky", "/", "/zakony"]) assert.deepEqual(cileNa(d, cesta), [], cesta);
});

test("položka bez místa pro ikonku se přeskočí", () => {
  const span = prvek("span");
  const d = dok({pn: [pnLi("pn-3", null), pnLi("pn-4", span)], vote: [voteLi("hlasy.sqw?g=9", null)]});
  assert.deepEqual(cileNa(d, "/tisk/5"), [{druh: "pn", id: 4, kam: span, kde: "do"}]);
  assert.deepEqual(cileNa(dok(), "/zakon/159/2006"), []);
});
