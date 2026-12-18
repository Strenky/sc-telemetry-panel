# Star Citizen iPad Telemetry Panel — Test Rig

A scaffold for a touch panel (old iPad, or any browser) that shows live ship
telemetry and fires ship actions through a small bridge server. **Right now
everything is mock data** — no connection to the game yet. The point of this
rig is to click-test the panel and the bridge plumbing first.

## Layout

```
docker-compose.yml   one `bridge` service, port 8420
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

- **This PC:** http://localhost:8420
- **iPad / another device on the LAN:** find this PC's LAN IP
  (e.g. `ipconfig` on Windows → IPv4 address, often `192.168.1.x`), then open
  `http://192.168.1.x:8420` in the iPad's browser. If it doesn't load, check
  the PC firewall allows inbound TCP 8420.
- Add it to the iPad home screen (Share → Add to Home Screen) for a
  full-screen, app-like panel.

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
2. The game's telemetry service is a gRPC server listening on the **host** at
   `127.0.0.1:2942`. A container can't see the host's localhost, so the bridge
   will dial `host.docker.internal:2942` instead — `docker-compose.yml`
   already maps that name (`extra_hosts: host-gateway`; Docker Desktop on
   Windows/Mac provides it natively) and carries `TELEMETRY_HOST`,
   `TELEMETRY_PORT` and `TELEMETRY_PASSPHRASE` env vars ready to fill in.
3. The bridge will then:
   - subscribe to `TelemetryStream` (~20 updates/sec) and re-publish to the
     panel over the same SSE endpoint,
   - build the button picker from the game's own `ListTriggerableActions`
     (the real list is ~191 actions — the mock list is just a stand-in),
   - forward panel presses via `TriggerGameAction`.
4. Set `MOCK_MODE=false` once the gRPC client lands. Until then the bridge
   serves mock data regardless, so nothing can accidentally poke the game.
