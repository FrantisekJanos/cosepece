-- Otisky odstavců textů tisků a PN pro nástroj shody_textu (doslova stejný text v jiném dokumentu, #268).
-- Plní je hlidac_rag.texty.otisky.sync_otisky po rozdělení textů na celky; tabulky texty.dokument a texty.cel
-- se přitom nemění (embeddingy se nepřepočítávají). Odstavec = neprázdný řádek textu dokumentu.
CREATE TABLE IF NOT EXISTS texty.otisk (
  dokument_id int NOT NULL REFERENCES texty.dokument(id) ON DELETE CASCADE,
  poradi int NOT NULL,        -- pořadí odstavce v dokumentu (od 0)
  cel_poradi int NOT NULL,    -- texty.cel.poradi celku, ve kterém odstavec začíná
  od_znaku int NOT NULL,      -- posun začátku odstavce v textu celku (get_cel: offset_znaku)
  znaku int NOT NULL,         -- délka porovnávaného (normalizovaného) znění
  vaha int NOT NULL,          -- kolik znaků se počítá do prahu shody; 0 = krátký nebo obvyklý odstavec
  otisk bigint NOT NULL,      -- prvních 8 bajtů sha256 normalizovaného znění
  PRIMARY KEY (dokument_id, poradi));
CREATE INDEX IF NOT EXISTS otisk_otisk ON texty.otisk (otisk, dokument_id);

-- Ke kterému rozdělení dokumentu a které verzi pravidel otisky patří (jiný čas nebo verze = přepočet).
CREATE TABLE IF NOT EXISTS texty.otisk_stav (
  dokument_id int PRIMARY KEY REFERENCES texty.dokument(id) ON DELETE CASCADE,
  rozdeleno_at timestamptz NOT NULL,
  verze int NOT NULL,
  odstavcu int NOT NULL);
