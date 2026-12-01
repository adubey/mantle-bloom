import numpy as np
from app.hydroclimate import fluid_dynamics


def test_coriolis_parameter_flips_sign_by_hemisphere():
    lat_deg = np.array([-45.0, 0.0, 45.0])
    f = fluid_dynamics.coriolis_parameter(lat_deg)
    assert f[0] < 0 < f[2]
    assert f[1] == 0.0


def test_cfl_substeps_shrinks_dt_for_a_faster_wave_speed():
    _, dt_slow = fluid_dynamics.cfl_substeps(86400.0, 10_000.0, wave_speed_m_s=1.0, max_advect_speed_m_s=0.0, max_substeps=10_000)
    _, dt_fast = fluid_dynamics.cfl_substeps(86400.0, 10_000.0, wave_speed_m_s=100.0, max_advect_speed_m_s=0.0, max_substeps=10_000)
    assert dt_fast < dt_slow


def test_cfl_substeps_respects_the_max_substeps_ceiling():
    n, dt = fluid_dynamics.cfl_substeps(86400.0, 1.0, wave_speed_m_s=1000.0, max_advect_speed_m_s=0.0, max_substeps=5)
    assert n == 5
    assert dt == 86400.0 / 5


def test_cfl_substeps_dt_always_evenly_divides_seconds():
    n, dt = fluid_dynamics.cfl_substeps(3600.0, 5000.0, wave_speed_m_s=13.0, max_advect_speed_m_s=2.0, max_substeps=2000)
    assert n * dt == 3600.0
