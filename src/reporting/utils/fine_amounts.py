"""Parse the free-text amounts of the ``fines`` fact and total them per decision.

The fact holds one row per company, so jointly liable companies repeat the same
amount. No rule tells a joint fine from two equal fines, hence two totals:
every row added, and each different amount added once.

Parsing is strict: after the currency and scale words are removed only a number
may remain. Anything else has no value, and one unreadable amount blanks the
totals of its decision, because a partial sum would look complete.
"""

import re
import unicodedata
from decimal import Decimal

from pydantic import BaseModel, Field

UNKNOWN_CURRENCY = "unknown"
#: Below this an amount is suspicious: the table header probably said "million".
SMALL_AMOUNT = Decimal(1000)
_NO_FINE = "no_fine_imposed"

_PENALTY = re.compile(r"per day|daily|%|per ?cent")
_PARENTHESES = re.compile(r"\([^)]*\)")
_ALTERNATIVE = re.compile(r"\bor\b|\bthat is\b|\bbeing\b")
# Order matters: "ECU" before the units of account, long names before symbols.
_CURRENCIES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (code, re.compile(pattern)) for code, pattern in (
        ("ECU", r"ecus?(?![a-z])"),
        ("UA", r"(?:european )?units? of account|(?:accounting|billing|invoice) units?|eua(?![a-z])"),
        ("EUR", r"euros?|eur(?![a-z])|€"),
        ("GBP", r"pounds? sterling|gbp|£"),
        ("DEM", r"(?:german|deutsche?) ?marks?|dm(?![a-z])|dem(?![a-z])"),
        ("FRF", r"french francs?|frf|ff(?![a-z])"),
        ("BEF", r"belgian francs?|bef|bfrs?(?![a-z])"),
        ("ITL", r"italian lire|lit(?![a-z])"),
        ("NLG", r"(?:dutch )?guilders?|hfl"),
        ("PLN", r"pln|zloty"),
    )
)
_MILLION = re.compile(r"million|(?<=[\d ])m(?![a-z])")
_GROUPED = re.compile(r"\d+(?:[ ,.]\d{3})+")
_DECIMAL = re.compile(r"(\d+(?:[ ,.]\d{3})*)[.,](\d{1,2})")
_SCALED_DECIMAL = re.compile(r"(\d+(?: \d{3})*)[.,](\d+)")
_SEPARATORS = re.compile(r"[ ,.]")

_WORDS: dict[str, int] = {
    word: number for number, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen".split())
} | {word: number * 10 for number, word in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2)}


class ParsedAmount(BaseModel):
    """One amount string of the ``fines`` fact."""

    value: Decimal | None = Field(default=None, description="Amount in currency units; None when unreadable.")
    currency: str | None = Field(default=None, description="Currency code; None when not stated.")
    is_penalty: bool = Field(default=False, description="Per-day or percentage penalty, not a fine.")


class FineSummary(BaseModel):
    """Fine columns of one decision; field names are the report's column names."""

    min_fine: float | None = Field(default=None, description="Smallest amount above 0.")
    max_fine: float | None = Field(default=None, description="Largest amount.")
    sum_fines_all_rows: float | None = Field(default=None, description="Every company row added.")
    sum_fines_distinct: float | None = Field(default=None, description="Each different amount added once.")
    fines_sums_differ: bool | None = Field(default=None, description="The two totals are not equal.")
    fines_currency: str | None = Field(default=None, description="Currency code or 'unknown'.")
    fines_note: str | None = Field(default=None, description="Why a value is blank or doubtful.")


def _number_words(text: str) -> Decimal | None:
    """Read an English number such as ``fifty thousand``.

    Args:
        text: Lower-case words.

    Returns:
        The number, or None when a word is not a number word.
    """
    total = current = 0
    words = text.replace("-", " ").split()
    for word in words:
        if word in _WORDS:
            current += _WORDS[word]
        elif word == "hundred":
            current = max(current, 1) * 100
        elif word == "thousand":
            total, current = total + max(current, 1) * 1000, 0
        elif word != "and":
            return None
    return Decimal(total + current) if words else None


def _number(text: str, scaled: bool) -> Decimal | None:
    """Read a number with space, comma or dot grouping.

    Args:
        text: The bare number.
        scaled: Whether "million" follows, which makes a comma or dot a decimal sign.

    Returns:
        The number, or None when the text is not one.
    """
    if text.isdecimal():
        return Decimal(text)
    if scaled and (m := _SCALED_DECIMAL.fullmatch(text)):
        return Decimal(f"{m[1].replace(' ', '')}.{m[2]}")
    if _GROUPED.fullmatch(text):
        return Decimal(_SEPARATORS.sub("", text))
    if m := _DECIMAL.fullmatch(text):
        return Decimal(f"{_SEPARATORS.sub('', m[1])}.{m[2]}")
    return _number_words(text)


def parse_amount(text: str) -> ParsedAmount:
    """Parse one amount string; the first stated currency wins.

    Args:
        text: Amount as extracted, e.g. ``"9 000 ECU or 20 000 German marks"``.

    Returns:
        Value, currency and penalty flag; value is None when unreadable.
    """
    folded = unicodedata.normalize("NFKC", text).lower().replace("·", ".")
    if _PENALTY.search(folded):
        return ParsedAmount(is_penalty=True)
    rest = _ALTERNATIVE.split(_PARENTHESES.sub(" ", folded))[0]
    currency = None
    for code, pattern in _CURRENCIES:
        if pattern.search(rest):
            currency, rest = code, pattern.sub(" ", rest)
            break
    rest, millions = _MILLION.subn(" ", rest)
    value = _number(" ".join(rest.split()).strip(" ,."), scaled=bool(millions))
    if value is not None and millions:
        value *= 1_000_000
    return ParsedAmount(value=value, currency=currency)


def summarise_fines(rows: list[dict]) -> FineSummary:
    """Total the ``fines`` rows of one decision.

    Args:
        rows: The fact's ``value_json`` rows.

    Returns:
        The fine columns. All values are None for an empty fact (it can mean
        "not found"); a stored no-fine row gives 0 with no minimum.
    """
    if not rows:
        return FineSummary()
    if any(row.get("fine_status") == _NO_FINE for row in rows):
        return FineSummary(max_fine=0, sum_fines_all_rows=0, sum_fines_distinct=0,
                           fines_sums_differ=False, fines_note="no fine imposed")

    amounts = [str(row.get("amount") or "").strip() for row in rows]
    parsed = [(text, parse_amount(text)) for text in amounts]
    fines = [(text, p) for text, p in parsed if not p.is_penalty]
    notes: list[str] = []
    if penalties := [text for text, p in parsed if p.is_penalty]:
        notes.append("penalty excluded: " + " | ".join(dict.fromkeys(penalties)))
    if unreadable := [text or "(no amount)" for text, p in fines if p.value is None]:
        notes.append("no totals, unreadable amount: " + " | ".join(dict.fromkeys(unreadable)))
    # A zero is a zero in any currency, so it never causes a mix.
    stated = {p.currency for _, p in fines if p.value}
    codes = sorted(c for c in stated if c)
    if len(codes) > 1:
        notes.append("no totals, mixed currencies: " + ", ".join(codes))
    if unreadable or len(codes) > 1 or not fines:
        return FineSummary(fines_note="; ".join(notes))

    values = [p.value for _, p in fines if p.value is not None]
    positive = [v for v in values if v > 0]
    if codes and None in stated:
        notes.append(f"currency missing on some rows, {codes[0]} assumed")
    if any(v < SMALL_AMOUNT for v in positive):
        notes.append(f"unit missing? amount below {SMALL_AMOUNT}")
    total, distinct = sum(values), sum(set(values))
    return FineSummary(
        min_fine=min(positive, default=None), max_fine=max(values),
        sum_fines_all_rows=total, sum_fines_distinct=distinct, fines_sums_differ=total != distinct,
        fines_currency=codes[0] if codes else UNKNOWN_CURRENCY, fines_note="; ".join(notes) or None,
    )
