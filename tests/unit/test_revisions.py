from datetime import date

import pytest

from autointel.documents.revisions import Bulletin, family, find_superseded, stated_families


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("T-SB-0035-24", "T-SB-0035-24"),
        ("T-SB-0035-24 Rev2", "T-SB-0035-24"),
        ("T-SB-0078-21 Rev", "T-SB-0078-21"),
        ("T-TT-0516-18_Rev", "T-TT-0516-18"),
        ("TSB004321Rev2", "T-SB-0043-21"),
        ("PIT4261H", "PIT4261"),
        ("09-06-04-026Z", "09-06-04-026"),
        ("16NA222", "16-NA-222"),
        ("TSB 25-2413 v2", "TSB 25-2413"),
        ("24B48", None),
        ("SSM 53236", None),
        ("23TC01 TI", None),
    ],
)
def test_family(number: str, expected: str | None) -> None:
    assert family(number) == expected


def test_stated_families() -> None:
    assert stated_families("This bulletin supersedes 22-2254. Reason") == {"TSB 22-2254"}
    assert stated_families("This article supersedes TSB 22-2095 to") == {"TSB 22-2095"}
    text = "contained in this bulletin supersedes Service Bulletin No. T-SB-0066-20."
    assert stated_families(text) == {"T-SB-0066-20"}
    assert not stated_families("This publication does not supersede any information")


def bulletin(key: int, number: str, day: int, text: str = "", make: str = "FORD") -> Bulletin:
    return Bulletin(key, frozenset({make}), number, date(2024, 1, day), text)


def test_find_superseded_follows_chains() -> None:
    found = find_superseded(
        [
            bulletin(1, "TSB 21-0001", 1),
            bulletin(2, "TSB 22-0002", 2, "This bulletin supersedes 21-0001."),
            bulletin(3, "TSB 23-0003", 3, "This bulletin supersedes 22-0002."),
            bulletin(4, "PIT4261", 1, make="CHEVROLET"),
            bulletin(5, "PIT4261A", 2, make="CHEVROLET"),
            bulletin(6, "PIT4261A", 2, make="CHEVROLET"),
        ]
    )
    assert found == {1: (3, "statement"), 2: (3, "statement"), 4: (6, "number")}


def test_same_day_and_other_makes_are_not_superseded() -> None:
    same_day = [bulletin(1, "TSB 21-0001", 1), bulletin(2, "TSB 21-0001", 1)]
    other_make = bulletin(3, "TSB 21-0001", 5, make="TOYOTA")
    assert find_superseded([*same_day, other_make]) == {}
