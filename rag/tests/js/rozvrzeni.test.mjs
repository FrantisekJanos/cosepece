import test from "node:test";
import assert from "node:assert/strict";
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
  const doplnkova = {role: "complementary", "aria-modal": null, "aria-labelledby": null, "aria-label": "Asistent cosepece.cz"};
  assert.deepEqual(pravidlaRezimu("prekryv"),
    {atributy: doplnkova, pastFokusu: false, zamekPosunu: false, escZavre: true, dok: false});
  assert.deepEqual(pravidlaRezimu("dok"),
    {atributy: doplnkova, pastFokusu: false, zamekPosunu: false, escZavre: false, dok: true});
});

test("neznámý režim se chová jako mobil", () => {
  assert.deepEqual(pravidlaRezimu("?"), pravidlaRezimu("mobil"));
});
