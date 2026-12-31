"""Shared scaffolding for the ``oi_dspy`` backend tests."""

from types import ModuleType
from unittest import mock

from config.settings import settings

#: Placeholder for the kb_sql login when the developer's .env has none yet.
#: Engines connect lazily, so importing the backend never dials it.
QA_URL_PLACEHOLDER = "postgresql+psycopg://celex_qa_ro:unused@127.0.0.1:1/unused"


def import_oi_dspy() -> ModuleType:
    """Import ``ui.backend_server.oi_dspy`` even without a QA login configured.

    The backend refuses to start without ``QA_READONLY_DATABASE_URL`` (#337).
    The placeholder is patched in only for the import, so the global setting
    keeps its real value for every other test (the QA integration tests skip
    on an empty value).

    Returns:
        The imported backend module.
    """
    url = settings.QA_READONLY_DATABASE_URL or QA_URL_PLACEHOLDER
    with mock.patch.object(settings, "QA_READONLY_DATABASE_URL", url):
        import ui.backend_server.oi_dspy as oi_dspy
    return oi_dspy
