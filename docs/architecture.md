# Architecture

For examples of how to change one subsystem independently of its callers, see
[Refactoring at seams](refactoring.md).

`backend/app/hydroclimate/climate_moisture.py` prepares the RFC 0022 seasonal
HEALPix moisture solve. `lfpm_transport.py` assembles shared curved-face upwind
advection and positive dual diffusion. Rust's `column_wind.rs` projects the two layers'
horizontal fluxes onto a mass-balanced column and returns the vertical air exchange.
`lfpm.py` calls the Rust vapor and cloud
kernel. Offline diagnostics in `lfpm_reference.py` solve arbitrary sparse transport
matrices with SciPy.
`lfpm_remap.py` conserves effective rainfall through the nested grid and
latitude–longitude interface transfers. `coupled_climate.py` projects the surface and solved
ocean SST to HEALPix and supplies cached rainfall for H2 vegetation recycling.
`climate.compute_climate` uses the hydrology ocean mask on both grids and drives the Rust
HEALPix ocean solver from the annual wind, bathymetry and baseline SST, then smoothly
interpolates its surface currents and SST onto the climate grid from nearest solver cell
centers (normalized over wet cells, with a conservative-overlap fallback where no wet
neighbour exists, #1383). The solver mesh uses `World.ocean_nside`, default 16, optionally
32 for finer detail. If no ocean cells share a face even on the moisture grid, currents
are zero and SST stays at the local equilibrium temperature. A step's own solve (erosion's
`compute_climate(..., reuse_ocean=True)`) may carry the previous solution forward instead of
spinning up from rest; every other caller solves in full (`hydroclimate/ocean_reuse.py`,
#1421). Offline callers can observe
the moisture solve with `on_moisture_solved`. Generation, stepping and rendering use the annual
climate fields. Persistence discards saved atmospheric CFD state on load.
See [RFC 0022](../rfc/0022-annual-climate-wind-and-lfpm.md#phase-2-production-healpix-lfpm-moisture-solve)
and [the Phase 2 checks](../analysis/issue1111/README.md).

## Stack

The backend requires `mantle_bloom_rust`. Run `./bin/setup.sh` in each worktree.
Simulation modules call `_native.require_rust` at import to check the API version
and the exports they use. Climate-enabled steps import the seasonal solver before
changing the world. Range lessons check surface and glacier support separately so a
missing glacier kernel only makes the glacier lesson unavailable (HTTP 503).
When changing an existing signature incompatibly, bump the
version in both `backend/rust/src/lib.rs` and `backend/app/_native.py`. To force a
rebuild, run `backend/.venv/bin/python bin/build_rust.py --locked` and restart the
backend. Python still handles inputs outside the native kernels' contracts, including
irregular latitude grids and overlapping river-routing buffers.

- **Backend:** Python, FastAPI + uvicorn, numpy (rotation/vector math), scipy (`cKDTree`
  for point queries outside `spatial_index.SpatialIndex`,
  `scipy.cluster.vq.kmeans2` for split clustering,
  `scipy.sparse.csgraph.connected_components` for plate defragmentation), a compiled PyO3
  Rust extension (`backend/rust/`, imported as `mantle_bloom_rust` via
  `spatial_index.py` for the shared 3D point index behind the per-plate, node-cloud and
  hot-path nearest-neighbour and radius queries, via `torque.py`, `collision_polarity.py`,
  `gaps.py` and `magma_transport.py` for native tectonic kernels, via
  `hydroclimate/_glacier_rust.py` for the glacier march, plastic ice-sheet sweeps, and
  connected-ocean sea-level flood/bisection, via `hydroclimate/_lakes_rust.py` for lake
  component grouping, catchment roots, depression hierarchy events, volume integration
  and the lake slice solver,
  via `hydroclimate/_routing_rust.py` for flow direction, DAG ordering, downstream
  accumulation, and river-reservoir sweeps, via `hydroclimate/_spill_path_rust.py` for lake
  spill paths, via `hydroclimate/_biomes_rust.py` for biome classification, distance
  transforms and relief shading, via
  `_generation_rust.py` for world generation's priority flood, small-source
  nearest distances, plate-label component counts (#1042) and plate-boundary
  refinement (#1043), and via
  `hydroclimate/_climate_rust.py` for the HEALPix seasonal wind engine in
  `backend/rust/src/climate_wind.rs`. The standalone HEALPix wind diagnostic uses
  `healpix_wind_probe.rs`. Rendering calls
  `_render_rust.py` for
  the server-rendered maps used by the public viewer, lessons and small globe thumbnails
  (`combined`, `biome`, `elevation`, and `globe`) on a dedicated bounded `rayon` pool, and `flow_arrows.py` for
  streamline growth, occupancy stamping and water-mask checks, and via
  `healpix_grid.py` for nested pixel lookup), Pillow
  (fallback and debug map rendering, see `render_image.py`), pytest.
- **Frontend:** React + TypeScript via Vite, plain HTML `<canvas>` — no mapping/charting
  library: data-backed raster maps decode a PNG the backend already rendered and draw it
  (`ctx.drawImage`), which a library would be more ceremony than the problem needs. Other
  client-side views are `rotation.ts` — a
  small, dependency-free port of just enough backend geometry/projection math to drive the
  "rotate the planet" drag gesture and preview it live client-side (see
  [simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md)) — and the
  Plate Inspector (`PlateInspector.tsx`), River Inspector (`RiverInspector.tsx`), Lake
  Inspector (`LakeInspector.tsx`), and Plates & Faults (`PlatesAndFaults.tsx`) views,
  which each render and drive their whole interaction
  client-side from raw JSON rather than a baked PNG (see
  [simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md),
  [simulation-model/lakes-and-rivers.md](simulation-model/lakes-and-rivers.md),
  [simulation-model/lakes-and-rivers.md](simulation-model/lakes-and-rivers.md), and
  [simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md)). Those four
  share `InspectorCanvas.tsx` (the focusable canvas, rotate-drag, click-to-select and
  Tab/Shift+Tab cycling), and with `MapCanvas.tsx` they share `screenProjector.ts`, which
  projects true world points through the live view rotation. On the orthographic globe,
  `ScreenProjector.fillRings` clips the Plate Inspector's bounding ellipses to the visible
  hemisphere and follows the rim between crossings. The mantle cross-section
  opens in `SectionExplorer.tsx`. It requests a feature or custom cut and both maps together
  from `GET /worlds/{world_id}/cross-section/profile`. Under the session lock,
  `section_explorer.py` orders live sites, samples one cut and projects the traces.
  `SectionDrawing.tsx` and `SectionMaps.tsx` render the same snapshot as SVG.
  `sectionInteraction.ts` maps clicks and drags to geographic coordinates. It uses the
  snapshot’s planet radius and A–B bearing to invert the local terrain projection.
  Dragging shifts the drawing locally and requests a profile on release. Learn adds
  measured comparisons and illustrative melt paths positioned by `sectionLesson.ts`.
  The sidebar globe selector (`GlobeSelector.tsx`) uses `globeTexture.ts`.
- The tessellated views, Elevation & Biome, Elevation, and Biome (`TessellatedMap.tsx`, loaded with
  `React.lazy` so three.js stays out of the main bundle), draw the world's plate nodes as a
  WebGL triangle mesh. They fetch
  `GET /worlds/{world_id}/globe` once per world revision and field, decode the binary body with
  `globeMesh.ts`, Loop-subdivide it (`globeSurface.ts`, `globeSubdivide.ts`), and colour it in
  GLSL (`globeShaders.ts`, uniforms from `globePalette.ts`). WebGL line overlays — rivers
  (`GET /worlds/{world_id}/rivers`'s `map_rivers`), plate boundaries (`GET /worlds/{world_id}/plates`),
  coastline (`coastline_segments`), and a 30° graticule — are batched in `globeLines.ts`,
  toggled via `tessellatedLines.ts` / `OverlayControls.tsx`, and rendered as instanced
  screen-space capsules (`globeLineShaders.ts`, `globeLinePass.ts`). The climate wash and the
  wind, current and plate-motion arrows (#1179) come from `GET /worlds/{world_id}/map-layers`
  (`mapLayers.ts`): the wash is a full-screen pass (`globeShadingPass.ts`) and the arrows are
  drawn on a 2D canvas above (`arrowDrawing.ts`). Probing and measuring unproject through
  `tessellatedPicking.ts`. These are the only Elevation, Biome and Elevation & Biome map views
  (`viewDefaults.ts`); the old 2D "(2D)" choices are gone. The globe projection is a
  perspective camera on the mesh; Behrmann and Eckert IV render the mesh once into a cube map
  and unproject each pixel into it. Drag and wheel only change a rotation, the camera distance
  (`globeCamera.ts`) or one uniform, so rotating or zooming makes no request; the committed
  rotation is App's shared `rotation`, so the other maps follow it. See
  [simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md).

## Request flow

```
Browser (App.tsx)
  │
  │  POST /worlds/{world_id}/generate  { seed, continental_fraction, land_fraction, keep_land_off_poles }
  ▼
FastAPI (main.py)
  │  world.generate_world(seed, continental_fraction, land_fraction) -- builds the plate
  │  mosaic (total plate count is chosen automatically from the seed; the two fractions are
  │  the UI's generation sliders -- see simulation-model/making-and-tuning.md#initial-plate-generation),
  │  stores it as the single in-memory World (see below)
  ▼
  { seed, elapsed_years, num_plates, events }

Browser then fetches, for whichever projection/map view/resolution/rotation is selected:
  GET /worlds/{world_id}/render?projection=...&view=...&width=...&height=...&rotation=...
  → a PNG, base64-encoded, rendered entirely server-side -- see api-reference below and
    simulation-model/maps-and-inspectors.md#render-image. `rotation` (see simulation-model/maps-and-inspectors.md#rotating-the-view)
    is the map's current view orientation, driven by a long-press-and-drag gesture on the
    canvas -- client-local view state, not simulation state, so it's sent fresh with every
    render call rather than stored server-side. The API also offers a separate radial PNG via the
    `GET /worlds/{world_id}/cross-section` request path for plane angle, arc position, depth
    (`350–2,890 km`), slab toggle, and output size; `cross_section.py` projects surface columns,
    mantle shells (`660 km` transition zone and `2,890 km` CMB horizons), plume conduits, attached
    `SlabRibbon` polygons, and `SlabInventory` volume symbols onto a unified radial spherical-polar
    wedge. Surface-sampled mantle-flow directions are projected into the upper mantle (`<= 660 km`);
    deeper mantle flow remains unresolved.

For Rust-supported map views, `main.render` asks `render_image.MapRenderer` to prepare a detached
`RenderSnapshot` while holding the session lock, then renders that snapshot after releasing the
lock. The Python fallback still renders under the lock because its current drawing functions
read live `World` state. `render_image.render_png` uses the same interface for direct callers.
Server-rendered MP4 animation lives in `animation_render.py`, sharing `mp4_encoder.py` (in-memory
`Mp4FrameEncoder` and cancellable stepping) with `client_animation.py`, so `render_image.py` stays
free of PyAV and stepping dependencies and `client_animation.py` stays off the renderer import graph.
`main._step_progress` selects a live `world_stepper.WorldStepper` or a replay adapter; the route
observes its progress messages and owns NDJSON serialization and session completion. Live control
schemas, validation, transactional rollback, and derived planetary diagnostics live in
`world_controls.py`, keeping FastAPI routes in `main.py` focused on HTTP wiring and session locking.

Time-stepping:
  POST /worlds/{world_id}/step  { years }
  → the `WorldStepper` supplies progress messages from the live step or replay source; the route
    observes them as NDJSON and retains session locking and completion policy. The live source
    delegates to `world.step_world_progress`: `torque.shift_plates_quasistatic` assembles plate loads
    from one pre-step snapshot, solves all angular velocities together, then rotates every
    plate; after that every plate reconciles its actual footprint against the
    sphere minus every other live plate's own territory (`Plate.deform` -- quad_tectonics.py --
    in a freshly randomized order each turn) -- collision/subduction uplift or trench elevation where a plate's
    rotated territory now overlaps a neighbor's, rift fill (or, occasionally, a fresh
    volcano) where it opens unclaimed space, transform uplift where it's merely close --
    see simulation-model/plates.md. Then topology changes (at most one collision
    merge per step, only after a sustained 50-100
    Myr collision -- see simulation-model/plates.md), erode elevation and route
    rivers/lakes/glaciers from the world's current climate (every step -- see
    simulation-model/lakes-and-rivers.md#erosion, simulation-model/lakes-and-rivers.md#hydrology, and
    simulation-model/lakes-and-rivers.md#glaciation); lake volume is integrated through the step over
    the depression hierarchy, with only overflow exported to downstream discharge and a
    per-step water ledger, and roll each active volcano's own eruption chance (every
    step -- see simulation-model/lithosphere.md). (Submerged crust's depth is set directly by
    isostasy, not a per-step relaxation; `bathymetry.py` now only grades continent/ocean
    margins once, at generation -- see simulation-model/lakes-and-rivers.md#bathymetry.) Boundary advance into
    open ground happens inside every `deform()` call; whatever it leaves uncovered is filled
    by `gaps.py` every step (see simulation-model/plates.md)
  → browser re-fetches /worlds/{world_id}/render, and appends any new `events` to the console

When climate and biomes are enabled, erosion resolves the annual fields for the current
terrain. The climate cache supplies subsequent statistics and map requests.

When the "Plate Inspector" or "Plates & Faults" map view is active, the browser instead
(also on every generate/step, but never on a projection/rotation-only change) fetches:
  GET /worlds/{world_id}/plates
  → every plate's outline + metadata as JSON, not a PNG -- see api-reference.md and
    simulation-model/maps-and-inspectors.md#plate-inspector. Clicking a plate sends its unprojected true
    lat/lon to GET /worlds/{world_id}/plate_at, a nearest-node lookup answering "which plate is here."
  "Plates & Faults" also fetches GET /worlds/{world_id}/faults, GET /worlds/{world_id}/earthquakes and
    GET /worlds/{world_id}/volcanoes (fault traces + fault systems, recent earthquake epicentres, and
    current volcano vents) and draws them over the plates; sidebar toggles hide the
    earthquake + volcano overlay and the faults. Its Cratons and Ocean / lake overlays are
    GET /worlds/{world_id}/render's transparent "cratonLayer" / "waterLayer" PNGs, fetched only while
    enabled (and, unlike the JSON above, refetched on projection/rotation changes), drawn
    under the vectors with the water translucent so submerged cratons show through. Faults are display-only there -- plate selection is what
    click/Tab drives.

When the "River Inspector" map view is active, the browser instead fetches (same cadence):
  GET /worlds/{world_id}/rivers
  → every distinct river network's flow-edge segments + mouth metadata, plus the current
    coastline (coastline_segments -- see simulation-model/lakes-and-rivers.md#coastline, the same segments
    drawn server-side into the temperature/humidity/precipitation renders below), as JSON,
    not a PNG -- see api-reference.md and simulation-model/lakes-and-rivers.md. Grouped fresh
    from world.hydrology_cache/climate_cache on every call (no persistent river identity
    across steps -- see hydrology.group_rivers), empty before the first step. Clicking a
    river sends its unprojected true lat/lon to GET /worlds/{world_id}/river_at, the same nearest-node
    hit-test pattern as plate_at.

When the "Lake Inspector" map view is active, the browser instead fetches (same cadence):
  GET /worlds/{world_id}/lakes
  → every currently-visible lake's basin info (floor, outlet, current water level, inflowing
    rivers), as JSON, not a PNG -- see api-reference.md and
    simulation-model/lakes-and-rivers.md. Regrouped fresh from world.hydrology_cache on every
    call, same non-persistent-identity contract as river_id, empty before the first step.
    Clicking anywhere on land -- not just a visible lake -- sends its unprojected true lat/lon
    to GET /worlds/{world_id}/lake_at, which always resolves to something informative: a lake, a dry but
    real basin, "drains straight to the ocean, no basin here," or open ocean.

GET /worlds/{world_id}/faults (see faults.py / simulation-model/lithosphere.md) returns every intraplate
fault as a true-frame trace polyline + type/motion/age metadata plus the fault systems and
the shared coastline_segments, as JSON not a PNG -- see api-reference.md. It backs the
"Plates & Faults" view (above). GET /worlds/{world_id}/fault_at is a nearest-trace hit-test (currently
unused by the frontend since faults aren't selectable there).
```

The frontend never holds simulation state. Data-backed raster views re-fetch `/worlds/{world_id}/render`
after every `generate`/`step` call (or a projection/map-view/rotation change) and draw the
returned PNG onto the canvas (`MapCanvas.tsx`). That component also owns the rotate-the-planet drag gesture -- a
long-press-and-drag interaction that previews a cheap wireframe graticule client-side (via
`rotation.ts`) while dragging, then commits the real rotation and lets the usual
`/worlds/{world_id}/render` re-fetch replace it with the actual detailed frame (see
simulation-model/maps-and-inspectors.md#rotating-the-view); that gesture itself was later extracted into
`rotationDrag.ts`'s `useRotationDrag` hook so `PlateInspector.tsx` could reuse it for a
completely different kind of content (translucent plate ellipses, click-to-select,
Tab/Shift+Tab). The tessellated views are the other exception to the PNG flow: they re-fetch their mesh
from `/worlds/{world_id}/globe` (debounced to one request per second during Play) and draws
it in WebGL, and rotation and zoom never reach the server. On the Elevation, Biome and Elevation & Biome views the sidebar's Map View
box adds climate and plate-boundary layers (`OverlayControls.tsx`'s `TessellatedLinePicker`,
state rules in `tessellatedLines.ts` / `mapLayers.ts`): a shading select ("Orbital view", the
plain map, or one scalar wash: temperature, moisture, precipitation) and an "Overlays"
dropdown for wind, ocean currents, plate boundaries, plate motion, rivers, coastline and the
graticule. The selected layers come from `GET /worlds/{world_id}/map-layers` and existing
river/plate/coastline data, and the selection persists in the `mantle-bloom-view` cookie,
where a saved standalone climate view (from before #1132) opens as that shading over
Elevation & Biome. Recordings show no overlays. The public `/view` pages still use
server-rendered surface maps, the overlay PNGs (`map_overlays.py`) and
`useMapOverlayImages.ts`; the `MapCanvas` overlay path serves that viewer. The event console
is the one other exception: it just displays whatever
`events` the last `generate`/`step` response carried, which is already the full current log
-- see api-reference.md).

## Mountain-range view (`/range`)

A separate regional model beside the planet simulation. `range_api.py` serves admin-only
`/range/api/*` routes in the full local/desktop app; the hosted entry point does not proxy
these routes. It holds one `range_model.MountainRange`, which uses `range_tectonics.py`,
`range_climate.py` and the `rust/src/range.rs` kernel; `range_glacier.py` provides a 1D
transient flowline glacier solver on a traced valley without changing the geological step.
The page is `frontend/src/range/`,
loaded lazily by `main.tsx`. `useRangeSession` owns the current decoded pixel buffers;
`rangeFrame.ts` overwrites compatible buffers on the next response while returning a new
state wrapper. These arrays represent the live view, not retained historical snapshots.
`rangeTextures.ts` updates existing three.js textures; grid dimensions or pixel type changes
dispose and replace the affected textures. See [mountain-range.md](mountain-range.md).

The offline [Earth resolver](../bin/debug/lesson_earth_inputs.py) verifies
[versioned lesson inputs](lessons.md#versioned-earth-inputs) before regeneration.
Only prepared datasets and pictures ship with the application.

The Floating crust lesson uses [`lesson_floating_crust.py`](../backend/app/lesson_floating_crust.py)
to call `range_tectonics.flexure` on a fixed grid for five rock loads. The lesson worker caches
the [sections](api-reference.md#lesson-routes) together. The page changes the selected section
locally, without stepping or editing the shared range.

## Access control (`backend/app/auth.py`)

<a id="access-control"></a>

The full app gives the configured GitHub owner admin access, signed-in users free or paid
access, and local/desktop loopback requests an unlocked admin path. Polar subscription state
and per-user world ownership are stored through `UserStore` (SQLite on the hosted persistent
volume, in-memory when no database path is configured). `auth.AuthMiddleware` sits inside the
CORS middleware and checks every request before routing:

- `GET /` from someone who isn't the admin or a `paid` user redirects to `/view`, the
  logged-out/free page. The frontend's `main.tsx` renders `Viewer.tsx` at `/view`, `App.tsx`
  at `/`, and separate classroom and mountain-range pages at their own paths.
- Every `/worlds/{world_id}/*` route answers `401` to signed-out callers, including direct
  API calls. Signed-in `free` users (including downgraded or past-due accounts) may only list
  their own worlds (`GET /worlds`) and export their own `.bloom` saves
  (`GET /worlds/{world_id}/save`, `404` on others' or admin's worlds). The auth guard also
  permits `HEAD` on those paths, though route-level HEAD support is separate; all other
  `/worlds/*` routes return `403` (#1022). Paid users see and manage only their own worlds
  (`404` on others' worlds) and may mark them `is_public`, while the global `/view` default
  (`is_default`) and debug routes (`/debug/*`, `/worlds/{world_id}/generate_debug`,
  `/worlds/{world_id}/replay-logs`) remain admin-only (`403` for paid and free users, and
  `&deb` / `Debug...` are hidden in the UI) (#953).
- Any non-safe request whose `Origin` is another site (or `Sec-Fetch-Site: cross-site` when
  there's no `Origin`) is refused with `403`. `GET`, `HEAD`, and `OPTIONS` are exempt.
  Same-site means the
  request's own `Host` or the origin of `MANTLE_BLOOM_PUBLIC_URL`, so a proxy that rewrites
  `Host` still works. The Vite dev origin counts as same-site only for local requests.

The guard matches paths the way the router does, with any `root_path` prefix stripped, so
serving the app under a prefix doesn't open `/<prefix>/worlds/{world_id}/*`.

A request is the admin when it carries a valid owner GitHub session cookie, or when the
local/desktop no-login rule applies. A session cookie (`mb_session`) is an HMAC-signed
`{uid, login, exp}` that
`/auth/github/callback` sets only when GitHub's numeric user ID matches the configured owner.
It's `Secure`, `HttpOnly` and `SameSite=Lax`, lasts 14 days, and isn't stored server-side.
A request counts as made on this machine when the client is loopback, `Host` is loopback,
and there are no proxy headers (`Forwarded`, `Via`, any `X-Forwarded-*`, `X-Real-IP`,
`CF-Connecting-IP` and similar). That covers `bin/restart.sh` and the desktop build, so
neither needs login.

`auth.py` starts a code flow with an S256 challenge and a ten-minute signed state cookie
scoped to the provider. All three providers use GET callbacks and `SameSite=Lax` cookies.
GitHub and Google return profiles over authenticated HTTPS. For Microsoft, the common
endpoint accepts personal, work and school accounts. PyJWT verifies the signature,
audience and expiry. The callback checks the nonce and validates the issuer against
both the tenant ID and the signing key's issuer. The Microsoft identity uses the tenant ID
and subject together, so identical subjects in different tenants stay separate.
[Microsoft email and username claims](https://learn.microsoft.com/en-us/entra/identity-platform/id-token-claims-reference)
are mutable and never used to link accounts.

`UserStore.resolve_identity` resolves the provider and stable subject first. A new subject
can join an account by a verified email match (ignoring ASCII case) across providers (#1023).
Only one user may match and the matching rows must belong to other providers. GitHub uses
the verified primary email and Google uses the verified email claim. Conflicting ownership
or missing verification creates a separate user for a new identity. A returning
subject refreshes or clears its address and keeps its original user ID, subscription and
worlds. Resolution runs under one lock in memory or one SQLite `BEGIN IMMEDIATE` transaction.
The GitHub owner bypasses this lookup entirely.

The regular `mb_session` payload carries `{user, via, exp}`. Only the owner cookie carries
`uid`. Regular sign-ins return to `/view` or the signed `/teacher` destination.
`auth.signed_in_user` checks that the provider remains configured and the user still exists.
A replacement database can reuse numeric IDs, so follow the
[database recovery steps](hosting.md#persistent-user-data-and-database-recovery).

A verified Google sign-in also stores Google's subject ID in the signed session.
For classroom email, `auth.google_session_email` matches that subject and the current user
against the same identity row. Older sessions need another sign-in to email a QR. Sign-in and the simulator
share one store per process (`users.shared_store`); on Railway the front process and its
worker are separate processes, so they share users only through the SQLite file at
`MANTLE_BLOOM_USER_DB_PATH`.

`active` and `trialing` are the paid entitlement statuses. `past_due` and `incomplete`
remain free but can manage a subscription in the Polar portal; checkout also refuses those
statuses so the user can resolve the existing subscription. Other or absent statuses allow a
new checkout, but the redirect itself grants no access. Accepted, non-stale subscription
webhooks update the cached status used by authorization.

Most route and auth settings are read from the environment on each request. The user-store
path is read once when each process opens its store; changing it requires a restart, and the
hosted public process and worker must resolve the same database file.

| Variable | Meaning |
|---|---|
| `MANTLE_BLOOM_GITHUB_CLIENT_ID`, `MANTLE_BLOOM_GITHUB_CLIENT_SECRET` | The GitHub OAuth app. Its callback URL is `<public URL>/auth/github/callback`. |
| `MANTLE_BLOOM_GITHUB_OWNER_ID` | The GitHub user ID that receives admin privileges (`gh api user -q .id`). |
| `MANTLE_BLOOM_GOOGLE_CLIENT_ID`, `MANTLE_BLOOM_GOOGLE_CLIENT_SECRET` | Optional. The Google OAuth client for free accounts. Its redirect URI is `<public URL>/auth/google/callback`. |
| `MANTLE_BLOOM_MICROSOFT_CLIENT_ID`, `MANTLE_BLOOM_MICROSOFT_CLIENT_SECRET` | Microsoft Entra application ID and secret. Web redirect URI `<public URL>/auth/microsoft/callback`. |
| `MANTLE_BLOOM_SESSION_SECRET` | At least 32 bytes, used to sign cookies. Rotating it signs everyone out. |
| `MANTLE_BLOOM_PUBLIC_URL` | Optional. The public `https://` URL. The OAuth callback is built from it, and its origin is trusted for writes. Needed behind a TLS-terminating or `Host`-rewriting proxy. |
| `MANTLE_BLOOM_LOCAL_NO_LOGIN` | `0` turns off the local no-login rule. Set it behind a same-host proxy that rewrites `Host` to loopback and adds no forwarding headers. |
| `POLAR_ACCESS_TOKEN`, `POLAR_WEBHOOK_SECRET`, `POLAR_PRODUCT_ID`, `POLAR_ENVIRONMENT` | Optional. Polar subscription billing (#945); `POLAR_ENVIRONMENT` is `sandbox` or `production` (default `production`). |
| `MANTLE_BLOOM_USER_DB_PATH` | Read once per process when `users.shared_store` opens. The public process and worker must share one persistent SQLite file. Restart both after changing it. The Railway definition specifies `/data/users.db`. [Verify the deployed path and volume](hosting.md#configuration) before applying changes. |

Each provider requires its client ID, client secret and the shared session secret.
The GitHub owner ID is required only for admin access. See [provider setup](hosting.md#sign-in-providers).

### Response security headers (`backend/app/security_headers.py`)

`security_headers.install(app)` (called by `main.py` and `hosted.py`) adds the middleware last, so it
is outermost, and a handler for unhandled exceptions, because Starlette builds that `500` outside
every middleware. Every response carries these headers, including the guard's `401`, `403`,
redirect and a `500`:

| Header | Value | Effect |
|---|---|---|
| `X-Content-Type-Options` | `nosniff` | Browsers use the declared content type only. |
| `X-Frame-Options`, CSP `frame-ancestors` | `DENY`, `'none'` | No other site can frame the app. |
| `Referrer-Policy` | `same-origin` | Outbound links carry no path or world ID. |
| `Content-Security-Policy` | `CONTENT_SECURITY_POLICY` | Scripts, styles, fonts and fetches come from this origin only, and inline scripts don't run. Inline styles are allowed (React `style=` attributes, the login page's `<style>`), as are `data:` and `blob:` images and `blob:` media (rendered maps, saved animations). |
| `Strict-Transport-Security` | `max-age=31536000` | Sent only when the request was HTTPS (the scope's scheme, or the proxy's `X-Forwarded-Proto`), so plain-HTTP localhost is never pinned. |

`/docs`, `/docs/oauth2-redirect` and `/redoc` load a CDN bundle and start it from an inline
script, so their policy is only `frame-ancestors 'none'`. A header the route already set is
kept. When the frontend starts loading from another origin (a CDN, an analytics script, a
font host), add that origin to `CONTENT_SECURITY_POLICY`, or the browser blocks it.

### Request body cap (`backend/app/body_limit.py`)

`body_limit.install(app)` (called by `main.py` and `hosted.py`) refuses an oversized request
body with `413` before a route reads it. FastAPI buffers a JSON body whole before validating
it, so without the cap a logged-out visitor could make the worker hold a body of any size
(#920). The hosted public process applies the cap too: a declared oversize is refused before
it reaches the worker, and a chunked one stops streaming to it at the cap. In `main.py` the
cap sits inside `CORSMiddleware`, so the dev frontend can read the `413`.

| Routes | Cap | Why |
|---|---|---|
| `/public/*` | `MAX_PUBLIC_BODY_BYTES` (4 KiB) | The only body is a step's `{"revision": ...}`. |
| `POST /worlds/import`, `POST /worlds/{world_id}/load` | none here | They stream to disk under `MAX_LOAD_WORLD_BYTES` (512 MB). |
| Everything else | `MAX_BODY_BYTES` (32 MiB) | Room for a generate request carrying a base64 sketch image. |

A declared `Content-Length` over the cap is refused before any of the body is read. A body
with no declared length is counted as it streams: the route receives up to the cap, then
the read fails with `413`. A sketch image over roughly 24 MiB no longer fits a generate
request once base64-encoded. A new route that
takes a large body needs its own entry in `body_limit.limit_for`.

<a id="public-viewer"></a>
### The public viewer (`backend/app/public_view.py`)

Logged-out visitors land on `/view` (#373), which shows public worlds in the Eckert IV
projection, in the combined, biome or elevation view, and can step them by a fixed 10,000 years.
A "Views" strip above the map (#1132, `OverlayControls.tsx`'s `ViewPicker`) lets a viewer put
one of the full app's climate or plate-boundary overlays over it at a time, fetched from
`/public/worlds/{world_id}/overlay` and composited in the browser. A
world with no `UserStore` owner (admin or legacy) whose run loop is on can be listed while
private, with a live marker, so anyone can watch it while it is stepping (#597); it drops
back out when the run stops. A private world owned by a signed-in user remains hidden while
running. It reaches the world through `/public/worlds/{world_id}/world`, `/public/worlds/{world_id}/render`,
`/public/worlds/{world_id}/overlay`, and `/public/worlds/{world_id}/step`. On the hosted entry
point, `/public/worlds/{world_id}/preview.png` and `/public/worlds/{world_id}/warm` are also
available and require an explicitly public world (see api-reference.md). The other viewer
routes accept no projection, rotation, step size or other setting,
so creating, saving, loading, animating and reconfiguring a world all stay behind the
`/worlds/*` guard above.

Below the map, free and logged-out visitors get a "Features of the full version" expando
(#560, `FullVersionPreview.tsx`), open by default: a screenshot of the lithosphere
cross-section, a short clip of a recorded animation (the README's, re-encoded; it plays muted
only while on screen, and not for reduced motion), and a hand-drawn outline of Pangaea beside
the text on creating and saving worlds. The media are static files in
`frontend/public/preview/`, served by the frontend fallback, so the preview adds no public
route and costs no render. Replace one by overwriting its file there. All were made for the
project: its own renders, and the Pangaea drawing made for it with ChatGPT. Any third-party
image added here needs a licence that allows this use.

Each browser may trigger at most 30 step computations. The count is kept in an HMAC-signed
`mb_guest` cookie, so it can't be edited down, though clearing the cookie resets it (a usage
limit, not abuse protection). It's signed with `MANTLE_BLOOM_SESSION_SECRET`, or, when that's
unset, a per-process secret that a restart replaces. The admin is never charged.

Viewers of one public world share the work of following it too (#374, #563). Every change
to the world (generate, load, step, animation, controls, a guest step) publishes a new
revision through that world's own `WorldFeed`, a counter behind a per-process epoch,
together with a summary snapshot taken under the world's session lock. Viewers long-poll
`/public/worlds/{world_id}/world?after=<revision>` and re-render when it changes, so one
viewer's step updates every page watching that world without anyone else computing.
The world list itself re-polls every 15 s (skipped while the tab is hidden), so worlds
created, published, or started elsewhere join the picker without a reload; the full
app's World list re-polls the same way, without touching the selection.
Concurrent guest steps against the same revision run the simulation once, and the others get
its result for free. `/public/worlds/{world_id}/render` caches each (view, size) per
revision in that world's own `RenderCache`, so the first viewer after a change renders it
and the rest are served without the session lock. `/public/worlds/{world_id}/overlay` caches
each (overlay layer, size) per revision in the same `RenderCache`, in a separate store capped
at one entry per layer: overlays never evict the map image, and since the viewer composites
the layers itself, no combination of them is ever rendered or cached. Overlays start off,
so they add nothing to the first paint (#658). Any route that changes the world must
call `main._world_changed(session)` (or `_set_world(session, ...)`) before it releases the
session lock, or viewers keep seeing, and the cache keeps serving, the old world.

One world can be the default (#755), set in World → Manage (which also publishes it):
`/view` opens on it before the live/first-listed heuristics, and the registry holds the
exactly-one invariant under its lock, so two owner tabs cannot leave two defaults. Its
canonical viewer image is pre-rendered on every published change whether or not anyone is
watching, and written through to `viewer_image.json` beside its checkpoint (one writer at a
time, atomically replaced); a cold in-memory cache after a restart is served that file,
key-checked against the published seed and age, instead of re-rendering. Every viewer of a
world also shares one presentation: the owner-chosen map view and orientation
(`viewer_view`/`viewer_rotation` on the record, set from Manage), which the render path and
the disk-cache key both use, so viewers are served the same cached image rather than each
rendering their own.

Only a request that runs the simulation is charged. A step request names the opaque world
revision that its viewer is looking at. If the world has already moved past
that revision, the request gets the current world for free. If another guest's step is
running, the request waits for it and then gets that result for free. At most one guest step
runs at a time. If the owner holds the world, up to eight guest step requests wait up to 60 s
for the world revision to advance and return that result for free if it does; additional
waiters get `503` immediately, as do waiting requests when the revision does not advance.
Guest renders get `503` after waiting 10 s for the owner-held world.

## Compute threads

[Launch options](../README.md#choosing-a-thread-count) apply to the process. They never
enter a saved world. [thread_options.py](../backend/app/thread_options.py) sets native
environment variables before the simulator starts. Desktop and offline CLIs parse their
override first. Hosted workers inherit the parent's environment. The worker reads the initialized
Rayon pool size through [compute_threads.rs](../backend/rust/src/compute_threads.rs)
and checks it against the requested count before logging the setting. Use `python -m app.compute_threads`
with the backend on the import path to inspect both initialized pool sizes in a
fresh process. Use the offline launcher for scripts that load NumPy first.

Programmatic calls and offline tools default to one worker. The restart script,
desktop launcher and hosted service select `auto` when no setting is supplied.
A CLI flag overrides `MANTLE_BLOOM_THREADS`, which overrides that default.

With `auto`, Rayon and numerical libraries retain their defaults and
any existing low-level overrides. Large SciPy queries can use all cores, two solstices
can run together, and rendering keeps its separate pool (`MANTLE_BLOOM_RENDER_THREADS`)
and optional animation pipeline.

With a number, [compute_threads.py](../backend/app/compute_threads.py) coordinates
generation, stepping, climate, paint suggestions, map layers, cross-sections,
point sampling, stats, fault inspection, hex-grid export, rendering and encoding
across worlds. Mountain-range calculations
and live lesson simulations use the same limit. A reentrant lock lets a phase
use the worker budget. Progress iterators release it before yielding to
a consumer. Server animation renders in order without overlapping a step. Native
simulation, spatial queries and rendering share Rayon. Large SciPy queries use the
requested count. Small queries can stay serial. Two seasons use at most two workers,
or run sequentially at one. BLAS and OpenMP inner teams stay serial to avoid multiplying
the budget.

Both server and client recordings use one libx264 worker in every mode. Changing
codec parallelism can change the decoded pixels of identical input frames. Serial
encoding also prevents background encoder workers from overlapping later steps.

The limit governs compute parallelism per backend process. Web requests, background
coordination and browser GPU work have independent scheduling. A batch running several
processes has one budget per child. Offline process pools use `spawn` so children
start their own native workers without inheriting a partially initialized pool from
a fork. Restart to resize native pools.

<a id="run-and-checkpoint"></a>
## Running and checkpointing (`backend/app/run_control.py`, `backend/app/checkpoint.py`)

Play and Stop in the full app set a run status on one world (`POST
/worlds/{world_id}/run`, behind the `/worlds/*` guard, #375, #563). While it's running,
that world's background thread (`WorldRunner`) steps it by the chosen "Years per step",
pausing 0.4 s between steps so renders and viewers get the session lock. Every world has
its own runner, so several can be set to Play at once. In automatic mode they step
concurrently under their own session locks. An explicit [thread limit](#compute-threads)
makes runners take turns at compute boundaries. A step that raises stops the run, and
`GET /worlds/{world_id}/run` reports why; an automatic stop never overrides a newer Play
or Stop. The full app follows a running world by long-polling
`GET /worlds/{world_id}/run?after=<revision>&run_version=<n>` and refreshing whenever the
revision moves. It keeps following after Stop until the server reports no step under way,
so the last step still reaches the map, and a run-state change (Stop from another tab)
wakes the poll through that world's `WorldFeed.wake`. `POST /worlds/{world_id}/step` and
animations still work alongside it. The run waits for the same world’s session lock.

When `MANTLE_BLOOM_CHECKPOINT_DIR` (or, failing that, Railway's `RAILWAY_VOLUME_MOUNT_PATH`)
names a directory, every world and run status is checkpointed there, so a hosted instance
that sleeps or restarts comes back where it was. Unset, as in a local run, nothing is saved.
The layout is a registry index plus one subdirectory per world:

```text
<checkpoint-dir>/
  worlds.json
  worlds/<world_id>/world.mbworld
  worlds/<world_id>/run_status.json
  worlds/<world_id>/viewer_image.json   (cached canonical public map)
  worlds/<world_id>/hosted_summary.json (checkpoint generation and summary)
```

- `worlds.json` holds IDs, names, visibility, presentation and timestamps. Registry
  changes and completed steps update the index. SQLite stores paid ownership separately.
- `worlds/<world_id>/world.mbworld` is an ordinary save (see
  [save-compatibility.md](save-compatibility.md)), rewritten after every *completed* change:
  `_world_changed(session)` writes it under the session lock for generate, load, controls,
  and every whole step (owner, guest or run loop). An animation writes it after each frame,
  so one that ends badly keeps the frames it finished. The hosted worker rolls back a
  failed step. Local sessions expose a partial step for inspection and report an error.
  Reload or replace that world, or restart from the last complete checkpoint, to resume
  saving. Serializing a default world takes about 0.04 s and writes about 53 MB (v5 keeps the step-read caches so a post-load step matches; only the erosion cache and derived scratch are dropped).
- `worlds/<world_id>/run_status.json` holds `running` and `step_years`, rewritten on every
  Play/Stop and when a run stops on its own. If that write fails, `POST
  /worlds/{world_id}/run` answers `500` and the status is written again with the next world
  checkpoint.
- Each file is written to a temporary file in the same directory, fsynced, and renamed over
  the old one, so a process killed mid-write leaves the previous checkpoint whole; leftover
  temporaries are deleted at startup. Nothing relies on a pre-sleep or shutdown hook.
- The loader moves confirmed corruption aside with an `.invalid-<time>` suffix.
  It leaves unavailable and unsupported files in place and retries on access.
  Missing or malformed run status counts as stopped. A status read I/O error
  gets one retry before the worker fails startup to avoid silently restarting Play.

`main._restore_checkpoint` wires every indexed session (#1024). Local and hosted
workers restore the feed from `hosted_summary.json` when its generation matches the
world file. Stopped worlds stay on disk until needed. A missing or stale summary
requires one load to rebuild it. The worker releases each world before rebuilding
the next, then resumes saved Play sessions in descending order of `updated_at`.
Only successful restores count toward the active limit. The worker persists excess
runs as stopped with their saved step size. When more summaries need rebuilding than
there are slots, the hosted worker finishes recovery in the background. Health
checks remain responsive, ordinary requests return `503` and idle retirement waits.

Subscription checks gate new requests; they do not stop a `WorldRunner` already recorded as
running. If an owner loses paid status, Play continues and the saved run status can resume after
restart when restore succeeds and an active-world slot is available. Existing publication also
remains unchanged. The downgraded owner cannot call Stop, unpublish or delete while free; an
admin must intervene, or the owner can regain those controls
when paid access returns. Downgrade preserves the owner's ownership rows, so those records do
not become unowned or count against the admin's record allowance.

`WorldRegistry.pin` counts resident worlds and incoming reservations against
`MANTLE_BLOOM_MAX_WORLDS`. A reader holds the session lock or a request pin.
Background recordings keep their own pin after disconnect. To make room the registry
tries idle sessions in least recently used order, taking each lock without waiting.
It releases the registry lock before disk I/O. `main._evict_locked` retries unsaved
changes and checks the file generation, published revision and durable stopped
status before releasing the arrays and globe mesh. The session keeps the feed,
preview cache and ownership. Busy, running or unsaved sessions stay in memory.
Access recency never changes the saved update time. See the
[hosting limits](hosting.md#idle-worker-and-memory) for sizing and retry behavior.

The [hosted entry point](../backend/app/hosted.py) reads the index and snapshots without
importing the simulation. It also answers the water lesson (`/public/lessons/water`) itself from a committed
dataset read by the standard-library [`lesson_water.py`](../backend/app/lesson_water.py), so that lesson never wakes
the worker; the same dataset carries the lesson's prepared map (`/public/lessons/water/map`, checked by
[`lesson_water_map_format.py`](../backend/app/lesson_water_map_format.py)). It answers the melting lesson (`/public/lessons/melting`) the same way, from a dataset read by
[`lesson_melting.py`](../backend/app/lesson_melting.py). It forwards simulation requests over a private Unix socket to
one [worker process](../backend/app/hosted_worker.py). The request path is forwarded exactly as
received; a path the HTTP client would rewrite on the way (one with `.` or `..` segments)
gets `404` instead, so the worker never routes a path other than the one this process
matched and authorised (#920). A snapshot is served only when its checkpoint generation matches the
current world file and the index still marks the world public. The saved revision survives
worker retirement so a guest can advance the world shown in a snapshot.

The public process retires the worker after its idle timeout once no requests, runs,
or unsaved world or index changes need it. The deployment uses one Railway replica and
one volume at `/data`. The hosted app checks volume writability independently of world restore.
See [hosting](hosting.md) for deployment settings.

<a id="replay-log"></a>
<a id="trace-spans"></a>
## Trace spans (`backend/app/trace.py`)

The run overlay's phase text, group and bar fraction, and the profiler's timings, come from one
mechanism (#801). A *span* names a stretch of work and the user-visible group it belongs to; a
`user=True` span is a label the overlay shows, a plain span is profiling detail. Spans nest by
call stack, but the group is stated at the span, because climate, rivers, lakes and glaciers run
inside `erosion.apply_erosion` and belong to "Hydrometeorology (climate, water & ice)" while
erosion belongs to "Reshaping the surface". User-visible spans are `@trace.traced(label,
group, user=True)` decorators on coarse functions (plate motion, faults, gap filling,
climate, hydrology, erosion, ...) and one `trace.span` around the plate-deform loop. Nothing records unless a `Recorder` is active in the current
context, so an unrecorded span costs one `ContextVar` lookup.

Two consumers install a recorder. The `/worlds/{world_id}/step` and `/generate` endpoints run
the progress generator on a worker thread through `trace.run_traced`, which merges span events
with the generator's messages so a label reaches the client when the work *starts*; a generator
can only yield between its own statements, and erosion is one statement. The endpoints close the
stream before releasing the session lock, which joins the worker, so an error on
the request side never leaves it stepping the world unlocked. A running world
(`_run_step_once`) publishes the same events on its `WorldRunner`, and `GET /worlds/{world_id}/run`
returns them as `phase`. A recording (`/animate`), a manual Step and a guest's Advance on `/view` publish the same
way (`_publishing_phases`): the recording tab polls `/run` between frame lines, and
`/public/worlds/{world_id}/world`'s `step_progress` carries the running span's label, group and
fraction (falling back to a guest step's own progress line until its first span), so `/view`
names the phase of any step, Play's and animation's included. While one animation step runs, the
stream sends a heartbeat every 30 s (`_next_animation_message`) so a step slower than the client's
3-minute idle watchdog isn't mistaken for a dead server; they stop after 30 minutes with no phase
change, so a hung step still surfaces. The bar's fraction is the share of each phase's typical time
(`trace.STEP_WEIGHTS`, `GENERATE_WEIGHTS`, measured on a young world, minus the phases the
world's settings skip) already finished, held below 1. A mature world spends its time differently, so the fraction is a guide, not a clock.

`bin/debug/profile_phases.py` is the other consumer: it wraps about 50 more functions in plain
spans at runtime and prints the tree. Adding a user-visible label means decorating the function,
adding its learn links to `frontend/src/phaseInfo.ts` (a unit test checks both), and a weight if
it should move the bar. See [profiling.md](profiling.md) and
[debugging/scripts-infrastructure.md](debugging/scripts-infrastructure.md#profile_phasespy).

## Replay log (`backend/app/replay_log.py`)

When `MANTLE_BLOOM_REPLAY_LOG_DIR` names a directory (`bin/restart.sh --replay-log` sets it
to `~/.mantle-bloom/replay-logs/<port>/`), every step of a world (`POST /worlds/{world_id}/step`,
`POST /worlds/{world_id}/animate`, the run loop and guest steps) goes through
`main._step_progress(session, ...)`, which hands it to that world's own `ReplayLog` under
`<dir>/<world_id>` (#442, #563). It is off by default.

```mermaid
flowchart LR
  A[serialize the world<br/>measure health]
  B --> C[measure health]
  C --> D{triggers fire<br/>and not rate-limited?}
  D -- no --> E[drop the record]
  D -- yes --> F[queue record] --> G[writer thread:<br/>atomic write, prune to cap]
  B -- raises --> D
```

- Before the step, under the world lock, it serializes the world (`persistence.save_exact_bytes`)
  and measures `replay_log.Health`: plate count, live craton volume and ledger, the craton
  balance error, whether `continental_ledger.assert_closed` passes, genuine continental area,
  the area-weighted land fraction, and the shares of nodes at the Hc, Hm and glacier-ice
  caps. It measures again after the step.
- Each function in `replay_log.TRIGGERS` sees both measurements (or the exception, if the step
  raised) and returns the values that make it fire, or `None`. An RFC adds a signature with
  `replay_log.TRIGGERS["name"] = fn`; code inside a step can attach inputs that only exist there
  with `replay_log.annotate(key, value)`.
- When a trigger fires, the post-step fingerprint (about 0.1 s at node density 1) is taken
  under the world lock, and the record (`before.mbworld` plus `record.json`) is queued for a
  background thread, so the ~57 MB write happens off the lock. At most `MAX_QUEUED_RECORDS` (3)
  wait in memory; past that a record is dropped and logged. Shutdown waits up to 10 s for the
  queue. A trigger that fired stays quiet for `DEFAULT_MIN_STEPS_BETWEEN` (20) logged steps,
  and the oldest records are removed once all of them pass `DEFAULT_MAX_BYTES` (2 GB). Pruning
  only touches directories named like a record and holding a `record.json`, so the log can
  share a directory with other files. Each record is written to a temporary directory and
  renamed into place.
- `record.json` holds a per-attribute `fingerprint` of the world after the step instead of a
  second save. Every random stream a step draws is seeded from `(world.seed, elapsed_years, ...)`,
  so `replay_log.replay` reruns the step from `before.mbworld` and compares fingerprints.
- The snapshot costs about 4% of step time at node density 1 (about 90 ms on a 2.0 s step,
  mostly the serialization). Nothing is added to the saved `World`, so saves are unaffected.

Records surface in `GET /worlds/{world_id}/replay-logs`, in that world's summary
`replay_logs` (the `?deb` Event Console, cleared when that world is generated or loaded)
and as a warning in the server log. See [debugging/replay-logs.md](debugging/replay-logs.md)
for replaying one.

<a id="world-state"></a>
## Parameter optimization harness (`backend/app/optimize.py`, `bin/debug/`)

The one-at-a-time sweep (`bin/debug/run_sweep.py` over `sweep_lib.py`) costs a full
world history per grid point. The optimizer harness (#1306) replaces the grid with
Bayesian optimization: `backend/app/optimize.py` holds the engine (seeded LHS init,
Matérn-5/2 GP surrogate, Expected Improvement ask-tell loop, successive-halving
ledger, content-hash evaluation cache -- numpy/scipy only), while
`bin/debug/opt_lib.py` maps vectors to simulation parameters and
`bin/debug/run_optimize.py` wires the (A) params, (B) objective, (C) seed-built
or provided-world trunks, and (D) fixed controls together.

Each seed pays one baseline trunk run, and every arm forks from the trunk save
(`persistence.save_world_bytes` preserves exact continuation from the trunk
state; arms share the trunk's baseline history, so a forked arm is a fidelity
tradeoff against a fresh run, quantified with `--check-divergence`).
`exact` mode steps every arm; `climate-replay` mode skips
stepping and recomputes climate statistics on fixed topography, which is valid
only for `REPLAY_ELIGIBLE_PARAMS` that no stepping module reads.

## World state (`backend/app/world.py`)

mantle-bloom keeps several worlds at a time (#563): `main.py` holds a `WorldRegistry` of
`WorldSession` objects keyed by world ID, each owning one world's state, locks, run loop,
feeds, caches and checkpoint. The simulation model itself stays per-`World` as before. A
`World` holds:

- `plates: list[Plate]` -- see below.
- `mantle_centers` -- the convection-cell flow field (see
  [simulation-model/making-and-tuning.md#mantle-flow](simulation-model/lithosphere.md)), fixed for the life of
  the world.
- `elapsed_years`, `next_plate_id` (a monotonically increasing counter so a plate created by
  a split never collides with an existing id, even after other plates have been removed).
- `steps_taken` -- a plain `step_world` call count (not a year count -- step sizes vary and
  the thing it gates is about accumulated topology drift, not elapsed time). Drives the
  cadence of `merge_split.py`'s geometric plate defragmentation pass
  (`DEFRAG_INTERVAL_STEPS`, see
  [simulation-model/plates.md](simulation-model/plates.md)). A plain-int
  dataclass default is a class attribute, so worlds pickled before this field existed still
  load, reading 0.
- `collision_progress: dict[(int, int), float]` -- sustained-collision tracking for
  merge_split.py, pair of plate ids -> accumulated convergent (or craton-jammed, #401) years (see
  [simulation-model/plates.md](simulation-model/plates.md)).
- `axial_tilt_deg` -- a fixed generation-time property like `seed`, read by `climate.py`'s
  insolation calculation on every future render (see
  [simulation-model/wind-and-rain.md](simulation-model/wind-and-rain.md)).
- RFC 0025 planet scalars (`planet_radius_km`, `surface_gravity_m_s2`, `atmosphere_pressure_bar`,
  `greenhouse_optical_depth`, `water_inventory_multiplier`, `reference_water_volume_m3`,
  `star_temperature_k`, `obliquity_wobble_deg`/`period`, `last_step_years`, `moon_count`,
  `moon_size_earth_moons`, `moon_distance_km`, `moon_wobble_coupling`,
  `day_length_hours`, `year_length_earth_years`, `eccentricity`, `perihelion_longitude_deg`) -- plain Earth-default scalars interpreted by
  `planet.py`; radius, gravity and the forcing controls are live-editable. The
  climate snapshot also stores a `ClimateForcing` snapshot so paused-climate renders use the
  forcing that solved the cached fields.
- `sea_level_m`/`solar_multiplier` -- live-adjustable via `POST /worlds/{world_id}/controls` (the UI's
  "Controls" window, unlike every other generation-time property here), read fresh by
  `climate.py`/`hydrology.py`/`bathymetry.py`/`render_image.py` on every call rather than
  cached, and forced to an immediate `climate_cache` recompute when changed, for a world whose
  climate is available (see
  api-reference.md) so a render/stats call reflects the change immediately. The climate
  cache also stores [H2 rainfall history](simulation-model/wind-and-rain.md)
  for the next step's vegetation recycling.
- `events: list[(float, str)]` -- the event log for the UI's console (elapsed_years,
  message), capped at `MAX_EVENT_LOG_LENGTH = 200` entries. Appended to via `World.log_event`.
- `stats_history: list[dict]` -- one `stats.compute_stats(self)` snapshot per real advance
  (generation, then every step), for the Stats panel's history charts. Deliberately
  uncapped, unlike `events` above. Appended to via `World.record_stats` on every step; a world
  with `simulate_climate_biomes` off records a partial row, with exact node-derived metrics and
  null climate-grid metrics, because its cached grid describes an earlier plate geometry
  (#1295; see that method's own docstring). The readers that need a climate go through
  `climate.require_climate` (or `climate.optional_climate` when they can show terrain without it);
  see [api-reference.md#climate-availability-1295](api-reference.md#climate-availability-1295)
  for what each answers. Exposed via
  `GET /worlds/{world_id}/stats_history`; persisted in every saved `.mbworld` so a Load restores the
  charts instead of resetting them to empty, unlike the stateless `GET /worlds/{world_id}/stats` snapshot.
- `climate_cache_step` -- the `steps_taken` at which `climate_cache` was solved (#1295). Every
  write goes through `climate.publish_climate` (which stamps it) or `climate.discard_climate`.
  `climate.climate_availability` derives the world's state from it: `off` (the toggle),
  `pending` (enabled, but the cache is behind `steps_taken`, or a stepped world has none) or
  `available`. Turning climate off through Controls discards the cache; turning it back on solves
  nothing, and the first enabled step makes the world available. Only a forcing edit
  (`main._CLIMATE_FORCING_CONTROLS`) on a world that is already available re-solves at once. A
  solve may seed its rainfall and humidity from the cache only if it is from this step or the
  previous one (`coupled_climate._solver_cache`).
- `climate_cache`/`hydrology_cache` -- this step's climate/flow-routing snapshot, populated
  by `erosion.py` (which needs a fresh one every step regardless) and reused by
  `/worlds/{world_id}/stats`, a climate map render, and river/lake rendering so they don't each trigger
  their own recomputation the same turn (see simulation-model/wind-and-rain.md#climate-climatepy and
  simulation-model/lakes-and-rivers.md#hydrology). Up to one step stale by design, not a bug.
- `atmosphere_cfd_state` is a legacy save field. Loading drops its payload. The
  seasonal climate snapshot in `climate_cache` supplies land temperature, wind,
  humidity, and precipitation.

Each `Plate` (`backend/app/plates.py`) is:

- `frame` -- a 3x3 rotation matrix, the plate's *entire* position and orientation state.
  Rotating a plate is one matrix multiply; nothing else about the plate needs to change.
- `omega` -- current angular velocity (Euler pole direction x rate), refit from the mantle
  flow field every step.
- the actual carried terrain: a sparse set of active cells on an equiangular cube-sphere
  lattice in the plate's own local frame (`PlateWithSparseQuadPatch`,
  `backend/app/sparse_quad_patch.py`), one terrain node per cell at its centre. This is the
  central data structure; see
  [simulation-model/plates.md](simulation-model/plates.md). Every
  per-node field in `surface_fields.SURFACE_FIELDS` -- `elevation`, crustal and
  mantle-lithosphere thickness, `channel_depth`/`channel_width`/`lake_depth`/`river_water_m`/
  `silt_depth`/`glacier_depth` (persistent, land-only -- see simulation-model/lakes-and-rivers.md#hydrology and
  simulation-model/lakes-and-rivers.md#glaciation), `is_volcano`/`volcano_active_years_remaining`
  (persistent -- see simulation-model/lithosphere.md), `volcano_marker` (display-only
  provenance for sparse continental arc representatives and hotspot tails, never read by
  eruption or rift physics, and distinct from RFC 0006's proposed `arc_crust_m` crust tracer --
  #1316) and `volcano_sources` (the observation byte decoded by `volcano_sources.py`
  for the volcano list and section explorer) -- is one
  parallel array over the plate's cells, so it rotates with the plate for free, no advection
  scheme needed. Read fields with `Plate.collect` / `Plate.surface_nodes` and write them with
  `Plate.set_fields_on_plate`; a cell edit (insert, remove, refine, merge) carries every
  field through the cell's remap class, so a new field needs only its `SURFACE_FIELDS` entry.

A plate has no separately-tracked boundary polygon at all -- an earlier version kept one
(`boundary_local`, frozen at generation and rotated rigidly thereafter) purely for the
"Plates" map view's outline overlay, and it visibly drifted out of sync with the real
territory after enough stepping. `Plate.outline_world()` replaces it: the outline is traced
live from the plate's boundary cells, cached per topology/geometry revision, so it can never
be stale (see [simulation-model/plates.md](simulation-model/plates.md)).

## The simulation pipeline, module by module

```
geometry.py       unit-vector <-> lat/lon conversion, Rodrigues-formula rotation matrices,
                   plate-local coordinate frames, local tangent bases + azimuthal-equidistant
                   projection (for the Plate Inspector's bounding-ellipse fit)
ellipse.py         minimum-volume enclosing ellipse (Khachiyan's algorithm), sphere-agnostic
                   pure 2D math -- see simulation-model/maps-and-inspectors.md#plate-inspector
projections.py     Behrmann and Eckert IV map projections, vectorized
elevation_palette.py  the elevation maps' colour ramp. A leaf, for code that colours heights without
                    rendering a map; render_image.py imports `elevation_colors` from it (#1184)
sphere_projection.py  how the flat maps fit the whole sphere onto an image (rotate, project,
                    fit, pixels). A leaf, so the melting lesson can place its buttons on a picture
                    without importing render_image.py, which re-exports these names (#1184)
noise.py           cheap smooth sphere noise for initial terrain texture: SphereNoise (one
                   sinusoid per octave) and IsotropicSphereNoise (many random-direction waves
                   per octave, no preferred direction)
elevation_lines.py  terrain-node constants and codes (planet radius, node density/spacing --
                    TARGET_LINE_SPACING_RAD, line_spacing_rad -- elevation-change and crust-type
                    codes) and the plate-local lattice sweep; the name predates #251, which
                    retired the line surface it used to hold
rtree_index.py      minimal bulk-loaded (STR-packed) R-tree over 2D points -- box/nearest-
                    neighbor queries, used by PlateWithRTree
spatial_index.py   SpatialIndex, the shared 3D point index (#1042): `cKDTree`'s `query`,
                   `query_ball_point` and `query_pairs` with bit-identical distances, plus
                   flat CSR radius queries (`query_ball_point_csr`), and the shared query_workers
                   parallelism policy (also re-exported by plates.py). Backed by
                   `mantle_bloom_rust.KdIndex` (`backend/rust/src/spatial/`, the same tree the
                   Rust renderer uses). Behind
                   `Plate.get_node_kdtree`, `Plate.get_bounding_polygon_tree`,
                   `plates.cached_node_position_tree` and the climate, hydrology, erosion,
                   gap-fill, frontier-growth, merge and render point queries
node_sampling.py   NodeSampler.indices maps (Q, 3) unit vectors to (Q,) source indices in
                   query order. A nonempty cloud accepts zero queries. The default is an
                   exact KD-tree. HEALPix uses the nearest filled pixel approximation.
                   NeighborhoodIndex provides exact k-nearest and inclusive radius queries
                   in unit-sphere chord distances. The provider reuses a world's settled
                   positions until step or load, while the previous hydrology snapshot has
                   its own identity-keyed caches and four times the HEALPix nside (#133).
rust/src/tectonics.rs  native boundary selection, collision-front grouping, adaptive-cell gap
                   coverage, and magma destination and allocation kernels; the Python modules
                   own plate state and material bookkeeping (#1042)
plates.py          PlateSurface / Plate (ABC) -- node iteration and bulk field access, plate
                    identity and territory, `shift()` (per-turn Euler-pole refit + rotation),
                    the live per-plate outline used by the "Plates" map view, whole-world
                    overlap detection, and the Plate Inspector's bounding-ellipse fit and
                    nearest-plate click hit-test
sparse_quad_patch.py
                   PlateWithSparseQuadPatch, the cell-backed PlateSurface implementation
                   and the only one. Its row/column intervals are derived topology caches used
                   by cell-native algorithms; they do not expose row ends through the shared
                   surface API.
layout_lattice.py  the whole-sphere cell lattice a cratons-first world is laid out on
continent_layout.py
                   cratons-first layout for random worlds, behind a flag (RFC 0009): cratonic
                   cores, 6-10 continents, pairwise margin clearance, belts and margins
plate_partition.py the plates over a cratons-first layout: polygon-seed Voronoi from craton
                   cores and grouped point sites, a land-aware boundary cost, best-of-K
                   candidates, boundary refinement and six connected oceanic microplates
lithosphere_plate.py
                   plate generation (nearest-seed tiling or a continent_layout partition,
                   reference Hc/Hm, composite relief)
                   and the per-node column physics -- boundary classification context,
                   elevation/Hc/Hm deltas, decompression melting and rift volcanism
initial_terrain.py   cratons-first generation uses read-only coupled first-step motion rates for
                     narrow, offset, rotated relief on straight land-land collision sections,
                     then seeds cold-range ice and curved river channels from one initial
                     climate/hydrology routing pass
synthetic_relief.py  optional cratons-first relief from a synthetic tectonic history (#218):
                     sutures between cratons, leading-edge cordilleras, coastlines from the
                     continental-crust edge, interior terrain types, all backed by Hc; caps
                     isolated submerged continental holes during initial generation (#785)
basin_fill.py        generation-time fill of closed basins that would overflow in step 1 (#1285):
                     the overflow test uses rain on the full lake plus the surface share of its
                     catchment runoff, a priority flood raises them at 0.01 m/km, booked as mobile
                     cover through isostatic backing; called from `world.finish_generation`
torque.py            slab-pull/ridge-push load assembly (`BoundaryForceInputs` with
                     front-backed normals and lengths for ridge push, closing rates,
                     and contact drag/blocking; Stage 2a direct ribbon pull with
                     Rung-2 initiation resistance and `_pull_contact` `"threshold"`
                     closing gate keeping transform contacts out of `pull_n > 0`
                     while `jam_mask` retains `_jam_contact`), coupled quasi-static
                     solve (`solve_plates_quasistatic`), and simultaneous plate rotation
thin_shell.py        offline thin-shell membrane equilibrium diagnostic that transfers
                     `torque.PerNodeForceField` loads to incremental extensional resultants
                     and compares them with integrated normal-fault capacity for rift analysis
quad_tectonics.py  the tectonic engine, `deform()`: boundary retreat and advance on the cell
                   graph, rift opening, interior subduction, gap filling
mantle.py           cubed-sphere convection-cell flow field, per-plate Euler-pole
                    least-squares fit
boundary.py         `closing_rate` (used only by merge_split.py now, to confirm two
                     continental plates are actively converging, not just neighbors) and the
                     couple of threshold constants merge_split.py shares with plates.py's
                     `deform()`
merge_split.py       plate consumption, sustained-collision continental merging (50-100 Myr,
                     at most one per step), mantle-flow-driven splitting, periodic geometric
                     defragmentation (severed-lobe / stranded-node cleanup deform() can't do),
                     event log messages
rift_damage.py       optional plate breakup along rift lines (RFC 0018), used when
                     `World.split_method == "rift_lines"`: the per-step damage pass for every
                     plate, thinning with flank transfer, the split along a broken line, and
                     damage inheritance at new margins
rift_lines.py        array kernels behind it: section pull, corridors, the line search, the
                     sub-stepped strain integrator, and the two-daughter split masks
rift_strength.py     `RiftLineParams`, the line-cut load tensor, the capacity table lookup,
                     weakness multipliers, softening and the flank-transfer thinning. The sort
                     and running sums over its straight cuts are native (`rust/src/rift.rs`,
                     #1419)
contact_fronts.py    persistent ~1,250 km contact fronts (RFC 0023, #1261, #1271): unconditional
                     plate-local matching, overlap-weighted remapping, split/merge/expiry,
                     topology re-homing, frozen `CollisionPolarity` attachment, persisted
                     jam break-off (`T_break(a)`), and unconditional passive slab booking
slabs.py             slab ribbons (1 Myr entry-window segments with frozen per-segment
                     `down_dip_length_m`, `dip_shallow_rad`, `dip_deep_rad`), HEALPix-binned
                     flat-array slab inventory with closed-form `v_um`/`v_lm(z)` sinking,
                     deterministic 25 km coalescing, CMB/500 Myr assimilation, and live
                     `SlabLedger` conservation (RFC 0023 Stage 1a, #1271)
slab_seeding.py      deterministic `t=0` initial slab seeding onto starting `contact_fronts`
                     read-only (`f_seed` default `0.20`, `INITIAL_SLAB_STREAM = 2301`),
                     conservative 660/2,890 km splits, and `x_660` projection (#1271)
terranes.py          shared buoyant-crust tracers and ledger (RFC 0007): per-plate plateau,
                     arc and mobile-cover moments, docking-probability draws, and the
                     emplaced/thinned/reset/subducted/converted/foundered/clipped balance
                     accounts behind the stats buoyant-ledger keys. Fault shear and relief
                     book excess to `clipped_m3` by phase, followed by a `fault_relief` audit
                     (#838). Topology subtracts losses already booked during merges and splits
                     (including failed-rift thinning) before charging the remaining loss to
                     `topology_removed_m3`. A `topology` audit then clips overfilled columns
                     before gap filling, plumes or erosion (#1453).
plumes.py            mantle-plume event stream, head/tail emplacement, heat countdown and
                     head stress (RFC 0007): index-keyed arrivals, interval-overlap exact
                     delivery, `plume_heat_myr` weakening halo, `PLUME_HEAD_STRESS` breakup
                     credits, LIP-event counter behind the stats plume keys
gaps.py              whole-sphere coverage maintenance, every step (world.step_world): finds
                     any region no plate currently covers and grows the adjacent plate(s)
                     into it (`quad_tectonics.fill_gap`), or -- for ocean floor a
                     fully-subducted plate vacated with no neighbour left nearby -- spawns a
                     new plate to cover it (`lithosphere_plate.new_plate`). deform()'s own
                     boundary advance only grows a plate from its existing edge, so this is
                     the backstop for seams and vacated regions
hydroclimate/volcanism.py          every-step eruption lifecycle for existing volcano nodes (active-years
                     countdown, per-step eruption roll, elevation/mineral_deposit_m growth) --
                     volcanic-field *creation* now happens inline inside `deform()`'s own
                     overstretched-rift handling, not a separate periodic detection pass (see
                     simulation-model/lithosphere.md)
faults.py            every-step intraplate fault-line lifecycle (stress-weighted Poisson
                     spawn near boundaries, Andersonian regime pick, sub-parallel fault
                     sets, per-regime relief within ~45 km of the trace, lock-up into
                     permanent scars) plus fault *systems* (FaultSystem: a long curving
                     master lineament + a wide strand family, one level above the lone
                     trace) -- an *additive* layer that never touches deform()'s own
                     boundary classification; re-homed across merges/splits by
                     reconcile_faults from world.step_world; backs the "Plates & Faults" map
                     view (GET /worlds/{world_id}/faults, /worlds/{world_id}/fault_at) -- see simulation-model/lithosphere.md
_faults_rust.py      native fault geometry, conservative crust transfer, boundary
                     classification and earthquake calculations (`backend/rust/src/faults.rs`);
                     keeps seeded random draws in Python (#1046)
painted_world.py     reads a painted map (Generate World's "Human-made" tab, #1161) into land/
                     mountain masks, converts imported images (POST /worlds/paint/import), puts
                     the painted continents on the layout lattice and pins the generated
                     coastline to the painting; reads drawn plates (label map, crust type,
                     motion), suggests boundaries (POST /worlds/paint/plates) and fits mantle
                     centers to requested motions -- see simulation-model/making-and-tuning.md#painted-worlds.
                     Consumed by lithosphere_plate.py's painted_layout and world.py's
                     generate_world_progress (their `painted`/`painted_plates` params)
pangaea.py          reads the Merdith 200 Ma coastline and plate grids for painted_layout,
                     seeds continental rift strain and matches trench polarity to slab fronts.
                     bin/debug/pangaea_extract.py builds the asset offline with pyGPlates.
worldsketch.py       parses an outline sketch (Generate World's "Premade worlds" tab) into
                     land/mountain/river masks + plate seed sites -- see
                     simulation-model/making-and-tuning.md#outline-sketches. Consumed by lithosphere_plate.py's
                     generate_plates (its `sketch` param), not part of the per-step pipeline
world.py             World/Plate orchestration: generate_world, step_world
planet.py            per-world planetary parameters (RFC 0025): canonical Earth constants,
                     supported ranges/validation, and pure helpers for the radiative/greenhouse/
                     star, pressure (seasonal damping and the hydrostatic reference atmosphere the wind and
                     moisture solvers use), lunar equilibrium range, tidal wave erosion, moon-adjusted
                     obliquity wobble, year response and
                     validity-warning channels. Each helper declares the scalars it reads
                     through local read-only protocols. World supplies those fields directly.
                     For example, radius_m needs only PlanetRadius. Keeping these contracts
                     here avoids a type-only import of world.py in the affected-test graph.
initial_rock_ages.py Starting rock ages, varying with ridge and craton distance within plates
hydroclimate/        climate, hydrology, and surface-process package: atmospheric and
                     diagnostic climate, flow routing/lakes, erosion, geology, eustasy,
                     bathymetry, surface cover, volcanism, and their shared numerics
hydroclimate/climate.py           annual temperature, wind, currents, humidity and precipitation
                     on a latitude–longitude interface with seasonal HEALPix wind and moisture
                     solves (see simulation-model/wind-and-rain.md#climate-climatepy)
hydroclimate/climate_grid.py      the climate grid's layout: density choices, grid_dimensions,
                     cell centres (build_grid) and grid_cell_indices. Re-exported by climate.py
hydroclimate/insolation.py        the annual heating index, the W/m² insolation flux and the
                     heating-index-to-temperature calibration. Re-exported by climate.py.
                     It and climate_grid.py import no world code, so climate_wind.py and
                     climate_moisture.py take arrays without importing climate.py (#1184)
hydroclimate/sea_ice.py           annual floating sea-ice state from the climate grid (RFC 0015 D6)
                     for map renders and the point inspector, with no stored mass
hydroclimate/ocean_reuse.py       carries the last ocean solution across steps between full solves
                     (#1421): cells by global HEALPix ID, SST as its anomaly from equilibrium, a
                     10-day correction, and a 180-day correction every 1 Myr, and a solve from rest on a large
                     coastline, wind, heating or connectivity change. `OceanMemory` is saved on
                     `ClimateFields.ocean_memory`
hydroclimate/ocean.py             Rust conservative HEALPix C-grid finite-volume ocean solver (#234):
                     1.5-layer/barotropic shallow-water + donor-cell mixed-layer SST, skew-symmetric
                     Coriolis, semi-implicit drag, and surface Ekman velocity (`backend/rust/src/ocean.rs`);
                     `climate.solve_ocean_climate` activates it as the production current/SST path,
                     runs on `World.ocean_nside` (`CLIMATE_OCEAN_NSIDE_CHOICES = (16, 32)`), and
                     smooth-remaps wet fields onto the climate grid (#1383).
                     Optional tidal exchange (#1288, off by default) relaxes cells at least two mixed
                     layers deep toward min(prescribed deep temperature, equilibrium SST) at rate
                     kappa/h^2, after radiation and upwelling; a per-solver signed ledger [K m^3]
                     records the heat passed to deep water. The solver and ledger live for one spin-up
hydroclimate/reservoirs.py        residence-time arithmetic for the water lesson (#1220): stock, annual outward
                     flow and the fixed rules that say when a quotient is allowed (still filling or
                     draining, interval sensitive, ocean-mask audit). Pure; no world or simulation
hydroclimate/reservoir_run.py     runs the engine for that lesson: climate passes to a recycling fixed point,
                     a spin-up and measured hydrology interval whose ledgers become the five reservoirs'
                     rows (atmosphere, ocean, rivers, lakes, ice). Offline use only (the builder and tests);
                     `lesson_water.py` serves what it produced
lesson_ice_sea.py                 validates CO₂ experiments and their maps and serves both 100-year series
lesson_ice_sea_route.py           checks and serves one pair locally and on the hosted front without the worker
lesson_watershed.py               builds the watershed lesson's seed-22 range, closure masks, guided outlets and LRU-cached Explore basins (#1223)
lesson_watershed_render.py        renders north-up rainfall maps and transparent watershed overlays for the watershed lesson (#1223)
lesson_melting.py                 loads and validates the melting lesson's prepared dataset (standard library only)
lesson_melting_sections.py        picks the melting lesson's ridge, trench and hotspot and extracts their
                     cross-sections from a stepped world. Builder only (numpy)
lesson_dataset.py                 the fingerprints both prepared lessons record
hydroclimate/settle.py            runs a saved world's lakes and ice on to a steady state (the lesson measures a
                     settled planet, not one still filling), committing the stores and floating sea level each
                     chunk. Offline use only (`bin/debug/settle_water_world.py`)
lesson_water_map.py               builds the water lesson's prepared map from a settled world's hydrology result
                     (raster, lakes, ice, rivers) and reconciles it with the reservoir rows. Builder only:
                     needs numpy and scipy
lesson_water_map_format.py        the map's constants and its validator. Standard library only, so the hosted
                     process can check the map without importing the simulation
hydroclimate/erosion.py           every-step rain/river/weathering/glacier erosion + downstream sediment
                     deposition + glacier flattening + coastal planation/infill feedback
                     (near-sea-level wave-cut planation + sheltered-shelf silting, emergent
                     barrier islands), elevation deltas driven by climate.py's
                     current fields and hydrology.py's flow routing/glacier state (see
                     simulation-model/lakes-and-rivers.md#erosion) -- the weather-influences-geology half of
                     the coupling; climate.py's own elevation-reading mechanics (lapse rate,
                     mountain wind deflection, orographic rain shadow) are the other half
hydroclimate/hydrology.py         every-step flow routing over the geology node cloud (a k-nearest-
                     neighbor graph, not a grid): basin-spill detection, steepest-
                     descent flow direction, downstream flow accumulation, glacier
                     mass balance and shape (via ice_sheet.py), and prognostic lake fill-spill-merge
                     with a conservative volume ledger -- feeds erosion.py's river/glacier erosion and
                     deposition and the rendered river/lake/glacier overlay (see
                     simulation-model/lakes-and-rivers.md#hydrology and simulation-model/lakes-and-rivers.md#glaciation); also
                     groups the flat is_river mask into distinct drainage networks
                     (group_rivers) and answers the River Inspector's click hit-test
                     (river_at), on demand rather than every step (see
                     simulation-model/lakes-and-rivers.md)
hydroclimate/hydrology_routing.py array-only flow direction, DAG ordering, downstream transport,
                     river reservoirs, unit conversions and river/source ledger records.
                     Hydrology re-exports its names for callers and older saves (#1193)
hydroclimate/hydrology_ocean.py   k-NN graph construction and below-sea component/ocean classification.
                     Hydrology supplies its cached node index and current ocean thresholds
hydroclimate/hydrology_seasonal.py closed-form seasonal degree and temperature integrals over arrays.
                     These three leaves import no world, plate, climate, lake or ice-sheet orchestration
hydroclimate/ice_sheet.py         every-step glacier solve, called from hydrology.compute_hydrology:
                     groups ice into bodies, conserves each body's volume with a backward-
                     Euler update of its extent, shapes it with a plastic ice-sheet profile
                     (an ordered-upwind numba sweep on the k-NN graph), books an ice ledger,
                     and diagnoses balance flux and the basal sliding speed erosion.py's
                     glacial abrasion reads (see simulation-model/lakes-and-rivers.md#glaciation)
hydroclimate/groundwater.py        rain runoff that bypasses surface transport (#1285): groundwater_emergence names
                     the node past each closed basin where groundwater re-enters, relocate_groundwater
                     moves World.groundwater_share of each node's runoff there (conserving; water
                     whose rim opens on the sea is booked as submarine discharge) -- called from
                     hydrology.compute_hydrology before any routing;
hydroclimate/lakes.py              every-step lake growth/evaporation/merge/split/silt, an explicit n-ary
                     tree of Lake objects built from a depression-hierarchy pass over
                     hydroclimate/hydrology.py's own k-NN graph. hydrology.compute_hydrology
                     calls the solver. Python owns the temperature iterations, slice durations,
                     settle-stop test and final silt and ledger output. Each solve builds one
                     _lakes_rust.LakeForest. Its Rust LakeSettler (lake_settling.rs) selects
                     active bodies and caches spill order for the current ordered body list.
                     lake_settling/balance.rs advances storage and replaces provisional losses.
                     lake_settling/routing.rs settles transfers, including closed cycles, and
                     records events in order. Each pass checks cancellation. Saddle storage
                     tests use NumPy dot products to preserve threshold decisions (#1474).
                     With no deferred transfers, a first visit to a new topology ends the
                     pass sequence unless rerouting releases more water, as in #1473.
                     The native forest assumes a shared terrain and float64 arithmetic.
                     Distinct storage and routing surfaces or precision-sensitive terrain,
                     areas, body levels, durations and source components use the Python
                     loop to preserve floor selection and rounding. Set the app.hydroclimate.lakes
                     logger and its output handler to DEBUG to see the reason once per
                     automatic fallback. Offline probes can select _reference=True to
                     observe individual transfers without a fallback message. The native solver
                     supports diagnostic_trace. Both paths write the flat
                     lake_depth array used by other systems (see simulation-model/lakes-and-rivers.md);
                     also rebuilt fresh, on demand, by main.py to answer the Lake Inspector's
                     GET /worlds/{world_id}/lakes and GET /worlds/{world_id}/lake_at (see
                     simulation-model/lakes-and-rivers.md)
hydroclimate/river_incision.py    RiverIncisionModel accepts node arrays and returns stream-power
                     demand in metres and optional routing changes. The single step and
                     march share the demand law and mobile_cover.strip_cover. Erosion
                     caps removals, writes channels and accounts for sediment (#1371).
hydroclimate/landslide.py  earthquake-driven landslide removal, sub-cycled on the
                     terrain alone so a long step follows the relief that rebound
                     renews and debris closes (#1471)
hydroclimate/river_substeps.py    the #867 exploration's river-substep arms, every one off by default:
                     a module knob (like hydrology.MARCH_GLACIERS) that lets a breached
                     threatened outlet carve beyond the ordinary budget (the outlet and
                     uplift bounds, through breaching.OutletRelief) or marches one step's
                     river incision and routing in slices (incision_model selects
                     march_rivers). Driven by bin/debug/river_substep_arms.py
hydroclimate/stranded_basin_tracking.py  pure stranded-basin detection and cross-step
                     tracking (find_stranded_basins, enrich_with_persistence,
                     reconcile_world_tracks) used by world.step_world_progress,
                     GET /worlds/{world_id}/stranded_basins and surface_parity.py (#1341)
hydroclimate/stranded_basins.py   offline CLI and report formatter for
                     python -m app.hydroclimate.stranded_basins (see debugging/offline-cli.md),
                     plus compatibility re-exports of stranded_basin_tracking.py (#1341)
hydroclimate/bathymetry.py        the shelf-width constant geology.py keys off, plus a one-off
                     generation-time pass (shape_initial_bathymetry) that drowns submerged
                     continental interiors toward abyssal depth by distance from land and
                     grades every continent/ocean plate margin into a slope, so the seabed
                     reads as real relief rather than a bright shelf and hard cliffs (see
                     simulation-model/lakes-and-rivers.md#bathymetry)
hydroclimate/coastline.py          traces the land/ocean and lake boundary as line segments over
                     hydroclimate/climate.py's own grid, on demand (not every step) -- drawn into the
                     temperature/humidity/precipitation renders and sent as JSON alongside
                     GET /worlds/{world_id}/rivers and GET /worlds/{world_id}/lakes (see simulation-model/lakes-and-rivers.md#coastline)
hydroclimate/atmosphere_cfd.py      legacy atmospheric CFD state dataclass retained for old-save
                     deserialization and v5 qualified-name stability (#1109, #1342)
hydroclimate/atmosphere_cfd_solver.py  initializes legacy diagnostic fields and calls the Rust
                     AtmosphereContext in cfd.rs for all time integration. The HEALPix
                     stencil and advection bindings are in fluid_dynamics_healpix.py
main.py              FastAPI routes
public_routes.py     the production public-world router, wired to session lookup, stepping,
                     rendering and checkpoint services by main.py
session_checkpoint.py serializes registry index writes and commits session worlds, with
                     dirty-state tracking for retry and hosted summary callbacks
plate_summary.py     plate-overlap and inspector payload builders shared by the API and
                     offline plate diagnostics
hydro_inspector.py   river and lake inspector payload builders shared by the API and
                     offline river diagnostics
inspector_format.py  stable coordinate rounding shared by API payload builders
world_names.py       default world names in exoplanet style: a star name plus a lowercase
                     discovery letter (#597)
auth.py              request guard, provider callbacks and signed sessions (see #access-control)
login_page.py        server-rendered sign-in choices for configured providers
billing.py           Polar subscription billing (#945): checkout, customer portal, and
                     Standard Webhooks sync into UserStore
class_routes.py      teacher controls, student sessions and the owner-only QR email action
class_email.py       classroom email limits, QR PNG generation and Resend submission
users.py             per-user store behind the paid tier (#620): users, linked identities,
                     the subscription cache and world ownership; SQLite at
                     MANTLE_BLOOM_USER_DB_PATH, in-memory when unset, tier() for
                     free/paid/admin
run_control.py       the run/stopped status and the background thread that steps a running
                     world (see #run-and-checkpoint above)
animation_job.py     per-world background animation state and NDJSON pub/sub so recordings
                     survive page refreshes and reconnected tabs can control or collect them (#1033)
client_animation.py  the tessellated views' recording run: steps the world and encodes the
                     frames the browser renders (#1166)
client_frames.py     ClientFrameExchange, the thread-safe hand-off of frame snapshots and
                     uploaded PNGs between that run and the frame routes; kept apart so the
                     registry and animation job don't import the run or the renderer (#1184)
trace.py             nested wall-clock spans: the run overlay's phase labels, groups and
                     fractions, and the profiler's timings (see #trace-spans below)
checkpoint.py        atomic world and run-status checkpoints on persistent storage, and
                     restoring them at startup (see #run-and-checkpoint above)
replay_log.py        saves the world before any step whose health metrics go askew, with
                     the triggers, a post-step fingerprint, and replay (see #replay-log above)
public_view.py       the logged-out viewer's step allowance cookie, the coordinator
                     that shares one guest step among concurrent requests, and the
                     world revision feed and render cache viewers follow (see
                     #public-viewer above)
render_image.py      renders /worlds/{world_id}/render's requested view/resolution to a PNG server-side
                     (see simulation-model/maps-and-inspectors.md#render-image and simulation-model/wind-and-rain.md#climate-climatepy),
                     plus /worlds/{world_id}/animate's streamed H.264/MP4 rendering (stream_animation_mp4)
                     and the "speckle" coastal-dither debug overlay (see debugging/map-views.md)
                     The sea-level lesson's store takes its PNG renderer from main.py
                     (`_create_lesson_store`) and imports nothing from here (#1184)
globe_mesh.py        the tessellated views' data for /worlds/{world_id}/globe: the node mesh
                     (cached per node cloud), per-vertex elevation/biome-shade values sampled
                     from the world, the biome colour grids and the palette (see
                     simulation-model/maps-and-inspectors.md#tessellated-views)
globe_mesh_core.py   the same views' array-level parts: spherical Delaunay triangulation,
                     mesh-edge helpers and the binary encoder, over supplied arrays with no
                     world or renderer import (#1184)
_render_rust.py      flat-array `RenderSnapshot` builder and PyO3 bridge to `mantle_bloom_rust`
                     for `combined`, `biome`, `elevation`, and `globe` rendering on a dedicated
                     bounded `rayon` pool outside the session lock (#1039). Rendering only:
                     simulation modules call their own kernel adapters and never import it or
                     render_image.py (#1184)
map_layer_data.py    the same climate layers, and plate-motion arrows, as data for
                     /worlds/{world_id}/map-layers, which the tessellated views draw (#1179)
map_overlays.py      the transparent overlay layers (temperature, humidity, precipitation,
                     wind, ocean currents, plate boundaries) composited over the
                     Elevation/Biome/Combined maps in the app and /view (#1132)
flow_arrows.py       traces the wind and ocean-current views' super arrows: a few long
                     streamlines along the prevailing flow (see simulation-model/wind-and-rain.md#climate-climatepy)
save_errors.py      dependency-free save-format exception hierarchy shared by persistence,
                     npz_save and sparse_quad_patch.__setstate__ (#1341)
persistence.py       whole-World save/load to a single versioned envelope: v5 is a zip of
                     `.npy` arrays plus a JSON manifest (see npz_save.py); v1-v4 pickle saves
                     still load (File > Save/Load World -- see api-reference.md's
                     /worlds/{world_id}/save//worlds/{world_id}/load and save-compatibility.md)
legacy_conversion.py the legacy reader for line-backed saves and their one-way conversion
                     to sparse quads on load (issues #248/#251, see save-compatibility.md)
geodesic.py          geodesic-icosahedron hex/pentagon dome tiling + elevation/biome
                     sampling for File > Export Hex Grid (see docs/hex-export-format.md),
                     independent of the plate simulation's own node cloud
```

See [simulation-model.md](simulation-model.md) for what each of these actually computes and
why.

Lake ice (`lake_ice_m`, water equivalent) is a persistent extensive surface field. `hydroclimate/hydrology.py` owns its phase transfers and combined lake liquid-plus-ice budget; `hydroclimate/erosion.py` commits the returned state alongside `lake_depth`; `hydroclimate/eustasy.py` includes the reservoir in trapped surface-water volume.

River water (`river_water_m`, water equivalent) is a persistent extensive surface field. `hydroclimate/hydrology.py` advances it with per-reach linear reservoirs, one pass for runoff before the lake solve and one for exported overflow after it, and reports river and rain-only land closure; `hydroclimate/erosion.py` commits the returned state with the other surface fields; `hydroclimate/eustasy.py` includes it in trapped surface-water volume.

The interim glacier-water account (`World.glacier_water_account_m3`, RFC 0016 G0, #732) is a persisted whole-world scalar in physical m³. `hydroclimate/ice_sheet.py` advances it and `hydroclimate/erosion.py` commits it alongside `river_water_m`. It is ledger-only: no model process reads it.
