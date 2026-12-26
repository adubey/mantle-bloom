"""Save-format exception hierarchy shared by persistence, NPZ and sparse-quad loaders.

Lives in a dependency-free module so deserialization code (`sparse_quad_patch.__setstate__`)
and `npz_save` can raise or catch save-format errors without importing `persistence` and
pulling the save loader into the simulation import cycle (#1341).
"""

from __future__ import annotations


class SaveFormatError(ValueError):
    """A save this build can't load. The message is meant for the user."""


class CorruptSaveError(SaveFormatError):
    """The bytes aren't a readable mantle-bloom save, or the save contradicts itself."""


class UnsupportedSaveVersionError(SaveFormatError):
    """A save (or one of its plates) in a format version this build doesn't read."""
