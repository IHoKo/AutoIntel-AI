from collections import Counter
from dataclasses import replace
from pathlib import Path

import httpx
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw, ImageFont

from autointel.documents import fetch
from autointel.documents.fetch import FetchError, Pace, fetch_one
from autointel.documents.ocr import is_scrambled, join_lines, read_page
from autointel.documents.parse import tidy
from autointel.documents.select import Candidate, choose


def candidate(number: int, model: str, system: str, content: str | None = None) -> Candidate:
    make = "FORD" if model.startswith("F") else "TOYOTA"
    text = content or str(number)
    return Candidate(number, 2024, (text, text), frozenset({(make, model)}), frozenset({system}))


POOL = [candidate(n, "F1", "ENGINE") for n in range(50)] + [
    candidate(100, "F2", "ENGINE"),
    candidate(101, "F1", "STEERING"),
    candidate(102, "T1", "ENGINE"),
    candidate(103, "T1", "SEATS"),
]


def test_choose_balances_makes_models_and_systems() -> None:
    chosen = choose(POOL, {}, target=5, seed=1)
    assert Counter(next(iter(c.models))[0] for c in chosen) == {"FORD": 3, "TOYOTA": 2}
    assert {100, 101, 102, 103} <= {c.nhtsa_id for c in chosen}
    assert chosen == choose(reversed(POOL), {}, target=5, seed=1)


def test_choose_counts_earlier_downloads_and_skips_failures() -> None:
    chosen = choose(POOL, {100: "downloaded", 102: "not_found"}, target=3, seed=1)
    assert len(chosen) == 2
    assert not {100, 102} & {c.nhtsa_id for c in chosen}


def test_choose_skips_resubmitted_bulletins() -> None:
    pool = [candidate(n, "F1", "ENGINE", content="same") for n in range(3)]
    assert len(choose(pool, {}, target=3, seed=1)) == 1


def test_choose_takes_replacements_first() -> None:
    replacement = replace(candidate(200, "F1", "ENGINE"), urgent=True)
    assert choose([*POOL, replacement], {}, target=1, seed=1) == [replacement]


def run(handler: httpx.MockTransport, folder: Path, limit: int = 1000) -> fetch.Fetched:
    with httpx.Client(transport=handler) as client:
        return fetch_one(client, candidate(7, "F1", "ENGINE"), folder, Pace(1e6), limit)


def test_fetch_tries_other_suffixes(tmp_path: Path) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        found = request.url.path.endswith("2024/MC-7-9999.pdf")
        return httpx.Response(200, content=b"%PDF-1") if found else httpx.Response(404)

    result = run(httpx.MockTransport(respond), tmp_path)
    assert (result.status, result.file_name) == ("downloaded", "MC-7-9999.pdf")
    assert (tmp_path / "MC-7-9999.pdf").read_bytes() == b"%PDF-1"


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [(404, b"", "not_found"), (200, b"<html>", "unusable"), (200, b"%PDF-" * 300, "unusable")],
)
def test_fetch_problem_files(tmp_path: Path, status: int, body: bytes, expected: str) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(status, content=body))
    assert run(transport, tmp_path).status == expected
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("status", "calls"), [(503, 3), (403, 1)])
def test_fetch_temporary_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int, calls: int
) -> None:
    monkeypatch.setattr("time.sleep", lambda _: None)
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status)

    with pytest.raises(FetchError):
        run(httpx.MockTransport(respond), tmp_path)
    assert len(seen) == calls


def test_tidy() -> None:
    assert tidy("A\x00  b\r\n\r\n\r\n\r\nself\ufffe\r\ntest ") == "A b\n\nself-test"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("- -- - !\n\"#$ %& '( )*+, -./012 345", True),
        ("! Warning: disconnect the battery before you start this repair", False),
        ("P0300 P0301 P0302 12.5 V 45-60 Nm", False),
        ("", False),
    ],
)
def test_is_scrambled(text: str, expected: bool) -> None:
    assert is_scrambled(text) is expected


def test_join_lines_keeps_reading_order() -> None:
    boxes = [(300, 11, 31, "right"), (10, 50, 70, "next"), (10, 10, 30, "left")]
    assert join_lines([(float(a), float(b), float(c), d) for a, b, c, d in boxes]) == (
        "left right\nnext"
    )


def test_ocr_reads_an_image_page(tmp_path: Path) -> None:
    image = Image.new("RGB", (1000, 300), "white")
    font = ImageFont.load_default(48)
    ImageDraw.Draw(image).text((60, 100), "Replace the brake hose", "black", font)
    image.save(tmp_path / "scan.pdf")
    pdf = pdfium.PdfDocument(tmp_path / "scan.pdf")
    assert "brake hose" in read_page(pdf[0])
