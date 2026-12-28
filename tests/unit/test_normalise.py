from datetime import date

import pytest

from autointel.ingestion.normalise import (
    canonical_model,
    mask_personal_data,
    parse_date,
    split_component,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("redundant SIENNA", "SIENNA"), ("F53", "F-53"), ("F-150", "F-150"), (" Edge ", "EDGE")],
)
def test_canonical_model(raw: str, expected: str) -> None:
    assert canonical_model("FORD", raw, {"FORD": {"F53": "F-53"}}) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("call 555-010-1234 now", "call [PHONE] now"),
        ("call (555) 010-1234", "call [PHONE]"),
        ("mail a.b@example.com.", "mail [EMAIL]."),
        ("vin 1FTFW1E50MFA00000 ok", "vin [VIN] ok"),
        ("vin 1ftfw1e50mfa00000", "vin [VIN]"),
        ("recall 21V-123 at 45,000 miles", "recall 21V-123 at 45,000 miles"),
        ("uncharacteristics of it", "uncharacteristics of it"),
    ],
)
def test_mask_personal_data(text: str, expected: str) -> None:
    assert mask_personal_data(text) == expected


def test_parse_date() -> None:
    assert parse_date("20240229") == date(2024, 2, 29)
    assert parse_date("20230229") is None
    assert parse_date("") is None


def test_split_component() -> None:
    assert split_component("STRUCTURE:BODY:DOOR ") == (
        "STRUCTURE:BODY:DOOR",
        "STRUCTURE",
        "BODY:DOOR",
    )
    assert split_component("ENGINE") == ("ENGINE", "ENGINE", None)
