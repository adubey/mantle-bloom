# QTCM2-inspired seasonal two-region diagnostic

Use the Earth ETOPO2022 save, seed 1, age 0, climate density 4, and the same production
comparison and #1192 Köppen method as in the [previous two-layer test](two-layer-plan.md).
The question is whether distinct boundary-layer and free-troposphere moisture
reservoirs, with shallow exchange, improve the annual rainfall partition. Preserve
the steady seasonal approximation (Principle 3), positivity, and water mass closure
(Principle 6).

**Region and wind treatment.** Borrow the 100 hPa boundary-layer thickness and 150 hPa
tropopause from [Lintner et al. (2012), Table 1](https://doi.org/10.1029/2012MS000174).
Start the lower region at terrain-following monthly ERA5 surface pressure and the
upper region immediately above it. Use pressure-integrated December and June ERA5
winds in each region, without below-ground winds. Project out residual total-column
air divergence on HEALPix, allocating the correction to the regions by their share
of the local air mass at each face. Diagnose the interface air flux from the resulting
lower region convergence. Use layer air masses to turn flux into upwind water
transfers. Translate the production horizontal diffusion to mixing-ratio diffusion.
The upper reservoir spans the free troposphere, whose physical air mass is no longer
limited to half the original 2 km effective column.

**Exchange.** Keep the production LFPM rainout law in both regions. Approximate the
free-tropospheric vapor concentration at the interface as 0.5634/0.1789 times its
mass-mean vapor concentration, from QTCM2's moisture basis. Use that concentration
for downward advection and for conservative shallow mixing of vapor
$F_q=m_b(q_b-q_{f,edge})/(10^5\,\mathrm{s})$. This is a linear sensitivity using the
paper's reference order of magnitude. QTCM2 gates shallow and deep convection on
thermodynamic conditions and uses height-varying profiles, so this is not a
reproduction of its convection or rainfall scheme. Use the layer mean winds for
horizontal water advection. The cloud is advected at the layer mean concentration
and does not undergo the added vapor mixing. Evaporation enters only the boundary
layer, with the captured production coefficient converted from stock to concentration
using the boundary layer air mass. Temperature, SST and LFPM settings stay at the
captured production values. No coefficients were fitted to the Earth scores.

**Run order.** Production on the same save, two regions with no exchange, resolved
advection only, resolved advection plus shallow mixing, and the latter two with fixed
production evaporation. The primary contrast is shallow mixing on versus off with
interactive evaporation. The fixed pair isolates water redistribution from evaporation
feedback. The no-exchange arm is a moisture knockout that empties the upper layer.
Comparisons to the previous closed-lid test include changes in region pressure
extent, winds, and concentration scaling, so those changes are not independently
attributable.

Expect shallow mixing to increase the upper rain share and inland transport.
Partial success requires at least 10% more deep inland rain than the same-geometry
resolved-only control, plus either a closer ocean mean or a closer land mean, with
global rain increasing at most 1%. Compare also to production and observed rainfall
(global, ocean, land 953/1,037/763 mm/year) and report all Köppen metrics for the same
fixed model temperature and Beck points. Review maps, and report the offset from
direct ERA5 vertical air flux over nonpolar oceans as an informational diagnostic.
Require nonnegative finite states, normalized air balance error <1e-8, atmospheric
water ledger <1e-8, independent local water residual <1e-6, and conservative remap
<1e-12. Preserve all arms and nulls.
