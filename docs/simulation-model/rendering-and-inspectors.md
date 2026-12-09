# Rendering and inspectors

[Back to the Simulation Model index](../simulation-model.md).

*Detailed reference for [Plates](../simulation-model/plates.md) and
[Other topics](../simulation-model/other.md). Start there for the guided tour; this page
keeps the full rules and code locations.*

This part explains how simulation data becomes maps and interactive inspection views. The
map renderer samples the planet into pixels for display; it does not alter the stored terrain.
An **inspector** is a view that lets you select a feature, such as a plate or river, and read
its stored shape and measurements.

![A conceptual globe and flat map with callouts for the globe view, latitude and longitude grid, map projection, and flat map view.](../img/issue-514/globe-to-map-annotated.svg)

*The globe-to-map illustration introduces projection: representing the same curved surface
on a flat screen changes its shape. The arrows label the views and coordinate grid; this is a
cartography illustration, not an app screenshot.*

A map projection turns curved planet coordinates into flat screen coordinates. Every flat
map distorts at least one property, so the available projections are chosen for readability
and area comparisons. The interactive globe shows only the hemisphere facing the viewer.

The code uses **latitude** (north or south of the equator) and **longitude** (east or west
around the planet), measured in radians internally. A **raster** is a picture made of pixels;
a **vector overlay** is a line, point, or shape drawn from coordinates on top of that picture.
Some views are server-rendered rasters, while inspectors draw selectable vector features in
the browser.

## Projections (`projections.py`)

The renderer must flatten a curved planet onto a screen. A **projection** is the mathematical
rule that maps each point on the sphere to a point on a flat picture. Different rules preserve
different properties, so the app offers equal-area world maps and a globe-like view.

[Behrmann](https://en.wikipedia.org/wiki/Cylindrical_equal-area_projection) (cylindrical
equal-area, standard parallel 30 degrees) and [Eckert
IV](https://en.wikipedia.org/wiki/Eckert_IV_projection) (pseudocylindrical equal-area,
[Snyder 1987](https://pubs.usgs.gov/pp/1395/report.pdf)) both have short closed-form/
Newton-iterated formulas, implemented directly in vectorized numpy rather than pulling in
`pyproj` -- and registered in `projections.PROJECTIONS` so adding a third projection later
is a one-function, one-dict-entry change. Both take/return radians and operate on a
unit-radius sphere; the frontend picks a single uniform pixel scale from the returned data's
bounding box (not independent x/y scales) so the equal-area property actually reads as
equal-area on screen.

The third choice, `"globe"` (`projections.orthographic`, #497), is the orthographic view of
the hemisphere facing the viewer, centred on the view centre (display lat 0, lon 0). It is
not one-to-one: far-side points (`projections.is_far_side`) land inside the same unit disc as
near ones. `render_image.render_png` therefore never hands `"globe"` to the per-view
renderers. `_render_globe` renders the view in Behrmann at the same view rotation, then
resamples it onto the disc with nearest-neighbour sampling. Behrmann's y is sin(lat), the
same as the orthographic y, so only x is resampled. The Behrmann map is sized so its pixels
per radian of longitude match the globe's at the disc centre (`_globe_source_size`), and its
line widths and markers are scaled back down through `_STROKE_SCALE` so they come out at a
flat map's weight. The resampler assumes the source map is fitted to the full sphere's
extent; every grid-based view fits to `_sphere_extent`, the same 1-degree lattice
`rotation.ts`'s `computeExtent` samples, so click probing lines up on flat maps and globe
alike. Nearest-neighbour sampling
keeps the Combined and Biome views' alpha-encoded biome ids intact, and the Record path
(`stream_animation_mp4`) gets the globe through the same `render_png` call. Client-drawn
overlays use the matching `orthographic`/`isFarSide` in `rotation.ts`: `ScreenProjector`
returns non-finite pixels for far-side points, so canvas drawing skips them.

## Render image (`render_image.py`)

The render route turns the current world into a picture. It samples the stored terrain,
projects the samples to screen coordinates, and paints the selected map layer as a PNG. This
display step does not change the simulation.

`GET /worlds/{world_id}/render` returns a PNG, base64-encoded, rendered entirely server-side --
`render_image.py` computes the same projected coordinates and drawing rules
`MapCanvas.tsx` used to compute client-side from raw JSON, but paints them into a Pillow
image instead of shipping the coordinates over the wire for the browser to draw. The
client's job shrank to "decode this PNG and draw it on a canvas" (see `MapCanvas.tsx`);
every drawing decision -- fill colors, grid-cell sizing, boundary/pole/rotation-arc
overlays, per-node dots -- lives in one place now.

**Why a grid, still.** The plate terrain is genuinely Lagrangian: nodes are spaced at
`TARGET_LINE_SPACING_KM` *within each plate's own local frame*, not on any
shared, screen-aligned grid. Drawing that raw point cloud directly -- one dot per node --
leaves visible gaps once projected: projected spacing isn't uniform (Behrmann, for
instance, stretches longitude spacing by roughly 50x at high latitudes relative to the
equator, since `x = lon * cos(30deg)` doesn't compensate for the shrinking circumference
the way the latitude term does), so a dot sized to look right at the equator leaves gaps
near the poles, and no single fixed dot size closes the gap everywhere without grossly
overlapping elsewhere. `_render_grid_arrays` fixes this the way the user originally asked:
sweep a uniform lat/lon grid over the whole sphere
(`elevation_lines.iter_local_lattice(identity_frame, spacing_rad=GRID_SPACING_RAD)` -- reusing
`iter_local_lattice` with the identity frame as a plain global lat/lon sweep, rather than any
one plate's own local frame), assign every cell its nearest
elevation node via one `cKDTree` query against every plate's current nodes (no distance
cutoff -- every cell gets *some* value, so there's no gap by construction regardless of how
far the nearest real data happens to be), and project the whole grid the same way
everything else is projected. This is a one-time resample purely for rendering -- it never
touches `world.plates`, so it has no bearing on the mass-conservation properties the rest
of the model is built around (see [Why not a grid](foundations.md#why-not-a-grid)); a fresh grid is
computed from scratch on every `/worlds/{world_id}/render` call.

`GRID_SPACING_KM = 100` is a fixed, display-oriented constant, deliberately decoupled from
`plates.TARGET_LINE_SPACING_KM` (the simulation's physics resolution) -- the grid only
needs to look smooth once rasterized, not match whatever resolution the simulation itself
happens to run at. This used to matter for wire-payload size too (when the grid was
serialized as JSON, aliasing it to the physics resolution silently quadrupled the response
size the one time the physics resolution was doubled), but a PNG's size depends on how
compressible its *pixels* are, not on how many samples went into it, so that concern no
longer applies -- `GRID_SPACING_KM` is free to change independently now, and was tightened
from an initial 250km once the "Elevation"/"Plates" views' coastlines read as noticeably
blockier than "Plates (details)" (which draws at the physics resolution): confirmed side by
side that 100km closes most of that gap at a real render size (~220ms at 2200x1222, up from
~117ms), while 250km's cell edges visibly stair-stepped even there.

**Sizing each cell correctly is what actually closes the gaps.** A uniform *sphere* grid
still isn't a uniform *projected* grid -- so each cell is drawn at a size measured from the
projection's own local behavior, not a fixed pixel size: `_compute_projected_climate_grid`
projects each cell's four corners (half a cell away in latitude and longitude, through the
current view rotation) and takes the largest on-screen offset in x and in y as that cell's
half-width and half-height. This is per cell, not per row, because a rotated view no longer
keeps a latitude row at one projected scale (see [Rotating the view](#rotating-the-view)).
`render_png` fills each cell as a rectangle of that measured size (with a small
`CELL_OVERLAP_FACTOR` margin so adjacent cells overlap a hair rather than risk a hairline
gap from floating-point rounding), written directly into a numpy pixel array via array
slicing (`_fill_rects`) rather than one Pillow draw call per cell -- cheap even at tens of
thousands of cells, which "Plates (details)" needs for its per-node dots too.

**Resolution is a request parameter, not a fixed constant.** `width`/`height` in the
request become the PNG's exact pixel dimensions; the frontend requests more pixels than its
canvas's displayed CSS size (`App.tsx`'s `RENDER_SCALE`) for a sharper, retina-style render
at the same on-screen footprint. Fixed-pixel-size visual constants (`PADDING_PX`,
`POLE_RADIUS_PX`, boundary/arc line widths, node dot radius) are all defined relative to
`REFERENCE_WIDTH_PX = 1100` and scaled by `width / REFERENCE_WIDTH_PX` when drawing, so a
higher-resolution request doesn't also make those features look proportionally thinner.

**The pole marker is the true Euler pole, colored by plate.** `pole_xyz` is exactly
`plate.omega / |plate.omega|` -- no adjustment toward the plate's own territory. Real
rotation axes are frequently nowhere near the plate they belong to (this is physically
normal for real plate tectonics, not something to correct for), so the marker can land
anywhere on the map, including on top of, or far from, its own plate's fill. Since position
alone can no longer tell you which plate a given pole belongs to, `render_png` fills the
marker with that plate's own color (the same one used for its boundary and rotation arc)
with a white outline for contrast, rather than a single fixed color for every plate.

**The rotation arc replaces the old straight velocity arrow.** A fixed-pixel-radius arc is
drawn around the pole marker itself (`ARC_RADIUS_PX`), swept by an angle between
`ARC_MIN_EXTENT_DEG` and `ARC_MAX_EXTENT_DEG` scaled by how fast the plate is moving
relative to `mantle.MAX_PLATE_RATE`, with an arrowhead at the moving end
(`_draw_rotation_arc`). Because it's centered on an already-projected point and sized
entirely in pixel space, it can't straddle a projection discontinuity near the antimeridian
the way the old arrow (drawn between two separately-projected world points) occasionally
did. Its sweep direction can't be assumed from the sign of `omega` alone -- image y grows
down and projections aren't guaranteed to preserve on-screen handedness -- so it's measured
directly: take a point near the pole, find its true tangential velocity (`omega x point`,
the same formula `boundary.closing_rate` uses elsewhere), project both the point and a small
step along that velocity into pixel space, and see whether the angle around the pole (in
PIL's arc-angle convention) increased or decreased. Confirmed directly that two plates at
the same seed, differing only in the sign of `omega`, render as mirror-image arcs -- the
direction is genuinely sourced from the physics, not a fixed assumption.

**Every view has a legend**, anchored at the map's bottom-left corner -- rendered entirely
client-side (`frontend/src/legendData.ts`/`Legend.tsx`) as an ordinary HTML overlay, not baked
into the PNG the way it used to be (see git history for the old `_draw_legend`/Pillow
version). None of a legend's content is actually data-dependent -- the color stops and symbol
sets are fixed per view, not derived from world state -- so `legendData.ts` is a plain static
table keyed on `MapView`, hand-kept in sync with `render_image.py`'s own color constants (the
same relationship the deleted `elevationColor.ts` used to have, see that history, brought back
for just the legend). Moving it off the server fixed a real limitation: the PNG-baked legend
couldn't update while a rotation drag was in progress (see "Rotating the view" below), since
the live preview only redraws the *previous* rendered frame underneath a wireframe graticule,
never the legend baked into it.

### Parallel Rust rendering (`_render_rust.py`, `backend/rust/src/render/`)

The `combined`, `biome`, and `elevation` views (and `globe` resampling over Behrmann for those views) execute in `mantle_bloom_rust` through `_render_rust.RenderSnapshot` when `node_cloud_resample_mode == "kdtree"` and `MANTLE_BLOOM_DISABLE_RUST` is not `"1"` (#1039).

- **Snapshot and thread isolation:** `build_render_snapshot` copies only the flat contiguous arrays required for the requested view under `session.lock`, then `render_snapshot` releases the GIL (`py.detach`) and runs on a dedicated bounded `rayon::ThreadPool` (`MANTLE_BLOOM_RENDER_THREADS`, defaulting to `1` on machines with `<= 4` hardware threads and `2` otherwise). Because this path only holds `session.lock` for the snapshot copy, `GET /worlds/{world_id}/render` renders concurrently with steps on other worlds once `world.climate_cache` is populated (#1043).
- **Fused biome blending:** Biome classification, 2-pass 8-neighbor vote, 2D Euclidean distance transforms, inline top-2 soft blending (avoiding a full 41-layer grid tensor), rank-based relief shading, 3D k-d tree resampling, cell rasterization, separable 3-pass box blur, river/canyon compositing, and PNG encoding run in Rust. `combined` and `biome` preserve un-blurred `255 - id_code` alpha IDs for click-to-highlight (`MapCanvas.tsx`).
- **Import direction:** Rendering depends on simulation, never the reverse (#1184). The Python paths of `biomes` and `hydrology` call the Rust biome and spill-path kernels through `hydroclimate/_biomes_rust.py` and `hydroclimate/_spill_path_rust.py`, which import only the extension and NumPy. Each adapter checks its own exports and falls back to the Python reference when one is missing. `_render_rust.py` keeps snapshot construction, image rendering and the render-availability check.
- **Pipelined animations and previews:** In `stream_animation_mp4`, Rust renders return raw `rgb24` frames directly to PyAV (`_encode_rgb_to_mp4`) alongside PNG progress bytes, pipeline frame `i`'s render/encode while frame `i + 1` steps (`MANTLE_BLOOM_PARALLEL_RENDER=0` disables pipelining), and render intermediate step previews on a non-blocking background worker (`_ParallelRustPreviewRenderer`).

### Ice on the maps

Elevation, Combined, and Biome draw land and grounded marine glaciers at or above the
10 m visibility threshold, perennial lake caps, and perennial sea ice. Elevation uses
bed plus stored glacier depth for the ice surface. Elevation and Combined shade glaciers
using the slope of that surface. Floating lake and sea ice stay flat. Combined and Biome
assign the Ice Cap class to visible glaciers and perennial lake ice, and Polar Sea Ice
to ocean cells ice-covered at least half the year (`sea_ice.POLAR_SEA_ICE_FRACTION = 0.5`).
Seasonal sea ice appears through its class where it reaches that threshold.

By default, floating sea ice is evaluated at display resolution (`smooth_sea_ice=true`):
Biome and Combined pass `_biome_fields`'s bilinearly upsampled `ocean_temp` into
`sea_ice.climate_grid_balance`, while Elevation, Temperature, and the point inspector use
`sea_ice.sample_smooth` to bilinearly interpolate SST to each point's latitude and longitude.
Setting `smooth_sea_ice=false` on `/render` falls back to coarse climate-grid nearest-cell
lookup (`sea_ice.sample`). With `soft_sea_ice_edge=true` (default), Elevation and Combined
blend flat sea-ice color into open ocean across the perennial growth-to-loss ratio ramp
(`SeaIce.perennial_cover`, smoothstep over `0.65..1.25`), while Biome softens Polar Sea Ice
into Polar Ocean around `POLAR_SEA_ICE_FRACTION` (`biomes.soft_sea_ice_weight`) without
altering the crisp alpha-channel biome IDs. Both options are exposed in the sidebar **Sea ice**
panel on the affected views.

The Temperature view and the point inspector apply the glacier solver's lapse rate to
grounded glacier depth. They use the D6 surface-temperature proxy over perennial sea ice.
The inspector always samples sea ice at the requested coordinates (`sea_ice.sample_smooth`)
and also reports the bed elevation, underlying surface climate class, and floating sea-ice
state and fraction. The perennial lake-ice mask reads the hydrology solve's zero ice-free
fraction and positive lake cap. A save with lake ice and an older cache can estimate that
mask from the stored water column and current climate until hydrology runs again.
[Point-sample API](../api-reference.md#get-worldsworld_idsample_atlat_deg0lon_deg0)

## Rotating the view

Rotating the view changes which part of the planet faces the viewer. It changes the map's
orientation only; plate positions and simulation state stay the same.

Every map view can be reoriented interactively: press and hold on the map, then drag to pan
it -- simple linear panning (dragging N pixels always pans the view by the same angle,
calibrated so a feature under the cursor at the map's own center stays under the cursor as
you drag), not an arcball trackball (see git history for that earlier version, which allowed
a full 3-DOF roll/twist and had drag sensitivity that varied with distance from the canvas
center). Longitude wraps cyclically and latitude wraps *over* the pole, so dragging far in
one direction just keeps circling the globe rather than clamping at an edge. Release to
commit.

The sidebar's globe selector (`GlobeSelector.tsx`, #497) pans the same view: a small
orthographic globe centred on the view centre, painted client-side from one unrotated
Behrmann elevation render (`globeTexture.ts`, shared with the cross-section's locator).
Dragging it by its radius turns the view by one radian; the globe and the "Center" readout
follow the pointer, and the map re-renders when the drag ends. Arrow keys pan it by 5
degrees. It is hidden while the world is playing or recording. This is a pure **view** transform, not a change to the simulated world -- see below
for why that distinction matters and how it's enforced.

**The transform itself.** A single 3x3 rotation matrix, applied to every *real* world
position immediately before it's projected to pixels (`_rotate`, `p @ view_rotation.T`) --
render grid cell positions, plate boundaries/poles/rotation-arc points, climate's whole grid,
wind/current arrows, swell markers, platesDetail's node dots. It travels from the frontend to
`GET /worlds/{world_id}/render` as a `rotation` query param (9 comma-separated floats, row-major, default
identity -- see `main.py`'s `_parse_view_rotation`) and is never stored on `World`: it's
client-local view state, sent fresh with every render call, exactly like `projection`/`view`
already were, not simulation state. This means it isn't reset by stepping or regenerating,
and different browser tabs can look at the same world from different orientations.

**Why this can never touch climate physics.** `climate.py`'s own grid (`_build_grid`'s
`lat_deg`/`world_xyz`) is the true, fixed planetary frame -- `compute_insolation`'s
zenith-angle law, `coriolis_parameter`, and the latitude-banded wind/current/humidity
structure all key off it directly. The view rotation is applied *only* at the final
projection step, strictly downstream of all of that, so climate simulation results are
completely unaffected by which orientation the user happens to be looking from -- rotating
the view is exactly as consequential as rotating a printed map on a table, never a change to
the planet's actual spin axis or sub-solar point.

**Cell coverage had to become genuinely per-cell.** `_render_grid_arrays` and
`_render_climate_view`'s cell-extent measurement used to take one representative sample per
row (correct at identity rotation, since these projections' scale only depends on latitude,
which is constant along a row) and broadcast it to every cell in that row. Once the view can
rotate arbitrarily, a row of constant *true* latitude can span wildly different *apparent*
positions depending on longitude, so cell size becomes a genuinely per-cell property.
Getting this right took two real fixes, both confirmed by direct visual debugging against a
render that showed pinhole gaps and, separately, huge false smears:

- **Measure by the cell's four corners, not its edge-midpoint neighbors.** A rotation can
  turn an axis-aligned cell into a rotated or skewed quadrilateral, and a rotated square's
  axis-aligned bounding box is set by its corners, not by how far its edge midpoints sit from
  its center -- edge-midpoint measurement underestimates the needed extent by a factor
  approaching sqrt(2) at a 45-degree rotation, which was producing widespread pinhole gaps.
- **Never measure a neighbor by reusing an adjacent cell's already-projected position** (e.g.
  via a `np.roll` index shift, which would otherwise be free). `xyz_to_latlon`'s `atan2` jumps
  from +pi to -pi at the antimeridian, and once the view can rotate arbitrarily that seam can
  land anywhere within a row or grid -- not a rare edge case, since it's a full line across
  the whole sphere that a dense grid sweep is guaranteed to cross somewhere. Reusing an
  arbitrary neighbor's position risks straddling that jump and measuring a wildly wrong
  extent (this was producing the huge false smears). The fix is `_project_offset`: like
  `_project_points`, but for a point known to be a small true angular step from another point
  whose longitude is already known -- it unwraps the new point's longitude to the
  representative within pi of that reference before projecting, which a genuinely small step
  should always permit.

Both fixes together cost a handful of extra full-grid projection passes (corners instead of
one sample per row) -- confirmed via direct benchmarking to add only tens of milliseconds at
real render resolution, comfortably inside the render budget (this is a deliberate mouse-up
action, not a per-frame interactive redraw, so it doesn't need to hit the same bar ordinary
renders do).

**The drag itself is client-side and cheap; the real render only happens on release.**
Re-rendering the actual detailed map (elevation fill, plate boundaries, climate heatmaps) on
every mouse move would be far too slow. `frontend/src/rotation.ts` ports just enough of
`geometry.py`/`projections.py`/`render_image.py` to TypeScript to compute the drag gesture
and preview it live:

- **Pan-to-center**: the drag tracks a target true (lat, lon) -- the point that should sit at
  the display center -- starting from wherever the committed rotation's own center already
  is (`centerOfRotation`) and offsetting it by the drag's pixel delta *from the drag's start*
  (not accumulated incrementally per-event, avoiding drift over a long drag), converted to an
  angle via a pixels-per-radian calibration measured from the projection's own Jacobian at the
  map's center (`getPixelsPerRadian`). `rotationForCenter` then builds the actual rotation
  matrix -- the shortest-arc rotation from the unrotated center to that target
  (`rotationBetween`), chosen specifically because it has no roll/twist about the target axis,
  so repeated small pans never accumulate spurious roll. Longitude wraps mod 2*pi; latitude
  "wraps" by reflecting back down past +-90 degrees with a 180-degree longitude flip, the same
  way walking a full meridian circle returns you to your start with no net longitude change
  (`wrapPanLatLon`).
- **Graticule preview**: while dragging, a wireframe of meridians/parallels every 30 degrees
  is rotated by the in-progress rotation, projected through the same `behrmann`/`eckert4`
  ports (confirmed numerically identical to the Python originals to full float precision),
  and drawn over the last real frame -- `MapCanvas.tsx` redraws the base image
  (`ctx.drawImage`, a cheap raster blit) then the graticule on top, on every mouse move.
- **The projected bounding box is rotation-invariant**, so the frontend's transform
  (scale/offset) can be computed once per `(projection, width, height)` and reused for every
  orientation: a full sphere's projected extent is identical regardless of rotation (rotation
  only permutes which physical point lands at which lat/lon, never changes the *set* of
  lat/lon values a full sphere covers). This is also why the graticule preview aligns
  pixel-perfectly with the still-displayed static frame underneath it -- both use the exact
  same transform.
- **The lat/lon-of-center readout live-updates during the drag** the same way the legend
  itself now does (see above) -- both are ordinary client-side state/DOM, not baked into
  anything the server sends, so neither needs a special-cased exception anymore the way the
  legend readout used to under the old PNG-baked legend.

**Interaction**: press and hold (`LONG_PRESS_MS`, with a small movement tolerance before that
so an accidental brush of the map doesn't start a rotation) shows the graticule at the
currently committed orientation; dragging updates it live; releasing commits the drag's
rotation and triggers the real server render, the same `refresh` path a projection or map
view change already used, just with `rotation` now also part of what's requested.

`MapCanvas.tsx`'s drag gesture itself was later extracted into a shared hook,
`frontend/src/rotationDrag.ts`'s `useRotationDrag`, once the Plate Inspector view (below)
needed the exact same long-press-then-drag-to-pan interaction to rotate a completely different
kind of content (translucent plate ellipses instead of a PNG + graticule). Callbacks are read
through refs updated every render rather than listed in the internal effect's own dependency
array -- deliberately: `onRotationPreview` typically drives a parent state update (the live
lat/lon readout) on every single mousemove, and including callbacks in that dependency array
would tear down and rebuild the drag's window-level listeners on nearly every frame of the
drag itself.

## Tessellated views

The Map View list's "Elevation & Biome" (the default), "Elevation" and "Biome" draw the planet as a
triangle mesh in the browser with WebGL (`frontend/src/TessellatedMap.tsx`), so rotating and
zooming need no server call, and colour it from values rather than from a server-drawn image.
They use the sidebar's projection select like the 2D maps: Behrmann and Eckert IV are flat
maps, and "Globe (perspective)" is a globe seen by a perspective camera. They show the plain
same shading and overlays as the server-drawn "(2D)" maps, plus rivers, coastline, graticule
and plate-motion layers of their own.

**Mesh.** `backend/app/globe_mesh.py` triangulates the raw plate nodes with
`globe_mesh_core.triangulate_sphere`: on the unit sphere the spherical Delaunay triangulation
is the convex hull of the nodes' unit vectors (Qhull, via `scipy.spatial.ConvexHull`). Each node is a vertex, so per-vertex values are gathers from the
`plates.collect_all_*` arrays, which share one node order. Nodes closer than 1e-6 rad (about
6 m) are merged first, triangles are wound counter-clockwise seen from outside, and the
vertex indices are compacted. The mesh is cached per world until a step or load replaces the
node cloud (`World.node_kdtree_cache`); it is never built inside `step_world`. Where two
plates overlap, their nodes interleave and the triangulation mixes them, so values can
alternate between the plates there, as in the 2D maps' nearest-node resample. Hull triangles
also span any region with no nodes; the longest edge is about 2× the node spacing at density 1
(`bin/debug/globe_mesh_profile.py` reports it).

**Subdivision.** The browser Loop-subdivides the mesh before drawing it
(`frontend/src/globeSubdivide.ts`, `globeSurface.ts`), so colour edges curve instead of
following the node layout. Each level splits every triangle into four, with new vertices on
the sphere at the edge midpoints, and as many levels run (at most two) as keep the mesh within
600,000 vertices: two at node density 1, one at density 4, none above about 150,000 nodes.
Every per-vertex value takes Loop's weights, which smooth it. Edges drawn from per-vertex
values (coast, lake shores, glacier, frozen lake, inland sea) come from channels that are +1
on one side and at most 0 on the other, cut per pixel at 0 (or 0.5 for the 0/1 flags), so
Loop's smoothing rounds them. The coast and lake channels are bounded to [−1, 1] first:
Loop's weights reach a vertex's neighbours' neighbours, and an unbounded depth there would
pull the edge inward and erase one-vertex islands and lakes. Within that bound the sea or dry
side grades over 20 m, so the edge sits nearer a vertex that barely clears the water.
Subdivision takes about 30 to 130 ms in the browser.

**Elevation** sends each node's surface elevation (bed plus grounded glacier), hillshade,
sea-ice weight, a lake-shore field and flag bits (ocean, inland sea, grounded glacier, frozen
lake), computed with the same helpers as the 2D Elevation view (`_grounded_glacier_depth`,
`_hillshade_for_world`, `hydrology.sample_is_ocean`/`sample_is_sea`, `_surface_ice`). The
fragment shader repeats `_render_map_png`'s Elevation colouring in order. Land or sea is the
smoothed coast channel (below sea level is sea, as in `elevation_colors`), and the smoothed
elevation is held on its side of sea level, so smoothing shades the shelf without moving the
coast. A lake is where the shore field shows visible water. On a lake vertex the field is the
water column; on a dry vertex beside one it is minus the vertex's height above the lake
surface (`globe_mesh_core.lake_shore_field`), so a lake reaches further up a gentle shore than a
steep one. The inland-sea and frozen-lake flags are grown one vertex ring on the server so
they cover water that now reaches past the last lake vertex. Glacier stays a flag rather than
an ice-depth cut, because ice thins toward its margin and a depth cut would move the edge. The
server rounds to 8-bit colour between some steps and the shader does not, so colours can
differ from the 2D view by an RGB step or two.

**Biome** is not reclassified per node: `biomes.smooth_biome_field_blend` needs a lat/lon grid
for slopes and neighbour smoothing. The server sends the 2D Biome view's blended colour grid
(`render_image._classify_biome_grid` and `_biome_blend_rgb`, 100 km / `climate_density`), and
the fragment shader samples it bilinearly at each pixel's latitude and longitude, so inland
biome boundaries blend across a cell instead of stepping at it. The grid's own coast steps at
the node spacing, because each cell takes the nearest node's land or ocean. So the coast comes
from the mesh instead: each vertex carries its ocean flag, smoothed like the Elevation coast,
and the shader samples one of two grids. The land grid carries land colours across the coast
into ocean cells, each from the nearest land cell, and the ocean grid does the reverse
(`globe_mesh_core.fill_from_nearest`), so a pixel on either side never picks up the other side's
colour.

**Elevation & Biome** combines the Elevation attributes and the unshaded Biome colour grids
(`biome_land_rgb` and `biome_ocean_rgb`) with one extra per-vertex `biome_shade` attribute
(`biomes.biome_relative_shade_factor`, filled across the coast from land cells and sampled at
each vertex's `(lat, lon)`). Sampling `biome_shade` per vertex rather than baking it into the
colour grid avoids the rectangular Voronoi node-cell blocks that nearest-node elevation
resampling would otherwise leave across flat terrain, because Loop subdivision smooths the
channel across triangles. The fragment shader mirrors `_render_combined_view`: land multiplies
the sampled biome colour by `vBiomeShade`, blends toward hypsometric elevation (`RELIEF_BLEND_MAX`,
`RELIEF_ELEVATION_RANGE_M`) and multiplies by `hillshade`; ocean blends the pelagic colour
toward hypsometric depth (`OCEAN_PELAGIC_RELIEF_BLEND`) with no hillshade; lakes, inland seas
and surface ice follow Elevation except that grounded glaciers take `glacier_tone = 1.0`. Land
or sea comes from the ocean flag (`FLAG_OCEAN`), matching `render_image._render_combined_view`.

**Edge antialiasing and blur.** Binary threshold boundaries (`coast`, `lake`, `glacier`,
`frozen_lake`) are smoothed per pixel over `fwidth(d)` with `smoothstep` (`globeShaders.ts`),
and the rendered surface passes through an alpha-weighted separable Gaussian blur (`0.75 px` at
1100 px width, `TessellatedMap.tsx` / `BLUR_FRAGMENT_SHADER`). Weighting neighbours by surface
alpha (1 on the planet/flat map, 0 on the `#0b1020` background) softens interior cell and
coastline transitions like 2D's `CELL_BLUR_RADIUS_PX` without bleeding the dark background
inward across the globe limb or map border.

**Colours** travel with the data: the payload header's `palette` holds the elevation stops,
lake, inland-sea and glacier colours, the glacier tone constants (`render_image.GLACIER_TONE_*`)
for Elevation, the relief-blend constants (`RELIEF_BLEND_MAX`, `RELIEF_ELEVATION_RANGE_M`,
`OCEAN_PELAGIC_RELIEF_BLEND`) for Combined, and the lake visibility depth. All surface shaders
end with the same limb shade as `globeTexture.ts`.

**Perspective globe.** The camera sits on +x looking at the origin with +z up, the frame of
`geometry.latlon_to_xyz` and `projections.orthographic`. The committed view rotation `R` (see
[Rotating the view](#rotating-the-view)) is the mesh's model matrix, so a drag frame costs one
matrix upload; the camera moves only to zoom (1.15 to 6 globe radii). The drag uses
`useRotationDrag` with no long press and a perspective calibration of `f / (d - 1)` pixels per
radian at the centre (`globeCamera.centerPixelsPerRadian`). Because the camera is at a finite
distance, the view shows a little less than a hemisphere, so the limb hides a few degrees more
than the 2D orthographic globe does.

**Flat maps.** Cutting the mesh at the antimeridian would have to be redone for every drag
frame, so the flat maps never project triangles. The mesh is rendered once per download,
unrotated and without the limb shade, into a cube map in the world frame (three.js
`CubeCamera`; faces of two texels per drawing-buffer pixel around the equator, 512 to 2048).
A full-screen pass then takes each pixel back through the 2D views' render transform
(`rotation.getRenderTransform`, so the map sits exactly where the server's map of the same
projection does) and inverse projection, rotates the display direction by `R`ᵀ into the world
frame and samples the cube map (`globeShaders.ts` `FLAT_MAP_FRAGMENT_SHADER`). A drag frame
redraws that one quad; the wheel scrolls the page rather than zooming, as on the 2D maps.

**Line overlays.** The tessellated views draw **Rivers**, **Plate boundaries**, **Coastline**,
and a 30° **Graticule** in WebGL on top of the blurred surface (`globeLines.ts`,
`globeLineShaders.ts`, `globeLinePass.ts`, `tessellatedLines.ts`). River courses and styling
come from `GET /worlds/{world_id}/rivers`'s `map_rivers` (sharing `render_image.drawn_river_segments`
so canyons, water ramps, meanders, and wide-river halos/cores match 2D), coastline comes from
`coastline_segments`, and plate outlines come from `GET /worlds/{world_id}/plates` (skipping
long hole-stitching bridge jumps as `map_overlays._stroke_runs` does). Long chords are
subdivided along great circles, rendered into an offscreen mask target as instanced screen-space
capsules with `MaxEquation` blending (preventing double-alpha at vertices, confluences, and
shared plate edges), and composited onto all three projections with zero per-frame CPU work or
network requests during drags and zooms. Rivers start on by default and Coastline/Graticule off
(persisted in `mantle-bloom-view`'s `tessellatedLines`, as is Plate motion); Plate boundaries,
like the shading, Wind and Ocean currents, share App's `mapOverlays` state with the 2D views.

**Climate and motion layers** (#1179). `GET /worlds/{world_id}/map-layers`
(`backend/app/map_layer_data.py`) sends the enabled layers in the world's own frame, so rotating
needs no new request. A scalar wash is the 50 km overlay grid with its colour and encoded value
per cell; a full-screen pass (`globeShadingPass.ts`) finds each pixel's latitude and longitude,
samples it and cuts the isolines there, so their width is even on every projection. Wind and
current arrows are the same traced arrows and swell rings as the 2D overlays; **Plate motion**
adds an arrow at each of 180 evenly spread points, along `omega × r` of the plate that owns the
nearest node, 2.5° long per cm/yr (at most 15°, none below 0.4 cm/yr). The arrows are drawn on
a 2D canvas over the WebGL one (`arrowDrawing.ts`), mirroring the server's arrow geometry.

**Legend highlight and terrain toggles.** The Biome and Elevation & Biome meshes carry the
dominant class of each biome-grid cell, and the shaders gray out unselected classes. The
Elevation view's Mountains and Plains & Plateaus toggles refetch the mesh with
`terrain_relief=true`, which flags the vertices as `render_image._classify_terrain_relief` does.

**Recording.** File > Make Animation works for these views (#1166), with the layers as
enabled when the recording starts. The browser draws the frames and the server encodes them:
the server steps the world and, at each frame boundary, publishes that frame's data (the same
mesh `/globe` returns plus the enabled layers); the tab renders it offscreen with the live
view's renderer (`tessellatedRenderer.ts`, driven by `tessellatedRecorder.ts`) at the recording
size, and uploads the PNG, which the server feeds to the same H.264 encoder the 2D views use.
Because the tab does the drawing, **the tab must stay open**: the server keeps at most three
frames waiting, and when the tab is behind or gone the world stops stepping at the frame
boundary until it catches up or the run is stopped. Reloading the tab mid-recording resumes it.
Stop, save/discard and the partial video after a failure work as for the 2D views. Recovery
resumes from the world's last frame boundary, which can be up to three frames ahead of the video:
frames published but never uploaded before a Stop or crash are not in the video and are not redone.

**Interaction.** The legend shows the field's own legend, with the scale bar on the flat maps
and the entries of the layers that are on. A click probes the point under it and Shift+click
measures, unprojecting through the perspective camera on the globe (`tessellatedPicking.ts`).
A browser without WebGL2 gets a message and a button to the matching "(2D)" view.

[Tessellated views API](../api-reference.md#get-worldsworld_idglobefieldelevationbiomecombinedsmooth_sea_icetruesoft_sea_ice_edgetrue)

## Plate Inspector

The Plate Inspector lets users select a plate and examine its outline and motion information.
It draws from structured data returned by the server, so selection can follow the plate shape
instead of relying on a colored map image.

A second interactive map mode, structurally different from every other view: `GET
/worlds/{world_id}/plates` returns plate outlines and metadata as plain JSON (not a baked PNG), and
`frontend/src/PlateInspector.tsx` renders and drives the interaction entirely client-side --
reusing the same `rotationDrag.ts` gesture as `MapCanvas.tsx` (rotating still works
identically in both views, and the two share one lifted `rotation` state in `App.tsx`, so
switching between them preserves orientation), plus click-to-select and Tab/Shift+Tab to
cycle through plates.

**Every plate is drawn at all times** as a filled, translucent bounding ellipse (color from
`frontend/src/platePalette.ts`, a hand-synced port of `render_image.py`'s `PLATE_PALETTE` so
a plate's color matches its color in the "Plates" view) plus a thin stroke of its true
territorial outline -- confirmed with the user that this replaces having any elevation-image
backdrop at all: overlapping plates are meant to be visible where their ellipses blend. The
selected plate draws last, on top, at higher opacity with a crisp white outline.

**Every plate's individual node points are also drawn**, not just its outline/ellipse --
`GET /worlds/{world_id}/plates`'s `points` field is every node's own position (`Plate.
all_points_and_elevation()`'s points, not just the outline loop), rounded to 6 decimal places
before serializing (plenty for a unit sphere -- sub-meter at planet scale -- and it matters
now that a payload can carry tens of thousands of points per world, not just the much shorter
outline/ellipse loops). The selected plate's points are drawn last, in a highly visible white
(`SELECTED_POINT_ALPHA`); every other plate's points are drawn dim, in that plate's own color
at low alpha (`POINT_ALPHA`) -- confirmed with the user this dim/bright split is what
distinguishing "visible" from "less visible" colors meant. Unlike the outline/ellipse loops,
individual points don't need `wrapLongitudeNear`'s per-shape seam-unwrapping at all: each
point is an independent dot, not connected to its neighbors by an edge, so there's no
fill/stroke that could bow across the antimeridian -- the same reason `render_image.py`'s
"Plates (details)" view never needed that treatment for its own per-node dots either.
Measured directly: with points enabled, a full-world redraw (all plates, tens of thousands of
points, since every one is re-projected every frame) costs roughly 30-50ms depending on
projection (Eckert IV's forward projection needs Newton iteration per point; Behrmann is
closed-form and somewhat cheaper) -- noticeably heavier than before points existed, though
still comfortably interactive, not chosen to add throttling/level-of-detail for this since it
wasn't asked for.

**The bounding ellipse is a genuine minimum-area enclosing ellipse** (backend
`app/ellipse.py`'s `min_enclosing_ellipse`, Khachiyan's algorithm for the 2D
minimum-volume-enclosing-ellipsoid problem), not a bounding circle rendered as an ellipse by
projection distortion -- confirmed with the user this is what "rotated to fit all points as
closely as possible" meant, since a circle would only ever have one diameter, not two. A
containment-safety post-step (shrinking the fitted shape matrix just enough to cover whichever
input point Khachiyan's convergence tolerance left worst-covered) makes the guarantee
"contains every point" exact rather than merely "within `tol`" -- verified directly against a
closed-form oracle (a rectangle's true MVEE is analytically known) and against every node of
every plate in a real generated world.

Fitting happens in a **local flat-km coordinate system**, not naively in raw (phi, theta) or
directly on the sphere: `geometry.local_tangent_basis` + `azimuthal_equidistant_forward`
project the plate's points around its own `bounding_sphere` centroid into a plane where
radial distance from that center is *exact* real-world km (not exact between two arbitrary
non-center points, but fitting is always relative to that one shared center, so this doesn't
matter here). Fit against *every* node point, not `outline_world()` -- the minimum enclosing
ellipse of a full point set equals that of just its convex hull, and `outline_world()` isn't
a guaranteed hull for a concave plate. The fitted ellipse is sampled back into ~72 world-space
points (`azimuthal_equidistant_inverse`) and sent to the client already in true-frame 3D, same
as the plate's own outline -- the client only ever rotates and projects, never refits.

**Known, deliberately-accepted limitation**: `azimuthal_equidistant_forward` is numerically
singular for a point antipodal (or very close to it) to the projection's own center -- real
Voronoi-seeded plates are angularly compact around their own centroid, so this shouldn't
occur in practice, but a pathological non-convex or hemisphere-spanning point cloud could
trigger it. Not solving general spherical-MVEE for v1; flagged in code and covered by one
deliberately-adversarial test documenting current (imperfect but non-crashing) behavior
rather than leaving it silently untested.

**The selected-plate panel also reports motion and shape-health diagnostics** (added
2026-08-31, from the long-run plate-geometry investigation in [GitHub issue #119](https://github.com/adubey/mantle-bloom/issues/119)): the plate's
surface speed in cm/yr and whether it is railed at `mantle.MAX_PLATE_RATE`, its Euler pole,
its age in steps, its median node elevation and submerged fraction (flagged when a
continental plate is mostly under water), the other plates its territory currently overlaps
(and by what share of its own nodes -- one global `cKDTree` pair query in
`app.plate_summary.plate_overlaps`), and any `world.collision_progress` sustained-collision timers it is
part of. These are pure read-outs of existing state (`torque.py`'s `Plate.omega`,
`world.collision_progress`), surfaced because "the plates look wrong on a long run" was
otherwise only diagnosable with an ad-hoc script. See `docs/api-reference.md#get-worldplates`.

**Click-to-select is a server round trip, not client-side point-in-polygon.** The client
unprojects the click (through whatever view rotation is currently active --
`rotation.ts`'s `unproject`, plus a `matTranspose` since a rotation matrix's inverse is its
own transpose) to a true (lat, lon) and asks `GET /worlds/{world_id}/plate_at`, which reuses the exact
same nearest-node `SpatialIndex` lookup the render grid already uses
(`plates.collect_all_points`/`nearest_plate_id`) to find the owning plate. This is more
robust than projected-polygon hit-testing would be (which risks the same antimeridian-seam
problems described above for filled/stroked shapes) and clicks are infrequent enough that one
round trip per click doesn't matter. Tab/Shift+Tab, by contrast, needs no server call at all
-- the full plate list is already in hand client-side, so cycling through it (sorted by
`plate_id`, wrapping both directions) is pure local state.

**Filling a shape that might cross the antimeridian is a genuinely new problem** existing
views didn't have: a *stroke* can simply skip one bad segment (`_stroke_robust_loop`'s
technique, already used for plate boundaries and the graticule), leaving an invisible gap,
but a naive *fill* across a seam-crossing loop would connect two far-apart points and shade a
wildly wrong region. Mitigated per shape: rotate the shape's own center first, use its
longitude as a reference, and unwrap every other point in that same loop to within it
(`rotation.ts`'s `wrapLongitudeNear`, a direct port of `render_image._project_offset`'s
technique) before projecting -- exact as long as the shape's own true angular radius from its
center stays under pi, the same scope boundary as the antipodal-singularity limitation above.

## Fault inspector

This view layers plate boundaries, faults, recent earthquakes, and volcano locations on one
map. It helps the user compare structures that the ordinary elevation view cannot show at once.

An interactive map mode, same "raw JSON, client renders it" philosophy as
[River Inspector](hydrology.md#river-inspector) / [Lake Inspector](hydrology.md#lake-inspector). It merges the old
PNG "Plates" view and the standalone "Fault lines" inspector into one canvas
(`frontend/src/PlatesAndFaults.tsx`): plate outlines / bounding ellipses / node points from
`GET /worlds/{world_id}/plates` with click-to-select + Tab/Shift+Tab cycling and a metadata sidebar
(speed, Euler pole, ...), the intraplate faults + fault systems from `GET /worlds/{world_id}/faults`
drawn over them (display-only -- selecting a plate emphasises its own strands), and an
earthquake (`GET /worlds/{world_id}/earthquakes`) + volcano (`GET /worlds/{world_id}/volcanoes`) activity overlay
toggled together from the sidebar. The same `rotationDrag.ts` gesture, rotation shared with
`MapCanvas` via one lifted `App.tsx` state. The dedicated "Plate Inspector" map mode
(plates only, no faults/overlay) is still available separately.

**`fault_id` is stable across a step**, unlike `river_id` / `lake_id`: faults carry a
persistent identity for their whole lifetime (a monotonic `World.next_fault_id` counter).

**`distance_from_boundary_km`** is recomputed live per call (nearest cross-plate node via one
`cKDTree` per plate, built once per `/worlds/{world_id}/faults` call), separate from the stored
`birth_distance_from_boundary_km` -- so the sidebar can show a fault drifting away from (or
toward) a boundary as its plate moves.

**Rendering**: each trace is an ordered polyline (not a branch-capable edge list like a
river), colored by regime -- reverse magenta-red, normal yellow-green, strike-slip warm
yellow, matching `render_image.py`'s `_ELEV_REASON_RGB` fault stops (codes 15/16/17) and the
[Last elevation change](#render-image-render_imagepy) view. Active faults draw solid; locked-up scars draw
dashed and dim. Every fault also gets a midpoint mark -- filled for active, a hollow ring for
a scar -- because a real fault is only tens of km long and its whole trace can project to a
few pixels at world scale, so the line alone wouldn't register. The selected fault draws
bright and thick with both endpoints ringed (the same `ctx.arc` primitive the River / Lake
inspectors use). Same per-edge antimeridian
longitude-unwrap as the River Inspector (`ScreenProjector.segment`). Reuses the `coastline_segments` already
fetched for the River / Lake inspectors -- this view has no other land/ocean cue.

**Fault systems** (`fault_systems` in the same `/worlds/{world_id}/faults` payload -- see
[Faults](tectonics.md#faults)) draw *under* the strand family: a broad translucent belt (the zone the
strands scatter across) plus a thin dashed centerline for the master lineament, regime-
colored. Selecting a strand highlights its parent system's belt and shows the system's
regime / length / age in the sidebar -- there's no separate system hit-test; the strands are
what you click.

**Click-to-select** is a server round trip (`GET /worlds/{world_id}/fault_at`), nearest-trace within a
120 km threshold -- there's no shape to point-in-polygon test, only sparse polylines, so a
min-distance hit-test is the natural fit (as with `river_at` / `lake_at`).
