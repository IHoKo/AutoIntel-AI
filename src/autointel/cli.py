"""Command-line entry point."""

from enum import StrEnum
from pathlib import Path
from typing import Annotated

import httpx
import typer

from autointel.core.settings import Settings, load_document_config, load_scope
from autointel.documents.fetch import fetch_documents
from autointel.documents.parse import parse_documents
from autointel.ingestion import loader
from autointel.ingestion.normalise import load_component_systems, load_model_aliases
from autointel.ingestion.sources import SOURCES
from autointel.storage.db import connect

app = typer.Typer(no_args_is_help=True)


class SourceName(StrEnum):
    all = "all"
    complaints = "complaints"
    recalls = "recalls"
    investigations = "investigations"
    communications = "communications"


@app.callback()
def main() -> None:
    """AutoIntel AI pipeline."""


@app.command()
def scope() -> None:
    """Show which vehicles the project covers."""
    current = load_scope(Settings().config_dir / "scope.yaml")
    years = current.model_years
    typer.echo(f"Makes: {', '.join(current.makes)}")
    typer.echo(f"Model years: {years.first}-{years.last}")


def latest_snapshot(raw_dir: Path) -> Path:
    snapshots = sorted(raw_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"))
    if not snapshots:
        raise typer.BadParameter(f"no dated folder in {raw_dir}")
    return snapshots[-1]


@app.command()
def ingest(
    source: Annotated[
        SourceName, typer.Argument(help="Which NHTSA source to load.")
    ] = SourceName.all,
    snapshot: Annotated[
        Path | None, typer.Option(help="Dated raw folder. Defaults to the newest.")
    ] = None,
) -> None:
    """Load NHTSA files into the database. Running it again changes nothing."""
    settings = Settings()
    folder = snapshot or latest_snapshot(settings.data_dir / "raw")
    rules = loader.Rules(
        scope=load_scope(settings.config_dir / "scope.yaml"),
        aliases=load_model_aliases(settings.config_dir / "model_aliases.yaml"),
        systems=load_component_systems(settings.config_dir / "component_systems.yaml"),
    )
    chosen = list(SOURCES.values()) if source is SourceName.all else [SOURCES[source.value]]
    with connect(settings) as conn:
        for item in chosen:
            try:
                stats = loader.ingest(conn, item, folder, rules)
            except loader.IngestionError as error:
                typer.echo(f"{item.name}: stopped, previous data kept: {error}", err=True)
                raise typer.Exit(1) from error
            details = ", ".join(f"{k.replace('_', ' ')} {v:,}" for k, v in stats.items())
            typer.echo(f"{item.name}: {details}")


@app.command()
def documents() -> None:
    """Download the configured set of PDFs and extract their text. Safe to run again."""
    settings = Settings()
    config = load_document_config(settings.config_dir / "documents.yaml")
    folder = settings.data_dir / "documents"
    with connect(settings) as conn, httpx.Client(timeout=60) as client:
        fetched = fetch_documents(conn, config, folder, client, typer.echo)
        typer.echo(f"fetched: {dict(fetched)}")
        typer.echo(f"parsed: {dict(parse_documents(conn, folder, config.max_pages))}")
    if fetched["failed"]:
        typer.echo("Some downloads failed. Run the command again to retry them.", err=True)
        raise typer.Exit(1)
