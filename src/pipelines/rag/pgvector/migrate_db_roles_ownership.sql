-- =====================================================================
-- migrate_db_roles_ownership.sql -- move schema ownership to celex_owner (#337)
--
-- Second half of docs/claude/plans/2026-12-05-db-roles-least-privilege-design.md.
-- Requires migrate_db_roles_least_privilege.sql (role celex_owner).
--
-- Moves schemas celex_facts and rule_facts and every table, view,
-- materialized view, sequence, function and type in them (extension members
-- excluded) to celex_owner, so the non-superuser celex_user keeps the
-- runtime DDL it runs today through its membership in celex_owner.
--
-- APPLY ONLY WITH NO BATCH RUNNING. ALTER ... OWNER TO takes an ACCESS
-- EXCLUSIVE lock per object; queued behind a batch transaction it would
-- block every later query on that table. lock_timeout makes a missed session
-- fail this run (rolled back as a whole) instead of stalling the database.
--
-- Re-runnable: only objects not yet owned by celex_owner are touched.
--   psql "${ADMIN_DATABASE_URL/+psycopg/}" -v ON_ERROR_STOP=1 \
--        -f src/pipelines/rag/pgvector/migrate_db_roles_ownership.sql
-- Verified by src/pipelines/rag/pgvector/tests/test_db_role_layout.py
-- (TestOwnership).
-- =====================================================================

\set ON_ERROR_STOP on

BEGIN;
SET LOCAL lock_timeout = '5s';

DO $$
DECLARE
    obj record;
BEGIN
    -- Schemas.
    FOR obj IN
        SELECT nspname FROM pg_namespace
        WHERE nspname IN ('celex_facts', 'rule_facts')
          AND pg_get_userbyid(nspowner) <> 'celex_owner'
    LOOP
        EXECUTE format('ALTER SCHEMA %I OWNER TO celex_owner', obj.nspname);
    END LOOP;

    -- Relations. Sequences owned by a table column (serial / identity) move
    -- with their table and cannot be altered on their own.
    FOR obj IN
        SELECT n.nspname, c.relname,
               CASE c.relkind
                   WHEN 'r' THEN 'TABLE'
                   WHEN 'p' THEN 'TABLE'
                   WHEN 'v' THEN 'VIEW'
                   WHEN 'm' THEN 'MATERIALIZED VIEW'
                   WHEN 'S' THEN 'SEQUENCE'
                   WHEN 'f' THEN 'FOREIGN TABLE'
               END AS kind
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname IN ('celex_facts', 'rule_facts')
          AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
          AND pg_get_userbyid(c.relowner) <> 'celex_owner'
          AND NOT EXISTS (
              SELECT 1 FROM pg_depend d
              WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
                AND d.deptype = 'e')
          AND NOT (c.relkind = 'S' AND EXISTS (
              SELECT 1 FROM pg_depend d
              WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
                AND d.refclassid = 'pg_class'::regclass
                AND d.deptype IN ('a', 'i')))
        ORDER BY c.relkind, c.relname
    LOOP
        EXECUTE format('ALTER %s %I.%I OWNER TO celex_owner',
                       obj.kind, obj.nspname, obj.relname);
    END LOOP;

    -- Functions and procedures.
    FOR obj IN
        SELECT p.oid::regprocedure AS sig,
               CASE p.prokind WHEN 'p' THEN 'PROCEDURE' ELSE 'FUNCTION' END AS kind
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname IN ('celex_facts', 'rule_facts')
          AND pg_get_userbyid(p.proowner) <> 'celex_owner'
          AND NOT EXISTS (
              SELECT 1 FROM pg_depend d
              WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid
                AND d.deptype = 'e')
    LOOP
        EXECUTE format('ALTER %s %s OWNER TO celex_owner', obj.kind, obj.sig);
    END LOOP;

    -- Enum, domain and standalone composite types (a table's row type moves
    -- with the table).
    FOR obj IN
        SELECT t.oid::regtype AS typ,
               CASE t.typtype WHEN 'd' THEN 'DOMAIN' ELSE 'TYPE' END AS kind
        FROM pg_type t
        JOIN pg_namespace n ON n.oid = t.typnamespace
        WHERE n.nspname IN ('celex_facts', 'rule_facts')
          AND t.typtype IN ('e', 'd', 'c')
          AND (t.typrelid = 0
               OR (SELECT relkind FROM pg_class WHERE oid = t.typrelid) = 'c')
          AND pg_get_userbyid(t.typowner) <> 'celex_owner'
          AND NOT EXISTS (
              SELECT 1 FROM pg_depend d
              WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid
                AND d.deptype = 'e')
    LOOP
        EXECUTE format('ALTER %s %s OWNER TO celex_owner', obj.kind, obj.typ);
    END LOOP;
END
$$;

COMMIT;
