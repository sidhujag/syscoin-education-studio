"""Shared JSON value checks for Studio and independent clients."""
from decimal import Decimal, InvalidOperation
import math


def unique(pairs):
    """Reject ambiguous objects instead of silently choosing a value."""
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Repeated JSON field.")
    return obj


def number(token):
    """Preserve exact IDs and refuse decimals the wire would round."""
    number = float(token)
    if not math.isfinite(number):
        raise ValueError
    try:
        exact = Decimal(token)
    except InvalidOperation:
        raise ValueError from None
    # Beyond the safe integer range, even a binary-exact float can be
    # serialized with different decimal digits. Send the original integer.
    if abs(number) >= 2**53 and exact == exact.to_integral_value():
        return int(exact)
    if Decimal(str(number)) != exact:
        raise ValueError
    return number
