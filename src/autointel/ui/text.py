"""Prepare text for the pages."""

import re

from autointel.api.schemas import Answer, CannotCountAnswer, CountAnswer, Source

_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~$:])")

LIMITS = (
    "Complaints are unverified owner reports. Their number also depends on how many vehicles were"
    " sold, their age, and news or recalls, so it is not a failure rate."
)


def plain(text: str) -> str:
    """Show text exactly as written. Source text must not add links, images or formatting."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


def name(label: str) -> str:
    """NHTSA writes component groups in capitals: SERVICE BRAKES becomes Service brakes."""
    return label.capitalize()


def heading(source: Source) -> str:
    page = f", page {source.page}" if source.page else ""
    return f"{source.title}, {source.date or 'no date'}{page}"


def export(question: str, answer: Answer) -> str:
    """Write a question and its answer as a Markdown document."""
    lines = [f"# {plain(question)}", ""]
    if isinstance(answer, CannotCountAnswer):
        lines.append(f"This can't be counted from the data. {plain(answer.reason)}")
    elif isinstance(answer, CountAnswer):
        lines += [f"**{plain(answer.headline)}**", ""]
        lines += [f"- {plain(line)}" for line in [*answer.facts, *answer.trend]]
        if answer.rows:
            lines += ["", "| Group | Number |", "|---|---:|"]
            for row in answer.rows:
                note = " (incomplete)" if row.label == answer.unfinished else ""
                lines.append(f"| {plain(row.label)}{note} | {row.value:,} |")
        lines += ["", *(f"{plain(note)}\n" for note in answer.notes)]
    else:
        if not answer.claims:
            lines.append("The evidence found does not answer this question.")
        for claim in answer.claims:
            marks = "".join(f"\\[{number}\\]" for number in claim.sources)
            note = " (owner reports only, not verified)" if claim.only_owners else ""
            lines.append(f"- {plain(claim.text)} {marks}{note}")
        if answer.missing:
            lines += ["", f"Not covered: {plain(answer.missing)}"]
        cited = [source for source in answer.sources if source.quotes]
        if cited:
            lines += ["", "## Sources"]
        for source in cited:
            lines += ["", f"\\[{source.number}\\] {plain(heading(source))}"]
            if source.replaced_by:
                lines.append(f"\nOlder version, replaced by {plain(source.replaced_by)}")
            lines += [f"\n> {plain(quote)}" for quote in source.quotes]
            if source.url:
                lines.append(f"\n<{source.url}>")
    lines += ["", f"NHTSA data through {answer.data_through}. {LIMITS}", ""]
    return "\n".join(lines)
