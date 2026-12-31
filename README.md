# Star Citizen iPad Telemetry Panel — Test Rig

A touch panel (old iPad, or any browser) that shows live ship telemetry
and fires ship actions through a small bridge server. The bridge speaks
to the game's own telemetry service (gRPC, `GameTelemetryService` on
port 2942) when connected, and falls back to mock data whenever it is
not — the panel badge always says which one you are looking at.

## Layout

```
docker-compose.yml   one `bridge` service, port 8420, bridge-data volume
.env.example         copy to .env for live-mode settings (gitignored)
Dockerfile           python:3.12-slim + grpcio/protobuf from requirements
bridge/server.py     serves the page, SSE telemetry stream, action endpoints,
                     live gRPC client, persisted connection settings,
                     persisted panel layout (profiles/sections/buttons)
docs/                panel-layout-strategy.md — layout/profile/state design
                     and the decisions it was built to
bridge/requirements.txt  grpcio + protobuf pins
bridge/proto/        the game's telemetry .proto files (vendored; extracted
                     from the game client by Sokren's sc-telemetry-deck —
                     the schema is CIG's and may change with any patch)
bridge/gen/          Python stubs generated from bridge/proto (do not edit)
panel/index.html     single-file panel UI (no build step, old-Safari friendly):
                     Controls, HUD, Mining and MFD tabs
panel/map.html       star map
bridge/test_*.py, panel/tests/  tests (never served, not in the image)
TODO.md              remaining work, known gaps, how to resume
```

## Run it

```bash
cd sc-telemetry-panel
docker compose up --build
```

No Docker handy? Install the two Python deps and run the bridge directly:

```bash
pip install -r bridge/requirements.txt
python3 bridge/server.py   # serves on port 8420
```

## Open it

- **The machine running Docker:** http://localhost:8420
- **iPad / another device on the LAN:** find that machine's LAN IP
  (`ipconfig` on Windows, `ipconfig getifaddr en0` on a Mac, `ip addr` on
  Linux — often `192.168.1.x`), then open `http://192.168.1.x:8420` in the
  iPad's browser. If it doesn't load, check the Docker host's firewall
  allows inbound TCP 8420.
- Add it to the iPad home screen (Share → Add to Home Screen) for a
  full-screen, app-like panel.

## Run it on another machine (Mac mini, Omarchy laptop, ...)

The bridge does not have to run on the gaming PC. Clone the repo on any
machine with Docker, `docker compose up --build`, and point the iPad at
that machine's IP on port 8420. In mock mode the result is identical
wherever it runs, and an always-on machine (a Mac mini, say) has the quiet
advantage that the panel is up whenever you sit down to fly, without
Docker needing to be running on the gaming PC first.

The only place the host choice matters is live mode — see below.

### Bridge on the Mac mini, screens on the gaming PC

> **Untested.** This is the intended setup, but it has not been run on a
> Mac or with the live game. See `TODO.md` for what is left to check.

```
gaming PC                                Mac mini
  Star Citizen (telemetry, TCP 2942) <---  bridge container (port 8420)
  browser windows                    --->  pages, telemetry, button presses
  log_agent.py (optional)            --->  Game.log lines
```

| Runs in Docker | Runs on the host |
| --- | --- |
| The bridge: pages, telemetry stream, map data, saved settings | The game, the browsers, and `log_agent.py` (it reads a file in the game's folder) |

Open one browser window per screen on the gaming PC:
`http://<mac-ip>:8420/#hud`, `/#mining`, `/#mfd`, `/#controls` and `/map`.

- **About five windows per browser.** Each holds a connection open, and
  browsers allow about six to one address. A sixth window can leave
  button presses waiting. The iPad has its own allowance.
- **Telemetry leaves the gaming PC in this setup**, along with the
  passphrase. The game's service does not encrypt either, and the
  bridge's own pages are plain HTTP with no login: anyone who can reach
  port 8420 can see the panel and press its buttons. Use a home network
  you trust and never forward these ports to the internet.
- This is off until you turn it on: allow network connections in the
  game, open TCP 2942 on the gaming PC, and connect from the panel.
- **CIG's terms:** how they treat sending telemetry from the PC to a Mac
  is unresolved. This project makes no claim either way.
- On the Mac, Docker Desktop has to be running, and the Mac awake, for
  the screens to work.

## HUD and Mining

**HUD** shows heading, speed, altitude, vertical speed, G, quantum
progress, fuel, boost, hull, shields, weapon readiness, warning lights
and flight aids, with quick buttons for common flight actions.

**Mining** shows operator mode, hardpoints, location and altitude, with
buttons for mining mode, laser type and consumables. **Log a find**
saves a resource, an optional SCU amount and a note at your current
place. Finds stay on your bridge until you delete them and appear on the
star map. A setting in the ⚙ drawer opens Mining when the game enters
mining mode and goes back afterwards. It only changes the page; nothing
is ever pressed for you.

What the readings mean:

- **—** the game isn't reporting it, or data has stopped arriving. After
  2.5 seconds without data the badge says NO DATA.
- **%?** unverified. The game doesn't document the scale of its fuel,
  hull, shield and boost readings, so the number could be wrong. Check
  the cockpit. The MFD tab and the Controls status strip use the same
  mark.
- **0 with a dotted line** the game may have sent 0 or nothing at all. Its format
  can't tell those apart for some numbers (the bridge lists them in
  `zero_or_unset`).

The game's telemetry has no pitch or roll, targets, rock mass,
resistance or composition, laser charge, or cargo fill, so no page
shows them.

## How mock mode works

For a strictly mock-only run, explicitly set `BRIDGE_MOCK_ONLY=true` in
the bridge process/container environment. It blocks saved auto-connect,
manual connection requests and live action transport. Connection-setting
requests return an error without changing saved settings; mock actions
still work. The guard is off by default. `MOCK_MODE=true` alone is only a
startup default and can be overridden by saved connection intent.
For Compose, set `BRIDGE_MOCK_ONLY=true` in `.env`, or for one run:
`BRIDGE_MOCK_ONLY=true docker compose up -d --build`. Running plain
`docker compose up -d` afterwards turns the guard off again.

`MOCK_MODE=true` is set in `docker-compose.yml`. In mock mode the bridge:

- Streams fake telemetry over Server-Sent Events at ~5 updates/sec
  (`GET /api/telemetry`): ship name, speed, quantum state (it spools, jumps
  and cools down on a loose cycle), fuel %, shield %, CrimeStat, FPS, ping.
- Serves a representative list of 30 triggerable actions grouped into
  Flight / Systems / Mining / Cargo-Doors (`GET /api/actions`).
- Acknowledges button presses without touching the game
  (`POST /api/trigger {"id": "..."}`), logs them to the bridge console, and
  the panel shows a confirmation line with a timestamp.
- Lets you switch the mock ship between the **RSI Galaxy** and the
  **Argo MOLE** from the panel (`POST /api/ship {"ship": "galaxy"|"mole"}`).

## Live mode

The bridge connects to `sc.game.telemetry.v1.GameTelemetryService` on the
gaming PC (port 2942), sending the passphrase as gRPC metadata
(`authorization: Bearer <passphrase>`) on every call. It subscribes to
`TelemetryStream` and re-publishes to the panel over the same SSE
endpoint, builds the button list from the game's own
`ListTriggerableActions` (~191 actions in 5.0), and forwards panel
presses via `TriggerGameAction`, reporting the game's own status back
(OK, MAP_INACTIVE, FILTERED, FAILED, ...).

### Connecting

The gaming PC's address is set **on the panel page** (the PC has a
dynamic IP): type the host and port in the settings area and press
**Connect**. The bridge persists the choice server-side
(`connection.json` in the `bridge-data` Docker volume) and reconnects
automatically after restarts. The status line always shows one of
MOCK / CONNECTING / LIVE / ERROR with the precise failing layer when
there is one (TCP unreachable vs gRPC auth vs stream).

The **passphrase** is set on the panel page too: type it into the
settings area's passphrase field and press **Save** (or just press
Connect — a typed passphrase is saved then as well). It is stored in
the same persisted `connection.json`, survives restarts, and wins over
`TELEMETRY_PASSPHRASE` in `.env`, which remains the first-boot
default. Leaving the field blank keeps the saved passphrase; **Clear**
removes the panel-saved one (the `.env` default, if any, then applies
again). The panel only ever shows whether a passphrase is set — the
bridge never sends the value back, never logs it, and the state file
is gitignored runtime state, never committed.

### One-time setup on the gaming PC and Docker host

1. In the game: Options → FOIP / Game Telemetry — enable **Game
   Telemetry** and **Game Telemetry Actions**, allow **network
   connections**, and note the **passphrase** (the menu entry copies it).
2. On the gaming PC: allow **inbound TCP 2942** in Windows Firewall.
3. On the Docker host: either save the passphrase from the panel's
   settings area (step above — no file editing needed), or copy
   `.env.example` to `.env` (gitignored — the passphrase never gets
   committed) and set `TELEMETRY_PASSPHRASE` there as the default.
   Set `MOCK_MODE=false` in `.env` so the bridge auto-connects on
   boot. After editing `.env`, recreate the container so it picks the
   values up: `docker compose up -d`.
   - Bridge on the gaming PC itself: `TELEMETRY_HOST` can stay
     `host.docker.internal`.
   - Bridge on another machine (the Mac mini): the panel's settings
     area holds the gaming PC's LAN IP; `TELEMETRY_HOST` in `.env` is
     only the first-boot default.

Mock data is served whenever no live stream is flowing, whatever
`MOCK_MODE` says, and the panel's badge shows MOCK DATA in that case —
so a dead game connection can never look like real telemetry.

## Game log from the gaming PC

The telemetry stream doesn't carry everything: contract updates,
quantum targets and arrivals, and location changes are written to
the game's `Game.log` instead. The bridge parses those lines
(`bridge/gamelog.py`, patterns built from a real sample in
`bridge/samples/`) and shows them in the map page's **EVENTS** card.
There are two ways to feed it the log; the agent is the default
because it asks nothing of the game's folder sharing.

### Default: the log agent on the gaming PC

`bridge/log_agent.py` is a tiny standard-library script that tails
`Game.log` once a second at below-normal priority (no GPU, well
under 1% CPU) and posts new lines to the bridge. It needs a shared
token: set `BRIDGE_EVENTS_TOKEN` in the bridge's `.env` to a long
random string, recreate the container (`docker compose up -d`), then
on the gaming PC run:

```
python log_agent.py --log "C:\Program Files\Roberts Space Industries\StarCitizen\LIVE\Game.log" --bridge http://192.168.1.114:8420 --token <the same token>
```

(Copy `log_agent.py` to the gaming PC first; the `--log` default is
already the standard install path, so it can be left out.) The
bridge rejects posts without the right token (401) and never logs
it. If the bridge is unreachable the agent keeps at most the last
200 lines and retries; when the game restarts and writes a fresh
log, the agent reads the new file from the top.

### Alternative: a read-only shared folder

Nothing runs on the gaming PC with this option; the bridge tails
the file itself.

1. On Windows, share only the game's `LIVE` folder
   (`C:\Program Files\Roberts Space Industries\StarCitizen\LIVE`)
   as read-only, and only to one user.
2. On the Mac, connect to it in Finder (Go → Connect to Server,
   `smb://<user>@<gaming-pc>/<share name>`) so it appears under
   `/Volumes`. Save the password in the keychain so it can reconnect.
3. Next to `docker-compose.yml`, create `docker-compose.override.yml`
   (gitignored, and read automatically), using your share's name:

   ```yaml
   services:
     bridge:
       environment:
         BRIDGE_GAMELOG_PATH: "/volumes/SCLIVE/Game.log"
       volumes:
         - /Volumes:/volumes:ro
   ```

   Then run `docker compose up -d`. Map `/Volumes`, not the share
   itself: with the share mapped directly, the container won't start
   while the gaming PC is off. The container can then also read any
   other drive connected to the Mac.

The bridge checks the file every second and reads only new bytes. A
new log (game restart) is read from the top, and the file is never
written to or held open. If the share is unreachable, the EVENTS card
shows "Game log: not found" and the bridge retries every 10 seconds;
when it comes back, reading resumes where it stopped.

With neither option configured, mock mode invents plausible events
on a loose timer so the card can be tested without the game.

## Star map extras: learned places, contracts, danger flags

The star map lives at `/map` (open it in Chrome on the gaming PC).

- **Learned places.** When the game names a destination or location
  that `panel/data/places.json` doesn't have (for example "People's
  Service Station Theta" in Nyx), the map adds it straight away as a
  dashed "?" pin on the system's edge, or next to the body the feed
  put it under, and saves it in `learned_places.json` next to
  `markers.json`. Select it and use **Place this** to put it next to
  the right planet, moon or station; **Copy for places.json** gives
  the entry to paste into the shipped list by hand. The bridge never
  writes `places.json`.
- **After a jump** between systems, the ship's route starts at that
  system's jump point. With no known starting point, the ship sits
  on the line toward the destination, scaled from the distance left.
- **Contracts.** The CONTRACTS card builds active contracts from the
  Game.log contract events and the feed's contract. Place names
  inside objectives ("a debris field above Clio") become stops;
  anything it can't place is listed under "Unknown places". **Plan
  stops** orders them by the fewest route steps and numbers them on
  the map.
- **Find a place.** Search by name or by a resource you logged, or pick a
  service above the map ("mining sale"). Results are ordered by fewest
  route steps, not distance: the feed has no coordinates. Services come
  from `places.json`, so they are only as complete as that list.
- **Mining finds** show as green rings. A find saved while the game named
  only the system appears in the list but has no pin.
- **Danger flags.** **Flag danger here** (on the selected place, or
  on NAVIGATION for where you are) saves a pirates, interdiction or
  other flag. Flags are yours only, kept on your bridge, and drop off
  after an hour. A route through a flagged place shows a warning on
  that step.

In Docker, `BRIDGE_MARKERS_FILE` points at `/data/markers.json`, so
markers, learned places and quantum-target names all survive a
container rebuild in the `bridge-data` volume.

## Panel layout: profiles, sections, stateful buttons

The button grid is driven by a **layout document** stored server-side
(`layout.json` in the `bridge-data` volume; `GET/POST /api/layout`),
seeded on first run with starter profiles for the whole hangar — RSI
Galaxy, Argo MOLE, C8 Pisces, Ursa Medivac, RSI Salvation, Drake
Golem, MOTH, Aegis Gladius, F7C-M Super Hornet Mk II, Argo RAFT,
Anvil Arrow, Mirai Fury — plus an "All Ships" fallback. Each profile
is a set of **sections** (titled tile grids); each button is just a
reference to a game action plus an optional **state binding**.

- **Slim bar + drawer**: the main view is one ~40px bar (connection
  dot, ship, profile, FPS/ping) over the sections. The ⚙ drawer holds
  the profile picker, the display toggle for the status strip
  (default off), the mock ship switcher, and the connection settings.
- **Profiles auto-follow the ship** in the telemetry stream (matched
  on the vehicle's `class_name`, tolerantly — substring keys like
  `galaxy`/`mole`). Picking a profile in the drawer **pins** it until
  you tap "Auto (follow ship)" again.
- **Edit mode** (✎ in the bar) is deliberately separate from Use mode:
  in Edit mode tiles never fire. You get per-tile ◀ ▶ reorder arrows
  and ✕, a tile editor (label, state binding, invert, move between
  sections), per-section rename / column count / reorder / delete, an
  add-button picker fed by the real action list, and add-section /
  add-profile. Every change auto-saves to the bridge.
- **Multi-screen safety**: the layout document carries a revision
  (`rev`) that increments on every accepted save. A screen left open
  on an old layout cannot overwrite a newer one — its save is refused
  (HTTP 409), it refreshes to the saved layout, and it tells you to
  redo that edit. Screens also notice layout changes made elsewhere
  (the telemetry stream carries `layout_rev`) and reload the layout
  automatically. After upgrading the bridge, refresh each open panel
  screen once so it picks up the new page.
- **Stateful tiles**: the SSE payload carries a `states` dict built
  from the proto's vehicle state (lights, gear/VTOL deployment, door
  open/lock, power bools, master mode, quantum, IFCS `Availability`
  pairs, weapon settings, countermeasure counts). Bound tiles light up
  when on, pulse amber while deploying/cooling down, grey out when the
  ship reports the system unavailable, and show counts as a badge.
  Mock mode fakes the same dict and flips it when mock buttons fire,
  so all of this is testable without the game.

Design and rationale: `docs/panel-layout-strategy.md`.

## Tests

No game, network or extra packages needed:

```bash
python3 -m unittest bridge/test_server.py bridge/test_gamelog.py
node --expose-internals --test panel/tests/panel.test.js
```

Without protobuf installed, two tests of real wire behaviour are skipped
and the rest use stand-in messages. Install `bridge/requirements.txt` to
run them all.
