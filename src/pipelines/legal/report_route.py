"""How did the matter reach the Commission? (fact ``report_route``).

Combines the four extracted route facts into the labels of the human case sheet.
The LLM reads the text; which routes count is plain logic and decided here: in the
trial of 20261230 an LLM combination dropped routes that had been found.

Definitions: ``docs/report_route.md``.
"""

import re
from collections.abc import Sequence
from typing import Any

SEPARATOR = ";"
NOT_AVAILABLE = "NA"

_OWN_INITIATIVE = re.compile(r"\bown[\s-]+(?:initiative|motion)\b|\bex[\s-]+officio\b", re.IGNORECASE)
_BLANK = frozenset({"", "na", "n/a", "none"})
_YES = frozenset({"yes", "true"})

Rows = Sequence[dict[str, Any]]


def _text(value: object) -> str:
    """Return a cell as stripped lower-case text; ``None`` is empty."""
    return "" if value is None else str(value).strip().lower()


def filled_rows(rows: Rows) -> list[dict[str, Any]]:
    """Drop rows in which no field holds a value.

    Args:
        rows: Extracted rows.

    Returns:
        The rows with at least one value other than blank or ``NA``.
    """
    return [row for row in rows if any(_text(value) not in _BLANK for value in row.values())]


def combine_routes(
    *, notification: Rows = (), complaint: Rows = (), commission: Rows = (), leniency: Rows = ()
) -> str:
    """Decide the report route from the extracted route rows.

    A notification or complaint counts when one was found. Leniency counts only
    if it triggered the case, so later cooperation is no origin. The Commission
    counts if no other route was found, or beside one if the text itself speaks
    of its own initiative: an inspection after a complaint is not an origin.

    Args:
        notification: Rows of ``report_route_notification``.
        complaint: Rows of ``report_route_complaint``.
        commission: Rows of ``report_route_commission``, with ``basis``.
        leniency: Rows of ``report_route_leniency``, with ``triggered_case``.

    Returns:
        The labels ``Notification``, ``Complaint``, ``Commission`` and
        ``Leniency`` that apply, in this order and joined with ``;``, or ``NA``.
    """
    has_notification = bool(filled_rows(notification))
    has_complaint = bool(filled_rows(complaint))
    has_leniency = any(_text(row.get("triggered_case")) in _YES for row in filled_rows(leniency))
    own_steps = filled_rows(commission)
    explicit = any(_OWN_INITIATIVE.search(_text(row.get("basis"))) for row in own_steps)
    has_commission = explicit or (bool(own_steps) and not (has_notification or has_complaint or has_leniency))
    found = {
        "Notification": has_notification,
        "Complaint": has_complaint,
        "Commission": has_commission,
        "Leniency": has_leniency,
    }
    return SEPARATOR.join(label for label, applies in found.items() if applies) or NOT_AVAILABLE
