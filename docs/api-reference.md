# API Reference

Routes over the server's worlds (see
[architecture.md#world-state](architecture.md#world-state)). Every world-scoped management route
lives under `/worlds/{world_id}/...`: the server holds several worlds in one process, and
the world is always addressed explicitly (#563). Registry routes (`GET /worlds`,
`POST /worlds`, `PATCH /worlds/{world_id}`, `DELETE /worlds/{world_id}`) manage the
records themselves.

Every `/worlds/*` route requires either the admin (a GitHub session for the configured owner,
or a request made on the server's own machine) or a signed-in `paid` user (#953), except that
signed-in `free` users (including downgraded or past-due subscribers) may list their own
worlds (`GET /worlds`) and export their own `.bloom` saves (`GET /worlds/{world_id}/save`,
returning `404` on others' or admin's worlds) (#1022). The auth guard also permits `HEAD`
for those two paths; whether a specific route implements `HEAD` is separate. Paid users see and manage only the
worlds they own (other users' and admin worlds return `404`), may mark their own worlds
`is_public`, and cannot set the global `/view` `is_default` field or call debug routes (`/debug/*`,
`POST /worlds/{world_id}/generate_debug`, `GET /worlds/{world_id}/replay-logs`, which return
`403`). Free users get `403` on all other `/worlds/*` routes, and signed-out callers get `401`
on all `/worlds/*` routes. The CSRF guard rejects cross-site writes with `403`.
It exempts `GET`, `HEAD` and `OPTIONS`. See
[architecture.md#access-control](architecture.md#access-control).

On the hosted entry point, `/openapi.json`, `/docs`, `/redoc`, and `/statusz` require the
owner admin session and answer `401` to all other callers, including signed-in paid users.

The owner GitHub session and local/desktop bypass are admin-only. Other sign-ins resolve a
general user account and never grant admin access. On the hosted entry point, the local
bypass is disabled and `/range/api/*` is not proxied; those admin-only mountain-range routes
are available only through the local/desktop app.

## `GET /healthz`

`{"status": "ok"}`, open to anyone, without waiting for the world lock. The hosted
endpoint checks checkpoint volume writability without restoring a world. An unusable
volume fails startup or returns `503`. The worker also exposes this route for readiness
checks by the public process. See [hosting](hosting.md#configuration).

## Login routes

`GET /login` shows configured providers and redirects an existing admin to `/`.
Each row needs both `MANTLE_BLOOM_<PREFIX>_CLIENT_ID` and
`MANTLE_BLOOM_<PREFIX>_CLIENT_SECRET` plus `MANTLE_BLOOM_SESSION_SECRET` (32+ bytes).
Register the callback under `MANTLE_BLOOM_PUBLIC_URL`. See [provider setup](hosting.md#sign-in-providers).

| Prefix | Start | Callback | Identity |
|---|---|---|---|
| `GITHUB` | `GET /auth/github` | `GET /auth/github/callback` | Numeric ID and verified primary email via `user:email` |
| `GOOGLE` | `GET /auth/google` | `GET /auth/google/callback` | Userinfo `sub` and verified email via `openid email profile` |
| `MICROSOFT` | `GET /auth/microsoft` | `GET /auth/microsoft/callback` | ID token `tid` and `sub` via `openid profile`, no email linking |

Each start sends a PKCE challenge and sets a provider-specific signed state cookie.
Callbacks validate state before exchanging the code. A GitHub ID matching
`MANTLE_BLOOM_GITHUB_OWNER_ID` gets the admin session and returns to `/`.
Other sign-ins find or create a store user and return to `/view`. The picker and starts
accept `next=/teacher` as the only alternate destination. A new Google or GitHub identity can link
to one existing user by an address verified by both providers. Existing identities keep
their ownership. Failures redirect to `/login?error=denied|state|github|google|microsoft|unconfigured`
with a fixed message. Disabled providers redirect with `unconfigured`.

- `POST /logout`: clears the session cookie and redirects (`303`) to `/view`.
- `GET /auth/session`: `{"admin": bool, "local": bool, "login": str | null,
  "login_available": bool, "billing_available": bool, "email_available": bool, "user": {"name": str | null,
  "provider": str, "tier": "free" | "paid", "manage_subscription": bool} | null}`. `local`
  means the no-login local rule applied. `login` is the GitHub login of the owner's
  session. `user` is a signed-in account; it is `null` for the owner and for anyone
  signed out. `login_available` is true when any provider is configured.
  `billing_available` is true when Polar billing is configured.

## Classroom email

`GET /auth/session` reports whether the server has both Google sign-in and email configured in `email_available`.
It does not check domain verification or inbox delivery. See [classroom access](hosting.md#classroom-access)
for the teacher and student flows.

`POST /classes/{class_id}/email-qr` takes an empty body and no query parameters. The teacher
must own the class. The server attaches the current join QR as a PNG and sends the link to
the verified Google address for this session. A paused class can receive a QR for later use.
A successful submission returns `202 {"status":"submitted"}` with `Cache-Control: no-store`.
Resend has accepted the request at this point. Delivery may still fail.

| Status | Reason |
| --- | --- |
| 400 | Unexpected body or query |
| 401, 403 | Sign-in, teacher access or origin check failed. A response with `code: "google_sign_in_required"` means sign in again with a verified Google address. |
| 404, 409 | Class missing or owned by someone else (404), closed or expired (409) |
| 429 | Teacher or service email allowance exhausted |
| 502, 503 | Provider rejected the message or submission is uncertain (502), server email settings incomplete (503) |

## Billing routes

`active` and `trialing` subscriptions grant paid access. `past_due` and `incomplete` accounts
remain free but may manage their subscription through the portal; checkout also returns `409`
for those statuses. Other or absent statuses can start a fresh checkout. A checkout redirect
does not grant access; accepted, non-stale Polar subscription webhooks update the cached user
status that drives entitlement.

- `POST /billing/checkout`: requires a signed-in `UserStore` session (`401` otherwise).
  Creates a Polar checkout session with `external_customer_id` set to the store `user_id`
  and returns `{"url": str}`. Returns `409` if the user already has a subscription with
  status `active`, `trialing`, `past_due`, or `incomplete`; `403` for a cross-site request;
  `502` when Polar fails or returns no checkout URL; and `503` when the access token,
  webhook secret, or product ID is missing, or `POLAR_ENVIRONMENT` is invalid.
- `POST /billing/portal`: requires a signed-in `UserStore` session (`401` otherwise).
  Creates a Polar customer portal session for `external_customer_id` and returns
  `{"url": str}`. Returns `409` when no manageable subscription exists, `403` for a
  cross-site request, `502` when Polar fails or returns no portal URL, and `503` when the
  access token, webhook secret, or product ID is missing, or `POLAR_ENVIRONMENT` is invalid.
- `POST /billing/webhook`: verifies Polar's Standard Webhooks signature headers
  (`webhook-id`, `webhook-timestamp`, `webhook-signature`) against `POLAR_WEBHOOK_SECRET` and
  syncs subscription lifecycle events for `POLAR_PRODUCT_ID` into
  `UserStore.set_subscription(...)`. Returns `400` for invalid payloads, `403` for invalid
  or missing signatures, `202` when an event is accepted or ignored, and `503` when the
  webhook secret or product ID is unset. All these JSON routes can also return `413` when the
  shared request body
  cap is exceeded (32 MiB; see [body cap](architecture.md#request-body-cap-backendappbody_limitpy)).

## Public viewer routes

Open to anyone, for the logged-out `/view` page (#373). See
[architecture.md#public-viewer](architecture.md#public-viewer).

Public world state, long polling, rendering, overlays, and guest steps use the same visibility
rule: explicitly public worlds are visible; an unowned private world is visible only while
running; a private user-owned world stays hidden while running. The hosted preview and warm
routes below require an explicitly public world.

- `GET /public/worlds` lists every generated public world, plus generated worlds with no
  owner whose run loop is on, so anyone can watch an admin/legacy private planet while it is
  stepping (#597): `{"worlds": [{"world_id", "name",
  "running", "is_default", "revision", "seed", "elapsed_years"}]}`. An unowned private
  world drops back out of the list when its run stops. `is_default` marks the owner's one
  default world (#755), which `/view` opens on before any other heuristic. Private user-owned
  worlds remain private.
- `GET /public/worlds/{world_id}/world`: `{"name", "world": {"revision", "seed", "elapsed_years"},
  "running": bool, "is_default": bool, "view", "rotation": [9 floats], "steps_remaining": int | null, "step_limit": 30, "step_years": 10000,
  "step_progress": {"fraction", "phase", "group"} | null, "progress_seq": int}`. `view` and `rotation` are
  the shared presentation every viewer of the world sees (#755). Hosted responses may
  include `snapshot_first: true` to indicate that the viewer can try the saved PNG route.
  `name` is the planet's name, which changes with a rename or once a regenerate's new world
  is published. `steps_remaining` is null (unlimited) for the admin. `revision` is an
  opaque string that changes whenever the world does (#374). `step_progress` is a guest
  step's live position, whoever triggered it (a guest, Play, a manual Step or an animation frame) -- the
  wait progress bar's feed -- or null when no step is computing (#653). `phase` and `group`
  name the running trace span (#801); `group` is null for a progress line from a step that
  runs no spans. `progress_seq` is a cursor that moves on every phase change; send it back
  as `progress=<seq>` with the next long poll so a change landing between two polls
  answers at once. `404` for a world that is not public under the visibility rule above,
  unknown, or still-empty.
- `GET /public/worlds/{world_id}/world?after=<revision>`: the same response, but held open until the world's
  revision differs from `after`, or for at most 25 s (then answered with the unchanged
  world). Viewers poll this to pick up steps that other viewers or the owner take. The poll
  also answers early when a guest step publishes new progress without a new revision yet,
  so the wait progress bar moves mid-step (#653), and on an owner rename or visibility change.
  A world that becomes invisible under the visibility rule during the wait answers `404`.
- `GET /public/worlds/{world_id}/render?view=elevation|biome|combined&width=&height=`: the public viewer's server-drawn surface map, always
  Eckert IV in the world's shared view and orientation (below) -- a `view` naming another
  viewer view is answered with the shared one, not a render of its own -- with width and
  height at most 2400. It returns
  `{"revision", "seed", "elapsed_years", "image_base64"}`. Each view and size is rendered once
  per revision and then served from a cache shared by all viewers, even while the owner holds the world.
  While a viewer follows a public world, every published change also pre-renders the canonical
  viewer image (the shared view at the viewer's size) into that cache, so the next poll's render is
  already a hit; unwatched worlds and other sizes still render on demand (#658). The default
  world (#755) is pre-rendered on every change whether or not anyone is watching, and its
  canonical image is also written through to `viewer_image.json` beside its checkpoint:
  a cold in-memory cache (a restart) is served that file, key-checked against the published
  seed and age, without re-rendering. `400` for
  any other view or size, `404` for an invisible or still-empty world, `503` if a render is needed and the
  owner holds the world for more than 10 s.
- `GET /public/worlds/{world_id}/overlay?layer=<layer>&width=&height=`: one map overlay layer
  (#1132; `public_view.GUEST_OVERLAY_LAYERS`, the same names as the `*Layer` overlays of
  `/worlds/{world_id}/render` below) of the world's shared presentation -- Eckert IV, the shared
  orientation -- as a transparent RGBA PNG that `/view` composites over the shared map.
  `width`/`height` default to the canonical viewer size (2200 x 1222) and are at most 2400. It
  returns `{"revision", "seed", "elapsed_years", "image_base64"}`. Each (layer, size) is rendered
  once per revision into the world's `RenderCache`, in a store of its own capped at one entry per
  layer, so overlays never evict the map image and no combination of layers is ever cached;
  nothing is pre-rendered, since overlays start off. `400` for any other layer or an oversize
  image, `404` for an invisible or unknown world, `503` if a render is needed and the owner holds
  the world for more than 10 s, or too many public renders are already waiting.
- On the hosted entry point, `GET /public/worlds/{world_id}/preview.png` with `revision`,
  `view`, and comma-separated `rotation` returns the committed canonical PNG.
  A missing snapshot, mismatched presentation, or world that is not explicitly public returns
  `404`. `POST /public/worlds/{world_id}/warm` requires an explicitly public world and returns
  `202`; it is a best-effort hint and may be a no-op while another warm is active or the shared
  cooldown is active.
- `POST /public/worlds/{world_id}/step` with `{"revision": str}`, the revision the viewer is showing: advances
  the world by 10,000 years and returns `{"world": {...}, "computed": bool, "steps_remaining"}`.
  Only a request that runs the step (`computed: true`) uses up allowance, and the response then
  sets the updated `mb_guest` cookie. When `revision` is stale, or another guest's step is
  already running, the request gets the resulting world without computing. A request refused
  as busy waits up to 60 s for the owner's step to land and shares it (`computed: false`)
  rather than failing: viewers asking for the same advance get one result however it was
  computed (#653). `429` when a
  computation is needed but the allowance is spent, `503` while the owner is using the world
  past that window,
  `404` for a world that is not public under the visibility rule above, unknown, or still-empty.

## Lesson routes

Open to everyone, like the public viewer routes, and handled apart from the world registry:
a lesson world is loaded from a save on the server, never stepped, never listed and never
counted toward `MANTLE_BLOOM_MAX_WORLDS`.

- `GET /public/lessons/sea-level?level=<metres>`: the ETOPO Earth map with the sea at `level` metres
  and the land area at that level, as `{"sea_level_m", "land_area_km2", "image_base64"}`. The level is
  clamped to -150..250 m and snapped to the nearest 10 m, so only 41 maps exist and each is rendered
  once, then served from memory (`Cache-Control: public, max-age=3600`). The map is 1100 x 611 Eckert IV,
  the elevation view. The answer depends only on `level`: nothing is kept per student. `400` for a
  non-finite level, `422` for a non-number, `503` when the lesson save is not on the server, and on the
  hosted entry point `429` past 60 requests in 10 seconds from one client.
- `GET /public/lessons/floating-crust` takes no parameters. One cacheable response contains
  `distance_km` (4 km spacing, zero at the original summit, positive toward the sea),
  `marker_km` (52) and five `frames`. Each frame gives `removed_m` at the summit (0 to 1,000 in
  250 m steps), parallel profiles `surface_m` above fixed sea level and `base_rise_m` relative
  to the initial crustal base (positive up), and `shore_km`, the dry and wet distances bracketing
  the sea edge or null if absent. These are independent equilibria with no elapsed time.
  The hosted process rate-limits requests before forwarding to the worker.
- `GET /public/lessons/river?change=<metres>`: one river on a young mountain range after the ground around its
  outlet sinks (negative) or rises (positive) by `change` metres at the middle of a round, gentle bowl or dome 250 km
  in radius, centred on the outlet at the map edge (so half of it is off the map). The reply is
  `{"change_m", "step_years", "distance_km", "frames", "lake_depth_m", "carve_along", "lake_along", "images", "cut_overlays"}`.
  `frames[k][i]` is the bed height (m above the lesson's sea level, 400 m below the outlet's starting height)
  `distance_km[i]` upstream of the outlet after `k` steps of 50,000 years (20 steps, a million years); `frames[0]` is before the change.
  `carve_along[i]` is how far the bowl or dome moved the ground under cell `i`. `lake_depth_m[k]` is the deepest
  standing water on the river's cells and `lake_along[k][i]` the depth on each cell. `images[k]` is the range after
  `k` steps as a base64 JPEG (500 x 500, river flowing down to its outlet at the bottom, in the `/range` natural
  view): the followed river yellow from its head and red from the first stretch that has cut or gone under the sea down to its
  outlet, the sea (ground below sea level) dark blue. `cut_overlays[k]` is a transparent base64 PNG of the same size tinting the other land that has cut lower in
  the same sense (orange), for the page to lay over the map or hide. The range is the fixed seed 22 after 200,000 years of collision. The change is clamped to -500..300 m
  and snapped to 100 m, so nine runs exist, each computed once (the range is built in memory from a fixed seed; no
  save is needed) and cached.
  Same errors and rate limit as the sea-level route; `503` if the Rust extension is not built.
- `GET /public/lessons/glacier?temp=<deg_c>`: a 2D valley glacier (`GlacierCrop2D` in `range_glacier.py`) on a fixed-seed
  1 km mountain range (seed 22, 300,000 years of collision at latitude 48 deg, spun up to steady state at
  0 deg C offset) after a step temperature change `temp` (-4..+4 deg C, snapped to 1 deg C, so nine runs
  exist and are cached). The reply is
  `{"temp_offset_c", "step_years", "distance_km", "bed_m", "snowline_m", "baseline_snowline_m", "ice_frames", "length_km", "crop_n", "crop_z_b64", "crop_rain_b64", "crop_ice_frames_b64"}`.
  `ice_frames[k][i]` is the ice thickness (m) along the valley (`distance_km[i]` from the headwall, bed
  height `bed_m[i]`) after `k` steps of 25 model years (20 steps, 500 years; `k=0` is before the change).
  `length_km[k]` is the glacier length at step `k`, and `crop_z_b64` / `crop_rain_b64` / `crop_ice_frames_b64`
  are base64 little-endian arrays (`float32` metres, `float32` m/yr, and `uint16` decimetres) on the `crop_n × crop_n`
  grid for 3D mesh rendering. Same errors and rate limit as the river route.
- `POST /public/lessons/glacier/custom`: runs the 2D glacier solver on a student-drawn 40-point
  mountain profile (`{"bed_m": [...], "temp_offset_c": <deg_c>}`, `bed_m` clamped to `0..5000` m and
  `temp_offset_c` snapped to `-4..+4` C), returning the same time-series fields and `crop_*` arrays.

- `GET /public/lessons/rain-shadow?wind_from=<bearing>`: the rain on one mountain range under a wind that crosses it.
  `wind_from` is any compass bearing, snapped to `180` or `0` (a tie goes to `180`), so two answers exist. The range is the
  fixed seed 22 after 40 steps of 20,000 years (about 4.2 km at the crest), built in memory (no save) and never stepped
  again: the wind only moves the rain, computed by `range_climate.precipitation`, the call the range model makes each step.
  The picture is the same for both winds and is never turned, so a student does not have to rotate it in their head: the
  range runs up and down it, `180` blows toward its right and `0` toward its left, and the page shows the wind with arrows,
  not words. The reply is
  `{"wind_from_deg", "distance_km", "height_m", "rain_mm_per_yr", "upwind_mm_per_yr", "lee_mm_per_yr", "upwind_side", "rain_ramp", "image_base64", "relief_base64"}`.
  The first four arrays are the crest transect: every column is lined up on its own crest, then ground height and rain
  are averaged at each distance from it, `-200` to `200` km in 4 km steps, negative to the left of the crest in the picture.
  `upwind_side` (`"left"` or `"right"`) is the side the wind arrives from, and `upwind_mm_per_yr` and `lee_mm_per_yr` are the
  mean rain 20 to 100 km upwind and downwind of the crest (about 2,900 and 400 to 600 mm/yr, so the lee side gets about a
  fifth). `image_base64` is a 500 x 500 JPEG of the rain over shaded relief with the crest as a white line; `relief_base64`
  is the same view in grey with no rain, for the steps before the student has seen it; `rain_ramp` lists the
  `{mm_per_yr, rgb}` colour stops the map uses, so a chart legend can match it. Same errors and rate limit as the river route.
- `GET /public/lessons/rain-shadow/sandbox?terrain=<digits>&wind_from=<bearing>`: the model's rain on a range the student
  drew. `terrain` is exactly 1,600 digits, a 40 x 40 grid of height levels `0` to `9` (500 m each, plus a 200 m base), the
  picture's top row first; `wind_from` is a compass bearing snapped to the nearest 45 degrees. The grid is smoothed onto
  the range model's 4 km climate grid and `range_climate.precipitation` is run on it, so nothing is stored or shared and
  the answer depends only on the request (a few milliseconds, so it is not cached on the server). The reply is
  `{"wind_from_deg", "rain_ramp", "image_base64", "driest_mm_per_yr", "wettest_mm_per_yr"}`, the image a 250 x 250 JPEG with
  north at the top, as drawn. `400` for a terrain that is not exactly 1,600 digits or a non-finite wind, `422` for a missing
  or non-number parameter; on the hosted entry point the same `429` limit as the other lesson routes, and `503` if the Rust
  extension is not built.

- `GET /public/lessons/watershed`: the watershed lesson's regional mountain range (#1223), built in memory from seed 22
  (500 × 500 grid, 2 km cells, 40 steps of 20,000 years) and solved on the final frozen terrain with
  `MountainRange.water_year()` at 50, 100, 150 and 200% rainfall. Returns
  `{"n", "dx_km", "rain_stops", "maps", "stage_maps", "flow_dir_b64", "guided_outlets"}`, where `maps` holds four north-up base64
  JPEGs, `stage_maps` holds progressive `dry`, `rain`, `lakes`, and `snow` JPEGs for the Step 3 builder, `flow_dir_b64` is the `uint8` D8 flow-direction grid (8 = edge/outlet), and `guided_outlets` bundles the
  three disjoint guided basins (`icy`, `lakes`, `dry`) so the guided wizard loads in one request. Same `429` rate limit
  and `503` (missing Rust extension) as the other `/range` lessons.
- `GET /public/lessons/watershed/basin?east=<km>&north=<km>`: resolves a point on the 1,000 km × 1,000 km watershed map
  to that exact eligible river cell (interior, non-lake, ≥ 50 m³/s at 100% rainfall, closing within `1e-6` at all four
  rainfalls) or the nearest river cell within 25 km. Returns `{"outlet", "reason", "overlay_base64", "budgets"}`, where
  `reason` is `"no_river"` when no river lies within 25 km or `"ice"` when the snapped cell fails closure due to
  glacier ice flux. `overlay_base64` is a north-up transparent PNG highlighting the watershed and divide, and `budgets`
  keys annual flows (`rain_km3_yr`, `snow_km3_yr`, `precip_km3_yr`, `evap_km3_yr`, `river_km3_yr`, `river_m3_s`) and
  stored water (`lake_km3`, `glacier_water_km3`) by rainfall percentage. Explore results are cached in a 64-entry LRU
  keyed by snapped cell. `400` for non-finite coordinates, `422` for missing/non-numeric parameters.

- `GET /public/lessons/water?sunlight=<percent>`: the water lesson's prepared answer (#1220): each reservoir's stored
  volume and the water leaving it, at the change in the sun's strength nearest `sunlight` among five prepared stops
  (`-4`, `-2`, `0`, `2`, `4` percent; clamped, a tie goes to the stop nearer today's sunlight; default `0`). The answer
  is read from the committed `backend/app/data/water_lesson.json` (see [lessons](lessons.md#prepared-engine-scenarios)),
  made offline by `bin/debug/build_water_lesson.py`; **no simulation runs**, and the hosted entry point answers it
  itself without waking the worker. The reply is
  `{"dataset": {"id", "schema_version", "engine_revision", "prepared": {"date"}, "fingerprint"}, "control", "interval",
  "sunlight", "reservoirs": [...], "not_modelled": [...]}`. `control` gives the unit, the allowed stops, the default and the
  guided target; `interval` the hydrology years, spin-up and longer check interval and how the atmosphere and ocean are
  measured (the ocean's volume is held fixed). `reservoirs` lists `atmosphere`, `ocean`, `rivers`, `lakes`, `ice` in that
  order, each `{"key", "stock_m3", "annual_outflow_m3", "components_m3_per_year", "status", "reason", "residence_years",
  "longer_residence_years", "storage_change_fraction", "interval_years", "notes"}`. Quantities are unrounded cubic metres
  and cubic metres per year; the page derives the quotient itself. `status` is `qualified` only where the fixed rules
  allow a residence time; any other status (`still_filling`, `still_draining`, `interval_sensitive`, `empty`,
  `no_outflow`, `unavailable`) has `residence_years: null` and a `reason` code. `not_modelled` names the water stores the
  engine does not track. A single answer is about 3 KiB and sent with `Cache-Control: public, max-age=3600`. `400` for a
  non-finite `sunlight`, `422` for a non-number; on the hosted entry point `429` past the lesson limit (checked before the
  dataset is read); `503` if the dataset is missing, unreadable or fails validation (nothing else is affected).
  `planet` (default `earth`) names the prepared planet; the reply carries it as `planet`, and an unknown name is `400`
  (checked before the limiter and the file).

- `GET /public/lessons/water/map?planet=<name>`: the same lesson's prepared map (#1220, schema version 2): a half-degree
  class raster of the settled planet (ocean, land, ice, one class per listed lake), the 250 largest lakes with their
  volume and depth plus the total of the rest, ice and ocean totals, the 30 largest rivers as line segments in tenths of a
  degree, and each river's mouth discharge at every prepared sunlight stop. The reply is
  `{"dataset": {...as above}, "planet", "map": {"version", "cols", "row_count", "rows", "lakes", "other_lakes_km3", "ice",
  "ocean", "rivers", "river_flow_m3_s"}}`; its `dataset.fingerprint` is the numbers route's, so a client can refuse a map from
  another dataset than its numbers. About 84 KB (27 KB gzip), validated by the standard-library
  `lesson_water_map_format.check_map` before it is served, with the numbers route's limiter and
  `Cache-Control: public, max-age=3600`. **No simulation runs.** `400` for an unknown `planet`, `429` past the lesson limit,
  `503` as for the numbers route.

- `GET /public/lessons/ice-sea` returns both [prepared CO₂ runs](lessons.md#ice-and-sea-level)
  in one response. It accepts no query parameters. The reply contains `revision`, `prepared` (UTC date),
  `node_density`, `map_change_m` (ice change threshold in metres of water) and `runs`. Each of `runs["400"]` and `runs["800"]` specifies the held climate's
  `mean_c` and 11 `points`, from model year 0 to 1,000 in 100-year steps. Each point has `year`,
  absolute `level_m`, glacier water equivalent `ice_km3`, `other_km3` (counted lake water, lake ice and
  rivers), liquid `ocean_km3` and a `map`. Decode the map from base64. Each byte packs a class in
  the top four bits and a repeat count minus one in the lower four. Expand to 720 × 360 cells
  in row order from the northwest, starting at longitude −180°. Classes 0–4 denote ocean, land,
  glacier ice, lake and river. Add 5 for ice gain or 10 for ice loss. Taking the class modulo 5
  recovers the surface at that year. Both worlds share the opening map.
  Subtract the common opening level for movement, or the 400 ppm level
  at the same year for the paired difference. Local and hosted servers return `400` for parameters,
  `429` past 60 requests per client in 10 seconds and `503` for unavailable or invalid data.
  Successful responses use `Cache-Control: public, max-age=3600`. No simulation runs.

- `GET /public/lessons/melting`: the melting lesson's prepared dataset (#1219), returned whole: the planet's picture name
  and checksum, the lesson's own guide depths, and the sites of each kind with their true-scale cross-sections (depths in
  km below sea level). At most 64 KB, `Cache-Control: public, max-age=3600`, no simulation. `429` past the lesson limit
  (checked before the file is read), `503` if the file is missing, unreadable or fails validation (this route only).

## World registry routes

World identity and management metadata live outside the pickled `World` (#563),
so saves carry no registry information except the record's display name, stamped into
the v5 manifest for `POST /worlds/import` to restore (#652):

- `GET /worlds` returns every record visible to the caller, including worlds
  currently on disk. It includes metadata, run state and the summary when populated.
  The admin sees all owners. Other users see only their own records.
- `GET /worlds/suggest-name` returns `{"name"}`: an unused exoplanet-style pick
  for the Generate World dialog to offer up front (advisory only; duplicate
  display names are allowed).
- `POST /worlds` with `{"name"?, "is_public"?}` creates an empty record
  (`201`); the record holds no world until Generate or Load populates it. An
  omitted name defaults to an exoplanet-style pick (a star name plus a lowercase
  discovery letter, `c`/`d`/`e` weighted more, #597).
  World IDs are server-generated UUIDs. The server returns `409` at
  `MANTLE_BLOOM_MAX_WORLDS` records per owner (default 4). The admin's allowance
  counts unowned records.
- `PATCH /worlds/{world_id}` renames (`{"name"}`), changes visibility
  (`{"is_public"}`), sets or clears the one `/view` default (`{"is_default"}`,
  #755: setting it also makes the world public, and clears the flag on every
  other world), or changes the shared `/view` presentation
  (`{"viewer_view": "elevation"|"biome"|"combined"}`,
  `{"viewer_rotation": [9 finite floats]}`; `400` for anything else).
  Only the admin can send `is_default`. If an admin has made a paid user's world the global
  default, that owner clearing `is_public` also clears the default flag as part of visibility
  handling.
- `DELETE /worlds/{world_id}` removes the world's record and checkpoint. `409`
  while its run loop is on, or while a generate, step, or animation is in progress
  on it or while a request holds the world for use.

A request that needs world data loads it on demand. Generation, import and
loading share a process-wide active limit of `MANTLE_BLOOM_MAX_WORLDS`. If no
idle world can safely leave memory, the API returns `503` before starting the
operation. Wait for work to finish or stop a running world and retry. Without
checkpoint storage, freeing a slot requires deleting a world. See
[hosting](hosting.md#idle-worker-and-memory) for restart behavior.

## `POST /worlds/{world_id}/generate`

Request body:

```json
{
  "seed": 1,
  "cratons_first": true,
  "synthetic_relief": false,
  "surface": "quad",
  "num_plates": null,
  "continental_fraction": 0.7,
  "land_fraction": 0.29,
  "keep_land_off_poles": false,
  "axial_tilt_deg": 23.5,
  "planet_radius_km": 6371.0,
  "surface_gravity_m_s2": 9.81,
  "atmosphere_pressure_bar": 1.01325,
  "greenhouse_optical_depth": 0.62,
  "water_inventory_multiplier": 1.0,
  "solar_multiplier": 1.0,
  "star_temperature_k": 5772.0,
  "obliquity_wobble_deg": 0.0,
  "obliquity_wobble_period_years": 41000.0,
  "moon_count": 1,
  "moon_size_earth_moons": 1.0,
  "moon_distance_km": 384400.0,
  "moon_wobble_coupling": 0.0,
  "day_length_hours": 23.9345,
  "year_length_earth_years": 1.0,
  "eccentricity": 0.0,
  "perihelion_longitude_deg": 282.9,
  "num_mantle_centers": 8,
  "node_density": 4.0,
  "initial_soil_maturity": 0.0,
  "climate_density": 4.0,
  "ocean_nside": 16,
  "fluid_density": 2.0,
  "name": null,
  "is_public": null
}
```

All fields optional. `num_plates` defaults to `null` -- omit it (or check the frontend's
"Auto" box, the default) to let the world tile itself into a plausible plate count from
`seed` alone (`plates.MIN_AUTO_PLATES` to `plates.MAX_AUTO_PLATES`, the same range the UI's
own plate-count slider covers when "Auto" is unchecked, see
[simulation-model/making-and-tuning.md#initial-plate-generation](simulation-model/making-and-tuning.md)),
or pass an explicit count to override it. `continental_fraction` and `land_fraction` are the
UI's two generation sliders (0 to 1, defaulting in the frontend to
`plates.DEFAULT_CONTINENTAL_FRACTION = 0.70` and `plates.DEFAULT_LAND_FRACTION = 0.29`);
both optional, each falling back to its own default behavior when omitted (an independent
per-plate coin flip for crust type, a fixed elevation floor for land). `continental_fraction`
is a share of plates on today's plates-first worlds and a share of the surface on
cratons-first ones (`plates.CONTINENTAL_AREA_FRACTION = 0.5` when omitted; the requested
share is bounded to 0.05–0.9), a layout
selected by `cratons_first` -- see
[simulation-model/making-and-tuning.md#initial-plate-generation](simulation-model/making-and-tuning.md).
Explicit `num_plates` values must be 1–64, and `num_mantle_centers` must be 0–64; values
outside those bounds return `400` before generation starts. The UI's manual plate slider is
8–40.
`cratons_first` selects random-world terrain generation. By default, continental cratons are
laid out before plates and relief is generated from that layout
(`continent_layout.CRATONS_FIRST_DEFAULT = True`). Pass false for the plate-first layout.
Sketches and premade worlds ignore this choice.
`synthetic_relief` applies only to a cratons-first layout: when true, continental relief and
coastlines come from a synthetic tectonic history (sutures between cratons, cordilleras on
leading margins, interior terrain types), backed by crustal thickness; when false or omitted,
the cratons-first relief is generated as before (omission follows
`synthetic_relief.SYNTHETIC_RELIEF_DEFAULT`). `groundwater_share` (optional, `0`–`1`) sets the new
world's groundwater bypass share (see `/world/controls`; it takes effect once generation has
finished, so the basin fill sees the full runoff; omitted gives
`groundwater.GROUNDWATER_SHARE_DEFAULT = 0.6`); every generated world also starts with
`lake_sediment_capture` on. `basin_fill` (optional boolean, default on) fills closed basins that
would overflow at the end of generation; it applies only when `cratons_first` and
`synthetic_relief` both apply, and exists for diagnostics (no UI). `name` and `is_public` are the Generate
World dialog's name field and Public checkbox: applied to the record being generated
into (a null name keeps the record's name). See
[simulation-model/making-and-tuning.md#synthetic-relief](simulation-model/making-and-tuning.md).
`keep_land_off_poles` is the Advanced-settings option for Random worlds. When true, the
backend rigidly reorients the generated geography to keep initial land nodes outside 10° caps
around both poles when possible. If no such orientation exists, it samples candidate axes and
chooses one with the fewest land nodes in the caps. It preserves the geography and land
fraction; sketches and premade worlds ignore it.
`axial_tilt_deg` is the UI's third generation slider (degrees), defaulting to
`world.DEFAULT_AXIAL_TILT_DEG = 23.5` (Earth's real tilt) -- doesn't affect plate generation,
only `climate.py`'s insolation on future renders (see
[simulation-model/wind-and-rain.md](simulation-model/wind-and-rain.md)), which is why it's stored on
`World` rather than consumed once here. The RFC 0025 planet fields use Earth defaults and the live `solar_multiplier` range is now 0.25–2.0 (previously any nonnegative value). The
inclusive ranges in `planet.FIELD_BOUNDS`: radius 0.4–2.5 R⊕, surface gravity
0.2–3.0 g, pressure 0.05–10 bar, greenhouse optical depth 0–2, water multiplier
0–5 (0 is a dry world), solar multiplier 0.25–2, star temperature 2500–15000 K, wobble amplitude
0–30°, wobble period 1,000–1,000,000 Earth yr, moon count 0–4, moon radius 0–2 lunar radii,
shared centre-to-centre distance 192,200–768,800 km (default 384,400), dimensionless
moon influence on wobble 0–1 (default 0, off), sidereal day 4–240 h,
year length 0.1–20 Earth years, orbital eccentricity 0–0.2, and perihelion longitude
0–360° (measured from the northern spring equinox; flux ratios are relative to semi-major-axis
flux). Invalid/non-finite values return `400` before generation. `num_mantle_centers` defaults to
`world.DEFAULT_MANTLE_CENTERS = 8`. `node_density` is the UI's "point density" choice
(`plates.NODE_DENSITY_CHOICES = (0.5, 1.0, 2.0, 4.0)`, defaults to
`plates.DEFAULT_NODE_DENSITY = 4.0`) -- `400` if it isn't one of those four values; `2.0` is
a lower-resolution middle ground (half the default), `0.5` the coarsest, fastest option.
`initial_soil_maturity` is the UI's
fifth generation slider (0 to 1, defaults to `0.0` -- a fully barren starting world, no soil
on any land node) -- a one-time seed for `soil_depth`/`soil_mineral_content`/
`soil_organic_content` (see
[simulation-model/lakes-and-rivers.md#resources-and-soil](simulation-model/biomes-resources-soil.md)), not
stored on `World` afterward. `climate_density` is the UI's "climate & biome resolution"
choice (`climate.CLIMATE_DENSITY_CHOICES = (0.5, 1.0, 2.0, 4.0)`, defaults to
`climate.DEFAULT_CLIMATE_DENSITY = 4.0`) -- `400` if it isn't one of those four values.
Scales `climate.py`'s own simulation grid (and, scaled the same way, the Biome/Combined/
Resources/Soil-Quality views' own finer render grid) in *each* dimension -- the default `4.0`
quadruples it (16x the reference cell count), for the sharpest climate/biome maps; `0.5`
halves it, for a coarser but faster grid -- stored on `World` (unlike `initial_soil_maturity`)
since every future step/render
reads it again, same reasoning `node_density`'s own storage gives (see
[simulation-model/wind-and-rain.md](simulation-model/wind-and-rain.md)). `ocean_nside` is the UI's "ocean solver resolution"
choice (`ocean.CLIMATE_OCEAN_NSIDE_CHOICES = (16, 32)`, defaults to
`ocean.CLIMATE_OCEAN_NSIDE = 16`) -- `400` if it isn't one of those two values. It selects
the HEALPix nside the climate ocean solver runs on and is stored on `World` for future
solves; 16 is the calibrated default and is smoothly interpolated onto the climate grid,
while 32 matches the moisture solve grid for finer ocean detail at a higher solve cost
(#1383). For compatibility, generation accepts and stores `fluid_density` values `0.5`, `1.0`,
and `2.0`. Climate physics and rendering use `climate_density`.
Replaces whatever world previously existed.

`sketch` (the Generate World dialog's "Premade worlds" tab) is optional and omitted by the
"Random" tab entirely -- `{"image_base64": "<a PNG>"}`, an outline sketch (see
[simulation-model/making-and-tuning.md#outline-sketches](simulation-model/making-and-tuning.md) for the ink convention and
what it changes). When present, land/sea for continental crust comes from this image instead
of noise (`land_fraction` above is then ignored), and plate sites/boundaries are fit to its
landmasses and open ocean rather than scattered at random. `400` if the bytes aren't a
decodable image.

The Pangaea preset (`"premade_world_id": "pangaea"`) still requires a decodable
`sketch`. The server takes the coastline and plate boundaries from its bundled
[200 Ma reconstruction](simulation-model/making-and-tuning.md#pangaea-at-200-ma).
Changing the preview image has no effect on this preset.

For `premade_world_id: "earth"`, the server checks for
[`earth-etopo-v3.bloom`](../analysis/issue1317/README.md) in the standard local
saves directory, then `earth-etopo-v2.bloom`. A nonempty `MANTLE_BLOOM_EARTH_SAVE`
replaces both lookup paths. If no file exists, Earth uses the built-in generation
path. A file that exists but fails to load returns a stream error. Loading a
prepared Earth keeps its seed and resolution and honours the requested glacier
march setting.

`paint` (the "Human-made" tab, #1161) is optional -- `{"image_base64": "<a PNG, JPEG or
WebP>", "cratons": true}`, a painted map: blue water, any other color land, brown land
mountains. When present every node is land exactly where the painting is, and plates are laid
over the painted continents (see
[simulation-model/making-and-tuning.md#painted-worlds](simulation-model/making-and-tuning.md)).
`cratons` (default true) seeds the continents' deep interiors as starting cratons.
`plates` (optional) draws the plates: `{"image_base64": "<label map PNG>", "plates":
[{"crust": "auto", "motion": {"lat_deg": 0, "lon_deg": -90, "east_cm_per_yr": 4,
"north_cm_per_yr": 0}}, ...]}`. The label map is a 1440 x 720 PNG whose red channel is each
pixel's index into `plates` (2 to 64 of them). `crust` is `"auto"`, `"continental"` or
`"oceanic"`; `motion` (optional) is the plate's velocity at one point on it, with finite values
and at most 15 cm/yr, which the mantle is fitted to. `400` (`invalid plates`) for anything else.
`land_fraction`, `continental_fraction`, `voronoi_points`, `cratons_first`'s layout,
`synthetic_relief` and `keep_land_off_poles` don't apply. `400` if the bytes aren't a
decodable image, or if `sketch` or `premade_world_id` is also given.

Response: a summary --

```json
{
  "seed": 1,
  "elapsed_years": 0.0,
  "num_plates": 13,
  "surface": "quad",
  "events": [{ "elapsed_years": 0.0, "message": "World generated with 13 plates (4 continental)." }],
  "replay_logs": []
}
```

`surface` is always `"quad"` (plates are sparse adaptive quad patches), except that a loaded
save with no plates reports `"empty"`.

The summary arrives as the final line of a newline-delimited JSON stream
(`application/x-ndjson`): `{"type": "progress", "fraction": f, "phase": label, "group": g}` each
time the work enters a new user-visible phase ("Laying out continents and mountain belts",
"Dividing the sphere into plates", ... -- shown in the app's run overlay, #629, #801).
`group` is `"<bar>/<group>"`, e.g. `"Building world/Laying out the planet"`, and `fraction` is the
share of the typical run's time already finished (never decreasing, below 1 until the end).
Labels come from the spans inside the work (see [architecture.md#trace-spans](architecture.md#trace-spans)),
so they appear when the work starts. A run with no spans keeps the generator's own
`{"type": "progress", "fraction": f, "phase": label}` lines without `group`. An overdue-gated
`{"type": "heartbeat", "fraction": f}` tick fires wherever a slow sub-phase runs with no other
output (#611), then the summary above as `{"type": "done", ...}`.

`events` is the *entire* current event log (capped at `world.MAX_EVENT_LOG_LENGTH = 200`
entries, oldest dropped first), not just what changed this call -- simplest for the frontend,
which just replaces its displayed console with it on every response, and small enough not to
matter on the wire. See
[simulation-model/plates.md](simulation-model/plates.md) for what generates
an event (merges, plates disappearing, splits, a plate fragmenting into disconnected
landmasses or shedding stranded nodes -- a collision merely starting is deliberately not
logged) and how each one is worded.

`replay_logs` lists the records this server process's replay log wrote, in the same
`{elapsed_years, message}` shape (newest 50; empty unless `MANTLE_BLOOM_REPLAY_LOG_DIR` is
set, see [`GET /worlds/{world_id}/replay-logs`](#get-worldreplay-logs)). They aren't world state, so they
stay out of `events` and out of saves.

## `POST /worlds/paint/import`

Converts an image from another program to a painted map for the "Human-made" tab's painter
(#1161). Request: `{"image_base64": "<a PNG, JPEG or WebP>"}`. A region counts only if it is
wider than thin strokes (it survives an opening 1/90 of the image height across). When a blue
region (blue leading red and green) covers at least 1% of the image, blue is water and every
other color land, brown land mountains. Otherwise, when a filled colored region covers at least
1%, near-white is water and the rest land. Otherwise the image is read as an outline sketch, a
dark coastline or silhouette on a light background, flood-filled from the corners as sea. Response:
`{"image_base64": "<PNG>"}`, the map stretched onto the 1440 x 720 paint grid in the
painter's colors. `400` if the bytes aren't a PNG, JPEG or WebP image. Gated like the other
world routes. See
[simulation-model/making-and-tuning.md#painted-worlds](simulation-model/making-and-tuning.md).

## `POST /worlds/paint/plates`

Suggested plate boundaries for a painted map, for the painter's Plates step (#1161): the plates
generation would lay over it without drawn plates (`painted_world.suggest_plate_boundaries`).
Request: `{"image_base64": "<painted map>", "seed": 0, "num_plates": null, "node_density":
1.0}`, the generation inputs that decide the layout. Response: `{"image_base64": "<PNG>"}`,
white lines 3 px wide on transparent on the 1440 x 720 paint grid; a flood fill between them
gives the plates back. `400` for an invalid map, an unknown `node_density`, a `num_plates`
out of range or a negative `seed`. Gated like the other world routes.

## `POST /worlds/{world_id}/step`

Request body:

```json
{ "years": 2000000 }
```

Advances the world by `years`. With climate and biomes enabled, the annual climate
fields drive erosion and hydrology. See [the simulation model](simulation-model.md).
Returns the same summary
shape as `/worlds/{world_id}/generate`, with `events` reflecting anything logged up through this step.
`400` for a `years` that isn't positive, finite, and at most `main.MAX_STEP_YEARS`
(100 Myr, #557), `404` if no world has been generated yet.

Like generate, the response streams newline-delimited JSON: `{"type": "progress",
"fraction": f, "phase": label, "group": g}` each time the step enters a new user-visible phase
("Solving mantle flow and plate motion", "Updating faults", "Resolving rivers and lakes", ... --
shown in the app's run overlay, #629, #801), with `group` such as `"Stepping/Moving plates"`; an
overdue-gated `{"type": "heartbeat", "fraction": f}` tick at the slow tail's sub-boundaries (#611),
then the summary as `{"type": "done", ...}`.

## `POST /worlds/{world_id}/run`, `GET /worlds/{world_id}/run`

Play and Stop (#375, see [architecture.md#run-and-checkpoint](architecture.md#run-and-checkpoint)).

```json
{ "running": true, "step_years": 100000 }
```

`running: true` has the server step the world by `step_years` repeatedly, pausing 0.4 s
between steps, until a `running: false` request (or a failed step) stops it. Omit
`step_years` to keep the current size; changing it while running applies from the next step.
Stop takes effect before the next step; a step already under way finishes. The status
survives a restart when checkpointing is configured. A downgraded owner gets `403` on Stop
but their existing Play session continues and can resume after restart; only an admin or an
owner whose paid access has returned can stop it. `400` for a `step_years` that isn't a
positive number, `404` for `running: true` with no world, `500` if the status took effect but
couldn't be saved to the checkpoint (it's retried with the next world checkpoint; until then a
restart would go back to the previously saved status). `step_years` gets the same validation as
`/worlds/{world_id}/step`'s `years` (`400` unless positive, finite, and at most 100 Myr, #557).

Both return:

```json
{ "running": true, "step_years": 100000.0, "stepping": false, "error": null, "run_version": 14,
  "phase": { "label": "Updating faults", "group": "Stepping/Moving plates", "fraction": 0.22 },
  "world": { "revision": "3f9a1c2e-12", "seed": 0, "elapsed_years": 1200000.0 },
  "animation": null }
```

`animation` is `null` when no background animation is active or waiting to be collected; otherwise
it summarizes the world's `AnimationJob` (`job_id`, `active`, `stopping`, `frame`, `total`,
`unbounded`, `elapsed_years`, `seconds_per_step`, `has_result`, `stopped_early`, `error`,
`projection`, `view`) so a refreshed tab can reconnect via `GET /worlds/{world_id}/animate/stream` (#1033).

`phase` is the user-visible phase of the step under way, or `null` between steps (#801). It does
not move `run_version`: a phase change must not wake every viewer's long poll, so the app reads
it with a plain `GET` about every 1.5 s while a world is playing.

`stepping` is true while the loop is taking a step; it can stay true just after Stop, until
the step under way lands. `error` says why the run last stopped on its own (a step raised, or
there was no world), and clears on the next `POST`. `run_version` moves on every change to the
status or `error`, and when a step finishes after Stop. `world` is `null` before one exists.

`GET /worlds/{world_id}/run?after=<revision>&run_version=<n>` is a long poll like `/public/worlds/{world_id}/world`'s: it
answers when the revision moves past `after` or the run state moves past `run_version` (so a
tab sees Stop pressed in another one), or after 25 s. Without `run_version`, only the revision
counts.

## `GET /worlds/{world_id}/replay-logs`

The records the server's replay log has on disk, newest first (#442, see
[architecture.md#replay-log](architecture.md#replay-log)). Behind the `/worlds/{world_id}/*` guard like
every world route.

```json
{ "enabled": true, "directory": "/Users/me/.mantle-bloom/replay-logs/8442",
  "records": [{ "name": "20261021T044502.881373Z-seed42-4.00myr-craton_step_loss",
                "path": "/Users/me/.mantle-bloom/replay-logs/8442/20261021T044502.881373Z-seed42-4.00myr-craton_step_loss",
                "triggers": ["craton_step_loss"], "seed": 42, "elapsed_years_before": 4000000.0,
                "step_years": 1000000.0, "recorded_at": "2026-10-21T04:45:02.881373+00:00" }] }
```

Without `MANTLE_BLOOM_REPLAY_LOG_DIR`: `{"enabled": false, "directory": null, "records": []}`.
[debugging/replay-logs.md](debugging/replay-logs.md) covers replaying a record.

## `GET /worlds/{world_id}/save`

The "File > Save World" download -- the *entire* current world (every plate surface, mantle
field, caches, event log -- see [architecture.md#world-state](architecture.md#world-state))
serialized as a single opaque `application/octet-stream` file (`Content-Disposition:
attachment`, named `*.bloom`), not JSON (see `backend/app/persistence.py`). The file is a v5
zip of `.npy` arrays plus a JSON manifest that declares the world's plate surface (`quad`,
or `empty` with no plates) and carries the record's display name, so a later import
restores it (`POST /worlds/import` below; see [save-compatibility.md](save-compatibility.md#7-multi-world-registry-metadata-563)).
Arrays load with `allow_pickle=False`, so unlike a pickle a
v5 save carries no code. It is not a stable interchange
format (contrast with `/worlds/{world_id}/export_hexgrid` below): encoding by class identity ties it to
the code. [save-compatibility.md](save-compatibility.md) lists which older saves this build
reads and how line-backed saves move to sparse quads. `404` if no world has been generated
yet.

Upload routes load v5 saves only. A legacy v1-v4 save is a pickle, and unpickling runs code, so
`POST /worlds/import` and `POST /worlds/{world_id}/load` refuse one with `400` before reading
it. Convert old saves offline with `bin/convert_saves.py` (see
[save-compatibility.md](save-compatibility.md)).

## `POST /worlds/import`

The "File > Load World" upload -- the raw bytes of a save file as the request body
(`Content-Type: application/octet-stream`, not JSON). The save becomes a brand-new world
record (`201`, the record JSON): loading never replaces the open planet and works with
no worlds yet (#652). The record name is the `name` query param, else the display name
stamped into the save's manifest at save time, else a fresh generated name.

A resolved name another record already holds is a `409` (unless `allow_duplicate=true`),
with a JSON `detail` carrying the duplicate-name dialog's options: `duplicate_name`,
`existing_world_id`, `same_planet` (equal seeds -- the upload is the same planet at
another date), `uploaded_elapsed_years`, `existing_elapsed_years` (`null` when the
existing record is empty), and `suggested_name` (the first unused `"<name> (1)"`).
`409` at the owner’s record limit and `503` when no active slot is available. The new record is private.

Same spooling, size cap, v5-only rule, and `400` contract as `POST /worlds/{world_id}/load` below.
The optional `name` query parameter is 1–100 characters; an overlong saved manifest name is
also rejected. V5 ZIP and manifest expansion limits are described in
[save-compatibility.md](save-compatibility.md#2-save-format).

## `POST /worlds/{world_id}/load`

A save-file upload that replaces one record's world in place -- the raw bytes of a file
`/worlds/{world_id}/save` previously produced, as the request body
(`Content-Type: application/octet-stream`, not JSON).
Same as `/worlds/{world_id}/generate`, whatever world previously existed is gone. Kept for
scripts and API use; File > Load World imports through `POST /worlds/import` instead.
Returns the same
summary shape `/worlds/{world_id}/generate` does; its `surface` is `"quad"` or `"empty"`.

A line-backed save (written before #251 retired that surface) is converted to sparse quads on
load, one way (see [save-compatibility.md](save-compatibility.md)). The summary's
`surface_conversion` then reports what the conversion changed; it is `null` for a world that
was never converted, and stays with the world through later saves.

`400` with `detail` `"not a v5 .bloom save: ..."` when the body doesn't start with the v5 zip
magic (a legacy pickled save, an empty body, garbage). Otherwise `400` with `detail`
`"invalid or incompatible world file: <reason>"` when the bytes aren't a
readable save (corrupt, truncated, or not a mantle-bloom file) or are in a format version
newer than this build reads (the save envelope or one of its sparse-quad plates). Nothing
falls back to a partial load.

The body streams to a temp file and loads from disk, so a large upload never sits in
RAM twice (as bytes and as a world). Bodies past 512 MB (`MAX_LOAD_WORLD_BYTES` in
`backend/app/main.py`) are refused with `413` while still streaming.

Every other route refuses a body past its own cap with `413`: 4 KiB under `/public/*`,
32 MiB elsewhere (see [architecture](architecture.md#request-body-cap-backendappbody_limitpy)).

`503` while a generation, step or animation is in progress, so a running step can't keep
changing a world that has already been replaced.

## `GET /worlds/{world_id}/controls`, `POST /worlds/{world_id}/controls`

`GET` returns the current controls without recomputing climate, publishing a revision,
or saving the world. While an animation is running on the world, `POST` validates and queues
the requested updates on the server (`"pending": true`) without blocking on the world lock,
`GET` returns the cached snapshot merged with any queued updates, and the animation worker
applies the queued changes after the current frame finishes rendering (closing queue admission
atomically before its final drain so late requests fall through to the normal locked path, #1033).


Request body (all fields optional, independently settable -- the "Controls" window sends
only whichever control the user touched):

```json
{ "sea_level_m": 500.0, "solar_multiplier": 1.1, "ice_age_period_years": 300000, "simulate_plate_movement": true, "simulate_climate_biomes": true, "simulate_glacier_march": true, "lake_step_years": 1000.0, "lake_stop_mode": "resolve", "lake_max_substeps": 20, "glacier_step_years": 250.0, "glacier_stop_mode": "resolve", "glacier_max_substeps": 40, "wind_model": "cfd", "fault_deformation_mode": "fault", "split_method": "great_circle", "atmosphere_pressure_bar": 1.0, "greenhouse_optical_depth": 0.8, "water_inventory_multiplier": 1.2, "star_temperature_k": 5000.0, "obliquity_wobble_deg": 1.2, "obliquity_wobble_period_years": 41000.0, "moon_count": 1, "moon_size_earth_moons": 1.0, "moon_distance_km": 384400.0, "moon_wobble_coupling": 0.0, "day_length_hours": 24.0, "year_length_earth_years": 1.0, "eccentricity": 0.05, "perihelion_longitude_deg": 90.0 }
```

Live-adjusts `World.sea_level_m` (default `0.0`), `World.solar_multiplier` (default `1.0`,
scales `climate.SUNLIGHT` and the `insolation_w_m2` diagnostic), `World.ice_age_period_years` (default `0.0` = disabled; the full
period in years of a glacial↔interglacial temperature cycle -- see
simulation-model/lakes-and-rivers.md#glaciation, negative is clamped to `0`), `World.simulate_plate_movement`,
`World.simulate_climate_biomes` (both default `true`), `World.simulate_glacier_march`
(default `true`; `false` solves the ice once per step and freezes it there -- minutes
cheaper per long step, see simulation-model/lakes-and-rivers.md#glaciation), `World.lake_step_years`
(default `1000.0`, range `50`–`1000` yr), `World.groundwater_share` (default `0.0` = off, range `0`–`1`; the share of each land node's
rain runoff that travels underground past closed basins and lakes and re-enters at the first
node that drains to the sea, global baseflow index 59 ± 7%, Xie et al. 2024; every world keeps
`0` on a loaded save; generation sets it to `0.6`), `World.groundwater_reach_km`
(default `null` = unlimited; send `0` to clear a cap, since `null` means "unchanged"; otherwise a
node farther than this from its emergence node keeps its water),
`World.lake_sediment_capture` (default `false`; `true` makes every lake keep all the sediment
that reaches it; not yet in the UI), `World.lake_stop_mode` (`"resolve"` default: lump
remaining time into one slice once settled; `"exhaust"`: run every slice; `"max"`: stop on
settle or after `World.lake_max_substeps` normal slices and lump the remaining time into one
final slice), `World.lake_max_substeps` (default `20`, `>= 1`), `World.glacier_step_years`
(default `250.0`, range `100`–`1000` yr), `World.glacier_stop_mode` (`"resolve"` by default
holds settled ice when the bed cut is small, `"exhaust"` marches the full step, and
`"max"` also requests a hold after `World.glacier_max_substeps` normal substeps),
`World.glacier_max_substeps` (default `40`, `>= 1`), `World.wind_model`
(`"diagnostic"` default, or `"cfd"` -- a `400` for any other value), and/or
`World.fault_deformation_mode` (`"boundary"` default, or `"fault"` / `"both"`) on the
*current* world
-- no regenerate needed. Unlike `axial_tilt_deg`/`node_density`, these are meant to be tweaked
mid-simulation: every `is_ocean` check in the codebase (`climate.py`, `hydrology.py`,
`bathymetry.py`) keys off `sea_level_m` instead of a bare `elevation <= 0.0`, and
`render_image.py`'s elevation-view hypsometric coloring shifts by it too, so raising sea
level visibly floods the elevation map immediately.

If ice gains snow without a loss to balance it, the solver continues past a requested
hold, including the user limit, until it can balance the flows or the step ends.
In this case both `"resolve"` and `"max"` can take as many substeps as `"exhaust"`.

`simulate_plate_movement`/`simulate_climate_biomes` let the user run just one half of
`world.step_world` -- see that function's own docstring. With `simulate_plate_movement`
`false`, a step skips every plate's `shift`/`deform` (rotation, boundary classification,
elevation deltas, growth/shrink/claim, inline regularization -- see
simulation-model/plates.md), topology changes, and volcanism. With
`simulate_climate_biomes` `false`, a
step skips erosion (and the `climate.compute_climate` call inside it), hydrology,
bathymetry, and resource formation -- by far the most expensive part of a step. Either can
be turned off independently to watch (or speed up) just the other half; `elapsed_years`
always advances regardless of both.

Setting `simulate_climate_biomes` `false` drops the world's climate (see
[Climate availability](#climate-availability-1295)); setting it `true` solves none. Only an edit
to a climate forcing (`sea_level_m`, `solar_multiplier`, `ice_age_period_years`, `wind_model`,
`water_inventory_multiplier` and the RFC 0025 planet fields) on a world whose climate is
available re-solves it at once, and a queued edit follows the same rule when it is applied.
For lunar inputs (count, radius, distance and coupling), only a change in effective tilt
or in tidal ocean mixing (tidal index above 1) triggers this solve. Other edits never solve a climate.

RFC 0025 live planet fields: `atmosphere_pressure_bar`, `greenhouse_optical_depth`,
`water_inventory_multiplier`, `star_temperature_k`, `obliquity_wobble_deg`,
`obliquity_wobble_period_years`, `moon_count`, `moon_size_earth_moons`, `moon_distance_km`,
`moon_wobble_coupling`, `day_length_hours`, `year_length_earth_years`, `eccentricity`,
`perihelion_longitude_deg` and `solar_multiplier` (validated against the same ranges; `400`
otherwise). `planet_radius_km` and `surface_gravity_m_s2` are live too; a gravity
increase that would leave crust or mantle columns over their caps returns `400` without
mutating state. Effective surface
pressure (manual or composition) sets the wind and moisture solvers' air density and column
mass, so `humidity_g_kg` is specific humidity over that column; the same vapour column reads
lower as pressure rises. A live water edit
below the currently trapped ice/lake/river volume returns `400`. `GET` and `POST` also return the
derived diagnostics `planet_mass_earth`, `bulk_density_earth`, `spectral_gain`, `ice_contrast`,
`star_rgb`, `tidal_index`, `tidal_erosion_factor`, `radiative_factor`, `pressure_factor`,
`year_factor_land`, `year_factor_ocean`, `effective_axial_tilt_deg`, `boiling_point_c`,
`year_length_days`, `orbit_mean_flux_factor`, `perihelion_flux_ratio`, `aphelion_flux_ratio`, `earth_ocean_volume_m3`, `ocean_water_volume_m3`,
`liquid_ocean_water_volume_m3`, `trapped_water_volume_m3`, `water_inventory_residual_m3`,
`reference_water_volume_m3`, `earth_ocean_equivalent` and `validity_warnings` (boiling/triple-point,
rotational breakup and implied-density warnings). `liquid_ocean_water_volume_m3` is the measured
connected-ocean volume at the current shoreline, and `water_inventory_residual_m3` is the budget
left unrepresented by that single shoreline (normally zero within solver tolerance). Sunlight
scales the calibrated sea-level temperature through the
fourth-root radiative helper in Kelvin; `insolation_w_m2` remains the linear physical flux.

The [lunar diagnostics](simulation-model/making-and-tuning.md#moons-tides-and-wobble)
include `tidal_range_m` (ideal aligned lunar equilibrium range in metres, hypothetical on
dry worlds), `effective_obliquity_wobble_deg` (amplitude) and
`effective_obliquity_wobble_period_years` (Earth years). The original wobble fields
remain the configured values. `validity_warnings` flags an extrapolated tidal index
above 32, wave saturation from 127, and the phase and model limitations of enabled
coupling. The raw index and range continue to grow after wave saturation.

The controls route accepts and reports the legacy `wind_model` values `"diagnostic"`
and `"cfd"`. Both use the seasonal HEALPix climate.

`fault_deformation_mode` (`"boundary"` default, or `"fault"` / `"both"` -- a `400` for any
other value) picks where plate-boundary deformation is applied: `"boundary"` is the smooth
distance-band thickening at the polygon edge, `"fault"` localises it onto active fault traces
(and scales the fault-relief layer up to compensate), `"both"` runs both. See
simulation-model/lithosphere.md.

`split_method` (`"great_circle"` default, or `"rift_lines"` -- a `400` for any other value)
picks how plates break up: `"great_circle"` cuts along a great circle between mantle-flow
regimes, `"rift_lines"` uses RFC 0018's weak-line damage and rifting algorithm. See
simulation-model/plates.md.

The body also accepts the nineteen **geomorphic-budget tuning multipliers**
(`world.TUNING_MULTIPLIER_FIELDS`): `rain_erosion_multiplier`, `river_erosion_multiplier`,
`wind_erosion_multiplier`, `ocean_erosion_multiplier`, `coastal_leveling_multiplier`,
`glacier_erosion_multiplier`, `seismic_erosion_multiplier`, `river_deposition_multiplier`,
`ocean_deposition_multiplier`, `collision_uplift_multiplier`,
`collision_uplift_reach_multiplier`, `contact_drag_multiplier`,
`craton_drag_multiplier`, `mantle_flow_multiplier` (the static mantle-flow field's amplitude, #998),
`volcanism_multiplier`, `fault_relief_multiplier`,
`plume_multiplier` (plume production rate; `0` thins every scheduled event away, so the
run is a matched plume-off twin -- see RFC 0007), `craton_formation_multiplier` (the
Earth-like craton formation budget; `0` forms no new craton) and
`craton_decratonization_multiplier` (the craton area each plume head strips; `0` strips none,
#1001). Each is a dimensionless scale on
one erosion / deposition / uplift / braking / volcanism / craton process, default `1.0` (== untuned,
bit for bit, except the two craton knobs, whose `1.0` is the #1001 budget rather than the earlier
rule), and a negative value is a `400`. `contact_drag_multiplier` scales the whole RFC 0008
contact brake (not RFC 0011's blocked-contact resistance); `craton_drag_multiplier` scales
only its craton component (#760). `mantle_flow_multiplier` scales the amplitude of the static
mantle-flow field everywhere it is read (`mantle.world_flow_at`: basal drag, rift-line and split fits,
the cross-section); `1.0` is bit-identical to a world saved before the field existed. The body also takes
RFC 0021's force forms `ridge_push_form` (`water_load` or `potential_energy`), `slab_drag_form`
(`isotropic` or `trench_normal`) and `age_force_column` (bool), validated against `torque.RIDGE_PUSH_FORMS`
and `torque.SLAB_DRAG_FORMS` (an unknown value is a `400`); `GET` echoes them. See
[simulation-model/lakes-and-rivers.md#tuning-knobs](simulation-model/making-and-tuning.md) for what each one scales
and measured effect sizes.

Forces an immediate `climate.compute_climate` recompute (stored back onto
`world.climate_cache`) so the very next `/worlds/{world_id}/render` or `/worlds/{world_id}/stats` call reflects the
change without waiting for a step -- `climate_cache` is otherwise only refreshed once per
step by `erosion.py`, and not at all while `simulate_climate_biomes` is `false`. `404` if no
world has been generated yet.

Response echoes back the world's current values for all six controls plus all eighteen tuning
multipliers:

```json
{ "sea_level_m": 500.0, "solar_multiplier": 1.1, "simulate_plate_movement": true, "simulate_climate_biomes": true, "wind_model": "cfd", "fault_deformation_mode": "boundary",
  "rain_erosion_multiplier": 1.0, "river_erosion_multiplier": 1.0, "wind_erosion_multiplier": 1.0, "ocean_erosion_multiplier": 1.0,
  "coastal_leveling_multiplier": 1.0, "glacier_erosion_multiplier": 1.0, "seismic_erosion_multiplier": 1.0, "river_deposition_multiplier": 1.0,
  "ocean_deposition_multiplier": 1.0, "collision_uplift_multiplier": 1.0, "collision_uplift_reach_multiplier": 1.0, "volcanism_multiplier": 1.0 }
```

## Climate availability (#1295)

A world that does not simulate climate and biomes (the Controls toggle `simulate_climate_biomes`)
stops updating its climate, so the stored climate describes an earlier plate geometry. The
server never presents it as current. Every world summary carries `climate_availability`:

| Value | Meaning |
|---|---|
| `available` | The world has a climate for its current plate geometry. |
| `off` | The world does not simulate climate. |
| `pending` | Climate is on but has not been solved for the current geometry; one enabled step solves it. |

`pending` also covers a world that has stepped and holds no climate, such as a loaded save whose
climate could not be shown to fit its geometry. Turning climate off through `/controls` discards
the climate it had; turning it back on solves nothing, so the world reports `pending` until one
step with climate on. (A world that has not stepped has no earlier geometry to disagree with, so it
stays `available` and its climate is solved from its geometry when read, without being kept.) Reads that cannot draw anything without a climate answer `409` with

```json
{"detail": {"code": "climate_unavailable", "availability": "off", "message": "..."}}
```

These are: `/render` of a climate view (`temperature`, `wind`, `oceanCurrents`, `humidity`,
`precipitation`, `biome`, `combined`), `/globe` for `biome` or
`combined`, `/map-layers` when any requested layer is a climate layer (the whole request is
refused, never part of it), `/export_hexgrid`, and `POST /worlds/{world_id}/animate` of a
climate view, which is refused before the world is reserved. Terrain views, plates,
elevation, and the terrain layers keep working. `/sample_at` answers `200` with the climate fields
`null` and `climate_availability` set, and `/stats` and `/stats_history` answer `200` with the
climate metrics left out. Water drawn from a routing (oceans, lakes, rivers) appears only when the
routing was solved for the current plate geometry.

The public viewer routes follow the same rule: `/public/worlds/{world_id}/overlay` answers `409`
for a climate layer, a world's shared biome-bearing view falls back to Elevation, and a world's
published summary carries `climate_availability`.

## `GET /worlds/{world_id}/render?projection=behrmann|eckert4|globe&view=plates|platesDetail|speckle|temperature|wind|oceanCurrents|humidity|precipitation|resources|soilQuality|geomorph|elevReason|overlapAge|oceanCfdSediment|oceanCfdDeposition&width=1100&height=611&rotation=1,0,0,0,1,0,0,0,1`

Renders the current world as a PNG, base64-encoded. All drawing (elevation fill, plate-color
fill, boundary outlines, pole markers, rotation arcs, per-node dots) happens server-side
(see [simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md)) -- the client
just decodes and paints the image, it never sees raw coordinate data. `400` for an
unrecognized projection/view name, a width/height outside `[1, main.MAX_RENDER_DIMENSION_PX]`
(4000), or a malformed `rotation`, `404` if no world has been generated yet. `globe` draws the
hemisphere facing the viewer as an orthographic disc (see
[simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md)).

```json
{
  "projection": "behrmann",
  "elapsed_years": 2000000,
  "image_base64": "iVBORw0KGgoAAAANSUhEUgAA..."
}
```

- `view` selects what gets drawn: `"plates"`
  (colored by owning plate, plus boundary outlines/pole markers/rotation arcs), or
  `"platesDetail"` (each plate's raw terrain nodes as dots, colored by elevation,
  plus boundary outlines) -- the frontend's Map View dropdown picks this directly for its
  non-tessellated views. Elevation, Biome and Elevation & Biome are tessellated-only map
  views now; their old `"elevation"`, `"biome"` and `"combined"` values are rejected with
  `400` (as are `/animate` recordings of them). `"speckle"` is a debug overlay for
  diagnosing dithered coastlines (see
  [debugging/map-views.md#speckle-coastal-dither-overlay](debugging/map-views.md#speckle-coastal-dither-overlay)):
  a muted land/ocean backdrop with every node within 120 m of sea level drawn as a dot
  colored by its *coastal-dither fraction* -- the share of its nearest neighbours on the
  opposite side of the waterline -- and an oversized magenta marker on nodes at/above `0.75`
  (a near-isolated land speck or pond). Five more views come from
  `climate.py` (see [simulation-model/wind-and-rain.md](simulation-model/wind-and-rain.md)):
  `"temperature"`, `"humidity"`, and `"precipitation"` are heatmaps (each also drawing the
  current coastline -- see [simulation-model/lakes-and-rivers.md#coastline](simulation-model/lakes-and-rivers.md) --
  since a color-scale view carries no land/ocean cue on its own); `"wind"` and
  `"oceanCurrents"` draw a few long, curved arrows along the prevailing flow, wider where it
  is faster (see [simulation-model/wind-and-rain.md](simulation-model/wind-and-rain.md));
  current arrows are coloured by actual sea-surface temperature along each streamline
  (cold blue at −2 °C through mild teal at 14 °C to warm red at 27 °C; #234), and
  `"oceanCurrents"` also marks detected ocean swells with small circles. All five views use
  `ClimateFields`. Heatmaps and backdrops use the seasonal wind model's HEALPix grid
  resolution. Arrows trace the latitude–longitude wind and current vectors. These five stay
  renderable for API clients, recordings and debugging, but the app no longer offers them as
  map views: it draws the same fields as the overlay layers below. `"resources"` and `"soilQuality"` (see
  [simulation-model/lakes-and-rivers.md#resources-and-soil](simulation-model/biomes-resources-soil.md)) are
  node-cloud-derived like elevation/plates, not climate-grid-derived -- `"resources"` overlays
  coal/oil & gas/mineral deposit richness on a muted land/ocean backdrop, `"soilQuality"` is a
  continuous fertility heatmap (barren to rich) plus the coastline overlay. `"geomorph"` (a
  debug view, see [debugging/map-views.md](debugging/map-views.md#erosion--deposition-geomorph)) colours every node by its net elevation change
  over the last step (`erosion.ErosionResult.net_elevation_change_m` off `World.erosion_cache`
  -- erosion minus every deposition pathway, no tectonics) on a diverging warm/cool scale plus
  the coastline overlay, so the per-step lumpiness of near-sea-level deposition is legible; a
  flat neutral field before the world has been stepped (or on a freshly loaded save, which
  doesn't persist the cache). `"elevReason"` (a debug view, see
  [debugging/map-views.md](debugging/map-views.md#elevreason-render-view-last-elevation-change)) colours every
  node by which process last moved its elevation -- a persistent per-node code
  (the `elev_change_reason` node field), so unlike `"geomorph"` it accumulates over the whole
  run: grey where terrain is untouched since generation, warm where crust is being built,
  cool/pale where it's being planed down or buried. `"overlapAge"` (a debug view, see
  [debugging/map-views.md](debugging/map-views.md#overlapage-render-view-plate-overlap-onset)) colours every node
  currently sitting on top of another plate by how long it has
  (`elapsed_years - overlap_onset_years`) over a muted land/ocean backdrop plus
  the coastline, pale where fresh and magenta where stuck for tens of Myr; all-backdrop is
  the healthy case. `"oceanCfdSediment"`/
  `"oceanCfdDeposition"` (from the retired ocean solver) are not valid `view` values
  (`/worlds/{world_id}/render` rejects them with `400`, same as any other unrecognized view name).
  `"cratonLayer"` / `"waterLayer"` (`render_image.LAYER_VIEWS`) aren't maps of their own:
  they return a transparent RGBA PNG painted only where there are cratons, or open ocean and
  visible lakes/seas, for the client-drawn "Plates & Faults" view to composite under its
  vectors. `/worlds/{world_id}/render` accepts them and `/worlds/{world_id}/animate` doesn't.
  The map overlays (`map_overlays.OVERLAY_LAYERS`, #1132) are transparent RGBA layers of the
  same kind, which the public viewer composites over its server-rendered surface maps:
  `"temperatureLayer"`, `"humidityLayer"` and `"precipitationLayer"` are a translucent colour
  wash plus haloed isolines (every 10 °C with a bold 0 °C line; 1, 2, 4, 8, 12 and 16 g/kg; 250,
  500 and 2,000 mm/yr). Temperature uses the standalone heatmap's colour scale at a flat alpha
  (`SCALAR_WASH_ALPHA`, 0.42); humidity (rose to crimson) and precipitation (lilac to violet)
  use their own single-hue ramps, away from the biome and elevation tints, whose opacity rises
  with the value (`HUMIDITY_ALPHA`, `PRECIPITATION_ALPHA`), so dry ground stays clear. Sampled
  bilinearly from `ClimateFields` on a fixed ~50 km grid (temperature is the displayed surface
  temperature, ice-surface over glaciers and perennial sea ice); `"windLayer"` and
  `"oceanCurrentsLayer"` are the standalone views' super arrows (and swell rings) with no
  backdrop; `"plateBoundariesLayer"` strokes every plate's outline in pink over a dark halo.
  Every layer is transparent outside what it draws, and is placed exactly as the base maps are
  for the same projection, rotation and size. `/worlds/{world_id}/animate` doesn't accept them.
- `rotation` is the map's current view orientation (see
  [simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md)): a
  row-major 3x3 rotation matrix as 9 comma-separated floats, applied to every real-world
  position immediately before it's projected. Optional, defaults to identity (today's
  behavior, center at lat=0/lon=0). Purely a render-time transform -- it's never stored on
  `World` and has no bearing on climate simulation results, which key off the true,
  un-rotated planetary frame regardless of what orientation is currently being viewed.
- `width`/`height` are the returned image's exact pixel dimensions. The frontend requests
  more than its canvas's displayed CSS size (`RENDER_SCALE` in `App.tsx`) for a sharper,
  retina-style render at the same on-screen footprint; line widths, dot/pole radii, and
  padding all scale with the requested width (see `render_image.py`'s `pixel_scale`) so a
  higher-resolution request doesn't also make those features look thinner.
- `smooth_sea_ice` (default `true`): evaluates D6 floating sea ice at display resolution by
  bilinearly interpolating `fields.ocean_temperature_c` to the rendered points. Passing
  `false` falls back to coarse climate-grid nearest-cell indexing (`sea_ice.sample`).
- `soft_sea_ice_edge` (default `true`): blends the sea-ice / ocean boundary smoothly.
  Passing `false` restores the hard binary edge. Ignored on views without sea-ice color
  blending.
- `image_base64` decodes to a PNG. The frontend builds `data:image/png;base64,<this>` as an
  `<img>` source and draws it onto the canvas with `drawImage` -- see `MapCanvas.tsx`.

## `GET /worlds/{world_id}/elevation-map?width=720&height=360`

A small unrotated Behrmann elevation PNG for the sidebar globe selector (`globeTexture.ts`). It is an internal thumbnail endpoint, not a Map
View mode; the app's Elevation view is tessellated. Returns `{"image_base64"}` and the same
`400` dimension checks as `/render`.

## `GET /worlds/{world_id}/globe?field=elevation|biome|combined&smooth_sea_ice=true&soft_sea_ice_edge=true&terrain_relief=false`

The tessellated views' data (the default Elevation & Biome, Elevation, and Biome maps): a triangle
mesh over the world's plate nodes and one field's values at each vertex (and, for Biome and
Elevation & Biome, lat/lon colour and class grids), as one binary body (`application/octet-stream`,
`Cache-Control: no-store`).
The browser colours the mesh in shaders and rotates and zooms it without further requests;
see [simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md)
and `backend/app/globe_mesh.py` (encoder: `globe_mesh_core.encode_payload`). `400` for an unknown `field`, `404` before generate. An
empty world returns `200` with zero counts and zero-length sections. `smooth_sea_ice` and
`soft_sea_ice_edge` mean what they mean on `/worlds/{world_id}/render`. The route holds the
session lock, so it waits out an in-progress step like `/render` does. The access rules are
the same as `/render`'s: free and anonymous users are refused.

The mesh is cached per world until a step or load replaces the node cloud
(`World.node_kdtree_cache`); the values are recomputed on every request, so a sea-level
change shows on the next request.

Body layout (format version 1, little-endian throughout):

| Offset | Size | Contents |
|---|---|---|
| 0 | 4 bytes | magic `MBGL` |
| 4 | uint32 | format version, `1` |
| 8 | uint32 | `H`, the header's byte length |
| 12 | `H` bytes | header, UTF-8 JSON, right-padded with spaces so that `12 + H` is a multiple of 4 |
| from the header | | sections, each at the 4-byte-aligned absolute offset its header entry gives, zero-padded to 4 bytes |

The header holds `world_id`, `elapsed_years`, `steps_taken`, `field`, `vertex_count` (V),
`triangle_count` (T), `sea_level_m`, the field's `palette`, `grids` and the `sections` list.
Each section entry has `name`, `dtype` (`float32`, `uint32` or `uint8`), `components`,
`count`, `offset` and `byte_length` (`count * components * dtype size`). `count` is T for
`triangles`, `height * width` for a grid section and V otherwise. `grids` maps each grid
section's name to its `height` and `width`; a grid is row-major, row 0 at the north edge and
column 0 starting at longitude −180°, the layout of the 2D Biome view's grid
(`climate.grid_cell_indices`). `grids` is empty for Elevation. Sections come in this order:

| Field | Section | dtype × components | Meaning |
|---|---|---|---|
| all | `positions` | float32 × 3 | unit vectors in the true (unrotated) frame: `x = cos lat cos lon`, `y = cos lat sin lon`, `z = sin lat` |
| all | `triangles` | uint32 × 3 | vertex indices, counter-clockwise seen from outside |
| all | `elevation_m` | float32 | surface elevation, bed plus grounded glacier (m) |
| elevation, combined | `hillshade` | float32 | the Elevation view's per-node hillshade multiplier |
| elevation, combined | `lake_shore_m` | float32 | signed lake-shore field: the water column (m, at least 2 × `lake_visible_depth_m`) on a lake vertex; on a dry vertex beside one, minus its height above the highest neighbouring lake surface (capped at 0); −1000 elsewhere |
| all | `flags` | uint8 | bit 0 ocean; Elevation and Combined only: bit 1 inland sea, bit 2 grounded glacier, bit 3 frozen lake (bits 1 and 3 grown one vertex ring past the water); Elevation with `terrain_relief=true`: bit 4 mountain, bit 5 plains or plateau |
| elevation, combined | `sea_ice_cover` | uint8 | sea-ice colour weight × 255 (0 under glacier or frozen lake) |
| combined | `biome_shade` | float32 | per-vertex elevation-rank brightness multiplier within each biome (`biomes.biome_relative_shade_factor`), sampled from the land grid filled across the coast |
| biome, combined | `biome_land_rgb` | uint8 × 3 | grid of land colours blended across Köppen classes using display-smoothed land rainfall, extended offshore from the nearest land cell |
| biome, combined | `biome_ocean_rgb` | uint8 × 3 | grid of the 2D Biome view's ocean colours, extended inland from the nearest ocean cell |
| biome, combined | `biome_land_id`, `biome_ocean_id` | uint8 | grids of discrete class codes (`biome_id + 1`) for legend highlighting, classified with the original rainfall and filled across the coast the same way |

The elevation `palette` holds `stops_m`, `stops_rgb`, `lake_rgb`, `sea_rgb`, `glacier_rgb`,
`glacier_tone_base`, `glacier_tone_range`, `glacier_tone_full_elevation_m`,
`lake_visible_depth_m`, `mountain_rgb`, `plains_plateau_rgb` and `terrain_overlay_alpha`; the combined `palette` holds `stops_m`, `stops_rgb`, `lake_rgb`,
`sea_rgb`, `glacier_rgb`, `lake_visible_depth_m`, `relief_blend_max`,
`relief_elevation_range_m`, `ocean_pelagic_relief_blend`, `lake_id_code` and `sea_id_code`; the biome palette is empty, as
its colours travel in the grids. A body
is 50 bytes per vertex for Elevation, about 1.6 MB at node density 1 and 6.2 MB at density 4.
Biome is 41 bytes per vertex plus 8 bytes per grid cell: the grids are 200 × 400 at climate
detail 1 (0.6 MB) and 801 × 1601 at detail 4 (10.3 MB, 15.4 MB total at node density 4).
Combined is 54 bytes per vertex plus the same grids (17.0 MB total at node density 4 and
climate detail 4).

## `GET /worlds/{world_id}/map-layers?layers=temperatureLayer,windLayer,plateMotion`

The tessellated views' climate and motion layers as data in the world's own frame (#1179,
`backend/app/map_layer_data.py`). `layers` is a comma-separated list of `temperatureLayer`,
`humidityLayer`, `precipitationLayer`, `windLayer`, `oceanCurrentsLayer` and `plateMotion`; the
response has one key per layer asked for. `400` for an unknown or empty list, `404` before
generate. Access rules are the same as `/render`'s.

- A scalar layer is `{width, height, rgba_base64, levels: [{code, major}], alpha: [low, high]}`:
  an equirectangular grid (row 0 north, column 0 at −180°) of colour plus encoded value (1–255),
  the encoded value of each isoline, and the wash opacity at the ends of the range.
- An arrow layer is `{arrows: [{points, width_frac, color}], swells}`: unit vectors tail to tip,
  a width from 0 to 1 and an RGB colour. `swells` is non-empty only for ocean currents.

## `GET /worlds/{world_id}/cross-section/profile?category=auto&index=0`

Returns one focused cut with both locators. `category` accepts `auto` (the first nonempty
group), `slab`, `volcano`, `plume`, `boundary` or `fault`. The zero-based integer `index`
wraps in either direction. An empty group returns `kind: "free"` at 0° latitude, 0° longitude.
To place a custom cut, supply all three angles in degrees. `lon` ranges from −180 to 180,
`lat` from −90 to 90 and `bearing` from 0 to 360 clockwise from north. At a pole the
zero-longitude meridian defines the local frame. The response has `kind: "custom"`,
`id: -1` and no selected feature. The category and index still track the position in the
tour, even when the category is empty. Every profile includes the planet’s `radius_km`.
A missing world gives 404, no active nodes gives 409 and invalid or partial coordinates give 422.

The JSON includes the session feed `revision`, `elapsed_years`, group `counts`, resolved
`category` and `index`, site `kind`, `id`, `position` (longitude, latitude in degrees)
and A-to-B `bearing` clockwise from north. These indices describe one snapshot and can
change after a step. Volcano stops group flags in 150 km Cartesian cells. Their `context`
reports a nearby setting within 150 km of a trace vertex or plume tail. `context_id` identifies the nearby front or plume. For `kind: "volcano"`, `provenance` describes only the
selected node, using the same fields as the volcano list below. Other flags in the group
and the current setting contribute no evidence.

- `surface`, `crust` and `base` are depths below sea level in km. Together with plate IDs
  in `owners`, they cover −300 through +300 km at 5 km intervals. Each item in `slabs`
  carries top and base polylines in (distance, depth) km, the visible horizontal interval
  `window` in km along the cut, and the carried crust fraction. Apply the interval to both
  faces and the crust. `incoming_crust_km` is the median of lower-plate nodes within
  150 km of the crossing, or null when the drawing has only the ribbon mantle.
- `terrain` and `world_map` are base64 JPEGs. `local` traces use kilometres right and down
  from the centre of the 840 × 560 km map. World `lines`, `plumes` and example `settings`
  use longitude and latitude on an equirectangular map. Locators show a sample of large
  inventories, up to 100 local traces, 400 world traces and 256 plumes plus the selection.
- For fronts, `pair` lists plate IDs, `lower` is nullable and `slip` is signed relative
  motion along strike in cm/year. Fault `dip` is in degrees. `footprint_km` is the plume
  head emplacement kernel radius and is null for a tail or an unrecorded host.

## `GET /worlds/{world_id}/cross-section?plane_angle_deg=0&position_index=0&width=1100&height=611&depth_km=350&show_boundaries=false&show_faults=false&show_plumes=false&show_slabs=true`

Renders a zoomable spherical-polar mantle cross-section for the current world (RFC 0023 Stage 1b).
`plane_angle_deg` selects a great-circle plane in `[-90, 90]`; `0` is the equator and either endpoint
is a pole-crossing plane. `position_index` selects one of 120 evenly spaced centers along that circle
in `[0, 119]`. `depth_km` controls the radial cut depth in the world's kilometres (finite values clamped to
`[350, 2890] × R/R⊕`, so a 2 R⊕ world spans 700–5,780 km; non-finite returns `400`). Zooming
scales logarithmically with `u = log(depth_km / (350 R/R⊕)) / log(2890 / 350)`:
vertical exaggeration moves smoothly from `2.0×` at `350 km` to `1.0×` at `2,890 km`, and the arc span
widens from `3,000 km` to `9,000 km`. The renderer uses a two-axis viewport fit (`min(width_fit, height_fit)`)
so the curved bottom arc stays in frame on compact thumbnails.

`show_boundaries` and `show_faults` optionally draw radial surface markers where the arc crosses plate
boundaries and fault traces. `show_plumes` draws live mantle plumes intersecting the section.
An ellipse marks a nearby head. Its footprint band follows the original host's emplacement
radius, which depends on head volume for oceanic crust and is 1,100 km for continental crust.
If the save lacks the original host, only the centre is marked. A tail gets an ellipse and
a schematic 60 km radius conduit extending from beneath the lithosphere to `depth_km`.
Head and tail stages never overlap. `show_slabs` (default `true`)
draws passive Stage 1a slabs:
- **Attached ribbons (`SlabRibbon`):** Each attached front's finite along-strike trace (using
  `plate_a.frame` and `plate_b.frame`) is intersected with the section plane (within `1.0` node spacing
  for non-crossing fallback), retaining crossings whose down-dip or oblique apparent reach can enter
  the frame. Apparent dip obeys `tan δ_app = |cos θ| tan δ` before display vertical exaggeration, with
  upper-face thickness `Hm = volume_m3 / area_m2` anchored at the trench's sampled seafloor elevation.
  Flat-slab segments (`plateau_crust_m + arc_crust_m > H_FLAT_M`) render with a distinct fill and
  diagonal hatch.
- **Detached & lower-mantle slabs (`SlabInventory`):** Parcels within a `250 km` true perpendicular
  corridor (surface-arc off-plane distance scaled by `(R - depth) / R`) render as oblate volume
  symbols shaded monotonically from `660 km` to `2,890 km` CMB, capped at `rx <= 0.08 W` and
  `ry <= 0.12 H`.
- Setting `show_slabs=false` skips slab rendering entirely for exact 0-pixel parity against the same
  world with empty `slab_ribbons` and `slab_inventory`.

`width` and `height` use the same `[1, main.MAX_RENDER_DIMENSION_PX]` limit as `/worlds/{world_id}/render`.
`400` means invalid parameters including non-finite `depth_km` (`nan`/`inf`); FastAPI returns `422` for
non-numeric query values (e.g. `depth_km=abc`). `404` means there is no current world; `409` means the
world has no active surface nodes. The JSON response contains `image_base64` (PNG),
`world_revision`, `elapsed_years`, the request's plane and position, `arc_length_km`,
`section_depth_km`, `vertical_exaggeration`, and `show_slabs`. The 660 km transition-zone and
2,890 km CMB horizons and the cutaway tick labels scale proportionally with the world radius.

The PNG samples existing per-column surface fields along the selected arc about once per drawn column.
Continuous fields (elevation, crust and mantle-lithosphere thickness, ice, thermal lag) blend nearby
nodes within two line spacings of `World.node_density`, so sharp peaks and trenches read lower than
their stored values. Categorical crust type and volcano flags are nearest-node sampled, with no
cross-boundary blending, and biome display colors interpolate between climate cells. Surface columns,
mantle shells, conduits, horizons (`660 km transition zone` for `depth_km >= 660`, `2,890 km CMB` at full
depth), and slabs all project along radii toward the planet center. Geometry is drawn at 3× and filtered
down, with text added at output size. Tangential mantle-flow directions are sampled from the surface
field and drawn inside the upper mantle (`<= 660 km`) to distinguish them from surface features; this
is not depth-resolved mantle flow.

**Known geometric limits:**
- Trace-only front intersection misses cuts that pass through a slab's footprint without crossing the
  trench trace (including oblique cuts through a slab's end and strike-parallel cuts behind the trench).
- Midpoint-line point-parcel transfers can leave visual gaps past `660 km` more than `250 km` from the midpoint.
- Detached/lower-mantle parcel ellipses are volume symbols, not resolved 3-D slab shapes.
- Fixed `(0, ±1, 0)` great-circle poles fix cut obliquity against arbitrary trenches (an arbitrary trench-normal cut selector is a UX follow-up).

## `POST /worlds/{world_id}/animate`

The toolbar's "⏺ Record" action (opens the animation dialog, then starts this) -- an
H.264/MP4 video of `view`/`projection`'s progress, one frame for the world's current state
plus more, each `years_per_frame` further along:

```json
{
  "projection": "eckert4",
  "view": "plates",
  "width": 1100,
  "height": 611,
  "rotation": null,
  "years_per_frame": 1000000,
  "num_frames": 20
}
```

Same fields/validation as `/worlds/{world_id}/render`'s own query params (`rotation` is the same
9-comma-separated-float string, `400` for an unrecognized `projection`/`view` or an
out-of-range `width`/`height`), plus `num_frames` bounded to `[1,
main.MAX_ANIMATION_FRAMES]` (480) -- each frame costs a full simulation step and render, so
this bounds worst-case request time. `step_years` gets the same validation as
`/worlds/{world_id}/step`'s `years` (`400` unless positive, finite, and at most 100 Myr, #557), and
`steps_per_frame` is bounded to `[1, main.MAX_STEPS_PER_FRAME]` (100, the dialog's largest
choice), so one frame holds the session lock for at most 100 steps and a whole run for
at most the dialog's own maximum of 47,900. The animation dialog's "keep going until Stop is pressed" mode sends `num_frames` at that
ceiling with `"unbounded": true` and expects the client to call
`POST /worlds/{world_id}/animate/stop` (below) rather than waiting for it to be reached on its own.
`404` if no world has been generated yet, `503` if a step or another animation is already
in progress, `409` if a completed animation MP4 is still waiting to be saved or discarded.

The animation runs on a server-side background thread (`backend/app/animation_job.py`, #1033)
decoupled from the initiating HTTP connection: disconnecting (for example, refreshing the browser)
does not stop the recording or discard the MP4. A refreshed tab inspects `GET /worlds/{world_id}/run`'s
`animation` field and reconnects via `GET /worlds/{world_id}/animate/stream` (below).

**This permanently advances the world** by up to `(num_frames - 1) * years_per_frame` years
-- less if the run is ended early via `/worlds/{world_id}/animate/stop` -- the same as calling
`/worlds/{world_id}/step` that many times in a row -- deliberately not a side-effect-free preview (see
`render_image.stream_animation_mp4`'s own docstring).

The response is a stream of newline-delimited JSON objects (`application/x-ndjson`), one
per line, so the client can drive a progress bar instead of blocking on one opaque request:

```json
{"type": "progress", "frame": 1, "total": 20, "image_base64": "iVBORw0KGgo..."}
{"type": "progress", "frame": 2, "total": 20, "image_base64": "iVBORw0KGgo..."}
...
{"type": "done", "mime": "video/mp4", "video_base64": "AAAAIGZ0eXBpc29t...", "stopped_early": false, "seed": 9, "elapsed_years": 19000000, "num_plates": 6, "events": []}
```

While a frame's step batch runs, `{"type": "heartbeat", "frame": n, "total": N,
"elapsed_years": ...}` ticks flow whenever a step lands more than a minute
after the previous line (#611) -- imageless proof the run is still stepping, so the client's
idle watchdog doesn't abort a slow batch as stalled. When `"preview_intermediate_steps": true` and
`steps_per_frame > 1`, intermediate steps between encoded frames are rendered synchronously under
the session lock and streamed as `{"type": "preview", "frame": n, "total": N, "image_base64": ...,
"elapsed_years": ..., "stats": ..., "seconds_per_step": ...}` lines for live UI display without
being encoded into the MP4.

Each `progress` line carries that frame's own rendered PNG in `image_base64` (same encoding
as `/worlds/{world_id}/render`) -- the frontend paints it straight onto the main map so the display
doubles as the live animation step while the run holds the world lock. Each frame also publishes
the world's revision to its viewers (feed + render cache, no checkpoint), so `/view` watches
every animation step instead of nothing until the run ends (#653). The final `done` line
carries the same summary shape `/worlds/{world_id}/generate`/`/worlds/{world_id}/step` return, plus `video_base64`
(decode via `data:video/mp4;base64,<this>` -- H.264, playable directly in a `<video>`
element), `mime`, and `stopped_early` (true if `/worlds/{world_id}/animate/stop` was what ended the run
short of `num_frames`, rather than reaching it on its own). If a step or render fails after
at least one frame, `done` carries the partial video and an `error` string; the last completed
checkpoint remains available for recovery. Failures before a frame or while finalizing the
encoder emit an `{"type": "error", "detail": "..."}` line instead.

### Tessellated views (client-rendered recordings)

`view` may also be `combinedTessellated`, `elevationTessellated` or `biomeTessellated` (#1166),
which are drawn in the browser. These require, and only these accept, a `client_render` object:

```json
{ "client_render": { "rivers": true, "plate_boundaries": true, "coastline": false,
                     "graticule": false, "wind": true, "ocean_currents": false,
                     "plate_motion": false, "shading": "temperatureLayer", "globe_distance": 3.2 } }
```

The booleans are the layers to include and `shading` is one scalar layer or `null`; `globe_distance` is the perspective globe's
camera distance, fixed for the run. `preview_intermediate_steps` is ignored. The job's `GET
/worlds/{world_id}/run` `animation` object gains `mode` (`"client_rendered"` or
`"server_rendered"`) and `client_render` (the object above plus `width`, `height` and `rotation`),
so a reloaded tab can carry on drawing.

The stream adds `{"type": "frame_ready", "frame": k, "total", "elapsed_years"}` lines: frame `k`
(0-based) can be fetched and drawn. `progress` lines carry no `image_base64` (the tab already has
it). The run publishes at most three frames ahead of the encoded ones; past that it waits and the
world stops stepping until uploads arrive or Stop is pressed. A reattaching stream is replayed a
`frame_ready` for every frame still waiting.

## `GET /worlds/{world_id}/animate/frames/{frame}`

The data for one waiting frame of a client-rendered recording, `application/octet-stream`: a u32
little-endian byte length, that many bytes of `/globe` mesh container, then UTF-8 JSON with the
enabled line layers (`map_rivers` and `coastline_segments` as `/rivers` returns them, `plates` as
`/plates` returns them; a disabled layer's key is absent). `404` if the frame isn't waiting (never
published, or already encoded); `409` if the active animation is rendered on the server.

## `POST /worlds/{world_id}/animate/frames/{frame}`

Uploads the browser's PNG (`image/png` body) for a published frame. It must be exactly the job's
`width` x `height` (RGB or RGBA; alpha is dropped), else `400`. Frames are encoded in order;
an early upload waits for the frames before it. Uploading an already-encoded or already-received
frame is a no-op (`200`), so two tabs can both draw. `404` if the frame was never published.
Returns `{"status": "ok", "accepted": bool}`.

## `GET /worlds/{world_id}/animate/stream`

Reconnects to an in-progress or finished-but-uncollected background animation (#1033) using the
same `application/x-ndjson` protocol as `POST /worlds/{world_id}/animate`. While the job is active,
the server immediately emits the latest completed `progress` frame (so a refreshed tab repaints
the live preview and progress state at once) and streams subsequent frames until completion. Once
finished, reconnecting immediately emits the final `done` (or `error`) line with the buffered MP4.
`404` when no active or pending animation exists for the world.

## `DELETE /worlds/{world_id}/animate/result`

Frees a finished animation's buffered MP4 on the server after the user saves or discards it
(#1033). Accepts an optional `?job_id=<id>` query parameter so a stale dismissal cannot clear a
newer run; never clears an animation that is still running. Always `200` (`{"status": "ok"}`).

## `POST /worlds/{world_id}/animate/stop`

The Stop action while recording (toolbar, `RunOverlay`, or collapsed `ProgressBar`) -- signals the
in-progress background animation job to end cleanly after its current frame rather than the next
one: the job still flushes the encoder and its `done` line still carries a complete (just shorter)
video, and `GET /worlds/{world_id}/run` reflects `animation.stopping: true` until it finishes. No
request body; always `200`, including when no animation is currently running (a no-op).

## `GET /worlds/{world_id}/animate/recovery`

What an interrupted animation run left recoverable (#638): the server records one
sidecar entry per completed frame next to the world checkpoint, so a run that dies
mid-batch still leaves its completed frames' simulation work behind. Returns that
record -- `completed_frames` plus the run's static shape (`total_frames`,
`steps_per_frame`, `step_years`, `projection`, `view`, `width`, `height`) -- for
resuming the remaining frames from the checkpointed world. `404` when no
interrupted run is on record (never recorded, already finished with a video, or
already recovered); `503` while a run is still in progress. Read-only.

## `GET /worlds/{world_id}/plates`

The "Plate Inspector" map mode's data source (see
[simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md)) -- unlike
`/worlds/{world_id}/render`, this returns plain JSON, not a baked PNG; `frontend/src/PlateInspector.tsx`
renders and drives the interaction itself. Un-rotated/true-frame throughout (no `rotation`
param -- the client applies its current view rotation only at draw time). `404` if no world
has been generated yet.

```json
{
  "elapsed_years": 2000000,
  "plates": [
    {
      "plate_id": 0,
      "crust_type": "continental",
      "num_points": 3437,
      "speed_cm_per_yr": 4.12,
      "at_max_rate": false,
      "euler_pole": { "lat_deg": 22.0, "lon_deg": -138.0 },
      "age_years": 4300000.0,
      "median_elevation_m": 210.0,
      "submerged_fraction": 0.22,
      "overlaps": [{ "plate_id": 6, "fraction": 0.058, "since_years": 178000000.0 }],
      "collisions": [{ "plate_id": 6, "years": 30700000.0 }],
      "outline": [[0.98, 0.12, -0.05], ["..."]],
      "points": [[0.981423, 0.117582, -0.052207], ["..."]],
      "bounding_ellipse": {
        "center_xyz": [0.97, 0.15, -0.04],
        "diameter_a_km": 13478.2,
        "diameter_b_km": 7148.9,
        "outline": [[0.91, 0.28, -0.04], ["..."]]
      }
    }
  ]
}
```

- `num_points` is the plate's node (quad cell) count.
- `outline` traces the plate's live territorial boundary (`Plate.outline_world()`) as a
  closed loop of world-space unit vectors.
- `points` is every one of the plate's `num_points` node positions individually (not just the
  outline loop) -- what the Plate Inspector plots per node, bright for the selected plate and
  dim for every other one. All coordinates in this response (`outline`, `points`,
  `bounding_ellipse`'s fields) are rounded to 6 decimal places before serializing -- far finer
  than anything visible on screen, but it keeps the payload down now that `points` alone can
  run to tens of thousands of entries for a whole world.
- `bounding_ellipse` is `null` for an empty plate (`num_points == 0`), otherwise the minimum-
  area ellipse enclosing every one of the plate's nodes (see
  [simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md) for the fitting
  method) -- `diameter_a_km`/`diameter_b_km` are the major/minor diameters in real km,
  `outline` is ~72 sampled world-space points around its perimeter for drawing.
- `speed_cm_per_yr` is `|Plate.omega|` as a surface speed at the planet's radius;
  `at_max_rate` is `true` when the plate is pinned at `mantle.MAX_PLATE_RATE` (15 cm/yr).
  `euler_pole` is the rotation axis in lat/lon degrees (`null` for a stationary plate).
  `age_years` is the simulated time since the plate was created (generation, split, or
  merge). These come straight from the dynamic torque solve (`torque.py`).
- `median_elevation_m` / `submerged_fraction` summarise the plate's own node elevations
  against `world.sea_level_m`. A continental plate reading mostly submerged is a red flag for
  over-stretching (see [GitHub issue #119](https://github.com/adubey/mantle-bloom/issues/119)).
- `overlaps` lists the other plates this plate's territory currently sits on top of --
  `fraction` is the share of *this* plate's nodes whose centres lie inside `plate_id`'s
  territory (`plates.compute_node_overlap`; plates that merely share a boundary don't
  count). `since_years` is
  the earliest `elapsed_years` any of this plate's still-overlapping nodes first went over
  another plate (the `overlap_onset_years` node field, stamped by
  `merge_split.update_overlap_tracking`) -- `null` if the save predates the field or the
  overlap only appeared this step; not partner-specific. See the `overlapAge` debug render
  view. `collisions` surfaces
  `merge_split.update_collision_progress`'s sustained-collision timers (accumulated
  convergent years) for pairs involving this plate. Both are diagnostics for the long-run
  plate-geometry degradation tracked in [GitHub issue #119](https://github.com/adubey/mantle-bloom/issues/119).

## `GET /worlds/{world_id}/plate_at?lat_deg=0&lon_deg=0`

The Plate Inspector's click hit-test: which plate owns the node nearest `(lat_deg, lon_deg)`
-- both in the *true* (un-rotated) frame; the client unprojects its click through whatever
view rotation is active first (see `rotation.ts`'s `unproject`/`matTranspose`). `400` for
non-finite input, `404` if no world has been generated yet.

```json
{ "plate_id": 3 }
```

`plate_id` is `null` only if every plate is empty (shouldn't happen via the API, but a
freshly-constructed `World` with no plates at all has no node to be nearest to).

## `GET /worlds/{world_id}/sample_at?lat_deg=0&lon_deg=0`

The point inspector samples a geographic point in the true, unrotated frame. It returns
the input coordinates, `plate_id`, `is_ocean`, `precipitation_mm` in mm/yr, and these
surface fields.

| Field | Meaning |
|---|---|
| `elevation_m` | Closest terrain node's elevation in metres, including grounded glacier depth where present. |
| `bed_elevation_m` | Closest node's terrain elevation in metres. |
| `biome_id`, `biome` | Display class index and name, including the Ice Cap and Polar Sea Ice overrides. |
| `surface_climate` | Underlying climate class name. |
| `temperature_c` | Surface temperature in °C, including glacier lapse cooling and the air-temperature proxy over perennial sea ice. |
| `sea_ice_state` | `ice-free`, `seasonal`, or `perennial` for floating ocean water (evaluated at the query coordinates using bilinearly interpolated SST via `sea_ice.sample_smooth`). Land and grounded glacier ice return `null`. |
| `sea_ice_fraction` | Fraction of the year ice-covered, from 0 to 1. |

The route returns `400` for non-finite coordinates and `404` before world generation.

## `GET /worlds/{world_id}/rivers`

The "River Inspector" map mode's data source (see
[simulation-model/lakes-and-rivers.md](simulation-model/lakes-and-rivers.md)) -- same "plain
JSON, client renders it" contract as `/worlds/{world_id}/plates`; `frontend/src/RiverInspector.tsx`
renders and drives the interaction itself. Un-rotated/true-frame throughout, same as
`/worlds/{world_id}/plates`. Regrouped fresh from `world.hydrology_cache` on every call (see
`hydrology.group_rivers`) rather than persisted, so `river_id` is only meaningful against this
same response -- not a stable identity across steps. `rivers`/`coastline_segments` are both
`[]` before the first step (`hydrology_cache`/`climate_cache` are `None` until `erosion.py`
runs once). `404` if no world has been generated yet.

```json
{
  "elapsed_years": 2000000,
  "rivers": [
    {
      "river_id": 0,
      "num_nodes": 42,
      "length_m": 2625000.0,
      "segments": [[[0.98, 0.12, -0.05], [0.97, 0.13, -0.05]], ["..."]],
      "mouth_xyz": [0.91, 0.28, -0.04],
      "mouth_type": "ocean",
      "flow_rate": 3821.4,
      "speed": 2.67,
      "num_tributaries": 3
    }
  ],
  "coastline_segments": [[[0.91, 0.28, -0.04], [0.90, 0.29, -0.03]], ["..."]],
  "map_rivers": {
    "segments": [[[0.98, 0.12, -0.05], [0.97, 0.13, -0.05]], ["..."]],
    "water_alpha": [0.42],
    "canyon_alpha": [0.0],
    "width_frac": [0.0]
  }
}
```

- `length_m` is the summed geodesic length of `segments`, in meters. River visibility
  uses this physical measure instead of a node-count cutoff, which would move with mesh density.
- `segments` is a flat list of line segments, normally between neighbouring nodes
  (`hydrology.flow_segments`), each a pair of world-space points -- not an ordered polyline,
  since a river network can branch. An ordinary member contributes one segment, to its own
  `flow_target`. A spilling lake sink whose `flow_target` lies beyond the rim contributes its
  spill path instead: several segments, stopping at visible lake water (#520; see
  [simulation-model/lakes-and-rivers.md](simulation-model/lakes-and-rivers.md)). Every
  coordinate in this response is rounded to 6 decimal places before serializing, same as
  `/worlds/{world_id}/plates`.
- `mouth_xyz` is the network's downstream-most member, the location the River Inspector marks
  for the selected river.
- `mouth_type` is `"ocean"` or `"lake"` (based on what the mouth's own `flow_target` empties
  into, not the mouth itself, and `"lake"` for a sink whose spill path reaches visible lake
  water -- see
  [simulation-model/lakes-and-rivers.md](simulation-model/lakes-and-rivers.md)), or `"other"`
  (a true dead-end sink, `flow_target == -1` -- the prognostic lake solver integrates its
  stored volume each step, so this flips to `"lake"` once the basin's water crosses
  `LAKE_MIN_VISIBLE_DEPTH_M`).
- `flow_rate` is physical discharge at the river mouth in m^3/s, from
  `HydrologyFields.discharge_m3_s`. `speed` is the stylized, unitless
  `hydrology.compute_river_speed` value evaluated there.
- `num_tributaries` counts separate headwater branches feeding the network -- see
  [simulation-model/lakes-and-rivers.md](simulation-model/lakes-and-rivers.md) for the exact
  definition (an original one; no precedent to port).
- `coastline_segments` is the land/ocean/lake boundary (see
  [simulation-model/lakes-and-rivers.md#coastline](simulation-model/lakes-and-rivers.md)), same segment-pair shape as
  `segments` above -- included because this view draws no filled backdrop at all, so without
  it there's no land/ocean/lake cue in the River Inspector whatsoever. The exact same segments
  are also drawn server-side into the `temperature`/`humidity`/`precipitation` views returned
  by `GET /worlds/{world_id}/render` (no separate endpoint or query param -- it's baked directly into
  those PNGs, same as rivers/lakes are baked into the elevation view).
- `map_rivers` carries the 2D map-filtered, meandered river segments (`render_image.drawn_river_segments`,
  with `hide_short_networks=True`) and per-segment `water_alpha`, `canyon_alpha`, and
  `width_frac` arrays so the tessellated views (`TessellatedMap.tsx`, #1159) draw the exact
  same rivers and canyon/water widths as the 2D maps without an extra endpoint. Empty arrays
  before the first step.

## `GET /worlds/{world_id}/river_at?lat_deg=0&lon_deg=0`

The River Inspector's click hit-test: which river network owns the node nearest
`(lat_deg, lon_deg)` -- same true-frame contract as `/worlds/{world_id}/plate_at`. `river_id` is an index
into the most recent `/worlds/{world_id}/rivers` response, not a persistent id. `400` for non-finite
input, `404` if no world has been generated yet.

```json
{ "river_id": 2 }
```

`river_id` is `null` if there are no rivers at all this step (before the first step, or a
world with no land steep/wet enough to route any).

## `GET /worlds/{world_id}/lakes`

The "Lake Inspector" map mode's data source (see
[simulation-model/lakes-and-rivers.md](simulation-model/lakes-and-rivers.md)) -- same "plain
JSON, client renders it" contract as `/worlds/{world_id}/rivers`; `frontend/src/LakeInspector.tsx` renders
and drives the interaction itself. A "lake" here is one connected component of
`hydrology.LAKE_MIN_VISIBLE_DEPTH_M`-deep nodes -- exactly what's drawn as standing water
everywhere else in this codebase -- regrouped fresh from `world.hydrology_cache` on every call,
so `lake_id` is only meaningful against this same response, not a persistent identity across
steps. `lakes`/`coastline_segments` are both `[]` before the first step. `404` if no world has
been generated yet.

```json
{
  "elapsed_years": 12000000,
  "lakes": [
    {
      "lake_id": 0,
      "is_lake": true,
      "member_count": 6,
      "member_xyz": [[0.35, -0.11, -0.93], ["..."]],
      "floor_xyz": [0.35, -0.11, -0.93],
      "floor_elevation_m": 1170.9,
      "outlet_xyz": [0.37, -0.09, -0.93],
      "outlet_elevation_m": 1902.8,
      "water_elevation_m": 1902.8,
      "is_spilling": true,
      "inflow_rivers": [{ "mouth_xyz": [0.36, -0.10, -0.93], "flow_rate": 812.4, "num_nodes": 9, "length_m": 562500.0 }],
      "outflow_river": {
        "segments": [[[0.37, -0.09, -0.93], [0.38, -0.08, -0.92]], ["..."]],
        "mouth_xyz": [0.44, 0.02, -0.90],
        "mouth_type": "ocean",
        "flow_rate": 4108.2,
        "num_nodes": 14,
        "length_m": 875000.0
      }
    }
  ],
  "coastline_segments": [[[0.91, 0.28, -0.04], [0.90, 0.29, -0.03]], ["..."]],
  "map_rivers": {
    "segments": [[[0.98, 0.12, -0.05], [0.97, 0.13, -0.05]], ["..."]],
    "water_alpha": [0.42],
    "canyon_alpha": [0.0],
    "width_frac": [0.0]
  }
}
```

- `member_xyz` is every currently-*flooded* node's own position (not the whole geometric
  catchment, which routinely includes dry higher ground on the way down to the basin's floor --
  see `main._lake_basin_summary`'s own comment) -- what the Lake Inspector plots per node,
  bright for the selected lake and dim for every other one.
- `floor_elevation_m` is this lake's lowest ground, counting each cell's sub-cell relief (the
  level at which the lake model holds no water), so it is never above `water_elevation_m`.
  `floor_xyz` is the lowest cell's centre. A lake wet only in its floor cell's low ground has
  its surface below that cell's mean elevation (#344).
- `outlet_xyz`/`outlet_elevation_m` is "the lowest point of the edge of the basin" -- the
  saddle a river out of it would source from, resolved from this step's freshly-rebuilt
  depression hierarchy (`lakes.build_lake_hierarchy`) so a lake that's currently the result of
  several smaller basins merging together reports its own *current* rim, not an interior saddle
  that's already flooded. `null` for an unresolved closed/endorheic basin with no known spill
  (a legitimate state, not missing data -- see `lakes.py`'s own docstring).
- `water_elevation_m`/`is_spilling` describe this lake's final same-step water surface and
  spill state from the prognostic hierarchy solve (`lakes.solve_lakes_prognostic`, #588). A
  capped lake reports spilling when surplus leaves its body even if its depth cap sits below
  the terrain rim.
- `inflow_rivers` is every `RiverInfo` (see `/worlds/{world_id}/rivers`) whose own mouth lands somewhere in
  this basin, as a small inline summary rather than a full `RiverSummary` -- the River
  Inspector's own map mode is what draws a river's full path. Each `flow_rate` is physical
  discharge in m^3/s; `length_m` is its summed geodesic flow-edge length.
- `outflow_river` is, unlike an inflow, found by which river network (if any) owns the node
  just *outside* the rim on the far side (`Lake.outlet_target_idx`) -- the same full shape
  `/worlds/{world_id}/rivers` returns (minus `river_id`/`speed`/`num_tributaries`, meaningless outside that
  view's own ranked list), since the Lake Inspector draws this one's whole path. Its
  `flow_rate` is physical discharge in m^3/s. `null` when
  there's no live outflow to show: a closed/endorheic basin with no known spill, a resolved rim
  that isn't currently `is_spilling`, or a spilling rim whose flow hasn't yet cleared
  `hydrology.RIVER_FLOW_PERCENTILE` to register as its own river network yet.
- `coastline_segments` is the same land/lake-vs-ocean boundary `/worlds/{world_id}/rivers` returns, included
  here for the same reason: this view draws no filled backdrop of its own.

## `GET /worlds/{world_id}/lake_at?lat_deg=0&lon_deg=0`

The Lake Inspector's click hit-test: which *basin* owns the node nearest `(lat_deg, lon_deg)`
-- same true-frame contract as `/worlds/{world_id}/river_at`, except it always resolves to something
informative for any land click, not just a hit on a currently-visible lake, so "click a basin
that has no water in it right now" still returns real information (the user's own spec: "give
me information about the basin nonetheless"). `400` for non-finite input, `404` if no world has
been generated yet.

```json
{ "kind": "lake", "basin": { "lake_id": 0, "is_lake": true, "...": "same shape as /worlds/{world_id}/lakes" } }
```

`kind` is one of:

- `"lake"` -- the nearest node is currently flooded; `basin` is that lake's own info (`lake_id`
  set, matching the same node's `/worlds/{world_id}/lakes` entry for this same step).
- `"basin"` -- dry land, but part of a real (possibly still-unresolved/endorheic) basin;
  `basin` is that basin's own leaf catchment info, same shape as a lake entry but `is_lake:
  false`, `lake_id: null`, `member_xyz` covering the whole geometric catchment (there's no
  flooded subset to narrow it to), and `water_elevation_m`/`is_spilling` both meaningless
  (`null`/`false`).
- `"no_basin"` -- dry land whose own steepest-descent chain drains straight to the ocean
  without ever passing through a local minimum first -- an ordinary hillslope, never part of
  any basin. `basin` is `null`.
- `"ocean"` -- the nearest node is open ocean. `basin` is `null`.

## `GET /worlds/{world_id}/faults`

One of the "Plates & Faults" map mode's data sources (see
[simulation-model/maps-and-inspectors.md](simulation-model/maps-and-inspectors.md)) -- same "plain
JSON, client renders it" contract as `/worlds/{world_id}/rivers`; `frontend/src/PlatesAndFaults.tsx`
renders the fault traces + systems over the plates (display-only there -- plate selection is
what interaction drives). These are **intraplate** faults (see `faults.py` /
[simulation-model/lithosphere.md](simulation-model/lithosphere.md)), distinct from plate boundaries.
Unlike `river_id` / `lake_id`, `fault_id` is a **persistent** identity for the fault's whole
lifetime (a monotonic `World.next_fault_id` counter), so a selection survives a step. `faults`
is `[]` before the first step. `404` if no world has been generated yet.

```json
{
  "elapsed_years": 12000000,
  "faults": [
    {
      "fault_id": 3,
      "plate_id": 5,
      "kind": "reverse",
      "trace": [[0.35, -0.11, -0.93], ["..."]],
      "active": true,
      "slip_rate_m_per_myr": 4200.0,
      "cumulative_offset_m": 18500.0,
      "age_myr": 4.4,
      "lifespan_myr": 12.0,
      "dip_deg": 31.0,
      "length_km": 63.0,
      "set_id": null,
      "system_id": 2,
      "birth_distance_from_boundary_km": 210.0,
      "distance_from_boundary_km": 260.0
    }
  ],
  "fault_systems": [
    {
      "system_id": 2,
      "plate_id": 5,
      "kind": "reverse",
      "trace": [[0.34, -0.10, -0.93], ["..."]],
      "active": true,
      "length_km": 2840.0,
      "age_myr": 4.4,
      "lifespan_myr": 96.0
    }
  ]
}
```

- `kind` is `"normal"`, `"reverse"`, or `"strike_slip"` (Andersonian regime, picked from the
  local closing rate at spawn).
- `trace` is the fault's polyline in **true** (un-rotated) world coordinates, an ordered list
  of unit vectors (rounded), not a branch-capable edge list.
- `active` is `false` once the fault has locked up and survives only as an inert scar.
- `cumulative_offset_m` is total slip since birth; `set_id` is non-`null` (and equal to the
  family's first member's `fault_id`) for a member of a tight sub-parallel fault family.
- `system_id` is non-`null` for a strand of a **fault system** -- the entry in `fault_systems`
  with the matching id holds that zone's long, gently curving master lineament (`trace`) and
  belt-scale metadata (see [simulation-model/lithosphere.md](simulation-model/lithosphere.md)). The
  master trace applies no relief of its own; its strands (the `faults` entries carrying the
  `system_id`) do. `fault_systems` is `[]` before the first step.
- `distance_from_boundary_km` is recomputed live each call (nearest cross-plate node), so it
  changes as the plate moves, unlike the stored `birth_distance_from_boundary_km`.

## `GET /worlds/{world_id}/earthquakes`

Recent earthquakes (see `faults.Earthquake` / [simulation-model/lithosphere.md](simulation-model/lithosphere.md))
for the fading epicentre overlay in the "Plates & Faults" view. The backend prunes anything
older than `faults.EARTHQUAKE_RETAIN_MYR` (~5 Myr) every step, so this list only ever holds
the last few Myr of activity. `[]` before the first step. `404` if no world has been generated yet.

## `GET /worlds/{world_id}/volcanoes`

Every visible volcano node (`is_volcano | volcano_marker`) for the
"Plates & Faults" view's activity overlay -- same "plain JSON, client renders it" contract.
Un-rotated/true-frame world positions; `active` is `true` only while a physical vent
(`is_volcano`) still has eruption potential (`volcano_active_years_remaining > 0`).
Marker-only continental arc and hotspot-tail locations (`volcano_marker`, #1316) appear
with `active: false` and add no elevation, crust, or eruption behaviour. Cross-sections
render them as schematic dormant cutaways without altering sampled elevation or thickness.
The two `provenance` arrays list distinct observations in the following order.

* `marker` can contain `continental_arc`, `hotspot_tail`, and `unknown`.
* `vent` can contain `decompression_melting` (melt through), `early_rift` (thinning
  past the ignition threshold), `magmatic_opening` (a mostly magmatic new cell),
  and `unknown`.

An empty array means that flag is absent. A flag without evidence contributes
`unknown`, including on older saves. Merged cells can carry several sources and
an unknown contribution together. These are observations over the cell's history.
They do not identify the cause of a particular eruption.

The list is `[]` on a world with no volcanoes yet. `404` if no world has been generated yet.

```json
{
  "elapsed_years": 12000000,
  "volcanoes": [
    { "position": [-0.73, 0.15, -0.67], "active": false,
      "provenance": { "marker": ["hotspot_tail"], "vent": [] } }
  ]
}
```

```json
{
  "elapsed_years": 12000000,
  "earthquakes": [
    {
      "earthquake_id": 41,
      "fault_id": 3,
      "plate_id": 5,
      "kind": "reverse",
      "epicenter": [0.35, -0.11, -0.93],
      "magnitude": 7.12,
      "age_myr": 0.0,
      "birth_years": 12000000
    }
  ]
}
```

- `epicenter` is a single unit vector in **true** (un-rotated) world coordinates.
- `magnitude` is a moment magnitude (trace length + slip rate + an overlap-born bonus + a
  small per-event jitter), clamped to roughly `[4, 9]`.
- `age_myr` is `(elapsed_years - birth_years) / 1e6` -- the overlay fades a marker to zero by
  `EARTHQUAKE_RETAIN_MYR`.

## `GET /worlds/{world_id}/fault_at?lat_deg=0&lon_deg=0`

The Fault Line Inspector's click hit-test: the `fault_id` of the trace nearest
`(lat_deg, lon_deg)` within ~120 km, else `null` -- same true-frame contract as
`/worlds/{world_id}/river_at`. `400` for non-finite input, `404` if no world has been generated yet.

```json
{ "fault_id": 3 }
```

## `GET /worlds/{world_id}/stranded_basins`

Endorheic depressions whose floor sits below sea level and that have **no drainage path to
the ocean at all** -- the "land-locked coastal pit" pathology from
[GitHub issue #122](https://github.com/adubey/mantle-bloom/issues/122)'s coastal-speckle section, which the event log records but drowns in
near-sea-level transient-pond churn. Read straight off this step's already-resolved
depression hierarchy (`world.hydrology_cache.lake_forest`): a top-level basin with no known
spill (`lakes.Lake.max_depth is None`) whose floor is below `world.sea_level_m`. `stranded_basins`
is `[]` before the first step (or when no basin is stranded -- the healthy case). `404` if no
world has been generated yet. See [debugging/offline-cli.md](debugging/offline-cli.md#stranded-basins-cli) for how to read this and the
matching offline dump (`python -m app.hydroclimate.stranded_basins`).

```json
{
  "elapsed_years": 85100000,
  "sea_level_m": 0.0,
  "stranded_basins": [
    {
      "floor_elevation_m": -1771.0,
      "depth_below_sea_level_m": 1771.0,
      "catchment_node_count": 435,
      "flooded_node_count": 412,
      "water_elevation_m": -1750.3,
      "centroid_xyz": [0.62, 0.55, -0.21],
      "centroid_lat_deg": -12.3,
      "centroid_lon_deg": 45.6,
      "floor_xyz": [0.61, 0.56, -0.22],
      "first_seen_years": 72700000,
      "persisted_years": 12400000,
      "steps_seen": 124
    }
  ]
}
```

- entries are sorted deepest-first (`depth_below_sea_level_m` descending).
- `catchment_node_count` is the full geometric catchment (every node draining into the pit);
  `flooded_node_count` is how many of those currently hold visible standing water.
- `water_elevation_m` is the current standing-water surface, or `null` if the basin is dry.
- `first_seen_years`/`persisted_years`/`steps_seen` come from `world.stranded_basin_tracks`,
  a cross-step tracker `world.step_world` reconciles by centroid proximity every hydrology
  step (at most one step stale, same tolerance as `hydrology_cache` itself). A basin new this
  step reports `persisted_years: 0`, `steps_seen: 1`.

## `POST /worlds/{world_id}/export_hexgrid`

The "File > Export Hex Grid" action: tiles the sphere into a geodesic-icosahedron
hex/pentagon dome (independent of the plate simulation's own node cloud -- see
`backend/app/geodesic.py`), samples the current world's elevation/ocean/biome onto each
tile, and returns the whole tiling as JSON, for use in another application.

```json
{ "frequency": 16 }
```

`frequency` (optional, defaults to `geodesic.DEFAULT_FREQUENCY = 16`) must be one of
`geodesic.FREQUENCY_CHOICES = (8, 16, 32)` -- 642 / 2,562 / 10,242 tiles respectively (exactly
`10 * frequency**2 + 2`, the standard geodesic-icosahedron vertex count) -- same "a few sane
presets, not a free-form input" reasoning `node_density`/`climate_density` already use.
`400` for any other value, `404` if no world has been generated yet.

Response is the export file directly (not wrapped in base64 -- it's already a small,
text-safe JSON payload, unlike the PNG/GIF routes above) -- see
[hex-export-format.md](hex-export-format.md) for the full shape and, since the user-facing
point of this route is a file another application will parse, pseudocode for how a client
finds a tile's neighbors from it.

## Mountain-range routes (`/range/api/*`)

These routes are admin-only in the full local/desktop app. The hosted entry point does not
proxy `/range/api/*`, so they are unavailable on the hosted service, including to its owner.

One range per process, in memory (see [mountain-range.md](mountain-range.md)).

| Route | Body | Returns |
|---|---|---|
| `POST /range/api/new` | `{"resolution_m": 500\|1000\|2000, "seed": 1, "controls": {...}}` | The state. Replaces any existing range. |
| `GET /range/api/state` | | The state: statistics, `controls`, `suture_km` and `faults_km.frontal_thrust` (km north of the south edge, per column). `404` before `new`. |
| `POST /range/api/step` | `{"steps": 1-20, "step_years": 5000-50000, "controls": {...}}` | The state after stepping. |
| `POST /range/api/lower` | `{"east_km": 0-1000, "north_km": 0-1000, "radius_km": 0-100, "depth_m": 0-2000}` | The state after one dab of the lowering brush: elevation under the circle falls by up to `depth_m` at its centre, fading to nothing at the rim; never below base level, edge rows untouched. Only elevation changes: rivers, lakes and ice show the previous step until the next `step`. The removed rock is `edited_km3` in the state. |
| `GET /range/api/frame` | | The state and binary grids from one snapshot, laid out as in `range_api.encode_frame`. `404` before `new`. |

`controls` holds `convergence_mm_per_yr`, `wind_from_deg` (compass bearing),
`rainfall_m_per_yr`, `temperature_offset_c` and `latitude_deg`.


## Issue #1286: Spectral albedo and atmospheric composition controls

- `POST /worlds/{world_id}/generate` and `POST /worlds/{world_id}/controls` accept:
  - `atmosphere_mode`: `"manual"` (default) or `"composition"`.
  - `co2_ppm`: `10–10000` (default `400.0`, composition mode).
  - `background_pressure_bar`: `0.05–10.0` (default `1.0128447`, subject to combined `0.05 ≤ P_eff ≤ 10.0`, composition mode).
  - Ten per-surface spectral albedos: `{ground,vegetation,ocean,snow,ice}_albedo_{short,long}` in `[0, 1]`.
  - Request-only `reset_atmosphere_to_earth: bool` on live controls (restores both stored atmosphere groups to exact Earth defaults and selects `"manual"`).
- **Authority rules:** Mixing manual (`atmosphere_pressure_bar`, `greenhouse_optical_depth`) and composition (`co2_ppm`, `background_pressure_bar`) keys in one request, sending inactive-authority keys without switching `atmosphere_mode`, or combining `reset_atmosphere_to_earth` with explicit atmosphere keys returns HTTP 400 without mutating the world or queue. Invalid generation requests return HTTP 400 before renaming or publishing the record.
- **Pending diagnostics:** During an animation, queued and in-flight responses return `pending: true` and `diagnostics_pending: true` with stale derived diagnostics nulled (including `year_length_days`, water readouts, spectral/productivity diagnostics, and `validity_warnings`).
- **Derived diagnostics:** `planet_controls_state` adds `effective_atmosphere_pressure_bar`, `effective_greenhouse_optical_depth`, `co2_partial_pressure_bar` (`null` in manual mode), `par_fraction`, `surface_spectral_gains`, `vegetation_light_factor`, `vegetation_co2_factor`, `vegetation_productivity_factor`, and `ocean_radiative_factor`. Historical `spectral_gain`, `ice_contrast`, and `radiative_factor` remain compatibility diagnostics.
