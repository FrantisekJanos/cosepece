-- Programové dokumenty (zatím programové prohlášení vlády) rozdělené na body pro MCP. Idempotentní, spouští se
-- po schema.sql (funkce unaccent_simple). Plní hlidac_rag.programy.ingest.sync_programy v běhu rag-ingest ze zdrojů
-- vyjmenovaných v hlidac_rag/programy/zdroje.py; čte hlidac_rag.nastroje.programy.
-- Jen veřejná data: role pro čtení dostanou celé schéma (role.py, SCHEMATA_CTENI).

CREATE SCHEMA IF NOT EXISTS programy;

CREATE TABLE IF NOT EXISTS programy.dokument (
  id               serial PRIMARY KEY,
  klic             text NOT NULL UNIQUE,   -- stálý klíč ze zdroje, např. 'vlada-2026'
  nazev            text NOT NULL,
  vlastnik         text NOT NULL,          -- komu program patří (vláda jako celek), nikdy jednotlivec
  druh             text NOT NULL,          -- 'vlada'
  datum            date NOT NULL,          -- den, kdy vlastník dokument schválil
  url              text NOT NULL,          -- stránka zdroje
  hash             text,                   -- otisk bodů (parser.otisk); NULL = zatím nestaženo
  stazeno_at       timestamptz,            -- kdy byla stažena verze, ze které jsou body
  zkontrolovano_at timestamptz,            -- poslední pokus o stažení (i neúspěšný)
  chyba            text                    -- proč poslední pokus selhal; body z dřívějšího stažení zůstávají
);

CREATE TABLE IF NOT EXISTS programy.bod (
  id          bigserial PRIMARY KEY,
  dokument_id int NOT NULL REFERENCES programy.dokument(id) ON DELETE CASCADE,
  poradi      int NOT NULL,                -- od 1, v pořadí na stránce zdroje
  kapitola    text NOT NULL,               -- '3. Vnitřní bezpečnost a veřejná správa › Více policistů v ulicích…'
  text        text NOT NULL,
  kotva       text,                        -- kotva kapitoly na stránce zdroje (odkaz bodu = url#kotva)
  -- fulltext jako u texty.cel; kapitola s nižší vahou: krátký bod často neříká, čeho se týká, to říká nadpis
  tsv tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('simple', unaccent_simple(text)), 'A')
    || setweight(to_tsvector('simple', unaccent_simple(kapitola)), 'B')) STORED,
  UNIQUE (dokument_id, poradi)
);
CREATE INDEX IF NOT EXISTS bod_tsv ON programy.bod USING gin (tsv);
