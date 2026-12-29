"""The structure a model must answer in."""

from pydantic import BaseModel, ConfigDict


class DraftQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passage: int
    quote: str


class DraftClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    evidence: list[DraftQuote]


class Draft(BaseModel):
    """What the model returns. Nothing in it is trusted until its quotes are checked."""

    model_config = ConfigDict(extra="forbid")

    claims: list[DraftClaim]
    missing: str
