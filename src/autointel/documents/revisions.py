"""Find communications that a newer one replaces.

Toyota adds "Rev", GM changes a final letter or reissues the same number, and Ford states which
bulletin is superseded. Numbers outside these patterns are left alone, because letters about one
campaign often share a number without replacing each other.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date

from autointel.storage.db import Connection

_TOYOTA = re.compile(r"T-?(SB|TT)-?(\d{4})-?(\d{2})(?:[ _]?REV\s?\d*)?")
_GM_LETTER = re.compile(r"(PI[A-Z]?\d{4}|\d{2}-\d{2}-\d{2,3}-\d{3})[A-Z]?")
_GM_NA = re.compile(r"(\d{2})-?NA-?(\d{3})")
_FORD = re.compile(r"(?:TSB )?(\d{2}-\d{4})(?: V\d)?")
_STATEMENT = re.compile(
    r"\b(?:bulletin|article|TSB)\s+supersedes\s+"
    r"(?:TSB|service\s+bulletin(?:\s+no\.)?)?\s*(T-SB-\d{4}-\d{2}|\d{2}-\d{4})\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Bulletin:
    nhtsa_id: int
    makes: frozenset[str]
    number: str
    issued: date
    text: str


def family(number: str) -> str | None:
    """Return the bulletin number without its revision, or None if it has no such form."""
    number = " ".join(number.upper().split())
    if match := _TOYOTA.fullmatch(number):
        return f"T-{match[1]}-{match[2]}-{match[3]}"
    if match := _GM_LETTER.fullmatch(number):
        return match[1]
    if match := _GM_NA.fullmatch(number):
        return f"{match[1]}-NA-{match[2]}"
    if match := _FORD.fullmatch(number):
        return f"TSB {match[1]}"
    return None


def stated_families(text: str) -> set[str]:
    return {name for found in _STATEMENT.findall(text) if (name := family(found))}


def find_superseded(bulletins: Iterable[Bulletin]) -> dict[int, tuple[int, str]]:
    """Map each outdated communication to the newest replacement and the reason."""
    families: dict[tuple[str, str], list[Bulletin]] = defaultdict(list)
    everything = list(bulletins)
    for bulletin in everything:
        name = family(bulletin.number)
        for make in bulletin.makes if name else ():
            families[make, str(name)].append(bulletin)

    found: dict[int, tuple[Bulletin, str]] = {}

    def note(old: Bulletin, new: Bulletin, basis: str) -> None:
        current = found.get(old.nhtsa_id)
        if old.issued < new.issued and (current is None or current[0].issued < new.issued):
            found[old.nhtsa_id] = (new, basis)

    for members in families.values():
        newest = max(members, key=lambda b: (b.issued, b.nhtsa_id))
        for member in members:
            note(member, newest, "number")
    for bulletin in everything:
        for name in stated_families(bulletin.text):
            for make in bulletin.makes:
                for old in families.get((make, name), ()):
                    note(old, bulletin, "statement")
    return {old: (_latest(new.nhtsa_id, found), basis) for old, (new, basis) in found.items()}


def _latest(number: int, found: Mapping[int, tuple[Bulletin, str]]) -> int:
    """Follow a chain of replacements. Dates always increase, so it ends."""
    while number in found:
        number = found[number][0].nhtsa_id
    return number


def update_superseded(conn: Connection) -> int:
    rows = conn.execute("""
        SELECT c.nhtsa_id, array_agg(DISTINCT v.make), c.document_number, c.communication_date,
            c.summary || ' ' || coalesce((
                SELECT string_agg(p.text, ' ')
                FROM document d JOIN document_page p USING (document_id)
                WHERE d.nhtsa_id = c.nhtsa_id AND p.page_number = 1), '')
        FROM communication c
        JOIN communication_vehicle USING (nhtsa_id) JOIN vehicle v USING (vehicle_id)
        WHERE c.document_number IS NOT NULL AND c.communication_date IS NOT NULL
        GROUP BY c.nhtsa_id
    """)
    found = find_superseded(Bulletin(r[0], frozenset(r[1]), *r[2:]) for r in rows)
    conn.execute("DELETE FROM communication_superseded")
    with conn.cursor() as cur, cur.copy("COPY communication_superseded FROM STDIN") as copy:
        for old, (new, basis) in found.items():
            copy.write_row((old, new, basis))
    return len(found)
