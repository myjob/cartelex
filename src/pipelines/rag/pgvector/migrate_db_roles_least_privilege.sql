-- =====================================================================
-- migrate_db_roles_least_privilege.sql -- least-privilege roles (#337)
--
-- Creates the roles of docs/claude/plans/2026-12-05-db-roles-least-privilege-design.md:
--   celex_owner  NOLOGIN, will own schemas celex_facts and rule_facts
--                (ownership moves in migrate_db_roles_ownership.sql)
--   celex_user   application login, member of celex_owner, no superuser
--   celex_qa_ro  kb_sql login: SELECT on the four relations the planner is
--                told about, read-only transactions, 15 s statement timeout
-- and drops the obsolete superuser ai. celex_facts is not touched.
--
-- Safe while batches run: only role and grant catalog changes.
-- Re-runnable: roles are created when absent, attributes and passwords are
-- re-applied, grants are idempotent.
--
-- Apply as celex_facts (superuser), passwords as psql variables -- never
-- literals in this file:
--   psql "${ADMIN_DATABASE_URL/+psycopg/}" -v ON_ERROR_STOP=1 \
--        -v celex_user_pwd="$CELEX_USER_PASSWORD" \
--        -v celex_qa_ro_pwd="$CELEX_QA_RO_PASSWORD" \
--        -f src/pipelines/rag/pgvector/migrate_db_roles_least_privilege.sql
-- then re-run schema_comments.sql (role comments).
-- Verified by src/pipelines/rag/pgvector/tests/test_db_role_layout.py
-- (TestRoleAttributes).
-- =====================================================================

\set ON_ERROR_STOP on
-- Both passwords must be set and non-empty: ALTER ROLE ... PASSWORD ''
-- clears the password (NOTICE only), which would lock the role out on a
-- re-run from a shell that lacks the .env key.
\if :{?celex_user_pwd}
\else
  \set celex_user_pwd ''
\endif
\if :{?celex_qa_ro_pwd}
\else
  \set celex_qa_ro_pwd ''
\endif
SELECT :'celex_user_pwd' = '' AS celex_user_pwd_empty,
       :'celex_qa_ro_pwd' = '' AS celex_qa_ro_pwd_empty \gset
\if :celex_user_pwd_empty
  DO $$ BEGIN RAISE EXCEPTION 'missing or empty psql variable: -v celex_user_pwd=...'; END $$;
\endif
\if :celex_qa_ro_pwd_empty
  DO $$ BEGIN RAISE EXCEPTION 'missing or empty psql variable: -v celex_qa_ro_pwd=...'; END $$;
\endif

BEGIN;

-- 1. Roles (psql variables do not expand inside DO bodies, so the
--    passwords are set by the plain ALTER ROLE statements below).
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'celex_owner') THEN
        CREATE ROLE celex_owner NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'celex_user') THEN
        CREATE ROLE celex_user LOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'celex_qa_ro') THEN
        CREATE ROLE celex_qa_ro LOGIN;
    END IF;
END
$$;

ALTER ROLE celex_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE celex_user LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS INHERIT
    PASSWORD :'celex_user_pwd';
ALTER ROLE celex_qa_ro LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
    PASSWORD :'celex_qa_ro_pwd';

-- 2. The application login acts with the owner's rights (runtime create_all,
--    loader CREATE/DROP/ALTER/TRUNCATE). Revoke once that DDL moves to
--    migrations.
GRANT celex_owner TO celex_user;
GRANT CONNECT, TEMPORARY ON DATABASE :"DBNAME" TO celex_user;
-- Every celex_user session acts as celex_owner, so objects the application
-- creates at runtime are owned by celex_owner like everything else (not by
-- celex_user, out of reach of migrations that SET ROLE celex_owner).
GRANT TEMPORARY ON DATABASE :"DBNAME" TO celex_owner;
ALTER ROLE celex_user SET role = 'celex_owner';

-- 3. QA login: exactly the relations build_kb_schema advertises for kb_sql.
--    The views run with their owner's rights, so no base-table grants.
GRANT CONNECT ON DATABASE :"DBNAME" TO celex_qa_ro;
GRANT USAGE ON SCHEMA celex_facts TO celex_qa_ro;
GRANT SELECT ON
    celex_facts.facts,
    celex_facts.company_case_relations_vw,
    celex_facts.case_provision_relations_vw,
    celex_facts.case_timeline_vw
TO celex_qa_ro;

ALTER ROLE celex_qa_ro SET default_transaction_read_only = on;
ALTER ROLE celex_qa_ro SET statement_timeout = '15s';
ALTER ROLE celex_qa_ro SET search_path = celex_facts, public;

-- 4. Obsolete superuser: owns nothing (checked 2026-12-05). If it ever owns
--    an object, this fails and the whole transaction rolls back.
DROP ROLE IF EXISTS ai;

COMMIT;
