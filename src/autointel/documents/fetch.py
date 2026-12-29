"""Download communication PDFs from NHTSA.

The address pattern was observed, not documented; see docs/data-check.md.
"""

import hashlib
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import httpx

from autointel.core.settings import DocumentConfig
from autointel.documents.revisions import update_superseded
from autointel.documents.select import Candidate, choose, load_candidates
from autointel.storage.db import Connection

BASE_URL = "https://static.nhtsa.gov/odi/tsbs"
SUFFIXES = ("0001", "9999", "0002")
ATTEMPTS = 3
MAX_ROUNDS = 5


class FetchError(Exception):
    """A temporary problem. The document stays eligible for the next run."""


@dataclass
class Fetched:
    status: str
    url: str | None = None
    file_name: str | None = None
    sha256: str | None = None
    byte_size: int | None = None
    error: str | None = None


class Pace:
    """Spread requests from all workers evenly over time."""

    def __init__(self, per_second: float) -> None:
        self._gap = 1 / per_second
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self._gap
        time.sleep(start - now)


def _get(client: httpx.Client, url: str, pace: Pace, max_bytes: int) -> bytes | None:
    """Return the body, or None when the file does not exist."""
    problem = ""
    for attempt in range(ATTEMPTS):
        if attempt:
            time.sleep(2**attempt)
        pace.wait()
        try:
            with client.stream("GET", url) as response:
                if response.status_code == 404:
                    return None
                if response.status_code == 200:
                    body = bytearray()
                    for block in response.iter_bytes():
                        body += block
                        if len(body) > max_bytes:
                            raise ValueError("larger than the size limit")
                    return bytes(body)
                problem = f"HTTP {response.status_code}"
                if response.status_code in (401, 403):
                    break
        except httpx.HTTPError as error:
            problem = type(error).__name__
    raise FetchError(f"{url}: {problem}")


def fetch_one(
    client: httpx.Client, candidate: Candidate, folder: Path, pace: Pace, max_bytes: int
) -> Fetched:
    for suffix in SUFFIXES:
        name = f"MC-{candidate.nhtsa_id}-{suffix}.pdf"
        url = f"{BASE_URL}/{candidate.year}/{name}"
        try:
            body = _get(client, url, pace, max_bytes)
        except ValueError as error:
            return Fetched("unusable", url, error=str(error))
        if body is None:
            continue
        if not body.startswith(b"%PDF-"):
            return Fetched("unusable", url, error="not a PDF")
        partial = folder / f"{name}.part"
        partial.write_bytes(body)
        partial.replace(folder / name)
        return Fetched("downloaded", url, name, hashlib.sha256(body).hexdigest(), len(body))
    return Fetched("not_found")


def fetch_documents(
    conn: Connection,
    config: DocumentConfig,
    folder: Path,
    client: httpx.Client,
    report: Callable[[str], None] = lambda _: None,
) -> Counter[str]:
    """Download until the target is reached. Progress is saved after every document."""
    folder.mkdir(parents=True, exist_ok=True)
    pace = Pace(config.requests_per_second)
    max_bytes = config.max_megabytes * 1_000_000
    totals: Counter[str] = Counter()
    for _ in range(MAX_ROUNDS):
        update_superseded(conn)
        candidates, tried = load_candidates(conn, config.min_model_complaints)
        conn.commit()
        chosen = choose(candidates, tried, config.target, config.seed)
        if not chosen:
            break
        report(f"downloading {len(chosen)} documents")
        with ThreadPoolExecutor(config.workers) as pool:
            jobs = {pool.submit(fetch_one, client, c, folder, pace, max_bytes): c for c in chosen}
            for job in as_completed(jobs):
                try:
                    fetched = job.result()
                except FetchError as error:
                    totals["failed"] += 1
                    report(str(error))
                    continue
                conn.execute(
                    "INSERT INTO document"
                    " (nhtsa_id, status, url, file_name, sha256, byte_size, error)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (jobs[job].nhtsa_id, *vars(fetched).values()),
                )
                conn.commit()
                totals[fetched.status] += 1
        if totals["failed"]:
            break
    return totals
