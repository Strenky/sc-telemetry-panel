# TODO: continuation plan

For whoever picks this up next, person or Claude. Written 2026-12-31.

HUD, Mining and map features plus a local reliability pass are done and
tested in mock mode on Linux. Nothing here has been validated on a Mac,
on the old iPad, or with the game.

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

**Current authorization:** the owner approved finishing the local work and
pushing it to the public repository (2026-12-31). The owner runs the Mac
rollout, using next step 2.

**Not authorized:** connecting to the live game, changing security or
system settings, and installing anything beyond the approved
`python:3.12-slim` image and the packages pinned in
`bridge/requirements.txt`. Never open or print `.env`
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

## Tests — results on 2026-12-31

```bash
python3 -B -m unittest bridge/test_server.py bridge/test_gamelog.py
node --expose-internals --test panel/tests/panel.test.js
docker compose --env-file /dev/null config --quiet
git diff --check
```

| Check | Result |
| --- | --- |
| Python with the pinned protobuf and grpcio, x86-64 Linux | 49 passed, none skipped |
| `test_server.py` without protobuf | 42 run, 2 wire-presence tests skipped |
| Page helpers and ES5 parse | 19 passed |
| Headless Chromium, mock-only bridge laid out as in the Dockerfile | 34 checks passed: every tab at 1024 and 768 px, `/map`, a button press, a find saved, kept across a restart and deleted, NO DATA after a stop, recovery |
| Pinned packages for Apple Silicon | Prebuilt Linux arm64 wheels exist; not run |
| Docker build and Compose | **Not run on this code.** Docker was unavailable. An earlier amd64 image built and ran |

The Chromium check is a throwaway script outside the repo; repeat it after
page changes.

Behaviour worth knowing:

- `BRIDGE_MOCK_ONLY=true` blocks every live connection, whatever is saved
  or pressed. It is off by default and Compose now passes it through.
- Marker changes show only after a successful atomic write. An unreadable
  marker file blocks changes with an error until it is repaired and the
  bridge restarted; it is never replaced with an empty list.
- The Game.log tailer recognises a log by its opening bytes, not its
  inode. After an outage it resumes where it stopped; a new session's log
  is read from the top. Restarting the bridge still starts at the end of
  the log, so lines written while it was down are not shown.

## Next steps, in order

1. **Docker on this code.** Run the Compose check above and a build. The
   Mac rollout below does both.
2. **Mac mini, mock mode first.** Run these in the existing clone on the
   Mac. The volume's name comes from the folder's name, so a clone in a
   different folder would start with empty data.

   ```bash
   git status --short && git rev-parse HEAD    # note the commit
   mkdir -p -m 700 ~/sc-bridge-backup
   docker compose stop
   docker run --rm --volumes-from sc-telemetry-bridge \
     -v ~/sc-bridge-backup:/backup python:3.12-slim \
     tar czf /backup/data-before.tgz -C /data .
   tar tzf ~/sc-bridge-backup/data-before.tgz  # lists the saved files
   git pull --ff-only
   BRIDGE_MOCK_ONLY=true docker compose up -d --build
   ```

   The backup can contain the passphrase: keep it private and don't
   overwrite it. Check the pages, a button, and a find that survives
   `BRIDGE_MOCK_ONLY=true docker compose up -d --force-recreate`.
   Afterwards plain `docker compose up -d` turns the guard off, and the
   bridge then auto-connects if that was the saved setting. To roll back:
   `git switch --detach <noted commit>` and
   `docker compose up -d --build`; that older code ignores the guard.
   Never use `docker compose down -v`: it deletes the saved data.
3. **Gaming PC.** Open `/#hud`, `/#mining`, `/#mfd` and `/map` from the
   Mac's address. Keep to about five windows per browser.
4. **Old iPad.** Open each tab in mock mode. Check layout, scrolling,
   number inputs and speed. An ES5 parse covers none of these.
5. **With the game.** Only once the owner has decided on the transfer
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
5. **Verify rotation and recovery with synthetic logs.** Unit tests cover
   these on local files; the real share and mount are untested. Exercise append,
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
- **UEX prices** are out of scope for now: they need an account token and
  have quotas.
