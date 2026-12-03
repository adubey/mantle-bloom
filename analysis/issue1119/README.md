# Ocean wind terrain (#1119)

Principle 8 requires atmospheric flow to react to the air-facing surface. With a
fixed ocean mask, land terrain and sea level, changing seafloor depths must
leave the annual and seasonal winds identical.

## Comparison plan

Use a single start save generated on detached `origin/main` for registered
tuning seed 910211954, with node density 1, climate density 4, fluid density
0.5 and otherwise default generation. Compare fresh production climate solves
at 0 Myr from identical bytes, with zero lagged recycling. Both arms use the
same Python and pinned dependencies, native kernels, climate density and thread
settings. The arm changes only the wind treatment of ocean elevations. Allow
currents and SST to respond to the new winds. No tectonic steps are involved.

Primary measures are area-weighted annual rain over all land, over land within
500 km of the coast and over ocean, and net atmospheric water import onto land.
Expect a coastal increase of order 0–30 mm/year, a smaller change averaged
across all land and an uncertain ocean sign. A rise of at least 50 mm/year
over all land would warrant testing whether this closes a substantial part of
the G4 land deficit. Smaller changes are screening evidence for this snapshot.
Expect local coastal wind-vector changes of a few m/s and an ocean mean speed
change below 1%. For deterministic reruns the rainfall allowance is
0.01 mm/year. The atmospheric ledger must close below 1e-10 and the interface
and parent transfers below 1e-12. The wind-invariance unit regression is the fix
criterion. A single snapshot cannot establish the effect across world ages
or continent layouts.
