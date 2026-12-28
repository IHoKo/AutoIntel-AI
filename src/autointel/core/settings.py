"""Environment settings and the project scope file."""

from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Values read from the environment or a local .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://autointel:autointel@localhost:5432/autointel"
    )
    openai_api_key: SecretStr | None = None
    data_dir: Path = Path("data")
    config_dir: Path = Path("config")


class ModelYears(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first: int
    last: int

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if self.first > self.last:
            raise ValueError("first model year is after the last")
        return self


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    makes: list[str] = Field(min_length=1)
    model_years: ModelYears

    def includes(self, make: str, model_year: int) -> bool:
        years = self.model_years
        return make.strip().upper() in self.makes and years.first <= model_year <= years.last


def load_scope(path: Path) -> Scope:
    return Scope.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
