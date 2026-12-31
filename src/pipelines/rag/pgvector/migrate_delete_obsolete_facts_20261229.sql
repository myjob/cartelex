-- =====================================================================
-- Migration: delete facts whose name is absent from FACT_EXTRACTOR.yaml
-- =====================================================================
-- Purpose
--   Removes the rows of fact names no pipeline produces any more:
--     products_name                 -> products
--     authorities_canoncial         no successor, unreliable content
--     has_case_decision_chapter     one-off import, unread
--     decision_chapter_tokens       one-off import, unread
--     decision_chapter_sentences    one-off import, unread
--     /                             misnamed fines row
--     abuse_of_dominance            -> infringement_category_abuse_of_dominance
--     infringement_subcategory_horizontal_restraints_category
--                                   -> infringement_subcategory_horizontal_restraints
--   company_country (-> companies_country) is deleted ONLY with
--   -v include_company_country=1: some companies still have a country there
--   and nowhere else (reports/company_country_only_in_old_fact_20261229.csv).
--   human_index_* is human-curated and is never touched.
--
-- Usage, from the repository root (reports/ is resolved on the client)
--   set -a; . config_main/.env; set +a
--   URL="${ADMIN_DATABASE_URL/+psycopg/}"
--   F=src/pipelines/rag/pgvector/migrate_delete_obsolete_facts_20261229.sql
--   psql "$URL" -v dry_run=1 -f "$F"                     # rolls back
--   psql "$URL" -f "$F"                                  # the 8 names
--   psql "$URL" -v include_company_country=1 -f "$F"     # all 9 names
--
-- Backup
--   Written to reports/ before the delete: one CSV line per removed row
--   (table_name, row_data jsonb). Restore a table with
--   jsonb_populate_record(NULL::celex_facts.<table>, row_data), facts first.
--   Fact embeddings are not backed up: they can be recomputed.
--   A JSON null in facts.references_doc_json comes back as SQL NULL; every
--   other value restores unchanged.
--
-- Idempotent: a re-run finds nothing and leaves the backup file alone.
-- =====================================================================

\set ON_ERROR_STOP on
\if :{?include_company_country}
\else
  \set include_company_country 0
\endif
\if :{?dry_run}
\else
  \set dry_run 0
\endif

BEGIN;

-- 0. Scope: the only place the names appear.
CREATE TEMP TABLE _names (name text PRIMARY KEY) ON COMMIT DROP;
INSERT INTO _names VALUES
    ('products_name'), ('authorities_canoncial'), ('has_case_decision_chapter'),
    ('decision_chapter_tokens'), ('decision_chapter_sentences'), ('/'),
    ('abuse_of_dominance'),
    ('infringement_subcategory_horizontal_restraints_category');
\if :include_company_country
INSERT INTO _names VALUES ('company_country');
\endif

CREATE TEMP TABLE _facts ON COMMIT DROP AS
SELECT f.id, f.name FROM celex_facts.facts f JOIN _names USING (name);
CREATE UNIQUE INDEX ON _facts (id);
ANALYZE _facts;

-- Failed runs never got a fact_id, so the cascade misses them. timeline and
-- test_products have no facts left, only such audit rows.
CREATE TEMP TABLE _audit ON COMMIT DROP AS
SELECT a.id FROM celex_facts.fact_ingestion_audit_trail a
 WHERE a.fact_id IN (SELECT id FROM _facts)
    OR (a.fact_id IS NULL
        AND (a.target_fact_name IN (SELECT name FROM _names)
             OR a.target_fact_name IN ('timeline', 'test_products')));

CREATE TEMP TABLE _sources ON COMMIT DROP AS
SELECT source_id FROM celex_facts.fact_source_registry
 WHERE source_fact_id IN (SELECT id FROM _facts);

CREATE TEMP TABLE _edges ON COMMIT DROP AS
SELECT id, src_knowledge_id FROM celex_facts.knowledge_edges
 WHERE dst_fact_id IN (SELECT id FROM _facts)
    OR dst_source_id IN (SELECT source_id FROM _sources);

\echo 'Facts to delete:'
SELECT name, count(*) FROM _facts GROUP BY name ORDER BY 2 DESC, 1;

-- 1. Refuse to strand a knowledge item: every touched item must keep an edge.
DO $$
DECLARE stranded integer;
BEGIN
    SELECT count(DISTINCT e.src_knowledge_id) INTO stranded
      FROM _edges e
     WHERE NOT EXISTS (
           SELECT 1 FROM celex_facts.knowledge_edges k
            WHERE k.src_knowledge_id = e.src_knowledge_id
              AND k.id NOT IN (SELECT id FROM _edges));
    IF stranded > 0 THEN
        RAISE EXCEPTION '% knowledge item(s) would lose their only grounding edge', stranded;
    END IF;
END $$;

-- 2. Backup of every row this script or its cascades remove.
CREATE TEMP TABLE _backup ON COMMIT DROP AS
SELECT 'facts' AS table_name, to_jsonb(t) AS row_data
  FROM celex_facts.facts t WHERE t.id IN (SELECT id FROM _facts)
UNION ALL
SELECT 'fact_ingestion_audit_trail', to_jsonb(t)
  FROM celex_facts.fact_ingestion_audit_trail t WHERE t.id IN (SELECT id FROM _audit)
UNION ALL
SELECT 'fact_evidence', to_jsonb(t)
  FROM celex_facts.fact_evidence t WHERE t.fact_id IN (SELECT id FROM _facts)
UNION ALL
SELECT 'fact2book_checks', to_jsonb(t)
  FROM celex_facts.fact2book_checks t WHERE t.fact_id IN (SELECT id FROM _facts)
UNION ALL
SELECT 'entity_edges', to_jsonb(t)
  FROM celex_facts.entity_edges t WHERE t.source_fact_id IN (SELECT id FROM _facts)
UNION ALL
SELECT 'fact_source_registry', to_jsonb(t)
  FROM celex_facts.fact_source_registry t WHERE t.source_id IN (SELECT source_id FROM _sources)
UNION ALL
SELECT 'fact_source_link', to_jsonb(t)
  FROM celex_facts.fact_source_link t
 WHERE t.fact_id IN (SELECT id FROM _facts) OR t.source_id IN (SELECT source_id FROM _sources)
UNION ALL
SELECT 'knowledge_edges', to_jsonb(t)
  FROM celex_facts.knowledge_edges t WHERE t.id IN (SELECT id FROM _edges);

\echo 'Rows backed up and removed, per table (embeddings excluded):'
SELECT table_name, count(*) FROM _backup GROUP BY 1 ORDER BY 1;

-- \copy interpolates no variables, hence one literal path per mode. Guarded:
-- a re-run must not overwrite the backup with a header-only file.
SELECT count(*) > 0 AS has_rows FROM _backup \gset
SELECT count(*) > 0 AS has_country FROM _facts WHERE name = 'company_country' \gset
SELECT count(*) > 0 AS has_other FROM _facts WHERE name <> 'company_country' \gset
\if :dry_run
  \echo 'dry_run: no backup file written'
\elif :has_other
  \copy (SELECT table_name, row_data FROM _backup) TO 'reports/obsolete_facts_backup_20261229.csv' WITH (FORMAT csv, HEADER)
\elif :has_country
  \copy (SELECT table_name, row_data FROM _backup) TO 'reports/company_country_backup_20261229.csv' WITH (FORMAT csv, HEADER)
\elif :has_rows
  \copy (SELECT table_name, row_data FROM _backup) TO 'reports/obsolete_audit_backup_20261229.csv' WITH (FORMAT csv, HEADER)
\endif

-- 3. Delete. The first two paths are NO ACTION foreign keys and must go first;
--    evidence, book checks, links, embeddings and linked audit rows cascade.
DELETE FROM celex_facts.knowledge_edges WHERE id IN (SELECT id FROM _edges);
DELETE FROM celex_facts.fact_source_link WHERE source_id IN (SELECT source_id FROM _sources);
DELETE FROM celex_facts.facts WHERE id IN (SELECT id FROM _facts);
DELETE FROM celex_facts.fact_ingestion_audit_trail WHERE id IN (SELECT id FROM _audit);

-- 4. Post-condition: abort instead of committing a partial delete.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM celex_facts.facts JOIN _names USING (name)) THEN
        RAISE EXCEPTION 'obsolete facts remain';
    END IF;
END $$;

\if :dry_run
  ROLLBACK;
  \echo 'dry_run: rolled back, nothing deleted'
\else
  COMMIT;
  \echo 'committed'
\endif
