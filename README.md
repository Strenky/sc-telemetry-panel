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
                     live gRPC client, persisted connection settings
bridge/requirements.txt  grpcio + protobuf pins
bridge/proto/        the game's telemetry .proto files (vendored; extracted
                     from the game client by Sokren's sc-telemetry-deck —
                     the schema is CIG's and may change with any patch)
bridge/gen/          Python stubs generated from bridge/proto (do not edit)
panel/index.html     single-file panel UI (no build step, old-Safari friendly)
```

## Run it

```bash
cd star-citizen-telemetry-panel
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

## How mock mode works

`MOCK_MODE=true` is set in `docker-compose.yml`. In mock mode the bridge:

- Streams fake telemetry over Server-Sent Events at ~5 updates/sec
  (`GET /api/telemetry`): ship name, speed, quantum state (it spools, jumps
  and cools down on a loose cycle), fuel %, shield %, CrimeStat, FPS, ping.
- Serves a representative list of ~24 triggerable actions grouped into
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
