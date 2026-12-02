-- ---------------------------------------------------------------------------
-- Migration: freeze celex_facts.lei2company_canonical_matches_mv into a table
--
-- pg_dump stores only the matview definition; pg_restore re-runs its lateral
-- trigram KNN (12k company_canonical2alias rows x 3.3M corp_lei rows) and
-- stalls the restore for hours (ISSUES #339).  The result is 1075 rows and has
-- no readers in code, views or functions, so it becomes a frozen table, like
-- lei2company_canonical2alias_matches_tbl before it.
--
-- To rebuild after loading new canonical names, re-run the former defining
-- SELECT (kept below) into the table by hand, outside any restore.
--
--   SELECT DISTINCT ON (c2.company_canonical) c2.company_canonical,
--          c1.legal_name,
--          c1.legal_name::text <-> c2.company_alias AS distance
--     FROM celex_facts.company_canonical2alias c2
--     CROSS JOIN LATERAL (SELECT legal_name FROM celex_facts.corp_lei
--                          ORDER BY legal_name::text <-> c2.company_canonical
--                          LIMIT 3) c1
--    WHERE (c1.legal_name::text <-> c2.company_canonical) < 0.3
--    ORDER BY c2.company_canonical, c1.legal_name::text <-> c2.company_alias;
--
-- Safe to re-run: does nothing once the matview is gone.
-- ---------------------------------------------------------------------------

BEGIN;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_matviews
              WHERE schemaname = 'celex_facts'
                AND matviewname = 'lei2company_canonical_matches_mv') THEN
    CREATE TABLE celex_facts.lei2company_canonical_matches_tbl AS
      SELECT * FROM celex_facts.lei2company_canonical_matches_mv;
    ALTER TABLE celex_facts.lei2company_canonical_matches_tbl OWNER TO celex_facts;
    DROP MATERIALIZED VIEW celex_facts.lei2company_canonical_matches_mv;
  END IF;
END
$$;

COMMIT;
