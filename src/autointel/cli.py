"""Command-line entry point."""

from pathlib import Path
from typing import Annotated

import typer

from autointel.core.settings import Settings, load_scope
from autointel.ingestion import complaints
from autointel.ingestion.normalise import load_model_aliases
from autointel.storage.db import connect

app = typer.Typer(no_args_is_help=True)
ingest_app = typer.Typer(no_args_is_help=True, help="Load NHTSA files into the database.")
app.add_typer(ingest_app, name="ingest")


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


@ingest_app.command("complaints")
def ingest_complaints(
    snapshot: Annotated[
        Path | None, typer.Option(help="Dated raw folder. Defaults to the newest.")
    ] = None,
) -> None:
    """Load consumer complaints. Running it again changes nothing."""
    settings = Settings()
    folder = snapshot or latest_snapshot(settings.data_dir / "raw")
    current_scope = load_scope(settings.config_dir / "scope.yaml")
    aliases = load_model_aliases(settings.config_dir / "model_aliases.yaml")
    with connect(settings) as conn:
        try:
            stats = complaints.ingest(conn, folder, current_scope, aliases)
        except complaints.IngestionError as error:
            typer.echo(f"Stopped, previous data kept: {error}", err=True)
            raise typer.Exit(1) from error
    for name, value in stats.items():
        typer.echo(f"{name.replace('_', ' ')}: {value:,}")
