import pytest

from autointel.answering.citations import appears, check
from autointel.answering.draft import Draft

PASSAGE = "The brake\npedal went to the floor at 35 miles per hour. Dealer said “no fault found”."


@pytest.mark.parametrize(
    ("quote", "found"),
    [
        ("brake pedal went to the floor", True),
        ('Dealer said "no fault found"', True),
        ("5 miles per hour", False),
        ("the flo", False),
        ("went to the flo", False),
        ("brake pedal ... 35 miles per hour", False),
        ("brake pedal went to the ground", False),
        ("the floor", False),
        ("", False),
    ],
)
def test_quote_must_appear_whole(quote: str, found: bool) -> None:
    assert appears(quote, PASSAGE) is found


def test_unsupported_claims_are_removed() -> None:
    good = {"passage": 1, "quote": "went to the floor"}
    invented = {"passage": 1, "quote": "the engine caught fire"}
    unknown = {"passage": 9, "quote": "went to the floor"}
    zero = {"passage": 0, "quote": "went to the floor"}
    draft = Draft.model_validate(
        {
            "claims": [
                {"text": "Kept, with one quote", "evidence": [good, invented]},
                {"text": "Removed", "evidence": [invented, unknown, zero]},
                {"text": "Removed too", "evidence": []},
            ],
            "missing": "",
        }
    )
    checked = check(draft, [PASSAGE])
    assert [(c.text, len(c.quotes)) for c in checked.claims] == [("Kept, with one quote", 1)]
    assert (checked.rejected_claims, checked.rejected_quotes) == (2, 4)
