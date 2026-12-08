"""Layout of the climate's latitude-longitude grid, without a world (#1184)."""

from app.hydroclimate import climate_grid


def test_grid_dimensions_matches_defaults_at_density_one():
    assert climate_grid.grid_dimensions(1.0) == (climate_grid.GRID_HEIGHT, climate_grid.GRID_WIDTH)


def test_grid_dimensions_doubles_each_dimension_at_density_two():
    # The UI's own framing is "double the density in each dimension" -- literally 2x height
    # and 2x width (4x total cells), not sqrt-scaled the way plates.py's node_density is.
    height, width = climate_grid.grid_dimensions(2.0)
    assert height == climate_grid.GRID_HEIGHT * 2
    assert width == climate_grid.GRID_WIDTH * 2
