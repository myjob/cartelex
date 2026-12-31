"""Enforcement tests for the least-privilege role layout (live database, #337).

The live classes read the cluster catalog through ``settings.DATABASE_URL`` and
stay red until the owner applies the migrations::

    migrate_db_roles_least_privilege.sql  -> TestRoleAttributes
    migrate_db_roles_ownership.sql        -> TestOwnership

``TestQaRelationsMatchPlannerSchema`` needs no database: it keeps the QA grant
list and the relations advertised to the planner in step.
"""

import re
import unittest

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from config.settings import settings
from pipelines.agent_dspy.retrieval_dispatch import build_kb_schema
from pipelines.rag.pgvector.session import make_engine

#: Relations ``celex_qa_ro`` may read: exactly what ``build_kb_schema`` advertises.
QA_RELATIONS: frozenset[str] = frozenset(
    {
        "celex_facts.facts",
        "celex_facts.company_case_relations_vw",
        "celex_facts.case_provision_relations_vw",
        "celex_facts.case_timeline_vw",
    }
)

#: Relations the planner prose names but routes away from ``kb_sql``:
#: knowledge_items -> knowledge_search, entity_edges -> graph_search,
#: legal_provisions -> named only as a join to avoid. Not granted to QA.
NOT_KB_SQL_RELATIONS: frozenset[str] = frozenset(
    {
        "celex_facts.knowledge_items",
        "celex_facts.entity_edges",
        "celex_facts.legal_provisions",
    }
)

#: Schemas whose objects belong to ``celex_owner``.
MANAGED_SCHEMAS: tuple[str, ...] = ("celex_facts", "rule_facts")

APP_ROLES: tuple[str, ...] = ("celex_owner", "celex_user", "celex_qa_ro")

_ADVERTISED_RELATION = re.compile(r"\bcelex_facts\.(\w+)")


def _live_engine():
    """Return an engine on ``settings.DATABASE_URL`` or ``None`` if unreachable.

    Returns:
        A SQLAlchemy engine, or ``None`` when no connection can be opened.
    """
    engine = make_engine(settings.DATABASE_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError:
        return None
    return engine


class TestQaRelationsMatchPlannerSchema(unittest.TestCase):
    """The QA grant list equals the relations the planner is told about."""

    def test_qa_relations_match_planner_schema(self) -> None:
        """Every relation the planner may query with SQL is granted, and no other.

        A relation newly named in the planner prose fails here until it is
        either added to QA_RELATIONS (and granted) or to NOT_KB_SQL_RELATIONS.
        """
        schema_text = build_kb_schema(graph_enabled=True, traversal_enabled=True)
        advertised = {
            f"celex_facts.{name}" for name in _ADVERTISED_RELATION.findall(schema_text)
        }
        self.assertEqual(advertised - NOT_KB_SQL_RELATIONS, set(QA_RELATIONS))


class _LiveCatalogTest(unittest.TestCase):
    """Base class: one shared engine, skipped when the database is unreachable."""

    engine = None

    @classmethod
    def setUpClass(cls) -> None:
        """Open the shared engine or skip the class."""
        cls.engine = _live_engine()
        if cls.engine is None:
            raise unittest.SkipTest("database unreachable via settings.DATABASE_URL")

    def _rows(self, sql: str, **params) -> list:
        """Run a catalog query and return all rows.

        Args:
            sql: Query text with ``:name`` bind parameters.
            **params: Bind values.

        Returns:
            The result rows.
        """
        with self.engine.connect() as conn:
            return conn.execute(text(sql), params).fetchall()


class TestRoleAttributes(_LiveCatalogTest):
    """Roles exist with the attributes and grants of the design (migration 1)."""

    def test_new_roles_exist(self) -> None:
        """The owner role cannot log in; the two app roles can."""
        rows = dict(
            self._rows(
                "SELECT rolname, rolcanlogin FROM pg_roles WHERE rolname = ANY(:r)",
                r=list(APP_ROLES),
            )
        )
        self.assertEqual(
            rows, {"celex_owner": False, "celex_user": True, "celex_qa_ro": True}
        )

    def test_no_app_role_is_superuser(self) -> None:
        """No app role is superuser, bypasses RLS or creates roles/databases."""
        rows = self._rows(
            "SELECT rolname FROM pg_roles WHERE rolname = ANY(:r) AND "
            "(rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb)",
            r=list(APP_ROLES),
        )
        self.assertEqual(rows, [])

    def test_user_is_member_of_owner(self) -> None:
        """``celex_user`` inherits the owner role's rights."""
        rows = self._rows(
            "SELECT pg_has_role('celex_user', 'celex_owner', 'MEMBER') "
            "FROM pg_roles WHERE rolname = 'celex_owner'"
        )
        self.assertEqual(rows, [(True,)])

    def test_user_sessions_act_as_owner(self) -> None:
        """``celex_user`` sessions start as ``celex_owner``.

        Without it, tables the application creates at runtime (create_all,
        loader CREATE TABLE) would be owned by celex_user, out of reach of
        migrations that SET ROLE celex_owner.
        """
        rows = self._rows(
            "SELECT unnest(setconfig) FROM pg_db_role_setting "
            "WHERE setrole = (SELECT oid FROM pg_roles WHERE rolname = 'celex_user')"
        )
        self.assertIn("role=celex_owner", {r[0] for r in rows})

    def test_ai_dropped(self) -> None:
        """The obsolete superuser ``ai`` is gone."""
        self.assertEqual(self._rows("SELECT 1 FROM pg_roles WHERE rolname = 'ai'"), [])

    def test_qa_role_settings(self) -> None:
        """``celex_qa_ro`` defaults to read-only, a 15 s timeout and the project path."""
        rows = self._rows(
            "SELECT unnest(setconfig) FROM pg_db_role_setting "
            "WHERE setrole = (SELECT oid FROM pg_roles WHERE rolname = 'celex_qa_ro')"
        )
        settings_seen = {r[0] for r in rows}
        self.assertTrue(
            {
                "default_transaction_read_only=on",
                "statement_timeout=15s",
                "search_path=celex_facts, public",
            }
            <= settings_seen,
            settings_seen,
        )

    def test_qa_reads_exactly_advertised_relations(self) -> None:
        """``celex_qa_ro`` can SELECT the advertised relations and nothing else."""
        rows = self._rows(
            "SELECT n.nspname || '.' || c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = ANY(:s) AND c.relkind IN ('r','v','m','p','f') "
            "AND has_table_privilege('celex_qa_ro', c.oid, 'SELECT')",
            s=list(MANAGED_SCHEMAS),
        )
        self.assertEqual({r[0] for r in rows}, set(QA_RELATIONS))


class TestOwnership(_LiveCatalogTest):
    """Every managed object belongs to ``celex_owner`` (migration 2)."""

    def test_managed_schemas_owned_by_owner_role(self) -> None:
        """Both managed schemas are owned by ``celex_owner``."""
        rows = self._rows(
            "SELECT nspname, pg_get_userbyid(nspowner) FROM pg_namespace "
            "WHERE nspname = ANY(:s)",
            s=list(MANAGED_SCHEMAS),
        )
        self.assertEqual(
            dict(rows), {schema: "celex_owner" for schema in MANAGED_SCHEMAS}
        )

    def test_every_relation_owned_by_owner_role(self) -> None:
        """No table, view, matview, sequence or foreign table has another owner."""
        rows = self._rows(
            "SELECT n.nspname || '.' || c.relname || ' (' || "
            "pg_get_userbyid(c.relowner) || ')' FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = ANY(:s) AND c.relkind IN ('r','v','m','S','p','f') "
            "AND pg_get_userbyid(c.relowner) <> 'celex_owner' "
            "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = "
            "'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e') "
            "ORDER BY 1",
            s=list(MANAGED_SCHEMAS),
        )
        self.assertEqual([r[0] for r in rows], [])

    def test_every_function_owned_by_owner_role(self) -> None:
        """No function outside an extension has another owner."""
        rows = self._rows(
            "SELECT p.oid::regprocedure::text || ' (' || "
            "pg_get_userbyid(p.proowner) || ')' FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = ANY(:s) "
            "AND pg_get_userbyid(p.proowner) <> 'celex_owner' "
            "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = "
            "'pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e') "
            "ORDER BY 1",
            s=list(MANAGED_SCHEMAS),
        )
        self.assertEqual([r[0] for r in rows], [])

    def test_every_type_owned_by_owner_role(self) -> None:
        """No enum, domain or standalone composite type has another owner."""
        rows = self._rows(
            "SELECT t.oid::regtype::text || ' (' || "
            "pg_get_userbyid(t.typowner) || ')' FROM pg_type t "
            "JOIN pg_namespace n ON n.oid = t.typnamespace "
            "WHERE n.nspname = ANY(:s) AND t.typtype IN ('e','d','c') "
            "AND (t.typrelid = 0 OR (SELECT relkind FROM pg_class "
            "WHERE oid = t.typrelid) = 'c') "
            "AND pg_get_userbyid(t.typowner) <> 'celex_owner' "
            "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = "
            "'pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e') "
            "ORDER BY 1",
            s=list(MANAGED_SCHEMAS),
        )
        self.assertEqual([r[0] for r in rows], [])


if __name__ == "__main__":
    unittest.main()
