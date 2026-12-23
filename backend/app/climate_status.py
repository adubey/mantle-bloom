"""What the world's climate availability is called on the wire (GitHub #1295).

Kept free of numpy and the simulation so the hosted proxy, which answers from checkpoint
summaries without loading a world, can use the same words as the simulator.

`available`: the world has a climate for its current plate geometry. `off`: it does not simulate
climate. `pending`: climate is on but not yet solved for the current geometry (it needs one step).
"""

from __future__ import annotations

AVAILABILITIES = ("available", "pending", "off")

MESSAGES = {
    "off": "Climate and biomes are off for this world. Enable them in Controls, then advance one step.",
    "pending": "Climate has not been recalculated for the current plate geometry. Advance one step.",
}

# The map views and overlay layers drawn from the climate; the others are terrain and plate state.
CLIMATE_GUEST_VIEWS = ("biome", "combined")
CLIMATE_OVERLAY_LAYERS = (
    "temperatureLayer", "humidityLayer", "precipitationLayer", "windLayer", "oceanCurrentsLayer",
)


def unavailable_detail(availability: str) -> dict:
    """The `detail` of a `409` for a read that needs a climate the world does not have."""
    availability = availability if availability in MESSAGES else "off"
    return {"code": "climate_unavailable", "availability": availability, "message": MESSAGES[availability]}


def effective_view(view: str, availability: str | None) -> str:
    """The shared map view actually shown: the owner's biome-bearing choice falls back to
    Elevation while the world has no current climate. The owner's saved choice is untouched."""
    return "elevation" if view in CLIMATE_GUEST_VIEWS and availability != "available" else view
