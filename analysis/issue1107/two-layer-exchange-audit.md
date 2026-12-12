# Audit of the Earth two-layer exchange

The exchange conserved air and water, but its diagnosed vertical motion was weak. In the
two solstice months, the model captured the broad ascent and subsidence pattern over
nonpolar oceans, while the RMS air mass flux was 51–54% of the comparable ERA5 diagnostic.
Both active layers also inherited the same production rainout coefficients, with no vertical
turbulence, buoyant plume transport, or thermodynamic coupling.

## What the run actually tested

The lower and upper layers represented equal 1,200 kg/m² masses spanning about 235 hPa
from the surface. At a surface pressure of 1,000 hPa, the interface is near 882 hPa
and the closed top near 765 hPa. Both bands sit in the lower atmosphere. We sampled
the prescribed ERA5 horizontal winds at the center of each band.

With signed horizontal divergences $D_L$ and $D_U$ in the lower and upper bands, the graph
projection subtracts half the total divergence from each band. The resulting upward
rate is exactly $(D_U-D_L)/2$. This is a steady continuity closure for the two
layers with no flow across their top. In the full atmosphere, part of the return flow
can be above that lid. Thus even when the uncorrected lower winds converge, the
projected column can diagnose sinking if the sampled upper winds converge more
strongly. The audit reconstructed the archived exchange from this identity and the
original winds to within $10^{-13}$ s⁻¹.

The graph uses the donor's concentration for water carried by the signed air flow.
That is a conservative nearest-neighbor transport rule. Its sign and mass bookkeeping
are consistent with this diagnostic. The stronger question is whether the projected
air flow represents the real exchange at the pressure interface. The initial run's
two-layer exchange knockout and active arms used the same horizontal rates, evaporation
treatment and rainout law.

## Comparison with other models

| Model | What moves water vertically |
|---|---|
| Mantle-Bloom diagnostic | Net motion inferred from the projected winds moves vapor and cloud water along one shared interface. No extra turbulent or convective flux. |
| [PlaSim / ExoPlaSim](https://arxiv.org/html/2107.07685v2#S1) | Diagnoses vertical motion from mass continuity throughout a time-dependent pressure column, then adds vertical diffusion, shallow convection, deep convection of Kuo type, and dry convective adjustment. |
| [ECMWF IFS](https://www.ecmwf.int/sites/default/files/elibrary/112024/81626-ifs-documentation-cy49r1-part-iv-physical-processes.pdf) | Uses turbulent diffusion that depends on atmospheric stability and adds a plume mass flux in the unstable boundary layer. Moist convection also exchanges mass, heat and water with the environment as plumes draw in and release air. |
| [CESM CAM6](https://acomstaff.acom.ucar.edu/tilmes/CAM_docs/doc/build/html/cam6_scientific_guide/chapter4.html) | Treats boundary-layer turbulence and shallow clouds with CLUBB and deep convection with a separate scheme whose updrafts and downdrafts have their own moisture and heat budgets. |
| [QTCM2](https://doi.org/10.1029/2012MS000174) | A reduced model with a distinct boundary layer and a free troposphere represented by prescribed vertical profiles. The model includes coupled temperature, moisture and convection. The paper reports persistent precipitation biases, despite its ability to represent useful circulation structure. |

PlaSim's [dynamics code](https://github.com/alphaparrot/ExoPlaSim/blob/master/exoplasim/plasim/src/plasim.f90#L2471-L2516)
includes the surface-pressure gradient in its vertically integrated continuity balance.
The [Simmons and Burridge method](https://journals.ametsoc.org/view/journals/mwre/109/4/1520-0493_1981_109_0758_aeaamc_2_0_co_2.xml)
provides a discretization for this type of terrain-following pressure coordinate. These
are precedents for using continuity. They do not justify treating two sampled bands
as a closed atmosphere.

Plumes can carry water upward even when column-mean air motion is near zero. For example,
an equal mass of moist rising air and dry sinking air yields zero net air flux and
nonzero upward moisture flux. The current operator has zero exchange when mean air
flow is zero. Likewise, **average of flux** and **flux from averaged fields** differ.
[Seager and Henderson (2013)](https://journals.ametsoc.org/abstract/journals/clim/26/20/jcli-d-13-00018.1.xml)
document sensitivity to divergence, time sampling, and vertical resolution in
reanalysis moisture budgets. They recommend averaging high-cadence wind–humidity
products. Their numerical study concerns the moisture budget, particularly horizontal
transport, so it does not quantify the missing vertical flux in this experiment.

## Saved Earth audit

I sampled ERA5 pressure velocity from the same WeatherBench2 1990–2019 climatology at
$p_s$ minus 118 hPa, mapped it to the moisture grid, and converted it to air mass
flux. The interface moves with surface pressure, so the comparison includes an estimate
of horizontal advection of the monthly surface-pressure field. It does not include
the monthly endpoint pressure tendency, transient covariance, or the effects of
interpolating on instantaneous surface pressure. The comparison uses ocean cells
within 60° of the equator to avoid below-ground and polar sampling complications.
ERA5 pressure velocity is a reanalysis diagnosis, not a direct observation of the
transport and not independent of the ERA5 wind dataset.

| Quantity | December | June |
|---|---:|---:|
| Model air flux RMS over ocean within 60°, kg/m²/s | 0.00140 | 0.00121 |
| ERA5 across moving interface, approximate RMS, kg/m²/s | 0.00259 | 0.00239 |
| Model / ERA5 RMS | 54% | 51% |
| Spatial correlation | 0.81 | 0.75 |
| Ascent versus descent agreement | 86.7% | 82.4% |
| Agreement of projected lift with raw lower convergence, by sign, global | 84.2% | 81.4% |
| Gross upward model water flux as global mean, mm/year equivalent | 78.2 | 62.9 |
| Gross downward model water flux as global mean, mm/year equivalent | 1.86 | 1.72 |
| Ocean share of gross upward model water flux | 86.6% | 85.2% |
| Upper-layer share of model rain | 4.31% | 3.57% |

Water exchange uses the saved interactive fields and includes vapor and cloud water.
Lift was predominantly over the ocean. With the same local rainout law at both
heights, lifting moved some rain production aloft and did little for deep inland
delivery. The fixed-source pair's net land import actually fell. The audit does not
attribute the weak amplitude uniquely to the pressure lid, wind sampling, or coarse
seasonal forcing. It shows that the previous negative rainfall result cannot diagnose
whether the number of layers is insufficient.

## What to isolate next

First, evaluate the mean exchange against ERA5 on the full pressure column, including
the same near-surface interface. Use pressure-integrated wind per layer and allow the
balance to return through the atmosphere above the original lid. Check magnitude and
sign over lowland coast and interior as well as ocean before opening a rainfall result.
A new imposed air flux needs compatible horizontal convergence or an explicit air
mass tendency.

Then, as a separate test, add one conservative turbulent exchange proportional to the
difference in water concentration. Use a stability dependence to limit mixing across a
stable interface. This fits two moisture layers and can leave resolved winds and air
continuity unchanged. Deep convection would be a separate process with buoyancy,
moisture, heat and a way for the upper atmosphere to receive plume outflow. Evaluate
each change against matched controls before varying the layer count.

The [compact audit](two-layer-exchange-audit.json) records hashes and exact values.
Reproduce with `bin/debug/issue1107_exchange_audit.py`. To prepare its `--omega` input,
use `month_mean("vertical_velocity", month)[3:]` from
`bin/debug/issue1107_prepare_layer_winds.py` in a NumPy and numcodecs environment,
stack December and June as `omega_pa_s`, and save it as an NPZ.
