# Hosting: current setup and next decisions

This page records Mantle-Bloom's current hosted shape and the boundary of that design.
Local development and localhost sign-in are covered by [local hosting](local-hosting.md).

## Current deployment

The public service runs on Railway from the repository's root [Dockerfile](../Dockerfile),
configured as code in [.railway/railway.ts](../.railway/railway.ts). The multi-stage image
builds the React frontend, compiles the `mantle_bloom_rust` PyO3 extension (`backend/rust/`)
in a `rust-builder` stage, and installs the pinned Python runtime. One public Uvicorn process
serves the frontend and API from the same origin and starts a private simulation worker on
demand. The Railway definition builds from `main` and specifies `GET /healthz` as its health
check. The [configuration](#configuration) differs from the live service.

The service is a small hosted deployment with three access levels (see
[architecture](architecture.md#access-control) and the [API reference](api-reference.md)):

- The configured GitHub owner is the admin and has the full app and API. Local/desktop
  loopback access is also unlocked without sign-in.
- Logged-out visitors can use the public viewer at `/view` and its limited step allowance.
  Google sign-in (#929) adds a free account with the same viewer access. An active Polar
  subscription (#945) gives a signed-in user access to create, run, save and export their own
  worlds (#953, #1022). If a subscription ends or becomes past due, those worlds are preserved
  and the user can list and export them, but cannot continue to manage them. An already-running
  Play session keeps running and can resume after restart; an existing public setting also
  remains. The owner cannot stop, unpublish or delete it while free. An admin can intervene;
  the owner regains control if paid access is restored. A run continues to occupy an
  active-world slot until stopped. GitHub remains the admin login; Google is the only general
  user sign-in provider implemented so far; its sign-in availability depends on Google client
  credentials and the session secret. The other providers scoped in #560 remain a follow-up.
- One simulation worker owns the registry and writes the index, world checkpoints,
  run status and previews to the Railway volume. Each paid user has a separate allowance
  for saved records. The admin's allowance counts unowned records. Both
  allowances currently use the number configured by `MANTLE_BLOOM_MAX_WORLDS`.
- The same setting limits the **total number of active worlds in RAM** across all users
  (#1024). The checked-in definition sets it to 2. The application default is 4.
  For example, with a limit of 2, two paid users and the admin can each have a saved world.
  Opening the third world moves an idle world out of memory. Empty records use no slot.
- Size memory for simultaneous steps on all active worlds (#1043), rendering, serialization
  and temporary copies during generation or replacement. The slot count limits resident
  worlds, while the actual peak memory use depends on their size and concurrent work.

Pricing, customer-facing limits and launch capacity targets remain open under
[#560](https://github.com/adubey/mantle-bloom/issues/560).

## Lesson worlds

The lesson pages at `/lessons` (see `frontend/src/lessons/`) read their worlds through
`GET /public/lessons/<lesson>` ([API](api-reference.md#lesson-routes)). A lesson world lives outside
the world registry, so it does not count toward `MANTLE_BLOOM_MAX_WORLDS`: that limit is for
user-created worlds, and lesson worlds come on top of it. The worker loads one on the first
request and keeps it, never steps it and never checkpoints it. A lesson's save is read from
`MANTLE_BLOOM_LESSON_DIR`, else `lessons/` on the volume; the sea-level lesson needs
`earth-etopo2022.bloom` there (build it with `bin/debug/build_earth_save.py`, about 29 MB).
A missing or unusable save answers `503` and nothing else is affected.

Lesson saves are provisioned by hand. They are not in git and a deploy never creates them, so a
new, restored or second volume has none: put each save in `lessons/` on the volume (`/data/lessons/`
on Railway) under the filename above, then request the lesson to check it loads. Adding a lesson
that needs its own save adds this step. Which saves ship is the owner's decision (#1229).

The request limit (60 per 10 s) is counted per client address, taken from the last
`X-Forwarded-For` entry, which is right only while the platform's proxy appends or replaces that
header. A classroom behind one address shares the allowance.

Students share one read-only world per lesson. What differs between them is one number held in
the browser (the sea level), and every answer depends only on that number, so a student leaves
nothing on the server to clear. Each level's map is rendered once and cached. The worker stays on
its normal idle timeout. Measured locally through the hosted entry point (Earth, density 4): the
first request when no worker is running takes 1.4 to 1.7 s including worker start and loading
the save (the worker retired by itself after its idle time, and woke again on the next request), a cached level 7 ms, a new level 0.15 s, and the worker about 470 MB.

### The water lesson needs no worker

The water lesson (`/public/lessons/water`, #1220) is the exception to everything above: it serves a dataset
committed with the code (`backend/app/data/water_lesson.json`, about 220 KiB, copied into the image with `backend/app`
and bundled into the desktop build with `backend/app/data`), so it needs no lesson save, no worker and no
provisioning. The hosted public process answers it itself, after the same validation and the same 60 per 10 s limit,
and never forwards it; the lesson's prepared map (`/public/lessons/water/map`, about 84 KB of the file) is answered the
same way. The dataset is loaded and validated on the first request and kept (a 220 KiB file; at most five distinct
answers and the one map share its parsed objects). A missing or damaged file answers `503` for this route only. Answers are sent
`Cache-Control: public, max-age=3600`, which is right because the answer depends only on the query and the committed
file. The dataset is refreshed by a pull request that rebuilds it offline ([how and when](lessons.md#prepared-engine-scenarios)),
which needs the ETOPO save; a deploy never creates or changes it.

The melting lesson (`/public/lessons/melting`, #1219) works the same way: a committed
`backend/app/data/melting_lesson.json` (about 16 KiB) is answered by the hosted public process itself, with the same
limit, and the map picture is a static file of the frontend. A missing or damaged file answers `503` for this route only.

The [ice and sea level lesson](lessons.md#ice-and-sea-level) uses one public request
to `/public/lessons/ice-sea`. The hosted process applies the shared limit and serves
`backend/app/data/ice_sea_lesson.json` without a save or a worker. One response
includes all 22 globes and their measurements. Rotation, scrubbing and switching
runs happen entirely in the browser.

## Idle worker and memory

On `/view`, the public process reads the last committed map from the volume. After painting
the map, the browser asks the worker to restore the selected world in the background.
Requests that need a world loaded or require simulation work, including Play and steps that
actually compute a new result, start or join the worker. Some reads can return from committed
metadata or snapshots while the worker sleeps, and a public step request for a stale revision
can return the saved result without waking it. The hosted preview route also serves a committed
snapshot without starting the worker. `/public/worlds/{world_id}/warm` is only a best-effort
hint: it can return `202` without starting a restore when another warm is active or the shared
cooldown has not expired.
The first open of a world saved before snapshot support may need to restore and render it.
Public warm hints share a cooldown of twice the idle timeout, starting when a hint
finishes. Explicit admin and step requests can wake the worker immediately.

`MANTLE_BLOOM_IDLE_SECONDS` sets how long the worker stays up after its last active request
(default 90 seconds). Routine public polling can continue through sleep. Play, requests
with active simulation work, and unsaved checkpoint changes keep the worker alive.
If the worker exits unexpectedly, the public process restarts it for any checkpointed
Play session. A failed hosted step returns the world to its last committed checkpoint.
The lists include all visible worlds even when the worker is asleep. A warm hint can
use a free slot. An explicit request can also replace the least recently used idle
world once its latest completed state is safe on disk. If all slots are busy or cannot
be saved, the request returns `503`. Stop a running world or wait for work to finish
and retry. Without a checkpoint directory the worker cannot evict any world.

After a restart, Play resumes in order of most recent update. If more runs were saved
than the worker can hold, the worker logs which ones it stops and keeps their step
sizes. A failed restore also pauses the affected run so it cannot restart unexpectedly.
Start it again after the world loads and a slot is available. During a large upgrade of old
checkpoint summaries the worker can temporarily return `503` while it rebuilds them.
If recovery itself fails and the worker health check returns `503`, restart the worker.
See [startup and eviction](architecture.md#run-and-checkpoint).

Every completed change to a public world can trigger a canonical 2200 × 1222 render,
including worlds other than the default. Allow memory for that render when raising the cap.
Railway Serverless is disabled so the public process can always serve the saved map and
Play can continue without traffic. The [memory profile](../analysis/exploration-railway-sleep/README.md)
records the original idle footprint and the local measurements that informed this design.

The hosted entry point requires a signed owner session for admin routes, including when
run on loopback. Use the desktop or development entry point for local admin access without OAuth.
The API schema and its viewers (`/openapi.json`, `/docs`, `/redoc`) answer `401` to anyone
without the owner's session. The first owner request for the schema starts the worker so the
hosted docs include the admin API.

`GET /statusz` (owner session only) reports memory without starting the worker: the
container's cgroup (used, peak, limit, and the anonymous/page-cache split), this process's
resident set, and the worker's while it runs. Railway doesn't document whether its Metrics
tab samples the cgroup or process memory, so compare `/statusz` with `railway metrics --memory`
when measuring (#1229). Figures are null off Linux. On cgroup v1 `anon_bytes` is the kernel's
`rss`, which also counts swap cache. To measure a lesson, request it first
(`/public/lessons/sea-level?level=0` loads the lesson into the worker), then read `/statusz`.

To avoid generating on the host at all, generate locally and upload the result: File > Save
World on the local app, then File > Load World on the hosted app. A paid user can import a
world or replace their own; other owners' worlds remain hidden. Free users can export their
own saves but cannot import or replace them. The upload streams to a temp file and loads from disk rather than
holding the whole body in RAM, and bodies past 512 MB (`MAX_LOAD_WORLD_BYTES` in
`backend/app/main.py`) are refused with `413` while still streaming.

The route and access details are documented in the [API reference](api-reference.md).
The checkpoint and startup behavior are in [architecture](architecture.md#run-and-checkpoint).

## Configuration

**Do not run `railway config apply` while the storage and variable changes in
[#1025](https://github.com/adubey/mantle-bloom/issues/1025#issuecomment-8208242455)
remain unresolved.** The production preview would replace the volume mounted at `/data`,
change the SQLite path and delete `RAILPACK_SHELL_SCRIPT`. A new volume or an empty
database can separate worlds from their owners even if the health check passes.

Run `npm --prefix .railway ci` and then `railway config plan` from the repository root.
Check the target environment, volume identity, mount path and `MANTLE_BLOOM_USER_DB_PATH`.
The checked-in definition specifies `/data/database.db`. Verify the live path before
using it. Review variable removals and replacements, build and deployment changes,
world limits and hydrology settings before any apply.

Keep secrets and environment-specific values in Railway. The service definition
uses `preserve()` for the following settings. It leaves existing values in place and
does not supply missing credentials.

- GitHub OAuth client ID and secret
- Google OAuth client ID and secret (see below)
- The numeric GitHub user ID that receives admin privileges
- Session signing secret
- Public service URL
- Polar billing credentials (`POLAR_ACCESS_TOKEN`, `POLAR_WEBHOOK_SECRET`,
  `POLAR_PRODUCT_ID`, and optional `POLAR_ENVIRONMENT`, see below)
- [Classroom email](#classroom-email) sender and API key (`MANTLE_BLOOM_EMAIL_FROM`
  and `RESEND_API_KEY`)

Without both Google credentials, Google sign-in is unavailable. Without the Polar
webhook secret or product ID, `/billing/webhook` returns `503` and updates can be missed.

Keep the existing database and volume together. If a migration is intentional, stop the
service, securely back up the variables and volume, and copy the complete SQLite database
and world files to their intended locations. Verify the backups and the revised plan
before switching. Confirm existing accounts, subscriptions, ownership and exports after
restart before reopening access. See [database recovery](#persistent-user-data-and-database-recovery).

### Hosted hydrology stop-gap

The checked-in `.railway/railway.ts` sets
`MANTLE_BLOOM_RIVER_ARM=outlet-bound` and `MANTLE_BLOOM_DEPTH_CAP_M=20000`, two experiment
knobs from #867 (see [hydrology](simulation-model/lakes-and-rivers.md)). The first lets a basin whose
water reached the ocean on the previous step cut its outlet open. The second raises the
per-node notch and channel-depth ceilings from 2,000 m to 20 km. Neither is physical: both
hold back the oversized inland water the production model makes, and that excess comes from
the water balance, not incision. Check the deployed values before comparing lake outcomes
with local runs that leave both variables unset. [#882](https://github.com/adubey/mantle-bloom/issues/882)
tracks removing them once lakes are fixed. Both are read once at startup, so a change takes
effect on the next deploy.

### Reaching the admin dashboard

The full app at `/` is available to paid users and the owner admin. Behind Railway's proxy the
local-request bypass never applies (forwarding headers mark the traffic as relayed),
so GitHub OAuth is the remote admin path. Google sign-in gives free users viewer and own-world
listing/export access; it does not grant admin access. Checklist when the dashboard is unreachable (#626):

1. Create a GitHub OAuth app whose authorization callback URL is
   `https://<service-domain>/auth/github/callback`.
2. Set all five Railway variables: `MANTLE_BLOOM_GITHUB_CLIENT_ID`,
   `MANTLE_BLOOM_GITHUB_CLIENT_SECRET`, `MANTLE_BLOOM_GITHUB_OWNER_ID` (the numeric
   user ID, e.g. `gh api user -q .id`), `MANTLE_BLOOM_SESSION_SECRET` (32+ random
   bytes), and `MANTLE_BLOOM_PUBLIC_URL` (the public `https://` URL -- the OAuth
   callback and the cross-site checks are derived from it).
3. Redeploy, open `/view`, and use its Sign in entry, which lands on `/login` (with
   setup help while login is still unconfigured) and then GitHub.

Rotating the session secret invalidates all signed sessions; changing the GitHub owner ID
invalidates the prior owner's authorization.

### Google sign-in

Google sign-in gives visitors a free account (#929). It grants the same viewer access as a
signed-out visitor and provides the account used to attach a Polar subscription and owned
worlds (#560). Google is currently the only general user sign-in provider; other providers
from #560 are deferred. It is off until both variables are set:

1. In the Google Cloud console, configure the OAuth consent screen (external, with the
   `openid`, `email` and `profile` scopes) and create an OAuth client of type "Web
   application" whose authorized redirect URI is
   `https://<service-domain>/auth/google/callback`.
2. Set `MANTLE_BLOOM_GOOGLE_CLIENT_ID` and `MANTLE_BLOOM_GOOGLE_CLIENT_SECRET`.
   `MANTLE_BLOOM_SESSION_SECRET` and `MANTLE_BLOOM_PUBLIC_URL` are shared with the GitHub
   login.
3. Check [the deployed database path](#configuration). The public process and worker
   must share the same persistent SQLite file. Without a configured path,
   separate processes use separate in-memory stores and hosted identities, entitlements and
   ownership cannot be shared reliably.

While the consent screen is in Google's "Testing" state, only the test users listed there
can sign in.

### Classroom access

A signed-in teacher account (Google sign-in, above) can create classes (#1236). Each class has a
seat cap, a long join link and a short code (6 characters, no look-alike letters, expiring after
24 hours or when the teacher rotates it). A student opens the link or types the code, optionally
gives a nickname, and receives an httpOnly device cookie (`mb_class`); that cookie, not the code,
authorizes class-only routes through `class_routes.require_class_session`. Students have no
accounts and nothing is stored about them except the optional nickname (30 characters).

- Rotating the code leaves existing sessions valid. Pausing joining blocks new joins only.
  Removing a session or closing the class ends that access at once.
- The seat cap is checked on the server when a session is created. A seat is one device session.
- Wrong codes lock one client out after 60 misses in 10 minutes (a school can share one address),
  and the service as a whole after 120 misses a minute. A class that has ended or been closed
  cannot be changed; an ended class stays on the teacher page, marked, until it is closed, and
  does not count toward the 20 open classes. Every rotation, pause, removal and refused-full join is in the class's
  audit log.
- Teachers manage classes at `/teacher` (sign in with Google; the sign-in returns there). It shows
  the code large for a projector, the join link, a QR code (drawn in the browser, downloadable as
  SVG or printable), the seats and each joined device. Students open the link or go to `/join`
  and type the code; a device that has joined is not asked again.
- **Email me the QR** appears beside Download and Print when [classroom email](#classroom-email)
  is configured. It sends only to the teacher's verified Google address. A teacher can prepare
  a QR while joining is paused. Students must wait for the teacher to reopen joining.
- Lessons exist under two prefixes: `/public/lessons/...` for everyone and
  `/classroom/lessons/...` for a joined student, rate-limited per device session because a
  class often shares one school address. A lesson that is costly to compute belongs under
  `/classroom` only.
- Classes and sessions are tables in the user database (`MANTLE_BLOOM_USER_DB_PATH`); without
  it they live in memory and a restart forgets them. Desktop/local mode never mounts these routes.
- A code proves possession, not identity: a student can pass it on. The cap, expiry and rotation
  bound that. `classes.can_own_classes` currently allows every signed-in account to hold
  classes; subscription status does not gate classroom access.

### Classroom email

1. Add `mantle-bloom.com` as a [sending domain in Resend](https://resend.com/docs/dashboard/domains/introduction).
   Copy its DKIM record and the return-path MX and SPF records into Name.com DNS at the
   hostnames Resend shows. Keep the existing root MX and SPF records. Leave inbound mail
   and click and open tracking off. Wait for Resend to show the domain as verified.
2. Create a [sending-only key](https://resend.com/docs/dashboard/api-keys/permissions) restricted
   to this domain. Set `RESEND_API_KEY` in Railway, `MANTLE_BLOOM_EMAIL_FROM` to
   `noreply@mantle-bloom.com` and `MANTLE_BLOOM_PUBLIC_URL` to `https://mantle-bloom.com`.
   Deploy the service with those variables. Remove the key and redeploy to disable email.
3. Sign in with Google at `/teacher` and try a test class. Check that the attachment scans
   to the same join link the page displays. A timeout can follow a successful submission,
   so check the inbox before trying again.

Resend processes the teacher's address, class name and join link, including its QR image.
Treat the link as a credential. No student records are sent. The single hosted process limits
each teacher to five submissions per hour and ten per day, and all teachers together to 90
per day. These rolling limits count provider failures and reset on restart. The provider
also enforces [its own quotas](https://resend.com/pricing). Use shared counters before
scaling to multiple replicas.

### Polar subscription billing

Polar handles paid subscriptions (#945), updating `UserStore` via signed webhooks so
signed-in users can upgrade and manage their subscription from `/view`. Checkout and portal
require a Polar access token, webhook secret, product ID, and a valid `POLAR_ENVIRONMENT`
(`sandbox` or `production`, default `production`). Webhook processing has a separate configuration check:
it requires the webhook secret and product ID, but not the access token or a valid environment.

1. Create a recurring product in Polar (sandbox or production) and a webhook endpoint
   pointing at `https://<service-domain>/billing/webhook` subscribed to subscription
   lifecycle events (`subscription.created`, `subscription.active`, `subscription.updated`,
   `subscription.canceled`, `subscription.past_due`, `subscription.revoked`). A
   `subscription.canceled` event can report `status: active` for a scheduled end or
   `status: canceled` for an immediate cancellation. The received status drives the cached
   entitlement. At period end, `subscription.revoked` downgrades the user if it reports a
   still-paid status.
2. Set `POLAR_ACCESS_TOKEN`, `POLAR_WEBHOOK_SECRET`, and `POLAR_PRODUCT_ID` in Railway's
   variables. Set `POLAR_ENVIRONMENT=sandbox` when using Polar's sandbox (defaults to
   `production` when unset).
3. The same persistent SQLite file must be available to the public process and worker so
   subscription state survives restarts. Local/desktop loopback mode remains unlocked with no
   Polar configuration required.

`active` and `trialing` are paid entitlements. `past_due` and `incomplete` remain free but
can use the customer portal to recover or manage a subscription; checkout returns `409` for
all four portal-manageable statuses. Other or absent statuses allow a fresh checkout. A
checkout redirect alone does not grant paid access; matching, non-stale subscription webhooks
for a known user update the cached status. A `202` webhook response can also mean that the event
was ignored as unknown, stale, or unrelated to this product or a known user. Clearing the
webhook secret suspends updates and also makes checkout and portal return `503`. If only the
access token is missing or the environment is invalid, checkout and portal return `503` while
signed webhooks can still update access.

A scheduled cancellation that still reports `active` remains paid until Polar sends
`subscription.revoked` at period end; an event reporting `canceled` makes the account free
immediately. The app does not independently expire access from `current_period_end`. If a
revocation webhook is missed, cached paid access can remain until a later event or operator
correction.

For the pending [sandbox check](https://github.com/adubey/mantle-bloom/issues/1025),
use an isolated test service with its own volume, credentials and webhook endpoint.
Confirm checkout alone leaves the account free. Verify that the first matching webhook
that updates the subscription to `active` or `trialing` unlocks paid access. Create, step
and export a private world, restart the service, then check the same account can reopen it.
Check past-due and revoked access separately. Confirm the free owner can still list and
export the world but cannot step or delete it. Revoke remaining test subscriptions and
verify the test accounts are free before retiring the environment.

### Persistent user data and database recovery

The SQLite file at `MANTLE_BLOOM_USER_DB_PATH` stores account identities, cached subscription
state, world ownership, classes and student sessions. World checkpoints, registry records, run status
and rendered snapshots are separate files on the same persistent volume. A healthy `/healthz`
only proves the volume is writable; it does not prove the process opened the intended user
database.

If the database path is wrong or the file is lost, keep the service stopped and restore the
original database before restarting. Use the platform's supported volume backup or copy
method while the service is stopped; this repository does not provide a SQLite backup command.
Starting with a missing file creates a new empty database; the worker can then resume saved
Play runs without their ownership rows. An unowned private running world may become visible to
public viewer routes. With ownership rows gone, those records count as unowned against the
admin's record allowance; if it is full, new create/import requests can fail with `409`. Do not
start the worker with saved Play statuses still set to running if
the database cannot be restored: while the service is stopped, preserve a copy of the volume
and set affected `worlds/<world_id>/run_status.json` files to `running: false` before startup.
Keep the service unavailable to users until world ownership and publication have been
reconciled or restored.

An empty replacement database can reuse numeric user IDs. Existing Google session cookies
identify users by that ID, and Polar uses its string form as `external_customer_id`, so a stale
cookie or later webhook could resolve to a different account. After unrecoverable database
loss, rotate `MANTLE_BLOOM_SESSION_SECRET` before reopening sign-in, keep Polar webhooks
disabled by leaving `POLAR_WEBHOOK_SECRET` unset until customer mappings are reconciled, and
manually verify subscriptions, world ownership, publication, classes and sessions. Secret
rotation only invalidates sessions; it does not repair Polar or ownership mappings. Restoring
the original database together with the world data is preferred.

The Railway service mounts its persistent volume at `/data`. `RAILWAY_VOLUME_MOUNT_PATH` is
provided by Railway, and the app uses it for checkpoints. The service definition requires the
mount and its health check verifies that the checkpoint directory can be written. See
[checkpoint.py](../backend/app/checkpoint.py) and [architecture](architecture.md#run-and-checkpoint)
for the behavior.

## Security notes

These record the deployment findings of the first-pass security review
([#555](https://github.com/adubey/mantle-bloom/issues/555), tracked in
[#556](https://github.com/adubey/mantle-bloom/issues/556)).

- **Write access to the volume is code execution.** The container runs as root because
  Railway mounts the volume root-owned. The worker loads each world's checkpoint
  (`world.mbworld`) from the volume, and the loader still reads legacy pickled saves, which
  run code when loaded. The app writes only v5 saves, which carry no code, but a file
  planted on the volume can be a pickle. Keep Railway project and volume access to the
  owner, and never copy a file from someone else onto the volume.
- **Uploads carry no code.** File > Load World and the upload API accept v5 `.bloom` saves
  only; a legacy pickled save is refused before it is read. Convert old saves locally with
  `bin/convert_saves.py`. The one remaining pickle path is the checkpoint on the volume,
  covered by the first bullet.
- **No request is local.** `hosted.py` builds its guard with `allow_local=False`, and the
  Dockerfile also sets `MANTLE_BLOOM_LOCAL_NO_LOGIN=0`, so the loopback no-login rule can't
  apply whatever the Railway variables say. To check a deployment from outside:
  `GET /auth/session` answers `{"admin": false, "local": false, ...}` and `GET /worlds`
  answers `401` without a session cookie. The simulation worker listens only on a private
  Unix socket inside the container.
- **Browser security headers** are set on every response; see
  [architecture](architecture.md#response-security-headers-backendappsecurity_headerspy).
- **Request bodies are capped** on every route, so a visitor can't make the worker buffer a
  large one; see [architecture](architecture.md#request-body-cap-backendappbody_limitpy).

The second pass ([#920](https://github.com/adubey/mantle-bloom/issues/920)) recorded its
dependency scan, frontend XSS audit and local checks in
[analysis/issue920](../analysis/issue920/README.md).

## Hosting boundary

The Docker image keeps the application build portable, while the deployment contract is still
Railway-specific: one replica, one multi-world registry, one persistent checkpoint volume, and
one SQLite user database on that volume. The worker can host multiple resident worlds
and concurrent runners subject to configured memory and compute limits; it does not serialize
all compute across worlds. Adding replicas, parallel physics workers, a separate database or
object store, or sharding still requires an explicit storage and execution design.

The current service has no published capacity or availability target. Pricing and customer-facing
limits remain open under [#560](https://github.com/adubey/mantle-bloom/issues/560). Additional
identity providers and verified-email account linking remain tracked in
[#1023](https://github.com/adubey/mantle-bloom/issues/1023). See
[#1025](https://github.com/adubey/mantle-bloom/issues/1025) for the outstanding Railway
[configuration](#configuration) differences and Polar sandbox restart verification.
