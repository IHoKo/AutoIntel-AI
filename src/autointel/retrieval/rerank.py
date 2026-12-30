"""Re-read the best results with a small model that sees question and passage together.

It runs locally, so it is free per question and sends nothing anywhere. The model files are
downloaded once and checked against a known hash.
"""

import hashlib
import os
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np
import onnxruntime as ort
from tokenizers import Padding, Tokenizer, Truncation

from autointel.core.settings import RerankConfig

# Small batches need less memory and, with little padding, less time. Scores are the same.
_BATCH = 2


class Reranker(Protocol):
    def score(self, question: str, passages: list[str]) -> list[float]: ...


def fetch_model(config: RerankConfig, folder: Path) -> Path:
    """Return the folder with the model files, downloading any that are missing."""
    target = folder / f"{config.model.replace('/', '--')}-{config.revision[:8]}"
    target.mkdir(parents=True, exist_ok=True)
    for name, expected in config.files.items():
        path = target / Path(name).name
        if path.exists():
            continue
        partial = path.with_suffix(".part")
        digest = hashlib.sha256()
        url = f"https://huggingface.co/{config.model}/resolve/{config.revision}/{name}"
        with (
            httpx.stream("GET", url, follow_redirects=True, timeout=60) as response,
            partial.open("wb") as file,
        ):
            response.raise_for_status()
            for block in response.iter_bytes():
                digest.update(block)
                file.write(block)
        if digest.hexdigest() != expected:
            partial.unlink()
            raise ValueError(f"{name} does not match its expected hash")
        partial.rename(path)
    return target


class LocalReranker:
    def __init__(self, config: RerankConfig, folder: Path) -> None:
        files = fetch_model(config, folder)
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(config.threads, os.cpu_count() or 1)
        self._session = ort.InferenceSession(
            files / "model.onnx", options, providers=["CPUExecutionProvider"]
        )
        self._inputs = {item.name for item in self._session.get_inputs()}
        self._tokenizer = Tokenizer.from_file(files / "tokenizer.json").compile()
        self._truncation = Truncation(config.max_tokens, strategy="only_second")

    def score(self, question: str, passages: list[str]) -> list[float]:
        """Higher means a better match. Scores are only comparable within one question."""
        scores = [0.0] * len(passages)
        # Similar lengths together, so short passages are not padded to the longest one.
        order = sorted(range(len(passages)), key=lambda i: len(passages[i]))
        for start in range(0, len(order), _BATCH):
            batch = order[start : start + _BATCH]
            encoded = self._tokenizer.encode_batch(
                [(question, passages[i]) for i in batch],
                # Treat text such as "[SEP]" inside a passage as ordinary words.
                encode_special_tokens=True,
                padding=Padding(),
                truncation=self._truncation,
            )
            values = {
                "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encoded], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in encoded], dtype=np.int64),
            }
            feed = {name: value for name, value in values.items() if name in self._inputs}
            output = np.asarray(self._session.run(None, feed)[0]).reshape(-1)
            for i, value in zip(batch, output, strict=True):
                scores[i] = float(value)
        return scores
