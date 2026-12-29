import pytest

from autointel.analytics.trend import compare


@pytest.mark.parametrize(
    ("months", "direction"),
    [
        ([20] * 6 + [40] * 6, "rose"),
        ([40] * 6 + [20] * 6, "fell"),
        ([20, 21, 19, 22, 18, 20, 21, 20, 22, 19, 23, 20], "no clear change"),
        # The same totals as the first case, but the rise comes from one wild month.
        ([20] * 6 + [10, 10, 10, 10, 10, 190], "no clear change"),
        ([1] * 12, "too few records"),
        ([50] * 8, "too few records"),
        ([0] * 6 + [30] * 6, "rose"),
        ([], "too few records"),
    ],
)
def test_direction(months: list[int], direction: str) -> None:
    assert compare(months, None).direction == direction


def test_unfinished_month_is_flagged_but_not_used() -> None:
    trend = compare([40] * 12, 632)
    assert trend.direction == "no clear change"
    assert trend.surge == (632, 40)
    assert compare([40] * 12, 60).surge is None
    assert compare([1] * 12, 9).surge is None
