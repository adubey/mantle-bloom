"""River incision demand in metres, before erosion applies material limits (#1371)."""

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .hydrology_routing import discharge_m3_s_to_flow_accum_mm_yr

RIVER_FLOW_EXPONENT = 0.5
RIVER_SLOPE_EXPONENT = 1.0
# A river preferentially re-carves its own established channel (real rivers meander within,
# not across, their valley). Channel depth is a real length (meters), so these values are
# plain physical quantities, not tied to any grid/unit convention that would need
# re-derivation.
CHANNEL_EROSION_BOOST = 0.6
CHANNEL_BOOST_REFERENCE_M = 200.0


@dataclass(frozen=True, kw_only=True)
class RiverIncisionInputs:
    """Borrow (N,) arrays read-only in routing order for one call. Breach surge
    uses the mm/yr-equivalent erosion scale and never adds physical discharge.
    """

    discharge_m3_s: np.ndarray
    breach_surge_accum: np.ndarray
    slope: np.ndarray
    channel_depth_m: np.ndarray
    years: float
    multiplier: float
    coefficient: float
    # A march needs the opening terrain to simulate cuts on private arrays.
    max_channel_depth_m: float
    elevation_m: np.ndarray
    crust_m: np.ndarray
    mantle_lithosphere_m: np.ndarray
    cover_m: np.ndarray
    craton_keep: np.ndarray
    removable_m: np.ndarray


@dataclass(frozen=True)
class RoutingUpdate:
    """Last slice's targets and discharge, plus new notches beyond the opening solve."""

    flow_target: np.ndarray
    discharge_m3_s: np.ndarray
    extra_notch_m: np.ndarray


@dataclass(frozen=True)
class RiverIncision:
    """Per-node demand and optional replacement routing for erosion to publish.
    Cuts on working terrain can widen the opening drop limit as a valley deepens.
    """

    demand_m: np.ndarray
    working_cut_m: np.ndarray | float = 0.0
    routing: RoutingUpdate | None = None


RiverIncisionModel = Callable[[RiverIncisionInputs], RiverIncision]


def stream_power_demand_m(
    discharge_m3_s: np.ndarray, breach_surge_accum: np.ndarray, slope: np.ndarray,
    prior_channel_depth: np.ndarray, multiplier: float, dt_myr: float, coefficient: float,
) -> np.ndarray:
    """Stream-power detachment from fixed-reference discharge plus erosion-only breach force."""
    water_accum_m = discharge_m3_s_to_flow_accum_mm_yr(discharge_m3_s) / 1000.0
    erosion_flow_m = water_accum_m + breach_surge_accum / 1000.0
    channel_boost = 1.0 + CHANNEL_EROSION_BOOST * np.clip(prior_channel_depth / CHANNEL_BOOST_REFERENCE_M, 0.0, 1.0)
    return (
        coefficient * multiplier * channel_boost
        * np.power(np.clip(erosion_flow_m, 0.0, None), RIVER_FLOW_EXPONENT)
        * np.power(slope, RIVER_SLOPE_EXPONENT) * dt_myr
    )


def single_step(inputs: RiverIncisionInputs) -> RiverIncision:
    """Apply stream power over the whole interval with the opening routing."""
    return RiverIncision(stream_power_demand_m(
        inputs.discharge_m3_s, inputs.breach_surge_accum, inputs.slope, inputs.channel_depth_m,
        inputs.multiplier, inputs.years / 1_000_000.0, inputs.coefficient,
    ))
