# Plate turnover and exposed land over 20 Myr at 10 kyr

## Pre-registration

Start both arms from the same density-4 seed 982386171 at 85.06 Myr,
SHA-256 `2826283850b1be9288c13eb7aaba49ab22454fd75c71e12410c1f24ed4114409`.
Run 2,000 full 10,000-year steps per arm to 105.06 Myr. A uses the detached
baseline with model 804939c8 (0ac57316 adds diagnostics only), B uses
the generation change at fe44d63d. As the PR preserves previous save
settings, explicitly apply [control and candidate](../candidates.json).
Keep the same shoreline controls at 1, ocean and glacier erosion at 2,
climate, glaciers, Stage 3 slab forces and rift lines. No tuning during
the comparison. The question is whether the rift settings help under
full settling. The effect of changing settling itself is outside this pair.

* Plate balance. Start at 12. Count rift splits and fragment births versus
  mergers, subduction and negligible-territory losses. Reconcile net change
  with plate IDs every step. Check the large population (≥0.25 sr) and top
  seven share as diagnostics. Expect B to produce roughly 1–3 additional
  splits. The last 34.95 Myr had two upward and two downward steps, so
  noise of one or two events is plausible. Call balance provisional only
  with at least two births, two losses, a rift split, net change within
  one plate and counts in 10–40 throughout. Too few events cannot confirm
  balance. Flag drift of two or more plates or excursions outside the band.
  Report absolute net drift and total turnover for both arms. One seed
  does not establish a population effect.
* Land stability. Compare the first and final 1 Myr means of grid land
  fraction and independent overlap-corrected area as a percentage of the
  planet. Also compare to the pre-fork 1 Myr mean, report fitted slopes,
  largest jumps and 1 Myr excursions. Expect less than 1 percentage point
  (pp) net change but possible growth with restored settling. Require both
  first-to-last changes within 1 pp and every 1 Myr mean within 2 pp of
  its first block. Single-step p95 absolute grid jump was 0.216 pp over
  the last 10 Myr. Treat between-arm differences smaller than 0.22 pp as
  unresolved. Use the previous 12-step matched runs as exact repeat checks.
* Require relative continental residual ≤1e-10, slab and rift residuals
  ≤1e-9, zero new discard, finite area and current climate rows. Keep
  individual event records. Reconcile splits against the rift recorder.
  This is a single-world assessment under principles 3, 6, 9 and 10,
  separate from the RFC 0018 development and held-out gates.
