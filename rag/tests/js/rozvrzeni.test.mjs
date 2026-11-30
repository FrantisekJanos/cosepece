import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { rezim, pravidlaRezimu, UZKE, SIROKE, SIRKA_PANELU } from "../../hlidac_rag/chat/static/rozvrzeni.mjs";

test("režim panelu podle šířky okna", () => {
  assert.equal(rezim(390), "mobil");
  assert.equal(rezim(UZKE - 1), "mobil");
  assert.equal(rezim(UZKE), "prekryv");
  assert.equal(rezim(SIROKE - 1), "prekryv");
  assert.equal(rezim(SIROKE), "dok");
  assert.equal(rezim(1536), "dok");
  assert.equal(rezim(NaN), "mobil");
});

test("ukotvený panel nechá obsahu aspoň 860 px", () => { assert.ok(SIROKE - SIRKA_PANELU >= 860); });

test("pravidla režimu: role, past fokusu, zámek posunu a Esc (spec 3.4)", () => {
  assert.deepEqual(pravidlaRezimu("mobil"), {
    atributy: {role: "dialog", "aria-modal": "true", "aria-labelledby": "cz-chat-nadpis", "aria-label": null},
    pastFokusu: true, zamekPosunu: true, escZavre: true, dok: false,
  });
  const doplnkova = {role: "complementary", "aria-modal": null, "aria-labelledby": null, "aria-label": "Chat s umělou inteligencí"};
  assert.deepEqual(pravidlaRezimu("prekryv"),
    {atributy: doplnkova, pastFokusu: false, zamekPosunu: false, escZavre: true, dok: false});
  assert.deepEqual(pravidlaRezimu("dok"),
    {atributy: doplnkova, pastFokusu: false, zamekPosunu: false, escZavre: false, dok: true});
});

test("neznámý režim se chová jako mobil", () => {
  assert.deepEqual(pravidlaRezimu("?"), pravidlaRezimu("mobil"));
});

// zavaděč w.js je klasický skript a modul importovat nemůže: konstanty má opsané, shodu hlídá tento test
const statika = (soubor) =>
  readFileSync(fileURLToPath(new URL("../../hlidac_rag/chat/static/" + soubor, import.meta.url)), "utf8");

test("w.js a chat.css mají stejné prahy a šířku panelu jako rozvrzeni.mjs", () => {
  const w = statika("w.js");
  for (const [jmeno, hodnota] of Object.entries({UZKE, SIROKE, SIRKA_PANELU})) {
    const m = w.match(new RegExp("\\b" + jmeno + "\\s*=\\s*(\\d+)"));
    assert.ok(m, "w.js nemá konstantu " + jmeno);
    assert.equal(Number(m[1]), hodnota, jmeno);
  }
  const css = statika("chat.css").match(/--cz-chat-sirka:\s*(\d+)px/);
  assert.ok(css, "chat.css nemá --cz-chat-sirka");
  assert.equal(Number(css[1]), SIRKA_PANELU);
});
