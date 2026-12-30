"""The live geomorphic-budget tuning knobs (World.*_multiplier, set via /world/controls).

Every knob is a dimensionless multiplier, 1.0 == the model's untuned behaviour. These tests
pin the two properties that matter: 1.0 is a genuine no-op (bit-identical to the knob not
existing), and turning a knob up/down actually moves the corresponding process.
"""

import copy

import numpy as np
import pytest

from app.hydroclimate import erosion, volcanism
from app.world import TUNING_MULTIPLIER_FIELDS, World, generate_world, step_world

from .quad_fixtures import quad_plate


_GENERATED: dict[int, World] = {}


def _generated(seed: int) -> World:
    """A fresh, unstepped 8-plate world at default density; a deepcopy of one generated once
    per process, as generation (2.8 s) dominates these tests (#1184). Safe to mutate."""
    if seed not in _GENERATED:
        _GENERATED[seed] = generate_world(seed=seed, num_plates=8)
    return copy.deepcopy(_GENERATED[seed])


def _elevation_snapshot(world: World) -> np.ndarray:
    _, elevation, _, _, _, _ = erosion._gather_nodes(world)
    return elevation.copy()


def test_all_multipliers_default_to_one():
    world = World(seed=0)
    for name in TUNING_MULTIPLIER_FIELDS:
        assert getattr(world, name) == 1.0


def test_old_pickle_without_the_fields_reads_one():
    # Plain-scalar dataclass defaults are class attributes, so a World pickled before these
    # fields existed (simulated by deleting them from __dict__) still reads 1.0 on load.
    from app import persistence

    world = _generated(5)
    for name in TUNING_MULTIPLIER_FIELDS:
        world.__dict__.pop(name, None)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    for name in TUNING_MULTIPLIER_FIELDS:
        assert getattr(loaded, name) == 1.0


def test_old_pickle_without_glacier_march_flag_marches():
    # Same plain-default fall-through as the knobs above: a save written before the
    # flag existed keeps the model default (march on), so loading never silently
    # changes a world's ice physics (#806).
    from app import persistence

    world = _generated(5)
    assert world.simulate_glacier_march is True
    world.__dict__.pop("simulate_glacier_march", None)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.simulate_glacier_march is True


def test_old_pickle_without_time_step_controls_uses_defaults():
    # #999: older saves lacking lake/glacier substep and stop-mode fields load with defaults.
    from app import persistence

    world = _generated(5)
    for field in ("lake_step_years", "lake_stop_mode", "lake_max_substeps", "glacier_step_years", "glacier_stop_mode", "glacier_max_substeps"):
        world.__dict__.pop(field, None)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.lake_step_years == 1000.0
    assert loaded.lake_stop_mode == "resolve"
    assert loaded.lake_max_substeps == 20
    assert loaded.glacier_step_years == 250.0
    assert loaded.glacier_stop_mode == "resolve"
    assert loaded.glacier_max_substeps == 40


def test_brake_multipliers_reach_the_quasistatic_solve(monkeypatch):
    # #760 review: solve_plates_quasistatic passes the world's own multipliers
    # into every assembled pair drag, so a live Controls change reaches the
    # solver rather than only the coefficient function.
    from app import torque

    world = _generated(21)
    world.contact_drag_multiplier = 2.0
    world.craton_drag_multiplier = 0.5
    gains = []
    real = torque.collision_drag_coefficients

    def spy(*args, **kwargs):
        gains.append((kwargs["contact_gain"], kwargs["craton_gain"]))
        return real(*args, **kwargs)

    monkeypatch.setattr(torque, "collision_drag_coefficients", spy)
    torque.solve_plates_quasistatic(world)
    assert gains and all(gain == (2.0, 0.5) for gain in gains)


def test_brake_multipliers_round_trip_and_default_when_absent():
    # #760 review: tuned values survive a save/load round trip, and a save
    # written before the fields existed (no instance attributes) reads the
    # untuned 1.0 from the class defaults -- no backfill needed.
    from app import persistence

    world = generate_world(seed=5, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5)
    world.contact_drag_multiplier = 0.25
    world.craton_drag_multiplier = 3.0
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.contact_drag_multiplier == 0.25
    assert loaded.craton_drag_multiplier == 3.0

    world.__dict__.pop("contact_drag_multiplier")
    world.__dict__.pop("craton_drag_multiplier")
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.contact_drag_multiplier == 1.0
    assert loaded.craton_drag_multiplier == 1.0


def test_mantle_flow_multiplier_scales_the_basal_flow_torque_and_one_is_exact():
    # #998: the multiplier scales the static flow every reader sees. The basal drag's flow forcing `b` scales with it,
    # its coupling `K` (a property of the plate, not the flow) does not, and x1.0 is bit-identical to no multiplier.
    from app import torque

    world = _generated(21)
    world.slab_flow_enabled = False
    world.mantle_flow_multiplier = 1.0
    plate = max(world.plates, key=lambda p: p.node_count())
    spacing = 0.05
    b1, k1 = torque.basal_drag_coefficients(plate, world, spacing)
    world.mantle_flow_multiplier = 4.0
    b4, k4 = torque.basal_drag_coefficients(plate, world, spacing)
    np.testing.assert_allclose(b4, 4.0 * b1, rtol=1e-12)
    np.testing.assert_array_equal(k4, k1)
    world.mantle_flow_multiplier = 0.0
    b0, _ = torque.basal_drag_coefficients(plate, world, spacing)
    assert not np.any(b0)
    world.__dict__.pop("mantle_flow_multiplier")  # a world from before the field reads the class default, 1.0
    b_old, _ = torque.basal_drag_coefficients(plate, world, spacing)
    np.testing.assert_array_equal(b_old, b1)


def test_erosion_multipliers_at_one_are_bit_identical_to_untuned():
    a = _generated(21)
    b = _generated(21)
    for name in TUNING_MULTIPLIER_FIELDS:
        setattr(b, name, 1.0)  # explicitly, vs. `a` which never touches them
    erosion.apply_erosion(a, years=5_000_000)
    erosion.apply_erosion(b, years=5_000_000)
    np.testing.assert_array_equal(_elevation_snapshot(a), _elevation_snapshot(b))


def test_zeroing_every_erosion_knob_nearly_freezes_the_surface():
    frozen = _generated(21)
    normal = _generated(21)
    before = _elevation_snapshot(frozen)
    for name in (
        "rain_erosion_multiplier", "river_erosion_multiplier", "wind_erosion_multiplier",
        "ocean_erosion_multiplier", "coastal_leveling_multiplier", "glacier_erosion_multiplier",
        "seismic_erosion_multiplier", "river_deposition_multiplier", "ocean_deposition_multiplier",
    ):
        setattr(frozen, name, 0.0)

    erosion.apply_erosion(frozen, years=5_000_000)
    erosion.apply_erosion(normal, years=5_000_000)

    frozen_motion = np.abs(_elevation_snapshot(frozen) - before).mean()
    normal_motion = np.abs(_elevation_snapshot(normal) - before).mean()
    assert frozen_motion < 0.2 * normal_motion


@pytest.mark.parametrize("knob", ["rain_erosion_multiplier", "river_erosion_multiplier", "ocean_erosion_multiplier"])
def test_turning_an_erosion_knob_up_erodes_more(knob):
    before = _elevation_snapshot(_generated(21))
    low = _generated(21)
    high = _generated(21)
    setattr(low, knob, 0.0)
    setattr(high, knob, 3.0)
    erosion.apply_erosion(low, years=5_000_000)
    erosion.apply_erosion(high, years=5_000_000)
    low_motion = np.abs(_elevation_snapshot(low) - before).mean()
    high_motion = np.abs(_elevation_snapshot(high) - before).mean()
    assert high_motion > low_motion


def test_ocean_deposition_knob_builds_or_starves_the_shelf():
    before = _elevation_snapshot(_generated(21))
    starved = _generated(21)
    fed = _generated(21)
    starved.ocean_deposition_multiplier = 0.0
    fed.ocean_deposition_multiplier = 3.0
    erosion.apply_erosion(starved, years=5_000_000)
    erosion.apply_erosion(fed, years=5_000_000)
    starved_elev = _elevation_snapshot(starved)
    fed_elev = _elevation_snapshot(fed)
    ocean = before <= 0.0
    # More marine sediment settling -> ocean-side nodes end up higher on average.
    assert fed_elev[ocean].mean() > starved_elev[ocean].mean()


def _all_active_volcano_world() -> World:
    plate = quad_plate(
        0, "continental", columns=range(20), rows=range(10), elevation=200.0,
        is_volcano=True, volcano_active_years_remaining=5_000_000.0,
    )
    return World(seed=0, plates=[plate])


def test_volcanism_multiplier_zero_stops_all_eruptions():
    world = _all_active_volcano_world()
    world.volcanism_multiplier = 0.0
    before = world.plates[0].collect("elevation").copy()
    for _ in range(10):
        volcanism.apply_volcanic_activity(world, years=200_000)
    np.testing.assert_array_equal(world.plates[0].collect("elevation"), before)


def test_volcanism_multiplier_scales_total_land_built():
    def built(multiplier: float) -> float:
        world = _all_active_volcano_world()
        world.volcanism_multiplier = multiplier
        before = world.plates[0].collect("elevation").copy()
        for _ in range(10):
            volcanism.apply_volcanic_activity(world, years=200_000)
        return float((world.plates[0].collect("elevation") - before).sum())

    assert built(3.0) > built(1.0) > 0.0


_GENERATED_COARSE: dict[int, World] = {}


def _stepped_crust_and_relief(seed: int, steps: int, **knobs) -> tuple[float, float]:
    from app import plates as plates_mod

    # Coarse grids (#826): the collision trio cost ~130 s of the unit suite at default density.
    # One generation per seed, deepcopied per arm: the knobs are post-generation fields.
    if seed not in _GENERATED_COARSE:
        _GENERATED_COARSE[seed] = generate_world(seed=seed, num_plates=8, node_density=0.5, climate_density=0.5, fluid_density=0.5)
    world = copy.deepcopy(_GENERATED_COARSE[seed])
    # The collision-uplift knobs act on deform()'s smooth boundary-band thickening
    # (orogen_strength / the dilated near-field ring). In the default "fault" mode that band
    # is gated onto fault traces, which mutes the *reach* knob's extra near-field crust in
    # particular -- so isolate these knob tests to the mechanism they're about.
    world.fault_deformation_mode = "boundary"
    for name, value in knobs.items():
        setattr(world, name, value)
    for _ in range(steps):
        step_world(world, years=2_000_000)
    hc = plates_mod.collect_all_crustal_thickness(world.plates)
    _, elevation, _, _, _, _ = erosion._gather_nodes(world)
    land = elevation[elevation > 0.0]
    return float(hc.sum()), float(np.percentile(land, 90)) if len(land) else 0.0


def test_collision_uplift_amount_scales_crustal_thickening():
    # A colliding-plate seed, few enough steps that no peak has railed at MAX_ELEVATION_M.
    # Seed 2 collides on the old and the even continent layouts alike (#793); 559394024 stopped.
    # Front-normalized boundary lengths (#1261) remove oblique under-counting in contact drag,
    # so seed 2 first crosses plastic yield at step 4 (4 steps vs 3 previously).
    strong_hc, _ = _stepped_crust_and_relief(2, 4, collision_uplift_multiplier=3.0)
    weak_hc, _ = _stepped_crust_and_relief(2, 4, collision_uplift_multiplier=0.2)
    assert strong_hc > weak_hc


def test_collision_uplift_amount_at_one_is_untuned():
    tuned_hc, _ = _stepped_crust_and_relief(2, 4, collision_uplift_multiplier=1.0,
                                            collision_uplift_reach_multiplier=1.0)
    untuned_hc, _ = _stepped_crust_and_relief(2, 4)
    assert tuned_hc == untuned_hc


def test_collision_uplift_reach_at_zero_thickens_less_than_its_own_default():
    # The knob scales how far the shortening cascade carries a collision inland
    # (shortening.py's `reach_scale`) and, below 1, the core contested-band strength
    # (`orogen_contested_strength = orogen_amount * min(orogen_reach, 1.0)`), so this isn't a
    # surgical isolation of either -- just confirms the knob's default does more than an
    # explicit "off".
    default_hc, _ = _stepped_crust_and_relief(2, 4, collision_uplift_reach_multiplier=1.0)
    zero_reach_hc, _ = _stepped_crust_and_relief(2, 4, collision_uplift_reach_multiplier=0.0)
    assert default_hc > zero_reach_hc


def test_old_pickle_without_groundwater_options_loads_with_them_off():
    # #1285: saves written before the groundwater and lake-capture options keep the class
    # defaults, so loading never changes an old world's hydrology.
    from app import persistence

    world = _generated(5)
    for field in ("groundwater_share", "groundwater_reach_km", "lake_sediment_capture"):
        world.__dict__.pop(field, None)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.groundwater_share == 0.0
    assert loaded.groundwater_reach_km is None
    assert loaded.lake_sediment_capture is False
