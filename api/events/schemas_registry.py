"""JSON Schema registry for event ``data`` payloads.

``schemas/<type>.json`` is version 1; a breaking change adds ``<type>.v2.json``
and bumps ``event_version`` at the emit site.
"""

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

SCHEMA_DIR = Path(__file__).parent / "schemas"


class UnknownEventSchema(LookupError):
    pass


def _path(event_type: str, version: int) -> Path:
    name = f"{event_type}.json" if version == 1 else f"{event_type}.v{version}.json"
    return SCHEMA_DIR / name


@lru_cache(maxsize=None)
def _validator(event_type: str, version: int) -> Draft202012Validator:
    path = _path(event_type, version)
    if not path.is_file():
        raise UnknownEventSchema(f"no schema for {event_type} v{version}")
    return Draft202012Validator(json.loads(path.read_text(encoding="utf-8")))


def catalog() -> list[str]:
    return sorted(p.stem for p in SCHEMA_DIR.glob("*.json") if ".v" not in p.stem)


def validation_errors(event_type: str, version: int, data: dict) -> list[str]:
    """Empty list = valid. Raises UnknownEventSchema if the type has no schema."""
    v = _validator(event_type, version)
    return [e.message for e in v.iter_errors(data)]
