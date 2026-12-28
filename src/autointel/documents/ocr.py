"""Decide which pages need OCR, and read them locally with RapidOCR."""

import re
from functools import cache
from typing import Any

import pypdfium2 as pdfium
from rapidocr import RapidOCR

MIN_CHARACTERS = 50
MIN_WORD_SHARE = 0.5
DOTS_PER_INCH = 200

# Some bulletins embed fonts without a usable character map. Their text comes out numbered in
# order of first use, so a page starts with "!" and continues with '"#$%'.
_SCRAMBLED_START = re.compile(r"[-\s]*!")
_WORD = re.compile(r"\W*[A-Za-z][a-z]+(?:[-/’'][A-Za-z]+)*\W*")


def is_scrambled(text: str) -> bool:
    tokens = text.split()
    if not tokens or not _SCRAMBLED_START.match(text):
        return False
    return sum(bool(_WORD.fullmatch(t)) for t in tokens) / len(tokens) < MIN_WORD_SHARE


def needs_ocr(text: str) -> bool:
    return len(text) < MIN_CHARACTERS or is_scrambled(text)


def join_lines(items: list[tuple[float, float, float, str]]) -> str:
    """Join (left, top, bottom, text) boxes into lines, top to bottom and left to right."""
    lines: list[list[tuple[float, float, float, str]]] = []
    for item in sorted(items, key=lambda i: i[1] + i[2]):
        middle = (item[1] + item[2]) / 2
        if lines and lines[-1][0][1] <= middle <= lines[-1][0][2]:
            lines[-1].append(item)
        else:
            lines.append([item])
    return "\n".join(" ".join(i[3] for i in sorted(line)) for line in lines)


@cache
def _engine() -> Any:
    return RapidOCR(params={"Global.log_level": "error"})


def read_page(page: pdfium.PdfPage) -> str:
    output = _engine()(page.render(scale=DOTS_PER_INCH / 72).to_pil())
    if output.boxes is None:
        return ""
    items = []
    for box, text in zip(output.boxes, output.txts, strict=True):
        across, down = [float(p[0]) for p in box], [float(p[1]) for p in box]
        items.append((min(across), min(down), max(down), text))
    return join_lines(items)
