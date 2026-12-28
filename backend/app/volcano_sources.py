"""Producer observations carried with each surface cell (#1415).

These bits are persistent save data. The two histories are independent even
when a physical vent and a display marker occupy the same cell.
"""
import numpy as np

ARC = 1
TAIL = 2
UNKNOWN_MARKER = 4
MELT = 8
EARLY_RIFT = 16
OPENING = 32
UNKNOWN_VENT = 64

_MARKER = {ARC: "continental_arc", TAIL: "hotspot_tail", UNKNOWN_MARKER: "unknown"}
_VENT = {MELT: "decompression_melting", EARLY_RIFT: "early_rift", OPENING: "magmatic_opening", UNKNOWN_VENT: "unknown"}


def history(fields) -> np.ndarray:
    """Normalize a copy before union so a known neighbour can't erase an old unknown.

    A partial producer snapshot may include only one flag. Leave the other
    domain alone in that case. An absent bit array in an old save reads as zero.
    """
    bits = fields["volcano_sources"].copy()
    for name, labels, unknown in (("volcano_marker", _MARKER, UNKNOWN_MARKER), ("is_volcano", _VENT, UNKNOWN_VENT)):
        if name in fields:
            flag = fields[name]
            mask = sum(labels)
            bits[~flag] &= 255 ^ mask
            bits[flag & ((bits & mask) == 0)] |= unknown
    return bits


def describe(bits: int) -> dict[str, list[str]]:
    """Return every observation in stable order, with [] for an absent feature."""
    return {"marker": [label for bit, label in _MARKER.items() if bits & bit],
            "vent": [label for bit, label in _VENT.items() if bits & bit]}
