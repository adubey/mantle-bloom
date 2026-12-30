---
name: b2-saves
description: Store, find and move Mantle-Bloom save files (.bloom, .mbworld) across machines with a private Backblaze B2 bucket. Use when asked to upload, back up, sync, list, fetch or free up saves, when a save named by an issue or replay isn't on this machine, or to set up B2 on a new machine.
---

# B2 saves

`bin/b2_saves.py` keeps saves in a private B2 bucket. It uses only the Python standard
library, so run it with any `python3` 3.9 or newer, from any checkout.

Recent saves live in both places. The standard local directory is `MANTLE_BLOOM_SAVES_DIR`
(default `"$HOME/Documents/Mantle-Bloom Saves"`, outside Git), the same one
[`replay-ab`](../replay-ab/SKILL.md) reads. Always quote `"$MANTLE_BLOOM_SAVES_DIR"` and
`"$HOME/Documents/Mantle-Bloom Saves"` in shell commands because the directory name contains
a space. Evaluation corpus worlds live under `corpus/<corpus-id>/` inside it and are never
auto-purged; `sync` and `cron` also adopt settled browser-downloaded `mantle-bloom-*` saves
from `~/Downloads`. Bucket copies stay until deleted by hand or rotated via `prune-remote`.

| Task | Command |
|---|---|
| Check setup, TCC/iCloud, `deleteFiles`, cron | `bin/b2_saves.py doctor` |
| See everything, on any machine | `bin/b2_saves.py list` (`--json` for all metadata) |
| Resolve local save or fetch cohort path(s) | `bin/b2_saves.py resolve <name-or-cohort>` |
| Fetch a save here (or to another dir) | `bin/b2_saves.py pull <name> [--dest DIR]` |
| Fetch a corpus cohort (`smoke`/`eval20`/`heldout`/`all`) | `bin/b2_saves.py pull-cohort <cohort>` |
| Upload one save with a note | `bin/b2_saves.py push <file> --note "why it matters"` |
| Upload a built corpus & update manifest | `bin/b2_saves.py push-corpus <manifest.json>` |
| Rotate old unreferenced remote saves | `bin/b2_saves.py prune-remote --older-than-days <N> [--yes]` |
| Migrate existing saves from `~/Downloads` | `bin/b2_saves.py migrate --from "$HOME/Downloads" [--dry-run]` |
| Adopt Downloads & upload everything new | `bin/b2_saves.py sync` |
| Preview a local cleanup | `bin/b2_saves.py purge --dry-run` |
| Clean up old top-level local copies | `bin/b2_saves.py purge` |
| Protect a local copy | `bin/b2_saves.py pin <name>`, undo with `unpin` |

## Legacy `.mbworld` saves and their hashes

`.bloom` is the v5 zip. Most files still named `.mbworld` are v5 zips too, and only the
extension is old; a few are pickles (format 1-4). `bin/convert_saves.py` moves both to
`.bloom` without losing an old hash (run it with `backend/.venv/bin/python -I`):

- **A v5 zip is renamed.** The bytes and SHA-1 don't change, so every recorded hash still
  matches. In the bucket the rename is a server-side copy, so no bytes are downloaded or
  uploaded.
- **A pickle is converted**, then reloaded; the result is accepted only if the reloaded
  world has the same `surface_parity.state_hash` (`--verify-step` also steps both worlds
  once). New bytes mean a new SHA-1, so the old name, SHA-1 and SHA-256 are kept:
  locally in `LEGACY_HASHES.json` beside the file, and in the bucket as `legacy_name`,
  `legacy_sha1` file info (and `legacy_sha256` for a converted pickle). `pull` accepts the old name or SHA-1,
  and `sync`, `purge` and `list` count the legacy copy as held.
- `local DIR...` converts a directory tree. `remote` converts **one** bucket file per run,
  the next unconverted one or `--name`, so a loop controls the transfer budget. A pickle costs
  one download and one upload. `--dry-run` previews either.
- A `.mbworld` whose `.bloom` name is already taken by different bytes is skipped, locally
  and in the bucket; rename one of them by hand, then run the converter again.
- A pin set under the old `.mbworld` name still shows on the converted file in `list`.
- `recompress DIR...` deflates stored `.bloom` files in place (`save_world_bytes` now writes
  deflated saves), `zips DIR` unwraps and converts `*.mbworld.zip`, and `upload DIR...` sends one
  local `.bloom` per run for a bucket `.mbworld` that has no converted copy yet, found through
  the `LEGACY_HASHES.json` files under DIR. That path needs no download. Prefer it to
  `remote` whenever the local `.bloom` exists; `remote` is for a bucket file with no local copy.
- While the old `.mbworld` is still in the bucket, `pull <old name or SHA-1>` fetches that
  original, because an exact match wins. The lookup returns the `.bloom` only after the old file
  is deleted from the bucket.
- Originals are never deleted by the converter, locally or in the bucket. Removing an old
  `.mbworld` from the bucket is `delete-remote`, only for a file the user names.
- Run `install-cron` again afterwards, so the installed copy knows about legacy hashes.

## Move evidence to another machine

Automatic sync and purge cover only top-level saves. Push files in
`~/Documents/Mantle-Bloom Saves/<rfc-or-issue>/` and private handoff notes explicitly.
Set `captures` on each machine and run the commands from the repository root.

```bash
captures="$HOME/Documents/Mantle-Bloom Saves/<rfc-or-issue>"
# On the sending machine, repeat for each file
bin/b2_saves.py push "$captures/<file>" --note "<rfc-or-issue>"
# On the receiving machine
bin/b2_saves.py pull "<bucket name>" --dest "$captures"
```

A file whose name is taken by different contents, such as a generic `world.mbworld`, gets a
SHA-1 prefix added to its name, so check `list` for the name to pull. Each file must be under
5 GB.
The bucket is private, so a handoff note's personal paths may go there, but never into a
commit, issue or PR.

## What `list` shows

`list` shows whether each file is `local`, `cloud` or `both`, where `both` means the same
bytes by SHA-1, plus its size, simulated age, upload date, source machine, world name and
note. Metadata is stored with each file and can't be edited later, so give a note at push
time.

## Rules

- **Never put a credential in the repo, an issue, a PR, a log or a chat summary.** The repo
  is public. Credentials stay in `~/.config/mantle-bloom/b2.env`, which is mode 600 and sits
  outside every checkout.
- **Keep the bucket private.** Every push, pull, list and cron run refuses a public bucket.
  `delete-remote` still works, so a mistake can be cleaned up.
- **Pull only from this bucket and treat it as trusted input.** Older `.mbworld` saves are
  pickles, and loading a pickle can run code. SHA-1 checks catch corruption, not tampering.
- **Run `delete-remote` only when the user names that file, or `prune-remote` with a
  reviewed candidate list.** `delete-remote` removes every version of a named file and needs
  `--yes`. `prune-remote --older-than-days N` previews stale remote saves (skipping every
  SHA-1 in checked-in `analysis/eval-corpus/*.json` manifests), and runs with `--yes` only
  after the user confirms the printed list.
- Run both remote cleanup commands from a current repository checkout. The standalone
  cron copy lacks the [lesson registry](../../../bin/lesson_earth_inputs.json).
  `prune-remote` skips every registered Earth object and `delete-remote` refuses it,
  even when the version is kept only for rollback. See [Earth registration](../../../docs/lessons.md#versioned-earth-inputs).
- **Don't change the retention settings to get a file deleted.** Ask the user.

## What purge deletes

A local save goes only if all of these hold:

- It matches `mantle-bloom-*.bloom` or `mantle-bloom-*.mbworld`.
- It's older than `B2_SAVES_KEEP_DAYS` (default 14), by file modification time.
- It's outside the `B2_SAVES_KEEP_NEWEST` newest saves (default 5).
- It isn't pinned on this machine.
- A fresh bucket listing shows a file with the same SHA-1.

If the listing fails, nothing is deleted. A pulled save counts as new, so it survives until
it ages out again. Set either `B2_SAVES_KEEP_*` value in `b2.env`.

## Set up a machine

1. Create `~/.config/mantle-bloom/b2.env` with mode 600:

   ```
   B2_APPLICATION_KEY_ID=<key ID>
   B2_APPLICATION_KEY=<secret key, shown once when the key is created>
   B2_BUCKET=<private bucket name>
   ```

   Copy this file between machines over a private channel. Ask the user for values you
   don't have, and don't echo them back. A key limited to this one bucket is better than
   the account's master key. It needs `listBuckets`, `listFiles`, `readFiles` and
   `writeFiles`, plus `deleteFiles` for `delete-remote`.

2. Run `bin/b2_saves.py doctor`, and fix anything it reports.

3. Run `bin/b2_saves.py purge --dry-run`, and show the user what the first run would remove.

4. With the user's go-ahead, run `bin/b2_saves.py install-cron`. It copies the script to
   `~/.local/share/mantle-bloom/`, so the job doesn't depend on a worktree, and runs `sync`
   then `purge` hourly. Run `install-cron` again after the script changes.

5. On macOS, `~/Documents` (and `~/Downloads` for browser adoption) is TCC-protected:
   interactive tools prompt once for permission, while background cron or detached agent
   processes fail with `EPERM` without access. Have the user add `/usr/sbin/cron` under
   System Settings > Privacy & Security > Full Disk Access (mentioning it grants all cron
   jobs that access first). Also note that if iCloud "Desktop & Documents Folders" sync is
   enabled, multi-GB saves in `~/Documents/Mantle-Bloom Saves` may upload or be evicted by
   Optimize Mac Storage; `bin/b2_saves.py doctor` warns when iCloud sync is detected.

6. After the next run, read `~/.local/state/mantle-bloom/b2_saves.log`.
