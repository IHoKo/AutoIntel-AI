"""Ask a language model for a reply in a fixed structure."""

import time
from typing import Literal, NamedTuple, Protocol

from openai import OpenAI
from openai.types.shared_params import Reasoning
from pydantic import BaseModel, ValidationError

Outcome = Literal["ok", "refused", "incomplete", "invalid"]
Effort = Literal["none", "low", "medium", "high"]


class Reply[T](NamedTuple):
    outcome: Outcome
    content: T | None
    input_tokens: int
    output_tokens: int
    latency_ms: int


class Model[T](Protocol):
    model: str

    def ask(self, instructions: str, content: str) -> Reply[T]: ...


class OpenAIModel[T: BaseModel]:
    """Safe to use from several threads."""

    def __init__(
        self, api_key: str, model: str, schema: type[T], effort: Effort, max_output_tokens: int
    ) -> None:
        self.model = model
        self._schema = schema
        self._reasoning: Reasoning = {"effort": effort}
        self._max_output_tokens = max_output_tokens
        self._client = OpenAI(api_key=api_key, max_retries=3, timeout=60)

    def ask(self, instructions: str, content: str) -> Reply[T]:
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
                    "name": self._schema.__name__.lower(),
                    "schema": self._schema.model_json_schema(),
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
        parsed = None
        if response.status != "completed":
            outcome = "incomplete"
        elif refused:
            outcome = "refused"
        else:
            try:
                parsed = self._schema.model_validate_json(response.output_text)
            except ValidationError:
                outcome = "invalid"
        usage = response.usage
        return Reply(
            outcome,
            parsed,
            usage.input_tokens if usage else 0,
            usage.output_tokens if usage else 0,
            latency,
        )
