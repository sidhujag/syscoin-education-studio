"""Shared JSON value checks for Studio and independent clients."""
from decimal import Decimal, InvalidOperation
import json
import math


def contains_key(value,keys):
    """Check known credentials in actual decoded JSON and literal JSON escapes."""
    if isinstance(value,str):
        return any(key and any(form in value for form in (key,
            json.dumps(key,ensure_ascii=False)[1:-1],json.dumps(key,ensure_ascii=True)[1:-1])) for key in keys)
    if isinstance(value,dict):
        return any(contains_key(k,keys) or contains_key(v,keys) for k,v in value.items())
    if isinstance(value,(list,tuple)):
        return any(contains_key(v,keys) for v in value)
    return False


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
