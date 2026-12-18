#!/usr/bin/env python3
"""
Star Citizen Telemetry Panel — bridge server (scaffold).

Stdlib only. Serves the panel page, streams MOCK telemetry over SSE,
and accepts mock action triggers. No real game connection yet:

  Live mode (future): replace MockState/actions with a gRPC client to
  the game's telemetry service at TELEMETRY_HOST:TELEMETRY_PORT
  (host.docker.internal:2942 — the game listens on the host's localhost),
  presenting TELEMETRY_PASSPHRASE from the game's FOIP/telemetry settings.

Endpoints:
  GET  /                panel page
  GET  /api/actions     mock triggerable-action list (grouped)
  GET  /api/telemetry   SSE stream of mock telemetry (~5 updates/sec)
  POST /api/ship        {"ship": "galaxy"|"mole"}  switch mock ship
  POST /api/trigger     {"id": "flight.gear"}      trigger mock action -> ack
"""

import json
import os
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("BRIDGE_PORT", "8420"))
MOCK_MODE = os.environ.get("MOCK_MODE", "true").lower() == "true"
HERE = os.path.dirname(os.path.abspath(__file__))
# In Docker the page is copied next to the server; locally it lives in ../panel
PAGE_CANDIDATES = [os.path.join(HERE, "index.html"),
                   os.path.join(HERE, "..", "panel", "index.html")]

# ---------------------------------------------------------------- mock data

SHIPS = {
    "galaxy": {"name": "RSI Galaxy", "role": "Hauler", "max_speed": 138},
    "mole":   {"name": "Argo MOLE", "role": "Mining", "max_speed": 160},
}

# Representative subset of plausible triggerable actions, grouped.
# Live mode will build this list from the game's ListTriggerableActions call.
ACTIONS = [
    {"group": "Flight", "id": "flight.gear",        "label": "Landing Gear"},
    {"group": "Flight", "id": "flight.vtol",        "label": "VTOL Mode"},
    {"group": "Flight", "id": "flight.scm",         "label": "SCM Mode"},
    {"group": "Flight", "id": "flight.nav",         "label": "NAV Mode"},
    {"group": "Flight", "id": "flight.spool",       "label": "Spool Quantum Drive"},
    {"group": "Flight", "id": "flight.boost",       "label": "Boost"},
    {"group": "Flight", "id": "flight.decouple",    "label": "Decoupled Mode"},
    {"group": "Flight", "id": "flight.speedlimiter", "label": "Speed Limiter"},
    {"group": "Systems", "id": "sys.power",         "label": "Power On/Off"},
    {"group": "Systems", "id": "sys.shields",       "label": "Shields Up"},
    {"group": "Systems", "id": "sys.weapons",       "label": "Weapons Power"},
    {"group": "Systems", "id": "sys.engines",       "label": "Engines Power"},
    {"group": "Systems", "id": "sys.lights",        "label": "Exterior Lights"},
    {"group": "Systems", "id": "sys.selfstatus",    "label": "Self Status"},
    {"group": "Mining", "id": "mine.laser",         "label": "Mining Laser"},
    {"group": "Mining", "id": "mine.jettison",      "label": "Jettison Cargo"},
    {"group": "Mining", "id": "mine.fracture",      "label": "Fracture Mode"},
    {"group": "Mining", "id": "mine.extract",       "label": "Extraction Mode"},
    {"group": "Mining", "id": "mine.saddlebags",    "label": "Eject Saddle Bags"},
    {"group": "Cargo/Doors", "id": "door.ramp",     "label": "Rear Ramp"},
    {"group": "Cargo/Doors", "id": "door.bay",      "label": "Cargo Bay Doors"},
    {"group": "Cargo/Doors", "id": "door.all",      "label": "Open All Doors"},
    {"group": "Cargo/Doors", "id": "door.lock",     "label": "Lock All Doors"},
    {"group": "Cargo/Doors", "id": "door.elevator", "label": "Cargo Elevator"},
]


class MockState:
    """Fake ship state that drifts plausibly so the panel feels alive."""

    def __init__(self):
        self.lock = threading.Lock()
        self.ship = "galaxy"
        self.speed = 0.0
        self.quantum = "Idle"          # Idle | Spooling | In Quantum | Cooldown
        self.fuel = 87.4               # %
        self.shields = 100.0           # %
        self.crimestat = 0
        self.fps = 58
        self.ping = 32                 # ms
        self._qtimer = 0

    def set_ship(self, key):
        with self.lock:
            if key in SHIPS:
                self.ship = key
                self.speed = 0.0
                self.quantum = "Idle"
                return True
            return False

    def tick(self):
        with self.lock:
            ship = SHIPS[self.ship]
            # Speed wanders; sometimes settles near cruise.
            self.speed += random.uniform(-14, 14)
            self.speed = max(0.0, min(ship["max_speed"], self.speed))
            # Quantum state machine on a loose timer.
            self._qtimer -= 1
            if self._qtimer <= 0:
                if self.quantum == "Idle" and random.random() < 0.25:
                    self.quantum, self._qtimer = "Spooling", 4
                elif self.quantum == "Spooling":
                    self.quantum, self._qtimer = "In Quantum", 25
                    self.speed = 0.0
                elif self.quantum == "In Quantum":
                    self.quantum, self._qtimer = "Cooldown", 8
                elif self.quantum == "Cooldown":
                    self.quantum, self._qtimer = "Idle", 30
                else:
                    self._qtimer = 10
            if self.quantum == "In Quantum":
                self.fuel = max(0.0, self.fuel - 0.05)
            self.fuel = max(0.0, self.fuel - 0.002)
            self.shields = max(72.0, min(100.0, self.shields + random.uniform(-1.5, 1.5)))
            self.fps = max(24, min(90, self.fps + random.randint(-3, 3)))
            self.ping = max(18, min(90, self.ping + random.randint(-2, 2)))
            return {
                "mock": MOCK_MODE,
                "ship": ship["name"],
                "ship_key": self.ship,
                "role": ship["role"],
                "speed_ms": round(self.speed, 1),
                "quantum": self.quantum,
                "fuel_pct": round(self.fuel, 1),
                "shield_pct": round(self.shields),
                "crimestat": self.crimestat,
                "fps": self.fps,
                "ping_ms": self.ping,
                "ts": int(time.time()),
            }


STATE = MockState()

# ------------------------------------------------------------------- server

def load_page():
    for path in PAGE_CANDIDATES:
        if os.path.exists(path):
            with open(path, "rb") as fh:
                return fh.read()
    return b"<h1>Panel page not found</h1>"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep logs terse
        print("[bridge]", fmt % args)

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode() or "{}")
        except ValueError:
            return {}

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, load_page(), "text/html; charset=utf-8")
        elif self.path == "/api/actions":
            groups = {}
            for a in ACTIONS:
                groups.setdefault(a["group"], []).append(
                    {"id": a["id"], "label": a["label"]})
            self._send(200, {"mock": MOCK_MODE, "groups": groups})
        elif self.path == "/api/telemetry":
            self._telemetry()
        else:
            self._send(404, {"error": "not found"})

    def _telemetry(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            while True:
                payload = json.dumps(STATE.tick())
                self.wfile.write(("data: " + payload + "\n\n").encode())
                self.wfile.flush()
                time.sleep(0.2)  # ~5 updates/sec
        except (BrokenPipeError, ConnectionResetError):
            pass  # client went away; normal

    def do_POST(self):
        data = self._body_json()
        if self.path == "/api/trigger":
            action_id = data.get("id", "")
            match = next((a for a in ACTIONS if a["id"] == action_id), None)
            if not match:
                self._send(404, {"ok": False, "error": "unknown action"})
                return
            print("[bridge] TRIGGER %s (%s) [mock]" % (match["id"], match["label"]))
            self._send(200, {"ok": True, "mock": MOCK_MODE,
                             "id": match["id"], "label": match["label"],
                             "message": "Bridge received: " + match["label"]})
        elif self.path == "/api/ship":
            if STATE.set_ship(data.get("ship", "")):
                self._send(200, {"ok": True, "ship": data["ship"]})
            else:
                self._send(400, {"ok": False, "error": "unknown ship"})
        else:
            self._send(404, {"error": "not found"})


if __name__ == "__main__":
    mode = "MOCK" if MOCK_MODE else "LIVE (not implemented — still serving mock data)"
    print("[bridge] Star Citizen telemetry panel bridge on port %d [%s]" % (PORT, mode))
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
