"""Geometry and seeding checks for the 200 Ma preset (#1191)."""

from types import SimpleNamespace

import numpy as np

from app import pangaea, slab_seeding
from app.elevation_lines import CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC


def test_reconstructed_land_and_ancient_ocean_plates():
    land, plates = pangaea.masks()
    assert land.land.shape == plates.label.shape == (360, 720)
    assert len(plates.plates) == 12
    # These 200 Ma locations are the reconstructed Indian and Eurasian site interiors.
    from app.geometry import latlon_to_xyz

    sites = latlon_to_xyz(np.radians([-28.32, 23.46]), np.radians([52.22, 13.39]))
    assert land.sample_land(sites).all()
    assert plates.sample(sites)[0] != plates.sample(sites)[1]
    owners = pangaea._data()["owners"]
    # The three large ocean plates must not collapse into one pooled ocean.
    assert len(np.unique(plates.label[np.isin(owners, [902, 919, 926])])) == 3
    # Small land patches on ocean plates are valid, including 60 pixels on 902.
    for plate_id in (902, 919, 926):
        assert land.land[owners == plate_id].mean() < 0.01


def test_trench_requires_matching_pair_location_and_polarity():
    front = SimpleNamespace(plate_ids=(2, 1), normal=np.array([0., 1., 0.]))
    point = np.array([1., 0., 0.])
    ids = {1: 101, 2: 902}
    arc = np.array([[1., 0., 0., 0., 1., 0., 101, 902, 20]])
    match = pangaea.trench_lower_plate
    assert match(front, point, ids, arc) == 2
    arc[0, 4] = -1
    assert match(front, point, ids, arc) == 1
    assert match(front, -point, ids, arc) is None
    assert match(front, point, {1: 301, 2: 902}, arc) is None
    front.normal = np.array([0., 0., 1.])
    assert match(front, point, ids, arc) is None


def test_reconstructed_polarity_overrides_ocean_age_but_never_forces_continental_slab():
    front = SimpleNamespace(plate_ids=(0, 1), front_id=3, normal=np.array([0., 1., 0.]),
                            side_a_points=[], side_b_points=[])
    plates = {i: SimpleNamespace(crust_type="oceanic") for i in (0, 1)}
    fields = {i: dict(continental=np.array([False]), areas=np.ones(1), age_yr=np.array([1e7 * (i + 1)]),
                      hm=np.ones(1), force_hm=np.ones(1), plateau=np.zeros(1), arc=np.zeros(1)) for i in plates}
    args = (front, plates, fields, {i: np.array([3]) for i in plates}, {i: np.zeros(3) for i in plates})
    assert slab_seeding._evaluate_candidate(*args).downgoing_id == 1
    assert slab_seeding._evaluate_candidate(*args, lower_id=0).downgoing_id == 0
    fields[0]["continental"][0] = True
    assert slab_seeding._evaluate_candidate(*args, lower_id=0) is None


def test_rift_damage_stays_local_and_continental(monkeypatch):
    monkeypatch.setattr(pangaea, "_data", lambda: {"rifts": np.array([[1., 0., 0., 10.]])})
    fields = {"crust_type_code": np.array([CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC, CRUST_TYPE_CONTINENTAL])}
    xyz = np.array([[1., 0., 0.], [1., 0., 0.], [-1., 0., 0.]])
    plate = SimpleNamespace(all_points_and_elevation=lambda: (xyz, None), crust_type="oceanic",
                            collect=fields.__getitem__, set_fields_on_plate=fields.update)
    pangaea.seed_rifts([plate])
    np.testing.assert_array_equal(fields["rift_strain"], [0.5, 0, 0])


def test_plate_generation_uses_dated_regions_even_with_an_empty_preview():
    from app import lithosphere_plate, worldsketch

    blank = np.zeros((360, 720), dtype=bool)
    plates = lithosphere_plate.generate_plates(
        seed=6, premade_world_id="pangaea", sketch=worldsketch.SketchMasks(blank, blank, blank))
    assert sorted(pangaea.reconstruction_ids(plates).values()) == [
        101, 131, 301, 307, 380, 505, 701, 706, 786, 902, 919, 926]
    dry = np.concatenate([p.all_points_and_elevation()[1] for p in plates]) > 0
    assert 0.25 < dry.mean() < 0.30
