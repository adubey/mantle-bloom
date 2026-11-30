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
