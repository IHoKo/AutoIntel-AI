from pathlib import Path

import httpx
import pypdfium2 as pdfium

from autointel.core.settings import DocumentConfig
from autointel.documents.fetch import fetch_documents
from autointel.documents.parse import parse_documents
from autointel.ingestion.loader import ingest
from autointel.ingestion.sources import COMMUNICATIONS
from autointel.storage.db import Connection
from tests.integration.test_other_sources import RULES, load

CONFIG = DocumentConfig(
    target=2, min_model_complaints=0, seed=1, requests_per_second=10, workers=2,
    max_megabytes=1, max_pages=5,
)  # fmt: skip


def bulletin(number: int, summary: str) -> list[str]:
    return [
        str(number), "", "20250102", f"X-{number}", "", "", "Other", "FORD", "EDGE", "2022",
        "ENGINE", "", "", summary,
    ]  # fmt: skip


def test_documents_download_parse_and_survive_reload(conn: Connection, tmp_path: Path) -> None:
    conn.execute("INSERT INTO vehicle (make, model, model_year) VALUES ('FORD', 'EDGE', 2022)")
    conn.execute("INSERT INTO ingestion_run (source, snapshot, status) VALUES ('x','x','failed')")
    conn.execute("""
        INSERT INTO complaint SELECT 1, vehicle_id, 'EDGE', 'text', NULL, '2024-01-01', NULL,
            false, false, 0, 0, NULL, NULL, NULL, 'hash', run_id FROM vehicle, ingestion_run
    """)
    name = "TSBS_RECEIVED_2025-2026.zip"
    load(conn, COMMUNICATIONS, tmp_path, name, [bulletin(n, "Old") for n in (1, 2, 3)])

    pdf = pdfium.PdfDocument.new()
    pdf.new_page(200, 200)
    pdf.save(tmp_path / "blank.pdf")
    body = (tmp_path / "blank.pdf").read_bytes()
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        missing = "MC-1-" in request.url.path
        return httpx.Response(404) if missing else httpx.Response(200, content=body)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        fetch_documents(conn, CONFIG, tmp_path / "pdf", client)
        statuses = conn.execute("SELECT nhtsa_id FROM document WHERE status = 'downloaded'")
        assert {row[0] for row in statuses} == {2, 3}
        before = len(requests)
        assert not fetch_documents(conn, CONFIG, tmp_path / "pdf", client)
        assert len(requests) == before

    parsed = parse_documents(conn, tmp_path / "pdf", CONFIG.max_pages)
    assert parsed == {"documents": 2, "pages": 2, "pages_read_by_ocr": 0, "pages_without_text": 2}
    assert not parse_documents(conn, tmp_path / "pdf", CONFIG.max_pages)

    load(conn, COMMUNICATIONS, tmp_path, name, [bulletin(n, "New") for n in (1, 2, 3)])
    assert ingest(conn, COMMUNICATIONS, tmp_path, RULES)["unchanged"] == 3
    assert conn.execute("SELECT count(*) FROM document_page").fetchone() == (2,)
