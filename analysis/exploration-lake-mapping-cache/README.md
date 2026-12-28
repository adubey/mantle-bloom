# Reusing lake catchment mappings

## Comparison plan, recorded before the runs

Starting at `e11cd315`, compare a detached main worktree with only the mapping optimization in another worktree. Design principle 2 favors sharing unchanged work. Principles 3 and 6 require keeping the same substeps, transitions, transfers and ledgers. No changes to climate, hydrology, controls or rendering are intended.

Use the same two inputs and cadence as the detailed profiling runs on `4061aae3`, reloading each input for each arm.

| Save | Seed | SHA-256 | 10,000-year steps |
| --- | ---: | --- | ---: |
| made-up-seed2095303944-d4-settled.bloom | 2095303944 | `53869a4234a09268a3b663dd8de05e624671b6b1f818da82475376636fdd39ae` | 4 |
| earth-etopo2022-settled.bloom | 1 | `52e4c0c473c6d2a6aaa421fa87677c2e476fb628d17ac68fb1e99ad74cb6377a` | 2 |

Run local tessellated Elevation & Biome recordings using Eckert IV, rivers, 2200 × 1222, one step per frame after the initial frame. Use diagnostic wind, the save's zero groundwater bypass, resolve mode, 50-year lake slices and 250-year glacier slices. Use the same release Rust build settings, Python hash seed 0, and browser bundle. No cProfile or per-body observer. Run serially on an otherwise idle machine, alternating control then cache and cache then control for each input.

Primary metric is the sum of the cancellable step wall times, including the first step and staging, excluding rendering and verification. Expect roughly 15–22% less time on generated and 8–12% less on Earth. Estimate 3–5% timing variability. Target a reduction over 5% on each world, beyond the larger observed relative range within an arm. If near noise, add a pair on the affected world. Record both runs and ranges. Secondary metrics include elapsed recording time, lake time, mapping rebuild counts and peak backend RSS.

Require identical exact-save state at **every** step with zero tolerance, excluding ZIP envelope timestamps and the collision prepass wall timer. Check the manifest and all array payloads including packed fields. Also compare decoded animation frames. Any simulation discrepancy fails acceptance regardless of timing. A differing recorded frame requires diagnosis.
