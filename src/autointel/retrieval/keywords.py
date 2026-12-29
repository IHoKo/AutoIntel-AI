"""Keyword search with BM25, for codes, numbers and exact terms that vectors blur."""

import json
import re
import shutil
from collections.abc import Collection
from pathlib import Path

import bm25s
import numpy as np
import Stemmer

from autointel.storage.db import Connection

# Keeps 6.2l, 24-2182 and t-sb-0058-23 together. Their parts are added as separate terms.
_TERM = re.compile(r"[a-z0-9]+(?:[-.][a-z0-9]+)*")
_CAMPAIGN = re.compile(r"\b(\d{2}[vetc])-?(\d{3})(?:-?000)?\b")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "should",
        "so",
        "that",
        "the",
        "their",
        "there",
        "they",
        "this",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    ]
)
_FORMAT = 1


def terms(text: str, stemmer: Stemmer.Stemmer) -> list[str]:
    found = []
    for term in _TERM.findall(_CAMPAIGN.sub(r"\1\2", text.lower())):
        found.append(term)
        if "-" in term:
            found += [part for part in term.split("-") if len(part) > 1]
    return [str(word) for word in stemmer.stemWords([w for w in found if w not in _STOP])]


def _fingerprint(conn: Connection, strategy: str) -> list[int]:
    row = conn.execute(
        "SELECT count(*), coalesce(max(passage_id), 0) FROM passage WHERE strategy = %s",
        (strategy,),
    ).fetchone()
    assert row is not None
    return [_FORMAT, *row]


class KeywordIndex:
    def __init__(self, model: bm25s.BM25, passage_ids: list[int]) -> None:
        self._model = model
        self._ids = np.array(passage_ids, dtype=np.int64)
        self._stemmer = Stemmer.Stemmer("english")

    def search(self, question: str, allowed: Collection[int] | None, limit: int) -> list[int]:
        """Return passage ids, best first. Passages sharing no term are left out."""
        known = [t for t in terms(question, self._stemmer) if t in self._model.vocab_dict]
        if not known:
            return []
        scores = self._model.get_scores(known)
        if allowed is not None:
            scores = np.where(np.isin(self._ids, list(allowed)), scores, 0)
        order = np.lexsort((self._ids, -scores))[:limit]
        return [int(self._ids[i]) for i in order if scores[i] > 0]


def build(conn: Connection, strategy: str, folder: Path) -> KeywordIndex:
    """Index every passage together with its bulletin or campaign number."""
    fingerprint = _fingerprint(conn, strategy)
    stemmer = Stemmer.Stemmer("english")
    ids, corpus = [], []
    for passage_id, text in conn.execute(
        """
        SELECT passage_id, concat_ws(' ', coalesce(c.document_number, p.source_key), p.text)
        FROM passage p LEFT JOIN communication c
            ON p.source_type IN ('document', 'communication') AND c.nhtsa_id::text = p.source_key
        WHERE strategy = %s ORDER BY passage_id
        """,
        (strategy,),
    ):
        ids.append(passage_id)
        corpus.append(terms(text, stemmer))
    if not any(corpus):
        raise LookupError("there are no passages to index")
    model = bm25s.BM25()
    model.index(corpus, show_progress=False)
    target = folder / f"bm25-{strategy}"
    shutil.rmtree(target, ignore_errors=True)
    model.save(target)
    (target / "passages.json").write_text(json.dumps({"fingerprint": fingerprint, "ids": ids}))
    return KeywordIndex(model, ids)


def load(conn: Connection, strategy: str, folder: Path) -> KeywordIndex:
    """Open the saved index, rebuilding it when the passages have changed."""
    target = folder / f"bm25-{strategy}"
    saved = target / "passages.json"
    if saved.exists():
        content = json.loads(saved.read_text())
        if content["fingerprint"] == _fingerprint(conn, strategy):
            return KeywordIndex(bm25s.BM25.load(target), content["ids"])
    return build(conn, strategy, folder)
