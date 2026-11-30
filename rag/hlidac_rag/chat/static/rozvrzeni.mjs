// Režim panelu chatu podle šířky okna (issue #163): na mobilu přes celou obrazovku, na středních šířkách
// panel překrývá obsah, na širokých se ukotví vedle obsahu a obsah se zúží (aspoň 860 px zůstane obsahu).

import { POPIS_PANELU } from "./oznaceni.mjs";

export const UZKE = 640;          // od této šířky už není mobilní režim
export const SIROKE = 1280;       // od této šířky se panel ukotví
export const SIRKA_PANELU = 420;  // šířka panelu v px; musí sedět s --cz-chat-sirka v chat.css

// Nečíselná nebo chybějící šířka vede na nejbezpečnější režim (mobil).
export function rezim(sirka) {
  if (!(sirka >= UZKE)) return "mobil";
  return sirka >= SIROKE ? "dok" : "prekryv";
}

// Chování panelu v režimu (spec 3.4). Atribut s hodnotou null se z panelu odebere.
// Na mobilu je panel modální dialog přes celou obrazovku (past fokusu, zámek posunu, Esc zavře);
// jinak doplňkový panel vedle stránky, kterou jde dál ovládat klávesnicí. Ukotvený panel Esc nezavře.
export function pravidlaRezimu(r) {
  if (r !== "dok" && r !== "prekryv") {
    return {
      atributy: {role: "dialog", "aria-modal": "true", "aria-labelledby": "cz-chat-nadpis", "aria-label": null},
      pastFokusu: true, zamekPosunu: true, escZavre: true, dok: false,
    };
  }
  return {
    atributy: {role: "complementary", "aria-modal": null, "aria-labelledby": null, "aria-label": POPIS_PANELU},
    pastFokusu: false, zamekPosunu: false, escZavre: r === "prekryv", dok: r === "dok",
  };
}
