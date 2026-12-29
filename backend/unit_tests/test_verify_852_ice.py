"""Reject invalid field values before the #852 diagnostic reduces them to minima."""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.mark.parametrize("bad", [np.inf, np.nan, -1.])
def test_later_invalid_flux_stops_world_and_hold_capture(monkeypatch, bad):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
    import verify_852_ice as audit

    ledger = audit.ice_sheet.IceLedger()
    zeros = np.zeros(2)
    calved = np.array([0., bad])
    ice = SimpleNamespace(ledger=ledger, frozen_precipitation=SimpleNamespace(), ice_release_depth_m=zeros,
                          surface_melt_depth_m=zeros, bare_snowmelt_depth_m=zeros, calved_m3=calved)
    w = SimpleNamespace(hydrology_cache=SimpleNamespace(ice=ice, glacier_depth=zeros), sea_level_m=0.)
    log = [{"substeps": 1, "held_years": 0., "settled": False}]
    monkeypatch.setattr(audit.ice_sheet, "MARCH_LOG", [])
    monkeypatch.setattr(audit.world, "step_world", lambda *_: audit.ice_sheet.MARCH_LOG.extend(log))
    with pytest.raises(ValueError, match="field"):
        audit.measure(w, 250., {"areas": np.ones(2)}, [])
    window = [(250., zeros, zeros, zeros, calved, ledger)]
    with pytest.raises(ValueError, match="field"):
        audit.audit_hold(lambda *_: (zeros, zeros, zeros, calved), window, 250., ledger, [0.] * 4, np.ones(2), [])
