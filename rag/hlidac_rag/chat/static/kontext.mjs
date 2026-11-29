// Kontext obrazovky z URL a výběru čtenáře (spec 5.1 až 5.2, issue #163). Do kontextu jdou jen povolený typ stránky
// a celá čísla, nikdy text z adresy (q, filtry) ani z DOM (titulky). PN nebo hlasování se do kontextu dostane jen
// výběrem čtenáře (parametr vyber), nikdy podle posunu stránky. Tvar musí sedět s chat/kontext.py (z_json).

const MAX_CISLO = 2 ** 31 - 1;
const UZKE_OKNO = 640;

// Cesty bez bubliny; stejný výčet má mít zavaděč w.js (hlídá ho test F38)
export const BEZ_BUBLINY = ["/revize", "/mcp"];

const STATICKE = {
  "/": "prehled", "/tisky": "seznam_tisku", "/zakony": "zakony", "/hledat": "hledani", "/upozorneni": "upozorneni",
  "/pripravovane": "pripravovane", "/metodika": "staticka", "/zmeny": "staticka", "/data-a-api": "staticka",
  "/mcp": "staticka",
};

// Kladné celé číslo z řetězce číslic (nejvýš 2^31 - 1), jinak null; sdílí ho ikony.mjs
export function cislo(text) {
  if (!/^[0-9]{1,10}$/.test(text)) return null;
  const n = Number(text);
  return n > 0 && n <= MAX_CISLO ? n : null;
}

function bezLomitka(p) {
  return p.length > 1 ? p.replace(/\/+$/, "") || "/" : p;
}

function zJedneCesty(pathname) {
  const p = bezLomitka(String(pathname || ""));
  let m = /^\/tisk\/([0-9]+)$/.exec(p);
  if (m) {
    const ct = cislo(m[1]);
    return ct ? {typ: "tisk", ct} : {typ: "jina"};
  }
  m = /^\/zakon\/([0-9]{1,4})\/([0-9]{4})$/.exec(p);
  if (m) return Number(m[1]) > 0 ? {typ: "zakon", z: `${Number(m[1])}/${m[2]}`} : {typ: "jina"};
  if (Object.hasOwn(STATICKE, p)) return {typ: STATICKE[p]};
  return {typ: "jina"};
}

export function zCesty(pathname, canonical) {
  const r = zJedneCesty(pathname);
  if (r.typ !== "jina" || !canonical) return r;
  try {
    return zJedneCesty(new URL(canonical, "https://cosepece.cz").pathname);
  } catch {
    return r;
  }
}

export function maBublinu(pathname) {
  return !BEZ_BUBLINY.includes(bezLomitka(String(pathname || "")));
}

export function zKotvy(hash) {
  const h = String(hash || "");
  let m = /^#pn-([0-9]+)$/.exec(h);
  if (m) {
    const pn = cislo(m[1]);
    return pn ? {pn} : {};
  }
  m = /^#prep-([A-Za-z0-9_-]{1,40})$/.exec(h);
  return m ? {pid: m[1]} : {};
}

// Výběr položky stránky tisku: {druh: "pn" | "hlasovani", id}. Vzniká jen kliknutím čtenáře na ikonku AI
// nebo počáteční kotvou #pn-N; nikdy měřením obrazovky (issue #163).
export function platnyVyber(v) {
  if (!v || typeof v !== "object" || !["pn", "hlasovani"].includes(v.druh)) return null;
  return Number.isInteger(v.id) && v.id > 0 && v.id <= MAX_CISLO ? {druh: v.druh, id: v.id} : null;
}

export function vyberZKotvy(hash) {
  const k = zKotvy(hash);
  return k.pn ? {druh: "pn", id: k.pn} : null;
}

// PN a hlasování na stránce tisku v pořadí dokumentu: [{druh, id, el}]; nic se neměří
export function polozkyStranky(document) {
  const out = [];
  for (const li of document.querySelectorAll('li.pn-item[id^="pn-"]')) {
    const m = /^pn-([0-9]+)$/.exec(li.id || "");
    const id = m && cislo(m[1]);
    if (id) out.push({druh: "pn", id, el: li});
  }
  for (const li of document.querySelectorAll("li.vote")) {
    const a = li.querySelector('a[href*="hlasy.sqw?g="]');
    const m = a && /hlasy\.sqw\?g=([0-9]+)/.exec(a.getAttribute("href") || "");
    const id = m && cislo(m[1]);
    if (id) out.push({druh: "hlasovani", id, el: li});
  }
  return out;
}

export function kontext(document, window, vyber = null) {
  const loc = window.location;
  const kan = document.querySelector('link[rel="canonical"]');
  const k = zCesty(loc.pathname, kan && kan.href);
  const v = platnyVyber(vyber);
  if (k.typ === "tisk" && v) k[v.druh === "pn" ? "pn" : "hlasovani"] = v.id;
  else if (k.typ === "pripravovane") {
    const kotva = zKotvy(loc.hash);
    if (kotva.pid) k.pid = kotva.pid;
  }
  k.uzke = window.innerWidth < UZKE_OKNO;
  return k;
}
