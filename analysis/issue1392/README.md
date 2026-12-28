# Land colour transitions in the tessellated maps

The original rain grid was visible on the central continent. Over land with little relief,
the conservative transfer gives neighbouring children of one moisture cell similar rain.
The northern stripe had another cause. Near 37.53° N, the estimated summer share of rain
crosses 30% and the hard aridity threshold changes by 140 mm/year. A winner guaranteed
at least half of the colour can create a line even if the rainfall varies smoothly.

The fix reconstructs land rain for display and uses the existing continuous Köppen weights
for colour. It leaves water accounting, the discrete classes and their elevation ranks alone.

## Comparison

Seed 909926872 at 1.70 Myr, climate density 4, ocean nside 16, moisture nside 32.
Save SHA-256 `e293da449f36bf1801292be7c19a23f109375c9c63722e788b85850b896d7707`.
The detached baseline was `2f6e6174`. Its backend is identical to the branch base
`e11cd315`. Read the saved climate without stepping. In the initial investigation, fresh
solves on that terrain at ocean nside 16 and 32 gave rainfall jump ratios of 4.435 and
4.434, respectively. All measurements below use the saved snapshot.

| Mean difference between neighbours | Before | After |
|---|---:|---:|
| Annual rain across moisture edges, mm/year | 63.35 | 18.32 |
| Annual rain within moisture cells, mm/year | 14.29 | 16.95 |
| Rain ratio, across / within | 4.435 | 1.081 |
| Unrounded RGB ratio, target below 1.1 | 1.420 | 1.011 |
| Northern stripe, unrounded RGB distance, target below 5 | 42.85 | 1.38 |
| Encoded RGB ratio | 1.411 | 1.010 |
| Northern stripe, encoded RGB distance | 42.84 | 1.50 |
| Rank-shaded RGB ratio | 1.222 | 1.040 |
| Northern stripe, rank-shaded RGB distance | 33.74 | 13.23 |

To reproduce, load the save with `persistence.load_world_bytes`. Compare the original
`precipitation_mm` with `globe_mesh._display_rain` on the 360 × 720 climate grid. Use
`render_image._classify_biome_grid` and `_biome_blend_rgb` on the 801 × 1601 grid for
the original colour, then `globe_mesh._colour_land` for the new colour. For the rank
diagnostic, multiply by `biomes.biome_relative_shade_factor` of the original IDs and
surface elevations and clamp to 255. This estimates contrast before mesh interpolation,
hillshade and relief blending. Sample the encoded texture separately from `biome_land_rgb`.

For each grid, erode its land mask three times with SciPy's default binary erosion.
Use all horizontal and vertical adjacent pairs inside that mask (495,987 on the colour
grid). Split pairs by whether the centres have different `healpix_grid.build(32).ang2pix`
indices. Divide the mean absolute rain difference or Euclidean RGB distance across
boundaries by the corresponding mean within cells. For the stripe, compare the row
nearest 37.53° N with the next south, using the 147 land pairs from 2° to 35° E without
erosion. The colours are in 8-bit channel units.

Decode the two `globe_mesh.encode` payloads for each view. Only `biome_land_rgb`
changed. Headless Chrome rendered them with `createGlFrameRenderer`, Eckert IV, identity
rotation, 2100 × 1092, no line data. Both views lose the sharp diamonds. The combined
view retains some contrast from the discrete rank shading. Elevation-only attributes
matched, as did the 1200 × 624 Eckert IV 2D Biome and Combined PNGs.

## Cost and limitations

In separate processes, vary the output density on the same loaded climate. Time
`globe_mesh._biome_grids` once to warm caches, then take the median of three calls.
Peak RSS includes loading the world. No other heavy runs were reported.

| Output density | Before, ms | After, ms | Peak RSS before / after, MiB |
|---|---:|---:|---:|
| 1 | 26 | 45 | 484 / 488 |
| 4 | 399 | 511 | 895 / 933 |
| 8 | 1,585 | 2,024 | 2,374 / 2,240 |

At density 4, the added 112 ms and 38 MiB are within the 300 ms and 200 MiB budgets.
Treat one-world peak memory differences as estimates. The extra work applies when
building a mesh payload, including recording frames. Rotation reuses the textures.

The blend can soften real local rain contrasts. The soft classifier assigns any weight
left over after all of its tests to Subpolar Oceanic (Cfc), so even a warm dry
transition can include a small cool tint. These weights control colour only.
The rainfall kernel wraps in longitude, with a capped width near the poles. Distance
from the coast uses the classifier's existing nonperiodic approximation. Where no
climate cell resolves any land, the original colours are retained.
