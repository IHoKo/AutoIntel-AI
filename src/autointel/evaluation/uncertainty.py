"""How far a score could be off because only a few questions were asked."""

import math
from typing import NamedTuple

import numpy as np

_Z = 1.96
_DRAWS = 10_000


class Range(NamedTuple):
    """A 95% interval."""

    low: float
    high: float


def proportion(count: int, total: int) -> Range:
    """Wilson interval, which stays sensible for small sets and for 0% or 100%."""
    if not total:
        return Range(0.0, 1.0)
    share, z2 = count / total, _Z**2
    middle = (share + z2 / (2 * total)) / (1 + z2 / total)
    spread = share * (1 - share) / total + z2 / (4 * total**2)
    half = _Z * math.sqrt(spread) / (1 + z2 / total)
    return Range(max(0.0, middle - half), min(1.0, middle + half))


def difference(before: list[bool], after: list[bool]) -> Range:
    """Bootstrap interval for the change in share, on the same questions for both methods."""
    change = np.array(after, dtype=float) - np.array(before, dtype=float)
    return _interval(change[_draws(len(change))].mean(axis=1))


def grouped(counts: list[tuple[int, int]]) -> Range:
    """Bootstrap interval for a share whose parts come in groups.

    Claims in one answer tend to be right or wrong together, so whole answers are drawn.
    """
    right, total = np.array([pair for pair in counts if pair[1]], dtype=float).T
    drawn = _draws(len(total))
    return _interval(right[drawn].sum(axis=1) / total[drawn].sum(axis=1))


def _draws(size: int) -> np.ndarray:
    # A fixed seed, so the same run always shows the same interval.
    return np.random.default_rng(0).integers(0, size, (_DRAWS, size))


def _interval(values: np.ndarray) -> Range:
    low, high = np.percentile(values, [2.5, 97.5])
    return Range(float(low), float(high))
