import test from "node:test";
import assert from "node:assert/strict";
import { otazkyProStranku, otazkyProCil } from "../../hlidac_rag/chat/static/otazky.mjs";

test("otázky pro stránku", () => {
  assert.equal(otazkyProStranku("tisk").length, 3);
  assert.deepEqual(otazkyProStranku("neznamy"), otazkyProStranku("prehled"));
});

test("otázky k PN nesou číslo PN", () => {
  const o = otazkyProCil({druh: "pn", id: 2330});
  assert.deepEqual(o, ["Co by změnil PN 2330?", "Kdo PN 2330 předložil a jak ho zdůvodnil?", "Prošel PN 2330?"]);
});

test("otázky k hlasování, tisku a zákonu", () => {
  assert.deepEqual(otazkyProCil({druh: "hlasovani", id: 88876}), ["O čem se v tomto hlasování rozhodovalo?",
    "Jak hlasovaly jednotlivé kluby?", "Kteří poslanci hlasovali jinak než jejich klub?"]);
  assert.deepEqual(otazkyProCil({druh: "tisk", id: 311}), otazkyProStranku("tisk"));
  assert.deepEqual(otazkyProCil({druh: "zakon", id: "159/2006"}), otazkyProStranku("zakon"));
  assert.deepEqual(otazkyProCil(null), []);
});

test("žádná otázka není delší než 500 znaků a všechny jsou řetězce", () => {
  const typy = ["tisk", "zakon", "pripravovane", "prehled", "seznam_tisku", "zakony", "hledani", "upozorneni",
    "staticka", "jina", "neznamy", undefined];
  const cile = [{druh: "pn", id: 2330}, {druh: "pn", id: 999999999}, {druh: "hlasovani", id: 88876},
    {druh: "tisk", id: 311}, {druh: "zakon", id: "159/2006"}];
  const vystupy = [...typy.map((t) => otazkyProStranku(t)), ...cile.map((c) => otazkyProCil(c))];
  for (const o of vystupy) {
    assert.ok(Array.isArray(o) && o.length > 0);
    for (const q of o) {
      assert.equal(typeof q, "string");
      assert.ok(q.length > 0 && q.length <= 500, q);
    }
  }
  // neznámý druh cíle nedá žádné otázky
  assert.deepEqual(otazkyProCil({druh: "neco", id: 1}), []);
});
