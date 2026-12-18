# Star Citizen iPad Telemetry Panel — Test Rig

A scaffold for a touch panel (old iPad, or any browser) that shows live ship
telemetry and fires ship actions through a small bridge server. **Right now
everything is mock data** — no connection to the game yet. The point of this
rig is to click-test the panel and the bridge plumbing first.

## Layout

```
docker-compose.yml   one `bridge` service, port 8420
.env.example         copy to .env for live-mode settings (gitignored)
Dockerfile           python:3.12-slim, stdlib only, no pip installs
bridge/server.py     serves the page, SSE telemetry stream, action endpoints
panel/index.html     single-file panel UI (no build step, old-Safari friendly)
```

## Run it

```bash
cd star-citizen-telemetry-panel
docker compose up --build
```

No Docker handy? The bridge is plain Python 3 stdlib:

```bash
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

## Planned live-mode wiring (future work — not implemented)

1. In the game: Options → FOIP / Game Telemetry — enable Game Telemetry
   (and Game Telemetry Actions), allow network connections, and note the
   **passphrase**.
2. Copy `.env.example` to `.env` on the Docker host (`.env` is gitignored,
   so the passphrase never gets committed) and set `TELEMETRY_HOST` for
   where the bridge runs:
   - **On the gaming PC:** leave the default, `host.docker.internal`.
     The game's telemetry service is a gRPC server on the host at
     `127.0.0.1:2942`, and a container can't see the host's localhost
     directly — `docker-compose.yml` maps that name (`extra_hosts:
     host-gateway`; Docker Desktop on Windows/Mac provides it natively).
   - **On another machine:** set `TELEMETRY_HOST` to the gaming PC's LAN
     IP. The game must have network connections allowed in its telemetry
     settings, and Windows Firewall on the gaming PC must allow inbound
     TCP 2942.
   Then fill in `TELEMETRY_PASSPHRASE` in `.env`.
3. The bridge will then:
   - subscribe to `TelemetryStream` (~20 updates/sec) and re-publish to the
     panel over the same SSE endpoint,
   - build the button picker from the game's own `ListTriggerableActions`
     (the real list is ~191 actions — the mock list is just a stand-in),
   - forward panel presses via `TriggerGameAction`.
4. Set `MOCK_MODE=false` in `.env` once the gRPC client lands. Until then the bridge
   serves mock data regardless, so nothing can accidentally poke the game.
