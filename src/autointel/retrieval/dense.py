"""Embed passages and find the ones closest to a question."""

from collections.abc import Callable, Collection, Iterator
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from typing import NamedTuple

from autointel.llm.embeddings import Embedder
from autointel.storage.db import Connection

BATCH_PASSAGES = 256
BATCH_TOKENS = 100_000
WORKERS = 4


class Hit(NamedTuple):
    passage_id: int
    source_type: str
    source_key: str
    page_number: int | None
    text: str
    similarity: float


class Pending(NamedTuple):
    content_hash: str
    text: str
    tokens: int


def find_pending(conn: Connection, model: str, strategy: str) -> list[Pending]:
    """Return each distinct text that has no vector for this model yet."""
    rows = conn.execute(
        "SELECT DISTINCT ON (content_hash) content_hash, text, token_count FROM passage p"
        " WHERE strategy = %s AND NOT EXISTS (SELECT FROM embedding e"
        " WHERE e.model = %s AND e.content_hash = p.content_hash) ORDER BY content_hash",
        (strategy, model),
    )
    return [Pending(*row) for row in rows]


def _batches(pending: list[Pending]) -> Iterator[list[Pending]]:
    batch: list[Pending] = []
    tokens = 0
    for item in pending:
        if batch and (len(batch) == BATCH_PASSAGES or tokens + item.tokens > BATCH_TOKENS):
            yield batch
            batch, tokens = [], 0
        batch.append(item)
        tokens += item.tokens
    if batch:
        yield batch


def _literal(vector: list[float]) -> str:
    return "[" + ",".join(map(str, vector)) + "]"


def embed_pending(
    conn: Connection,
    embedder: Embedder,
    pending: list[Pending],
    report: Callable[[int], None] = lambda _: None,
) -> int:
    """Embed the pending texts, saving after every few batches so a stop loses little."""
    done = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for group in batched(_batches(pending), WORKERS):
            results = pool.map(lambda batch: embedder.embed([p.text for p in batch]), group)
            for batch, vectors in zip(group, results, strict=True):
                with conn.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO embedding (model, content_hash, embedding)"
                        " VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                        [
                            (embedder.model, item.content_hash, _literal(vector))
                            for item, vector in zip(batch, vectors, strict=True)
                        ],
                    )
                done += len(batch)
            conn.commit()
            report(done)
    return done


def nearest(
    conn: Connection,
    vector: list[float],
    model: str,
    strategy: str,
    limit: int,
    allowed: Collection[int] | None = None,
) -> list[Hit]:
    """Compare a vector with every allowed passage, exactly."""
    only = "" if allowed is None else "AND passage_id = ANY(%(allowed)s)"
    rows = conn.execute(
        f"""
        SELECT passage_id, source_type, source_key, page_number, text,
            1 - (embedding <=> %(vector)s::vector) AS similarity
        FROM passage JOIN embedding USING (content_hash)
        WHERE model = %(model)s AND strategy = %(strategy)s {only}
        ORDER BY embedding <=> %(vector)s::vector, passage_id
        LIMIT %(limit)s
        """,
        {
            "vector": _literal(vector),
            "model": model,
            "strategy": strategy,
            "limit": limit,
            "allowed": list(allowed or ()),
        },
    )
    return [Hit(*row) for row in rows]


def search(
    conn: Connection, embedder: Embedder, question: str, strategy: str, limit: int
) -> list[Hit]:
    """Baseline retrieval: the closest passages, with no filter or preference."""
    return nearest(conn, embedder.embed([question])[0], embedder.model, strategy, limit)
