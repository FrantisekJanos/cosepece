import test from "node:test";
import assert from "node:assert/strict";
import { polozkyHistorie, kdy, bezPolozky, nedavne } from "../../hlidac_rag/chat/static/historie.mjs";

const ID = "0123456789abcdef0123456789abcdef";
const TED = new Date(2026, 10, 29, 12, 0).getTime();
const iso = (...a) => new Date(...a).toISOString();

test("položky historie: jen platné záznamy, nejnovější první, nejvýš 30", () => {
  const d = {konverzace: [
    {id: ID, nazev: "Co má přinést tisk 311?", cas: iso(2026, 10, 29, 7, 2)},
    {id: "x", nazev: "špatné id", cas: iso(2026, 10, 29, 8, 0)},
    {id: ID.replace("0", "f"), nazev: 5, cas: iso(2026, 10, 29, 8, 0)},
    {id: ID.replace("1", "e"), nazev: "bez času", cas: "nesmysl"},
    {id: ID.replace("2", "d"), nazev: "novější", cas: iso(2026, 10, 29, 9, 0)},
  ]};
  const p = polozkyHistorie(d, TED);
  assert.deepEqual(p.map((x) => x.nazev), ["novější", "Co má přinést tisk 311?"]);
  assert.equal(p[1].kdy, "dnes 7:02");
  assert.equal(polozkyHistorie({konverzace: Array.from({length: 40}, (_, i) =>
    ({id: i.toString(16).padStart(32, "0"), nazev: "a", cas: iso(2026, 10, 1, 0, i)}))}, TED).length, 30);
});

test("položky historie: cizí vstup nikdy nevyhodí a název zůstane prostý text", () => {
  for (const d of [null, 5, [], {}, {konverzace: "x"}, {konverzace: [null, 1, "a"]}]) assert.deepEqual(polozkyHistorie(d, TED), []);
  const zly = '<img src=x onerror=alert(1)>' + "x".repeat(200);
  const p = polozkyHistorie({konverzace: [{id: ID, nazev: zly, cas: iso(2026, 10, 29, 7, 2)}]}, TED);
  assert.equal(p[0].nazev.length, 80);
  assert.ok(p[0].nazev.startsWith("<img"));        // žádné escapování: vykresluje se přes textContent
  assert.equal(polozkyHistorie({konverzace: [{id: ID, nazev: "   ", cas: iso(2026, 10, 29, 7, 2)}]}, TED)[0].nazev, "Konverzace");
});

test("položky historie: tvar položky, ořez jako server, stabilní pořadí, časová zóna", () => {
  const cas = iso(2026, 10, 29, 7, 2);
  const [p] = polozkyHistorie({konverzace: [{id: ID, nazev: "  a \n\t b  ", cas}]}, TED);
  assert.deepEqual(p, {id: ID, nazev: "a b", cas: Date.parse(cas), kdy: "dnes 7:02"});
  const ores = (n) => polozkyHistorie({konverzace: [{id: ID, nazev: "y".repeat(n), cas}]}, TED)[0].nazev;
  assert.equal(ores(80), "y".repeat(80));
  assert.equal(ores(81), "y".repeat(79) + "…");
  // ořez po znacích (code points) jako Python na serveru, emoji se nerozpůlí
  const emoji = polozkyHistorie({konverzace: [{id: ID, nazev: "😀".repeat(100), cas}]}, TED)[0].nazev;
  assert.equal(emoji, "😀".repeat(79) + "…");
  // stejný čas: pořadí ze serveru zůstane
  const ids = ["a", "b", "c"].map((c) => c.repeat(32));
  const stejne = polozkyHistorie({konverzace: ids.map((id) => ({id, nazev: id[0], cas}))}, TED);
  assert.deepEqual(stejne.map((x) => x.id), ids);
  // čas ze serveru (Python isoformat s mikrosekundami a +00:00); bez zóny nebo jiný typ se zahodí
  const ok = polozkyHistorie({konverzace: [{id: ID, nazev: "a", cas: "2026-11-29T06:02:00.123456+00:00"}]}, TED);
  assert.equal(ok[0].cas, Date.UTC(2026, 10, 29, 6, 2, 0, 123));
  for (const spatny of ["2026-11-29T06:02:00", "2026-11-29", 1764396120000, null, {}]) {
    assert.deepEqual(polozkyHistorie({konverzace: [{id: ID, nazev: "a", cas: spatny}]}, TED), [], String(spatny));
  }
  // velká písmena v id neprojdou
  assert.deepEqual(polozkyHistorie({konverzace: [{id: ID.toUpperCase(), nazev: "a", cas}]}, TED), []);
});

test("kdy: dnes, včera, datum", () => {
  assert.equal(kdy(new Date(2026, 10, 29, 7, 2).getTime(), TED), "dnes 7:02");
  assert.equal(kdy(new Date(2026, 10, 28, 23, 59).getTime(), TED), "včera");
  assert.equal(kdy(new Date(2026, 10, 27, 10, 0).getTime(), TED), "27. 11.");
  assert.equal(kdy(new Date(2025, 11, 31, 10, 0).getTime(), TED), "31. 12. 2025");
  // včera přes hranici měsíce a roku
  assert.equal(kdy(new Date(2025, 11, 31, 8, 0).getTime(), new Date(2026, 0, 1, 9, 0).getTime()), "včera");
  assert.equal(kdy(NaN, TED), "");
});

test("bez položky: odebere konverzaci podle id, vstup nezmění", () => {
  const p = ["a", "b", "c"].map((c) => ({id: c.repeat(32), nazev: c}));
  const bez = bezPolozky(p, "b".repeat(32));
  assert.deepEqual(bez.map((x) => x.nazev), ["a", "c"]);
  assert.equal(p.length, 3);
  assert.deepEqual(bezPolozky(p, "x").map((x) => x.nazev), ["a", "b", "c"]);
  assert.deepEqual(bezPolozky(null, "a"), []);
});

test("nedávné: nejvýš 3, bez aktuální konverzace, v pořadí seznamu", () => {
  const p = ["a", "b", "c", "d", "e"].map((c) => ({id: c.repeat(32), nazev: c}));
  assert.deepEqual(nedavne(p).map((x) => x.nazev), ["a", "b", "c"]);
  assert.deepEqual(nedavne(p, "a".repeat(32)).map((x) => x.nazev), ["b", "c", "d"]);
  assert.deepEqual(nedavne(p.slice(0, 2), undefined).map((x) => x.nazev), ["a", "b"]);
  assert.deepEqual(nedavne(null), []);
});

test("načtení konverzace: 404 = nenalezeno, jiná chyba nebo neplatné tělo = chyba (položka zůstává)", async () => {
  const {vysledekKonverzace} = await import("../../hlidac_rag/chat/static/historie.mjs");
  const d = {zpravy: []};
  assert.deepEqual(vysledekKonverzace(200, d), {data: d});
  assert.deepEqual(vysledekKonverzace(404, null), {nenalezeno: true});
  assert.deepEqual(vysledekKonverzace(500, null), {chyba: true});
  assert.deepEqual(vysledekKonverzace(503, d), {chyba: true});
  assert.deepEqual(vysledekKonverzace(200, {zpravy: "x"}), {chyba: true});
  assert.deepEqual(vysledekKonverzace(200, null), {chyba: true});
  assert.deepEqual(vysledekKonverzace(0, undefined), {chyba: true});    // výpadek sítě (fetch vyhodil)
});

test("nedávné konverzace: znovu se načtou až po uplynutí cache, i po neúspěchu", async () => {
  const {historieZastarala} = await import("../../hlidac_rag/chat/static/historie.mjs");
  assert.equal(historieZastarala(false, 0, 1000, 30000), true);         // ještě nenačteno
  assert.equal(historieZastarala(true, 1000, 20000, 30000), false);     // čerstvé (i neúspěšné) načtení platí
  assert.equal(historieZastarala(true, 1000, 31001, 30000), true);
});
