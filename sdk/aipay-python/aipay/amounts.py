"""Amounts are exact decimal text, never floats.

AIPAY sends amounts twice: ``amount`` (human units, a **string**) and
``amountBaseUnits`` (an integer string). The pair exists because binary floating
point cannot represent ``0.1`` and cannot hold 18 decimals; a ledger built on
``float`` loses cents quietly. This module therefore:

* rejects ``float`` outright instead of converting it,
* parses with :class:`decimal.Decimal` and never uses the process-wide context,
* refuses to invent precision the asset does not have (``0.0000004`` USDC, 6
  decimals, is an error and not ``0.00``).

The arithmetic is done on ``Decimal.as_tuple()``, so a 30-digit amount is exact
regardless of ``decimal.getcontext()``.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Union

from .errors import AmountError

__all__ = [
    "AmountLike",
    "parse_amount",
    "to_base_units",
    "from_base_units",
    "format_amount",
    "amount_matches",
]

# A plain, unsigned decimal literal. Scientific notation is rejected on purpose:
# `1E+2` is the shape a bug produces when a number was restarted through float.
_PLAIN_DECIMAL = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")

AmountLike = Union[str, int, Decimal]

MAX_DECIMALS = 36


def _check_decimals(decimals: int) -> int:
    if isinstance(decimals, bool) or not isinstance(decimals, int):
        raise AmountError(f"decimals must be an int, got {type(decimals).__name__}")
    if not 0 <= decimals <= MAX_DECIMALS:
        raise AmountError(f"decimals must be between 0 and {MAX_DECIMALS}, got {decimals}")
    return decimals


def parse_amount(value: AmountLike, *, field: str = "amount") -> Decimal:
    """Parse a human-unit amount into an exact :class:`~decimal.Decimal`.

    Accepts ``str``, ``int`` and ``Decimal``. A ``float`` is rejected with an
    explanation instead of being converted: by the time the caller has a float,
    the amount is already wrong for chains with 18 decimals.
    """
    if isinstance(value, bool):
        raise AmountError(f"{field} must be an amount, got a bool")
    if isinstance(value, float):
        raise AmountError(
            f"{field} must be the decimal string the API sent (got float {value!r}); "
            "convert with Decimal(str(x)) only if the text is genuinely unavailable"
        )
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise AmountError(f"{field} is empty")
        if not _PLAIN_DECIMAL.match(text):
            raise AmountError(f"{field} {value!r} is not a plain non-negative decimal string")
        amount = Decimal(text)
    else:
        raise AmountError(f"{field} must be str, int or Decimal, got {type(value).__name__}")

    if not amount.is_finite():
        raise AmountError(f"{field} {value!r} is not finite")
    if amount < 0:
        raise AmountError(f"{field} {value!r} is negative")
    return amount


def _decimal_units(amount: Decimal) -> tuple[int, int]:
    """Return ``(digits_as_int, exponent)`` so the value is ``digits * 10**exp``."""
    sign, digits, exponent = amount.as_tuple()
    assert sign == 0, "parse_amount rejects negative values"
    digits_int = int("".join(str(d) for d in digits)) if digits else 0
    return digits_int, exponent


def to_base_units(value: AmountLike, decimals: int, *, field: str = "amount") -> int:
    """Convert a human-unit amount into integer base units, exactly.

    Raises :class:`AmountError` when the value carries more decimal places than
    the asset supports. There is no rounding mode here on purpose: a caller who
    wants to round must say so in its own code and record that it did.
    """
    decimals = _check_decimals(decimals)
    digits, exponent = _decimal_units(parse_amount(value, field=field))
    if digits == 0:
        return 0
    shift = exponent + decimals
    if shift >= 0:
        return digits * 10**shift
    drop = -shift
    scale = 10**drop
    if digits % scale:
        raise AmountError(
            f"{field} {value!r} has more than {decimals} decimal places; "
            "it cannot be represented in base units without rounding"
        )
    return digits // scale


def _base_units_int(units: Union[int, str], field: str) -> int:
    if isinstance(units, bool):
        raise AmountError(f"{field} must be an integer, got a bool")
    if isinstance(units, float):
        raise AmountError(f"{field} must be integer base units, got float {units!r}")
    if isinstance(units, str):
        text = units.strip()
        if not re.match(r"^[0-9]+$", text or ""):
            raise AmountError(f"{field} {units!r} is not a non-negative integer string")
        value = int(text)
    elif isinstance(units, int):
        value = units
    else:
        raise AmountError(f"{field} must be int or str, got {type(units).__name__}")
    if value < 0:
        raise AmountError(f"{field} {value} is negative")
    return value


def from_base_units(units: Union[int, str], decimals: int, *, field: str = "base units") -> Decimal:
    """Convert integer base units into an exact human-unit :class:`Decimal`."""
    decimals = _check_decimals(decimals)
    value = _base_units_int(units, field)
    if decimals == 0:
        return Decimal(value)
    text = str(value).rjust(decimals + 1, "0")
    return Decimal(f"{text[:-decimals]}.{text[-decimals:]}")


def _plain(amount: Decimal) -> str:
    """Render a Decimal without an exponent (``Decimal('1E+2')`` -> ``'100'``)."""
    if amount.is_zero():
        return "0"
    digits, exponent = _decimal_units(amount)
    text = str(digits)
    if exponent >= 0:
        return text + "0" * exponent
    point = len(text) + exponent
    if point > 0:
        return f"{text[:point]}.{text[point:]}"
    return "0." + "0" * (-point) + text


def format_amount(value: AmountLike, decimals: Union[int, None] = None, *, trim: bool = False) -> str:
    """Format an amount as plain decimal text with no exponent.

    With ``decimals`` the value is validated against that asset's precision and
    printed with exactly that many places (``format_amount("12.5", 18)`` →
    ``"12.500000000000000000"``). ``trim=True`` removes trailing zeros but never
    the integer part.
    """
    amount = parse_amount(value)
    text = _plain(from_base_units(to_base_units(amount, decimals), decimals)) if decimals is not None else _plain(amount)
    if decimals is not None and not trim:
        if decimals == 0 or "." in text:
            return text
        return f"{text}.{'0' * decimals}"
    if trim and "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def amount_matches(value: AmountLike, base_units: Union[int, str], decimals: int) -> bool:
    """True when two spellings of the same amount agree exactly."""
    return to_base_units(value, decimals) == _base_units_int(base_units, "base units")
