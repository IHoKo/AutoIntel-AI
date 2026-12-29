"""Decide whether monthly counts really changed, or only moved as counts always do."""

import math
from statistics import mean, variance
from typing import Literal, NamedTuple

WINDOW = 6
# Fewer records than this in both halves together say too little.
MIN_TOTAL = 30
# About 95% confidence.
_Z = 1.96
# An unfinished month is worth a warning when it already has this many times the usual number.
_SURGE = 2.0


class Trend(NamedTuple):
    direction: Literal["rose", "fell", "no clear change", "too few records"]
    before: int
    after: int
    # Set when the unfinished month already stands out: its count and the usual monthly number.
    surge: tuple[int, float] | None


def compare(complete: list[int], unfinished: int | None) -> Trend:
    """Compare the last six complete months with the six before them.

    Complaint counts vary more than pure chance would, so the test uses the spread seen in the
    months themselves (quasi-Poisson) and never assumes less than chance.
    """
    recent = complete[-WINDOW:]
    earlier = complete[-2 * WINDOW : -WINDOW]
    before, after = sum(earlier), sum(recent)
    usual = mean(recent) if recent else 0.0
    surge = None
    if unfinished is not None and unfinished >= MIN_TOTAL and unfinished >= _SURGE * usual:
        surge = (unfinished, usual)
    if len(earlier) < WINDOW or before + after < MIN_TOTAL:
        return Trend("too few records", before, after, surge)
    # Half a record is added so that an empty half does not divide by zero.
    ratio = math.log((after + 0.5) / (before + 0.5))
    spreads = [variance(half) / mean(half) for half in (earlier, recent) if sum(half)]
    error = math.sqrt(max(1.0, mean(spreads)) * (1 / (after + 0.5) + 1 / (before + 0.5)))
    if abs(ratio) < _Z * error:
        return Trend("no clear change", before, after, surge)
    return Trend("rose" if ratio > 0 else "fell", before, after, surge)
