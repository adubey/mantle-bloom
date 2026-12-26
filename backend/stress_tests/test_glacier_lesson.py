"""Full 500-year response of the glacier lesson (#1340)."""

import pytest
from app import lesson_glacier, range_model


@pytest.mark.skipif(not range_model.available(), reason="needs the Rust extension")
def test_glacier_advances_under_cooling_and_retreats_with_lag_under_warming():
    lesson = lesson_glacier.GlacierLesson()
    assert lesson_glacier.RESPONSE_STEPS * lesson_glacier.RESPONSE_STEP_YEARS == 500
    assert lesson._model.ice.max() > 0.0
    assert lesson._start_ice.max() > 0.0
    base = lesson.run(0)
    cool = lesson.run(-3)
    warm = lesson.run(3)

    assert base.distance_km[0] == 0.0
    assert base.distance_km == sorted(base.distance_km)
    for run in (base, cool, warm):
        assert len(run.ice_frames) == lesson_glacier.RESPONSE_STEPS + 1
        assert len(run.length_km) == lesson_glacier.RESPONSE_STEPS + 1
        assert (len(run.length_km) - 1) * run.step_years == 500
    assert base.length_km[0] == pytest.approx(base.length_km[-1])

    # Cooling lowers the snowline immediately and grows the glacier over time.
    assert cool.snowline_m < base.snowline_m
    assert cool.length_km[-1] > base.length_km[0]

    # Warming raises the snowline immediately, while the glacier retreats across multiple frames.
    assert warm.snowline_m > base.snowline_m
    assert warm.length_km[0] == base.length_km[0]
    assert warm.length_km[-1] < warm.length_km[0]
    assert warm.length_km[1] > warm.length_km[-1]
