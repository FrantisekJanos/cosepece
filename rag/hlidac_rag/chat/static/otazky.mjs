// Návrhy otázek v prázdném panelu chatu (spec 7.1, 5.3; issue #163): 3 pevné otázky podle typu stránky
// a podle položky, kterou čtenář vybral (PN, hlasování, tisk, zákon). Vrací vždy novou kopii pole.

const OTAZKY = {
  tisk: ["O čem tento návrh je?", "Proč má tento tisk takové skóre?", "Jaké pozměňovací návrhy k němu padly?"],
  zakon: ["Které tisky mění tento zákon?", "Co se v zákoně teď mění?", "V jaké fázi jsou jeho novely?"],
  pripravovane: ["Co vláda teď připravuje?", "Které materiály mají krátkou lhůtu na připomínky?",
    "Jak probíhá připomínkové řízení?"],
  vychozi: ["Které tisky mají teď nejvyšší skóre a proč?", "Co znamená projednání podle § 90 odst. 2?",
    "Jak se pozná přílepek v pozměňovacím návrhu?"],
};

const OTAZKY_HLASOVANI = ["O čem se v tomto hlasování rozhodovalo?", "Jak hlasovaly jednotlivé kluby?",
  "Kteří poslanci hlasovali jinak než jejich klub?"];

// Otázky pro typ stránky z kontext.mjs; neznámý typ dostane výchozí sadu.
export function otazkyProStranku(typ) {
  const o = Object.hasOwn(OTAZKY, typ) ? OTAZKY[typ] : OTAZKY.vychozi;
  return [...o];
}

// Otázky k vybrané položce {druh, id}; neplatný nebo neznámý cíl vrací [].
export function otazkyProCil(cil) {
  if (!cil || typeof cil !== "object") return [];
  switch (cil.druh) {
    case "pn":
      if (!Number.isInteger(cil.id) || cil.id <= 0) return [];
      return [`Co by změnil PN ${cil.id}?`, `Kdo PN ${cil.id} předložil a jak ho zdůvodnil?`, `Prošel PN ${cil.id}?`];
    case "hlasovani":
      return [...OTAZKY_HLASOVANI];
    case "tisk":
    case "zakon":
      return otazkyProStranku(cil.druh);
    default:
      return [];
  }
}
