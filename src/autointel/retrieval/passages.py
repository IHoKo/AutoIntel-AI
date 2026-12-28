"""Split source text into passages and keep the passage table in step with it."""

import hashlib
import re
from collections import Counter
from collections.abc import Iterator
from functools import cache
from typing import NamedTuple

import tiktoken

from autointel.core.settings import RetrievalConfig
from autointel.storage.db import Connection

_WORD = re.compile(r"\S+")

# A communication is represented by its PDF when there is one, otherwise by NHTSA's summary.
_SOURCES = """
    SELECT 'document', d.nhtsa_id::text, p.page_number, p.text
    FROM document d JOIN document_page p USING (document_id)
    UNION ALL
    SELECT 'communication', c.nhtsa_id::text, NULL, c.summary FROM communication c
    WHERE NOT EXISTS (
        SELECT FROM document d JOIN document_page p USING (document_id)
        WHERE d.nhtsa_id = c.nhtsa_id AND p.text <> '')
    UNION ALL
    SELECT 'recall', campaign_number, NULL, concat_ws(E'\\n', defect, consequence, remedy)
    FROM recall
    UNION ALL
    SELECT 'investigation', action_number, NULL, subject || E'\\n' || summary FROM investigation
    UNION ALL
    SELECT 'complaint', odi_number::text, NULL, narrative FROM complaint
"""


class Key(NamedTuple):
    source_type: str
    source_key: str
    page_number: int | None
    ordinal: int


class Piece(NamedTuple):
    text: str
    tokens: int


@cache
def _encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding("cl100k_base")


@cache
def _tokens(word: str) -> int:
    """Count tokens as the word appears in running text, where the space belongs to the word."""
    return len(_encoding().encode_ordinary(" " + word))


def split(text: str, size: int, overlap: int) -> Iterator[Piece]:
    """Yield passages of about `size` tokens. Each is an exact substring of the text."""
    words = [(m.start(), m.end(), _tokens(m[0])) for m in _WORD.finditer(text)]
    start = 0
    while start < len(words):
        end, total = start, 0
        while end < len(words) and (end == start or total + words[end][2] <= size):
            total += words[end][2]
            end += 1
        yield Piece(text[words[start][0] : words[end - 1][1]], total)
        if end == len(words):
            return
        back, shared = end, 0
        while back - 1 > start and shared + words[back - 1][2] <= overlap:
            back -= 1
            shared += words[back][2]
        start = back


def update_passages(conn: Connection, config: RetrievalConfig) -> Counter[str]:
    """Add, replace or remove only the passages whose text changed."""
    wanted: dict[Key, tuple[Piece, str]] = {}
    for source_type, source_key, page, text in conn.execute(_SOURCES.encode()):
        pieces = split(text, config.passage_tokens, config.overlap_tokens)
        for ordinal, piece in enumerate(pieces):
            digest = hashlib.sha256(piece.text.encode()).hexdigest()
            wanted[Key(source_type, source_key, page, ordinal)] = (piece, digest)
    existing = {
        Key(*row[3:]): (row[0], (row[1], row[2]))
        for row in conn.execute(
            "SELECT passage_id, content_hash, token_count,"
            " source_type, source_key, page_number, ordinal"
            " FROM passage WHERE strategy = %s",
            (config.strategy,),
        )
    }
    current = {key: (digest, piece.tokens) for key, (piece, digest) in wanted.items()}
    stale = [found[0] for key, found in existing.items() if current.get(key) != found[1]]
    new = [key for key in wanted if key not in existing or existing[key][1] != current[key]]
    conn.execute("DELETE FROM passage WHERE passage_id = ANY(%s)", (stale,))
    with (
        conn.cursor() as cur,
        cur.copy(
            "COPY passage (source_type, source_key, page_number, ordinal,"
            " strategy, text, token_count, content_hash) FROM STDIN"
        ) as copy,
    ):
        for key in new:
            piece, digest = wanted[key]
            copy.write_row((*key, config.strategy, piece.text, piece.tokens, digest))
    return Counter(total=len(wanted), added=len(new), removed=len(stale))
