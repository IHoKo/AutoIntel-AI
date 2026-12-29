"""The vehicle photos and who took them."""

from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, TypeAdapter

FOLDER = Path(__file__).with_name("static")


class Photo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file: str
    name: str
    year: int | None
    make: str
    # NHTSA's names for the models that look like this one.
    models: list[str]
    author: str
    license: str
    license_url: str
    source: str

    @property
    def address(self) -> str:
        return f"/app/static/{self.file}"

    @property
    def credit(self) -> str:
        return f"Photo: {self.author}, {self.license}"


@cache
def load() -> tuple[Photo, ...]:
    """Return the banner first, then the vehicles, most reported first."""
    content = yaml.safe_load((FOLDER / "photos.yaml").read_text(encoding="utf-8"))
    return tuple(TypeAdapter(list[Photo]).validate_python(content))


def banner() -> Photo:
    return load()[0]


def vehicles(make: str | None = None) -> list[Photo]:
    return [photo for photo in load()[1:] if make in (None, photo.make)]


def find(make: str | None, model: str | None) -> Photo | None:
    return next((p for p in vehicles(make) if model in p.models), None)
