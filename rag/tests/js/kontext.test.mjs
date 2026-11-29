import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { zCesty, zKotvy, maBublinu, kontext, vyberZKotvy, platnyVyber, polozkyStranky, BEZ_BUBLINY } from "../../hlidac_rag/chat/static/kontext.mjs";

test("cesty", () => {
  assert.deepEqual(zCesty("/tisk/221"), {typ: "tisk", ct: 221});
  assert.deepEqual(zCesty("/tisk/221/"), {typ: "tisk", ct: 221});
  assert.deepEqual(zCesty("/zakon/159/2006"), {typ: "zakon", z: "159/2006"});
  for (const [p, t] of [["/", "prehled"], ["/tisky", "seznam_tisku"], ["/zakony", "zakony"], ["/hledat", "hledani"],
       ["/upozorneni", "upozorneni"], ["/pripravovane", "pripravovane"], ["/metodika", "staticka"], ["/zmeny", "staticka"],
       ["/data-a-api", "staticka"], ["/neco/jineho", "jina"]]) assert.equal(zCesty(p).typ, t);
  assert.deepEqual(zCesty("/tisk.php", "https://cosepece.cz/tisk/300"), {typ: "tisk", ct: 300});
});

test("cesty: nesmysly a přetečení jdou do jina", () => {
  assert.equal(zCesty("/tisk/abc").typ, "jina");
  assert.equal(zCesty("/tisk/99999999999").typ, "jina");
  assert.equal(zCesty("/tisk/0").typ, "jina");
  assert.equal(zCesty("/zakon/159/20066").typ, "jina");
  assert.equal(zCesty("/tisk.php", "neplatna adresa").typ, "jina");
});

test("bublina není na revizích a mcp", () => {
  assert.equal(maBublinu("/revize"), false);
  assert.equal(maBublinu("/revize/"), false);
  assert.equal(maBublinu("/mcp"), false);
  assert.equal(maBublinu("/tisk/1"), true);
});

test("F38: w.js má stejný výčet cest bez bubliny jako kontext.mjs", () => {
  const w = readFileSync(fileURLToPath(new URL("../../hlidac_rag/chat/static/w.js", import.meta.url)), "utf8");
  const m = w.match(/BEZ_BUBLINY\s*=\s*\[([^\]]*)\]/);
  assert.ok(m, "w.js nemá pole BEZ_BUBLINY");
  assert.deepEqual([...m[1].matchAll(/["'](\/[^"']*)["']/g)].map((x) => x[1]).sort(), [...BEZ_BUBLINY].sort());
});

test("kotva", () => {
  assert.deepEqual(zKotvy("#pn-2329"), {pn: 2329});
  assert.deepEqual(zKotvy("#prep-ABC_1"), {pid: "ABC_1"});
  assert.deepEqual(zKotvy("#pn-x"), {});
  assert.deepEqual(zKotvy("#senat"), {});
  assert.deepEqual(zKotvy("#pn-99999999999"), {});
  assert.deepEqual(zKotvy("#prep-" + "a".repeat(41)), {});
});

// minimální DOM
function el(over) { return {id: over.id, querySelector: () => over.a ? {getAttribute: () => over.a} : null}; }
function dok({pn = [], vote = [], canonical = null} = {}) {
  return {
    querySelectorAll: (s) => (s.startsWith("li.pn-item") ? pn : s === "li.vote" ? vote : []),
    querySelector: (s) => (s.includes("canonical") && canonical ? {href: canonical} : null),
  };
}
const okno = (pathname, hash = "", w = 1200, h = 800) => ({location: {pathname, hash}, innerWidth: w, innerHeight: h});

test("regrese #163: PN přes celé okno se sám do kontextu nedostane", () => {
  const d = dok({pn: [el({id: "pn-2330", rect: {top: 0, bottom: 700}})]});
  assert.deepEqual(kontext(d, okno("/tisk/311", "", 390, 700)), {typ: "tisk", ct: 311, uzke: true});
});

test("kotva sama kontext nemění, jen dá počáteční výběr", () => {
  assert.deepEqual(kontext(dok(), okno("/tisk/221", "#pn-9")), {typ: "tisk", ct: 221, uzke: false});
  assert.deepEqual(vyberZKotvy("#pn-9"), {druh: "pn", id: 9});
  assert.equal(vyberZKotvy("#prep-AB"), null);
  assert.equal(vyberZKotvy("#pn-0"), null);
});

test("kontext s výběrem čtenáře", () => {
  assert.deepEqual(kontext(dok(), okno("/tisk/221"), {druh: "pn", id: 2329}), {typ: "tisk", ct: 221, pn: 2329, uzke: false});
  assert.deepEqual(kontext(dok(), okno("/tisk/221"), {druh: "hlasovani", id: 88876}),
    {typ: "tisk", ct: 221, hlasovani: 88876, uzke: false});
  // výběr mimo stránku tisku se ignoruje
  assert.deepEqual(kontext(dok(), okno("/zakony"), {druh: "pn", id: 1}), {typ: "zakony", uzke: false});
});

test("platnyVyber propustí jen známý druh a kladné celé číslo", () => {
  assert.deepEqual(platnyVyber({druh: "pn", id: 5, navic: "x"}), {druh: "pn", id: 5});
  for (const v of [null, "pn", {druh: "tisk", id: 1}, {druh: "pn", id: "5"}, {druh: "pn", id: -1}, {druh: "pn", id: 2 ** 31},
       {druh: "pn", id: 1.5}]) assert.equal(platnyVyber(v), null);
});

test("polozkyStranky čte PN a hlasování z DOM bez měření", () => {
  const a = el({id: "pn-12"}), b = el({id: "pn-x"}), c = el({a: "https://www.psp.cz/sqw/hlasy.sqw?g=777"}), x = el({a: null});
  assert.deepEqual(polozkyStranky(dok({pn: [a, b], vote: [c, x]})),
    [{druh: "pn", id: 12, el: a}, {druh: "hlasovani", id: 777, el: c}]);
});

test("kontext: bez položek jen tisk, zakon a pripravovane", () => {
  assert.deepEqual(kontext(dok(), okno("/tisk/221")), {typ: "tisk", ct: 221, uzke: false});
  assert.deepEqual(kontext(dok(), okno("/zakon/159/2006")), {typ: "zakon", z: "159/2006", uzke: false});
  assert.deepEqual(kontext(dok(), okno("/pripravovane", "#prep-AB_1")), {typ: "pripravovane", pid: "AB_1", uzke: false});
});

test("kontext: žádný volný text z URL ani DOM (jen čísla a povolený typ)", () => {
  const d = dok({pn: [el({id: "pn-3", rect: {top: 0, bottom: 700}})]});
  const w = okno("/hledat", "#pn-3");
  w.location.search = "?q=tajny+text";
  assert.deepEqual(kontext(d, w), {typ: "hledani", uzke: false});
  const k = kontext(dok({canonical: "https://cosepece.cz/tisk/5?q=nejaky%20text"}), okno("/tisk.php", "#prep-x y"));
  assert.deepEqual(k, {typ: "tisk", ct: 5, uzke: false});
  for (const v of Object.values(kontext(d, okno("/tisk/221")))) assert.ok(typeof v === "number" || typeof v === "boolean" || ["tisk"].includes(v));
});
