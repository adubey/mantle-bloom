"""Geographic selection and version safeguards for ETOPO Earth v3 (#1317)."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin/debug"))
import build_etopo_v3 as builder


def test_only_nearby_front_with_matching_polarity_gets_a_slab():
    trenches = np.array([[1, 0, 0, 0, 1, 0, 20]])

    def front(angle, side):
        a = np.radians(angle)
        return SimpleNamespace(midpoint=np.array([np.cos(a), np.sin(a), 0]),
                               upper_normal=side * np.array([-np.sin(a), np.cos(a), 0]))

    close = front(1, 1)
    # The other two have the overriding plate on the wrong side or are >200 km away.
    selected = builder.choose_fronts([close, front(0, -1), front(2, 1)], trenches)
    assert len(selected) == 1 and selected[0] is close
    with pytest.raises(ValueError, match="polarity"):
        builder.choose_fronts([front(1, -1)], trenches)


def test_versioned_save_cannot_be_overwritten_or_based_on_another_world(tmp_path):
    source = tmp_path / "earth-etopo-v2.bloom"
    source.write_bytes(b"other world")
    out = tmp_path / "earth-etopo-v3.bloom"
    with pytest.raises(ValueError, match="year-zero"):
        builder.build(source, None, out)
    assert not out.exists()
    out.write_bytes(b"keep this version")
    with pytest.raises(FileExistsError):
        builder.build(source, None, out)
    assert out.read_bytes() == b"keep this version"


def test_prepared_earth_identity_covers_source_and_result():
    record = json.loads((ROOT / "analysis/issue1317/version.json").read_text())
    entry = record["entry"]
    assert entry["parent_sha256"] == builder.V2_SHA256
    assert entry["trenches_sha256"] == builder.TRENCHES_SHA256
    assert entry["name"] == builder.NAME
    assert builder.version_id(entry) == record["version"]
