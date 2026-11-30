// Označení AI v panelu chatu (AI Act čl. 50 odst. 1, issue #170, audit E1, E2, E5): texty a jejich použití.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { NADPIS, POPIS_PANELU, UVOD_AI, INFO_AI, CIP_AI, BUBLINA } from "../../hlidac_rag/chat/static/oznaceni.mjs";
import { pravidlaRezimu } from "../../hlidac_rag/chat/static/rozvrzeni.mjs";
import { hlaska } from "../../hlidac_rag/chat/static/hlasky.mjs";

const statika = (soubor) =>
  readFileSync(fileURLToPath(new URL("../../hlidac_rag/chat/static/" + soubor, import.meta.url)), "utf8");

test("nadpis a popis panelu říkají AI, ne jen „asistent“ (E1)", () => {
  assert.equal(NADPIS, "AI asistent cosepece.cz");
  assert.equal(POPIS_PANELU, "Chat s umělou inteligencí");
  assert.equal(pravidlaRezimu("dok").atributy["aria-label"], POPIS_PANELU);
  assert.match(BUBLINA, /\bAI asistent/);
});

test("úvodní věta: AI, ne člověk, může se mýlit, není právní rada (E2)", () => {
  assert.equal(UVOD_AI, "Mluvíte s umělou inteligencí (AI), ne s člověkem. Odpovídá z dat Sněmovny, ale může se mýlit. " +
    "Důležité údaje si ověřte v odkazovaném zdroji. Nejde o právní radu.");
  assert.match(INFO_AI, /^Odpovědi píše AI/);
});

test("čip AI u odpovědi má text i popis pro čtečku (E5)", () => {
  assert.equal(CIP_AI.text, "AI");
  assert.equal(CIP_AI.popis, "Odpověď umělé inteligence");
});

test("chat.mjs používá texty z oznaceni.mjs a starý obecný nadpis nemá", () => {
  const js = statika("chat.mjs");
  assert.match(js, /from "\.\/oznaceni\.mjs"/);
  for (const jmeno of ["NADPIS", "UVOD_AI", "INFO_AI", "CIP_AI", "BUBLINA"]) assert.match(js, new RegExp("\\b" + jmeno + "\\b"));
  assert.ok(!js.includes('"Asistent cosepece.cz"'));
  assert.ok(!/"Zeptat se asistenta/.test(js));
});

test("w.js (klasický skript, konstantu má opsanou) má na bublině stejný popis", () => {
  const w = statika("w.js");
  assert.ok(w.includes(`"${BUBLINA}"`), "w.js nemá popisek bubliny " + BUBLINA);
  assert.ok(!/"Zeptat se asistenta/.test(w));
});

test("hlášky mluví o „AI asistentovi“", () => {
  for (const kod of ["limit_den", "limit_hodina", "obsazeno", "obsazeno_trvale", "vypnuto", "odmitnuto", "spojeni"]) {
    assert.match(hlaska(kod, {}).text, /\bAI asistent/, kod);
  }
});

// ---------------------------------------------------------------- čitelnost a kontrast (POK50 (142))

function pravidlo(css, selektor) {
  const re = new RegExp("(^|[}\\s,])" + selektor.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "\\s*\\{([^}]*)\\}", "m");
  const m = css.match(re);
  assert.ok(m, "chat.css nemá pravidlo " + selektor);
  return m[2];
}

function token(css, jmeno) {
  const m = css.match(new RegExp("--cz-chat-" + jmeno + ":\\s*(#[0-9A-Fa-f]{6})"));
  assert.ok(m, "chybí token " + jmeno);
  return m[1];
}

function jas(hex) {
  const k = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * k[0] + 0.7152 * k[1] + 0.0722 * k[2];
}

function kontrast(a, b) {
  const [x, y] = [jas(a), jas(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}

function barva(css, deklarace, vlastnost) {
  const m = deklarace.match(new RegExp("(?:^|;|\\s)" + vlastnost + ":\\s*var\\(--cz-chat-([a-z0-9-]+)\\)"));
  assert.ok(m, vlastnost + " musí být token --cz-chat-*");
  return token(css, m[1]);
}

test("úvodní upozornění AI: běžné písmo, plný text, kontrast aspoň 7:1", () => {
  const css = statika("chat.css");
  const d = pravidlo(css, ".cz-chat-ai-uvod");
  const velikost = d.match(/font-size:\s*(\d+)px/);
  assert.ok(!velikost || Number(velikost[1]) >= 14);
  const pozadi = barva(css, d, "background"), text = barva(css, d, "color");
  assert.ok(kontrast(text, pozadi) >= 7, `kontrast ${kontrast(text, pozadi).toFixed(2)}`);
});

test("řádek „Odpovědi píše AI“ u pole: aspoň 14 px a kontrast aspoň 7:1 vůči pozadí panelu", () => {
  const css = statika("chat.css");
  const d = pravidlo(css, ".cz-chat-info");
  assert.ok(Number(d.match(/font-size:\s*(\d+)px/)[1]) >= 14);
  assert.ok(kontrast(barva(css, d, "color"), token(css, "pozadi")) >= 7);
});

test("čip AI u odpovědi je čitelný (kontrast aspoň 4,5:1)", () => {
  const css = statika("chat.css");
  const d = pravidlo(css, ".cz-chat-ai");
  assert.ok(kontrast(barva(css, d, "color"), barva(css, d, "background")) >= 4.5);
});

test("písmo panelu odpovídá obsahu webu (14 px), drobnosti 11–13 px", () => {
  const css = statika("chat.css");
  assert.match(css, /\n\.cz-chat-panel \{[^}]*font: 14px\/1\.5 /);
  assert.match(css, /\n\.cz-chat-nahled-pozadi \{[^}]*font: 14px\/1\.5 /);
  // mobil (16 px proti přiblížení v iOS) a glyf × zavírání nejsou text
  const bez = css.replace(/@media \(max-width: 639px\)[^]*?\n}\n/g, "").replace(/\.cz-chat-zavrit \{[^}]*\}/, "");
  for (const [, px] of bez.matchAll(/font-size:\s*(\d+)px/g)) {
    assert.ok(Number(px) <= 14, `font-size ${px}px je větší než základ panelu`);
  }
});
