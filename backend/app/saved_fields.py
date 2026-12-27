"""Which dataclass fields a save and a replay fingerprint carry.

A field marked `OMIT_WHEN_DEFAULT` is left out while it holds its default, so adding it changes
neither the bytes nor the fingerprint of a world that does not use it (#1288). A missing field
thaws to the same default.
"""
from __future__ import annotations

import dataclasses

OMIT_WHEN_DEFAULT = "omit_when_default"


def persisted_field_names(value) -> list[str]:
    """Field names of dataclass instance `value` that carry state, in declaration order."""
    return [
        f.name for f in dataclasses.fields(value)
        if not (f.metadata.get(OMIT_WHEN_DEFAULT) and getattr(value, f.name) == f.default)
    ]
