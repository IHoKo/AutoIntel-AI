import hashlib
from pathlib import Path

import httpx
import pytest

from autointel.core.settings import RerankConfig
from autointel.retrieval.rerank import fetch_model


def config(digest: str) -> RerankConfig:
    return RerankConfig(
        enabled=True, model="a/b", revision="0123456789", files={"onnx/model.onnx": digest},
        candidates=5, max_tokens=64, threads=1,
    )  # fmt: skip


def test_model_is_downloaded_once_and_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, content=b"weights")

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(httpx, "stream", client.stream)

    with pytest.raises(ValueError, match="expected hash"):
        fetch_model(config("wrong"), tmp_path)
    assert not [path for path in tmp_path.rglob("*") if path.is_file()]

    good = config(hashlib.sha256(b"weights").hexdigest())
    folder = fetch_model(good, tmp_path)
    assert (folder / "model.onnx").read_bytes() == b"weights"
    fetch_model(good, tmp_path)
    assert calls == ["https://huggingface.co/a/b/resolve/0123456789/onnx/model.onnx"] * 2
