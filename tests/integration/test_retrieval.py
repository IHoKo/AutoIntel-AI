from pathlib import Path

from autointel.core.settings import RetrievalConfig
from autointel.documents.revisions import update_superseded
from autointel.ingestion.loader import ingest
from autointel.ingestion.sources import COMMUNICATIONS
from autointel.retrieval.dense import embed_pending, find_pending, search
from autointel.retrieval.passages import update_passages
from autointel.storage.db import Connection
from tests.integration.test_documents import bulletin
from tests.integration.test_other_sources import RULES, load

CONFIG = RetrievalConfig(
    passage_tokens=50, overlap_tokens=5, embedding_model="fake",
    embedding_price_per_million_tokens=0,
)  # fmt: skip
WORDS = ("brake", "engine", "seat")


class FakeEmbedder:
    """Counts a few words, so similar texts get similar vectors."""

    model = "fake"

    def __init__(self) -> None:
        self.texts: list[str] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.texts += texts
        return [[t.lower().count(w) + 0.01 for w in WORDS] + [0.0] * 1533 for t in texts]


def test_index_and_search(conn: Connection, tmp_path: Path) -> None:
    name = "TSBS_RECEIVED_2025-2026.zip"
    rows = [bulletin(1, "Brake noise"), bulletin(2, "Engine stalls"), bulletin(3, "Brake noise")]
    load(conn, COMMUNICATIONS, tmp_path, name, rows)
    embedder = FakeEmbedder()

    assert update_passages(conn, CONFIG)["added"] == 3
    embed_pending(conn, embedder, find_pending(conn, "fake", CONFIG.strategy))
    assert sorted(embedder.texts) == ["Brake noise", "Engine stalls"]
    hits = search(conn, embedder, "engine trouble", CONFIG.strategy, 2)
    assert (hits[0].source_type, hits[0].source_key) == ("communication", "2")

    rows[1] = bulletin(2, "Seat is loose")
    load(conn, COMMUNICATIONS, tmp_path, name, rows)
    assert update_passages(conn, CONFIG) == {"total": 3, "added": 1, "removed": 1}
    pending = find_pending(conn, "fake", CONFIG.strategy)
    assert [item.text for item in pending] == ["Seat is loose"]


def test_superseded_links_survive_reload(conn: Connection, tmp_path: Path) -> None:
    old, new = bulletin(1, "Old"), bulletin(2, "This bulletin supersedes 24-0001.")
    old[3:5], new[3:5] = ["TSB 24-0001", "20240101"], ["TSB 24-0002", "20240601"]
    name = "TSBS_RECEIVED_2025-2026.zip"
    load(conn, COMMUNICATIONS, tmp_path, name, [old, new])
    assert update_superseded(conn) == 1
    conn.commit()
    old[13] = "Old, reworded"
    load(conn, COMMUNICATIONS, tmp_path, name, [old, new])
    assert ingest(conn, COMMUNICATIONS, tmp_path, RULES)["unchanged"] == 2
    row = conn.execute("SELECT * FROM communication_superseded").fetchone()
    assert row == (1, 2, "statement")
