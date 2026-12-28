"""Choose a balanced set of communications to download."""

import hashlib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from autointel.storage.db import Connection

Model = tuple[str, str]


@dataclass(frozen=True)
class Candidate:
    nhtsa_id: int
    year: int
    content: tuple[str | None, str]  # document number and summary; repeats are resubmissions
    models: frozenset[Model]
    systems: frozenset[str]


def load_candidates(
    conn: Connection, min_model_complaints: int
) -> tuple[list[Candidate], dict[int, str]]:
    """Return communications about commonly reported models, and those already tried."""
    rows = conn.execute(
        """
        WITH common AS (
            SELECT make, model FROM complaint JOIN vehicle USING (vehicle_id)
            GROUP BY make, model HAVING count(*) >= %s
        )
        SELECT c.nhtsa_id, extract(year FROM c.added_date)::int, c.document_number, c.summary,
            array_agg(DISTINCT v.make || chr(9) || v.model), array_agg(DISTINCT p.system)
        FROM communication c
        JOIN communication_vehicle USING (nhtsa_id)
        JOIN vehicle v USING (vehicle_id)
        JOIN common USING (make, model)
        JOIN component p USING (component)
        GROUP BY c.nhtsa_id
        """,
        (min_model_complaints,),
    )
    candidates = []
    for nhtsa_id, year, number, summary, models, systems in rows:
        pairs = frozenset((make, model) for make, model in (m.split("\t") for m in models))
        candidates.append(Candidate(nhtsa_id, year, (number, summary), pairs, frozenset(systems)))
    tried = {row[0]: row[1] for row in conn.execute("SELECT nhtsa_id, status FROM document")}
    return candidates, tried


def choose(
    candidates: Iterable[Candidate], tried: dict[int, str], target: int, seed: int
) -> list[Candidate]:
    """Pick enough documents to reach the target, always filling the least covered gap.

    Each step takes the make with the fewest documents, then its least covered model, then the
    communication whose component system is least covered for that make.
    """
    makes: Counter[str] = Counter()
    models: Counter[Model] = Counter()
    systems: Counter[tuple[str, str]] = Counter()
    used: set[tuple[str | None, str]] = set()
    pool: dict[Model, list[Candidate]] = {}

    def cover(candidate: Candidate) -> None:
        used.add(candidate.content)
        models.update(candidate.models)
        for make in {make for make, _ in candidate.models}:
            makes[make] += 1
            systems.update((make, system) for system in candidate.systems)

    def order(candidate: Candidate) -> str:
        return hashlib.sha256(f"{seed}:{candidate.nhtsa_id}".encode()).hexdigest()

    for candidate in sorted(candidates, key=order):
        if candidate.nhtsa_id not in tried:
            for model in candidate.models:
                pool.setdefault(model, []).append(candidate)
        elif tried[candidate.nhtsa_id] == "downloaded":
            cover(candidate)

    chosen: list[Candidate] = []
    missing = target - sum(status == "downloaded" for status in tried.values())
    while len(chosen) < missing and pool:
        model = min(pool, key=lambda m: (makes[m[0]], models[m], m))
        pool[model] = [c for c in pool[model] if c.content not in used]
        if not pool[model]:
            del pool[model]
            continue
        make = model[0]
        best = min(pool[model], key=lambda c: min(systems[make, s] for s in c.systems))
        cover(best)
        chosen.append(best)
    return chosen
