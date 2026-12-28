"""Hydrology kernel imports must stay independent of world orchestration (#1193)."""

import subprocess
import sys

import pytest

from app.hydroclimate import hydrology_ocean, hydrology_routing, hydrology_seasonal, river_incision


@pytest.mark.parametrize("module", [hydrology_routing, hydrology_ocean, hydrology_seasonal, river_incision])
def test_leaf_import_does_not_load_world_or_coupled_processes(module):
    # conftest imports hydrology, so test the production import boundary in a fresh process.
    subprocess.run(
        [sys.executable, "-c", """
import importlib
import sys
importlib.import_module(sys.argv[1])
for coupled in ('app.world', 'app.plates', 'app.hydroclimate.hydrology',
                'app.hydroclimate.climate', 'app.hydroclimate.ice_sheet',
                'app.hydroclimate.lakes', 'app.hydroclimate.erosion'):
    assert coupled not in sys.modules, coupled
""", module.__name__],
        check=True,
    )
