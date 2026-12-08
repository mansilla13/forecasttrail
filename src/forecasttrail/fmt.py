"""One rounding rule for every number ForecastTrail shows (CLI demo, viewer shots; app.js has
the twin `roundHalfAway`): half away from zero, floor(|x| * 10^d + 0.5) / 10^d with the sign of x.
Not Python's round() or format(), which round halves to even (round(2.5) == 2)."""

from __future__ import annotations

import math


def round_half_away(x: float, digits: int = 0) -> float:
    """x rounded to `digits` decimals, halves away from zero (same float steps as app.js)."""
    f = 10**digits
    return math.copysign(math.floor(abs(x) * f + 0.5), x) / f


def fixed(x: float, digits: int, *, sign: bool = False, sep: bool = False) -> str:
    """x rounded by round_half_away, shown with `digits` decimals; `sign` forces +/-, `sep` adds
    thousands separators."""
    spec = f"{'+' if sign else ''}{',' if sep else ''}.{digits}f"
    return format(round_half_away(x, digits), spec)
