# TODO: continuation plan

For whoever picks this up next, person or Claude. Written 2026-12-31.

HUD, Mining and map features plus a local reliability pass are done and
running on the Mac mini. On 2026-12-31 the owner used it with the live
game and on the iPad, and reported both working. The checks still open
are under "Next steps".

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

**Owner decisions, 2026-12-31:** pushing this work to the public
repository; running it on the Mac; sending telemetry and the passphrase
unencrypted over the home network; and sharing the game's whole `LIVE`
folder read-only with the Mac.

**Still ask first:** triggering actions in the live game, changing
security or system settings, and installing anything beyond the approved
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
| Python with the pinned protobuf and grpcio, x86-64 Linux | 58 passed, none skipped |
| `test_server.py` without protobuf | 48 run, 2 wire-presence tests skipped |
| Page helpers, map jumps, routes and events, ES5 parse | 26 passed |
| Headless Chromium, mock-only bridge laid out as in the Dockerfile | 34 checks passed: every tab at 1024 and 768 px, `/map`, a button press, a find saved, kept across a restart and deleted, NO DATA after a stop, recovery |
| Compose file and image build on the Mac (arm64) | Valid; built |
| Python suite inside that image | 49 passed, none skipped |
| Mac service in mock-only mode, Chromium on the gaming PC | 14 checks passed: pages, a button press, a find kept across a container recreation, open pages recovering. Saved settings unchanged |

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

1. **Done: Docker on this code.** Built and run on the Mac.
2. **Done: Mac mini.** Mock-only checks passed, then the guard was turned
   off, so the bridge connects when the game runs. For later updates, use
   the existing clone: the volume's name comes from the folder's name, so
   a clone in a different folder would start with empty data.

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
3. **Done: gaming PC and iPad.** Owner's report, 2026-12-31. Keep to
   about five windows per browser.
4. **With the game.** Seen live in an Anvil Arrow: ship, location, 191
   actions and log events, and landing gear pressed from the panel
   (`OK`). Every `QUICK` action name exists. Left to check:
   - **Percent scale.** Compare fuel, shield, hull and boost with the
     cockpit, at high and low levels. The schema documents no scale;
     `_pct` treats readings up to 1.5 as fractions, so a true 1% would
     show as 100%. That rule is older than this work and is unchanged.
     HUD, Mining and the Controls status strip mark all these live
     percentages `%?`; mock values show a plain `%` and missing ones a
     dash. Boost reserve is sent raw and the HUD applies the `_pct` rule to
     it. Once the scale is known, fix `_pct` and
     boost reserve together and remove `scale_unverified`.
     Compared with the cockpit at 96% hydrogen and full boost: they
     match. Quantum fuel read 86 there and 87 here (86.7, rounded).
     Seen live: a full boost reserve arrives as 1.0, so that one looks
     like a fraction. Low readings are still needed.
   - Units of altitude and vertical speed away from the ground. Speed,
     heading, G and a 9 m radar altitude matched the cockpit.
   - ATC Request returned `OK`, and the Spool Quantum light matched the
     drive in a MOLE. It follows the drive's state, because
     `master_mode.spooled` is true in SCM with the drive idle.
   - The map after a jump is stopped half way. The feed has no
     coordinates and drops the destination, so the ship is drawn at the
     share of the distance covered and marked as an estimate until the
     feed names a place. Reloading the map in open space forgets it.
     Tested with made-up frames; still to be seen in the game.
   - A target picked in the game's map. The feed has no destination until
     the drive starts, so the bridge takes the point id from `Game.log`
     and learns its name on arrival at the final destination
     (`qtnames.json`). Until a place has been jumped to once, the panel
     says only that a target is set. Jumps started by aiming, without
     picking on the game's map, are not logged. Levski's id was the same in two
     sessions on 2026-12-31; not known to survive a game patch.
   - **The Nyx chart does not match the game.** The in-game map shows
     Nyx I, the Glaciem ring with Levski, transit points, gateways,
     People's Service Stations Theta, Lambda and Alpha, and QV Breaker
     stations. `places.json` has Nyx III and Delamar, and Theta sits
     where the panel guessed.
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

Current setup: the bridge in Docker on the Mac
mini, lightweight pages in the gaming PC's browser, the game on the PC.
The owner now prefers **no auxiliary PC service**. Prioritize the existing
[read-only SMB Game.log option](README.md#alternative-a-read-only-shared-folder)
instead of `log_agent.py`; the README still describes the agent as its
default, but this preference supersedes that ordering.

### Game.log over SMB — status, 2026-12-31

The gaming PC shares `LIVE` read-only as `SCLIVE`, with a local account
made for it. The Mac mounts it in Finder, and an untracked
`docker-compose.override.yml` there maps `/Volumes` into the bridge (see
the README). Never put the password in Git, commands or screenshots.

Tested with small made-up logs through the real share and Docker:

- The share is read-only on the Mac and in the container.
- New lines and a replaced log, even one of the same size, are seen
  within about 2 seconds.
- While a program keeps the file open, as the game does, Docker's view of
  its size freezes, and ordinary reads stop there too. The bridge missed
  live events this way. It now uses `O_DIRECT` reads. Those return
  nothing if they start past the frozen size, so each starts at or before
  it. A first version without that rule replayed old events in the live
  game. The current one read every line once with the size frozen for 40
  seconds; it has not yet run through a real play session.
- After a forced disconnect the bridge reports the log as not found.
- With `SCLIVE` mapped directly, a container cannot start while the share
  is missing. With `/Volumes` mapped, it starts and waits.

- After a reconnect the bridge finds the log again without a restart.

Still to check: lines written during a dropout, on the real share; and
the Mac reconnecting by itself after sleep or a restart. Mounting from an
SSH session did not work; Finder's Connect to Server did.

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
