import test from "node:test";
import assert from "node:assert/strict";
import { rezim, UZKE, SIROKE, SIRKA_PANELU } from "../../hlidac_rag/chat/static/rozvrzeni.mjs";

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
