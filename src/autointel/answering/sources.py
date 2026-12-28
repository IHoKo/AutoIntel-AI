"""Describe where a passage came from: its title, date, vehicles and link."""

from datetime import date
from typing import NamedTuple

from autointel.retrieval.dense import Hit
from autointel.storage.db import Connection

MAX_VEHICLES = 12


class Source(NamedTuple):
    title: str
    date: date | None
    url: str | None
    vehicles: str
    replaced_by: str | None


# Each query returns title, date, PDF link and the replacement's number and date.
_DETAILS = {
    "communication": """
        SELECT coalesce(c.document_number, 'NHTSA ID ' || c.nhtsa_id), c.communication_date,
            d.url, coalesce(n.document_number, 'NHTSA ID ' || n.nhtsa_id), n.communication_date
        FROM communication c
        LEFT JOIN document d USING (nhtsa_id)
        LEFT JOIN communication_superseded s ON s.nhtsa_id = c.nhtsa_id
        LEFT JOIN communication n ON n.nhtsa_id = s.superseded_by
        WHERE c.nhtsa_id = %s::bigint""",
    "recall": """
        SELECT campaign_number, report_received_date,
            'https://www.nhtsa.gov/recalls?nhtsaId=' || campaign_number, NULL, NULL
        FROM recall WHERE campaign_number = %s""",
    "investigation": """
        SELECT action_number, opened_date, NULL, NULL, NULL
        FROM investigation WHERE action_number = %s""",
    "complaint": """
        SELECT 'ODI ' || odi_number, received_date, NULL, NULL, NULL
        FROM complaint WHERE odi_number = %s::bigint""",
}
_LINKS = {
    "communication": "communication_vehicle WHERE nhtsa_id = %s::bigint",
    "recall": "recall_vehicle WHERE campaign_number = %s",
    "investigation": "investigation_vehicle WHERE action_number = %s",
    "complaint": "complaint WHERE odi_number = %s::bigint",
}
_NAMES = {
    "communication": "Manufacturer communication",
    "recall": "Recall",
    "investigation": "Investigation",
    "complaint": "Owner complaint",
}


def describe(conn: Connection, hit: Hit) -> Source:
    # A document is the PDF of a communication and shares its key.
    kind = "communication" if hit.source_type == "document" else hit.source_type
    row = conn.execute(_DETAILS[kind], (hit.source_key,)).fetchone()
    if row is None:
        raise LookupError(f"{hit.source_type} {hit.source_key} is indexed but no longer stored")
    title, published, url, newer, newer_date = row
    vehicles = [
        f"{make} {model} {first}" + (f"-{last}" if last != first else "")
        for make, model, first, last in conn.execute(
            "SELECT make, model, min(model_year), max(model_year) FROM vehicle"
            f" WHERE vehicle_id IN (SELECT vehicle_id FROM {_LINKS[kind]})"
            " GROUP BY make, model ORDER BY make, model",
            (hit.source_key,),
        )
    ]
    listed = ", ".join(vehicles[:MAX_VEHICLES])
    if len(vehicles) > MAX_VEHICLES:
        listed += f" and {len(vehicles) - MAX_VEHICLES} more models"
    if url and hit.page_number:
        url += f"#page={hit.page_number}"
    return Source(
        title=f"{_NAMES[kind]} {title}",
        date=published,
        url=url,
        vehicles=listed,
        replaced_by=f"{newer} ({newer_date or 'no date'})" if newer else None,
    )
