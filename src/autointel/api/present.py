"""Turn internal results into API answers."""

from datetime import date

from autointel.analytics.report import Report
from autointel.api.schemas import Claim, Count, CountAnswer, Source, WrittenAnswer
from autointel.assistant import Found


def written(found: Found, data_through: date) -> WrittenAnswer:
    answer = found.answer
    quotes = answer.quotes()
    return WrittenAnswer(
        data_through=data_through,
        claims=[
            Claim(
                text=claim.text,
                sources=list(dict.fromkeys(quote.passage for quote in claim.quotes)),
                only_owners=answer.only_owners(claim),
            )
            for claim in answer.claims
        ],
        missing=answer.missing,
        sources=[
            Source(
                number=number,
                title=source.title,
                date=source.date,
                page=hit.page_number,
                url=source.url,
                vehicles=source.vehicles,
                replaced_by=source.replaced_by,
                quotes=quotes.get(number, []),
            )
            for number, (hit, source) in enumerate(answer.passages, start=1)
        ],
        vehicles=found.vehicles,
        removed_quotes=answer.rejected_quotes,
        removed_claims=answer.rejected_claims,
        model=answer.model,
    )


def counted(report: Report, data_through: date) -> CountAnswer:
    return CountAnswer(
        data_through=data_through,
        headline=report.headline,
        facts=report.facts,
        trend=report.trend,
        group_by=report.group_by,
        rows=[Count(label=row.label, value=row.value) for row in report.rows],
        unfinished=report.unfinished,
        notes=report.notes,
    )
