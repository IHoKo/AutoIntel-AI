"""Find which vehicles a question names, using the database's own list of models."""

import re
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

import yaml
from pydantic import BaseModel, ConfigDict

from autointel.storage.db import Connection

_TOKEN = re.compile(r"[A-Za-z0-9]+")
_YEAR = re.compile(r"(?:19|20)\d\d")
_JOINERS = {"TO", "AND", "OR", "THROUGH"}


class VehicleWords(BaseModel):
    model_config = ConfigDict(extra="forbid")

    aliases: dict[str, str]
    families: list[str]
    groups: dict[str, list[str]]
    separate: list[str]
    ordinary: list[str]


class Vehicle(NamedTuple):
    vehicle_id: int
    make: str
    model: str
    model_year: int


Phrase = tuple[str, ...]


def load_vehicle_words(path: Path) -> VehicleWords:
    return VehicleWords.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_vehicles(conn: Connection) -> list[Vehicle]:
    rows = conn.execute("SELECT vehicle_id, make, model, model_year FROM vehicle")
    return [Vehicle(*row) for row in rows]


def _words(text: str) -> list[str]:
    """Split into words, writing F150, F-150 and F 150 the same way."""
    text = re.sub(r"\b([EeFf])-?(\d{2,3})\b", r"\1 \2", text)
    text = re.sub(r"\b(rav|bz) (4x?)\b", r"\1\2", text, flags=re.IGNORECASE)
    return _TOKEN.findall(re.sub(r"\b4 runner\b", "4Runner", text, flags=re.IGNORECASE))


def _phrase(name: str) -> Phrase:
    return tuple(word.upper() for word in _words(name))


class VehicleFinder:
    def __init__(self, vehicles: Iterable[Vehicle], words: VehicleWords) -> None:
        self._vehicles = list(vehicles)
        self._makes: dict[Phrase, str] = {(v.make,): v.make for v in self._vehicles}
        models = {(v.make, v.model) for v in self._vehicles}
        separate = {_phrase(name) for name in words.separate}
        names = {_phrase(model) for _, model in models} | {_phrase(f) for f in words.families}

        self._models: dict[Phrase, set[tuple[str, str]]] = {}
        for name in names:
            self._models[name] = {
                (make, model)
                for make, model in models
                if (full := _phrase(model))[: len(name)] == name
                and not any(len(name) < len(s) and full[: len(s)] == s for s in separate)
            }
        # NHTSA often files a variant under the plain name, so "Escape Hybrid" includes "Escape".
        plain = {_phrase(model): (make, model) for make, model in models}
        for name, matches in self._models.items():
            if not any(name[: len(s)] == s for s in separate):
                matches |= {plain[name[:n]] for n in range(1, len(name)) if name[:n] in plain}
        for group, members in words.groups.items():
            self._models[_phrase(group)] = {m for m in models if m[1] in members}
        for alias, meaning in words.aliases.items():
            target = _phrase(meaning)
            if target in self._makes:
                self._makes[_phrase(alias)] = self._makes[target]
            elif target in self._models:
                self._models[_phrase(alias)] = self._models[target]
        self._ordinary = {_phrase(name) for name in words.ordinary}
        self._longest = max(map(len, self._models), default=1)

    def find(self, question: str) -> list[Vehicle]:
        """Return the vehicles named, or an empty list if none are."""
        original = _words(question)
        words = [word.upper() for word in original]
        makes: set[str] = set()
        models: set[tuple[str, str]] = set()
        years: set[int] = set()
        at = 0
        while at < len(words):
            size = 1
            if make := self._makes.get((words[at],)):
                makes.add(make)
                years |= self._years_before(words, at)
            else:
                for length in range(min(self._longest, len(words) - at), 0, -1):
                    phrase = tuple(words[at : at + length])
                    if phrase in self._models and self._is_name(phrase, original, words, at):
                        size = length
                        models |= self._models[phrase]
                        years |= self._years_before(words, at) | self._years_after(words, at + size)
                        break
            at += size
        found = [
            v
            for v in self._vehicles
            if ((v.make, v.model) in models if models else v.make in makes)
        ]
        # A year outside the data still leaves documents about the same model worth reading.
        return [v for v in found if v.model_year in years] or found

    def _is_name(self, phrase: Phrase, original: list[str], words: list[str], at: int) -> bool:
        if phrase not in self._ordinary and not all(word.isdigit() for word in phrase):
            return True
        before = words[at - 1] if at else ""
        if (before,) in self._makes or _YEAR.fullmatch(before):
            return True
        return at > 0 and original[at][0].isupper()

    @staticmethod
    def _years_before(words: list[str], at: int) -> set[int]:
        start = at
        while start and (_YEAR.fullmatch(words[start - 1]) or words[start - 1] in _JOINERS):
            start -= 1
        return _span(words[start:at])

    @staticmethod
    def _years_after(words: list[str], at: int) -> set[int]:
        end = at
        while end < len(words) and (_YEAR.fullmatch(words[end]) or words[end] in _JOINERS):
            end += 1
        return _span(words[at:end])


def _span(words: list[str]) -> set[int]:
    years = [int(word) for word in words if _YEAR.fullmatch(word)]
    return set(range(min(years), max(years) + 1)) if years else set()
