"""Improved search: vehicle filter, meaning plus keywords, official and newer sources first."""

import re
from collections import Counter, defaultdict
from copy import copy
from pathlib import Path

from autointel.core.settings import HybridConfig, RetrievalConfig
from autointel.llm.embeddings import Embedder
from autointel.retrieval.dense import Hit, nearest
from autointel.retrieval.keywords import KeywordIndex, load
from autointel.retrieval.rerank import Reranker
from autointel.retrieval.sources import describe
from autointel.retrieval.vehicles import Vehicle, VehicleFinder, VehicleWords, load_vehicles
from autointel.storage.db import Connection

# Characters of the vehicle list shown to the reranker, so a long one cannot hide the text.
_VEHICLE_TEXT = 200

_ASKS_OWNERS = re.compile(
    r"\b(?:owners?|drivers?|complain\w*|customers?|people)\b.*"
    r"\b(?:say\w*|said|report\w*|complain\w*|experienc\w*|describ\w*|mention\w*)\b"
    r"|\b(?:owner|driver)s? (?:experiences?|complaints?|reports?)\b"
    r"|\bcomplaints? (?:about|on|for)\b",
    re.IGNORECASE,
)

_FOR_VEHICLES = """
    SELECT 'complaint', odi_number::text FROM complaint WHERE vehicle_id = ANY(%(ids)s)
    UNION SELECT 'recall', campaign_number FROM recall_vehicle WHERE vehicle_id = ANY(%(ids)s)
    UNION SELECT 'investigation', action_number FROM investigation_vehicle
        WHERE vehicle_id = ANY(%(ids)s)
    UNION SELECT kind, nhtsa_id::text FROM communication_vehicle,
        (VALUES ('document'), ('communication')) AS kinds (kind) WHERE vehicle_id = ANY(%(ids)s)
"""


def asks_owners(question: str) -> bool:
    return bool(_ASKS_OWNERS.search(question))


def _weight(question: str, config: HybridConfig) -> float:
    return 1 / config.official_weight if asks_owners(question) else config.official_weight


def allowed_passages(
    conn: Connection,
    question: str,
    vehicles: list[Vehicle],
    strategy: str,
    prefer_newer: bool,
) -> dict[int, str]:
    """Return the passages worth searching, each with its source type.

    An outdated bulletin is left out only when its replacement can be found instead: it covers a
    vehicle asked about, and is not a bare summary standing in for a full document.
    """
    where = f"AND (source_type, source_key) IN ({_FOR_VEHICLES})" if vehicles else ""
    rows = conn.execute(
        f"SELECT passage_id, source_type, source_key FROM passage WHERE strategy = %(s)s {where}",
        {"s": strategy, "ids": [v.vehicle_id for v in vehicles]},
    ).fetchall()
    if not prefer_newer:
        return {passage_id: kind for passage_id, kind, _ in rows}
    kinds = {key: kind for _, kind, key in rows if kind in ("document", "communication")}
    outdated = {
        str(old)
        for old, new, number in conn.execute(
            "SELECT s.nhtsa_id, s.superseded_by, c.document_number"
            " FROM communication_superseded s JOIN communication c USING (nhtsa_id)"
        )
        if (kinds.get(str(new)) == "document" or kinds.get(str(new)) == kinds.get(str(old)))
        and not _names(question, number)
    }
    return {
        passage_id: kind
        for passage_id, kind, key in rows
        if kind not in ("document", "communication") or key not in outdated
    }


def _names(question: str, number: str | None) -> bool:
    """Tell whether the question asks for this exact bulletin number."""
    core = re.sub(r"^TSB ", "", (number or "").upper())
    return len(core) >= 6 and core in question.upper()


def fuse(rankings: list[tuple[list[int], float]], constant: int) -> dict[int, float]:
    """Weighted Reciprocal Rank Fusion: positions count, so scores need no shared scale."""
    scores: dict[int, float] = defaultdict(float)
    for ranking, weight in rankings:
        for rank, passage_id in enumerate(ranking, start=1):
            scores[passage_id] += weight / (constant + rank)
    return scores


def search(
    conn: Connection,
    question: str,
    vector: list[float],
    vehicles: list[Vehicle],
    keywords: KeywordIndex,
    model: str,
    strategy: str,
    config: HybridConfig,
    limit: int,
) -> list[Hit]:
    allowed = allowed_passages(
        conn, question, vehicles if config.vehicle_filter else [], strategy, config.prefer_newer
    )
    weight = _weight(question, config)
    pools = [(set(allowed), 1.0)]
    if config.prefer_official:
        complaints = {i for i, kind in allowed.items() if kind == "complaint"}
        pools = [(set(allowed) - complaints, weight), (complaints, 1.0)]

    hits: dict[int, Hit] = {}
    rankings = []
    for pool, pool_weight in pools:
        close = nearest(conn, vector, model, strategy, config.candidates, pool)
        hits |= {hit.passage_id: hit for hit in close}
        rankings.append(([hit.passage_id for hit in close], pool_weight))
        if config.keywords:
            found = keywords.search(question, pool, config.candidates)
            rankings.append((found, pool_weight))
    scores = fuse(rankings, config.rank_constant)
    if missing := set(scores) - set(hits):
        found_by_keyword = nearest(conn, vector, model, strategy, len(missing), missing)
        hits |= {hit.passage_id: hit for hit in found_by_keyword}

    chosen: list[Hit] = []
    per_source: Counter[tuple[str, str]] = Counter()
    texts: set[str] = set()
    for hit in sorted(hits.values(), key=lambda h: (-scores[h.passage_id], h.passage_id)):
        source = (hit.source_type, hit.source_key)
        if per_source[source] == config.max_per_source or hit.text in texts:
            continue
        chosen.append(hit)
        per_source[source] += 1
        texts.add(hit.text)
        if len(chosen) == limit:
            break
    return chosen


def blend(hits: list[Hit], relevance: list[float], constant: int, official: float) -> list[Hit]:
    """Merge the search order with the reranker's order.

    Both are taken within official sources and within complaints, so the reranker improves each
    group without letting complaints push the official sources down again.
    """
    scores: dict[int, float] = {}
    for complaints in (False, True):
        group = [i for i, hit in enumerate(hits) if (hit.source_type == "complaint") == complaints]
        reranked = sorted(group, key=lambda i: -relevance[i])
        scores |= fuse([(group, 1.0), (reranked, 1.0)], constant)
        for i in group:
            scores[i] *= 1.0 if complaints else official
    return [hits[i] for i in sorted(scores, key=lambda i: (-scores[i], i))]


class HybridSearch:
    """Everything the improved search needs, loaded once and used for many questions."""

    def __init__(
        self,
        conn: Connection,
        embedder: Embedder,
        config: RetrievalConfig,
        words: VehicleWords,
        index_dir: Path,
        reranker: Reranker | None = None,
    ) -> None:
        self._conn = conn
        self._embedder = embedder
        self._config = config
        self._finder = VehicleFinder(load_vehicles(conn), words)
        self._keywords = load(conn, config.strategy, index_dir)
        self._reranker = reranker

    def using(self, conn: Connection) -> "HybridSearch":
        """Return the same search on another connection, sharing everything already loaded."""
        other = copy(self)
        other._conn = conn
        return other

    def vehicles(self, question: str) -> list[Vehicle]:
        return self._finder.find(question)

    def search(self, question: str, limit: int) -> list[Hit]:
        if self._reranker is None:
            return self._first(question, limit)
        hits = self._first(question, max(limit, self._config.rerank.candidates))
        texts = []
        for hit in hits:
            source = describe(self._conn, hit)
            texts.append(f"{source.title}. {source.vehicles[:_VEHICLE_TEXT]}. {hit.text}")
        relevance = self._reranker.score(question, texts)
        hybrid = self._config.hybrid
        return blend(hits, relevance, hybrid.rank_constant, _weight(question, hybrid))[:limit]

    def _first(self, question: str, limit: int) -> list[Hit]:
        return search(
            self._conn,
            question,
            self._embedder.embed([question])[0],
            self.vehicles(question),
            self._keywords,
            self._embedder.model,
            self._config.strategy,
            self._config.hybrid,
            limit,
        )
