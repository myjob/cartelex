"""Deterministic "no fine imposed" decision for the ``fines`` fact.

Pure and DB-free. An empty ``fines`` extraction used to mean two things: the
decision imposes no fine, or the model missed it. The report could not tell
them apart. :func:`decide_no_fine` settles the first case from evidence only:

- ``case_commission_infringement`` is stored as False: no infringement, so no
  fine (basis ``no_infringement``);
- the extraction is empty and the decision text holds no fine wording
  (``settings.FINE_WORDING_REGEX``): basis ``no_fine_wording``.

Everything else is left to the extraction; an empty value then means "not
found". The model never decides "no fine imposed".
"""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class NoFineBasis(StrEnum):
    """Why a decision is recorded as imposing no fine."""

    NO_INFRINGEMENT = "no_infringement"
    NO_FINE_WORDING = "no_fine_wording"


class NoFineImposed(BaseModel):
    """The single ``fines`` row stored when a decision imposes no fine.

    It carries no ``company`` key, so the entity graph creates no edge or
    node from it.
    """

    fine_status: Literal["no_fine_imposed"] = Field(
        default="no_fine_imposed", description="Marks the row as an explicit no-fine value."
    )
    basis: NoFineBasis = Field(description="The evidence the no-fine value rests on.")


def infringement_is_false(value_md: str | None) -> bool:
    """Tell whether a stored ``case_commission_infringement`` value is False.

    Args:
        value_md: The stored value; may be None, ``"NA"`` or malformed.

    Returns:
        True only for ``"false"`` after trimming and case folding.
    """
    return value_md is not None and value_md.strip().casefold() == "false"


def decide_no_fine(
    infringement_value: str | None, extraction_empty: bool, has_fine_wording: bool
) -> NoFineImposed | None:
    """Decide from evidence whether a decision imposes no fine.

    Args:
        infringement_value: Stored ``case_commission_infringement`` value.
        extraction_empty: Whether the fines extraction returned no usable row.
        has_fine_wording: Whether the decision text matches
            ``settings.FINE_WORDING_REGEX``.

    Returns:
        The no-fine row, or None when the evidence does not settle it.
    """
    if infringement_is_false(infringement_value):
        return NoFineImposed(basis=NoFineBasis.NO_INFRINGEMENT)
    if extraction_empty and not has_fine_wording:
        return NoFineImposed(basis=NoFineBasis.NO_FINE_WORDING)
    return None
