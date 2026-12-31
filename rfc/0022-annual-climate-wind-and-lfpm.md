# RFC 0022: Climatological Geostrophic-Ekman wind and Linear Feedback Precipitation Model

**Status:** Accepted (revised 2026-12-10 for the recycling bound; revised 2026-12-03 for ocean wind terrain; revised 2026-12-02 for Phase 5 coverage; revised 2026-12-01 for Phase 3 climate coupling; revised 2026-12-01 for Phase 2 HEALPix moisture; revised 2026-12-01 for Phase 1 HEALPix wind spec and density grid mapping; revised 2026-12-01 for owner MVP acceptance of G4; revised 2026-11-30 for owner MVP acceptance of G3; revised 2026-11-30 for the G3 polar cohort criterion; revised 2026-11-30 after the G3 held-out evaluation; revised 2026-11-30 for the G3 mountain-transect scorecard; revised 2026-11-30 for the coarse two-solstice MVP; revised 2026-11-30 for HEALPix climate transport; revised 2026-11-30 for HEALPix G1; revised 2026-11-29 for Rust-first MVP plan and wind/solver fallbacks; owner confirmation 2026-11-29)

**Tracking:** [#1081](https://github.com/adubey/mantle-bloom/issues/1081); HEALPix G1 investigation [#1085](https://github.com/adubey/mantle-bloom/issues/1085)
**Date:** 2026-11-29
**Related:** Supersedes/invalidates [RFC 0019](abandoned/0019-conservative-atmospheric-moisture.md) (tracking [#898](https://github.com/adubey/mantle-bloom/issues/898), [#1048](https://github.com/adubey/mantle-bloom/issues/1048), [#1054](https://github.com/adubey/mantle-bloom/issues/1054)); related to [RFC 0015](0015-frozen-water-in-physical-units.md), [RFC 0016](abandoned/0016-effective-land-water-store.md) (withdrawn), [#522](https://github.com/adubey/mantle-bloom/issues/522), [#526](https://github.com/adubey/mantle-bloom/issues/526), [#530](https://github.com/adubey/mantle-bloom/issues/530), [#534](https://github.com/adubey/mantle-bloom/issues/534), [#944](https://github.com/adubey/mantle-bloom/issues/944)

- **Revisions:** Dated entries, newest first, are in the [Revision note](#revision-note) near the end.

## Problem

Mantle-Bloom evolves continental topography, drainage networks, lakes, and glaciers across tectonic steps of $10^4$ to $10^6$ years. Across those timescales, surface morphology is shaped by the steady-state climatological mean of surface wind stress and annual precipitation rather than transient daily weather. Both halves of the current atmospheric model—wind generation (`atmosphere_cfd.py` and `climate.compute_wind`) and moisture/precipitation (`climate.py` and RFC 0019's proposed single-component budget)—fail to represent the controlling physics within the simulator's runtime budget.

This violates five [simulation design principles](../docs/design-principles.md):

- **Principle 6 (*account for material through every process*):** Production `climate.py` clamps humidity to `[MIN_BACKGROUND_HUMIDITY_G_KG, MAX_HUMIDITY_G_KG]`, caps moisture-flux convergence at `MFC_CONVERGENCE_MAX_G_KG`, resets ocean cells to `open_water_humidity_g_kg` without recording evaporation, and adds precipitation on slopes and convergence zones without debiting carried humidity.
- **Principle 5 (*explicit and consistent units*):** Near-surface specific humidity (`humidity_g_kg`) acts simultaneously as an advected mass proxy, an ocean boundary reset, and a linear multiplier (`PRECIP_MM_PER_G_KG`) to annual rainfall in mm/yr, with no consistent column-water inventory or flux divergence.
- **Principle 3 (*model fast processes in aggregate over long steps*):** `atmosphere_cfd.py` integrates shallow-water equations on a HEALPix grid for `SECONDS_PER_TECTONIC_STEP = 86400.0` (one simulated day) per tectonic step, producing an unrelaxed transient snapshot rather than an annual or seasonal equilibrium, while annual-mean insolation averages away monsoonal reversals.
- **Principle 8 (*let each process follow its own physics*):** `climate.compute_wind` omits aerodynamic surface roughness $z_0$ over land (so lowland speeds stay near ocean values, roughly $2\times$ ERA5 reanalysis speeds; `#534`) and deflects air around mountains using heuristic cancel-and-redirect (`_mountain_deflection`) and backward wake walks (`_mountain_wake_factor`) instead of pressure-balanced boundary-layer dynamics and Froude-number blocking.
- **Principle 11 (*keep the planet moving at a useful pace*):** `atmosphere_cfd.py` runs up to `MAX_SUBSTEPS_PER_STEP = 2000` explicit CFL substeps per tectonic step (the reason `World.wind_model` defaults to `"diagnostic"`), yet still lacks baroclinic energy conversion and collapses to $0.42\text{--}0.66\times$ of `climate.planetary_wind` despite `WIND_FORCING_RELAXATION_PER_S = 1.0e-4` (`#530`).

### Measured failure of RFC 0019 and current moisture transport

On `origin/main`, `climate.py` estimates moisture via decoupled 1D zonal and meridional passes (`_humidity_zonal_sweep`, `_humidity_meridional_sweep`), instantaneous upslope extraction (`_orographic_retained_fraction`), a convergence term (`compute_moisture_flux_convergence`), and synthetic spectral Gaussian noise (`_coherent_noise` with `HUMIDITY_NOISE_STD_G_KG` and `MFC_NOISE_STD_G_KG`) to break horizontal banding.

RFC 0019 sought to replace those sweeps with a conservative single-component column-water budget (`P = W / \tau_p` plus ridge interception), keeping wind unchanged. Under owner-preregistered evaluation (`#898`, `#1048`, `#1054`), that approach failed its regional pattern criteria:

1. **Formal G3 failure after three tuning rounds (`#898`):** In [the three-round tuning record](../analysis/rfc0017/g3-three-round-plan.md#three-round-disposition-g3-failed-by-owner-exception), the best eligible conservative candidate (`alpha=1, L=1,500 km`) produced a worst inland-to-coast precipitation ratio of `1.515` on the cold calibration case under CFD winds against the `0.6` limit (interior wetter than coast). The stronger `alpha=2` arm lowered that ratio to `1.300` while dropping inland rain retention to `77.5%`, violating the `80%` safeguard.
2. **Weak or inverted rain shadows (`#1048`, `#1054`):** On the calibration packet (`PR #1050`) using local development save `seed910211954-221.6myr.bloom` (not available for download; metrics summarized in `#1054`), the frozen `ridge_025` candidate achieved global water closure (`2.64e-16` relative residual) but produced *negative* median 3-cell windward-minus-lee rainfall contrasts (`-0.387`, `-0.082`, `-5.546`, and `-8.539 mm/yr`) across the four solver/wind modes, with windward slopes wetter than leeward slopes in only `36.6%` to `45.8%` of overlapping transects (similar to the `35.5%` to `48.8%` range on two previously exposed density-4 worlds, where median lee-side reductions were only `0.52` to `6.25 mm/yr`). Independent packet reviewers rated rain shadows weak/absent and dry interiors inconclusive.
3. **What the evidence does *not* show:** Exact global ledger closure alone does not generate recognizable rain shadows or dry interiors. Furthermore, the experimental delayed-condensate diagnostic in `#1048` only moved intercepted water on the coarse surface graph without cloud-vapor re-evaporation equilibrium or leeward drying; it does not test a complete linear orographic precipitation model.

At the owner's direction (`#1054`) and building on the architectural specification in `mantle-bloom-annual-climate-model-proposal.pdf`, this RFC proposes a unified replacement for both RFC 0019's moisture budget and the split `atmosphere_cfd.py` / `climate.compute_wind` wind architecture. Once accepted and verified through its gates, this RFC invalidates and supersedes RFC 0019.

### MVP target outcomes and why Track 1 stalled

To ship a physically grounded Minimal Viable Product (MVP) without getting stuck on full Earth-reanalysis matching, this RFC defines concrete target climatology outcomes (`0–6000+ mm/yr` annual precipitation) and explicit fallback paths:

1. **Latitudinal rain bands modulated by land and ocean currents:** An intense equatorial ITCZ rain belt (`~2000–4000+ mm/yr`), arid subtropical high-pressure belts (`~20°–35°`, especially dry along subtropical west coasts cooled by eastern-boundary currents), wet mid-latitude storm-track belts (`~40°–60°`) extending into wet plumes downwind of warm western-boundary ocean currents, and dry polar caps (`< 250 mm/yr`).
2. **Distinct orographic rain shadows:** Sharp windward precipitation maxima on coastal and continental mountain ranges paired with deep, persistent leeward dry shadows.
3. **Dry continental interiors:** Progressive inland moisture decay across large continents, with land evapotranspiration returned to the air as per-cell recycling, bounded at 0.5 (see §3.2).
4. **Conserved budget and fast execution:** Exact finite-volume atmospheric water closure and density-4 (HEALPix `nside=128`) runtime strictly below G0's `0.29765 s` ceiling via a **Rust-first** implementation (`backend/rust/`).

**Why Track 1 stalled (`#1078`, `PR #1079`):** After `PR #1077` replaced the three-cell zonal pressure-belt basis with an unproven temperature-potential pressure model and gated all downstream work on matching ±25% seasonal vector and hourly scalar speeds across all 17 ocean latitude bands × 4 seasons plus transient wind–moisture covariance, the fixed-height isothermal candidate produced poleward-increasing sea-level pressure (opposing mid-latitude westerlies; passing 4–5 of 17 bands), even observed ERA5 seasonal MSLP passed only 6–8 of 17 bands in the single-slab balance, and WeatherBench2's climatology Zarr yielded zero finite wind–humidity pairs (while full hourly ERA5 requires ~1.75 TB across 525,936 object requests). Rather than leaving G2–G4 blocked indefinitely on an atmospheric GCM wind-tuning loop, this revision specifies a Rust-first MVP implementation plan with tiered fallbacks across wind, solver, pattern modulation, and hydrology coupling, while preserving clean extension seams for future wind and climate improvements.

## Proposed solutions

In nature, large-scale planetary surface winds are governed by the balance between horizontal pressure gradients (set by latitudinal radiative heating, the three-cell meridional circulation, and land-sea thermal contrast), the Coriolis force, and turbulent boundary-layer drag over rough surfaces [[Marshall & Plumb, 2008]](#ref-marshallplumb2008). Across geological timescales, seasonal migration of the thermal equator (the Intertropical Convergence Zone, ITCZ) and continental thermal lows/highs drive monsoon reversals that vanish if only annual-mean solar forcing is used. When airflow meets mountain barriers, kinetic versus potential energy partitioning (the mountain Froude number $Fr = U / (N h_m)$) determines whether air rises over the ridge or deflects laterally around it.

Orographic precipitation and continental moisture penetration depend on two coupled atmospheric moisture phases rather than instant terrain-slope removal [[Smith & Barstad, 2004]](#ref-smithbarstad2004; [Hergarten & Robl, 2022]](#ref-hergartenrobl2022). First, rising air cools and condenses vapor into cloud water and hydrometeors over a finite condensation timescale $\tau_c$, which then fall out over a hydrometeor fallout timescale $\tau_f$ (advecting precipitation onto windward slopes and across crests rather than spiking on single cells). Second, as air descends the lee slope, adiabatic warming raises equilibrium vapor capacity and re-evaporates remaining cloud water, shutting off lee precipitation while leaving a moisture-depleted air column downwind. In the Linear Feedback Precipitation Model (LFPM 1.0) of [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022), linear cloud re-evaporation with thermodynamic equilibrium ratio $\beta = Q_v / Q_c$ produces two distinct spatial scales from a single coupled system: a short orographic adjustment scale $L_s \approx 2\text{--}5\text{ km}$ that smooths terrain roughness physically, and a long continental moisture transport scale $L_l \approx 500\text{--}1000\text{ km}$ matching empirical observations of precipitation decay across continents [[Makarieva et al., 2009]](#ref-makarieva2009).

### Alternatives considered

1. **Option A — 4-Season Geostrophic-Ekman Wind Solver + 2D Spherical Finite-Volume LFPM (Recommended):**
   Replace both `atmosphere_cfd.py` and the heuristic `compute_wind` / 1D moisture sweeps with: (i) a closed-form diagnostic Geostrophic-Ekman planetary boundary layer (PBL) wind solver with surface roughness $z_0$ and Froude-number blocking evaluated at four cardinal astronomical seasons (January, April, July, October); and (ii) a steady-state, two-component 2D spherical finite-volume LFPM solve ($W_v, W_c$ in $\text{kg/m}^2$) per season, fed by bulk aerodynamic ocean/lake evaporation [[EUMETSAT SAF CM, 2011]](#ref-eumetsat2011) and per-cell vegetation recycling (§3.2), averaged into annual precipitation and wind.
   - *Trade-offs:* Replaces the prognostic CFD wind state completely (keeping legacy fields only for old save compatibility); solves four steady sparse linear systems per `compute_climate` call (or one when `axial_tilt_deg == 0`), requiring linear-time solver performance (`< 1.5×` current diagnostic climate cost at density 4).

2. **Option B — Retain Single-Component Column Budget (RFC 0019) + Planar Fourier Smith-Barstad Filter:**
   Keep RFC 0019's single-component $W$ advection and apply the [[Smith & Barstad, 2004]](#ref-smithbarstad2004) linear Fourier transfer function locally over topography.
   - *Trade-offs:* The planar Fourier model is not natively conservative on a curved sphere, produces negative precipitation in strong lee subsidence unless truncated (which violates Principle 6 mass closure), over-predicts rain on high plateaus unless modified [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022), and leaves `climate.compute_wind`'s missing land roughness and single-season monsoon blindness unfixed. Single-component moisture models without cloud re-evaporation also struggle to separate orographic smoothing from long-range continental decay [[Garcia-Castellanos & Jiménez-Munt, 2015]](#ref-garciacastellanos2015).

3. **Option C — Full Multi-Day Prognostic Moist Shallow-Water / Primitive-Equation CFD:**
   Add prognostic $W_v, W_c$, bulk evaporation, and baroclinic thermal forcing to `atmosphere_cfd.py` and integrate for tens of simulated days per tectonic step to reach climatological equilibrium.
   - *Trade-offs:* Violates Principle 11 due to CFL-limited sub-stepping ($\sim 10^4$ substeps for 30+ simulated days per tectonic step, $> 10\times$ slower), adds persistent state migration, and repeats the tuning fragility documented in RFC 0019's rejected Option C.

### Recommendation

Adopt **Option A**. It directly resolves the failure modes of both RFC 0019 (exact conservation without rain shadows) and `atmosphere_cfd.py` / `climate.compute_wind` (velocity collapse, missing land roughness, missing seasonal monsoons), keeps zero persistent atmospheric state, preserves exact finite-volume water closure, and scales linearly $O(N)$ with grid size.

## Design

### Physical units and conventions

All internal climate quantities use explicit SI units:

| Quantity | Symbol | Units | Conversion / Reference |
|---|---|---|---|
| Grid latitude, longitude | $\phi, \lambda$ | $\text{rad}$ | HEALPix cell centers for wind and LFPM; $a = 6.371\times 10^6\text{ m}$ (`plates.PLANET_RADIUS_KM * 1000`) |
| Cell surface area | $A_i$ | $\text{m}^2$ | $4\pi a^2/(12\,\mathrm{nside}^2)$; cells sum to $4\pi a^2$ |
| Surface pressure | $P_s$ | $\text{Pa}$ | Reference sea-level pressure $P_0 = 101325\text{ Pa}$ |
| Surface wind (10 m) | $\mathbf{u}_s = (u_s, v_s)$ | $\text{m/s}$ | Eastward ($u_s$), northward ($v_s$) |
| Column water mass (vapor, cloud) | $W_v, W_c$ | $\text{kg/m}^2$ | Numerically equal to mm of liquid water equivalent ($\rho_{\text{water}} = 1000\text{ kg/m}^3$) |
| Specific humidity | $q_{\text{air}}, q_{\text{sat}}$ | $\text{kg/kg}$ | Exposed as `humidity_g_kg = 1000.0 * q_air` in $\text{g/kg}$ |
| Moisture flux (evap, precip) | $E, P$ | $\text{kg}/(\text{m}^2\cdot\text{s})$ | Annualized rate: $P_{\text{mm/yr}} = P \times 365.25 \times 86400$ ($1\text{ mm/yr} \approx 3.1688\times 10^{-8}\text{ kg}/(\text{m}^2\cdot\text{s})$) |

**Scale check against Earth climatology:** Using [[Trenberth, 1998]](#ref-trenberth1998) global-mean precipitable water $\overline{W} \approx 24.6\text{ kg/m}^2$ and precipitation $\overline{P} \approx 2.69\text{ mm/day} \approx 3.11\times 10^{-5}\text{ kg}/(\text{m}^2\cdot\text{s})$, global residence time is $\tau_p = \overline{W}/\overline{P} \approx 9.1\text{ days}$. With $\tau_c \approx \tau_f \approx 1500\text{ s}$ and sea-level equilibrium $\beta_0 \approx 10$, the LFPM effective residence time is $\tau_{\text{eff}} \approx \tau_f (1 + \beta_0) \approx 4.6\text{ hours}$ in precipitating updrafts and $L_l \approx |\mathbf{v}|\tau_f(1+\beta_0) \sim 600\text{ km}$ at $|\mathbf{v}| = 10\text{ m/s}$ across continents, while global ocean/land recycling yields global mean residence times in the $5\text{--}12\text{ day}$ range, with ~87% ocean evaporation share and ~78% ocean precipitation share [[Oki & Kanae, 2006]](#ref-okikanae2006) as non-rigid Earth sanity checks.

---

### Part 1: Rust 4-Season Climatological Wind Engine (Fallback Ladder W1 → W2 → W3)

#### 1.1 Seasonal insolation, ocean-current ordering, and surface temperature

To capture monsoonal wind reversals and seasonal ITCZ migration, the solver evaluates $K \in \{1, 2, 4\}$ cardinal astronomical snapshots (MVP $K=2$ with the two solstices $\delta_k = \pm\epsilon_{\text{tilt}}$, where $\epsilon_{\text{tilt}} = \text{radians}(\text{world.axial\_tilt\_deg})$. The four-season comparison adds two equinox snapshots). When `abs(world.axial_tilt_deg) <= 1e-6`, all seasons are identical, so the solver runs once ($K=1$) and skips duplicate solves. An optional `thermal_phase_lag_rad` parameter (default `0.0` for MVP) is reserved on `ClimateSeasonConfig` so future extensions can add ocean-buffered spring/autumn asymmetry or a 12-month cycle.

For each season $k$, the daily-mean top-of-atmosphere insolation at latitude $\phi$ is:

$$S(\phi, \delta_k) = \frac{S_0 \cdot m_{\text{solar}}}{\pi} \left[ h_0 \sin\phi \sin\delta_k + \cos\phi \cos\delta_k \sin h_0 \right]$$

where $S_0 = 1361.0\text{ W/m}^2$ (`SOLAR_CONSTANT_W_M2`), $m_{\text{solar}} = \text{world.solar\_multiplier}$, and $h_0 = \arccos(\text{clip}(-\tan\phi \tan\delta_k, -1, 1))$ is the sunset hour angle (handling polar day $h_0=\pi$ and polar night $h_0=0$ cleanly).

Because continental crust has low effective thermal capacity compared to the oceanic mixed layer, land surface temperature responds strongly to seasonal insolation departures from the annual mean, whereas ocean SST remains buffered around its **current-advected** annual-mean distribution:

$$T_{\text{land}}^{(k)}(\phi, \lambda) = T_{\text{land,annual}}(\phi, \lambda) + \alpha_{\text{land,seas}} \cdot \Delta T_{\text{insol}}(\phi, \delta_k) - \Gamma \max(z_s, 0) - \Delta T_{\text{ice\_age}}$$

$$T_{\text{ocean}}^{(k)}(\phi, \lambda) = T_{\text{ocean,advected}}(\phi, \lambda) + \alpha_{\text{ocean,seas}} \cdot \Delta T_{\text{insol}}(\phi, \delta_k) - \Delta T_{\text{ice\_age}}$$

where $\Delta T_{\text{insol}}(\phi, \delta_k) = \Delta T_{\text{seas,scale}} \cdot (S(\phi, \delta_k) - \bar{S}(\phi)) / S_{\text{ref}}$, $\Gamma = 0.0065\text{ K/m}$ (`LAPSE_RATE_C_PER_KM`), $\alpha_{\text{land,seas}} \approx 0.7$ and $\alpha_{\text{ocean,seas}} \approx 0.15$ represent land-vs-ocean thermal inertia contrast (with ocean clamped above freezing $-2^\circ\text{C}$), and $\Delta T_{\text{ice\_age}} = \text{ice\_age\_cooling\_c}(\text{world})$.

**Ocean-current-first ordering:** Annual-mean winds from the seasonal wind pass first drive `compute_ocean_currents` and `advect_ocean_temperature` to produce the current-advected SST field $T_{\text{ocean,advected}}(\phi, \lambda)$ (carrying warm equatorial water poleward along western boundaries and cool water equatorward along eastern boundaries) *before* evaluating the seasonal SST snapshots $T_{\text{ocean}}^{(k)}$ passed into LFPM. This directly couples ocean currents into Clausius-Clapeyron evaporation $q_{\text{sat}}(T_{\text{ocean}}^{(k)})$ and coastal precipitation asymmetry. Annual-mean `land_temperature_c` and `ocean_temperature_c` continue to use the calibrated baselines (`compute_land_temperature`, `compute_ocean_temperature_baseline`, and `advect_ocean_temperature`) so existing downstream calibrations (biomes, sea ice, glaciers) do not shift unexpectedly on annual temperature alone.

#### 1.2 Surface pressure & wind tiers (Fallback Ladder W1 → W2 → W3)

> **Correction to draft PDF Eq. (4):** The draft PDF wrote $P_s = P_0 \exp(-g H_{\text{trop}} / (R_d \langle T \rangle))$, which makes $P_s$ *increase* monotonically with column temperature $\langle T \rangle$ and sets pressure at the ground to $\sim 300\text{ hPa}$ instead of sea-level pressure $\sim 1013\text{ hPa}$. Physically, a warmer air column expands vertically (larger scale height), lowering *sea-level* surface pressure beneath warm thermal lows (ITCZ, summer continents) and raising it beneath cold dense air (winter continents, polar highs) [[Marshall & Plumb, 2008]](#ref-marshallplumb2008).

As demonstrated in `#1078`, a purely isothermal 1000 m column temperature potential reverses the mid-latitude meridional pressure gradient because poleward cooling raises sea-level pressure monotonically toward the poles, suppressing westerlies. To guarantee physically directed winds for the MVP while keeping a clean seam for future baroclinic or temperature-potential upgrades, wind generation uses a **three-tier fallback ladder** behind one shared `WindModel` interface in Rust (`backend/rust/src/climate_wind.rs`):

1. **W1 (Primary MVP — Hybrid Planetary Pressure-Belt + Land–Sea Thermal Geostrophic-Ekman):**
   Restores the smooth $C^2$ three-cell planetary pressure-belt basis $P_{\text{zonal}}(\phi, \delta_k)$ (ITCZ trough near $\phi_{\text{ITCZ}} = \eta_{\text{ITCZ}}\delta_k$ at $\sim 1009\text{ hPa}$, subtropical high ridges near $\phi_{\text{eff}} = \pm 30^\circ$ at $\sim 1020\text{ hPa}$, subpolar lows near $\phi_{\text{eff}} = \pm 60^\circ$ at $\sim 998\text{ hPa}$, and polar caps toward $\pm 90^\circ$ at $\sim 1015\text{ hPa}$) superposed with the smoothed land–sea and ocean-current baroclinic thermal anomaly:
   $$P_s^{(k)}(\phi, \lambda) = P_{\text{zonal}}(\phi, \delta_k) - \gamma_P \left( T_{\text{sl,smooth}}^{(k)}(\phi, \lambda) - \overline{T}_{\text{sl,smooth}}^{(k)}(\phi) \right)$$
   where $T_{\text{sl}}^{(k)} = \text{where}(\text{is\_ocean}, T_{\text{ocean}}^{(k)}, T_{\text{land}}^{(k)} + \Gamma \max(z_s, 0))$ is smoothed over synoptic scale $L_P \approx 1000\text{ km}$ (using spherical HEALPix operators) and $\gamma_P \approx 70\text{ Pa/K}$. Over a $+15\text{ K}$ warm summer continent, $\Delta P \approx -10.5\text{ hPa}$ draws maritime monsoons onshore; over a $-20\text{ K}$ winter continent, $\Delta P \approx +14\text{ hPa}$ drives dry offshore winter monsoons, while $P_{\text{zonal}}$ guarantees realistic trade winds, mid-latitude westerlies, and polar easterlies.
2. **W2 (Wind Fallback A — Kinematic Three-Cell Belt + Thermal Monsoon + Roughness & Blocking):**
   If W1 fails G1 physical checks on any regime after bounded calibration, switch the `WindModel` selector to a direct Rust kinematic three-cell belt wind field (smooth zonal trades/westerlies/polar easterlies and Ekman cross-isobar convergence shifted by $\phi_{\text{ITCZ}}(\delta_k)$) plus a smoothed thermal-gradient monsoon perturbation $\Delta\mathbf{u}_{\text{monsoon}} \propto \nabla_h T_{\text{sl,smooth}}^{(k)}$, then apply the exact same aerodynamic $z_0$ overland slowdown and Froude-number mountain blocking (§1.4).
3. **W3 (Wind Fallback B — Emergency Decoupling):**
   If both W1 and W2 stall in G1, wrap the existing diagnostic `climate.compute_wind` formulation in Rust/Python with seasonal ITCZ latitude shift $\phi_{\text{ITCZ}}(\delta_k)$ and aerodynamic $z_0$ overland slowdown so LFPM precipitation and G2/G3 validation can proceed independently of wind-model iteration.

#### 1.3 Singularity-free Geostrophic-Ekman PBL wind balance

> **Correction to draft PDF Eqs. (8) & (11):** Discontinuous $\text{sign}(f)$ at $\phi = 0$ and the PDF's $-\text{sign}(f)(\hat{\mathbf{z}}\times\mathbf{u}_g)\sin\alpha$ sign error would turn wind *away* from low pressure and create a jump at the equator. Using the exact steady-state Guldberg-Mohn / Ekman linear-friction balance removes both issues analytically [[Marshall & Plumb, 2008]](#ref-marshallplumb2008).

In the planetary boundary layer of depth $\delta_{\text{PBL}} \approx 1000\text{ m}$, steady horizontal momentum balances Coriolis acceleration, horizontal pressure gradient, and turbulent surface drag:

$$f \hat{\mathbf{z}} \times \mathbf{u}_s + r \mathbf{u}_s = -\frac{1}{\rho_0} \nabla_h P_s$$

where $f = 2\Omega\sin\phi$ ($\Omega = 7.2921\times 10^{-5}\text{ rad/s}$), $\rho_0 = 1.2\text{ kg/m}^3$, and $\nabla_h P_s = \left(\frac{1}{a\cos\phi}\frac{\partial P_s}{\partial\lambda},\; \frac{1}{a}\frac{\partial P_s}{\partial\phi}\right)$. Solving the $2\times 2$ linear system analytically yields:

$$u_s = -\frac{1}{\rho_0 (f^2 + r^2)}\left(r \frac{\partial P_s}{\partial x} + f \frac{\partial P_s}{\partial y}\right), \qquad v_s = -\frac{1}{\rho_0 (f^2 + r^2)}\left(r \frac{\partial P_s}{\partial y} - f \frac{\partial P_s}{\partial x}\right)$$

where $\partial P_s / \partial x = \frac{1}{a \cos\phi}\frac{\partial P_s}{\partial\lambda}$ and $\partial P_s / \partial y = \frac{1}{a}\frac{\partial P_s}{\partial\phi}$ (evaluated with a polar-regular spherical tangent gradient on HEALPix). Note the behavior:
- **Equatorial smoothness:** At $\phi = 0$, $f = 0$, giving $\mathbf{u}_s = -\frac{1}{\rho_0 r}\nabla_h P_s$ (pure frictionally balanced down-gradient flow into the ITCZ) with no singularity or `sign(f)` discontinuity.
- **Correct cross-isobar turning:** In the Northern Hemisphere ($f > 0$), for subtropical high south to ITCZ north ($\partial P_s / \partial y > 0, \partial P_s / \partial x = 0$), $u_s < 0$ (easterly trade wind) and $v_s < 0$ (equatorward toward low pressure), turning across isobars toward low pressure by $\tan\alpha_{\text{cross}} = r/|f|$. In the Southern Hemisphere ($f < 0$, $\partial P_s / \partial y < 0$ from SH subtropical high north to ITCZ), $u_s < 0$ (easterly) and $v_s > 0$ (equatorward).
- **Roughness-dependent drag $r$:** From neutral logarithmic boundary-layer theory, the 10 m drag coefficient is:
  $$C_d = \left(\frac{\kappa}{\ln(10.0 / \max(z_0, 10^{-6}))}\right)^2, \qquad \kappa = 0.4$$
  with aerodynamic roughness length $z_0$:
  - Open ocean (`is_ocean`): $z_0 = 2.0\times 10^{-4}\text{ m}$ ($C_d \approx 1.37\times 10^{-3}$),
  - Flat/lowland land ($z_s \le 500\text{ m}$, moderate/sparse cover): $z_0 = 0.03\text{ m}$ ($C_d \approx 4.76\times 10^{-3}$),
  - Elevated/forested/rugged land (ramping with terrain height/roughness or lagged forest biome): $z_0 \in [0.03, 0.8]\text{ m}$ ($C_d \approx 0.0048\text{--}0.025$).
  The effective Rayleigh friction rate is $r = C_d |\mathbf{u}_s| / \delta_{\text{PBL}} + r_{\min}$ (with small floor $r_{\min} \approx 2\times 10^{-5}\text{ s}^{-1}$ representing free-tropospheric turbulent exchange so $f=0, |\mathbf{u}_s|\to 0$ remains well-posed). Because $r(|\mathbf{u}_s|) = r_{\min} + k_d |\mathbf{u}_s|$ is strictly monotonically increasing in speed $s = |\mathbf{u}_s|$, Rust solves the scalar equation $s\sqrt{f^2 + (r_{\min} + k_d s)^2} = |\nabla_h P_s|/\rho_0$ per cell via Newton-Raphson safeguarded by bisection (reaching `< 1e-12` relative force residual in ~5–8 iterations, verified `< 1e-15` in `#1078`).

#### 1.3.1 Mean wind and effective scalar speed (MVP closure)

The seasonal vector $\overline{\mathbf{u}}_s^{(k)}=(\bar u,\bar v)$ drives LFPM advection and ridge deflection. Surface evaporation instead uses a distinct scalar speed field $U_{\mathrm{eff}}^{(k)}$. For the MVP, $U_{\mathrm{eff}}^{(k)}$ applies a bounded, smooth sub-seasonal storm-track eddy velocity floor:

$$U_{\mathrm{eff}}^{(k)}(\phi, \lambda) = \max\left(\sqrt{|\overline{\mathbf{u}}_s^{(k)}|^2 + u_{\text{eddy}}^2(\phi)},\; u_{\text{gust}}\right)$$

where $u_{\text{eddy}}(\phi)$ is a smooth latitudinal profile representing unresolved synoptic variability (peaking near `4–6 m/s` in mid-latitude storm tracks $|\phi| \approx 45^\circ\text{--}60^\circ$ and `1–2 m/s` in the tropics) and $u_{\text{gust}} = 1.0\text{ m/s}$ prevents zero-evaporation stagnation in calm doldrums. Full hourly-ERA5 eddy kinetic energy (EKE) distribution fitting, transient wind–moisture covariance ($\overline{\mathbf{u}'q'}$), and separate surface-stress moments are explicitly deferred to the post-MVP wind extension track (supported via the `WindModel` / `SeasonalWindSnapshot` seam in §3.4).

#### 1.4 Orographic deflection and Froude-number blocking

When boundary-layer wind $\mathbf{u}_s$ encounters a topographic barrier of effective ridge height $h_m = \max(z_s - z_{\text{base}}, 0)$ (where $z_{\text{base}}$ is a broad regional baseline smoothed over $\sim 500\text{ km}$), flow partitioning is governed by the mountain Froude number:

$$Fr = \frac{|\mathbf{u}_s|}{N \max(h_m, h_{\min})}$$

where $N = 0.01\text{ s}^{-1}$ is the Brunt-Väisälä buoyancy frequency and $h_{\min} = 50\text{ m}$. Define the smooth blocked fraction $b = \text{clip}(1.0 - Fr, 0.0, 1.0)$:
- **Unblocked component ($1 - b$):** Air flows over the ridge, driving orographic ascent in the LFPM via elevation forcing $\beta(H)$.
- **Blocked component ($b$):** The component of wind directed *into* the uphill smoothed terrain gradient $\hat{\mathbf{n}}_{\text{up}} = \nabla z_{\text{smooth}} / |\nabla z_{\text{smooth}}|$ (when $\mathbf{u}_s \cdot \hat{\mathbf{n}}_{\text{up}} > 0$) is redirected along the lower-elevation topographic contour tangent $\hat{\mathbf{t}}$ with lee wake damping $\kappa_{\text{wake}} \approx 0.15$:
  $$\mathbf{u}_{\text{blocked}} = (\mathbf{u}_s \cdot \hat{\mathbf{t}})\hat{\mathbf{t}} + \kappa_{\text{wake}} (\mathbf{u}_s \cdot \hat{\mathbf{n}}_{\text{up}})\hat{\mathbf{n}}_{\text{up}}$$
  $$\mathbf{u}_s^{(k)} = (1 - b)\mathbf{u}_s + b\,\mathbf{u}_{\text{blocked}}$$

At low barriers ($h_m < 500\text{ m}$ at $8\text{ m/s}$, $Fr > 1.6$), $b = 0$ and flow is unblocked; at high steep cordilleras ($h_m = 3000\text{ m}$, $Fr \approx 0.27$), $73\%$ of the low-level flow deflects laterally around the range. All smoothing, gradient, drag, and blocking passes execute natively in Rust (`climate_wind.rs`).

#### 1.5 Seasonal wind and transport averaging

Crucially, **each season $k$ drives its own LFPM moisture solve** ($\mathbf{u}_s^{(k)} \mapsto P^{(k)}, W_v^{(k)}, W_c^{(k)}$), and the annual climatological fields are the seasonal averages:

$$\overline{\mathbf{u}}_s = \frac{1}{K}\sum_{k=1}^{K} \mathbf{u}_s^{(k)}, \qquad \overline{P} = \frac{1}{K}\sum_{k=1}^{K} P^{(k)}, \qquad \overline{W}_v = \frac{1}{K}\sum_{k=1}^{K} W_v^{(k)}$$

(with $K=2$ for the MVP, $K=4$ for the comparison, or $K=1$ when `axial_tilt_deg <= 1e-6`). Solving LFPM *before* averaging winds preserves monsoonal moisture delivery: if opposing summer onshore and winter offshore winds were averaged to $\overline{\mathbf{u}}_s \approx 0$ before transport, monsoon continents would become artificially arid.

---

### Part 2: Two-Component 2D Spherical Linear Feedback Precipitation Model (LFPM)

#### 2.1 Governing conservation equations in column mass ($W_v, W_c$)

> **Correction to draft PDF Eqs. (24)–(25):** Formulating the 2D PDE in streamline flux $F_v = |\mathbf{v}| Q_v$ breaks down in 2D wherever wind speed $|\mathbf{v}| \to 0$ (stagnant doldrums, subtropical high centers, monsoon transitions) because $Q_v = F_v / |\mathbf{v}|$ divides by zero and advection-diffusion applies to scalar concentrations/densities, not flux magnitudes. Following [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022) Eq. (1)–(2) directly in column mass per unit area $(W_v, W_c)$ in $\text{kg/m}^2$ eliminates all stagnation singularities while preserving exact finite-volume conservation.

For each seasonal snapshot $k$, with effective moisture-transport velocity $\mathbf{v} = c_{\text{adv}} \mathbf{u}_s^{(k)}$ ($c_{\text{adv}} = 1.0$ baseline; sensitivity $0.5\text{--}1.5$ tested in G2/G3 to account for column-mean vs 10 m wind shear), the steady-state 2D spherical conservation equations for water vapor mass $W_v(\phi, \lambda)$ and cloud/hydrometeor mass $W_c(\phi, \lambda)$ (both $\ge 0$, in $\text{kg/m}^2$) are:

$$\nabla \cdot (\mathbf{v} W_v) - \nabla \cdot (D \nabla W_v) = -\frac{W_v - \beta W_c}{\tau_c} + \epsilon_{\text{biome}} \frac{W_c}{\tau_f} + E_{\text{surf}}$$

$$\nabla \cdot (\mathbf{v} W_c) - \nabla \cdot (D \nabla W_c) = +\frac{W_v - \beta W_c}{\tau_c} - \frac{W_c}{\tau_f}$$

where:
- $\tau_c \approx 1500\text{ s}$ is the characteristic condensation timescale,
- $\tau_f \approx 1500\text{ s}$ is the hydrometeor fallout timescale,
- $\beta(\phi, \lambda) > 0$ is the dimensionless vapor-to-cloud equilibrium ratio ($W_v / W_c = \beta$ at dynamic balance),
- $P = W_c / \tau_f$ ($\text{kg}/(\text{m}^2\cdot\text{s})$) is the gross surface precipitation rate,
- $\epsilon_{\text{biome}} \in [0, 0.5]$ is the per-cell recycling fraction, the share of a cell's gross fallout returned to vapour in that cell (a land evapotranspiration share $e$ of the rain reaching the ground needs $\epsilon = e/(1+e)$), so net runoff-contributing precipitation is $P_{\text{eff}} = (1 - \epsilon_{\text{biome}}) P$,
- $E_{\text{surf}} \ge 0$ ($\text{kg}/(\text{m}^2\cdot\text{s})$) is the explicit surface evaporation flux from oceans, lakes, and rivers,
- $D = |\mathbf{v}| L_d + D_{\text{bg}}$ ($\text{m}^2/\text{s}$) is horizontal turbulent/synoptic-eddy diffusivity, combining shear-scaled transversal dispersion ($L_d \approx 15\text{ km}$) with a small synoptic eddy background diffusivity $D_{\text{bg}} \approx 10^5\text{ m}^2/\text{s}$ representing storm-track mixing across weak wind regions (kept strictly bounded and calibrated in G2/G3).

Summing the two equations everywhere gives exact local conservation of total atmospheric water mass $W = W_v + W_c$:

$$\nabla \cdot \big(\mathbf{v}(W_v + W_c) - D \nabla(W_v + W_c)\big) = E_{\text{surf}} - (1 - \epsilon_{\text{biome}}) P$$

Integrating over the closed sphere yields $\sum_i A_i E_{\text{surf},i} = \sum_i A_i (1 - \epsilon_{\text{biome},i}) P_i$ (and including vegetation transpiration $E_{\text{transp},i} = \epsilon_{\text{biome},i} P_i$ in total surface evaporation gives $\sum_i A_i E_{\text{total},i} = \sum_i A_i P_i$ identically).

#### 2.2 Twin horizontal length scales and topographic forcing $\beta(H, T)$

Locally along a 1D uniform streamline of speed $v = |\mathbf{v}|$ with $L_c = v \tau_c$, $L_f = v \tau_f$, and $\phi = L_c / L_f = \tau_c / \tau_f$, the LFPM reaction matrix $\frac{1}{L_c}\begin{pmatrix}-1 & \beta \\ 1 & -(\beta + \phi)\end{pmatrix}$ has eigenvalues [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022):

$$\lambda_\pm = -\frac{1}{2}\left[(1 + \beta + \phi) \pm \sqrt{(1 + \beta + \phi)^2 - 4\phi}\right]$$

yielding the twin decay length scales $L_l = L_c / |\lambda_-|$ and $L_s = L_c / |\lambda_+|$, which satisfy $L_l > \max(L_c, L_f)$, $L_s < \min(L_c, L_f)$, and $L_l \cdot L_s = L_c \cdot L_f$. With $v = 10\text{ m/s}$, $\tau_c = \tau_f = 1500\text{ s}$ ($L_c = L_f = 15\text{ km}$), and $\beta_0 = 20$:
- $L_l \approx 330\text{ km}$ (or $\sim 600\text{ km}$ at $\beta_0 = 38$, matching [[Makarieva et al., 2009]](#ref-makarieva2009)'s $\sim 600\text{ km}$ unforested continental decay length, and expanding further to $L_l / (1 - \epsilon_{\text{biome}})$ over vegetated land),
- $L_s \approx 0.7\text{--}2\text{ km}$ (smoothing sub-grid terrain spikes naturally).

Following [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022), topographic forcing acts through the temperature/elevation dependence of $\beta$:

$$\beta(H) = \max\left(\beta_{\min},\; \beta_0 \exp\left(-\frac{\max(H, 0)}{H_0}\right)\right)$$

where $H$ is ground elevation in meters and $H_0 \approx 2200\text{ m}$ is the vertical condensation e-folding scale.
- **Windward slopes ($H$ rising):** $\beta$ drops exponentially, converting vapor $W_v \to W_c$, which precipitates over fallout distance $L_f$, producing strong windward enhancement.
- **High plateaus ($H$ sustained high):** Remaining trace vapor precipitates quickly under low $\beta$, leaving interior plateaus arid without artificial negative truncation.
- **Leeward slopes ($H$ falling):** $\beta$ recovers exponentially; remaining cloud water $W_c$ rapidly re-evaporates into $W_v$, shutting down leeward precipitation while total moisture $(W_v + W_c)$ remains depleted from windward rainout—creating deep, persistent rain shadows.
- **Cold-land sensitivity (tested in G2/G3):** At high latitudes ($|\phi| \ge 60^\circ$), sea-level temperature $T_0(\phi)$ is much colder than in the tropics. Gate G2/G3 explicitly tests two variants: (i) elevation-only $\beta(H)$ with sea-level $\beta_0$, and (ii) latitude/temperature-modulated $\beta(H, T_{\text{sl}})$ bounded by $\beta_{\min} \ge 0.5$, verifying that high-latitude landmasses receive $20\text{--}80\text{ mm/yr}$ baseline snowfall without artificially starving polar interiors or breaking tropical rain belts.

#### 2.3 Large-scale dynamical ascent, ocean-current stability, and pattern fallback (P1 → P2)

In 2D surface-wind flow, horizontal wind convergence $\nabla \cdot \mathbf{u}_s < 0$ already concentrates column water $(W_v, W_c)$ conservatively into the ITCZ and subpolar convergence belts via the finite-volume flux term $\nabla \cdot (\mathbf{v} W_v)$. In addition, regions of strong dynamical convergence (ITCZ, cyclonic troughs) exhibit deeper convective overturning and faster effective rainout, whereas subtropical highs and cold eastern-boundary ocean currents exhibit large-scale subsidence or boundary-layer stability that suppresses condensation efficiency [[Marshall & Plumb, 2008]](#ref-marshallplumb2008).

To deliver sharp latitudinal rain bands and visible ocean-current modulation without creating or losing a single drop of water, $\beta_{\text{eff}}$ uses a two-tier conservative strategy:

1. **P1 (Primary MVP — Dynamical convergence + SST stability modulation):**
   - **Current-advected SST evaporation:** Ocean evaporation uses $q_{\text{sat}}(T_{\text{ocean}}^{(k)})$ computed from current-advected `ocean_temperature_c` (§1.1), naturally raising moisture supply over warm western-boundary currents and reducing it over cold eastern-boundary currents.
   - **Dynamical convergence modulation:** Modulate $\beta$ conservatively by smoothed horizontal wind convergence $\chi = -\nabla \cdot \mathbf{u}_s$:
     $$\beta_{\text{conv}}(\chi) = \text{clip}\left(\exp\left(-\gamma_{\text{conv}} \frac{\chi}{\chi_{\text{ref}}}\right),\; \frac{1}{m_{\text{conv}}},\; m_{\text{sub}}\right)$$
   - **Marine-stability SST anomaly modulation:** Optionally multiply by a bounded zonal SST-anomaly factor based on $\Delta T_{\text{sst}} = T_{\text{ocean}}^{(k)}(\phi, \lambda) - \overline{T}_{\text{ocean}}^{(k)}(\phi)$ on ocean and immediate coastal cells:
     $$\beta_{\text{eff}} = \beta(H) \cdot \beta_{\text{conv}}(\chi) \cdot \text{clip}\left(\exp\left(-\gamma_{\text{sst}} \frac{\Delta T_{\text{sst}}}{\Delta T_{\text{sst,ref}}}\right),\; \frac{1}{m_{\text{sst}}},\; m_{\text{sst}}\right)$$
     Because $\beta_{\text{eff}} > 0$ only shifts the local vapor–cloud equilibrium inside the conservative LFPM operator, **it creates zero unbudgeted water**: warm-current plumes and ITCZ convergence rain out faster by debiting $(W_v, W_c)$, while cold eastern-boundary currents and subtropical subsidence retain moisture in vapor $W_v$ rather than deleting it.
2. **P2 (Pattern Fallback — Conservative overturning belt $\beta_{\text{lat}}$):**
   If $\chi$ from the active wind tier (W1, W2, or W3) is too noisy or weak to produce crisp ITCZ (`>= 1.8×` subtropical ratio), dry subtropics, and mid-latitude storm tracks, multiply $\beta_{\text{eff}}$ by a smooth, seasonal overturning belt factor $\beta_{\text{lat}}(\phi, \delta_k) \in [1/m_{\text{lat}}, m_{\text{lat}}]$ (lower $\beta$ in the migrating ITCZ and subpolar storm tracks near $\pm 50^\circ$, higher $\beta$ in subtropical subsidence belts near $\pm 25^\circ\text{--}30^\circ$). Because $\beta_{\text{lat}} > 0$ enters only inside the equilibrium ratio, M-matrix positivity and exact finite-volume water conservation hold identically.

---

### Part 3: Surface Moisture Fluxes, Corrected Units, and Closed-Ledger Invariants

#### 3.1 Bulk aerodynamic ocean and lake/river evaporation

> **Correction to draft PDF Section 4.1:** The PDF wrote $q_{\text{air}} \approx Q_v / H_{\text{mix}}$, which omits air density $\rho_0 \approx 1.2\text{ kg/m}^3$ and equates column water height $Q_v$ (in meters, i.e. $1000\text{ kg/m}^2$ per meter) without converting mass units. In consistent SI units:
> $$q_{\text{air}} = \frac{W_v}{\rho_0 H_{\text{mix}}} \quad \left[\frac{\text{kg/m}^2}{(\text{kg/m}^3)(\text{m})} = \text{kg/kg}\right]$$
> For example, tropical $W_v = 40\text{ kg/m}^2$ with $\rho_0 = 1.2\text{ kg/m}^3$ and $H_{\text{mix}} = 2000\text{ m}$ gives $q_{\text{air}} = 40 / 2400 = 0.0167\text{ kg/kg} = 16.7\text{ g/kg}$, matching real tropical boundary-layer specific humidity.

Over open ocean (`is_ocean`) and open inland water (`lake_depth_m > 0` or `channel_depth_m > 0` above freezing $T_s > 0^\circ\text{C}$), evaporation follows the bulk aerodynamic formula [[EUMETSAT SAF CM, 2011]](#ref-eumetsat2011):

$$E_{\text{water}}(\mathbf{x}) = f_{\text{water}}(\mathbf{x}) \, \rho_0 C_E \max(U_{\mathrm{eff}}, u_{\text{gust}}) \max\big(q_{\text{sat}}(T_{\text{water}}) - q_{\text{air}}(\mathbf{x}),\; 0\big)$$

where:
- $C_E \approx 1.3\times 10^{-3}$ is the dimensionless bulk moisture transfer coefficient,
- $u_{\text{gust}} \approx 1.0\text{ m/s}$ is a minimum convective gustiness floor in calm doldrums (standard bulk-flux parameterization so calm tropical waters still evaporate),
- $q_{\text{sat}}(T) = \frac{\epsilon_{\text{mol}} e_{\text{sat}}(T)}{P_s - (1 - \epsilon_{\text{mol}}) e_{\text{sat}}(T)}$ with $\epsilon_{\text{mol}} = 0.622$ and $e_{\text{sat}}(T_C) = 610.94 \exp\big(\frac{17.625 T_C}{T_C + 243.04}\big)\text{ Pa}$,
- $f_{\text{water}} = 1.0$ for `is_ocean`, and for land cells with lakes/rivers, $f_{\text{water}} = \text{clip}(f_{\text{lake}} + f_{\text{river}}, 0, 1)$ computed from `lake_depth_m` and `channel_depth_m` (zeroed where $T_s \le 0^\circ\text{C}$).

**Implicit M-matrix treatment of $(q_{\text{sat}} - q_{\text{air}})$:** Writing $E_{\text{water}} = k_{\text{evap}} \max(W_{\text{sat}} - W_v, 0)$ where $k_{\text{evap}} = \frac{f_{\text{water}} C_E \max(U_{\mathrm{eff}}, u_{\text{gust}})}{H_{\text{mix}}}\; [\text{s}^{-1}]$ and $W_{\text{sat}} = \rho_0 H_{\text{mix}} q_{\text{sat}}(T_{\text{water}})\; [\text{kg/m}^2]$ reveals that $E_{\text{water}} = k_{\text{evap}} W_{\text{sat}} - k_{\text{evap}} W_v$ on active cells ($W_v < W_{\text{sat}}$):
- The constant term $+k_{\text{evap}} W_{\text{sat}} \ge 0$ goes to the RHS source vector $\mathbf{S}$,
- The linear sink $+k_{\text{evap}} W_v$ adds **positively to the matrix diagonal** of $W_v$, strengthening diagonal dominance and preserving the M-matrix guarantee ($W_v \ge 0, W_c \ge 0$)!
- A 3-iteration active-set Picard loop updates the active mask $(W_v < W_{\text{sat}})$ so cells where advected moist air exceeds local $W_{\text{sat}}$ have $E_{\text{water}} = 0$ identically (no unphysical negative dew condensation unless explicitly modeled).

#### 3.2 Bounded vegetation transpiration recycling and ownership

Vegetation transpiration uses the same one-step-lagged biome classification from `world.climate_cache` as existing `climate.py` (zero on cold start when `world.climate_cache is None`, self-correcting after one step), mapped to a dimensionless recycling efficiency $\epsilon_{\text{biome}} \in [0, 0.5]$. The H2 values below are design choices, not literature values: van der Ent et al. [[van der Ent et al., 2010]](#ref-vanderent2010) report scale-dependent regional recycling ratios (the share of a region's rain evaporated in the same region is 4% for a 1.5° cell, 12% for 9° × 9° and 28% for the Amazon; the share of its evaporation that falls back on it is 7%, 21% and 48%), which are outputs of moisture transport, not a per-cell bound. Forests probably need more than 0.35: evapotranspiration of 0.65 of ground rain is $\epsilon \approx 0.39$ ([#1211](https://github.com/adubey/mantle-bloom/issues/1211)).
- Tropical rainforest / monsoon (`Af`, `Am`): $\epsilon_{\text{biome}} = 0.25\text{--}0.35$
- Temperate / moist broadleaf forests (`Cfa`, `Cfb`, `Dfb`, etc.): $\epsilon_{\text{biome}} = 0.15\text{--}0.22$
- Savanna / grassland / dry woodland (`Aw`, `As`, `BSh`, `BSk`, `Csa`, etc.): $\epsilon_{\text{biome}} = 0.03\text{--}0.10$
- Desert / tundra / glacial ice / ocean (`BWh`, `BWk`, `ET`, `EF`, pelagic): $\epsilon_{\text{biome}} = 0.0$

Because $\epsilon_{\text{biome}} \le 0.5 < 1.0$ strictly (any bound below 1 would do; this is a stability margin, not a physical limit), integrating $+\epsilon_{\text{biome}} W_c / \tau_f$ into the steady LFPM operator preserves strict column-sum dominance of the $2N\times 2N$ system: the net sink on $(W_v + W_c)$ at every land cell is $(1 - \epsilon_{\text{biome}}) W_c / \tau_f \ge 0.5 W_c / \tau_f > 0$, making infinite runaway mathematically impossible.

**Single-owner accounting with `hydrology.py` / `lakes.py` (Fallback Ladder H1 → H2):**
- **H1 (Full G0 single-owner seam):** Surface reservoirs own physical water loss once: climate supplies potential lake, river, and land ET demand, `hydrology.py` / `lakes.py` (and RFC 0016's soil-water store once landed) allocate and debit available liquid/ice/soil water once, and return exact realized source fluxes (`kg/(m^2 s)`) to the atmospheric solve with any retained lag carried as explicit pending water.
- **H2 (MVP Phase-3 fallback):** Because RFC 0016's soil-water store still has open gates (`G1b`, ledger closure, ET coupling), MVP can ship cleanly without blocking on RFC 0016 by running LFPM with open-ocean + non-frozen lake/river bulk evaporation (`E_water`) and bounded one-step-lagged vegetation recycling ($\epsilon_{\text{biome}} \le 0.5$) closed inside the atmospheric ledger (`rel_residual < 1e-10`), passing `precipitation_mm` to existing `hydrology.py` and `lakes.py` while keeping `LandWaterLedger` untouched except for explicit pending-lag documentation until H1 lands.

#### 3.3 Spherical finite-volume discretization and Rust $O(N)$ solver (Fallback Ladder S1 → S2 → S3)

Wind and moisture share a nested HEALPix grid: density 1 uses `nside=32` (12,288 cells), density 2 `nside=64` (49,152), and density 4 `nside=128` (196,608). These are explicit climate resolutions, independent of the existing CFD `nside_for_density` mapping. Each cell has area $A=4\pi a^2/(12\,\mathrm{nside}^2)$. The four nested children of each parent have equal area.

**Face geometry and fluxes.** Construct a unique undirected table of *edge-sharing* cell pairs from HEALPix pixel boundaries, including exceptional base-pixel junctions. The existing eight-neighbor table includes corner contacts and its least-squares gradient is not a finite-volume face operator. Verify reciprocal connectivity, edge lengths and coverage, and reject zero-length corner contacts. For every edge $e=(i,j)$ construct its length $L_e$, consistently oriented tangent normal and a positive geometric distance $d_e$. Reconstruct each wind as a 3D tangent vector and project/interpolate it at the edge into one signed normal speed $u_e$; verify the interpolation on analytic spherical vector fields and under refinement. For either transported column $W$ use one shared outward flux

$$F_{ij}=L_e[\max(u_e,0)W_i+\min(u_e,0)W_j]-L_eD_e(W_j-W_i)/d_e,$$

in kg/s; add $+F_{ij}$ to cell $i$'s outgoing balance and $-F_{ij}$ to cell $j$'s. Use nonnegative symmetric face diffusivity. Curved HEALPix edges and non-orthogonal center connections make the two-point diffusion approximation a hypothesis, not an established consistency result: G2 must measure analytic diffusion and advection errors and convergence, and revise the discretization if it fails. No geographic pole or longitude seam is a boundary. Face construction, wind projection and their costs are part of G2.

**Solvers and fallbacks.** Assemble the coupled vapor/cloud local reaction blocks and face stencil in Rust (`backend/rust/src/lfpm.rs`, new), with a small `scipy.sparse` oracle. S1 uses block-preconditioned BiCGSTAB and active-set iterations with an optional nested coarse warm start. Check the actual assembled operator for the conditions needed for an M-matrix and verify positivity; neither the grid nor iterative convergence proves it. S3 uses a graph-compatible damped block relaxation if S1 stalls; test its convergence and ledger rather than assuming red-black coloring or guaranteed convergence on this graph. Report residuals, active-set stabilization, iterations and fallback per season.

**MVP transport and season count.** Apply S2a and S2b together. At density 1, solve both solstices directly on `nside=32`. At density 4, compute winds at `nside=128`, restrict the wind to `nside=64` in a common Cartesian basis, and solve moisture there for both solstices. Distribute each parent's precipitation among its four children with normalized positive $1/\beta$ weights so every parent area-integrated total closes. Average the two solstice results and conservatively remap to existing climate consumers. Use first-order upwind advection, integrated winds on the physical HEALPix edges, and positive Delaunay dual diffusion weights on the same cell centers. A dual diffusion link that crosses two physical edges contributes equal fluxes along both edges, so the intermediate cell's balance cancels. The tested two-point diffusion formula above is the comparison stencil.

The MVP uses the S1 linear solver without a nested coarse warm start, with S3 available for convergence. A matched four-season run on the same moisture grids is the comparison for seasonal rainfall. The integrated budget includes input preparation, face fluxes, ocean currents, LFPM and external-grid remapping. Check both prolongation and interface remapping for conservation.

#### 3.4 MVP fallback matrix and extension architecture

To ensure an MVP can always be delivered and verified without deadlocking on any single subsystem, each critical dimension has a pre-authorized fallback path:

| Dimension | Primary MVP Choice | Fallback 1 | Fallback 2 | Trigger Condition |
|---|---|---|---|---|
| **Wind physics** | **W1:** Rust hybrid $C^2$ 3-cell pressure belt + thermal anomaly + Guldberg-Mohn drag + Froude blocking | **W2:** Rust kinematic 3-cell belt + thermal monsoon + $z_0$ drag + Froude blocking | **W3:** Seasonalized `compute_wind` + $z_0$ land slowdown | W1 or W2 fails G1 physical checks after bounded calibration |
| **LFPM solver & runtime** | **S1:** Rust $2\times 2$ block-preconditioned BiCGSTAB | **MVP S2a + S2b:** Two solstices with density-2 LFPM and conservative $1/\beta$ prolongation at density 4 | **S3:** Graph-compatible Rust $2\times 2$ block-Gauss-Seidel (`rtol=1e-6`) | Benchmark the combined MVP against `0.29765 s`. Use S3 on Krylov stall. |
| **Rain bands & ocean currents** | **P1:** Current-advected SST + dynamical $\beta_{\text{conv}}(\chi)$ + marine stability $\beta_{\text{sst}}$ | **P2:** Add smooth conservative overturning belt $\beta_{\text{lat}}(\phi, \delta_k)$ | — | G3 equatorial/subtropical/storm-track band contrast unmet under P1 |
| **Hydrology / surface flux** | **H1:** Full G0 two-way realized-flux seam with `hydrology.py` / `lakes.py` | **H2:** Closed atmospheric ledger (`E_water` + lagged $\epsilon_{\text{biome}} \le 0.5$) feeding `precipitation_mm` | — | RFC 0016 soil store still open at Phase 3 integration |

**Extension seams (leaving climate and wind open for future directions):**
1. **`WindModel` & `SeasonalWindSnapshot` seam (`climate_wind.rs`):** LFPM consumes only an abstract `SeasonalWindSnapshot { u, v, u_eff, pressure_pa, divergence, elevation_factor }`. Future two-layer baroclinic winds, validated temperature-potential pressure models, 850 hPa moisture-transport winds, or ERA5-calibrated EKE/stress closures can replace W1 behind the `WindModel` trait/enum with zero changes to `lfpm.rs`.
2. **`BetaForcing` & `DiffusivityModel` seams (`lfpm.rs`):** Thermodynamic equilibrium $\beta_{\text{eff}}(\phi, \lambda)$ and eddy diffusivity $D(\phi, \lambda)$ are passed as precomputed grid fields into the finite-volume kernel, making it trivial to add Clausius-Clapeyron temperature lapse, vertically stratified condensation, or explicit transient eddy moisture fluxes ($\overline{\mathbf{u}'q'}$) later.
3. **`ClimateSeasonConfig` & optional seasonal `ClimateFields`:** Season count ($K \in \{1, 2, 4, 12\}$), declination weights, and thermal phase lag $\Delta\theta_{\text{lag}}$ are parameterized rather than hardcoded to 4 snapshots, and optional `precip_wettest_month_mm` / `precip_driest_month_mm` summaries can be exposed on `ClimateFields` later for richer Köppen seasonality without changing core interfaces.
4. **Two-stage Ocean–Atmosphere coupling hook:** Ordering `compute_ocean_currents` and `advect_ocean_temperature` ahead of seasonal LFPM cleanly isolates ocean heat transport from atmospheric moisture transport, allowing future upgrades to seasonal ocean currents or iterative SST–wind coupling without re-architecting the climate pipeline.

---

### Bounds, timestep robustness, conservation, and runtime

- **Bounds:** All fractions ($\epsilon_{\text{biome}}, b, f_{\text{water}}$) are clipped to $[0, 1]$; thicknesses, areas, diffusivities, wind speeds, $\beta \ge \beta_{\min} > 0$, $W_v \ge 0$, $W_c \ge 0$, $P \ge 0$, $E \ge 0$ are strictly nonnegative. No unbudgeted humidity floor (`MIN_BACKGROUND_HUMIDITY_G_KG`), ceiling (`MAX_HUMIDITY_G_KG`), or convergence cap (`MFC_CONVERGENCE_MAX_G_KG`) remains.
- **Timestep robustness:** Because both the Geostrophic-Ekman wind solver and the LFPM are steady-state diagnostic equilibrium solves of the current terrain and ocean state, results at any tectonic step depend only on the physical state at that step, not on $\Delta t_{\text{step}}$. Removing `_coherent_noise` from humidity and convergence also eliminates drifting-noise step artifacts; ocean current mixing noise stays deterministic in `(seed, elapsed_years)`. Gate G4 verifies step-length invariance by comparing `0.5 Myr` and `2.0 Myr` coupled stepped replays.
- **Conservation and ownership:** Each cell area $A_i$ is disjoint; internal edge fluxes cancel identically; `E_ocean`, `E_lake`, and `E_transp` each have one explicit surface owner; global closure residual $|\sum A_i (E_{\text{ocean},i} + E_{\text{lake},i} - P_{\text{eff},i})| / \sum A_i E_{\text{surf},i} < 10^{-12}$ is checked in unit tests and diagnostic assertions.
- **Runtime budget and fallback:** Time the complete two-solstice MVP at density 4, including `nside=128` wind, ocean-current advection, `nside=64` moisture, conservative prolongation and interface remapping. The density-4 target stays strictly below G0's measured $1.5\times$ diagnostic ceiling of `0.29765 s` (baseline mean `0.19843 s`). Record timing alongside other gate evidence and address any overrun before sign-off. S3 handles Krylov non-convergence.
- **Save compatibility:** Old `.mbworld` and v5 `.npz` saves pickle/store `World.atmosphere_cfd_state`, `World.wind_model`, `World.fluid_density`, and `World.climate_cache`. To load all existing saves without migration errors:
  - Keep `World.wind_model`, `World.fluid_density`, and `World.atmosphere_cfd_state` on `World` (with `atmosphere_cfd_state` dropped/cleared on load via `_drop_retired_state` or kept `None`),
  - Keep `AtmosphereCFDState` importable for legacy unpickling (`legacy_conversion.py`) while retiring `step_atmosphere_cfd` / `_advance_fluid_dynamics` from active stepping,
  - Keep `HUMIDITY_INDEX_G_KG = 12.3` accessible for `persistence._migrate_climate_humidity_units`,
  - Preserve all field names and shapes on `ClimateFields` (adding optional fields with `None` defaults only if needed).

---

### Diagnosis gates

All gates run after owner acceptance of this RFC and before production sub-issues are implemented. Every gate running a stepped simulation specifies its step size and reports a second step size for sensitivity (or states why only static snapshots apply).

1. **G0 — Surface-flux ownership & baseline runtime inventory:**
   - Trace and document every evaporation and transpiration debit across `climate.py`, `hydrology.py` (`RIVER_EVAPORATION_*`), `lakes.py` (`evaporation_m_per_yr`), `erosion.py`, and RFC 0016 (`land_water`), establishing a single-owner table with zero double-counting.
   - Benchmark current `compute_climate` (`wind_model="diagnostic"` and `"cfd"`) wall-clock time on `origin/main` at climate densities 1 (`90×180`) and 4 (`360×720`) on registered tuning worlds.
   - *Outcome:* Establishes the exact $1.5\times$ runtime ceiling and settles the Phase 3 hydrology/lake evaporation seam.

   **G0 result (2026-11-29; issue [#1070](https://github.com/adubey/mantle-bloom/issues/1070)): passed as a source audit and static baseline.** The physical surface debits remain owned once by hydrology, the river route, and the lake phase solver; the lake value copied into `LandWaterLedger` is the same solver debit. The current climate lake, river, and vegetation inputs are humidity-equivalent sources (`g/kg`), not fluxes that can be matched to those `m³` debits. Thus the existing code has no equal-and-opposite atmospheric transfer to count or double-debit; Principle 6 remains unsatisfied until Phase 3 replaces these proxies. The Phase 3 seam is for surface owners to allocate and debit available liquid/ice/soil water once, return realized source fields in physical flux units to the final atmospheric solve, and carry any retained one-step transpiration lag as an explicit pending transfer. The complete source, unit, timing and frozen-water table is in [`analysis/issue1070/README.md`](../analysis/issue1070/README.md).

   The static baseline on `e85dc387f1b23b6c2f61d49e14a31421747b6eb2` used the two registered tuning saves, one warmup and three timed repetitions. At density 4, median diagnostic calls took `0.19640 s` and `0.20046 s`; the mean baseline is `0.19843 s`, so the density-4 $1.5\times$ ceiling for the future wind + LFPM solve is `0.29765 s` per call. The saved CFD state was held fixed; there is no simulation step size for these snapshots. Reproduction commands, checksums, individual samples and load/RSS details are recorded in the analysis report and its compact JSON files.

2. **G1 — MVP Wind Readiness Gate (standalone diagnostic, Fallback Ladder W1 → W2 → W3):**
   - **Grid:** Evaluate seasonal wind and its spherical gradients on HEALPix at `nside=128` (196,608 equal-area cells, approximately 0.46° linear cell scale). This replaces the original G1 `360×720` wind grid. G2 must independently verify HEALPix moisture conservation and positivity.
   - **MVP pass checks (blocking for G2):**
     1. **Directional circulation:** Tropical easterly trade belts ($0\text{--}25^\circ$), mid-latitude westerlies ($35\text{--}60^\circ$), and smooth cross-equatorial ITCZ convergence across $\phi = 0$ with zero equatorial or polar singularities.
     2. **Plausible speeds & land slowing:** Open-ocean band-mean effective speeds $U_{\mathrm{eff}}$ in $4\text{--}12\text{ m/s}$ (eliminating CFD velocity collapse), and $z_0$-slowed lowland land speeds in $2.5\text{--}5.5\text{ m/s}$.
     3. **Mountain blocking:** Smooth Froude-number partitioning around high ($Fr < 1$) vs low ($Fr > 1$) ridges. Diagnose summer-onshore / winter-offshore monsoon reversal over a synthetic continent, reporting both the coastal mean and the fraction of cells that reverse; the extent and strength of reversal are informational for MVP and do not block G1.
     4. **Solver residual & runtime headroom:** Converged Rust drag solver ($< 10^{-12}$ relative force residual) and 4-season HEALPix `nside=128` Rust wind solve $< 0.04\text{ s}$ (leaving $> 0.25\text{ s}$ headroom within G0's `0.29765 s` ceiling). Report the timed boundary, warmup, individual samples and machine load, and measure seasonal input construction separately. The integrated G2 budget must include input preparation and grid-transfer costs.
   - **Non-blocking ERA5 diagnostic scorecard:** Retain `#1078`'s matched seasonal ERA5 vector and scalar band comparison ([`rfc0022_track1.py`](https://github.com/adubey/mantle-bloom/blob/1172e8e8594bdfab198f968986e7f5590c9380b4/bin/debug/rfc0022_track1.py) and [`era5_seasonal_wind_reference.json`](https://github.com/adubey/mantle-bloom/blob/1172e8e8594bdfab198f968986e7f5590c9380b4/analysis/issue1078/era5_seasonal_wind_reference.json), from closed PR #1079 and not on `main`) as an informational scorecard recorded in the G1 report to guide post-MVP wind extensions, *not* as a hard $\pm 25\%$ per-band gate.
   - **G1 result:** Passed on the standalone HEALPix W1 diagnostic at [#1086](https://github.com/adubey/mantle-bloom/pull/1086); seasonal input construction remains to be timed in G2.
   - **Fallback rule:** Evaluate **W1** first; if W1 cannot satisfy checks (1)–(3) within bounded parameter tuning, promote **W2** (or **W3** as emergency decoupling) and proceed to G2. These are static seasonal diagnostics; no tectonic step size applies.

3. **G2 — Rust 2D Spherical LFPM Verification & Density-4 Runtime Gate (`backend/rust/src/lfpm.rs`):**
   - Construct and verify HEALPix edge geometry and shared face-normal fluxes from the same-grid wind, including their cost and analytic refinement. Corner-only neighbors do not carry face flux. Require reciprocal edges and cancellation to roundoff, constant-field zero diffusion, finite polar values, and decreasing area-weighted error for smooth analytic advection and diffusion at nside 32, 64 and 128; report error norms and exceptional-cell maxima.
   - Prototype and verify the HEALPix solver directly in Rust (`cargo test --locked`) exposed via a thin Python binding (`_climate_rust.py` / `lfpm.py`).
   - Verify on analytic and synthetic spheres (densities 1 and 4):
     - Global conservation residual $< 10^{-12}$ under S1 ($< 10^{-8}$ if S3 fallback activates) and strict nonnegativity $W_v, W_c \ge 0$;
     - 1D/2D synthetic ridge test reproducing windward enhancement, leeward drying, and high-plateau aridification relative to a matched flat control. Report parabolic wake healing $L_{\text{heal}} = L_y^2 / (\pi^2 L_d)$ as a follow-up diagnostic;
     - Resolution convergence: global rainfall changes $\le 5\%$ and land/ocean rain share changes $\le 3$ percentage points between density 1 and density 4;
     - Cold-land sensitivity: compare elevation-only $\beta(H)$ vs temperature-modulated $\beta(H, T_{\text{sl}})$ on polar continents ($|\phi| \ge 60^\circ$);
     - **Season sampling:** Compare both solstices and the annual blend with the matched four-season control on the same moisture grid. Inspect rainfall maps and report changes in seasonal contrast and the annual aggregates.
     - **Runtime check at density 4:** Measure the selected two-solstice path end to end against `0.29765 s`. Include seasonal input preparation, Rust wind, current and SST advection, face flux construction, Rust LFPM, conservative prolongation to `nside=128`, and interface remapping.

4. **G3 — MVP Rainfall Map Fidelity & Fresh Held-Out G3b Evaluation:**
   - Keep all previously exposed RFC 0019 worlds (`seed910211954`, `seed507012855`, `seed762517225`, and `#771` windows A, D, E, cold) strictly in the **tuning** set.
   - Tune the non-literature calibration knobs ($\tau_c, \tau_f, \beta_0, H_0, \beta_{\min}, L_d, D_{\text{bg}}, H_{\text{mix}}, \gamma_{\text{conv}}, \gamma_{\text{sst}}, \epsilon_{\text{biome}}$) on tuning worlds (activating **P2** $\beta_{\text{lat}}$ only if **P1** leaves band contrast below target), then **freeze** the candidate and evaluate on **at least five fresh, unexposed held-out seeds** at climate densities 1 and 4:
     1. **Rain shadows (stratified scorecard):** Keep the existing crest/wind eligibility and sample precipitation at 225, 450 and 675 km on each side. Partition every eligible transect into (a) **land on both sides** (all six slope samples land) with wet windward samples (mean $\ge 1000\text{ mm/yr}$ in the ridge run), (b) land on both sides with dry windward samples (mean $< 1000\text{ mm/yr}$), or (c) **other** (at least one slope sample is ocean). Split each partition at mean sampled land elevation $> 2000\text{ m}$ vs $\le 2000\text{ m}$; exclude ocean bathymetry from this mean. The binding rain-shadow score applies to the two wet-windward, land-on-both-sides elevation bands: in each supported band, at least $75\%$ of transects must have positive ridge-run windward-minus-leeward contrast, median raw contrast must exceed $+150\text{ mm/yr}$, and median *terrain-added* contrast (ridge contrast minus matched capped-terrain control contrast, with winds and moisture-source settings held fixed) must exceed $+150\text{ mm/yr}$. The MVP fallback is $\ge 65\%$ and both medians $> +100\text{ mm/yr}$. Compute each world's wet fraction and median contrasts first, then use the equal-world mean wet fraction and median of world medians for the band gate; also report pooled transect values for comparison. Report the dry-land and ocean-sampled bands as diagnostics, not failures: dry windward transects lack enough incoming rain to establish a shadow, while ocean samples can mix mountain response with ocean evaporation. A band is supported when it has at least 30 eligible transects across at least three held-out worlds; extend the held-out cohort until **both** wet-land elevation bands are supported. A world with no qualifying terrain for a band is N/A for that band, not a failure; if the cohort still cannot support a band, the rain-shadow gate is not evaluable and cannot be counted as passed.
     2. **Latitudinal rain bands & ocean currents:** Equatorial-to-subtropical open-ocean rainfall ratio $\ge 1.8$, plus measurable warm-western-current vs cold-eastern-current coastal/ocean precipitation asymmetry in matching subtropical/mid-latitude bands.
     3. **Dry continental interiors:** Mean precipitation $> 1500\text{ km}$ from coast $\le 0.45\times$ near-coast ($< 500\text{ km}$) mean precipitation (MVP fallback floor: $\le 0.55\times$).
     4. **Polar/cold-land precipitation & dynamic range:** High-latitude landmasses ($|\phi| \ge 60^\circ$) remain dry: at each density, the equal-world cohort mean of the per-world polar-land mean precipitation is $20\text{--}250\text{ mm/yr}$ (targeting $20\text{--}80\text{ mm/yr}$ polar snowfall). Report each world's polar-land mean; a world outside the range is a diagnostic, not a gate failure, and a world with no polar land is N/A. Global rainfall spans arid deserts ($< 100\text{ mm/yr}$) to wet ITCZ/orographic peaks ($2500\text{--}6000+\text{ mm/yr}$).
     5. **Ledger closure & runtime:** Atmospheric water closure $< 10^{-10}$ ($< 10^{-8}$ under S3) and density-4 total `compute_climate` runtime strictly $< 0.29765\text{ s}$.
   - Also render visual annual precipitation maps (`0–6000+ mm/yr`) on held-out seeds (plus an optional Earth-geography sanity check) and report global residence time $\tau_p$, ocean evaporation/precipitation shares, and Köppen biome shares.

   **G3 calibration and held-out result (2026-11-30).** Matched ridge and flat fixtures confirm
   stronger windward-to-lee contrast with the prescribed ridge at both densities.
   On the three registered generation snapshots, a synoptic pressure correction
   and bounded freshwater evaporation reduce ocean peaks and restore nonzero
   inland rainfall. Smoothed P1 clears the rain-band ratio across those snapshots,
   but the initial all-transect rain-shadow aggregate fails its fallback on
   the tuning ensemble. A later 20-world diagnostic regrouping found that this
   aggregate combines unforced dry windward transects and ocean-sampled slopes
   with the rain-shadow population: among land-on-both-sides transects with wet
   windward rain, the median terrain-added contrast was +388 to +899 mm/yr and
   96.0–98.5% were windward-wetter across the two elevation bands and densities.
   Dry-windward and ocean-sampled groups show little or mixed terrain response.
   This changes the rain-shadow measurement definition, not the model
   parameters, and does not establish a G3 pass: the diagnostic classifies
   wetness on the ridge run and uses tuning worlds. Coastal current contrast
   also changes sign. The subsequent revised-scorecard evaluation froze the
   steeper terrain-beta candidate and used six fresh worlds at densities 1 and 4.
   Both wet-windward land elevation bands clear the primary rain-shadow gate at
   each density; all six worlds clear the open-ocean rain-band ratio and inland
   ratio. The matched warm-western-minus-cold-eastern coastal rain contrast is
   negative on average at both densities (-359 and -124 mm/yr), and one world
   falls below the polar-land lower bound at both densities. Water closure and
   transfers pass; the worst density-4 full-snapshot timing is 280.97 ms. G3
   therefore remains open. These six seeds are now exposed and cannot be reused
   as held-out data. See the [G3 held-out report](../analysis/issue1093/g3-heldout-report.md)
   for per-world results, controls, timing and reproduction commands.

   **G3b held-out result (2026-11-30).** The same candidate with γ_sst raised
   from 0.25 to 2.5 on tuning worlds was frozen with the polar cohort revision
   and scored on five fresh worlds. Density 4 passes every G3 item. Density 1
   passes every item except the coastal current contrast (equal-world mean
   −127.9 mm/yr, 3 of 5 worlds positive), driven by sparse high-latitude band
   matches at the coarse grid. Runtime was not gated on the slower evaluation
   host. The project owner accepted this result as the G3 pass for the MVP
   (see the revision note); these five seeds are now exposed. See the
   [G3b held-out report](../analysis/issue1093/g3b-heldout-report.md).

5. **G4 — Coupled Stepped-Simulation & Save Compatibility Check:**
   - Run 50 Myr coupled simulations on two fresh seeds at **two step sizes (`0.5 Myr` and `2.0 Myr`)** comparing erosion rates, lake volumes/fill-spill behavior, RFC 0015 glacier accumulation/ablation, RFC 0016 land-water balance (under **H1** or documented **H2** MVP fallback), and biome diversity against `origin/main` controls. Verify old `.mbworld` and v5 `.npz` saves load and step cleanly.

   **G4 result (2026-12-01; issue [#1098](https://github.com/adubey/mantle-bloom/issues/1098)): failed as preregistered; accepted by the owner for the MVP (see the [revision note](#2026-12-01--owner-mvp-acceptance-of-g4)).** A flag-gated diagnostic coupling of the frozen G3b candidate into stepping ([`analysis/issue1098/README.md`](../analysis/issue1098/README.md)) ran 50 Myr on fresh seeds 1789257378 and 2095303944 at 0.5 and 2.0 Myr steps, against `origin/main` controls. Step-length consistency, desert-runaway, glacier-stock, lake, erosion and closure checks pass on both seeds. Old v1, envelope-pickle and v5 saves load and step; that holds only with the ice-closure ratio divided by throughput (recorded amendment). Three checks fail: late ice-accumulation rate on seed 2095303944 (0.15× and 0.22× the control, floor 0.25×), and the count of Köppen classes covering at least 1% of land on seed 1789257378 at 2.0 Myr (12.2 against 15.6, floor 12.6). The common cause is land moisture. The candidate gives about half the control's land rain (240–275 against 419–512 mm/yr) and 35–84 mm/yr over polar land (control 227–350). This is #1097's dry interiors carried downstream; no step-length artefact or ledger leak appeared.

---

### Knobs and tuning plan

| Knob | Starting value | Basis / Source | Tuning & sensitivity plan |
|---|---:|---|---|
| Solar constant $S_0$ | $1361.0\text{ W/m}^2$ | Existing `climate.SOLAR_CONSTANT_W_M2` | Fixed physical constant |
| Planetary angular rate $\Omega$ | $7.2921\times 10^{-5}\text{ rad/s}$ | Earth rotation rate [[Marshall & Plumb, 2008]](#ref-marshallplumb2008) | Fixed physical constant |
| Air density $\rho_0$, lapse rate $\Gamma$ | $1.2\text{ kg/m}^3$, $6.5\text{ K/km}$ | Standard surface air; existing `LAPSE_RATE_C_PER_KM` | Fixed physical constants |
| Von Kármán $\kappa$, buoyancy $N$ | $0.4$, $0.01\text{ s}^{-1}$ | Standard PBL & stratified flow [[Marshall & Plumb, 2008]](#ref-marshallplumb2008) | Fixed physical constants |
| Roughness $z_0$ (ocean / lowland / forest-mountain) | $2\times 10^{-4} / 0.03 / 0.6\text{ m}$ | Literature aerodynamic roughness [[Marshall & Plumb, 2008]](#ref-marshallplumb2008) | Sensitivity $\pm 50\%$ over land in G1 |
| Bulk moisture transfer $C_E$ | $1.3\times 10^{-3}$ | Ocean latent-heat bulk formula [[EUMETSAT SAF CM, 2011]](#ref-eumetsat2011) | Sensitivity $[1.0, 1.8]\times 10^{-3}$ in G3 |
| PBL depth $\delta_{\text{PBL}}$, thermal-low $\gamma_P$, smoothing $L_P$ | $1000\text{ m}$, $70\text{ Pa/K}$, $1000\text{ km}$ | Design choice / synoptic scale | Calibrate W1/W2 wind direction, speed & monsoons in G1 |
| Seasonal inertia $\alpha_{\text{land,seas}}, \alpha_{\text{ocean,seas}}$, $\eta_{\text{ITCZ}}$ | $0.70, 0.15, 0.50$ | Design choice | Sensitivity in G1 & G3 monsoon checks |
| Sub-seasonal eddy velocity $u_{\text{eddy}}$ (tropical / storm-track) | $1.5 / 5.0\text{ m/s}$ | Bounded synoptic variability floor | Sensitivity in G1 ocean $U_{\text{eff}}$ & G3 evaporation |
| Orographic wake $\kappa_{\text{wake}}$ | $0.15$ | Design choice | Sensitivity $[0.05, 0.30]$ in G1 |
| Condensation & fallout times $\tau_c, \tau_f$ | $1500\text{ s}, 1500\text{ s}$ | [[Smith & Barstad, 2004]](#ref-smithbarstad2004); [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022) ($1000\text{--}2000\text{ s}$) | Sweep $[1000, 2500]\text{ s}$ in G2/G3 |
| Base equilibrium $\beta_0$, e-folding $H_0$, floor $\beta_{\min}$ | $30.0$, $2200\text{ m}$, $1.0$ | [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022); [[Makarieva et al., 2009]](#ref-makarieva2009) | Tune on dry-interior & rain-shadow metrics in G3 |
| Transversal dispersion $L_d$, eddy floor $D_{\text{bg}}$ | $15\text{ km}$, $10^5\text{ m}^2/\text{s}$ | [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022) ($5\text{--}25\text{ km}$) | Sensitivity $[5, 25]\text{ km}$ in G2/G3 |
| Mixing depth $H_{\text{mix}}$, advection factor $c_{\text{adv}}$ | $2000\text{ m}$, $1.0$ | RFC 0019 G1 ERA5 depth ($1.69\text{--}2.45\text{ km}$) & IVT check | Sensitivity $H_{\text{mix}} \in [1500, 3000]\text{ m}$, $c_{\text{adv}} \in [0.7, 1.3]$ in G3 |
| Convergence & SST modulation $\gamma_{\text{conv}}, \gamma_{\text{sst}}, \gamma_{\text{lat}}$ | $0.5, 0.25, 0.0$ | Design choice (P1 primary; P2 $\gamma_{\text{lat}}>0$ fallback) | Tune ITCZ & ocean-current contrast in G2/G3 |
| Vegetation recycling $\epsilon_{\text{biome}}$ production value | $0.30$ (tropical forest) | Design choice, probably low; bound $0.5$ keeps column dominance (§3.2, [#1211](https://github.com/adubey/mantle-bloom/issues/1211)) | Sensitivity $[0.0, 0.5]$ in G3/G4 |
| Solver tolerance, coarse warm start and seasonal mode | S1, nested warm start off, combined S2a + S2b | Measured on the G2 prototype | Compare with four seasons and enable warm starts only if measured end-to-end time improves |

---

## Detailed design (provisional touchpoints — Rust-first MVP implementation plan)

The implementation is structured into **five self-contained, sequential sub-issues/phases** so that after gates G1–G3 pass, an automated coding agent can implement and unit-test each phase cleanly in its own PR. Core numerical kernels live in `backend/rust/` (compiled into `mantle_bloom_rust` using existing `pyo3`, `numpy`, and `rayon` crates, with zero new Cargo dependencies). Every existing symbol named below has been verified against `origin/main`; new modules, classes, and functions are marked *(new)*.

### Phase 1: Rust Seasonal Wind Engine (`backend/rust/src/climate_wind.rs` *(new)*, `backend/rust/src/lib.rs`, `backend/app/hydroclimate/_climate_rust.py`, `backend/app/hydroclimate/climate_wind.py` *(new)*)

**Goal:** Implement the G3b HEALPix two-solstice seasonal wind solver natively in Rust behind the `WindModel` / `SeasonalWindParams` / `SeasonalWindResult` seam (not yet wired into `compute_climate`, which is Phase 3).

1. **Grid mapping by `climate_density` (owner decision 2026-12-01, `#1112`):**
   - `climate_density <= 1.0` (`0.5`, `1.0`): wind and moisture solve at HEALPix `nside 32`.
   - `climate_density > 1.0` (`2.0`, `4.0`, `8.0`): wind solves at HEALPix `nside 128` (with Phase 2 moisture at `nside 64`, prolonged to `nside 128`).
   - Annual-mean wind is remapped by nearest HEALPix pixel and local basis rotation onto each density's own latitude–longitude grid (`climate.grid_dimensions(climate_density)`). Only densities `1.0` and `4.0` were gate-validated; this mapping stands for now and may be revisited.
2. **Rust module `backend/rust/src/climate_wind.rs` *(new)*:**
   - Define `WindModel` (`HybridBeltThermal = 0` [W1]; `KinematicBeltThermal = 1` [W2] and `DiagnosticWrapped = 2` [W3] as deferred seams returning `NotImplementedError`).
   - Build W1 pressure from the zonal-belt Gaussians (ITCZ centered at $\sin(0.25\,\delta)$) minus $70\text{ Pa/K}$ times the broad thermal anomaly, compute HEALPix least-squares `f64` gradients for terrain and seasonal pressure, solve the 7-iteration Newton Guldberg-Mohn drag balance (`< 1e-12` force residual), apply Froude-number orographic blocking against `ridge_height`, rotate to geographic `(east, north)`, and emit `u_eff = hypot(speed, eddy)`.
   - Export `solve_seasonal_winds_rs` from `backend/rust/src/lib.rs`. The Python wrapper
     evaluates the pressure field in the G4 operation order. Rust releases the GIL and
     solves the pressure gradients and drag balance across seasons in parallel.
3. **Python wrapper in `backend/app/hydroclimate/_climate_rust.py` and `backend/app/hydroclimate/climate_wind.py` *(new)*:**
   - `SeasonalWindParams` (frozen G3b defaults: `blocking_scale = 1.0`, `thermal_pressure_pa_per_k = 70.0`, `land_seasonal_amp_c = 18.0`, `ocean_seasonal_amp_c = 8.0`, `z0_land_m = 0.03`, `z0_ocean_m = 2e-4`, `broad_thermal_nside = 8`, `relief_ring_km = 500.0`). Higher land roughness (`0.6–0.8 m`), `K = 4` seasons, and W2/W3 fallbacks stay out of the MVP.
   - `solstice_declinations` returns `(-tilt, +tilt)` or `(0.0,)` at zero tilt (`|tilt| <= 1e-6`).
   - Broad thermal anomaly (`thermal_mode = "broad"`): sea-level surface temperature (`compute_heating_index`, passing `solar_multiplier` with default `1.0` to match G3b at full sun and align with Phase 3 `#1110`) plus seasonal $\pm 18\text{ °C}$ land / $\pm 8\text{ °C}$ ocean $\times \sin\delta \cdot z$, averaged over `nside 8` parents, bilinearly interpolated back, minus the exact HEALPix latitude-ring mean.
   - `compute_seasonal_winds` accepts `terrain_m` and `sea_level_m` in the same vertical
     datum. It uses sea level at ocean pixels for both the terrain gradient and ridge
     height. `compute_ridge_height` computes
     `max(surface - 0.5 * (surface + ring_mean_500km), 0) * blocking_scale`.
   - `compute_seasonal_winds` dispatches to `_climate_rust.solve_seasonal_winds` (with a pure-NumPy fallback when Rust is disabled), remaps the annual mean to the lat–lon grid via `remap_annual_winds`, and exposes `restrict_wind_to_parent` for Phase 2's coarse moisture grid.

<a id="phase-2-rust-healpix-2d-spherical-lfpm-solver-backendrustsrclfpmrs-new-backendrustsrclibrs-backendapphydroclimate_climate_rustpy-backendapphydroclimatelfpmpy-new"></a>

### Phase 2: Production HEALPix LFPM moisture solve

`climate_moisture.compute_seasonal_moisture` takes Phase 1 wind snapshots and
`WindGridGeometry`. `MoistureSurface` takes signed terrain on the wind grid and
the ocean mask, projected SST, annual land-temperature baseline, inland water
area fraction and lagged recycling fraction on the moisture grid. Recycling is
bounded to `[0, 0.5]`. `MoistureParams` holds the accepted
[G3b coefficients](../analysis/issue1093/g3b-params.json).

1. Densities `0.5` and `1` solve at nested HEALPix `nside=32`. Densities `2`, `4`
   and `8` restrict the wind to `nside=64` by averaging the four child velocities
   in Cartesian coordinates before projecting onto the parent tangent plane.
   Scalar fields use four-child area means. Signed terrain remains available through
   restriction, and the condensation formula floors elevation at zero.
2. Transport uses first-order upwind advection across shared curved faces and positive
   cotangent diffusion on the Delaunay dual. The cell diffusivity is
   `d_bg + hypot(c_adv * u, c_adv * v) * ld_m` in m²/s. Condensation uses
   `beta0 * exp(-max(terrain_m, 0) / h0_m)` floored at `beta_min`, multiplied by
   the bounded face-divergence factor and the marine SST anomaly factor, then floored
   again. Divergence is smoothed over a 500 km ring. Its factor is
   `exp(clip(gamma_conv * divergence / 1e-5, -ln(3), ln(3)))`.
   The marine factor is `clip(exp(-gamma_sst * anomaly_c / 5), 0.5, 2)`
   relative to the ocean-only SST mean on each HEALPix latitude ring.
3. Each season adds `8 * sin(declination_rad) * z` °C to land temperature and SST.
   The evaporation rate coefficient is `water_fraction * ce * max(u_eff, 1) / hmix_m`
   in s⁻¹, with full coverage over ocean and zero inland coverage at or below
   freezing. Bulk evaporation uses the positive deficit from the saturation column.
4. Each solstice calls the existing G2 Rust `solve_lfpm_rs` through
   `lfpm.solve_lfpm_rates`. S1 uses BiCGSTAB with the nested warm start disabled
   and S3 applies damped block relaxation if needed. A zero-tilt world solves
   once. With Rust disabled, the SciPy direct oracle uses the same positive
   transfer graph for small-grid checks.
5. Prolong effective rainfall to `nside=128` where the solve used `nside=64`.
   Normalize each parent's four inverse terrain-beta weights so the child mean
   equals the coarse rate. Average the seasons and remap to
   `climate.grid_dimensions(density)` with 16×16 equal-area samples per target
   cell and source-column normalization. Return the annual rainfall in mm/year,
   the native vapor and cloud columns, and parent and interface residuals.

The seasonal water ledger must close to less than `1e-12` for S1 and `1e-8` for S3.
The parent and interface transfers must close to less than `1e-12`. The
[Phase 2 analysis](../analysis/issue1111/README.md) records G3b parity, the
same-host density-4 timing and the test procedure.

### Phase 3: Ocean-Current-First Climate Pipeline & Surface Flux Coupling (`climate.py`, `hydrology.py`, `lakes.py`)

1. Sample signed terrain and inland water at HEALPix wind-pixel centers. Project hydrology's
   connectivity-aware ocean mask from the latitude–longitude interface by area overlap.
   The wind grid uses majority wet coverage and passes the world's sea level to the wind
   solver. The moisture grid takes a four-child majority.
2. Scale both temperature baselines by the solar multiplier and lower them by ice-age cooling.
   Feed the annual mean seasonal winds into currents and swells. Advect the SST baseline with
   the resulting currents and project it to HEALPix by normalized wet overlap, filling gaps
   from the nearest ocean.
3. Solve LFPM at the two solstices with the Phase 2 inputs. Reclassify Köppen on the
   moisture grid with current land temperature and the previous solve's rain. H2 recycles
   0.30 of rain in tropical forests, 0.18 in moist temperate and boreal forests, and 0.07
   in grasslands and summer-dry climates. A cold start uses zero recycling. Save the
   rainfall and its lag input in the climate cache so same-time refreshes reuse the input.
4. Remap mean effective rain conservatively and convert season-mean vapor to g/kg.
   Build the existing air-temperature and biome fields on the interface. The CFD forcing
   call retains the seasonal winds, currents and temperatures and bypasses SST projection,
   recycling and the LFPM solve. It returns zero humidity and precipitation.
5. Hydrology receives `precipitation_mm` through its existing interface. The atmospheric
   and scalar remapping ledgers track moisture and rain before surface routing.

### Phase 4: Retire `atmosphere_cfd.py` from Active Runtime & Preserve Save Compatibility

**Goal:** Eliminate the slow 1-day shallow-water CFD substep loop from active world stepping and rendering without breaking old `.mbworld` or v5 `.npz` saves.

1. **`backend/app/world.py`:**
   - Make `_advance_fluid_dynamics(world, node_cloud)` a no-op (or remove its call in `step_world` / `step_world_progress`), and skip `atmosphere_cfd.init_atmosphere_cfd` in `finish_generation` (leaving `World.atmosphere_cfd_state = None`).
   - Keep `World.wind_model`, `World.fluid_density`, and `World.atmosphere_cfd_state` fields on the `World` dataclass (with defaults) so old saves deserialize cleanly.
2. **`backend/app/persistence.py`:**
   - In `_drop_retired_state(world)`, clear `world.atmosphere_cfd_state = None` on load so stale CFD arrays are freed while preserving old save compatibility.
   - Keep `backend/app/hydroclimate/atmosphere_cfd.py` (or a minimal legacy unpickle stub + deprecation note) so `legacy_conversion.py` can still unpickle old saves that contain `AtmosphereCFDState`.
3. **`backend/app/render_image.py`:**
   - Use `ClimateFields` for the wind and temperature views. Project scalar colors and
     backdrops onto cached HEALPix geometry at the seasonal wind nside, 32 at climate
     densities 0.5 and 1 and 128 at 2, 4 and 8. Trace arrows from the annual resolved
     wind vectors on the latitude–longitude interface where `ClimateFields` stores them.
4. **`backend/app/main.py`, `backend/app/trace.py`, `frontend/src/App.tsx`, `frontend/src/ControlsModal.tsx`, `frontend/src/api.ts`:**
   - Update `trace.STEP_WEIGHTS` / `trace.step_weights` so `"cfd"` phase weight is removed or 0.
   - Retire the Wind model and Fluid dynamics resolution selectors. Accept legacy
     `wind_model` and `fluid_density` requests with their existing validation.
   - Run `cd frontend && npm test && npm run lint && npm run build`.

### Phase 5: Unit Tests, Diagnostics, and Documentation

1. **Rust kernels.** Run `cargo test --locked` in `backend/rust/` for the
   [seasonal wind balance](../backend/rust/src/climate_wind.rs),
   [HEALPix face wind projection](../backend/rust/src/healpix_face_wind.rs), and
   [LFPM](../backend/rust/src/lfpm.rs). The tests cover the equator, drag and
   blocking, face orientation, dry forcing, and closed, nonnegative transport
   with S1 and S3.
2. **Python wind and moisture.** The [HEALPix wind tests](../backend/unit_tests/test_climate_wind.py)
   cover wind belts, two-solstice symmetry, overland drag and blocking.
   The [LFPM tests](../backend/unit_tests/test_lfpm.py) and
   [SciPy reference tests](../backend/unit_tests/test_lfpm_reference.py) cover
   wraparound and polar shared faces, nonnegative columns, zero-source rainfall,
   saturation cutoff, S1/S3 parity and water closure below `1e-12` for S1
   and `1e-8` for S3. The [seasonal moisture tests](../backend/unit_tests/test_climate_moisture.py)
   verify inverse-condensation prolongation conserves the rainfall of each nside
   64 parent across its four nside 128 children to round-off and verify the
   area-weighted interface remap ledger. The [G2 report](../analysis/issue1088/README.md#g2-result-for-the-selected-mvp)
   records synthetic terrain responses and density convergence.
3. **Climate coupling.** The [climate tests](../backend/unit_tests/test_climate.py)
   cover current-advected SST, the shared connected-ocean mask, ice-age cooling,
   rain transfer to latitude–longitude, and the H2 cold start and same-time refresh.
4. **Save compatibility.** The [legacy pickle test](../backend/unit_tests/test_persistence.py)
   loads legacy cached humidity with a CFD payload, clears the retired state, renders,
   and steps. [Phase 4 evidence](../analysis/issue1109/README.md) covers four historical
   saves and includes v5 payloads with saved CFD state.
5. **Diagnostics and docs.** [`measure_climate_fields.py`](../docs/debugging/scripts-water-ice.md#measure_climate_fieldspy)
   reports the LFPM ledgers, residence time, ocean flux shares, area-weighted
   ocean, land and global rainfall, and the G3b regional pattern metrics.
   See the [diagnostic smoke check](../analysis/issue1108/README.md).
   The [climate](../docs/simulation-model/wind-and-rain.md),
   [hydrology](../docs/simulation-model/lakes-and-rivers.md) and
   [architecture](../docs/architecture.md) docs describe the shipped pipeline.

### Post-MVP Extension Roadmap (Non-Blocking)

Once the Rust MVP is landed and verified, the extension seams in §3.4 allow incremental upgrades without rewriting the core solver:
- **Higher-fidelity atmospheric circulation:** Replace W1's zonal pressure basis with a two-layer baroclinic or validated temperature-potential model, add 850 hPa moisture-transport wind shear, and calibrate EKE / surface-stress moments against full hourly ERA5 (`#1078` scorecard).
- **Richer thermodynamic & transient moisture physics:** Add Clausius-Clapeyron temperature-modulated $\beta(H, T_{\text{sl}})$, vertically stratified condensation, or explicit transient eddy moisture transport $\overline{\mathbf{u}'q'}$.
- **Seasonal climate outputs & Ocean–Atmosphere feedback:** Expose monthly/seasonal rainfall extremes on `ClimateFields` for Köppen monsoon/savanna sub-classes, add seasonal ocean-current coupling, and complete full H1 coupling with RFC 0016's soil-water store.

---

## Assumptions and uncertainty

1. **Steady seasonal snapshot equilibrium:** The model assumes atmospheric wind and column moisture reach steady state within each of $K \in \{1, 2, 4\}$ representative astronomical seasons. It omits day-to-day synoptic baroclinic storm tracks, tropical cyclones, and inter-annual variability (ENSO); transient lateral moisture mixing by eddies is parameterized through $D = |\mathbf{v}| L_d + D_{\text{bg}}$, and sub-seasonal wind speed variance through bounded $u_{\text{eddy}}(\phi)$.
2. **Single-layer moisture transport velocity:** Moisture is advected by $\mathbf{v} = c_{\text{adv}} \mathbf{u}_s^{(k)}$ derived from the 10 m Geostrophic-Ekman boundary-layer wind rather than a vertically resolved 850–500 hPa wind profile. Vertical wind shear (thermal wind) can decouple upper-level vapor transport from surface friction; $c_{\text{adv}}$ is retained as a sensitivity knob ($0.7\text{--}1.3$) in Gate G3, and the `SeasonalWindSnapshot` seam keeps future multi-level transport open.
3. **Prescribed planetary pressure belts vs radiative-convective GCM:** MVP wind tier W1 uses Earth-like three-cell sea-level pressure belts $P_{\text{zonal}}(\phi, \delta_k)$ modulated by simulated land–sea and ocean-current thermal contrast $\Delta P_{\text{thermal}}$. Thermal lows respond to the world's geography and `axial_tilt_deg`, but a geographically coherent monsoon is not guaranteed by MVP; extreme planetary regimes (e.g., tidally locked planets) are outside MVP scope.
4. **Thermodynamic equilibrium $\beta(H, T)$:** Modeling condensation equilibrium as $\beta_0 \exp(-H/H_0)$ (plus optional $\beta_{\text{conv}}$, $\beta_{\text{sst}}$, and temperature modulation) is an empirical linearization of Clausius-Clapeyron thermodynamics [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022). Its behavior at very cold polar temperatures ($< -20^\circ\text{C}$) requires explicit Gate G2/G3 testing so polar interiors receive realistic $20\text{--}80\text{ mm/yr}$ baseline snowfall without excessive coastal trapping.
5. **Lagged vegetation recycling:** Using one-step-lagged `world.climate_cache` to evaluate $\epsilon_{\text{biome}}$ introduces at most a one-step lag after rapid climate shifts (acceptable over tectonic steps, validated at two step lengths in Gate G4).
6. **Sub-seasonal wind variability & transient covariance:** Using a bounded $u_{\text{eddy}}(\phi)$ floor for $U_{\text{eff}}$ and omitting transient $\overline{\mathbf{u}'q'}$ covariance are deliberate MVP simplifications (as `#1078` confirmed WeatherBench2's climatology Zarr lacks usable paired covariance samples). Both are cleanly extensible behind the §3.4 seams once hourly data or baroclinic closures are pursued.

## Acceptance criteria

- [x] **G0 passed:** Surface evaporation/transpiration ownership audited across `climate.py`, `hydrology.py`, `lakes.py`, and RFC 0016 with the single-owner Phase 3 seam recorded; `origin/main` static diagnostic and saved-CFD climate times recorded at densities 1 and 4 (`0.19843 s` mean diagnostic baseline; `0.29765 s` density-4 $1.5\times$ ceiling). Existing humidity proxies remain unbalanced until Phase 3 integration.
- [x] **G1 passed (MVP Wind Readiness):** Active Rust wind tier (W1, or fallback W2/W3 if promoted) passes tropical easterlies, mid-latitude westerlies, smooth $\phi=0$ ITCZ convergence, ocean $U_{\text{eff}}$ in $4\text{--}12\text{ m/s}$, $z_0$ lowland land speeds in $2.5\text{--}5.5\text{ m/s}$, Froude blocking, drag residual $< 10^{-12}$, and 4-season HEALPix `nside=128` wind-solve runtime $< 0.04\text{ s}$; non-blocking `#1078` ERA5 scorecard recorded.
- [x] **G2 passed (Rust LFPM Verification & Runtime):** `backend/rust/src/lfpm.rs` demonstrates global conservation residual $< 10^{-12}$ ($< 10^{-8}$ under S3), strict nonnegativity ($W_v, W_c \ge 0$), windward enhancement, lee drying and plateau aridification against matched flat controls, a documented comparison with the four-season rainfall maps, density-1 vs density-4 global rainfall convergence within $5\%$ (and land/ocean share within 3 percentage points), and density-4 (HEALPix `nside=128`) total input preparation + wind + face flux + ocean-current + LFPM + interface-remapping runtime strictly $< 0.29765\text{ s}$, including conservative prolongation (combined S2a + S2b MVP, with S3 if needed). Exact parabolic wake healing is a follow-up. **Owner-selected G2 criteria passed** in [issue #1088](https://github.com/adubey/mantle-bloom/issues/1088), using the accepted two-solstice path; details are in [`analysis/issue1088/README.md`](../analysis/issue1088/README.md#g2-result-for-the-selected-mvp).
- [x] **G3 passed (on $\ge 5$ fresh unexposed held-out worlds at densities 1 and 4):** **Owner-accepted for the MVP** on the [G3b held-out cohort](../analysis/issue1093/g3b-heldout-report.md), with the density-1 current-contrast miss and the runtime basis recorded in the [revision note](#2026-11-30--owner-mvp-acceptance-of-g3).
  - [x] **Rain-shadow scorecard:** In each supported wet-windward, land-on-both-sides elevation band ($> 2000\text{ m}$ and $\le 2000\text{ m}$ mean sampled land elevation), at least $75\%$ of eligible transects are windward-wetter, and both the median raw windward-minus-leeward contrast and median matched ridge-minus-capped-terrain contrast exceed $+150\text{ mm/yr}$ (MVP fallback: $\ge 65\%$ and both medians $> +100\text{ mm/yr}$). Report all six wet/dry/other-by-elevation categories, their per-world results, and the category sample support. Dry-windward and ocean-sampled categories are diagnostic only. Require at least 30 transects in a category across at least three held-out worlds; extend the cohort if needed. A world with no qualifying terrain for a category is N/A; if the cohort cannot support either wet-land elevation band, the rain-shadow gate is not evaluable and cannot be counted as passed.
  - [x] Equatorial-to-subtropical open-ocean rainfall ratio $\ge 1.8$, plus measurable warm-western-current vs cold-eastern-current coastal/ocean precipitation contrast. *(Passes at density 4, +397.4 mm/yr; density 1 is −127.9 mm/yr and accepted as an MVP exception.)*
  - [x] Deep continental interior ($> 1500\text{ km}$ from coast) mean precipitation $\le 0.45\times$ near-coast ($< 500\text{ km}$) mean precipitation (MVP fallback floor: $\le 0.55\times$).
  - [x] High-latitude landmasses ($|\phi| \ge 60^\circ$) stay dry (equal-world cohort mean of per-world polar-land means $20\text{--}250\text{ mm/yr}$ at each density; per-world values reported as diagnostics; targeting $20\text{--}80\text{ mm/yr}$ baseline snowfall), with global rainfall spanning $< 100\text{ mm/yr}$ deserts to $2500\text{--}6000+\text{ mm/yr}$ ITCZ/orographic peaks.
  - [x] Atmospheric water ledger closes to $< 10^{-10}$ ($< 10^{-8}$ under S3) relative residual; density-4 total `compute_climate` runtime remains strictly $< 0.29765\text{ s}$. *(Ledger max 2.58e−14. Runtime accepted on the reference-host pass of the previous candidate, 280.97 ms, plus same-host paired timing showing γ_sst adds no cost.)*
- [x] **G4 accepted for the MVP** (failed as preregistered 2026-12-01, [#1098](https://github.com/adubey/mantle-bloom/issues/1098); owner MVP acceptance in the [revision note](#2026-12-01--owner-mvp-acceptance-of-g4)): Coupled 50 Myr replays on two fresh seeds at both `0.5 Myr` and `2.0 Myr` step sizes confirm timestep consistency and plausible erosion, lake levels, RFC 0015 glacier accumulation, RFC 0016 land-water balance (under H1 or documented H2), and Köppen biome diversity; old `.mbworld` and v5 `.npz` saves load and step cleanly.
- [x] **Phase 5 coverage, diagnostics, and documentation** ([#1108](https://github.com/adubey/mantle-bloom/issues/1108)). The [Phase 5 evidence](#phase-5-unit-tests-diagnostics-and-documentation) links the HEALPix tests, legacy-save checks and diagnostic guide.
- [ ] All pre-push checks (`cargo test --locked`, `./bin/affected_test.sh --base origin/main`, `ruff check`, `./bin/quality_check.sh`, frontend lint/build/tests) and documentation updates (`docs/simulation-model/wind-and-rain.md`, `docs/simulation-model/lakes-and-rivers.md`, `docs/architecture.md`) pass across implementation PRs.

## Falsification criteria

- **Wind circulation falsified (G1):** If none of the Rust wind tiers (**W1 → W2 → W3**) can deliver physically directed trades/westerlies, overland $z_0$ slowing, seasonal ITCZ shifts, and Froude blocking within `< 0.04 s` at density 4, halt and replace the diagnostic wind architecture before G2. *(W1 failing ERA5 ±25% matching alone triggers fallback to W2 or post-MVP extension, not falsification.)*
- **LFPM rain-shadow / interior / band premise falsified (G2/G3):** If the 2D spherical LFPM—under literature-bounded $(\tau_c, \tau_f, L_d)$, calibrated $(\beta_0, H_0, H_{\text{mix}})$, ocean-current SST coupling, and **P1/P2** modulation—cannot achieve the MVP fallback in the supported wet-windward, land-on-both-sides bands ($\ge 65\%$ windward-wetter, with raw and matched terrain-added median contrasts each $> +100\text{ mm/yr}$), interior $\le 0.55\times$ coast, equatorial/subtropical ratio $\ge 1.8$, and ocean-current coastal contrast, the hypothesis that a single-layer steady 2D LFPM suffices is falsified; revise to vertically stratified moisture or withdraw. Dry-windward and ocean-sampled transects alone cannot falsify the rain-shadow premise.
- **Mass-conservation or positivity falsified (G2):** If the Rust spherical finite-volume discretization (including S2a prolongation and S3 relaxation) cannot maintain $W_v, W_c \ge 0$ and close $\sum A_i E_{\text{surf},i} = \sum A_i P_{\text{eff},i}$ to $< 10^{-8}$ across arbitrary synthetic worlds (including calm cells and polar caps), halt implementation and revise the numerical stencil before touching production code.
- **Performance budget falsified (G2/G3):** If the combined two-solstice coarse path exceeds `0.29765 s`, finish the accuracy measurements and profile the complete pipeline before sign-off. Revise the implementation if the tested path cannot reach the target.
- **Downstream coupling falsified (G4):** If physically calibrated LFPM precipitation causes catastrophic desert runaway, glacier starvation, or unphysical lake desiccation across both `0.5 Myr` and `2.0 Myr` step lengths despite closed ledgers, halt implementation and reconcile surface hydrology / land-water coupling before merging.

## Revision note

### 2026-12-10 — Recycling bound

The RFC bounded per-cell recycling at 0.35 and cited van der Ent et al. (2010) for a 0.30 maximum. Reading the paper ([#1211](https://github.com/adubey/mantle-bloom/issues/1211)) shows its recycling ratios are scale-dependent regional results (the Amazon-wide precipitation recycling ratio is 28%, the 1.5° cell value 4%, and the authors call the exact values "of little matter"), not a per-cell parameter, so they do not support a cap. The kernel's recycling is the share of a cell's fallout returned to vapour in the cell, and the land receives net rain $(1 - \epsilon) \times$ fallout; land evapotranspiration of a share $e$ of that net rain needs $\epsilon = e/(1+e) \le 0.5$. The accepted maximum is now 0.5, in the Rust kernel and the Python reference solver. The production biome values (0.30, 0.18, 0.07) are unchanged and are design choices, probably too low for forests. No gate or acceptance criterion changes.

### 2026-12-02 — Phase 5 coverage

The original tests referred to four seasons and a latitude–longitude transport
grid. [PR #1128](https://github.com/adubey/mantle-bloom/pull/1128) follows the
shipped two-solstice HEALPix path. Shared-face polar and wraparound transport
replaces polar-row and longitude stencils. The SciPy test now exercises the
analytic recycling balance through the supported maximum of 0.35. The retired
humidity clamps leave the solver's nonnegativity and ledger regressions as the
water-budget checks.

The proposed unit checks for terrain-driven rainfall, density convergence, and
coastal current contrast are covered in the
[G2 ridge and density report](../analysis/issue1088/README.md#g2-result-for-the-selected-mvp)
and [G3b regional report](../analysis/issue1093/g3b-heldout-report.md). The original
windward peak-displacement-by-`L_s` check was omitted from the shipped path.
The [G1 report](../analysis/issue1085/README.md) retains the informational
synthetic monsoon reversal. These coverage changes retain the recorded gate
outcomes. The [Phase 5 snapshot](../analysis/issue1108/README.md#earth-scale-comparison)
records the Earth reference comparison, including short residence time and
ocean-heavy rainfall on the compatibility fixture.

### 2026-12-03 — Ocean wind terrain

[#1119](https://github.com/adubey/mantle-bloom/issues/1119) applies the sea-surface
height over ocean pixels when computing the wind's terrain gradient and ridge height.
Varying seafloor depths under a fixed ocean mask now yields identical winds. The
[paired tuning-world snapshot](../analysis/issue1119/README.md) measures the effect
on coastal winds and precipitation.

### 2026-12-01 — Phase 3 climate coupling

[#1110](https://github.com/adubey/mantle-bloom/issues/1110) applies the G4 prototype's
ocean-current-first ordering, wet-overlap SST, fixed current mixing and depth-scaled inland
water sources. The solar multiplier scales the SST baseline as well as the land baseline.
H2 uses saved rainfall on the moisture grid in place of the prototype's in-process lag.
The G4 exceptions still apply. The Phase 3 parity comparison preceded the wind
terrain correction in [#1119](https://github.com/adubey/mantle-bloom/issues/1119).
The phase's optimized density-4 timing remains above the strict `0.29765 s` ceiling:
computing heating once per HEALPix latitude ring is bit-for-bit identical to per-cell
evaluation and reduced the exact production head to `0.29995 s`, versus `0.2122 s` on the
matched `origin/main` control and `0.5104 s` for the frozen G3b `CandidateClimate` arm.
The optimized measurement misses the gate by `2.30 ms`. The ceiling and the `1e-6`
stepped-parity tolerance are unchanged; [#1124](https://github.com/adubey/mantle-bloom/issues/1124)
tracks further runtime work. On 2026-12-02 the project owner accepted the measured
`0.29995 s` median for the Gate 3 MVP as a documented exception; this acceptance does not
change the strict `0.29765 s` ceiling or the `1e-6` stepped-parity tolerance.
[#1125](https://github.com/adubey/mantle-bloom/issues/1125)
tracks measuring the weathering input shift. Compatibility was rerun on the 6.2 Myr v1
pickle, both exact v5 saves, the mature v5 save, and the owner-approved converted v5
payload for the 132.6 Myr envelope fixture; each completed two 0.5 Myr steps. Exact
fixture hashes and run metrics are in [the #1110 analysis](../analysis/issue1110/README.md).

### 2026-12-01 — Phase 2 HEALPix moisture

Phase 2 promotes the tested G3b forcing, positive dual transport and conservative
rainfall transfers into production modules around the existing G2 kernel.
[Issue #1111](https://github.com/adubey/mantle-bloom/issues/1111) records the
acceptance checks and [the analysis](../analysis/issue1111/README.md) reports the
parity and timing evidence. Phase 3 owns the `compute_climate` integration.

### 2026-12-01 — Phase 1 HEALPix wind spec and density grid mapping

Updated Phase 1 in `#1112` per the owner's 2026-12-01 direction to match what passed G3b (`WorldExperiment._wind_fields` and `rfc0022_runtime.remap_winds` with `g3b-params.json`): two solstices (single solve at zero tilt), `nside 8` broad thermal anomaly with exact ring-mean subtraction and `-70 Pa/K` thermal pressure, `z0 = 0.03 m` land / `2e-4 m` ocean, 7-iteration Newton drag balance, `max(terrain - 0.5 * (terrain + ring_mean_500km), 0)` blocking relief, and `WindModel` reserved as a seam for deferred W2/W3 tiers. Recorded the owner's density mapping (`0.5` and `1` at `nside 32`; `2`, `4` and `8` at wind `nside 128` / moisture `nside 64`, remapped to each density's lat–lon grid; densities 1 and 4 gate-validated). Placed the wrapper in `backend/app/hydroclimate/climate_wind.py` without wiring `climate.py` (deferred to Phase 3, `#1110`).

### 2026-12-01 — Owner MVP acceptance of G4

The project owner accepted the [G4 coupled-run result](../analysis/issue1098/README.md) for the MVP in the #1098 session, although it fails three preregistered checks. The G4 thresholds compare the candidate with `origin/main` on the same world. The owner judged them too strict for evidence from two seeds on worlds about 47–48% land, where large continents leave dry interiors. Step-length consistency, desert runaway, glacier stock, lakes, erosion and ledger closure pass on both fresh seeds. All four old saves load and step.

| G4 item | Impact |
|---|---|
| Late ice-accumulation rate ≥ 0.25× the control | **Accepted for the MVP with an exception.** Seed 2095303944 gives 0.15× and 0.22× (0.5 and 2.0 Myr); seed 1789257378 passes at 0.26× and 0.35×. The glacier stock passes at 0.35–0.43×. |
| Köppen classes ≥ 1% of land, at least the control's − 3 | **Accepted for the MVP with an exception.** Seed 1789257378 at 2.0 Myr gives 12.2 against 15.6 (floor 12.6); every other case passes, as does the effective-class check everywhere. |
| Save compatibility | **Passes under the recorded amendment** dividing ice closure by step throughput. As first written, one v5 save fails on round-off with no closing ice. |
| Other G4 items | **Pass as written.** |

Both exceptions follow from one cause: the candidate rains 2,693–3,362 mm/yr over the ocean and 240–275 over land (control 1,408–1,520 and 419–512), with a global mean of 1,563–1,882 mm/yr. Follow-up work, not blocking implementation: [#1107](https://github.com/adubey/mantle-bloom/issues/1107) for the ocean/land partition, alongside [#1097](https://github.com/adubey/mantle-bloom/issues/1097)'s inland reach. G4 seeds 1789257378 and 2095303944 are now exposed.

### 2026-11-30 — Owner MVP acceptance of G3

The project owner accepted the [G3b held-out result](../analysis/issue1093/g3b-heldout-report.md)
as the G3 pass for the MVP in the #1093 session. Five fresh worlds pass every
G3 item at density 4. At density 1 they pass every item except the coastal
current contrast, whose equal-world mean is −127.9 mm/yr (3 of 5 worlds
positive). That miss comes mainly from one world, which matches only two
high-latitude coast bands at the coarse grid (one of them −2,435 mm/yr). On the
same cohort, a post-hoc check of the 20–40° bands alone is positive at both
densities (+42.4 and +356.2 mm/yr); this is diagnostic, not acceptance evidence.

| G3 item | Impact |
|---|---|
| Warm-western vs cold-eastern current contrast | **Accepted for the MVP with an exception.** Old: a positive contrast at densities 1 and 4. Accepted: a positive contrast at density 4; the density-1 miss is recorded and carried to follow-up. Reason: the miss reflects sparse high-latitude band matching at the coarse grid. Earth does not show this pairing poleward of about 45°. |
| Density-4 runtime | **Accepted without a re-measure.** The G3b cohort ran on a slower host (6 cores), where legacy `compute_climate` is about 1.6× slower. The previous candidate passed on the reference host at 280.97 ms worst case. Paired same-host timing shows γ_sst 2.5 adds no measurable cost (437 vs 428 ms median). |
| Other G3 items | **Pass as written** at both densities, including the polar cohort revision below. |
| Tuned value | γ_sst = 2.5 (starting value 0.25), chosen on registered tuning seeds only. |

Follow-up work, not blocking G4:

- Restrict the current-contrast check to the subtropical bands, or fix sparse matching at density 1, and confirm it on a fresh cohort.
- Land more than a few hundred kilometres from the coast is nearly rainless on every world. The interior-ratio test has no lower bound, so it does not catch this.
- Open-ocean rain shows blocky texture and straight seams along HEALPix face boundaries.
- Re-measure density-4 runtime on the reference host when it is next available.

### 2026-11-30 — G3 polar cohort criterion

Owner-approved in the #1093 session before any new held-out seeds were drawn.
The polar-land item was being scored world by world. On the 20-world tuning
cohort, 3 of 20 worlds at density 1 and 4 of 20 at density 4 fell outside
20–250 mm/yr, all above the range ([eval20 summary](../analysis/issue1093/eval20-summary.json)).
In the exposed held-out cohort, one of six worlds fell below the range at both
densities, while the cohort means were 129.7 and 118.4 mm/yr
([held-out report](../analysis/issue1093/g3-heldout-report.md)). That world
has a large polar landmass with normal near-coast rain, consistent with the
model's known short continental moisture reach rather than a polar-specific
defect. A per-world range check therefore fails a fresh cohort of five or six
worlds most of the time, regardless of the calibration being tested.

| G3 item | Impact |
|---|---|
| Polar land precipitation | **Revised.** Old: each world's polar-land mean must lie in 20–250 mm/yr. New: at each density, the equal-world cohort mean of per-world polar-land means must lie in 20–250 mm/yr; per-world values are reported as diagnostics; worlds without polar land are N/A. Reason: per-world scoring tests geography (how large and remote a polar continent is) more than the precipitation model, and fails most cohorts by chance. |
| Other G3 criteria | **Unchanged.** The coastal current item keeps the equal-world mean scoring used in the previous held-out run. |
| Held-out seeds | The six previously exposed seeds remain diagnostic only. The next G3 run needs a wholly new cohort drawn after the candidate, scorecard and cohort scorer are frozen. |

### 2026-11-30 — G3 held-out result

The frozen single-layer candidate was evaluated on six fresh generated worlds at
climate densities 1 and 4. The revised wet-windward land score passed its primary
threshold in both mean-elevation bands at both densities. Rain bands, dry interiors,
water closure, transfers, dynamic range and density-4 full-snapshot runtime also met
their thresholds. The cohort's equal-world warm-western-minus-cold-eastern coastal
rain contrast was negative at both densities; one world was below the polar rainfall
floor at both densities. G3 remains open, and the six seeds are exposed. Full results
are in the [held-out report](../analysis/issue1093/g3-heldout-report.md), including
the [per-world JSON](../analysis/issue1093/g3-heldout-results.json) and
[timing samples](../analysis/issue1093/g3-heldout-full-snapshot-timing.json).

| G3 item | Impact |
|---|---|
| Revised rain-shadow score | **Passes** the primary floor in both supported wet-land elevation bands at densities 1 and 4. This applies the revised category definition; it does not upgrade the aggregate all-transect score. |
| Rain bands and continental interiors | **Pass** on all six held-out worlds at both densities. |
| Warm-western/cold-eastern current contrast | **Fails** the expected positive direction on the cohort average at both densities. More than one new held-out cohort is required after any tuning. |
| Polar land precipitation | Cohort means are within 20–250 mm/year, but one world falls below 20 mm/year at both densities; retain this seed-level miss in the gate record. |
| Water and runtime | **Pass.** Maximum water-ledger residual is 1.71e-14; worst density-4 full-snapshot sample is 280.97 ms against the strict 297.65 ms limit. |
| G3 status / seed eligibility | G3 remains open. These six seeds are exposed and may be used for diagnosis only, not as held-out evidence in a later rerun. |

### 2026-11-30 — G3 mountain-transect scorecard

The prior G3 rain-shadow criterion applied one fraction and one raw median contrast
to every eligible transect. The [20-world category diagnostic](../analysis/issue1093/mountain-categories.md)
shows that this pools distinct measurement populations: transects with wet windward
land and leeward land have a strong terrain-added response, while dry-windward cases
have almost none and ocean-sampled transects mix mountain forcing with ocean moisture
sources. For density 4, the two wet-windward land bands have median terrain-added
contrasts of +899 and +388 mm/yr, with 98.5% windward-wetter in each; the density-1
figures are +847 and +432 mm/yr, with 96.8% and 96.0% windward-wetter. This is tuning
evidence from 20 worlds and does not count as held-out acceptance evidence. Because
the wet label is based on ridge-run rainfall, use the matched terrain-added contrast
alongside the raw contrast, and publish per-world outcomes to make the selection and
world variation visible.

| G3 rain-shadow item | Impact |
|---|---|
| Rain-shadow acceptance | **Revised.** Old: aggregate every eligible transect and require the windward-wetter fraction and raw median contrast to meet the primary/fallback floors. New: partition into land/wet, land/dry, and ocean-sampled groups, each split by mean sampled land elevation at 2,000 m; apply the primary/fallback rain-shadow floors only to supported wet-windward land bands and require both raw and matched terrain-added median contrasts. Dry and ocean-sampled categories are diagnostic, not failures. Reason: the aggregate combined forced and unforced precipitation regimes and ocean moisture inputs. |
| Held-out evaluation | **Unchanged, with added reporting.** At least five fresh worlds at densities 1 and 4 remain required. Report category counts and per-world scores; extend the cohort where a rain-shadow category lacks support. |
| Other G3 criteria | **Unchanged.** Rain bands/currents, continental interiors, polar precipitation, dynamic range, closure and runtime thresholds remain as written. |

At the time of this scorecard revision, the held-out seeds remained unexposed and the
diagnostic used the existing 20-world tuning cohort only. The later held-out outcome is
recorded above.

### 2026-11-30 — Coarse two-solstice MVP

The owner selected the fast path after [the G2 trials](https://github.com/adubey/mantle-bloom/pull/1090).
The earlier RFC treated coarse moisture and two seasons as separate fallbacks and required the
analytic wake length. The MVP now combines both cost reductions and checks the visible ridge
response against flat controls. The coarse donor-cell transport dissipates the tested transverse
wake too quickly. More accurate alternatives required repeated solves and exceeded the runtime
target. Exact wake recovery, restoring four seasons, and finer moisture transport are follow-up
work. The numerical and runtime limits stay in place, and G3 still uses fresh held-out worlds.
The [G2 issue](https://github.com/adubey/mantle-bloom/issues/1088) tracks the evidence on the
selected settings.

### 2026-11-30 — HEALPix throughout the climate solver (revision PR)

The owner requested one HEALPix grid for wind and moisture. Previously G2 used a 360×720 latitude–longitude LFPM and required a wind transfer. The proposed revision uses nested HEALPix `nside=32/64/128` for densities 1/2/4, constructs shared face fluxes, and adapts the coarse fallback to parent-child cells. The numerical and runtime thresholds remain; their grid and measured boundary change, with face construction and all integration remaps included. G0's measured baseline remains the historical latitude–longitude baseline. G1's wind evidence ([#1086](https://github.com/adubey/mantle-bloom/pull/1086)) supports testing this grid; it does not establish conservative or accurate HEALPix moisture transport. G2 remains a gate for those claims. G3 held-out worlds remain unexposed.

Existing `ClimateFields`, ocean-current and hydrology consumers use latitude–longitude arrays. During migration these are compatibility interfaces, not a second atmospheric solver: define and test area-conservative remapping for extensive water fluxes and tangent-vector-aware remapping for winds; include its cost and ledger residual in G2/G3. Rendering may project HEALPix fields to image pixels. The implementation may retire these adapters only when consumers and save/API contracts have migrated. No accuracy advantage of either grid is assumed beyond the cited wind-gradient diagnostic.

| Work | Impact |
|---|---|
| G0 | Preserve historical baseline and `0.29765 s` ceiling. |
| G1 | Existing HEALPix wind evidence; no claim about moisture. |
| G2 / #1088 | Replace structured transport and wind-grid transfer with shared HEALPix faces; verify geometry, accuracy, conservation, positivity, fallbacks and integrated runtime. |
| G3/G4 | Retain thresholds, held-out protocol and stepped/save checks; include interface remapping and its ledger. |
| Implementation phases | Use HEALPix internally; migrate or conservatively adapt existing latitude–longitude consumers. |


### 2026-11-30 — HEALPix G1 wind diagnosis

The owner selected HEALPix for a fresh G1 investigation after concern that the prior latitude–longitude polar result could reflect grid geometry. The proposed change replaces the G1 wind grid, makes its timing boundary explicit, and makes monsoon reversal informational; the remaining physical checks and 40 ms wind-solve ceiling remain. At that revision G2 retained structured-grid moisture; the later revision above replaces it with HEALPix.

The [HEALPix diagnostic and evidence PR #1086](https://github.com/adubey/mantle-bloom/pull/1086) reports declining polar gradient error with refinement, bounded synthetic wind bands and a 25.67 ms median kernel-only four-season solve at `nside=128`. Its 23.87–29.97 ms range excludes preparation of dynamic inputs, so input construction and the integrated runtime remain unmeasured. Its synthetic continental box reverses in its mean, but only 24.3% of cells individually reverse. On the owner’s decision, monsoon reversal is informational for MVP rather than a blocking G1 criterion; this patchy response is a known limitation, not a validated monsoon. The ERA5 comparison remains informational. **At that revision G1 was not yet passed**; review and input-construction timing remained; the latter is reported separately and included in the G2 integrated budget, rather than the G1 wind-solve limit. The result does not establish that HEALPix alone fixes the former polar eddy limitation, nor does it verify conservative moisture transport.

### 2026-11-29 — Rust-first MVP implementation plan and wind/solver fallbacks ([revision PR #1080](https://github.com/adubey/mantle-bloom/pull/1080))

The earlier `PR #1077` revision replaced the three-cell zonal pressure-belt basis with an unproven column-temperature potential and gated G2–G4 on matching ±25% seasonal vector and hourly scalar speeds across all 17 ocean bands × 4 seasons plus transient wind–moisture covariance. In `#1078` (`PR #1079`), the fixed-height isothermal candidate produced poleward-increasing sea-level pressure opposing mid-latitude westerlies (4–5/17 bands), even observed ERA5 seasonal MSLP achieved only 6–8/17 bands in the single-slab balance, and WeatherBench2's climatology Zarr yielded zero finite wind–humidity pairs (while full hourly ERA5 requires ~1.75 TB across 525,936 object requests).

This revision unblocks RFC 0022 with a **Rust-first MVP implementation plan** (`climate_wind.rs` + `lfpm.rs` in `backend/rust/`), explicit **ocean-current-first** pipeline ordering (`compute_ocean_currents` / `advect_ocean_temperature` before seasonal LFPM), tiered **fallback ladders** (`W1 → W2 → W3` for wind, `S1 → S2a/S2b → S3` for solver/runtime, `P1 → P2` for rain bands, `H1 → H2` for hydrology coupling), and clean **extension seams** (`WindModel`, `SeasonalWindSnapshot`, `BetaForcing`, `DiffusivityModel`, `ClimateSeasonConfig`) so future climate and wind upgrades can plug in cleanly post-MVP.

**Criterion changes:**
- **G1:** *Old:* seasonal vector magnitude and effective scalar speed within ±25% of matched ERA5 ocean-band means across all available bands and hemispheres, blocking G2. *New:* MVP Wind Readiness Gate verifying directional trade/westerly belts, smooth equatorial ITCZ convergence, ocean $U_{\text{eff}} \in [4, 12]\text{ m/s}$, $z_0$ lowland speeds $\in [2.5, 5.5]\text{ m/s}$, monsoon reversal, Froude blocking, `< 1e-12` drag residual, and `< 0.04 s` density-4 Rust runtime (with W1 → W2 → W3 fallback); `#1078`'s matched ERA5 vector/scalar check is retained as a non-blocking diagnostic scorecard. *Reason:* unblock precipitation delivery without getting stuck on single-slab ERA5 GCM tuning.
- **G2:** *Old:* Python `scipy.sparse` prototype with conditional Rust fallback. *New:* Rust-first structured-grid prototype (`backend/rust/src/lfpm.rs`) with S1 ($2\times 2$-block BiCGSTAB + `rayon`), S2a/S2b runtime fallbacks against G0's `0.29765 s` ceiling, and S3 block-Gauss-Seidel convergence fallback (`< 1e-8` closure). *Reason:* lock predictable density-4 performance and guaranteed M-matrix convergence from the start.
- **G3:** *Old:* static G3b regional targets without explicit ocean-current coastal modulation or MVP fallback floors. *New:* retain primary G3b targets while adding ocean-current warm/cold coastal contrast and clear dynamic range (`< 100` to `2500–6000+ mm/yr`), plus pre-authorized MVP fallback floors ($\ge 65\%$ rain-shadow transects with $> +100\text{ mm/yr}$ contrast; interior $\le 0.55\times$ coast) and P2 $\beta_{\text{lat}}$ fallback if needed. *Reason:* align G3 directly with the desired latitudinal/ocean-current/rain-shadow/dry-interior map outcomes.

See the [impact table in PR #1080](https://github.com/adubey/mantle-bloom/pull/1080#impact) for effects on `#1078`/`PR #1079`, `#1076`, and G1–G4 work. G3 held-out worlds remain fresh and unexposed; `#1078` and this revision used no world seeds.

### 2026-11-29 — G1 benchmark mismatch ([revision PR #1077](https://github.com/adubey/mantle-bloom/pull/1077))

The earlier G1 criterion compared the four-season solver's mean scalar snapshot speed against ERA5's hourly climatological mean scalar speed, required an all-ocean model band to match both Earth hemispheres, and used one ocean-speed criterion despite the different uses of wind in the RFC. The baseline passed 2/9 bands; the other synthetic wind checks passed ([G1 report](https://github.com/adubey/mantle-bloom/blob/1d20e8fd6ab5a933c58251f4c496fa0f4b628dca/analysis/issue1074/README.md), [#1074](https://github.com/adubey/mantle-bloom/issues/1074), [#1075](https://github.com/adubey/mantle-bloom/pull/1075)). The discussion in [#1076](https://github.com/adubey/mantle-bloom/issues/1076) identified temporal-statistic and sampling concerns and proposed vector, scalar and geography checks. Review of the diagnostic code confirms that it averages four seasonal scalar speeds, rather than comparing a seasonal mean-vector magnitude with hourly scalar speed; the specific magnitude and directional-persistence estimates in the discussion are not reproduced by the checked-in baseline report and remain unverified.

**Criterion change:** Old: all-ocean, four-season mean scalar band speeds within $\pm 25\%$ of both available ERA5 hemisphere scalar means. New: compare seasonal vector components/magnitudes and mean scalar speeds to matching ERA5 quantities with documented temporal sampling and Earth ocean masks, separate hemispheres, and retain the $\pm 25\%$ threshold only for statistics matched in definition and sampling. Validate any scalar-variability or eddy closure against the ERA5 statistic it represents. Report the symmetric all-ocean diagnostic separately. This change follows from the baseline's non-matching temporal sampling and model/reference geography; the gate must first determine whether those differences explain the mismatch before rejecting its pressure formulation.

See the [impact table in PR #1077](https://github.com/adubey/mantle-bloom/pull/1077#impact) for effects on G1, #1074/#1075 and blocked G2–G4 work. The RFC remains Accepted; this revision also proposes a temperature-potential pressure model and an eddy-variance scalar-speed closure. G3 held-out worlds remain fresh and unexposed; the winds-only G1 diagnostic uses no world seeds.

## References

- <a id="ref-smithbarstad2004"></a>
Smith, R. B., & Barstad, I. (2004). A linear theory of orographic precipitation. *Journal of the Atmospheric Sciences*, 61(12), 1377–1391. [doi](https://doi.org/10.1175/1520-0469(2004)061<1377:ALTOOP>2.0.CO;2)

- <a id="ref-hergartenrobl2022"></a>
Hergarten, S., & Robl, J. (2022). The linear feedback precipitation model (LFPM 1.0) – a simple and efficient model for orographic precipitation in the context of landform evolution modeling. *Geoscientific Model Development*, 15(5), 2063–2084. [doi](https://doi.org/10.5194/gmd-15-2063-2022)

- <a id="ref-garciacastellanos2015"></a>
Garcia-Castellanos, D., & Jiménez-Munt, I. (2015). Topographic evolution and climate aridification during continental collision: Insights from computer simulations. *PLOS ONE*, 10(6), e0132252. [doi](https://doi.org/10.1371/journal.pone.0132252)

- <a id="ref-marshallplumb2008"></a>
Marshall, J., & Plumb, R. A. (2008). *Atmosphere, Ocean and Climate Dynamics: An Introductory Text*. Academic Press, Elsevier. [publisher](https://www.elsevier.com/books/atmosphere-ocean-and-climate-dynamics/marshall/978-0-12-558691-7)

- <a id="ref-trenberth1998"></a>
Trenberth, K. E. (1998). Atmospheric moisture residence times and cycling: Implications for rainfall rates and climate change. *Climatic Change*, 39, 667–694. [doi](https://doi.org/10.1023/A:1005319109110)

- <a id="ref-okikanae2006"></a>
Oki, T., & Kanae, S. (2006). Global hydrological cycles and world water resources. *Science*, 313(5790), 1068–1072. [doi](https://doi.org/10.1126/science.1128845)

- <a id="ref-makarieva2009"></a>
Makarieva, A. M., Gorshkov, V. G., & Li, B.-L. (2009). Precipitation on land versus distance from the ocean: evidence for a forest pump of atmospheric moisture. *Ecological Complexity*, 6(3), 302–307. [doi](https://doi.org/10.1016/j.ecocom.2008.11.004)

- <a id="ref-vanderent2010"></a>
van der Ent, R. J., Savenije, H. H. G., Schaefli, B., & Steele-Dunne, S. C. (2010). Origin and fate of atmospheric moisture over continents. *Water Resources Research*, 46, W09525. [doi](https://doi.org/10.1029/2010WR009127)

- <a id="ref-eumetsat2011"></a>
EUMETSAT Satellite Application Facility on Climate Monitoring. (2011). *Product User Manual: SSM/I products, release 3.2*, section 3.1.3, “Latent heat flux / Evaporation”. [PDF](https://www.geo.uni-hamburg.de/en/service/icdc/data/atmosphere/docs-atmo/saf-cm-dwd-pum-hoaps3-2-1-1.pdf)
