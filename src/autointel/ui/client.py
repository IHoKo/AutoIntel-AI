"""Talk to the API."""

import os
from typing import Any

import httpx
from pydantic import BaseModel, TypeAdapter

from autointel.api import schemas
from autointel.ui.launch import API_PORT, HOST

_ANSWER: TypeAdapter[schemas.Answer] = TypeAdapter(schemas.Answer)


class ApiError(Exception):
    """The message is written for the person using the app."""


def _call(method: str, path: str, timeout: float, **values: Any) -> Any:
    base = os.environ.get("AUTOINTEL_API_URL", f"http://{HOST}:{API_PORT}")
    try:
        response = httpx.request(method, base + path, timeout=timeout, **values)
    except httpx.TimeoutException as error:
        raise ApiError("This took too long. Please try again.") from error
    except httpx.TransportError as error:
        raise ApiError(
            "The app's server is not running. Start it with: uv run autointel app"
        ) from error
    try:
        content = response.json()
    except ValueError as error:
        raise ApiError("The server sent an unreadable reply.") from error
    if response.is_error:
        raise ApiError(content["error"]["message"])
    return content


def get[T: BaseModel](schema: type[T], path: str, **filters: str | int | None) -> T:
    chosen = {name: value for name, value in filters.items() if value is not None}
    return schema.model_validate(_call("GET", path, 30, params=chosen))


def ask(question: str, visitor: str = "") -> schemas.Answer:
    """The visitor's address is only used to limit how many questions each one can ask."""
    headers = {"X-Visitor": visitor}
    reply = _call("POST", "/v1/ask", 180, json={"question": question}, headers=headers)
    return _ANSWER.validate_python(reply)
