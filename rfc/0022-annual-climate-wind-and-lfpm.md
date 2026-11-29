# RFC 0022: Climatological Geostrophic-Ekman wind and Linear Feedback Precipitation Model

**Status:** Accepted (owner confirmation, 2026-11-29; revised 2026-11-29 after G1)

**Tracking:** [#1069](https://github.com/adubey/mantle-bloom/issues/1069)
**Date:** 2026-11-29
**Related:** Supersedes/invalidates [RFC 0019](abandoned/0019-conservative-atmospheric-moisture.md) (tracking [#898](https://github.com/adubey/mantle-bloom/issues/898), [#1048](https://github.com/adubey/mantle-bloom/issues/1048), [#1054](https://github.com/adubey/mantle-bloom/issues/1054)); related to [RFC 0015](0015-frozen-water-in-physical-units.md), [RFC 0016](0016-effective-land-water-store.md), [#522](https://github.com/adubey/mantle-bloom/issues/522), [#526](https://github.com/adubey/mantle-bloom/issues/526), [#530](https://github.com/adubey/mantle-bloom/issues/530), [#534](https://github.com/adubey/mantle-bloom/issues/534), [#944](https://github.com/adubey/mantle-bloom/issues/944)

- **Revisions:** Dated entries, newest first, are in the [Revision note](#revision-note) near the end.

## Problem

Mantle-Bloom evolves continental topography, drainage networks, lakes, and glaciers across tectonic steps of $10^4$ to $10^6$ years. Across those timescales, surface morphology is shaped by the steady-state climatological mean of surface wind stress and annual precipitation rather than transient daily weather. Both halves of the current atmospheric model—wind generation (`atmosphere_cfd.py` and `climate.compute_wind`) and moisture/precipitation (`climate.py` and RFC 0019's proposed single-component budget)—fail to represent the controlling physics within the simulator's runtime budget.

This violates five [simulation design principles](../docs/design-principles.md):

- **Principle 6 (*account for material through every process*):** Production `climate.py` clamps humidity to `[MIN_BACKGROUND_HUMIDITY_G_KG, MAX_HUMIDITY_G_KG]`, caps moisture-flux convergence at `MFC_CONVERGENCE_MAX_G_KG`, resets ocean cells to `open_water_humidity_g_kg` without recording evaporation, and adds precipitation on slopes and convergence zones without debiting carried humidity.
- **Principle 5 (*explicit and consistent units*):** Near-surface specific humidity (`humidity_g_kg`) acts simultaneously as an advected mass proxy, an ocean boundary reset, and a linear multiplier (`PRECIP_MM_PER_G_KG`) to annual rainfall in mm/yr, with no consistent column-water inventory or flux divergence.
- **Principle 3 (*model fast processes in aggregate over long steps*):** `atmosphere_cfd.py` integrates shallow-water equations on a HEALPix grid for `SECONDS_PER_TECTONIC_STEP = 86400.0` (one simulated day) per tectonic step, producing an unrelaxed transient snapshot rather than an annual or seasonal equilibrium, while annual-mean insolation averages away monsoonal reversals.
- **Principle 8 (*let each process follow its own physics*):** `climate.compute_wind` omits aerodynamic surface roughness $z_0$ over land (so lowland speeds stay near ocean values, roughly $2\times$ ERA5 reanalysis speeds; `#534`) and deflects air around mountains using heuristic cancel-and-redirect (`_mountain_deflection`) and backward wake walks (`_mountain_wake_factor`) instead of pressure-balanced boundary-layer dynamics and Froude-number blocking.
- **Principle 2 (*keep the planet moving at a useful pace*):** `atmosphere_cfd.py` runs up to `MAX_SUBSTEPS_PER_STEP = 2000` explicit CFL substeps per tectonic step (the reason `World.wind_model` defaults to `"diagnostic"`), yet still lacks baroclinic energy conversion and collapses to $0.42\text{--}0.66\times$ of `climate.planetary_wind` despite `WIND_FORCING_RELAXATION_PER_S = 1.0e-4` (`#530`).

### Measured failure of RFC 0019 and current moisture transport

On `origin/main`, `climate.py` estimates moisture via decoupled 1D zonal and meridional passes (`_humidity_zonal_sweep`, `_humidity_meridional_sweep`), instantaneous upslope extraction (`_orographic_retained_fraction`), a convergence term (`compute_moisture_flux_convergence`), and synthetic spectral Gaussian noise (`_coherent_noise` with `HUMIDITY_NOISE_STD_G_KG` and `MFC_NOISE_STD_G_KG`) to break horizontal banding.

RFC 0019 sought to replace those sweeps with a conservative single-component column-water budget (`P = W / \tau_p` plus ridge interception), keeping wind unchanged. Under owner-preregistered evaluation (`#898`, `#1048`, `#1054`), that approach failed its regional pattern criteria:

1. **Formal G3 failure after three tuning rounds (`#898`):** In [the three-round tuning record](../analysis/rfc0017/g3-three-round-plan.md#three-round-disposition-g3-failed-by-owner-exception), the best eligible conservative candidate (`alpha=1, L=1,500 km`) produced a worst inland-to-coast precipitation ratio of `1.515` on the cold calibration case under CFD winds against the `0.6` limit (interior wetter than coast). The stronger `alpha=2` arm lowered that ratio to `1.300` while dropping inland rain retention to `77.5%`, violating the `80%` safeguard.
2. **Weak or inverted rain shadows (`#1048`, `#1054`):** On the calibration packet (`PR #1050`) using local development save `seed910211954-221.6myr.bloom` (not available for download; metrics summarized in `#1054`), the frozen `ridge_025` candidate achieved global water closure (`2.64e-16` relative residual) but produced *negative* median 3-cell windward-minus-lee rainfall contrasts (`-0.387`, `-0.082`, `-5.546`, and `-8.539 mm/yr`) across the four solver/wind modes, with windward slopes wetter than leeward slopes in only `36.6%` to `45.8%` of overlapping transects (similar to the `35.5%` to `48.8%` range on two previously exposed density-4 worlds, where median lee-side reductions were only `0.52` to `6.25 mm/yr`). Independent packet reviewers rated rain shadows weak/absent and dry interiors inconclusive.
3. **What the evidence does *not* show:** Exact global ledger closure alone does not generate recognizable rain shadows or dry interiors. Furthermore, the experimental delayed-condensate diagnostic in `#1048` only moved intercepted water on the coarse surface graph without cloud-vapor re-evaporation equilibrium or leeward drying; it does not test a complete linear orographic precipitation model.

At the owner's direction (`#1054`) and building on the architectural specification in `mantle-bloom-annual-climate-model-proposal.pdf`, this RFC proposes a unified replacement for both RFC 0019's moisture budget and the split `atmosphere_cfd.py` / `climate.compute_wind` wind architecture. Once accepted and verified through its gates, this RFC invalidates and supersedes RFC 0019.

## Proposed solutions

In nature, large-scale planetary surface winds are governed by the balance between horizontal pressure gradients (set by latitudinal radiative heating, the three-cell meridional circulation, and land-sea thermal contrast), the Coriolis force, and turbulent boundary-layer drag over rough surfaces [[Marshall & Plumb, 2008]](#ref-marshallplumb2008). Across geological timescales, seasonal migration of the thermal equator (the Intertropical Convergence Zone, ITCZ) and continental thermal lows/highs drive monsoon reversals that vanish if only annual-mean solar forcing is used. When airflow meets mountain barriers, kinetic versus potential energy partitioning (the mountain Froude number $Fr = U / (N h_m)$) determines whether air rises over the ridge or deflects laterally around it.

Orographic precipitation and continental moisture penetration depend on two coupled atmospheric moisture phases rather than instant terrain-slope removal [[Smith & Barstad, 2004]](#ref-smithbarstad2004; [Hergarten & Robl, 2022]](#ref-hergartenrobl2022). First, rising air cools and condenses vapor into cloud water and hydrometeors over a finite condensation timescale $\tau_c$, which then fall out over a hydrometeor fallout timescale $\tau_f$ (advecting precipitation onto windward slopes and across crests rather than spiking on single cells). Second, as air descends the lee slope, adiabatic warming raises equilibrium vapor capacity and re-evaporates remaining cloud water, shutting off lee precipitation while leaving a moisture-depleted air column downwind. In the Linear Feedback Precipitation Model (LFPM 1.0) of [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022), linear cloud re-evaporation with thermodynamic equilibrium ratio $\beta = Q_v / Q_c$ produces two distinct spatial scales from a single coupled system: a short orographic adjustment scale $L_s \approx 2\text{--}5\text{ km}$ that smooths terrain roughness physically, and a long continental moisture transport scale $L_l \approx 500\text{--}1000\text{ km}$ matching empirical observations of precipitation decay across continents [[Makarieva et al., 2009]](#ref-makarieva2009).

### Alternatives considered

1. **Option A — 4-Season Geostrophic-Ekman Wind Solver + 2D Spherical Finite-Volume LFPM (Recommended):**
   Replace both `atmosphere_cfd.py` and the heuristic `compute_wind` / 1D moisture sweeps with: (i) a closed-form diagnostic Geostrophic-Ekman planetary boundary layer (PBL) wind solver with surface roughness $z_0$ and Froude-number blocking evaluated at four cardinal astronomical seasons (January, April, July, October); and (ii) a steady-state, two-component 2D spherical finite-volume LFPM solve ($W_v, W_c$ in $\text{kg/m}^2$) per season, fed by bulk aerodynamic ocean/lake evaporation [[EUMETSAT SAF CM, 2011]](#ref-eumetsat2011) and bounded vegetation recycling [[van der Ent et al., 2010]](#ref-vanderent2010), averaged into annual precipitation and wind.
   - *Trade-offs:* Replaces the prognostic CFD wind state completely (keeping legacy fields only for old save compatibility); solves four steady sparse linear systems per `compute_climate` call (or one when `axial_tilt_deg == 0`), requiring linear-time solver performance (`< 1.5×` current diagnostic climate cost at density 4).

2. **Option B — Retain Single-Component Column Budget (RFC 0019) + Planar Fourier Smith-Barstad Filter:**
   Keep RFC 0019's single-component $W$ advection and apply the [[Smith & Barstad, 2004]](#ref-smithbarstad2004) linear Fourier transfer function locally over topography.
   - *Trade-offs:* The planar Fourier model is not natively conservative on a curved sphere, produces negative precipitation in strong lee subsidence unless truncated (which violates Principle 6 mass closure), over-predicts rain on high plateaus unless modified [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022), and leaves `climate.compute_wind`'s missing land roughness and single-season monsoon blindness unfixed. Single-component moisture models without cloud re-evaporation also struggle to separate orographic smoothing from long-range continental decay [[Garcia-Castellanos & Jiménez-Munt, 2015]](#ref-garciacastellanos2015).

3. **Option C — Full Multi-Day Prognostic Moist Shallow-Water / Primitive-Equation CFD:**
   Add prognostic $W_v, W_c$, bulk evaporation, and baroclinic thermal forcing to `atmosphere_cfd.py` and integrate for tens of simulated days per tectonic step to reach climatological equilibrium.
   - *Trade-offs:* Violates Principle 2 due to CFL-limited sub-stepping ($\sim 10^4$ substeps for 30+ simulated days per tectonic step, $> 10\times$ slower), adds persistent state migration, and repeats the tuning fragility documented in RFC 0019's rejected Option C.

### Recommendation

Adopt **Option A**. It directly resolves the failure modes of both RFC 0019 (exact conservation without rain shadows) and `atmosphere_cfd.py` / `climate.compute_wind` (velocity collapse, missing land roughness, missing seasonal monsoons), keeps zero persistent atmospheric state, preserves exact finite-volume water closure, and scales linearly $O(N)$ with grid size.

## Design

### Physical units and conventions

All internal climate quantities use explicit SI units:

| Quantity | Symbol | Units | Conversion / Reference |
|---|---|---|---|
| Grid latitude, longitude | $\phi, \lambda$ | $\text{rad}$ | Cell centers on $(H, W)$ equirectangular grid; $a = 6.371\times 10^6\text{ m}$ (`plates.PLANET_RADIUS_KM * 1000`) |
| Cell surface area | $A_i$ | $\text{m}^2$ | $a^2 \Delta\lambda (\sin\phi_{i+1/2} - \sin\phi_{i-1/2})$, exact sphere sum $4\pi a^2$ |
| Surface pressure | $P_s$ | $\text{Pa}$ | Reference sea-level pressure $P_0 = 101325\text{ Pa}$ |
| Surface wind (10 m) | $\mathbf{u}_s = (u_s, v_s)$ | $\text{m/s}$ | Eastward ($u_s$), northward ($v_s$) |
| Column water mass (vapor, cloud) | $W_v, W_c$ | $\text{kg/m}^2$ | Numerically equal to mm of liquid water equivalent ($\rho_{\text{water}} = 1000\text{ kg/m}^3$) |
| Specific humidity | $q_{\text{air}}, q_{\text{sat}}$ | $\text{kg/kg}$ | Exposed as `humidity_g_kg = 1000.0 * q_air` in $\text{g/kg}$ |
| Moisture flux (evap, precip) | $E, P$ | $\text{kg}/(\text{m}^2\cdot\text{s})$ | Annualized rate: $P_{\text{mm/yr}} = P \times 365.25 \times 86400$ ($1\text{ mm/yr} \approx 3.1688\times 10^{-8}\text{ kg}/(\text{m}^2\cdot\text{s})$) |

**Scale check against Earth climatology:** Using [[Trenberth, 1998]](#ref-trenberth1998) global-mean precipitable water $\overline{W} \approx 24.6\text{ kg/m}^2$ and precipitation $\overline{P} \approx 2.69\text{ mm/day} \approx 3.11\times 10^{-5}\text{ kg}/(\text{m}^2\cdot\text{s})$, global residence time is $\tau_p = \overline{W}/\overline{P} \approx 9.1\text{ days}$. With $\tau_c \approx \tau_f \approx 1500\text{ s}$ and sea-level equilibrium $\beta_0 \approx 10$, the LFPM effective residence time is $\tau_{\text{eff}} \approx \tau_f (1 + \beta_0) \approx 4.6\text{ hours}$ in precipitating updrafts and $L_l \approx |\mathbf{v}|\tau_f(1+\beta_0) \sim 600\text{ km}$ at $|\mathbf{v}| = 10\text{ m/s}$ across continents, while global ocean/land recycling yields global mean residence times in the $5\text{--}12\text{ day}$ range, with ~87% ocean evaporation share and ~78% ocean precipitation share [[Oki & Kanae, 2006]](#ref-okikanae2006) as non-rigid Earth sanity checks.

---

### Part 1: 4-Season Climatological Geostrophic-Ekman Wind Solver

#### 1.1 Seasonal insolation and surface temperature

To capture monsoonal wind reversals and seasonal ITCZ migration, the solver evaluates four cardinal astronomical snapshots $k \in \{0, 1, 2, 3\}$ with solar declinations $\delta_k \in \{-\epsilon_{\text{tilt}}, 0, +\epsilon_{\text{tilt}}, 0\}$, where $\epsilon_{\text{tilt}} = \text{radians}(\text{world.axial\_tilt\_deg})$. When `abs(world.axial_tilt_deg) <= 1e-6`, all four seasons are identical, so the solver runs once ($k=0$) and skips the 3 duplicate solves.

For each season $k$, the daily-mean top-of-atmosphere insolation at latitude $\phi$ is:

$$S(\phi, \delta_k) = \frac{S_0 \cdot m_{\text{solar}}}{\pi} \left[ h_0 \sin\phi \sin\delta_k + \cos\phi \cos\delta_k \sin h_0 \right]$$

where $S_0 = 1361.0\text{ W/m}^2$ (`SOLAR_CONSTANT_W_M2`), $m_{\text{solar}} = \text{world.solar\_multiplier}$, and $h_0 = \arccos(\text{clip}(-\tan\phi \tan\delta_k, -1, 1))$ is the sunset hour angle (handling polar day $h_0=\pi$ and polar night $h_0=0$ cleanly).

Because continental crust has low effective thermal capacity compared to the oceanic mixed layer, land surface temperature responds strongly to seasonal insolation departures from the annual mean, whereas ocean SST remains buffered around its advected annual-mean distribution:

$$T_{\text{land}}^{(k)}(\phi, \lambda) = T_{\text{land,annual}}(\phi, \lambda) + \alpha_{\text{land,seas}} \cdot \Delta T_{\text{insol}}(\phi, \delta_k) - \Gamma \max(z_s, 0) - \Delta T_{\text{ice\_age}}$$

$$T_{\text{ocean}}^{(k)}(\phi, \lambda) = T_{\text{ocean,annual}}(\phi, \lambda) + \alpha_{\text{ocean,seas}} \cdot \Delta T_{\text{insol}}(\phi, \delta_k) - \Delta T_{\text{ice\_age}}$$

where $\Delta T_{\text{insol}}(\phi, \delta_k) = \Delta T_{\text{seas,scale}} \cdot (S(\phi, \delta_k) - \bar{S}(\phi)) / S_{\text{ref}}$, $\Gamma = 0.0065\text{ K/m}$ (`LAPSE_RATE_C_PER_KM`), $\alpha_{\text{land,seas}} \approx 0.7$ and $\alpha_{\text{ocean,seas}} \approx 0.15$ represent land-vs-ocean thermal inertia contrast (with ocean clamped above freezing $-2^\circ\text{C}$), and $\Delta T_{\text{ice\_age}} = \text{ice\_age\_cooling\_c}(\text{world})$. Annual-mean `land_temperature_c` and `ocean_temperature_c` continue to use the calibrated baselines (`compute_land_temperature`, `compute_ocean_temperature_baseline`, and `advect_ocean_temperature`) so existing downstream calibrations (biomes, sea ice, glaciers) do not shift unexpectedly on annual temperature alone.

#### 1.2 Surface pressure target (correcting the PDF hypsometric sign)

> **Correction to draft PDF Eq. (4):** The draft PDF wrote $P_s = P_0 \exp(-g H_{\text{trop}} / (R_d \langle T \rangle))$, which makes $P_s$ *increase* monotonically with column temperature $\langle T \rangle$ and sets pressure at the ground to $\sim 300\text{ hPa}$ instead of sea-level pressure $\sim 1013\text{ hPa}$. Physically, a warmer air column expands vertically (larger scale height), lowering *sea-level* surface pressure beneath warm thermal lows (ITCZ, summer continents) and raising it beneath cold dense air (winter continents, polar highs) [[Marshall & Plumb, 2008]](#ref-marshallplumb2008).

Sea-level-equivalent surface pressure $P_s^{(k)}(\phi, \lambda)$ (in Pa) is therefore constructed as the sum of the dynamically driven three-cell zonal belt profile and the thermally driven land-sea baroclinic anomaly:

$$P_s^{(k)}(\phi, \lambda) = P_{\text{zonal}}(\phi, \delta_k) + \Delta P_{\text{thermal}}^{(k)}(\phi, \lambda)$$

1. **Planetary pressure belts $P_{\text{zonal}}(\phi, \delta_k)$:** Represents the Hadley/Ferrel/Polar three-cell sea-level pressure distribution whose ITCZ shifts seasonally by $\phi_{\text{ITCZ}}(\delta_k) = \eta_{\text{ITCZ}} \delta_k$ ($\eta_{\text{ITCZ}} \approx 0.5$, placing the ITCZ near $\pm 11.7^\circ$ at Earth solstice):
   - Equatorial ITCZ trough near $\phi = \phi_{\text{ITCZ}}$ ($P \approx 1009\text{ hPa}$),
   - Subtropical high-pressure ridges near $\phi_{\text{eff}} = \pm 30^\circ$ ($P \approx 1020\text{ hPa}$),
   - Subpolar low-pressure belts near $\phi_{\text{eff}} = \pm 60^\circ$ ($P \approx 998\text{ hPa}$),
   - Polar high-pressure caps toward $\pm 90^\circ$ ($P \approx 1015\text{ hPa}$),
   represented as a smooth $C^2$ trigonometric/Gaussian belt basis in shifted latitude so gradients $\partial P_{\text{zonal}} / \partial \phi$ vanish smoothly at the poles and have exact analytical smoothness.
2. **Land-sea thermal anomaly $\Delta P_{\text{thermal}}^{(k)}$:** Computed from sea-level-equivalent surface temperature $T_{\text{sl}}^{(k)} = T_s^{(k)} + \Gamma \max(z_s, 0)$ (so elevation lapse-rate cooling does not spuriously turn tall plateaus into permanent intense anticyclones, isolating true land-sea thermal contrast), smoothed horizontally over synoptic scale $L_P \approx 1000\text{ km}$ via isotropic spherical diffusion, and converted with negative thermal-low sign:
   $$\Delta P_{\text{thermal}}^{(k)}(\phi, \lambda) = -\gamma_P \left( T_{\text{sl,smooth}}^{(k)}(\phi, \lambda) - \overline{T}_{\text{sl,smooth}}^{(k)}(\phi) \right)$$
   with $\gamma_P \approx 70\text{ Pa/K}$ ($0.7\text{ hPa/K}$). Over a $+15\text{ K}$ warm summer continent, $\Delta P_{\text{thermal}} \approx -10.5\text{ hPa}$ creates a continental thermal low drawing maritime monsoon winds onshore; over a $-20\text{ K}$ cold winter continent, $\Delta P_{\text{thermal}} \approx +14\text{ hPa}$ drives dry offshore winter monsoons.

#### 1.3 Singularity-free Geostrophic-Ekman PBL wind balance

> **Correction to draft PDF Eqs. (8) & (11):** Discontinuous $\text{sign}(f)$ at $\phi = 0$ and the PDF's $-\text{sign}(f)(\hat{\mathbf{z}}\times\mathbf{u}_g)\sin\alpha$ sign error would turn wind *away* from low pressure and create a jump at the equator. Using the exact steady-state Guldberg-Mohn / Ekman linear-friction balance removes both issues analytically [[Marshall & Plumb, 2008]](#ref-marshallplumb2008).

In the planetary boundary layer of depth $\delta_{\text{PBL}} \approx 1000\text{ m}$, steady horizontal momentum balances Coriolis acceleration, horizontal pressure gradient, and turbulent surface drag:

$$f \hat{\mathbf{z}} \times \mathbf{u}_s + r \mathbf{u}_s = -\frac{1}{\rho_0} \nabla_h P_s$$

where $f = 2\Omega\sin\phi$ ($\Omega = 7.2921\times 10^{-5}\text{ rad/s}$), $\rho_0 = 1.2\text{ kg/m}^3$, and $\nabla_h P_s = \left(\frac{1}{a\cos\phi}\frac{\partial P_s}{\partial\lambda},\; \frac{1}{a}\frac{\partial P_s}{\partial\phi}\right)$. Solving the $2\times 2$ linear system analytically yields:

$$u_s = -\frac{1}{\rho_0 (f^2 + r^2)}\left(r \frac{\partial P_s}{\partial x} + f \frac{\partial P_s}{\partial y}\right), \qquad v_s = -\frac{1}{\rho_0 (f^2 + r^2)}\left(r \frac{\partial P_s}{\partial y} - f \frac{\partial P_s}{\partial x}\right)$$

where $\partial P_s / \partial x = \frac{1}{a \cos\phi}\frac{\partial P_s}{\partial\lambda}$ and $\partial P_s / \partial y = \frac{1}{a}\frac{\partial P_s}{\partial\phi}$ (with polar rows $\pm 90^\circ$ evaluated smoothly using vector-mean cross-polar differences or zero zonal gradient). Note the behavior:
- **Equatorial smoothness:** At $\phi = 0$, $f = 0$, giving $\mathbf{u}_s = -\frac{1}{\rho_0 r}\nabla_h P_s$ (pure frictionally balanced down-gradient flow into the ITCZ) with no singularity or `sign(f)` discontinuity.
- **Correct cross-isobar turning:** In the Northern Hemisphere ($f > 0$), for subtropical high south to ITCZ north ($\partial P_s / \partial y > 0, \partial P_s / \partial x = 0$), $u_s < 0$ (easterly trade wind) and $v_s < 0$ (equatorward toward low pressure), turning across isobars toward low pressure by $\tan\alpha_{\text{cross}} = r/|f|$. In the Southern Hemisphere ($f < 0$, $\partial P_s / \partial y < 0$ from SH subtropical high north to ITCZ), $u_s < 0$ (easterly) and $v_s > 0$ (equatorward).
- **Roughness-dependent drag $r$:** From neutral logarithmic boundary-layer theory, the 10 m drag coefficient is:
  $$C_d = \left(\frac{\kappa}{\ln(10.0 / z_0)}\right)^2, \qquad \kappa = 0.4$$
  with aerodynamic roughness length $z_0$:
  - Open ocean (`is_ocean`): $z_0 = 2.0\times 10^{-4}\text{ m}$ ($C_d \approx 1.37\times 10^{-3}$),
  - Flat/lowland land ($z_s \le 500\text{ m}$, moderate/sparse cover): $z_0 = 0.03\text{ m}$ ($C_d \approx 4.76\times 10^{-3}$),
  - Elevated/forested/rugged land (ramping with terrain height/roughness or lagged forest biome): $z_0 \in [0.03, 0.8]\text{ m}$ ($C_d \approx 0.0048\text{--}0.025$).
  The effective Rayleigh friction rate is $r = C_d |\mathbf{u}_s| / \delta_{\text{PBL}} + r_{\min}$ (with small floor $r_{\min} \approx 2\times 10^{-5}\text{ s}^{-1}$ representing free-tropospheric turbulent exchange so $f=0, |\mathbf{u}_s|\to 0$ remains well-posed). Because $r$ depends on $|\mathbf{u}_s|$, 3 vectorized fixed-point iterations from initial $|\mathbf{u}_s|^{(0)} = 7\text{ m/s}$ converge $|\mathbf{u}_s|$ to $< 10^{-3}\text{ m/s}$.

#### 1.4 Orographic deflection and Froude-number blocking

When boundary-layer wind $\mathbf{u}_s$ encounters a topographic barrier of effective ridge height $h_m = \max(z_s - z_{\text{base}}, 0)$ (where $z_{\text{base}}$ is a broad regional baseline smoothed over $\sim 500\text{ km}$), flow partitioning is governed by the mountain Froude number:

$$Fr = \frac{|\mathbf{u}_s|}{N \max(h_m, h_{\min})}$$

where $N = 0.01\text{ s}^{-1}$ is the Brunt-Väisälä buoyancy frequency and $h_{\min} = 50\text{ m}$. Define the smooth blocked fraction $b = \text{clip}(1.0 - Fr, 0.0, 1.0)$:
- **Unblocked component ($1 - b$):** Air flows over the ridge, driving orographic ascent in the LFPM via elevation forcing $\beta(H)$.
- **Blocked component ($b$):** The component of wind directed *into* the uphill smoothed terrain gradient $\hat{\mathbf{n}}_{\text{up}} = \nabla z_{\text{smooth}} / |\nabla z_{\text{smooth}}|$ (when $\mathbf{u}_s \cdot \hat{\mathbf{n}}_{\text{up}} > 0$) is redirected along the lower-elevation topographic contour tangent $\hat{\mathbf{t}}$ with lee wake damping $\kappa_{\text{wake}} \approx 0.15$:
  $$\mathbf{u}_{\text{blocked}} = (\mathbf{u}_s \cdot \hat{\mathbf{t}})\hat{\mathbf{t}} + \kappa_{\text{wake}} (\mathbf{u}_s \cdot \hat{\mathbf{n}}_{\text{up}})\hat{\mathbf{n}}_{\text{up}}$$
  $$\mathbf{u}_s^{(k)} = (1 - b)\mathbf{u}_s + b\,\mathbf{u}_{\text{blocked}}$$

At low barriers ($h_m < 500\text{ m}$ at $8\text{ m/s}$, $Fr > 1.6$), $b = 0$ and flow is unblocked; at high steep cordilleras ($h_m = 3000\text{ m}$, $Fr \approx 0.27$), $73\%$ of the low-level flow deflects laterally around the range.

#### 1.5 Seasonal wind and transport averaging

Crucially, **each season $k$ drives its own LFPM moisture solve** ($\mathbf{u}_s^{(k)} \mapsto P^{(k)}, W_v^{(k)}, W_c^{(k)}$), and the annual climatological fields are the seasonal averages:

$$\overline{\mathbf{u}}_s = \frac{1}{K}\sum_{k=1}^{K} \mathbf{u}_s^{(k)}, \qquad \overline{P} = \frac{1}{K}\sum_{k=1}^{K} P^{(k)}, \qquad \overline{W}_v = \frac{1}{K}\sum_{k=1}^{K} W_v^{(k)}$$

(with $K=4$ when `axial_tilt_deg > 1e-6`, $K=1$ when `axial_tilt_deg <= 1e-6`). Solving LFPM *before* averaging winds preserves monsoonal moisture delivery: if opposing summer onshore and winter offshore winds were averaged to $\overline{\mathbf{u}}_s \approx 0$ before transport, monsoon continents would become artificially arid.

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
- $\epsilon_{\text{biome}} \in [0, 0.35]$ is the bounded immediate vegetation transpiration recycling fraction, so net runoff-contributing precipitation is $P_{\text{eff}} = (1 - \epsilon_{\text{biome}}) P$,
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

#### 2.3 Large-scale dynamical ascent modulation (Ekman pumping & ITCZ)

In 2D surface-wind flow, horizontal wind convergence $\nabla \cdot \mathbf{u}_s < 0$ already concentrates column water $(W_v, W_c)$ conservatively into the ITCZ and subpolar convergence belts via the finite-volume flux term $\nabla \cdot (\mathbf{v} W_v)$. In addition, regions of strong dynamical convergence (ITCZ, cyclonic troughs) exhibit deeper convective overturning and faster effective rainout, whereas subtropical highs exhibit large-scale subsidence that suppresses condensation efficiency [[Marshall & Plumb, 2008]](#ref-marshallplumb2008).

To ensure sharp equatorial-to-subtropical contrast ($\ge 1.8$) without violating water conservation, $\beta$ (or $\tau_f$) may be modulated conservatively by the smoothed horizontal wind divergence $\chi = -\nabla \cdot \mathbf{u}_s$:

$$\beta_{\text{eff}} = \beta(H) \cdot \text{clip}\left(\exp\left(-\gamma_{\text{conv}} \frac{\chi}{\chi_{\text{ref}}}\right),\; \frac{1}{m_{\text{conv}}},\; m_{\text{sub}}\right)$$

Because this only shifts the vapor-cloud equilibrium $\beta_{\text{eff}} > 0$ inside the conservative LFPM operator, **it creates zero unbudgeted water**: stronger ITCZ rainout still debits $W_c$ and $W_v$ exactly once, and subtropical subsidence holds moisture in vapor $W_v$ rather than deleting it. Gate G2/G3 tests $\gamma_{\text{conv}} = 0$ (pure flux-convergence) vs $\gamma_{\text{conv}} > 0$ to check whether pure flux-convergence already exceeds the $\ge 1.8$ ITCZ ratio or needs convective $\beta$-modulation.

---

### Part 3: Surface Moisture Fluxes, Corrected Units, and Closed-Ledger Invariants

#### 3.1 Bulk aerodynamic ocean and lake/river evaporation

> **Correction to draft PDF Section 4.1:** The PDF wrote $q_{\text{air}} \approx Q_v / H_{\text{mix}}$, which omits air density $\rho_0 \approx 1.2\text{ kg/m}^3$ and equates column water height $Q_v$ (in meters, i.e. $1000\text{ kg/m}^2$ per meter) without converting mass units. In consistent SI units:
> $$q_{\text{air}} = \frac{W_v}{\rho_0 H_{\text{mix}}} \quad \left[\frac{\text{kg/m}^2}{(\text{kg/m}^3)(\text{m})} = \text{kg/kg}\right]$$
> For example, tropical $W_v = 40\text{ kg/m}^2$ with $\rho_0 = 1.2\text{ kg/m}^3$ and $H_{\text{mix}} = 2000\text{ m}$ gives $q_{\text{air}} = 40 / 2400 = 0.0167\text{ kg/kg} = 16.7\text{ g/kg}$, matching real tropical boundary-layer specific humidity.

Over open ocean (`is_ocean`) and open inland water (`lake_depth_m > 0` or `channel_depth_m > 0` above freezing $T_s > 0^\circ\text{C}$), evaporation follows the bulk aerodynamic formula [[EUMETSAT SAF CM, 2011]](#ref-eumetsat2011):

$$E_{\text{water}}(\mathbf{x}) = f_{\text{water}}(\mathbf{x}) \, \rho_0 C_E \max(|\mathbf{u}_s|, u_{\text{gust}}) \max\big(q_{\text{sat}}(T_{\text{water}}) - q_{\text{air}}(\mathbf{x}),\; 0\big)$$

where:
- $C_E \approx 1.3\times 10^{-3}$ is the dimensionless bulk moisture transfer coefficient,
- $u_{\text{gust}} \approx 1.0\text{ m/s}$ is a minimum convective gustiness floor in calm doldrums (standard bulk-flux parameterization so calm tropical waters still evaporate),
- $q_{\text{sat}}(T) = \frac{\epsilon_{\text{mol}} e_{\text{sat}}(T)}{P_s - (1 - \epsilon_{\text{mol}}) e_{\text{sat}}(T)}$ with $\epsilon_{\text{mol}} = 0.622$ and $e_{\text{sat}}(T_C) = 610.94 \exp\big(\frac{17.625 T_C}{T_C + 243.04}\big)\text{ Pa}$,
- $f_{\text{water}} = 1.0$ for `is_ocean`, and for land cells with lakes/rivers, $f_{\text{water}} = \text{clip}(f_{\text{lake}} + f_{\text{river}}, 0, 1)$ computed from `lake_depth_m` and `channel_depth_m` (zeroed where $T_s \le 0^\circ\text{C}$).

**Implicit M-matrix treatment of $(q_{\text{sat}} - q_{\text{air}})$:** Writing $E_{\text{water}} = k_{\text{evap}} \max(W_{\text{sat}} - W_v, 0)$ where $k_{\text{evap}} = \frac{f_{\text{water}} C_E \max(|\mathbf{u}_s|, u_{\text{gust}})}{H_{\text{mix}}}\; [\text{s}^{-1}]$ and $W_{\text{sat}} = \rho_0 H_{\text{mix}} q_{\text{sat}}(T_{\text{water}})\; [\text{kg/m}^2]$ reveals that $E_{\text{water}} = k_{\text{evap}} W_{\text{sat}} - k_{\text{evap}} W_v$ on active cells ($W_v < W_{\text{sat}}$):
- The constant term $+k_{\text{evap}} W_{\text{sat}} \ge 0$ goes to the RHS source vector $\mathbf{S}$,
- The linear sink $+k_{\text{evap}} W_v$ adds **positively to the matrix diagonal** of $W_v$, strengthening diagonal dominance and preserving the M-matrix guarantee ($W_v \ge 0, W_c \ge 0$)!
- A 3-iteration active-set Picard loop updates the active mask $(W_v < W_{\text{sat}})$ so cells where advected moist air exceeds local $W_{\text{sat}}$ have $E_{\text{water}} = 0$ identically (no unphysical negative dew condensation unless explicitly modeled).

#### 3.2 Bounded vegetation transpiration recycling and ownership

Vegetation transpiration uses the same one-step-lagged biome classification from `world.climate_cache` as existing `climate.py` (zero on cold start when `world.climate_cache is None`, self-correcting after one step), mapped to a dimensionless recycling efficiency $\epsilon_{\text{biome}} \in [0, 0.35]$:
- Tropical rainforest / monsoon (`Af`, `Am`): $\epsilon_{\text{biome}} = 0.25\text{--}0.35$
- Temperate / moist broadleaf forests (`Cfa`, `Cfb`, `Dfb`, etc.): $\epsilon_{\text{biome}} = 0.15\text{--}0.22$
- Savanna / grassland / dry woodland (`Aw`, `As`, `BSh`, `BSk`, `Csa`, etc.): $\epsilon_{\text{biome}} = 0.03\text{--}0.10$
- Desert / tundra / glacial ice / ocean (`BWh`, `BWk`, `ET`, `EF`, pelagic): $\epsilon_{\text{biome}} = 0.0$

Because $\epsilon_{\text{biome}} \le 0.35 < 1.0$ strictly, integrating $+\epsilon_{\text{biome}} W_c / \tau_f$ into the steady LFPM operator preserves strict column-sum dominance of the $2N\times 2N$ system: the net sink on $(W_v + W_c)$ at every land cell is $(1 - \epsilon_{\text{biome}}) W_c / \tau_f \ge 0.65 W_c / \tau_f > 0$, making infinite runaway mathematically impossible.

**Single-owner accounting with `hydrology.py` / `lakes.py`:** Gate G0 audits the existing `RIVER_EVAPORATION_*` terms in `hydrology.py` and `lakes.py` evaporation against `E_water` and $P_{\text{eff}} = (1 - \epsilon_{\text{biome}}) P$:
- Either hydrology receives gross `precipitation_mm` ($P$) and debits $\epsilon_{\text{biome}} P$ + lake/river evaporation once (or RFC 0016's effective land-water store caps soil transpiration by available soil water), OR hydrology receives $P_{\text{eff}}$ directly for runoff/soil while `lakes.py` owns lake surface evaporation. Gate G0 settles the exact seam before Phase 3 lands so no drop is counted or debited twice.

#### 3.3 Spherical finite-volume discretization and $O(N)$ sparse solver

On the $(H, W)$ equirectangular grid with $N = H \times W$, latitudes $\phi_i \in (-\pi/2, \pi/2)$ at cell centers, cell faces at $\phi_{i\pm 1/2}$ ($\phi_{-1/2} = +\pi/2$ north pole, $\phi_{H-1/2} = -\pi/2$ south pole), $\Delta\lambda = 2\pi / W$, and $\Delta\phi = \pi / H$:

1. **Exact spherical cell area:**
   $$A_i = a^2 \Delta\lambda \left| \sin\phi_{\text{north}(i)} - \sin\phi_{\text{south}(i)} \right|, \qquad \sum_{i,j} A_i = 4\pi a^2$$
2. **Conservative face fluxes (exact telescoping):**
   - East/west faces ($j + 1/2$, periodic $\lambda \bmod W$): face length $L_{x,i} = a \Delta\phi$, upwind advection $F_{x}^{\text{adv}} = L_{x,i} [\max(u_{j+1/2}, 0) W_{i,j} + \min(u_{j+1/2}, 0) W_{i,j+1}]$, diffusive flux $F_{x}^{\text{diff}} = -L_{x,i} D_{i,j+1/2} \frac{W_{i,j+1} - W_{i,j}}{a \cos\phi_i \Delta\lambda}$.
   - North/south faces ($i + 1/2$): face length $L_{y,i+1/2} = a \cos(\phi_{i+1/2}) \Delta\lambda$ (which vanishes identically at the north and south poles $\cos(\pm\pi/2) = 0$, closing polar transport with **zero** polar clamps or filters!), upwind advection and centered diffusion between rows $i$ and $i+1$.
3. **Sparse linear system $\mathbf{M} \mathbf{W} = \mathbf{S}$:**
   Unknowns interleaved as $\mathbf{W} = [W_{v,0}, W_{c,0}, \dots, W_{v,N-1}, W_{c,N-1}]^T \in \mathbb{R}^{2N}$. Every off-diagonal entry is $\le 0$, every diagonal entry is $> 0$, and every column sum (in area-integrated balance $\mathbf{A}^T \mathbf{M}$) equals $A_m (k_{\text{evap},m} + (1 - \epsilon_{\text{biome},m})/\tau_f)$ on the vapor/cloud slots—strictly positive wherever evaporation or rainout is active. Thus $\mathbf{M}$ is an M-matrix: $\mathbf{W} \ge 0$ everywhere is guaranteed mathematically, and area-weighted ledger closure holds to solver tolerance ($\sim 10^{-14}$ with `bicgstab` + `spilu` at `rtol=1e-11`, or exact machine precision $10^{-15}$).

---

### Bounds, timestep robustness, conservation, and runtime

- **Bounds:** All fractions ($\epsilon_{\text{biome}}, b, f_{\text{water}}$) are clipped to $[0, 1]$; thicknesses, areas, diffusivities, wind speeds, $\beta \ge \beta_{\min} > 0$, $W_v \ge 0$, $W_c \ge 0$, $P \ge 0$, $E \ge 0$ are strictly nonnegative. No unbudgeted humidity floor (`MIN_BACKGROUND_HUMIDITY_G_KG`), ceiling (`MAX_HUMIDITY_G_KG`), or convergence cap (`MFC_CONVERGENCE_MAX_G_KG`) remains.
- **Timestep robustness:** Because both the Geostrophic-Ekman wind solver and the LFPM are steady-state diagnostic equilibrium solves of the current terrain and ocean state, results at any tectonic step depend only on the physical state at that step, not on $\Delta t_{\text{step}}$. Removing `_coherent_noise` from humidity and convergence also eliminates drifting-noise step artifacts; ocean current mixing noise stays deterministic in `(seed, elapsed_years)`. Gate G4 verifies step-length invariance by comparing `0.5 Myr` and `2.0 Myr` coupled stepped replays.
- **Conservation and ownership:** Each cell area $A_i$ is disjoint; internal edge fluxes cancel identically; `E_ocean`, `E_lake`, and `E_transp` each have one explicit surface owner; global closure residual $|\sum A_i (E_{\text{ocean},i} + E_{\text{lake},i} - P_{\text{eff},i})| / \sum A_i E_{\text{surf},i} < 10^{-12}$ is checked in unit tests and diagnostic assertions.
- **Runtime budget and fallback:** At climate density 4 ($360 \times 720$, $N = 259{,}200$, $2N = 518{,}400$), 4 seasonal solves must complete so total `compute_climate` runtime stays **strictly below $1.5\times$ the current diagnostic `compute_climate` baseline** (and far below the retired CFD mode). Gate G2 benchmarks `scipy.sparse.linalg.bicgstab` + `spilu` (pre-computing structural matrix templates and reusing sparsity pattern) vs a compiled Rust sparse solver (`_climate_rust`) or a 2-level coarse-grid warm-start / density-2 LFPM solve with conservative bilinear downscaling if Python `spilu` exceeds budget.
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

2. **G1 — Geostrophic-Ekman wind validation (standalone diagnostic):**
   - Keep the G1 baseline result visible: the standalone diagnostic passed 2 of 9 absolute-latitude ocean bands, while the lowland, equatorial, monsoon and ridge checks passed ([#1074](https://github.com/adubey/mantle-bloom/issues/1074), [results PR #1075](https://github.com/adubey/mantle-bloom/pull/1075)). Its model statistic is the equal-weight mean of four seasonal **scalar snapshot speeds**; its reference is a 1990–2019 hourly mean scalar speed. The statistics share the scalar-speed definition, but differ in temporal sampling, geography and spatial sampling. The result establishes a mismatch for that benchmark; it does not isolate its cause.
   - Before calibrating the pressure profile, produce a matched comparison from a reproducible ERA5 source with (a) seasonal means of the eastward and northward wind components and their vector magnitude, and (b) mean instantaneous scalar speed, with hourly variability summarized separately. Extend the compact ERA5 artifact or add a new one: the current [RFC 0019-era summary](../analysis/issue526/era5_wind_climatology.json) contains annual latitude-band summaries, not seasonal fields or hourly variance. Report both hemispheres separately, use ERA5's ocean mask for the Earth-geography comparison, and document regridding, area weights, temporal windows and missing bands. Compare the seasonal model vector with the corresponding ERA5 seasonal mean vector for mean-flow validation. Do not call a root-mean-square speed an ERA5 mean scalar speed; if a variability closure is proposed, validate the actual scalar statistic against hourly data.
   - State the scope of the transport check: LFPM uses winds to advect moisture, for which mean wind alone does not establish the effect of transient wind-moisture covariance. Quantify or bound that term from ERA5, or record it as unresolved; do not assume rapidly reversing winds make no net moisture transport.
   - Evaluate model and reference on matched geography and sampling. For the Earth benchmark, use an Earth land-sea mask and retain separate Northern and Southern Hemisphere results. Keep the all-ocean symmetric run as a distinct idealized check; compare it with an aquaplanet reference only if a reproducible reference dataset is supplied. Do not fold both hemispheres into one model band and require that it match each hemisphere independently.
   - Compare at least the current zonal-belt plus land-sea thermal-anomaly profile with a smooth temperature-gradient/thermal-wind formulation and a two-layer baroclinic alternative. Check pressure as well as winds, including the weak-gradient regions near subtropical highs and subpolar lows. Treat flat-belt stagnation and missing eddy momentum convergence as candidate mechanisms until these comparisons establish their contribution. Any parameterized eddy contribution must state whether it predicts mean scalar speed, RMS speed, or momentum/moisture flux, and how that quantity is estimated.
   - Check: (a) seasonal mean vector components and magnitude against matched ERA5 seasonal fields, with an agreed tolerance reported by hemisphere and latitude band; (b) mean scalar speed against ERA5 hourly scalar speed, with an explicit variability treatment and tolerance; (c) lowland land wind speeds reduced by $z_0$ to Earth-like $2.5\text{--}5.0\text{ m/s}$; (d) smooth cross-equatorial trade convergence at $\phi=0$ with zero polar/equatorial singularities; (e) summer-onshore / winter-offshore monsoon reversal over synthetic and Earth-mask continents; and (f) Froude-number deflection around high ridges ($Fr < 1$). Preserve the $\pm 25\%$ ocean-band target only for a statistic matched to the same ERA5 statistic and sampling; document and justify any proposed change before using it as a gate.
   - *Outcome:* After the benchmark audit, select and record the pressure/drag formulation and define any scalar-wind or eddy closure needed by evaporation, surface stress, or moisture transport. G2 remains blocked until G1 passes these checks or the owner accepts a revised G1 criterion.

3. **G2 — Isolated 2D spherical LFPM verification & density-4 runtime gate:**
   - Implement a standalone prototype of `lfpm.py` (`scipy.sparse` CSR/CSC + `bicgstab`/`spilu`, plus optional warm-start/Rust benchmark if needed).
   - Verify on analytic and synthetic spheres (densities 1 and 4):
     - Global conservation residual $< 10^{-14}$ and strict nonnegativity $W_v, W_c \ge 0$;
     - 1D/2D synthetic ridge test reproducing windward enhancement, leeward drying, high-plateau aridification, and parabolic wake healing $L_{\text{heal}} = L_y^2 / (\pi^2 L_d)$;
     - Resolution convergence: global rainfall changes $\le 5\%$ and land/ocean rain share changes $\le 3$ percentage points between density 1 and density 4;
     - Cold-land sensitivity: compare elevation-only $\beta(H)$ vs temperature-modulated $\beta(H, T_{\text{sl}})$ on polar continents ($|\phi| \ge 60^\circ$);
     - **Runtime check at density 4 ($360 \times 720$):** measure 4-season total wind + LFPM solve time against G0's $1.5\times$ diagnostic budget. If Python `scipy` exceeds $1.2\times$ (leaving headroom for rest of `compute_climate`), Gate G2 selects the compiled Rust kernel (`_climate_rust`) or coarse-solve refinement path before Phase 2 starts.

4. **G3 — Regional rainfall pattern calibration & fresh held-out G3b evaluation:**
   - Keep all previously exposed RFC 0019 worlds (`seed910211954`, `seed507012855`, `seed762517225`, and `#771` windows A, D, E, cold) strictly in the **tuning** set.
   - Tune the non-literature calibration knobs ($\tau_c, \tau_f, \beta_0, H_0, \beta_{\min}, L_d, D_{\text{bg}}, H_{\text{mix}}, \gamma_{\text{conv}}, \epsilon_{\text{biome}}$) on tuning worlds, then **freeze** the candidate and evaluate on **at least five fresh, unexposed held-out seeds** at climate densities 1 and 4 under the `#1048` G3b regional metrics:
     1. **Rain shadows:** Windward slope wetter than leeward slope on $\ge 75\%$ of eligible mountain transects (rise $> 1000\text{ m}$), with median windward-minus-leeward contrast $> +150\text{ mm/yr}$.
     2. **Equatorial rain belt:** Equatorial-to-subtropical open-ocean rainfall ratio $\ge 1.8$.
     3. **Continental interior aridification:** Mean precipitation $> 1500\text{ km}$ from coast $\le 0.45\times$ near-coast ($< 500\text{ km}$) mean precipitation.
     4. **Cold-land precipitation:** High-latitude landmasses ($|\phi| \ge 60^\circ$) receive $20\text{--}80\text{ mm/yr}$ baseline snowfall.
   - Also report global residence time $\tau_p$, ocean evaporation/precipitation shares, Köppen biome shares, and density-4 climate-step runtime ($< 1.5\times$ G0 baseline).

5. **G4 — Coupled stepped-simulation & save compatibility check:**
   - Run 50 Myr coupled simulations on two fresh seeds at **two step sizes (`0.5 Myr` and `2.0 Myr`)** comparing erosion rates, lake volumes/fill-spill behavior, RFC 0015 glacier accumulation/ablation, RFC 0016 land-water balance, and biome diversity against `origin/main` controls. Verify old `.mbworld` and v5 `.npz` saves load and step cleanly.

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
| PBL depth $\delta_{\text{PBL}}$, thermal-low $\gamma_P$, smoothing $L_P$ | $1000\text{ m}$, $70\text{ Pa/K}$, $1000\text{ km}$ | Design choice / synoptic scale | Sensitivity and candidate selection in revised G1, after matched vector/scalar and hemisphere comparisons; do not tune to a mismatched aggregate |
| Seasonal inertia $\alpha_{\text{land,seas}}, \alpha_{\text{ocean,seas}}$, $\eta_{\text{ITCZ}}$ | $0.70, 0.15, 0.50$ | Design choice | Sensitivity in G1 & G3 monsoon checks |
| Orographic wake $\kappa_{\text{wake}}$ | $0.15$ | Design choice | Sensitivity $[0.05, 0.30]$ in G1 |
| Condensation & fallout times $\tau_c, \tau_f$ | $1500\text{ s}, 1500\text{ s}$ | [[Smith & Barstad, 2004]](#ref-smithbarstad2004); [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022) ($1000\text{--}2000\text{ s}$) | Sweep $[1000, 2500]\text{ s}$ in G2/G3 |
| Base equilibrium $\beta_0$, e-folding $H_0$, floor $\beta_{\min}$ | $30.0$, $2200\text{ m}$, $1.0$ | [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022); [[Makarieva et al., 2009]](#ref-makarieva2009) | Tune on dry-interior & rain-shadow metrics in G3 |
| Transversal dispersion $L_d$, eddy floor $D_{\text{bg}}$ | $15\text{ km}$, $10^5\text{ m}^2/\text{s}$ | [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022) ($5\text{--}25\text{ km}$) | Sensitivity $[5, 25]\text{ km}$ in G2/G3 |
| Mixing depth $H_{\text{mix}}$, advection factor $c_{\text{adv}}$ | $2000\text{ m}$, $1.0$ | RFC 0019 G1 ERA5 depth ($1.69\text{--}2.45\text{ km}$) & IVT check | Sensitivity $H_{\text{mix}} \in [1500, 3000]\text{ m}$, $c_{\text{adv}} \in [0.7, 1.3]$ in G3 |
| Convergence modulation $\gamma_{\text{conv}}$ | $0.5$ | Design choice | Compare $0.0$ vs $[0.3, 1.0]$ on ITCZ ratio in G2/G3 |
| Vegetation recycling $\epsilon_{\text{biome}}$ max | $0.30$ | [[van der Ent et al., 2010]](#ref-vanderent2010); bounded $< 1$ | Sensitivity $[0.0, 0.35]$ in G3/G4 |

---

## Detailed design (provisional touchpoints)

The implementation is structured into **five self-contained, sequential sub-issues/phases** so that after gates G0–G4 pass, an automated coding agent can implement and unit-test each phase cleanly in its own PR. Every existing symbol named below has been verified against `origin/main`; new modules, classes, and functions are marked *(new)*.

### Phase 1: Diagnostic Geostrophic-Ekman Wind Engine (`backend/app/hydroclimate/climate.py`)

**Goal:** Replace `compute_wind` (and remove reliance on `_mountain_deflection`, `_mountain_wake_factor`, `planetary_wind`, `GRADIENT_WIND_M_S_PER_C_PER_KM`, `CORIOLIS_DEFLECTION_GAIN`) with the 4-season Geostrophic-Ekman + Froude-blocking wind engine while preserving `surface_wind`'s `(u, v, elevation_factor)` return contract.

1. **Add constants in `backend/app/hydroclimate/climate.py`:**
   - `OMEGA_RAD_S = 7.2921e-5`, `AIR_DENSITY_KG_M3 = 1.2`, `VON_KARMAN = 0.4`, `SEA_LEVEL_PRESSURE_PA = 101325.0`, `PBL_DEPTH_M = 1000.0`, `MIN_PBL_DRAG_PER_S = 2.0e-5`, `BRUNT_VAISALA_PER_S = 0.01`, `OROGRAPHIC_WAKE_STAGNATION = 0.15`.
   - Roughness lengths: `ROUGHNESS_OCEAN_M = 2.0e-4`, `ROUGHNESS_LAND_FLAT_M = 0.03`, `ROUGHNESS_LAND_RUGGED_M = 0.6` (with helper `compute_surface_roughness_z0` *(new)* interpolating with elevation/slope or lagged forest biome).
   - Seasonal/pressure constants: `SEASONAL_DECLINATION_WEIGHTS` for 4 cardinal points, `ITCZ_SHIFT_GAIN`, `THERMAL_PRESSURE_PA_PER_K`, `THERMAL_PRESSURE_SMOOTH_KM`, `LAND_SEASONAL_INERTIA`, `OCEAN_SEASONAL_INERTIA`, plus pressure-profile parameters selected by revised G1. Any scalar-speed, eddy-stress or eddy-moisture closure is new and remains conditional on G1 evidence.

2. **Implement step-by-step functions in `climate.py`:**
   - `compute_insolation_seasonal(lat_deg: np.ndarray, declination_rad: float, solar_multiplier: float = 1.0) -> np.ndarray` *(new)*: Returns daily-mean TOA insolation `(H,)` in $\text{W/m}^2$ using exact sunset hour angle $h_0 = \arccos(\text{clip}(-\tan\phi\tan\delta, -1, 1))$.
   - `compute_seasonal_surface_temperature(lat_deg, land_annual_c, ocean_annual_c, elevation_m, is_ocean, declination_rad, axial_tilt_deg, solar_multiplier) -> tuple[np.ndarray, np.ndarray]` *(new)*: Computes seasonal `(land_temp_c, ocean_temp_c)` of shape `(H, W)` using the insolation anomaly relative to annual-mean `compute_insolation_w_m2`, applying land vs ocean inertia weights and clamping ocean $\ge -2.0^\circ\text{C}$.
   - `compute_surface_pressure_target(lat_deg, elevation_m, land_temp_c, ocean_temp_c, is_ocean, declination_rad) -> np.ndarray` *(new)*:
     1. Compute zonal belt profile $P_{\text{zonal}}(\phi, \delta)$ in Pa of shape `(H, 1)`.
     2. Compute sea-level-equivalent temperature $T_{\text{sl}} = \text{where}(is\_ocean, ocean\_temp\_c, land\_temp\_c + \Gamma \max(elevation\_m, 0))$.
     3. Smooth $T_{\text{sl}}$ horizontally over synoptic length scale `THERMAL_PRESSURE_SMOOTH_KM` (periodic in longitude, zero-flux at poles, resolution-scaled pass count or spherical Gaussian kernel).
     4. Return $P_s = P_{\text{zonal}} - \gamma_P (T_{\text{sl,smooth}} - \overline{T}_{\text{sl,smooth}}(\phi))$ in Pa, `(H, W)`.
   - `compute_geostrophic_ekman_wind(pressure_pa, lat_deg, z0_m) -> tuple[np.ndarray, np.ndarray]` *(new)*:
     1. Compute metric pressure gradients $\partial P_s / \partial x$ and $\partial P_s / \partial y$ in $\text{Pa/m}$ using periodic longitude differences and clamped/polar-safe latitude differences (at polar rows $0$ and $H-1$, evaluate gradient without dividing by $\cos(\pm 90^\circ) = 0$ by extrapolating or using cross-polar vector differences).
     2. Compute $f = 2\Omega\sin\phi$ and $C_d = (\kappa / \ln(10 / z_0))^2$.
     3. Initialize speed $U = 7.0\text{ m/s}$; iterate 3 times: $r = C_d U / \delta_{\text{PBL}} + r_{\min}$, evaluate $u_s, v_s$ from the closed-form Guldberg-Mohn formula, update $U = \sqrt{u_s^2 + v_s^2}$.
     4. Return `(u_s, v_s)` in m/s, shape `(H, W)`.
   - `apply_orographic_blocking(u_s, v_s, elevation_m, lat_deg) -> tuple[np.ndarray, np.ndarray, np.ndarray]` *(new)*:
     1. Compute regional baseline `elev_base` via fixed physical-km smoothing (`~500 km`) and barrier height $h_m = \max(elevation\_m - elev\_base, 0)$.
     2. Compute smoothed elevation gradient $\nabla z_{\text{smooth}}$ and Froude number $Fr = |\mathbf{u}_s| / (N \max(h_m, 50.0))$, blocked fraction $b = \text{clip}(1 - Fr, 0, 1)$.
     3. Choose contour tangent $\hat{\mathbf{t}}$ pointing toward the lower side of the ridge (or local down-valley tangent), redirect blocked inflow along $\hat{\mathbf{t}}$ with wake factor $\kappa_{\text{wake}}$, blend $(1 - b)\mathbf{u}_s + b\,\mathbf{u}_{\text{blocked}}$.
     4. Return `(u_out, v_out, elevation_factor)` where `elevation_factor` is `(speed_out / max(speed_in, 1e-6))` clipped to `[MIN_ELEVATION_SPEED_FACTOR, 1.0]` for any downstream callers expecting `elevation_factor`.
   - `compute_seasonal_winds(world, lat_deg, elevation_m, is_ocean, land_annual_c, ocean_annual_c) -> tuple[list[np.ndarray], list[np.ndarray], list[np.ndarray], np.ndarray, np.ndarray]` *(new)*:
     - Runs the pipeline across $K=4$ seasons (or $K=1$ if `abs(world.axial_tilt_deg) <= 1e-6`), returning seasonal `(u_list, v_list, ocean_temp_list)` plus annual-mean `(mean_u, mean_v)`.
   - Wire `compute_wind` and `surface_wind` to invoke the new solver when `uses_diagnostic_wind(world)` (and retire the CFD branch in Phase 4).

### Phase 2: Core 2D Spherical LFPM Solver (`backend/app/hydroclimate/lfpm.py` *(new)*)

**Goal:** Implement a self-contained, unit-tested, $O(N)$ sparse finite-volume solver for $(W_v, W_c)$ on the closed sphere.

1. **Public data structures in `backend/app/hydroclimate/lfpm.py` *(new)*:**
   - `@dataclass class LFPMParams`: `tau_c_s: float`, `tau_f_s: float`, `beta_0: float`, `beta_scale_height_m: float`, `beta_min: float`, `dispersion_length_m: float`, `eddy_diffusivity_bg_m2_s: float`, `mixing_depth_m: float`, `bulk_transfer_coeff: float`, `gustiness_m_s: float`, `advection_multiplier: float`, `convection_beta_gain: float`, `rtol: float = 1e-10`, `max_picard_iters: int = 4`.
   - `@dataclass class LFPMInputs`: `lat_deg: np.ndarray` `(H,)`, `wind_u: np.ndarray` `(H, W)`, `wind_v: np.ndarray` `(H, W)`, `elevation_m: np.ndarray` `(H, W)`, `is_ocean: np.ndarray` `(H, W)`, `water_temp_c: np.ndarray` `(H, W)`, `water_area_frac: np.ndarray` `(H, W)`, `surface_pressure_pa: np.ndarray` `(H, W)`, `biome_recycling_eps: np.ndarray` `(H, W)` (strictly in `[0, 0.35]`).
   - `@dataclass class LFPMResult`: `vapor_kg_m2: np.ndarray` `(H, W)`, `cloud_kg_m2: np.ndarray` `(H, W)`, `precip_kg_m2_s: np.ndarray` `(H, W)`, `eff_precip_kg_m2_s: np.ndarray` `(H, W)`, `evap_kg_m2_s: np.ndarray` `(H, W)`, `transp_kg_m2_s: np.ndarray` `(H, W)`, `relative_residual: float`, `iterations: int`.

2. **Exact spherical geometry helpers:**
   - `spherical_cell_areas_m2(height: int, width: int, radius_m: float) -> np.ndarray`: computes `(H,)` row areas $A_i = a^2 \Delta\lambda (\sin\phi_{i,\text{north}} - \sin\phi_{i,\text{south}})$ where $\phi_{\text{edges}} = \text{linspace}(\pi/2, -\pi/2, H+1)$.
   - Face geometry arrays `(H, W)` for east faces (`j -> (j+1)%W`) and south faces (`i -> i+1`, $i \in [0, H-2]$; north/south polar boundaries have face length 0):
     - East face length $L_x = a \Delta\phi$, center-to-center distance $\Delta x_i = a \cos\phi_i \Delta\lambda$, face velocity $u_{e} = \frac{1}{2}(v_{x,i,j} + v_{x,i,j+1})$, face diffusivity $D_e = \frac{1}{2}(D_{i,j} + D_{i,j+1})$.
     - South face length $L_y = a \cos(\phi_{i+1/2}) \Delta\lambda$, center-to-center distance $\Delta y = a \Delta\phi$, face velocity $v_s = \frac{1}{2}(v_{y,i,j} + v_{y,i+1,j})$, face diffusivity $D_s = \frac{1}{2}(D_{i,j} + D_{i+1,j})$.

3. **Sparse matrix assembly (vectorized COO $\to$ CSC, zero Python cell loops):**
   - For cell index $m = i \cdot W + j \in [0, N-1]$, vapor DOF is $2m$ and cloud DOF is $2m+1$.
   - Multiply every row $m$ by $A_m$ (so matrix entries represent physical mass fluxes in $\text{kg/s}$ per $\text{kg/m}^2$, keeping the operator clean and cell-area conservative).
   - For each face connecting $m \to n$ with area-scaled conductance $c_{\text{diff}} = L_{\text{face}} D_{\text{face}} / \Delta_{\text{dist}} \ge 0$ and advective face flux $F = L_{\text{face}} u_{\text{face}}$:
     - Outgoing coefficient from $m$ to $n$: $a_{mn} = \max(F, 0) + c_{\text{diff}} \ge 0$ (adds $+a_{mn}$ to diagonal $(m, m)$, $-a_{mn}$ to off-diagonal $(n, m)$).
     - Incoming coefficient from $n$ to $m$: $a_{nm} = \max(-F, 0) + c_{\text{diff}} \ge 0$ (adds $+a_{nm}$ to diagonal $(n, n)$, $-a_{nm}$ to off-diagonal $(m, n)$).
     - Notice every pair $(m, n)$ cancels identically in $\sum_m \text{row}_m$: **internal transport is algebraically conservative to machine epsilon!**
   - Build the base spatial transport matrix $\mathbf{T}_{\text{adv-diff}}$ of shape $(N, N)$ once per season, then embed into the $2N \times 2N$ block-coupled matrix $\mathbf{M}$ using Kronecker/index offsets (`rows`, `cols`, `vals`) adding reaction terms:
     - Vapor diagonal: $+A_m / \tau_c + A_m k_{\text{evap},m} \cdot \text{active}_m$
     - Vapor-from-cloud off-diagonal $(2m, 2m+1)$: $-A_m (\beta_m / \tau_c + \epsilon_{\text{biome},m} / \tau_f)$
     - Cloud-from-vapor off-diagonal $(2m+1, 2m)$: $-A_m / \tau_c$
     - Cloud diagonal $(2m+1, 2m+1)$: $+A_m (\beta_m / \tau_c + 1 / \tau_f)$
   - RHS vector $\mathbf{S}$: $S_{2m} = A_m k_{\text{evap},m} W_{\text{sat},m} \cdot \text{active}_m$, $S_{2m+1} = 0$.

4. **Solve & Picard active-set loop:**
   - Compute $W_{\text{sat}} = \rho_0 H_{\text{mix}} q_{\text{sat}}(T_{\text{water}}, P_s)$ and $k_{\text{evap}} = f_{\text{water}} C_E \max(|\mathbf{u}_s|, u_{\text{gust}}) / H_{\text{mix}}$.
   - Initialize `active = water_area_frac > 0`.
   - For up to `max_picard_iters` (typically 2–3):
     - Build $\mathbf{M}_{\text{csc}}$ and $\mathbf{S}$, precondition with `scipy.sparse.linalg.spilu(M_csc, drop_tol=1e-4, fill_factor=10)` (falling back to Jacobi/diagonal preconditioner if `spilu` hits a singular pivot on an edge case), and solve with `scipy.sparse.linalg.bicgstab(M_csc, S, M=precond, rtol=params.rtol, x0=prev_x)`.
     - Update `new_active = (water_area_frac > 0) & (W_v < W_sat)`. Break early if `np.array_equal(new_active, active)`!
   - Compute $P = W_c / \tau_f$, $E_{\text{surf}} = k_{\text{evap}} \cdot \text{active} \cdot (W_{\text{sat}} - W_v)$, $E_{\text{transp}} = \epsilon_{\text{biome}} P$, $P_{\text{eff}} = (1 - \epsilon_{\text{biome}}) P$, and verify:
     $$\text{rel\_residual} = \frac{\left|\sum_m A_m E_{\text{surf},m} - \sum_m A_m P_{\text{eff},m}\right|}{\max\left(\sum_m A_m E_{\text{surf},m}, 10^{-30}\right)} < 10^{-10}$$
   - *(Conditional on Gate G2)* If Python `spilu` + `bicgstab` exceeds the $1.5\times$ density-4 runtime budget, add a Rust sparse BiCGSTAB+ILU(0) kernel in `_climate_rust.py` / Rust crate (keeping the exact Python implementation as fallback and unit-test reference).

### Phase 3: Surface Flux Coupling & Climate Pipeline Integration (`climate.py`, `hydrology.py`, `lakes.py`)

**Goal:** Wire seasonal LFPM into `compute_climate` and settle surface water ownership per Gate G0.

1. **In `backend/app/hydroclimate/climate.py`:**
   - Replace `_humidity_zonal_sweep`, `_humidity_meridional_sweep`, `_orographic_retained_fraction`, `compute_moisture_flux_convergence`, and `compute_precipitation` inside `compute_climate` with:
     - Computing `wind_u_list, wind_v_list, ocean_temp_list, mean_u, mean_v` via `compute_seasonal_winds(...)`.
     - Computing ocean currents (`compute_ocean_currents`), swells (`compute_ocean_swells`), and `ocean_temperature_c` (`advect_ocean_temperature`) from annual-mean `(mean_u, mean_v)`.
     - Computing `air_temperature_c` from the annual-mean `land_temperature_c` and `ocean_temperature_c` using `compute_air_temperature` (maritime moderation) or `compute_air_temperature_diagnostic` (calibrated per Gate G3/G4).
     - Computing lagged `biome_recycling_eps` (`(H, W)`) from `world.climate_cache` using `VEGETATION_RECYCLING_BY_BIOME` (0.0 on cold start when `world.climate_cache is None`, bounded in `[0, 0.35]`).
     - Computing `water_area_frac` (`(H, W)`) from `is_ocean`, `lake_depth_m`, `channel_depth_m`, and `is_sea`, zeroing inland water where `seasonal_air_temp_c <= hydrology.FREEZE_POINT_C`.
     - When `not skip_moisture`: running `lfpm.solve_lfpm(...)` per seasonal snapshot and averaging `precip_kg_m2_s` and `vapor_kg_m2` across seasons; converting `precipitation_mm = mean_precip_kg_m2_s * SECONDS_PER_YEAR` and `humidity_g_kg = 1000.0 * mean_vapor_kg_m2 / (AIR_DENSITY_KG_M3 * MIXING_DEPTH_M)`.
   - Remove `MIN_BACKGROUND_HUMIDITY_G_KG`, `MAX_HUMIDITY_G_KG`, `MFC_CONVERGENCE_MAX_G_KG`, `HUMIDITY_NOISE_STD_G_KG`, and `MFC_NOISE_STD_G_KG` from the active moisture pipeline (keep `HUMIDITY_INDEX_G_KG = 12.3` as a documented legacy constant for `persistence._migrate_climate_humidity_units`).

2. **In `hydrology.py` and `lakes.py` (per Gate G0 decision):**
   - Ensure single ownership of lake and river evaporation debits so `erosion.py` / `hydrology.py` / `lakes.py` neither double-evaporate nor invent unbudgeted water, and document the interface in `ClimateFields` and `HydrologyFields`.

### Phase 4: Retire `atmosphere_cfd.py` from Active Runtime & Preserve Save Compatibility

**Goal:** Eliminate the slow 1-day shallow-water CFD substep loop from active world stepping and rendering without breaking old `.mbworld` or v5 `.npz` saves.

1. **`backend/app/world.py`:**
   - Make `_advance_fluid_dynamics(world, node_cloud)` a no-op (or remove its call in `step_world` / `step_world_progress`), and skip `atmosphere_cfd.init_atmosphere_cfd` in `finish_generation` (leaving `World.atmosphere_cfd_state = None`).
   - Keep `World.wind_model`, `World.fluid_density`, and `World.atmosphere_cfd_state` fields on the `World` dataclass (with defaults) so old saves deserialize cleanly.
2. **`backend/app/persistence.py`:**
   - In `_drop_retired_state(world)`, clear `world.atmosphere_cfd_state = None` on load so stale CFD arrays are freed while preserving old save compatibility.
   - Keep `backend/app/hydroclimate/atmosphere_cfd.py` (or a minimal legacy unpickle stub + deprecation note, per owner preference in Phase 4) so `legacy_conversion.py` can still unpickle old saves that contain `AtmosphereCFDState`.
3. **`backend/app/render_image.py`:**
   - Update `_render_climate_view` (around line 1956) so it no longer returns a blank frame when `world.atmosphere_cfd_state is None`! Instead, build/reuse the HEALPix display grid directly from `healpix_grid.build(healpix_grid.nside_for_density(world.fluid_density))` (cached on `world` or module) and always render `temperature` and `wind` from `cfields` (`cfields.air_temperature_c`, `cfields.wind_u`, `cfields.wind_v`).
4. **`backend/app/main.py`, `backend/app/trace.py`, `frontend/src/App.tsx`, `frontend/src/ControlsModal.tsx`, `frontend/src/api.ts`:**
   - Update `trace.step_weights` so `"cfd"` phase weight is removed or 0.
   - Keep API compatibility for `wind_model` / `fluid_density` controls (or retire the `"cfd"` selector in UI Controls with a clean fallback if an old client sends it).
   - Run `cd frontend && npm test && npm run lint && npm run build`.

### Phase 5: Unit Tests, Diagnostics, and Documentation

1. **`backend/unit_tests/test_lfpm.py` *(new)*:**
   - Synthetic flat-ocean island & mountain ridge tests verifying: exact global conservation (`rel_residual < 1e-12`), strict non-negativity ($W_v \ge 0, W_c \ge 0$), zero source $\implies$ zero rain, windward peak shift by $L_s$, deep leeward rain shadow, high-plateau aridification, parabolic wake healing $L_{\text{heal}}$, longitudinal wraparound across the antimeridian, zero polar flux leakage, Picard active-set saturation cutoff ($E=0$ when $W_v \ge W_{\text{sat}}$), and bounded recycling stability ($\epsilon < 1$).
2. **`backend/unit_tests/test_climate.py`:**
   - Update tests for the new `compute_wind` / `compute_insolation_seasonal` / `compute_surface_pressure_target` / `apply_orographic_blocking` / 4-season blend / LFPM `compute_climate` contracts: verify zero equatorial discontinuity, $z_0$ overland slowdown, Froude blocking at high barriers, seasonal monsoon reversal, density-1 vs density-4 area-weighted convergence, and removal of unbudgeted clamps.
3. **`backend/unit_tests/test_persistence.py`:**
   - Add regression test verifying that an old pickled/v5 save containing a non-None `atmosphere_cfd_state` and legacy `climate_cache.humidity` loads cleanly, clears retired CFD state, and runs `compute_climate` + `step_world` without errors.
4. **Diagnostics & Docs:**
   - Extend `bin/debug/measure_climate_fields.py` to report LFPM global ledger residual, residence time $\tau_p$, ocean evaporation/precipitation shares, and G3b regional pattern metrics.
   - Update `docs/simulation-model/climate.md`, `docs/simulation-model/hydrology.md`, and `docs/architecture.md` in the Phase 3–5 implementation PRs using the `documentation` skill.

---

## Assumptions and uncertainty

1. **Steady seasonal snapshot equilibrium:** The model assumes atmospheric wind and column moisture reach steady state within each of four representative astronomical seasons. It omits day-to-day synoptic baroclinic storm tracks, tropical cyclones, and inter-annual variability (ENSO); transient lateral moisture mixing by eddies is parameterized through $D = |\mathbf{v}| L_d + D_{\text{bg}}$.
2. **Single-layer moisture transport velocity:** Moisture is advected by $\mathbf{v} = c_{\text{adv}} \mathbf{u}_s^{(k)}$ derived from the 10 m Geostrophic-Ekman boundary-layer wind rather than a vertically resolved 850–500 hPa wind profile. Vertical wind shear (thermal wind) can decouple upper-level vapor transport from surface friction; $c_{\text{adv}}$ is retained as a sensitivity knob ($0.7\text{--}1.3$) in Gate G3.
3. **Prescribed planetary pressure belts vs radiative-convective GCM:** Sea-level pressure belts $P_{\text{zonal}}(\phi, \delta_k)$ are parameterized from Earth's three-cell structure shifted by solar declination, modulated by simulated land-sea thermal contrast $\Delta P_{\text{thermal}}$. While land-sea thermal lows and monsoons emerge from the world's geography and `axial_tilt_deg`, dramatic planetary regimes (e.g., tidally locked planets or extreme super-rotators) are outside scope.
4. **Thermodynamic equilibrium $\beta(H, T)$:** Modeling condensation equilibrium as $\beta_0 \exp(-H/H_0)$ (plus optional temperature modulation) is an empirical linearization of Clausius-Clapeyron thermodynamics [[Hergarten & Robl, 2022]](#ref-hergartenrobl2022). Its behavior at very cold polar temperatures ($< -20^\circ\text{C}$) requires explicit Gate G2/G3 testing so polar interiors receive realistic $20\text{--}80\text{ mm/yr}$ snowfall without excessive coastal trapping.
5. **Lagged vegetation recycling:** Using one-step-lagged `world.climate_cache` to evaluate $\epsilon_{\text{biome}}$ introduces at most a one-step lag after rapid climate shifts (acceptable over tectonic steps, validated at two step lengths in Gate G4).

6. **Wind-statistic comparability (G1 unresolved):** The baseline compares four seasonal snapshot scalar speeds with an hourly climatological mean scalar speed, and folds an all-ocean model across hemispheres while comparing it separately to Earth ocean means. This demonstrates a benchmark mismatch but does not show how much error comes from temporal sampling, geography, the pressure profile, or missing transient dynamics. Seasonal vector fields are appropriate evidence for mean-flow validation, but do not alone determine moisture transport when wind and humidity covary. Any effective scalar-speed or eddy-flux closure is a new hypothesis and must be compared with the corresponding ERA5 statistic before it is used in the LFPM or surface-flux design.

## Acceptance criteria

- [x] **G0 passed:** Surface evaporation/transpiration ownership audited across `climate.py`, `hydrology.py`, `lakes.py`, and RFC 0016 with the single-owner Phase 3 seam recorded; `origin/main` static diagnostic and saved-CFD climate times recorded at densities 1 and 4. Existing humidity proxies remain unbalanced until Phase 3 integration.
- [ ] **G1 passed:** (1) the model's seasonal mean vector components/magnitudes and scalar-speed statistic are compared with matching ERA5 quantities at documented temporal resolution, ocean mask, regridding, area weights and separate hemispheric bands; (2) the Earth-geography comparison meets the $\pm 25\%$ ocean-band target for each matched statistic, or an owner-approved replacement criterion; (3) any effective scalar-speed or eddy closure is validated against hourly scalar speed and, where relevant, wind-moisture or momentum covariance; and (4) lowland land speeds are $2.5\text{--}5.0\text{ m/s}$, equatorial convergence is smooth, monsoon winds reverse seasonally, and ridge flow is partitioned by Froude number. The all-ocean symmetric case is reported separately and is not required to match both Earth hemispheres.
- [ ] **G2 passed:** Standalone 2D spherical LFPM prototype demonstrates global conservation residual $< 10^{-14}$, strict nonnegativity ($W_v, W_c \ge 0$), analytic twin-scale ridge rain shadows and wake healing, density-1 vs density-4 global rainfall convergence within $5\%$ (and land/ocean share within 3 percentage points), and density-4 (`360×720`) 4-season solve + wind runtime within the $1.5\times$ G0 diagnostic budget (selecting Python `scipy` or compiled Rust kernel).
- [ ] **G3 passed (on $\ge 5$ fresh unexposed held-out worlds at densities 1 and 4):**
  - [ ] Windward slope wetter than leeward slope in $\ge 75\%$ of eligible mountain transects (rise $> 1000\text{ m}$), with median windward-minus-leeward contrast $> +150\text{ mm/yr}$.
  - [ ] Equatorial-to-subtropical open-ocean rainfall ratio $\ge 1.8$.
  - [ ] Deep continental interior ($> 1500\text{ km}$ from coast) mean precipitation $\le 0.45\times$ near-coast ($< 500\text{ km}$) mean precipitation.
  - [ ] High-latitude landmasses ($|\phi| \ge 60^\circ$) receive $20\text{--}80\text{ mm/yr}$ baseline snowfall.
  - [ ] Global water ledger closes to $< 10^{-12}$ relative residual; climate step runtime remains strictly $< 1.5\times$ G0 diagnostic baseline at density 4.
- [ ] **G4 passed:** Coupled 50 Myr replays on two fresh seeds at both `0.5 Myr` and `2.0 Myr` step sizes confirm timestep consistency and plausible erosion, lake levels, RFC 0015 glacier accumulation, RFC 0016 land-water balance, and Köppen biome diversity; old `.mbworld` and v5 `.npz` saves load and step cleanly.
- [ ] All pre-push checks (`./bin/affected_test.sh --base origin/main`, `ruff check`, `./bin/quality_check.sh`, frontend lint/build/tests) and documentation updates (`docs/simulation-model/climate.md`, `docs/simulation-model/hydrology.md`, `docs/architecture.md`) pass across implementation PRs.

## Falsification criteria

- **Wind circulation falsified (G1):** After matching temporal statistics, geography, masks and hemispheres, if the zonal-belt plus thermal-anomaly formulation still misses the approved ocean vector and scalar-wind criteria, or cannot reproduce land slowing and monsoon reversal without unstable regional overrides, reject that pressure parameterization. Compare the smooth temperature-gradient and two-layer baroclinic alternatives, including their pressure, scalar-speed and eddy-flux implications, before G2; a metric mismatch by itself neither falsifies the wind formulation nor passes G1.
- **LFPM rain-shadow / interior premise falsified (G2/G3):** If the 2D spherical LFPM—under literature-bounded $(\tau_c, \tau_f, L_d)$ and calibrated $(\beta_0, H_0, H_{\text{mix}})$—cannot simultaneously achieve $\ge 75\%$ windward-wetter transects ($> +150\text{ mm/yr}$ contrast), interior aridification ($\le 0.45\times$ coast), and cold-land snowfall ($20\text{--}80\text{ mm/yr}$), the hypothesis that a single-layer steady 2D LFPM suffices is falsified; revise to vertically stratified moisture or withdraw.
- **Mass-conservation or positivity falsified (G2):** If the spherical finite-volume discretization cannot maintain $W_v, W_c \ge 0$ and close $\sum A_i E_{\text{surf},i} = \sum A_i P_{\text{eff},i}$ to $< 10^{-10}$ across arbitrary synthetic worlds (including calm cells and polar caps), halt implementation and revise the numerical stencil before touching production code.
- **Performance budget falsified (G2/G3):** If even a compiled Rust sparse BiCGSTAB+ILU(0) solver or 2-level coarse warm-start exceeds $1.5\times$ baseline climate runtime at density 4 across 4 seasonal solves, fall back to solving LFPM at density 2 with conservative area-preserving downscaling (or 2-season solstice blend) only with explicit owner approval, or reject Option A.
- **Downstream coupling falsified (G4):** If physically calibrated LFPM precipitation causes catastrophic desert runaway, glacier starvation, or unphysical lake desiccation across both `0.5 Myr` and `2.0 Myr` step lengths despite closed ledgers, halt implementation and reconcile surface hydrology / land-water coupling before merging.

## Revision note

### 2026-11-29 — G1 benchmark mismatch ([revision PR #1077](https://github.com/adubey/mantle-bloom/pull/1077))

The earlier G1 criterion compared the four-season solver's mean scalar snapshot speed against ERA5's hourly climatological mean scalar speed, required an all-ocean model band to match both Earth hemispheres, and used one ocean-speed criterion despite the different uses of wind in the RFC. The baseline passed 2/9 bands; the other synthetic wind checks passed ([G1 report](https://github.com/adubey/mantle-bloom/blob/codex/issue-1074-seasonal-wind-validation/analysis/issue1074/README.md), [#1074](https://github.com/adubey/mantle-bloom/issues/1074), [#1075](https://github.com/adubey/mantle-bloom/pull/1075)). The discussion in [#1076](https://github.com/adubey/mantle-bloom/issues/1076) identified temporal-statistic and sampling concerns and proposed vector, scalar and geography checks. Review of the diagnostic code confirms that it averages four seasonal scalar speeds, rather than comparing a seasonal mean-vector magnitude with hourly scalar speed; the specific magnitude and directional-persistence estimates in the discussion are not reproduced by the checked-in baseline report and remain unverified.

**Criterion change:** Old: all-ocean, four-season mean scalar band speeds within $\pm 25\%$ of both available ERA5 hemisphere scalar means. New: compare seasonal vector components/magnitudes and mean scalar speeds to matching ERA5 quantities with documented temporal sampling and Earth ocean masks, separate hemispheres, and retain the $\pm 25\%$ threshold only for statistics matched in definition and sampling. Validate any scalar-variability or eddy closure against the ERA5 statistic it represents. Report the symmetric all-ocean diagnostic separately. This change follows from the baseline's non-matching temporal sampling and model/reference geography; the gate must first determine whether those differences explain the mismatch before rejecting its pressure formulation.

See the [impact table in PR #1077](https://github.com/adubey/mantle-bloom/pull/1077#impact) for effects on G1, #1074/#1075 and blocked G2–G4 work. The RFC remains Accepted; this revision changes only G1's diagnostic and criterion. G3 held-out worlds remain fresh and unexposed; the winds-only G1 diagnostic uses no world seeds.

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
