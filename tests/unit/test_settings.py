from pathlib import Path

import pytest
from pydantic import ValidationError

from autointel.core.settings import ModelYears, load_scope

SCOPE_FILE = Path(__file__).parents[2] / "config" / "scope.yaml"


@pytest.mark.parametrize(
    ("make", "year", "expected"),
    [
        ("FORD", 2021, True),
        ("chevrolet ", 2025, True),
        ("FORD", 2020, False),
        ("TOYOTA", 2026, False),
        ("HONDA", 2023, False),
    ],
)
def test_scope_includes(make: str, year: int, expected: bool) -> None:
    assert load_scope(SCOPE_FILE).includes(make, year) is expected


def test_model_years_must_be_ordered() -> None:
    with pytest.raises(ValidationError):
        ModelYears(first=2025, last=2021)
