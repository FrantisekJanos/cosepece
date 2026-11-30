// Označení AI v panelu chatu (AI Act čl. 50 odst. 1, issue #170, audit E1, E2, E5, E6): čtenář musí vědět, že mluví
// s umělou inteligencí, ne s člověkem. Obecné „asistent“ bez „AI“ nestačí (POK50 (38)). Texty drží jedno místo;
// zavaděč w.js je klasický skript a popisek bubliny má opsaný (shodu hlídá tests/js/oznaceni.test.mjs).

export const NADPIS = "AI asistent cosepece.cz";
export const POPIS_PANELU = "Chat s umělou inteligencí";
export const BUBLINA = "Zeptat se AI asistenta";

// úvodní zpráva v prázdném panelu (E2), vizuálně odlišená, ne drobné šedé písmo
export const UVOD_AI = "Mluvíte s umělou inteligencí (AI), ne s člověkem. Odpovídá z dat Sněmovny, ale může se mýlit. " +
  "Důležité údaje si ověřte v odkazovaném zdroji. Nejde o právní radu.";

// trvalý řádek u pole pro dotaz (E2), běžnou velikostí písma
export const INFO_AI = "Odpovědi píše AI, ověřujte ve zdrojích.";

// čip nad každou odpovědí (E5): viditelný text a popis pro čtečku obrazovky
export const CIP_AI = {text: "AI", popis: "Odpověď umělé inteligence", titulek: "Napsala umělá inteligence, může se mýlit."};

// řádek s původem za zkopírovanou odpovědí (E6): text se šíří dál mimo panel, kde čip AI není
export function kopieOdpovedi(text, kod) {
  return `${String(text || "").trimEnd()}\n\n— Odpověď AI asistenta cosepece.cz (kód ${kod}), může obsahovat chyby.`;
}
