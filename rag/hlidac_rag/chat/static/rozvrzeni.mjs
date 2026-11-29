// Režim panelu chatu podle šířky okna (issue #163): na mobilu přes celou obrazovku, na středních šířkách
// panel překrývá obsah, na širokých se ukotví vedle obsahu a obsah se zúží (aspoň 860 px zůstane obsahu).

export const UZKE = 640;          // od této šířky už není mobilní režim
export const SIROKE = 1280;       // od této šířky se panel ukotví
export const SIRKA_PANELU = 420;  // šířka panelu v px

// Nečíselná nebo chybějící šířka vede na nejbezpečnější režim (mobil).
export function rezim(sirka) {
  if (!(sirka >= UZKE)) return "mobil";
  return sirka >= SIROKE ? "dok" : "prekryv";
}
