"""
canonical.py — sérialisation canonique et empreintes du paquet de cas.

L'empreinte d'une section du paquet est le SHA-256 de sa forme canonique :
clés triées, aucun espace, nombres écrits comme `JSON.stringify` les écrit en
JavaScript. Cette dernière règle permet au front (Vitest) de recalculer
exactement la même empreinte que Python, quel que soit le formatage du fichier
sur disque (indentation, fins de ligne CRLF sous Windows ou LF ailleurs).
"""

from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal
from typing import Any


def _js_number(value: float | int) -> str:
    """Écrit un nombre comme `JSON.stringify` (ECMAScript Number::toString)."""
    if isinstance(value, bool):  # bool est un int en Python : refusé ici.
        raise TypeError("booléen inattendu à la place d'un nombre")
    if isinstance(value, int):
        return str(value)
    if not math.isfinite(value):
        raise ValueError(f"nombre non fini interdit dans le paquet : {value}")
    if value == 0:
        return "0"
    if value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    shortest = repr(value)  # plus courte représentation aller-retour, comme JS
    digits = Decimal(shortest)
    magnitude = abs(value)
    if 1e-6 <= magnitude < 1e21:
        text = format(digits, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text
    # Notation exponentielle JS : « 1.5e-7 », « 2e+21 ».
    mantissa, _, exponent = f"{digits:e}".partition("e")
    if "." in mantissa:
        mantissa = mantissa.rstrip("0").rstrip(".")
    exp = int(exponent)
    return f"{mantissa}e{'+' if exp > 0 else '-'}{abs(exp)}"


def canonical_json(obj: Any) -> str:
    """Forme canonique compatible JavaScript (clés triées, séparateurs fixes)."""
    if obj is None:
        return "null"
    if obj is True:
        return "true"
    if obj is False:
        return "false"
    if isinstance(obj, (int, float)):
        return _js_number(obj)
    if isinstance(obj, str):
        return json.dumps(obj, ensure_ascii=False)
    if isinstance(obj, (list, tuple)):
        return "[" + ",".join(canonical_json(v) for v in obj) + "]"
    if isinstance(obj, dict):
        items = sorted(obj.items(), key=lambda kv: kv[0])
        return "{" + ",".join(
            json.dumps(str(k), ensure_ascii=False) + ":" + canonical_json(v) for k, v in items
        ) + "}"
    raise TypeError(f"type non sérialisable dans le paquet : {type(obj).__name__}")


def sha256_canonical(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def dump_pretty(obj: Any) -> str:
    """Écriture disque déterministe : indentation 2, clés triées, LF final."""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
