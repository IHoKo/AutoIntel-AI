from pathlib import Path

from autointel.core.settings import HybridConfig, RerankConfig, RetrievalConfig
from autointel.documents.revisions import update_superseded
from autointel.ingestion.loader import ingest
from autointel.ingestion.sources import COMMUNICATIONS
from autointel.retrieval.dense import Hit, embed_pending, find_pending, search
from autointel.retrieval.hybrid import HybridSearch
from autointel.retrieval.passages import update_passages
from autointel.retrieval.vehicles import load_vehicle_words
from autointel.storage.db import Connection
from tests.integration.test_documents import bulletin
from tests.integration.test_other_sources import RULES, load

HYBRID = HybridConfig(
    vehicle_filter=True, keywords=True, prefer_newer=True, prefer_official=True,
    official_weight=1.1, candidates=50, rank_constant=60, max_per_source=2,
)  # fmt: skip
CONFIG = RetrievalConfig(
    passage_tokens=50, overlap_tokens=5, embedding_model="fake",
    embedding_price_per_million_tokens=0, hybrid=HYBRID,
    rerank=RerankConfig(
        enabled=False, model='x', revision='x', files={}, candidates=3, max_tokens=9, threads=1
    ),
)  # fmt: skip
WORDING = load_vehicle_words(Path(__file__).parents[2] / "config/vehicle_words.yaml")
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


def open_search(conn: Connection, folder: Path, **changes: object) -> HybridSearch:
    embedder = FakeEmbedder()
    update_superseded(conn)
    update_passages(conn, CONFIG)
    embed_pending(conn, embedder, find_pending(conn, "fake", CONFIG.strategy))
    config = CONFIG.model_copy(update={"hybrid": HYBRID.model_copy(update=changes)})
    return HybridSearch(conn, embedder, config, WORDING, folder)


def keys(hits: list[Hit]) -> list[str]:
    return [hit.source_key for hit in hits]


def test_older_bulletin_is_hidden_unless_named(conn: Connection, tmp_path: Path) -> None:
    old, new = bulletin(1, "Brake noise"), bulletin(2, "This bulletin supersedes 24-0001. Brake")
    old[3:5], new[3:5] = ["TSB 24-0001", "20240101"], ["TSB 24-0002", "20240601"]
    load(conn, COMMUNICATIONS, tmp_path, "TSBS_RECEIVED_2025-2026.zip", [old, new])
    hybrid = open_search(conn, tmp_path)
    assert keys(hybrid.search("brake", 5)) == ["2"]
    assert "1" in keys(hybrid.search("What does 24-0001 say about the brake?", 5))
    assert set(keys(open_search(conn, tmp_path, prefer_newer=False).search("brake", 5))) == {
        "1", "2",
    }  # fmt: skip


def test_exact_code_is_found_and_index_follows_changes(conn: Connection, tmp_path: Path) -> None:
    name = "TSBS_RECEIVED_2025-2026.zip"
    rows = [bulletin(1, "Engine light"), bulletin(2, "Code P07E5"), bulletin(3, "Engine idle")]
    load(conn, COMMUNICATIONS, tmp_path, name, rows)
    assert keys(open_search(conn, tmp_path).search("P07E5", 5))[0] == "2"
    rows[0] = bulletin(1, "Code P0999")
    load(conn, COMMUNICATIONS, tmp_path, name, rows)
    assert keys(open_search(conn, tmp_path).search("P0999", 1)) == ["1"]


def test_complaints_do_not_crowd_out_official_sources(conn: Connection, tmp_path: Path) -> None:
    name = "TSBS_RECEIVED_2025-2026.zip"
    load(conn, COMMUNICATIONS, tmp_path, name, [bulletin(1, "Seat and brake update")])
    conn.execute("""
        INSERT INTO complaint SELECT n, (SELECT min(vehicle_id) FROM vehicle), 'x',
            'brake brake ' || n, NULL, '2024-01-01', NULL, false, false, 0, 0, NULL, NULL, NULL,
            'hash', (SELECT min(run_id) FROM ingestion_run) FROM generate_series(1, 9) n
    """)
    hybrid = open_search(conn, tmp_path, candidates=3)
    assert hybrid.search("brake", 3)[0].source_type == "communication"
    assert hybrid.search("What do owners say about the brake?", 3)[0].source_type == "complaint"
    without = open_search(conn, tmp_path, candidates=3, prefer_official=False)
    assert {hit.source_type for hit in without.search("brake", 3)} == {"complaint"}


def test_vehicle_filter(conn: Connection, tmp_path: Path) -> None:
    load(conn, COMMUNICATIONS, tmp_path, "TSBS_RECEIVED_2025-2026.zip", [bulletin(1, "Brake")])
    conn.execute("INSERT INTO vehicle (make, model, model_year) VALUES ('TOYOTA', 'TACOMA', 2024)")
    hybrid = open_search(conn, tmp_path)
    assert hybrid.search("Tacoma brake", 5) == []
    assert keys(hybrid.search("Honda brake", 5)) == ["1"]


class FakeReranker:
    def score(self, question: str, passages: list[str]) -> list[float]:
        return [float(text.count("best")) for text in passages]


def test_reranker_moves_the_best_match_up(conn: Connection, tmp_path: Path) -> None:
    rows = [bulletin(1, "Brake brake"), bulletin(2, "Brake seat"), bulletin(3, "Brake seat best")]
    load(conn, COMMUNICATIONS, tmp_path, "TSBS_RECEIVED_2025-2026.zip", rows)
    plain = open_search(conn, tmp_path)
    assert keys(plain.search("brake", 3))[0] == "1"
    reranked = HybridSearch(conn, FakeEmbedder(), CONFIG, WORDING, tmp_path, FakeReranker())
    assert keys(reranked.search("brake", 3)).index("3") < keys(plain.search("brake", 3)).index("3")
    assert len(reranked.search("brake", 1)) == 1
