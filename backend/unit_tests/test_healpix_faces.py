"""Finite-volume HEALPix shared-face topology and geometry (#1088)."""
import astropy.units as u
import numpy as np
import pytest
from astropy_healpix import HEALPix

from app.healpix_faces import build_transport_faces


@pytest.mark.parametrize('nside', [1, 2, 4])
def test_closed_sphere_edges_exclude_corner_contacts(nside):
    faces = build_transport_faces(nside)
    npix = 12 * nside**2
    assert len(faces.cell_i) == 2 * npix
    assert np.all(faces.cell_i < faces.cell_j)
    pairs = np.column_stack((faces.cell_i, faces.cell_j))
    assert len(np.unique(pairs, axis=0)) == len(pairs)
    np.testing.assert_array_equal(np.bincount(pairs.ravel(), minlength=npix), 4)
    neighbours = HEALPix(nside=nside, order='nested').neighbours(np.arange(npix)).T
    assert np.all(np.any(neighbours[faces.cell_i] == faces.cell_j[:, None], axis=1))
    assert np.all(np.any(neighbours[faces.cell_j] == faces.cell_i[:, None], axis=1))
    assert np.count_nonzero(neighbours >= 0) > 2 * len(pairs)
    lon, lat = HEALPix(nside=nside, order='nested').healpix_to_lonlat(np.arange(npix))
    lon, lat = lon.to_value(u.rad), lat.to_value(u.rad)
    centers = np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))
    assert np.all(np.sum(faces.normal_xyz * (centers[faces.cell_j] - centers[faces.cell_i]), axis=1) > 0)
    assert np.all(faces.length_m > 0) and np.all(faces.distance_m > 0)
    np.testing.assert_allclose(np.linalg.norm(faces.midpoint_xyz, axis=1), 1, atol=1e-14)
    np.testing.assert_allclose(np.linalg.norm(faces.normal_xyz, axis=1), 1, atol=1e-14)
    np.testing.assert_allclose(np.sum(faces.midpoint_xyz * faces.normal_xyz, axis=1), 0, atol=1e-14)


def test_curved_edge_length_converges():
    coarse = build_transport_faces(2, 4)
    fine = build_transport_faces(2, 16)
    finer = build_transport_faces(2, 64)
    np.testing.assert_array_equal(coarse.cell_i, finer.cell_i)
    np.testing.assert_array_equal(coarse.cell_j, finer.cell_j)
    assert np.max(abs(fine.length_m - finer.length_m)) < np.max(abs(coarse.length_m - finer.length_m))


@pytest.mark.parametrize('nside,segments', [(0, 8), (3, 8), (2, 1), (2, 3)])
def test_invalid_geometry_parameters(nside, segments):
    with pytest.raises(ValueError):
        build_transport_faces(nside, segments)


def test_tangent_wind_projection_refines_and_handles_poles():
    from app.healpix_faces import face_normal_wind
    from app.healpix_grid import build

    errors = []
    polar_errors = []
    exceptional_errors = []
    axis = np.array([0.3, -0.4, 0.7])
    for nside in (2, 4, 8):
        grid = build(nside)
        faces = build_transport_faces(nside)
        velocity = np.cross(axis, grid.world_xyz)
        east = np.sum(velocity * grid.east, axis=1)
        north = np.sum(velocity * grid.north, axis=1)
        actual = face_normal_wind(faces, grid.world_xyz, grid.east, grid.north, east, north)
        expected = np.sum(np.cross(axis, faces.midpoint_xyz) * faces.normal_xyz, axis=1)
        error = abs(actual - expected)
        polar = abs(faces.midpoint_xyz[:, 2]) > 0.9
        exceptional = (~grid.neighbour_valid).any(axis=1)
        near_exception = exceptional[faces.cell_i] | exceptional[faces.cell_j]
        assert polar.any() and near_exception.any()
        assert np.isfinite(actual).all()
        polar_errors.append(error[polar].max())
        exceptional_errors.append(error[near_exception].max())
        errors.append(np.sqrt(np.mean(error**2)))
    for sequence in (errors, polar_errors, exceptional_errors):
        assert sequence[2] < sequence[1] < sequence[0]


def test_reversing_edge_orientation_reverses_wind():
    from dataclasses import replace
    from app.healpix_faces import face_normal_wind
    from app.healpix_grid import build

    grid = build(2)
    faces = build_transport_faces(2)
    reversed_faces = replace(faces, cell_i=faces.cell_j, cell_j=faces.cell_i, normal_xyz=-faces.normal_xyz)
    east, north = np.sin(grid.lat_rad), np.cos(grid.lon_rad)
    wind = face_normal_wind(faces, grid.world_xyz, grid.east, grid.north, east, north)
    reverse = face_normal_wind(reversed_faces, grid.world_xyz, grid.east, grid.north, east, north)
    np.testing.assert_allclose(reverse, -wind, atol=1e-14)


def test_cached_projection_matches_parallel_transport():
    from app import healpix_faces
    from app.healpix_grid import build

    grid = build(4)
    faces = build_transport_faces(4)
    east, north = np.sin(grid.lat_rad), np.cos(grid.lon_rad)
    basis = (grid.world_xyz, grid.east, grid.north)
    projection = healpix_faces.prepare_face_wind(faces, *basis)
    expected = healpix_faces.face_normal_wind(faces, *basis, east, north)
    np.testing.assert_allclose(projection.apply(east, north), expected, atol=1e-15)
