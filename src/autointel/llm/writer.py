"""Ask a language model for an answer in a fixed structure."""

import time
from typing import Literal, NamedTuple, Protocol

from openai import OpenAI
from openai.types.shared_params import Reasoning
from pydantic import BaseModel, ConfigDict, ValidationError

Outcome = Literal["ok", "refused", "incomplete", "invalid"]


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


class Reply(NamedTuple):
    outcome: Outcome
    draft: Draft | None
    input_tokens: int
    output_tokens: int
    latency_ms: int


class Writer(Protocol):
    model: str

    def write(self, instructions: str, content: str) -> Reply: ...


class OpenAIWriter:
    def __init__(
        self,
        api_key: str,
        model: str,
        effort: Literal["none", "low", "medium", "high"],
        max_output_tokens: int,
    ) -> None:
        self.model = model
        self._reasoning: Reasoning = {"effort": effort}
        self._max_output_tokens = max_output_tokens
        self._client = OpenAI(api_key=api_key, max_retries=3, timeout=60)

    def write(self, instructions: str, content: str) -> Reply:
        started = time.monotonic()
        response = self._client.responses.create(
            model=self.model,
            instructions=instructions,
            input=content,
            reasoning=self._reasoning,
            max_output_tokens=self._max_output_tokens,
            store=False,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "answer",
                    "schema": Draft.model_json_schema(),
                    "strict": True,
                }
            },
        )
        latency = round((time.monotonic() - started) * 1000)
        refused = any(
            part.type == "refusal"
            for item in response.output
            if item.type == "message"
            for part in item.content
        )
        outcome: Outcome = "ok"
        draft = None
        if response.status != "completed":
            outcome = "incomplete"
        elif refused:
            outcome = "refused"
        else:
            try:
                draft = Draft.model_validate_json(response.output_text)
            except ValidationError:
                outcome = "invalid"
        usage = response.usage
        return Reply(
            outcome,
            draft,
            usage.input_tokens if usage else 0,
            usage.output_tokens if usage else 0,
            latency,
        )
