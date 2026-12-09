# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Strict JSON primitives for untrusted device responses."""
from math import isfinite

MAX_NUMBER_CHARS = 64


def _reject_constant(_):
    raise ValueError("Invalid wire JSON number")


def _integer(token):
    if len(token) > MAX_NUMBER_CHARS:
        raise ValueError("Invalid wire JSON number")
    return int(token)


def _float(token):
    if len(token) > MAX_NUMBER_CHARS:
        raise ValueError("Invalid wire JSON number")
    value = float(token)
    mantissa = token.lower().split('e')[0]
    if not isfinite(value) or (value == 0 and any(c in '123456789' for c in mantissa)):
        raise ValueError("Invalid wire JSON number")
    return value


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate wire JSON key")
        result[key] = value
    return result


def _check_depth(text, limit):
    depth, quoted, escaped = 0, False, False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            if depth > limit:
                raise ValueError("Wire JSON exceeds maximum depth")
        elif char in ']}':
            depth -= 1
