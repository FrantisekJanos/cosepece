import test from "node:test";
import assert from "node:assert/strict";
import { popisStranky, popisKontextu, pocatecniVolba, volbaOdpovidaCili, moznostiVolby, hodnotaVolby,
  volbaZHodnoty } from "../../hlidac_rag/chat/static/volba.mjs";

test("popisStranky a popisKontextu", () => {
  assert.equal(popisStranky({typ: "tisk", ct: 311}), "tisk 311");
  assert.equal(popisStranky({typ: "zakon", z: "159/2006"}), "zákon 159/2006");
  assert.equal(popisStranky({typ: "prehled"}), "přehled");
  assert.equal(popisStranky({typ: "nesmysl"}), "jiná stránka");
  assert.equal(popisKontextu({typ: "tisk", ct: 311, pn: 2330}), "PN 2330 · tisk 311");
  assert.equal(popisKontextu({typ: "tisk", ct: 311, hlasovani: 84123}), "hlasování 84123 · tisk 311");
  assert.equal(popisKontextu({typ: "tisk", ct: 311}), "tisk 311");
  assert.equal(popisKontextu({typ: "jina"}), "obecný dotaz");
  // popisek u zprávy uživatele smí mít nejvýš 60 znaků (proud.mjs)
  assert.ok(popisKontextu({typ: "tisk", ct: 2 ** 31 - 1, hlasovani: 2 ** 31 - 1}).length <= 60);
});

test("pocatecniVolba: uložený výběr platí jen na své stránce", () => {
  const k = {typ: "tisk", ct: 311};
  assert.deepEqual(pocatecniVolba(k, {stranka: "tisk 311", druh: "pn", id: 2330}, ""),
    {volba: {druh: "pn", id: 2330}, vyber: {stranka: "tisk 311", druh: "pn", id: 2330}});
  // výběr z jiné stránky se zahodí, kotva má pak přednost
  assert.deepEqual(pocatecniVolba(k, {stranka: "tisk 300", druh: "pn", id: 1}, "#pn-5"),
    {volba: {druh: "pn", id: 5}, vyber: null});
  assert.deepEqual(pocatecniVolba(k, {stranka: "tisk 300", druh: "pn", id: 1}, ""), {volba: "stranka", vyber: null});
  // uložený výběr má přednost před kotvou
  assert.deepEqual(pocatecniVolba(k, {stranka: "tisk 311", druh: "hlasovani", id: 9}, "#pn-5").volba,
    {druh: "hlasovani", id: 9});
});

test("pocatecniVolba: kotva jen na tisku, neplatné hodnoty nic nevyberou", () => {
  assert.deepEqual(pocatecniVolba({typ: "zakon", z: "1/2000"}, null, "#pn-5"), {volba: "stranka", vyber: null});
  assert.deepEqual(pocatecniVolba({typ: "tisk", ct: 1}, null, "#pn-abc"), {volba: "stranka", vyber: null});
  assert.deepEqual(pocatecniVolba({typ: "tisk", ct: 1}, {stranka: "tisk 1", druh: "x", id: 1}, ""),
    {volba: "stranka", vyber: null});
  assert.deepEqual(pocatecniVolba({typ: "tisk", ct: 1}, {stranka: "tisk 1", druh: "pn", id: "5"}, ""),
    {volba: "stranka", vyber: null});
  // výběr položky na stránce, která není tisk, se nepoužije
  assert.deepEqual(pocatecniVolba({typ: "zakon", z: "1/2000"}, {stranka: "zákon 1/2000", druh: "pn", id: 5}, ""),
    {volba: "stranka", vyber: null});
  assert.deepEqual(pocatecniVolba({typ: "tisk", ct: 1}, "nesmysl", ""), {volba: "stranka", vyber: null});
});

test("volbaOdpovidaCili", () => {
  assert.equal(volbaOdpovidaCili({druh: "pn", id: 5}, {druh: "pn", id: 5}), true);
  assert.equal(volbaOdpovidaCili({druh: "pn", id: 6}, {druh: "pn", id: 5}), false);
  assert.equal(volbaOdpovidaCili({druh: "hlasovani", id: 5}, {druh: "pn", id: 5}), false);
  assert.equal(volbaOdpovidaCili("stranka", {druh: "tisk", id: 311}), true);
  assert.equal(volbaOdpovidaCili("stranka", {druh: "zakon", id: "1/2000"}), true);
  assert.equal(volbaOdpovidaCili("obecny", {druh: "tisk", id: 311}), false);
  assert.equal(volbaOdpovidaCili("stranka", {druh: "pn", id: 5}), false);
  assert.equal(volbaOdpovidaCili("stranka", null), false);
});

test("moznostiVolby: nabídka rozvíracího seznamu „Ptáte se k“", () => {
  const k = {typ: "tisk", ct: 311};
  assert.deepEqual(moznostiVolby(k, "stranka"), [
    {hodnota: "stranka", text: "celá stránka (tisk 311)"},
    {hodnota: "obecny", text: "obecný dotaz"},
  ]);
  // vybraná položka je v seznamu jako první, ať ji select umí ukázat
  assert.deepEqual(moznostiVolby(k, {druh: "pn", id: 2330})[0], {hodnota: "pn:2330", text: "PN 2330 · tisk 311"});
  assert.deepEqual(moznostiVolby(k, {druh: "hlasovani", id: 9})[0], {hodnota: "hlasovani:9", text: "hlasování 9 · tisk 311"});
  assert.equal(moznostiVolby(k, {druh: "pn", id: 2330}).length, 3);
  // jiná stránka: jen obecný dotaz
  assert.deepEqual(moznostiVolby({typ: "jina"}, "stranka"), [{hodnota: "stranka", text: "obecný dotaz"}]);
  assert.deepEqual(moznostiVolby({typ: "zakon", z: "1/2000"}, "obecny").map((m) => m.hodnota), ["stranka", "obecny"]);
});

test("hodnotaVolby a volbaZHodnoty jsou navzájem inverzní", () => {
  for (const v of ["stranka", "obecny", {druh: "pn", id: 2330}, {druh: "hlasovani", id: 9}]) {
    assert.deepEqual(volbaZHodnoty(hodnotaVolby(v)), v);
  }
  assert.equal(volbaZHodnoty("pn:abc"), null);
  assert.equal(volbaZHodnoty("x:1"), null);
  assert.equal(volbaZHodnoty(""), null);
  assert.equal(volbaZHodnoty("pn:-1"), null);
});
