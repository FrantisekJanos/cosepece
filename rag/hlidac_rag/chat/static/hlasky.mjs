// Systémové hlášky panelu (spec 11.3): text doslova z tabulky, odkazy, zda blokují pole zprávy a zda je widget
// opakuje sám. Hlášky nejsou zprávy bota: neukládají se do historie a model je nevidí.

const ODKAZ_HLEDAT = {text: "Hledat na webu", href: "/hledat"};
const ODKAZ_MCP = {text: "Připojte si data do vlastního AI asistenta (MCP)", href: "/mcp"};

function tvar(n, jedna, dve, pet) {
  return n === 1 ? jedna : n >= 2 && n <= 4 ? dve : pet;
}

function odkazyLimitu(ct) {
  const out = [ODKAZ_HLEDAT];
  if (Number.isInteger(ct) && ct > 0) {
    out.push({text: "Tisk na psp.cz", href: `https://www.psp.cz/sqw/historie.sqw?o=10&t=${ct}`});
  }
  out.push(ODKAZ_MCP);
  return out;
}

function zaMinut(znovu_v, ted) {
  const cas = Date.parse(znovu_v || "");
  if (!Number.isFinite(cas)) return "za chvíli";
  const n = Math.max(1, Math.ceil((cas - ted) / 60000));
  return `za ${n} ${tvar(n, "minutu", "minuty", "minut")}`;
}

function h(text, {odkazy = [], blokuje = false, opakovat = false, akce = null} = {}) {
  return {text, odkazy, blokuje, opakovat, akce};
}

// kod: kód ze služby (tělo chyby, /stav, událost `chyba`) nebo vlastní kód widgetu
// data: {znovu_v?, zbyva_otazek?, ct?, otazek?}; ted = ms od epochy (pro testy)
export function hlaska(kod, data = {}, ted = Date.now()) {
  const d = data || {};
  switch (kod) {
    case "limit_den":
      return h("Dnešní kapacita AI asistenta je vyčerpaná. Běží na malém denním rozpočtu, znovu odpoví zítra.",
        {odkazy: odkazyLimitu(d.ct), blokuje: true});
    case "limit_mesic":
      return h("Měsíční rozpočet AI asistenta je vyčerpaný. Znovu odpoví začátkem příštího měsíce.",
        {odkazy: odkazyLimitu(d.ct), blokuje: true});
    case "limit_minuta":
      return h(`Posíláte otázky moc rychle za sebou. Další můžete poslat ${zaMinut(d.znovu_v, ted)}.`, {blokuje: true});
    case "limit_relace_cena":
      return h("Vyčerpali jste dnešní limit na jednoho návštěvníka. Nezáleží jen na počtu otázek: složitější otázky "
        + "ho spotřebují víc. Zítra můžete pokračovat.", {odkazy: odkazyLimitu(d.ct), blokuje: true});
    case "limit_hodina":
      return h(`AI asistent má teď hodně dotazů. Zkuste to znovu ${zaMinut(d.znovu_v, ted)}.`, {blokuje: true});
    case "limit_relace": {
      const n = d.otazek;
      const kolik = Number.isInteger(n) && n > 0 ? `${n} ${tvar(n, "otázku", "otázky", "otázek")}` : "hodně otázek";
      return h(`Dnes jste položili ${kolik}, víc jich AI asistent na jednoho návštěvníka denně nezvládne. Zítra pokračujte.`,
        {blokuje: true});
    }
    case "limit_ip":
      return h("Z vaší sítě dnes přišlo hodně dotazů (může jít o školu nebo firmu se společnou adresou). Zkuste to zítra.",
        {odkazy: odkazyLimitu(d.ct), blokuje: true});
    case "limit_konverzace":
      return h("Tahle konverzace je dlouhá. Začněte novou, kontext stránky převezmu.", {blokuje: true, akce: "novy_chat"});
    case "strop":
      return h("Asistent narazil na limit pro jednu otázku, odpověď proto nemusí být úplná. Zeptejte se konkrétněji.");
    case "strop_delka":
      return h("Odpověď byla moc dlouhá, proto skončila uprostřed. Napište „pokračuj“, nebo se zeptejte na menší část.");
    case "strop_prazdna":
      return h("Asistent odpověď nestihl napsat, otázka je na jednu odpověď moc široká. "
        + "Zeptejte se na menší část, třeba jen na hlasování, nebo jen na pozměňovací návrhy.");
    case "strop_premysleni":
      return h("Otázka je hodně široká. Asistent proto přestal hledat a odpověděl z toho, co do té doby našel. "
        + "Pro úplnější odpověď ji rozdělte na menší otázky.");
    case "strop_kola":
      return h("Asistent vyčerpal počet kroků hledání pro jednu otázku. "
        + (d.bezTextu ? "Odpovědět už nestihl. " : "Odpověď vychází jen z toho, co do té doby našel. ")
        + "Napište „hledej dál“, nebo přidejte číslo tisku či název zákona.");
    case "strop_data":
      return h("Asistent načetl tolik textů, kolik na jednu otázku smí. "
        + (d.bezTextu ? "Odpovědět už nestihl. " : "Další už neprohledal, odpověď proto nemusí být úplná. ")
        + "Zeptejte se na jeden tisk, paragraf nebo řečníka.");
    case "strop_cena":
      return h("Otázka vyčerpala rozpočet na jednu odpověď. "
        + (d.bezTextu ? "Odpovědět už asistent nestihl. " : "Odpověď vychází jen z toho, co asistent do té doby našel. ")
        + "Rozdělte ji na menší otázky.");
    case "strop_cas":
      return h("Hledání trvalo moc dlouho, asistent ho proto ukončil. "
        + (d.bezTextu ? "Odpovědět už nestihl. " : "Odpověď vychází jen z toho, co do té doby našel. ")
        + "Napište „hledej dál“, nebo otázku zužte.");
    case "preruseno":
      return h("Odpověď se nedokončila. Pošlete otázku znovu.");
    case "preruseno_uzivatel":
      return h("Odpověď jste zastavili.");
    case "preruseno_odpojeni":
      return h("Spojení s prohlížečem se přerušilo, proto se odpověď nedokončila. Pošlete otázku znovu.");
    case "chyba_cas":
      return h("Odpověď se nestihla v časovém limitu. Zkuste to znovu, nebo položte užší otázku.");
    case "chyba_pretizeno":
      return h("Služba, na které AI asistent běží, je teď přetížená. Vaší otázkou to není. Zkuste to za pár minut.");
    case "prilis_dlouha_zprava":
      return h("Otázka je moc dlouhá. Zkraťte ji a pošlete znovu.");
    case "prilis_velke":
      return h("Zpráva je moc velká. Zkraťte ji a pošlete znovu.");
    case "puvod":
      return h("Z této adresy asistent zprávy nepřijímá. Otevřete ho přímo na cosepece.cz.");
    case "spatny_pozadavek":
      return h("Zprávu se nepodařilo zpracovat. Obnovte stránku a začněte nový chat.", {akce: "novy_chat"});
    case "limit_pozadavku":
      return h("Moc požadavků najednou. Počkejte minutu a zkuste to znovu.");
    case "obsazeno":
      return h("AI asistent je vytížený, zkouším to znovu…", {opakovat: true});
    case "obsazeno_trvale":
      return h("AI asistent je teď vytížený. Zkuste to za chvíli.");
    case "turnstile":
      return h("Potvrďte prosím, že nejste robot. Zpráva se pak odešle sama.");
    case "overeni_nedostupne":
      return h("Ověření, že nejste robot, teď nefunguje. Zkuste to za chvíli.");
    case "vypnuto":
      return h("AI asistent je dočasně vypnutý.", {blokuje: true});
    case "odmitnuto":
      return h("Na tuto otázku AI asistent neodpoví. Zkuste se zeptat jinak, k tisku, zákonu nebo hlasování.");
    case "tah_bezi":
      return h("Předchozí odpověď ještě běží, možná v jiné kartě. Počkejte, až doběhne, a zeptejte se znovu.");
    case "spojeni_pred_startem":
      return h("Spojení se přerušilo. Odpověď mohla na serveru vzniknout, zkuste ji načíst.");
    case "odpoved_vznika":
      return h("Odpověď se ještě připravuje. Zkuste ji za chvíli načíst znovu.");
    case "konverzace_nedostupna":
      return h("Předchozí konverzace už není k dispozici.");
    case "spojeni":
      return h("Spojení s AI asistentem se přerušilo. Zkuste to znovu.");
    default:
      return h("Něco se nepovedlo na naší straně. Zkuste to prosím znovu.");
  }
}

// Proč odpověď skončila jinak než normálně (stav a důvod z události `konec` nebo z obnovy konverzace); null = nic.
// Neznámý nebo chybějící důvod (starší odpovědi) = obecná hláška stavu.
const DUVODY = {
  strop: ["delka", "kola", "data", "cena", "cas", "prazdna", "premysleni"],
  preruseno: ["uzivatel", "odpojeni"],
  chyba: ["cas", "pretizeno"],
};

export function hlaskaKonce(z) {
  if (z.stav === "odmitnuto") return hlaska("odmitnuto");
  const duvody = Object.hasOwn(DUVODY, z.stav) ? DUVODY[z.stav] : null;
  if (!duvody) return null;
  if (z.stav === "preruseno" && z.duvod === "spojeni") return hlaska("spojeni");
  const bezTextu = !String(z.text || "").trim();
  // useknutá odpověď bez jediného znaku (starší záznamy s důvodem delka) není „skončila uprostřed“
  if (z.stav === "strop" && z.duvod === "delka" && bezTextu) return hlaska("strop_prazdna");
  return hlaska(duvody.includes(z.duvod) ? `${z.stav}_${z.duvod}` : z.stav, {bezTextu});
}

// Řádek pod polem zprávy, když relaci zbývají 2 otázky nebo méně (spec 11.3); jinak prázdný řetězec.
export function zbyvaText(n) {
  if (!Number.isInteger(n) || n > 2 || n < 0) return "";
  if (n === 0) return "Dnes už nezbývá žádná otázka";
  return n === 1 ? "Dnes zbývá 1 otázka" : `Dnes zbývají ${n} otázky`;
}
