"""Extract text from downloaded PDFs, one database row per page."""

import re
from collections import Counter
from pathlib import Path
from typing import NamedTuple

import pypdfium2 as pdfium

from autointel.documents.ocr import is_scrambled, needs_ocr, read_page
from autointel.storage.db import Connection


class Page(NamedTuple):
    text: str
    method: str


def tidy(text: str) -> str:
    """Normalise line ends, rejoin words PDFium marks as hyphenated, drop control characters."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\ufffe\x02]\n?", "-", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def read_pages(path: Path, max_pages: int) -> list[Page]:
    pdf = pdfium.PdfDocument(path)
    try:
        if len(pdf) > max_pages:
            raise ValueError(f"{len(pdf)} pages is over the limit")
        pages = []
        for page in pdf:
            text_page = page.get_textpage()
            result = Page(tidy(text_page.get_text_bounded()), "embedded")
            text_page.close()
            if needs_ocr(result.text):
                scanned = tidy(read_page(page))
                if is_scrambled(result.text) or len(scanned) > len(result.text):
                    result = Page(scanned, "ocr")
            pages.append(result)
            page.close()
        return pages
    finally:
        pdf.close()


def parse_documents(conn: Connection, folder: Path, max_pages: int) -> Counter[str]:
    """Parse documents that have no text yet."""
    totals: Counter[str] = Counter()
    waiting = conn.execute(
        "SELECT document_id, file_name FROM document"
        " WHERE status = 'downloaded' AND parsed_at IS NULL ORDER BY document_id"
    ).fetchall()
    for document_id, file_name in waiting:
        try:
            pages = read_pages(folder / file_name, max_pages)
        except (pdfium.PdfiumError, ValueError) as error:
            conn.execute(
                "UPDATE document SET status = 'unusable', error = %s WHERE document_id = %s",
                (str(error)[:500], document_id),
            )
            conn.commit()
            totals["unusable"] += 1
            continue
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO document_page (document_id, page_number, text, method)"
                " VALUES (%s, %s, %s, %s)",
                [(document_id, number, *page) for number, page in enumerate(pages, start=1)],
            )
        conn.execute(
            "UPDATE document SET page_count = %s, parsed_at = now() WHERE document_id = %s",
            (len(pages), document_id),
        )
        conn.commit()
        totals["documents"] += 1
        totals["pages"] += len(pages)
        totals["pages_read_by_ocr"] += sum(page.method == "ocr" for page in pages)
        totals["pages_without_text"] += sum(not page.text for page in pages)
    return totals
