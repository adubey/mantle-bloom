"""Shared spherical latitude-band weights for the RFC 0022 reference and model."""

import numpy as np


def band_weights(latitude: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Cell-area latitude weights for a band, including fractions of boundary cells."""
    latitude = np.asarray(latitude, dtype=np.float64)
    if latitude.ndim != 1 or len(latitude) < 2 or np.any(np.diff(latitude) <= 0):
        raise ValueError("Latitude must be a strictly increasing one-dimensional grid")
    faces = np.empty(len(latitude) + 1)
    faces[1:-1] = (latitude[:-1] + latitude[1:]) / 2
    faces[0], faces[-1] = -90.0, 90.0
    south = np.maximum(faces[:-1], lo)
    north = np.minimum(faces[1:], hi)
    return np.where(north > south, np.sin(np.radians(north)) - np.sin(np.radians(south)), 0.0)
