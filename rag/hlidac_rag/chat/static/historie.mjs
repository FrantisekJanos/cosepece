// Historie konverzací v panelu chatu (issue #163): z odpovědi GET /chat-api/konverzace
// {"konverzace": [{id, nazev, cas}]} udělá seznam položek k vykreslení. Vstup je cizí: každá položka se přísně
// ověří a neplatná se zahodí, nic nevyhodí výjimku. Název se neescapuje, panel ho vkládá jen přes textContent.

const MAX_POLOZEK = 30;
const MAX_NAZEV = 80;             // stejně jako MAX_NAZEV_KONVERZACE na serveru
const RE_ID = /^[0-9a-f]{32}$/;
// ISO 8601 s povinnou časovou zónou (Python isoformat dává mikrosekundy a +00:00, JS toISOString milisekundy a Z)
const RE_CAS = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?)(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})$/;

function casZIso(s) {
  if (typeof s !== "string") return NaN;
  const m = RE_CAS.exec(s);
  if (!m) return NaN;
  const zlomek = m[2] ? "." + m[2].slice(0, 3).padEnd(3, "0") : "";
  return Date.parse(m[1] + zlomek + m[3]);
}

// Sloučí bílé znaky a ořízne jako server: nejvýš 80 znaků (code points), delší = 79 znaků + „…“.
function upravNazev(s) {
  const znaky = Array.from(s.replace(/\s+/g, " ").trim());
  if (!znaky.length) return "Konverzace";
  return znaky.length > MAX_NAZEV ? znaky.slice(0, MAX_NAZEV - 1).join("") + "…" : znaky.join("");
}

function den(t) {
  const d = new Date(t);
  return [d.getFullYear(), d.getMonth(), d.getDate()];
}

const stejnyDen = (a, b) => a[0] === b[0] && a[1] === b[1] && a[2] === b[2];

// Popisek času v místním pásmu: „dnes 7:02“, „včera“, „27. 11.“ (letos), „31. 12. 2025“ (jiný rok).
export function kdy(cas, ted = Date.now()) {
  if (!Number.isFinite(cas) || !Number.isFinite(ted)) return "";
  const d = new Date(cas);
  const dnes = den(ted);
  if (stejnyDen(den(cas), dnes)) return `dnes ${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;
  if (stejnyDen(den(cas), den(new Date(dnes[0], dnes[1], dnes[2] - 1, 12).getTime()))) return "včera";
  const datum = `${d.getDate()}. ${d.getMonth() + 1}.`;
  return d.getFullYear() === dnes[0] ? datum : `${datum} ${d.getFullYear()}`;
}

// Položky historie [{id, nazev, cas (ms), kdy}], nejnovější první (stejný čas: pořadí ze serveru), nejvýš 30.
export function polozkyHistorie(d, ted = Date.now()) {
  try {
    const seznam = d && typeof d === "object" && Array.isArray(d.konverzace) ? d.konverzace : [];
    const out = [];
    for (const k of seznam) {
      if (!k || typeof k !== "object") continue;
      const {id, nazev} = k;
      if (typeof id !== "string" || !RE_ID.test(id) || typeof nazev !== "string") continue;
      const cas = casZIso(k.cas);
      if (!Number.isFinite(cas)) continue;
      out.push({id, nazev: upravNazev(nazev), cas, kdy: kdy(cas, ted)});
    }
    out.sort((a, b) => b.cas - a.cas);   // Array.prototype.sort je stabilní
    return out.slice(0, MAX_POLOZEK);
  } catch {
    return [];
  }
}

// Seznam bez konverzace s daným id (smazaná nebo na serveru už nedostupná); vstup se nemění
export function bezPolozky(polozky, id) {
  return Array.isArray(polozky) ? polozky.filter((p) => p.id !== id) : [];
}

// Nedávné konverzace pro prázdný panel (spec 6.3): nejvýš n, bez aktuální konverzace, v pořadí seznamu
export function nedavne(polozky, aktualniId = null, n = 3) {
  return bezPolozky(polozky, aktualniId).slice(0, n);
}

// Výsledek GET /konverzace/{id}: {data} | {nenalezeno: true} (404: smazaná, vypršelá, jiná relace) | {chyba: true}
// (výpadek sítě = status 0, jiný stav, neplatné tělo). Jen nenalezená konverzace smí zmizet ze seznamu.
export function vysledekKonverzace(status, telo) {
  if (status === 404) return {nenalezeno: true};
  if (status !== 200 || !telo || typeof telo !== "object" || !Array.isArray(telo.zpravy)) return {chyba: true};
  return {data: telo};
}

// Má se seznam pro nedávné konverzace načíst znovu? Poslední pokus (i neúspěšný) platí ms milisekund.
export function historieZastarala(maPokus, cas, ted, ms) {
  return !maPokus || ted - cas > ms;
}
