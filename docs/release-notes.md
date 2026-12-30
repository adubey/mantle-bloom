# Release notes

## 2D surface maps removed

The old pixel-drawn **Elevation (2D)**, **Biome (2D)** and **Elevation & Biome (2D)** map views
are gone. **Elevation**, **Biome** and **Elevation & Biome** are now always the tessellated
WebGL views, including for a browser that had previously saved a "(2D)" choice; old view
cookies move to the tessellated version. The `/worlds/{world_id}/render` and `/animate` APIs
no longer accept `elevation`, `biome` or `combined` as views. The public `/view` pages and
the sea-level lesson keep their server-rendered maps, which are not map-view choices in the app.

## Tessellated views are the default

**Elevation & Biome**, **Elevation** and **Biome** are now the tessellated views, and open by
default (#1179). The server-drawn maps stay in the list as **Elevation & Biome (2D)**,
**Elevation (2D)** and **Biome (2D)**. A browser that remembered one of the old maps opens on
its tessellated version once; choosing "(2D)" after that is remembered.

The tessellated views gain the climate shading (temperature, moisture, precipitation), wind and
ocean current arrows, new **Plate motion** arrows showing each plate's direction and speed,
click-to-probe, Shift+click measuring, and the legend's biome highlight and Mountains / Plains &
Plateaus toggles. Recordings include the layers that are on. A recording of these views is drawn
by the browser tab, so the tab has to stay open while it runs.

## Tessellated views

**Elevation & Biome (tessellated)** (#1160), **Elevation (tessellated)** and
**Biome (tessellated)** join the Map View list after Biome
(#1157). They draw the planet as a triangle mesh over the plate nodes in the browser with
WebGL, so dragging rotates the map with no wait for a new map render. The projection select
works as on the other maps: Behrmann and Eckert IV give flat maps, and "Globe (perspective)"
gives a globe that scrolling zooms. The views share their centre with the other maps, so the
Center readout, Re-center and the small globe selector work as before, and switching to
another view keeps the same centre. They show the plain "Orbital view" shading only;
climate washes, overlays, recording, measuring and click-to-probe stay on the server-drawn
views. They need a browser with WebGL2.

The mesh is subdivided in the browser before drawing, so coasts, lake shores, glacier edges
and the shelf shading curve smoothly rather than stepping along the node grid, and per-pixel
edge antialiasing plus a light Gaussian blur soften the transitions across all three
tessellated views. Biome colours
blend across climate cells, and the Biome and Elevation & Biome coasts follow the mesh
rather than the climate grid. WebGL line overlays (#1159) draw rivers (on by default, matching
the 2D maps' canyons and wide-river styling), plate boundaries (synced with the 2D Plate
boundaries overlay), coastline, and a 30° graticule across all three projections, with
persisted per-layer toggles in the sidebar.

## Elevation lines retired

The legacy elevation-line terrain model is gone (#251). Generate World's Advanced Settings no
longer offers **Legacy elevation lines**, and every world uses sparse quad surfaces.

Line-backed `.mbworld` files still load: they are converted to quads on load, one way (see
[save-compatibility.md](save-compatibility.md)), and save as quad worlds afterwards. The
`convert_lines` load option is gone, since conversion is now automatic.

The Points debug view's arrow-key stepping along a line, the plate summary's `rows` count and
the corner-notch log panel went with the line model. Points still reports the clicked node's
plate, plate-local coordinates and elevation, and marks it on the map. The Controls window's
debug checkbox now reads **Record debug diagnostics**; it gates the phase budget.

## Sparse-quad world cutover

New worlds now use sparse adaptive quad surfaces by default. Generate World's Advanced
Settings keeps a **Legacy elevation lines (for comparison)** option for short-term rollback
and parity work; it is not a second supported production format. The choice resets to
**Standard** after generation, while a legacy-lines badge identifies the current world.

Existing line-backed `.mbworld` files remain loadable under the current compatibility policy.
New saves declare their authoritative surface in the versioned envelope, and a save whose
declaration conflicts with its actual plates is rejected. Line worlds remain line-backed when
loaded normally; the existing explicit `convert_lines` load option can migrate one to quads.
