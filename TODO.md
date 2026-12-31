# TODO: continuation plan

For whoever picks this up next, person or Claude. Written 2026-12-31.

This change set adds HUD, Mining and map features plus a local reliability
pass. The earlier feature version worked in local mock mode and an amd64
container; that container validation predates the reliability edits.
Nothing in this change set has been deployed or validated with the game,
on a Mac, or on the old iPad.

## Scope

A personal Star Citizen panel with functions comparable to Spooner
Systems: **HUD, mining and map**. Function matters more than looks.

- No social features.
- No gameplay automation. The player starts every command.
- One service only: the existing bridge. No extra servers or accounts.
- Features stay free.
- Never invent live data. Unknown shows as a dash, doubtful is marked,
  and mock data is always labelled.
- Independent work only: copy no code, design or assets from
  SpoonerSystems-Beta. Its licence forbids it.
- `panel/index.html` must run on old iPad Safari: ES5, no build step, no
  flex `gap`, and a plain value before every CSS `var()`.

**Current authorization:** review and commit intended files locally, then
inspect the Mac read-only and propose a rollout. The previously authorized
Mac Compose rollout remains on hold until its plan is reviewed; preserve
its current state before any later replacement (see next step 3).

**Not authorized:** pushing (the repository is public), publishing,
connecting to the live game, changing security or system settings, and
installing anything beyond the approved `python:3.12-slim` image and the
packages pinned in `bridge/requirements.txt`. Never open or print `.env`
or `connection.json`: they can hold the passphrase.

## Where things are

| File | What to look for |
| --- | --- |
| `bridge/server.py` | `LiveClient._convert` (game to panel), `_pct` (scale guess), `_flight_block`, `MockState`, `MarkerStore`, `STATIC_FILES` |
| `panel/index.html` | `renderHud`, `renderMining`, `QUICK` (quick buttons), the `HUD_PURE` block (tested helpers) |
| `panel/map.html` | `findPlaces`, `contractProgress`, `streamStale` |
| `panel/data/places.json` | Map places and services; its `_note` lists what is unconfirmed |
| `bridge/test_server.py`, `bridge/proto_standin.py`, `panel/tests/panel.test.js` | Tests |
| `Dockerfile`, `docker-compose.yml`, `.dockerignore` | Container setup |
| `README.md` | Setup, topology, how to use the pages |

## Tests — validation snapshot, 2026-12-31

The first table records the earlier local validation reported at handoff,
before the reliability pass below. These results are not Mac or live-game
validation, and do not validate the later reliability edits.

```bash
python3 -B -m unittest bridge/test_server.py
node --expose-internals --test panel/tests/panel.test.js
docker compose --env-file /dev/null config --quiet
git diff --check
```

The Python command above is synthetic-only. The older combined run also
included `bridge/test_gamelog.py`, whose sample tests read a historical game
log; those sample tests were not rerun during this reliability/review pass.
The Compose command is a future check, not an instruction to start Docker
during the current read-only Mac inspection.

| Check | Last result |
| --- | --- |
| Python, on the host | 30 run: 28 passed, 2 skipped (protobuf not installed) |
| Python, in the amd64 image with protobuf 7.37.1 and grpcio 1.86.1 | 30 passed, none skipped; real protobuf wire-presence tests ran |
| Page helpers and ES5 parse | 11 passed |
| Headless Chromium on every page, mock bridge on loopback | 52 checks passed, no script errors. "Live" cases used made-up test frames, not the game |
| Image build (amd64, Docker 29.10.2) | Built from `python:3.12-slim`; no `.env` file inside |
| Mock container on `127.0.0.1:18421` with fresh data | Pages, map data, telemetry, a button press and a saved find all worked; the find survived a new container |
| Compose file | Valid, but the container test used `docker run`, not compose |

The Chromium check was a throwaway script outside the repo. Repeat it
after page changes: open each tab and `/map`, press buttons, save and
delete a find, then stop the bridge and look for NO DATA.

Local reliability pass, also 2026-12-31:

- Added opt-in `BRIDGE_MOCK_ONLY=true`: prevents live TCP/gRPC startup,
  saved auto-connect, manual connect and live actions. Connection-setting
  requests are rejected without rewriting saved settings. The default is
  off, so ordinary behavior is unchanged. Pass it explicitly into the
  Compose service environment for a later mock rollout; a shell variable
  alone is insufficient. No Compose file was changed in this pass.
- Map timeout clears telemetry-derived location, jump origin/progress,
  contract progress, search ordering and controls. Returning from a hidden
  tab cannot replay an expired frame. Manual selections, planned routes
  and deliberately selected danger-flag targets remain available.
- Marker changes become visible only after a successful atomic write;
  failed writes return an error and retain memory/revision/disk state.
  New IDs are collision-checked under the store lock. Old IDs/files remain
  readable; ambiguous duplicate IDs return a conflict without deletion.
  Only a missing file starts empty. Unreadable, malformed or non-list files
  block reads/mutations with a visible error; repair or restore them and
  restart before retrying. They are never silently replaced with an empty
  list. Map and Mining show marker-load failures explicitly.
- Tests use synthetic files, frames, DOM and clock only. No user state was
  copied, and no network, installation, container, commit or rollout ran.

| Reliability-pass check | Result on 2026-12-31 |
| --- | --- |
| `python3 -B -m unittest bridge/test_server.py` | 35 run: 33 passed, 2 wire-presence tests skipped because protobuf is unavailable on this host |
| Node 22.20.0, `--expose-internals --test panel/tests/panel.test.js` | Passed; direct invocation confirmed all 19 tests passed, none skipped, including both pages' ES5 parse |
| Focused `git diff --check` | Passed for changed tracked source/documentation |
| Browser/container/Compose/Mac checks after these edits | Not run; the earlier 52 Chromium checks and amd64 image pass predate this pass |

Node is installed outside PATH at
`/home/us/.nvm/versions/node/v22.20.0/bin/node`. Use that executable with
`--expose-internals`; no installation was needed. The JS tests exercise
actual map functions with a synthetic DOM/clock, not a real browser.

Remaining validation: rerun the changed Python suite with real protobuf
in an approved environment and repeat browser checks against these edits.
Actual Compose execution, Mac architecture and
runtime behavior, gaming-PC access, old-iPad layout/performance and all
live-game behavior remain unvalidated. Live-game testing is not authorized.

## Next steps, in order

1. **Local review and commit.** The owner authorized committing the reviewed
   source, tests and handoff documentation only. No public push. Leave the
   local licence draft uncommitted and without legal effect.
2. **Real protobuf.** The earlier amd64 image run passed all 30 tests,
   including wire presence. The changed suite still needs a new run with
   real protobuf. The current local pass permits no installations or
   containers; do not treat the earlier image pass as a pass of new code.
3. **Docker/Compose, mock only.** Deferred during the local reliability
   pass. Later, preserve the old image and privately verify a quiesced
   volume backup before replacing the existing service. Transfer reviewed
   commits with a local Git bundle, never a public push. Explicitly pass
   `BRIDGE_MOCK_ONLY=true` in a temporary service environment override,
   retaining ignored configuration and the existing named data volume.
   First test Compose using fresh synthetic data, never a user-state copy.
   Check pages, mock buttons, find persistence across recreation, timeout
   and recovery. Keep the old image and original commit for rollback.
   **Rollback gate:** the old image predates `BRIDGE_MOCK_ONLY` and ignores
   that variable. Before rollout, validate an old-image launch that disables
   live transport without rewriting saved connection settings. One candidate
   to test with synthetic storage is isolated Python without site packages
   (`-I -S`, explicitly adding `/app` before running the server), so grpcio
   cannot load, plus a temporary connection-state path. Confirm both saved
   auto-connect and manual connect cannot reach the game. Do not assume this
   works without the old-image test; if unavailable, stop before rollout.
   Do not use `down -v`, cleanup/prune, or overwrite existing backups.
4. **Old iPad.** Open each tab in mock mode. Check layout, scrolling,
   number inputs and speed. An ES5 parse covers none of these.
5. **Mac mini, mock mode.** Repeat step 3 there, then open `/#hud`,
   `/#mining`, `/#mfd` and `/map` in the gaming PC's browser. Keep to
   about five windows per browser.
6. **With the game.** Only once the owner has decided on the transfer
   described under "Setup and open questions". Work through this list:
   - **Percent scale.** Compare fuel, shield, hull and boost with the
     cockpit, at high and low levels. The schema documents no scale;
     `_pct` treats readings up to 1.5 as fractions, so a true 1% would
     show as 100%. That rule is older than this work and is unchanged.
     HUD, Mining, MFD and the Controls status strip mark all these live
     percentages `%?`; mock values show a plain `%` and missing ones a
     dash. Boost reserve is sent raw, and the MFD always multiplies it by
     100 while the HUD uses the `_pct` rule, so the two would disagree if
     the game sends percents. Once the scale is known, fix `_pct` and
     boost reserve together and remove `scale_unverified`.
   - Units of altitude, vertical speed and G.
   - Whether the `QUICK` action names exist. Missing ones are left out.
   - Whether operator mode reads `MINING` in a mining ship.
   - Contract lines in `Game.log`. The sample has none, so those
     patterns in `bridge/gamelog.py` are guesses.
   - FPS and ping, which keep their last value if the game stops
     sending them.

## Later: 3D map and following the ship

The owner wants both. They are separate, because only the first might be
possible with what we have. Neither is promised.

**A. Explore a lightweight 3D map.** First find out whether suitable
place data exists: real positions, with terms that allow this use.
`places.json` can't supply it: its angles and distances are schematic.
If there is no such data, a 3D view could only be a labelled schematic,
and the owner should decide if that is worth having. Then try a small
prototype in the gaming PC's browser. It should:

- be a static page from the existing bridge, with no new service;
- leave the current 2D map as the fallback, and the old iPad on it;
- use independent code. three.js is MIT licensed; VerseTime is GPL-3.0,
  so don't copy its code or data without a licence decision;
- stay light enough not to slow the game.

**B. Live ship-following: blocked.** It needs the ship's position from a
supported source. The vendored schema has no position, coordinate or
rotation field. It has place names, heading, altitude and, during a jump,
distance remaining. Those can't place a ship in space. Check whether the
official SDK's current schema offers a position. If not, stop: do not
estimate coordinates, read game memory or scrape the screen. The 2D map's
existing marker is only a named place, or a point drawn along the jump
line.

## What the game's telemetry doesn't have

- Pitch, roll, direction of travel, targets, top speed, missile state.
- Rock mass, resistance, instability or composition; laser charge; cargo
  fill. It lists hardpoints but not which are mining lasers.
- Coordinates. "Nearest" on the map means fewest route steps.
- A way to tell 0 from "not sent" for some numbers (listed in
  `zero_or_unset`, dotted underline on HUD and Mining) and for all plain
  true/false values, which are not marked.

## Setup and open questions

Preferred setup, prepared but untested: the bridge in Docker on the Mac
mini, lightweight pages in the gaming PC's browser, the game on the PC.
The owner now prefers **no auxiliary PC service**. Prioritize the existing
[read-only SMB Game.log option](README.md#alternative-a-read-only-shared-folder)
instead of `log_agent.py`; the README still describes the agent as its
default, but this preference supersedes that ordering. Nothing has been
shared, mounted or configured during this pass.

### Proposed SMB setup outline — review before any configuration

These are unverified setup steps, not a record of a working Mac deployment.
Sharing/permission changes and live-log testing need separate authorization;
the mock rollout does not authorize them. Do not put credentials into Git,
commands, screenshots or test fixtures.

1. **Resolve the exposure first.** The README shares the game's entire
   `LIVE` directory (usually
   `C:\Program Files\Roberts Space Industries\StarCitizen\LIVE`). Read-only
   access still exposes that folder's contents, not just `Game.log`.
   Investigate whether a share rooted there can restrict the selected SMB
   identity to directory traversal and reading `Game.log`, with other files
   denied by effective filesystem permissions. Check that replacement logs
   inherit the intended access without changing the game's own access.
   Do not assume a file-only share, symlink/hardlink, or separate directory
   will track log replacement. A copy agent would conflict with the current
   no-auxiliary-service preference. If a narrower scope cannot be verified,
   stop for an explicit scope decision before exposing all of `LIVE`.
2. **Prepare the Windows share, only after scope approval.** For the chosen
   directory, use Properties → Sharing → Advanced Sharing, choose a share
   name, then review Permissions. Limit SMB access to the intended account
   with Read only, without Change/Full Control or broad guest/Everyone
   access. Review the Security tab's effective filesystem permissions too:
   share permissions alone do not establish the narrower file scope.
   Preserve the game owner's existing permissions. Exact dialogs and the
   resulting effective access still need verification on the actual PC.
3. **Mount on the Mac.** Follow the README's Finder → Go → Connect to Server
   outline using `smb://<gaming-pc>/<share-name>` and the selected account.
   Verify the actual mount path under `/Volumes`; do not assume it remains
   identical after reconnect or login. Verify read access and absence of
   write/delete access using synthetic fixtures first, never by modifying
   the game's files. Keep credential handling outside this repository.
4. **Prepare the existing bridge's bind mount.** Later, review a Compose
   override mapping that mounted directory to `/gamelog` with `read_only:
   true`, and pass `BRIDGE_GAMELOG_PATH=/gamelog/Game.log` explicitly into
   the service environment. Do not edit or print existing secret files.
   Verify that Docker Desktop can actually see the SMB mount, that a missing
   mount cannot silently become an empty local directory, and that the
   container mount is read-only. A directory bind is preferable to assuming
   a file bind follows replacement of `Game.log`; that behavior is untested.
5. **Verify rotation and recovery with synthetic logs.** Exercise append,
   truncation and replacement/rename, including a replacement of the same
   size; then SMB disconnect/reconnect, PC/Mac sleep and wake, and container
   recreation. Confirm the bridge follows the current file, resumes without
   silently losing or duplicating events, and visibly reports unavailability.
   Check whether a Mac remount leaves Docker holding a stale bind mount and
   whether recreation is required. README retry/rotation descriptions are
   intended behavior, not verified SMB/Mac results. Real-game logs remain
   outside current testing authorization.

- **Sending telemetry to the Mac.** The telemetry and passphrase cross
  the home network unencrypted. How CIG's terms treat this transfer is
  unresolved. The owner chose to prepare it for personal use. Make no
  claim of compliance. Mock mode sends no game data.
- **Panel access.** Port 8420 has no login, so anyone who can reach it
  can press buttons. Don't expose it to the internet.
- **Container user.** The bridge runs as root in its container. Changing
  that also means changing who owns the `bridge-data` volume.
- **Game schema.** `bridge/proto` says it was extracted from the game
  client by Sokren's sc-telemetry-deck; `bridge/gen` is generated from
  it. Both were added on 2026-12-19 without a licence file. CIG publishes
  schemas at the same paths in `cig-oss/starcitizen-sdk`. The copies have
  not been compared, so assume no version match and don't replace them
  without asking. Before sharing the project, check that repository's
  `SCHEMAS.md`, Developer Terms and Licence for required notices.
- **Licence.** The local, uncommitted `docs/license-draft.md` is for review
  and has no effect.
  Leaflet and CIG materials keep their own terms.
- **Runtime files.** Without Docker, the bridge writes `markers.json` and
  `qtnames.json` into `bridge/`, and `.gitignore` doesn't list them.
- **UEX prices** are out of scope for now: they need an account token and
  have quotas.
