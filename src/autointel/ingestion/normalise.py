"""Cleaning rules shared by the NHTSA sources."""

import re
from datetime import date, datetime
from pathlib import Path

import yaml

ModelAliases = dict[str, dict[str, str]]
ComponentSystems = dict[str, str]

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]{0,2}\d{3}[-. ]?\d{4}(?!\d)")
_VIN = re.compile(r"\b(?=[A-Z]*\d)(?=\d*[A-Z])[A-HJ-NPR-Z0-9]{17}\b", re.IGNORECASE)


def load_model_aliases(path: Path) -> ModelAliases:
    aliases: ModelAliases = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return aliases


def load_component_systems(path: Path) -> ComponentSystems:
    """Return a lookup from each grouped name to its system."""
    groups: dict[str, list[str]] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {name: system for system, names in groups.items() for name in names}


def canonical_model(make: str, raw_model: str, aliases: ModelAliases) -> str:
    model = " ".join(raw_model.split()).removeprefix("redundant ").upper()
    return aliases.get(make, {}).get(model, model)


def parse_date(value: str) -> date | None:
    """Parse YYYYMMDD; blank or impossible dates become None."""
    try:
        return datetime.strptime(value.strip(), "%Y%m%d").date()
    except ValueError:
        return None


def mask_personal_data(text: str) -> str:
    """Mask full VINs, email addresses and phone numbers. Names are not detected."""
    text = _VIN.sub("[VIN]", text)
    text = _EMAIL.sub("[EMAIL]", text)
    return _PHONE.sub("[PHONE]", text)


def split_component(raw: str) -> tuple[str, str, str | None]:
    """Return the tidy full path, its top-level system and the rest of the path."""
    parts = [" ".join(part.split()) for part in raw.upper().split(":")]
    parts = [part for part in parts if part] or ["UNKNOWN OR OTHER"]
    return ":".join(parts), parts[0], ":".join(parts[1:]) or None
