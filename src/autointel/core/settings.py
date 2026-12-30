"""Environment settings and the project scope file."""

from pathlib import Path
from typing import Literal, Self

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
    evaluation_dir: Path = Path("evaluation")
    results_dir: Path = Path("evaluation/results")
    prompt_dir: Path = Path("prompts")
    # The public site uses app.public.yaml.
    app_limits_file: str = "app.yaml"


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


class DocumentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: int = Field(gt=0)
    min_model_complaints: int = Field(ge=0)
    seed: int
    requests_per_second: float = Field(gt=0, le=10)
    workers: int = Field(gt=0, le=8)
    max_megabytes: int = Field(gt=0)
    max_pages: int = Field(gt=0)


def load_document_config(path: Path) -> DocumentConfig:
    return DocumentConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class HybridConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vehicle_filter: bool
    keywords: bool
    prefer_newer: bool
    prefer_official: bool
    official_weight: float = Field(ge=1)
    candidates: int = Field(gt=0, le=500)
    rank_constant: int = Field(gt=0)
    max_per_source: int = Field(gt=0)


class RerankConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    model: str
    revision: str
    files: dict[str, str]
    candidates: int = Field(gt=0, le=100)
    max_tokens: int = Field(gt=0)
    threads: int = Field(gt=0)


class RetrievalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passage_tokens: int = Field(gt=0, le=8000)
    overlap_tokens: int = Field(ge=0)
    embedding_model: str
    embedding_price_per_million_tokens: float = Field(ge=0)
    hybrid: HybridConfig
    rerank: RerankConfig

    @model_validator(mode="after")
    def check_overlap(self) -> Self:
        if self.overlap_tokens * 2 > self.passage_tokens:
            raise ValueError("overlap is more than half of the passage size")
        return self

    @property
    def strategy(self) -> str:
        return f"fixed-{self.passage_tokens}-{self.overlap_tokens}"


def load_retrieval_config(path: Path) -> RetrievalConfig:
    return RetrievalConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class AnsweringConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passages: int = Field(gt=0, le=50)
    baseline_passages: int = Field(gt=0, le=50)
    prompt: str = Field(pattern=r"^[a-z0-9_]+$")
    route_prompt: str = Field(pattern=r"^[a-z0-9_]+$")
    model: str
    reasoning_effort: Literal["none", "low", "medium", "high"]
    max_output_tokens: int = Field(gt=0)
    input_price: float = Field(ge=0)
    output_price: float = Field(ge=0)


def load_answering_config(path: Path) -> AnsweringConfig:
    return AnsweringConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class EvaluationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    judge_model: str
    judge_prompt: str = Field(pattern=r"^[a-z0-9_]+$")
    reasoning_effort: Literal["low", "medium", "high"]
    max_output_tokens: int = Field(gt=0)
    input_price: float = Field(ge=0)
    output_price: float = Field(ge=0)
    workers: int = Field(gt=0, le=16)
    max_cost: float = Field(gt=0)


def load_evaluation_config(path: Path) -> EvaluationConfig:
    return EvaluationConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    daily_budget_usd: float = Field(ge=0)
    monthly_budget_usd: float = Field(ge=0)
    # The most one question can cost. A question only starts when this much is left.
    question_reserve_usd: float = Field(ge=0)
    questions_per_minute: int = Field(gt=0)
    questions_per_visitor_per_day: int = Field(gt=0)
    max_question_chars: int = Field(gt=0)


def load_app_config(path: Path) -> AppConfig:
    return AppConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
