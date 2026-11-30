// Výběr kontextu čtenářem (spec 4.2, issue #163): popisy pro čip a zprávy, počáteční volba při načtení panelu.
// Bez DOM. Volba je "stranka" | "obecny" | {druh: "pn" | "hlasovani", id}; jiná cesta k PN nebo hlasování v kontextu
// není (žádné měření obrazovky).

import { platnyVyber, vyberZKotvy } from "./kontext.mjs";

const NAZVY_STRANEK = {
  prehled: "přehled", seznam_tisku: "seznam tisků", zakony: "zákony", hledani: "hledání",
  upozorneni: "upozornění", pripravovane: "připravované zákony", staticka: "tato stránka", jina: "jiná stránka",
};

// Popis stránky z kontextu (kontext.mjs); slouží i jako klíč stránky v cz-chat-konv.stranka a .vyber.stranka
export function popisStranky(k) {
  if (k.typ === "tisk") return `tisk ${k.ct}`;
  if (k.typ === "zakon") return `zákon ${k.z}`;
  return Object.hasOwn(NAZVY_STRANEK, k.typ) ? NAZVY_STRANEK[k.typ] : NAZVY_STRANEK.jina;
}

// Popis kontextu otázky do čipu „Ptáte se k: …“ a k odeslané zprávě (nejvýš 60 znaků)
export function popisKontextu(k) {
  if (k.typ === "jina") return "obecný dotaz";
  if (k.typ === "tisk" && k.pn) return `PN ${k.pn} · tisk ${k.ct}`;
  if (k.typ === "tisk" && k.hlasovani) return `hlasování ${k.hlasovani} · tisk ${k.ct}`;
  return popisStranky(k);
}

// Volba při spuštění panelu: uložený výběr z této stránky, jinak počáteční kotva #pn-N na tisku, jinak celá stránka.
// vyber = co má zůstat v cz-chat-konv.vyber (výběr z jiné stránky se zahodí).
export function pocatecniVolba(k, ulozeny, hash) {
  if (k.typ === "tisk") {
    const st = popisStranky(k);
    const v = ulozeny && typeof ulozeny === "object" && ulozeny.stranka === st ? platnyVyber(ulozeny) : null;
    if (v) return {volba: v, vyber: {stranka: st, ...v}};
    const z = vyberZKotvy(hash);
    if (z) return {volba: z, vyber: null};
  }
  return {volba: "stranka", vyber: null};
}

// Patří nabídka otázek k cíli (klik na ikonku) k dané volbě? Jinak se nabídka po změně volby skryje.
export function volbaOdpovidaCili(v, cil) {
  if (!cil || typeof cil !== "object") return false;
  if (cil.druh === "pn" || cil.druh === "hlasovani") {
    return typeof v === "object" && v !== null && v.druh === cil.druh && v.id === cil.id;
  }
  return v === "stranka";
}

// Rozvírací seznam „Ptáte se k:“ (podnět spoluautora 30. 11.: tlačítka voleb pod čipem posouvala patu panelu).
// Hodnota <option> je řetězec: "stranka" | "obecny" | "pn:<id>" | "hlasovani:<id>".
export function hodnotaVolby(v) {
  return typeof v === "object" && v !== null ? `${v.druh}:${v.id}` : v;
}

export function volbaZHodnoty(h) {
  if (h === "stranka" || h === "obecny") return h;
  const m = /^(pn|hlasovani):([1-9]\d{0,9})$/.exec(String(h));
  return m ? {druh: m[1], id: Number(m[2])} : null;
}

// Možnosti seznamu k základnímu kontextu stránky k; vybraná položka (PN, hlasování) jde první
export function moznostiVolby(k, volba) {
  if (k.typ === "jina") return [{hodnota: "stranka", text: popisKontextu(k)}];
  const m = [{hodnota: "stranka", text: `celá stránka (${popisStranky(k)})`}, {hodnota: "obecny", text: "obecný dotaz"}];
  if (typeof volba === "object" && volba !== null) {
    const pole = volba.druh === "pn" ? "pn" : "hlasovani";
    m.unshift({hodnota: hodnotaVolby(volba), text: popisKontextu({...k, [pole]: volba.id})});
  }
  return m;
}
