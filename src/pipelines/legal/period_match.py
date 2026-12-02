"""Does the cartel period start with the legal assessment? (fact ``cartel_period_matches_legal_assessment``).

Pure and DB-free: takes the stored ``value_md`` of ``cartel_period`` and
``legal_assessment_period`` (both ``"<start> : <end>"`` at the precision the
decision gives, ``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD``) and compares their
start dates.

A cartel normally runs for years before the Commission's first procedural
step, so a cartel start within ``settings.CARTEL_LEGAL_PERIOD_MATCH_MONTHS``
of the legal assessment start, on either side, is the suspicious case: the
extractor has often taken the same event for both. The answer is ``"True"``
for such an approximate match, ``"False"`` when the starts are at least that
far apart, and ``"NA"`` when either start is missing or unparseable. A partial
date counts from its first day, exactly as the SQL view
``facts_cartel_legal_period_category_vw`` (``partial_date_first_day``) does.
"""

import datetime
import logging
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from config.settings import settings
from pipelines.heideltime.event_dates import parse_partial_date

logger = logging.getLogger(__name__)

_DATE_RANGE_SEPARATOR = " : "

MatchValue = Literal["True", "False", "NA"]


class PeriodMatch(BaseModel):
    """Start-date comparison of a decision's cartel and legal assessment periods.

    Attributes:
        matches: ``"True"`` when the starts lie within the threshold of each
            other, ``"False"`` when they do not, ``"NA"`` when a start is missing.
        start_gap_months: Whole months from the cartel start to the legal
            assessment start (positive: the cartel started earlier), or None
            when a start is missing.
    """

    model_config = ConfigDict(frozen=True)

    matches: MatchValue = Field(description="'True' within the threshold, 'False' beyond it, 'NA' without both starts")
    start_gap_months: int | None = Field(
        default=None, description="Whole months from cartel start to legal start; positive when the cartel started earlier"
    )


def period_start(value_md: str | None) -> datetime.date | None:
    """Return the first day of a stored period's start date.

    Args:
        value_md: Stored period text, e.g. ``"1990 : 1994-05-28"``, ``"NA"``
            or ``"NA : 2000-08-21"``.

    Returns:
        The first calendar day the start covers, or None when the value is
        missing or its start is not a partial ISO date.
    """
    if not value_md:
        return None
    start = parse_partial_date(value_md.split(_DATE_RANGE_SEPARATOR, 1)[0])
    return start.first_day if start else None


def _months_between(earlier: datetime.date, later: datetime.date) -> int:
    """Return the completed months from ``earlier`` to ``later`` (``later >= earlier``).

    Args:
        earlier: Start date.
        later: End date, not before ``earlier``.

    Returns:
        Whole months elapsed, as PostgreSQL ``age()`` counts them.
    """
    months = (later.year - earlier.year) * 12 + later.month - earlier.month
    return months - 1 if later.day < earlier.day else months


def match_periods(cartel_period_md: str | None, legal_period_md: str | None) -> PeriodMatch:
    """Compare the start dates of the cartel and legal assessment periods.

    Args:
        cartel_period_md: Stored ``cartel_period`` value, or None when absent.
        legal_period_md: Stored ``legal_assessment_period`` value, or None.

    Returns:
        The :class:`PeriodMatch`; ``matches`` is ``"NA"`` when either start is
        missing.
    """
    cartel_start = period_start(cartel_period_md)
    legal_start = period_start(legal_period_md)
    if cartel_start is None or legal_start is None:
        return PeriodMatch(matches="NA")
    if cartel_start <= legal_start:
        gap = _months_between(cartel_start, legal_start)
    else:
        gap = -_months_between(legal_start, cartel_start)
    matches: MatchValue = "True" if abs(gap) < settings.CARTEL_LEGAL_PERIOD_MATCH_MONTHS else "False"
    return PeriodMatch(matches=matches, start_gap_months=gap)
