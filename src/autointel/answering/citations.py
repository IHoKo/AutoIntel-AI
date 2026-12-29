"""Check that every quote really appears in the passage it names."""

import re
from typing import NamedTuple

from autointel.answering.draft import Draft

MIN_QUOTE_WORDS = 3
_TYPOGRAPHY = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})


class Quote(NamedTuple):
    passage: int
    text: str


class Claim(NamedTuple):
    text: str
    quotes: list[Quote]


class Checked(NamedTuple):
    claims: list[Claim]
    rejected_claims: int
    rejected_quotes: int


def plain(text: str) -> str:
    """Ignore line breaks and quote styles, which do not change what a source says."""
    return " ".join(text.translate(_TYPOGRAPHY).split())


def appears(quote: str, passage: str) -> bool:
    wanted = plain(quote)
    if len(wanted.split()) < MIN_QUOTE_WORDS:
        return False
    # Refuse a match that cuts a word or number, such as "5 miles" out of "35 miles".
    return bool(re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", plain(passage)))


def check(draft: Draft, passages: list[str]) -> Checked:
    """Drop quotes that are not in their passage, and claims left without any quote."""
    claims = []
    rejected_quotes = 0
    for claim in draft.claims:
        quotes = [
            Quote(item.passage, plain(item.quote))
            for item in claim.evidence
            if 1 <= item.passage <= len(passages)
            and appears(item.quote, passages[item.passage - 1])
        ]
        rejected_quotes += len(claim.evidence) - len(quotes)
        if quotes and claim.text.strip():
            claims.append(Claim(claim.text.strip(), quotes))
    return Checked(claims, len(draft.claims) - len(claims), rejected_quotes)
