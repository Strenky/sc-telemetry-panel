#!/usr/bin/env python3
"""
Star Citizen Telemetry Panel — bridge server.

Serves the panel page, streams telemetry over SSE, and accepts action
triggers. Two data sources:

  MOCK  — a built-in fake ship state, used whenever no live game
          connection is established (and always available as fallback).
  LIVE  — a gRPC client to the game's telemetry service
          (sc.game.telemetry.v1.GameTelemetryService, port 2942),
          using the proto vendored under bridge/proto (extracted from
          the game client by Sokren's sc-telemetry-deck project).
          The passphrase from the game's FOIP/Game Telemetry settings
          is sent as gRPC metadata `authorization: Bearer <passphrase>`
          on every call. It can be typed into the panel's settings
          area and saved (see below); TELEMETRY_PASSPHRASE (the mini's
          .env) is only the first-boot default. The value is never
          served back to the page — the API exposes only whether one
          is set — and is never logged.

The panel page has a settings area (host/port + Connect/Disconnect,
plus the passphrase field) because the gaming PC has a dynamic IP.
The chosen host/port, the connect intent and a panel-saved passphrase
are persisted server-side in BRIDGE_STATE_FILE so they survive page
reloads and container restarts without editing .env.

Endpoints:
  GET  /                 panel page
  GET  /api/actions      triggerable actions (live list when connected,
                         otherwise the mock 24)
  GET  /api/telemetry    SSE stream (~5 updates/sec), mock or live data
  GET  /api/connection   connection settings + status
  POST /api/connection   {"host","port","connect":true|false,
                          "passphrase":"..." (blank/absent = keep saved),
                          "clear_passphrase":true}
  POST /api/ship         {"ship": "galaxy"|"mole"}  switch mock ship
  POST /api/trigger      {"id": "<action>"}         trigger action -> ack
"""

import json
import os
import random
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("BRIDGE_PORT", "8420"))
# MOCK_MODE=false means "try to be live": the bridge auto-connects on
# boot to the saved/env host. The panel still shows mock data until a
# live stream is actually flowing.
MOCK_MODE = os.environ.get("MOCK_MODE", "true").lower() == "true"
ENV_HOST = os.environ.get("TELEMETRY_HOST", "host.docker.internal")
ENV_TPORT = int(os.environ.get("TELEMETRY_PORT", "2942"))
PASSPHRASE = os.environ.get("TELEMETRY_PASSPHRASE", "")
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.environ.get(
    "BRIDGE_STATE_FILE", os.path.join(HERE, "connection.json"))
# In Docker the page is copied next to the server; locally it lives in ../panel
PAGE_CANDIDATES = [os.path.join(HERE, "index.html"),
                   os.path.join(HERE, "..", "panel", "index.html")]

sys.path.insert(0, os.path.join(HERE, "gen"))
try:
    import grpc
    from sc.game.telemetry.v1 import api_pb2, api_pb2_grpc, types_pb2
    GRPC_AVAILABLE = True
    GRPC_IMPORT_ERROR = ""
except Exception as exc:  # pragma: no cover - depends on environment
    GRPC_AVAILABLE = False
    GRPC_IMPORT_ERROR = str(exc)

# ---------------------------------------------------------------- mock data

SHIPS = {
    "galaxy": {"name": "RSI Galaxy", "role": "Hauler", "max_speed": 138},
    "mole":   {"name": "Argo MOLE", "role": "Mining", "max_speed": 160},
}

# Representative subset of plausible triggerable actions, grouped.
# Live mode replaces this with the game's own ListTriggerableActions list.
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
                "mock": True,
                "live": False,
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

# ------------------------------------------------------- connection settings

_UNSET = object()


class ConnectionSettings:
    """Persisted host/port + connect intent + panel-saved passphrase.

    The passphrase lives only in the state file (runtime state in the
    Docker volume — gitignored, never part of the repo). The env var
    TELEMETRY_PASSPHRASE is the first-boot default; a panel-saved
    passphrase wins over it. snapshot() deliberately excludes the
    passphrase; read it via effective_passphrase() only.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.host = ENV_HOST
        self.port = ENV_TPORT
        self.desired = not MOCK_MODE
        self.passphrase = ""        # panel-saved; "" = use env default
        try:
            with open(STATE_FILE) as fh:
                saved = json.load(fh)
            self.host = str(saved.get("host") or self.host)
            self.port = int(saved.get("port") or self.port)
            self.desired = bool(saved.get("desired", self.desired))
            self.passphrase = str(saved.get("passphrase") or "")
        except Exception:
            pass  # no state file yet: env defaults apply

    def snapshot(self):
        with self.lock:
            return {"host": self.host, "port": self.port,
                    "desired": self.desired}

    def effective_passphrase(self):
        with self.lock:
            return self.passphrase or PASSPHRASE

    def passphrase_set(self):
        return bool(self.effective_passphrase())

    def update(self, host=None, port=None, desired=None,
               passphrase=_UNSET, clear_passphrase=False):
        """Apply + persist changes. Returns True if the passphrase changed."""
        with self.lock:
            if host:
                self.host = host
            if port:
                self.port = port
            if desired is not None:
                self.desired = desired
            changed = False
            if clear_passphrase and self.passphrase:
                self.passphrase = ""
                changed = True
            if passphrase is not _UNSET and passphrase != self.passphrase:
                self.passphrase = passphrase
                changed = True
            snap = {"host": self.host, "port": self.port,
                    "desired": self.desired}
            if self.passphrase:
                snap["passphrase"] = self.passphrase
        tmp = STATE_FILE + ".tmp"
        try:
            parent = os.path.dirname(STATE_FILE)
            if parent and not os.path.isdir(parent):
                os.makedirs(parent)
            with open(tmp, "w") as fh:
                json.dump(snap, fh)
            os.replace(tmp, STATE_FILE)
        except Exception as exc:
            print("[bridge] could not persist connection settings: %s" % exc)
        return changed


SETTINGS = ConnectionSettings()

# ------------------------------------------------------------- live gRPC client

def _pct(value):
    """Game gauges arrive as fractions (0..1) or percents; normalize to %."""
    value = float(value or 0.0)
    return round(value * 100, 1) if value <= 1.5 else round(value, 1)


def _classify_rpc_error(err):
    """Turn a grpc.RpcError into a precise, layer-specific reason."""
    code = err.code()
    details = (err.details() or "").strip()
    if code == grpc.StatusCode.UNAUTHENTICATED:
        return ("gRPC auth failed: the game rejected the passphrase "
                "(UNAUTHENTICATED). Check the passphrase saved on the "
                "panel (or TELEMETRY_PASSPHRASE in the .env next to "
                "docker-compose.yml) and reconnect.")
    if code == grpc.StatusCode.UNAVAILABLE:
        return ("gRPC service unavailable at target (UNAVAILABLE): %s. "
                "TCP answered but the telemetry service did not — the game "
                "may still be loading, or telemetry is not enabled."
                % (details or "no detail"))
    return "gRPC error %s: %s" % (code.name, details or "no detail")


class LiveClient:
    """Background thread owning the gRPC connection to the game."""

    def __init__(self, settings):
        self.settings = settings
        self.lock = threading.Lock()
        self.state = "mock"       # mock | connecting | live | error
        self.error = ""
        self.actions = []         # live action dicts from the game
        self.latest = None        # latest panel-shaped payload (live)
        self.latest_at = 0.0
        self._fps = 0
        self._ping = 0
        self._stop = threading.Event()
        self._thread = None
        self._channel = None
        self._stub = None
        self._call = None

    # -- lifecycle ------------------------------------------------------
    def start(self):
        if not GRPC_AVAILABLE:
            with self.lock:
                self.state = "error"
                self.error = ("grpcio is not installed in this bridge "
                              "image (%s); live mode unavailable."
                              % GRPC_IMPORT_ERROR)
            return
        with self.lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._teardown()
        thread = self._thread
        if (thread and thread.is_alive()
                and thread is not threading.current_thread()):
            thread.join(timeout=3)  # let the old loop exit before a restart
        with self.lock:
            self.state = "mock"
            self.error = ""
            self.latest = None
            self.actions = []

    def _teardown(self):
        call, channel = self._call, self._channel
        self._call = self._channel = self._stub = None
        try:
            if call is not None:
                call.cancel()
        except Exception:
            pass
        try:
            if channel is not None:
                channel.close()
        except Exception:
            pass

    def _set(self, state, error=""):
        with self.lock:
            self.state = state
            self.error = error

    def status(self):
        with self.lock:
            return {"state": self.state, "error": self.error,
                    "live": self.state == "live" and
                            (time.time() - self.latest_at) < 3.0}

    def payload(self):
        with self.lock:
            if (self.state == "live" and self.latest is not None
                    and (time.time() - self.latest_at) < 3.0):
                return self.latest
            return None

    # -- connection loop --------------------------------------------------
    def _run(self):
        while not self._stop.is_set():
            snap = self.settings.snapshot()
            host, port = snap["host"], snap["port"]
            self._set("connecting")
            # Layer 1: raw TCP. Distinguishes "nothing there / firewall"
            # from gRPC-level problems.
            try:
                sock = socket.create_connection((host, port), timeout=3)
                sock.close()
            except Exception as exc:
                self._set("error",
                          "TCP unreachable: nothing answered at %s:%d (%s). "
                          "Game not running, Game Telemetry off, wrong IP, "
                          "or Windows Firewall is blocking inbound TCP %d."
                          % (host, port, exc, port))
                self._stop.wait(5)
                continue
            # Layer 2: gRPC + auth, proven with ListTriggerableActions.
            passphrase = self.settings.effective_passphrase()
            metadata = (("authorization", "Bearer " + passphrase),) \
                if passphrase else ()
            channel = grpc.insecure_channel("%s:%d" % (host, port))
            stub = api_pb2_grpc.GameTelemetryServiceStub(channel)
            self._channel, self._stub = channel, stub
            try:
                resp = stub.ListTriggerableActions(
                    api_pb2.ListTriggerableActionsRequest(),
                    timeout=6, metadata=metadata)
            except grpc.RpcError as err:
                self._set("error", _classify_rpc_error(err))
                self._teardown()
                self._stop.wait(5)
                continue
            actions = []
            for a in resp.actions:
                actions.append({
                    "group": a.category or "Game",
                    "id": a.action_name,
                    "label": _humanize(a.action_name),
                    "holdable": bool(a.holdable),
                })
            with self.lock:
                self.actions = actions
            print("[bridge] LIVE connected to %s:%d — %d actions"
                  % (host, port, len(actions)))
            # Layer 3: the stream itself.
            self._set("live")
            try:
                call = stub.TelemetryStream(
                    api_pb2.TelemetryStreamRequest(), metadata=metadata)
                self._call = call
                for frame in call:
                    if self._stop.is_set():
                        break
                    payload = self._convert(frame)
                    with self.lock:
                        self.latest = payload
                        self.latest_at = time.time()
            except grpc.RpcError as err:
                if not self._stop.is_set():
                    self._set("error", "Telemetry stream dropped: "
                              + _classify_rpc_error(err))
            except Exception as exc:
                if not self._stop.is_set():
                    self._set("error", "Telemetry stream error: %s" % exc)
            self._teardown()
            if not self._stop.is_set():
                self._stop.wait(3)

    # -- frame conversion ---------------------------------------------------
    def _convert(self, resp):
        ship = "—"
        role = ""
        speed = 0.0
        quantum = "Idle"
        fuel = 0.0
        shields = 0.0
        crime = 0
        if resp.HasField("actor"):
            crime = int(resp.actor.state.crime_stat or 0)
        if resp.HasField("game") and resp.game.HasField("debug"):
            dbg = resp.game.debug
            if dbg.fps:
                self._fps = int(round(dbg.fps))
            if dbg.HasField("network") and dbg.network.ping_ms:
                self._ping = int(round(dbg.network.ping_ms))
        if resp.HasField("vehicle") and resp.vehicle.HasField("state"):
            v = resp.vehicle.state
            ship = v.class_name or v.name or "—"
            role = v.manufacturer or ""
            if v.HasField("flight"):
                speed = float(v.flight.instruments.speed or 0.0)
                fuel = _pct(v.flight.instruments.hydrogen_fuel)
            if v.HasField("shields"):
                shields = _pct(v.shields.level)
            if v.HasField("quantum_travel"):
                qt = v.quantum_travel.state
                if qt == types_pb2.QUANTUM_TRAVEL_STATE_TRAVELING:
                    quantum = "In Quantum"
                elif qt == types_pb2.QUANTUM_TRAVEL_STATE_ALIGNING:
                    quantum = "Spooling"
                elif qt == types_pb2.QUANTUM_TRAVEL_STATE_COOLDOWN:
                    quantum = "Cooldown"
                elif v.HasField("master_mode") and v.master_mode.spooled:
                    quantum = "Spooling"
            elif v.HasField("master_mode") and v.master_mode.spooled:
                quantum = "Spooling"
        return {
            "mock": False,
            "live": True,
            "ship": ship,
            "ship_key": None,
            "role": role,
            "speed_ms": round(speed, 1),
            "quantum": quantum,
            "fuel_pct": fuel,
            "shield_pct": int(round(shields)),
            "crimestat": crime,
            "fps": self._fps,
            "ping_ms": self._ping,
            "ts": int(time.time()),
        }

    # -- actions ------------------------------------------------------------
    def trigger(self, action_name):
        """Returns (ok, game_status_name, message)."""
        with self.lock:
            stub = self._stub
            live = self.state == "live"
        if not live or stub is None:
            return (False, "NOT_CONNECTED",
                    "Not connected to the game (%s)" % self.state)
        passphrase = self.settings.effective_passphrase()
        metadata = (("authorization", "Bearer " + passphrase),) \
            if passphrase else ()
        try:
            resp = stub.TriggerGameAction(
                api_pb2.TriggerGameActionRequest(action_name=action_name),
                timeout=5, metadata=metadata)
        except grpc.RpcError as err:
            return (False, err.code().name, _classify_rpc_error(err))
        name = api_pb2.TriggerGameActionStatus.Name(resp.status)
        short = name.replace("TRIGGER_GAME_ACTION_STATUS_", "")
        msg = resp.message or ("Game answered: " + short)
        return (resp.status == api_pb2.TRIGGER_GAME_ACTION_STATUS_OK,
                short, msg)


def _humanize(action_name):
    label = action_name
    if label.startswith("v_"):
        label = label[2:]
    label = label.replace("_", " ").strip()
    return label[:1].upper() + label[1:] if label else action_name


LIVE = LiveClient(SETTINGS)

# ------------------------------------------------------------------- server

def load_page():
    for path in PAGE_CANDIDATES:
        if os.path.exists(path):
            with open(path, "rb") as fh:
                return fh.read()
    return b"<h1>Panel page not found</h1>"


def connection_view():
    snap = SETTINGS.snapshot()
    st = LIVE.status()
    return {
        "host": snap["host"],
        "port": snap["port"],
        "desired": snap["desired"],
        "state": st["state"],
        "error": st["error"],
        "live": st["live"],
        "grpc_available": GRPC_AVAILABLE,
        "passphrase_set": SETTINGS.passphrase_set(),
        "mock_env": MOCK_MODE,
    }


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
            st = LIVE.status()
            if st["state"] == "live" and LIVE.actions:
                groups = {}
                for a in LIVE.actions:
                    groups.setdefault(a["group"], []).append(
                        {"id": a["id"], "label": a["label"]})
                self._send(200, {"mock": False, "live": True,
                                 "groups": groups})
            else:
                groups = {}
                for a in ACTIONS:
                    groups.setdefault(a["group"], []).append(
                        {"id": a["id"], "label": a["label"]})
                self._send(200, {"mock": True, "live": False,
                                 "groups": groups})
        elif self.path == "/api/connection":
            self._send(200, connection_view())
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
                payload = LIVE.payload()
                if payload is None:
                    payload = STATE.tick()
                else:
                    payload = dict(payload)
                st = LIVE.status()
                payload["conn_state"] = st["state"]
                payload["conn_error"] = st["error"]
                self.wfile.write(
                    ("data: " + json.dumps(payload) + "\n\n").encode())
                self.wfile.flush()
                time.sleep(0.2)  # ~5 updates/sec
        except (BrokenPipeError, ConnectionResetError):
            pass  # client went away; normal

    def do_POST(self):
        data = self._body_json()
        if self.path == "/api/trigger":
            self._trigger(data)
        elif self.path == "/api/connection":
            self._connection(data)
        elif self.path == "/api/ship":
            if STATE.set_ship(data.get("ship", "")):
                self._send(200, {"ok": True, "ship": data["ship"]})
            else:
                self._send(400, {"ok": False, "error": "unknown ship"})
        else:
            self._send(404, {"error": "not found"})

    def _trigger(self, data):
        action_id = data.get("id", "")
        st = LIVE.status()
        if st["state"] == "live" and LIVE.actions:
            match = next((a for a in LIVE.actions
                          if a["id"] == action_id), None)
            if not match:
                self._send(404, {"ok": False, "error": "unknown action"})
                return
            ok, gstatus, message = LIVE.trigger(action_id)
            print("[bridge] TRIGGER %s -> %s" % (action_id, gstatus))
            self._send(200, {"ok": ok, "mock": False, "live": True,
                             "id": match["id"], "label": match["label"],
                             "game_status": gstatus, "message": message})
            return
        match = next((a for a in ACTIONS if a["id"] == action_id), None)
        if not match:
            if SETTINGS.snapshot()["desired"]:
                self._send(503, {"ok": False, "mock": False,
                                 "error": "not connected to the game: "
                                          + (st["error"] or st["state"])})
            else:
                self._send(404, {"ok": False, "error": "unknown action"})
            return
        print("[bridge] TRIGGER %s (%s) [mock]" % (match["id"], match["label"]))
        self._send(200, {"ok": True, "mock": True, "live": False,
                         "id": match["id"], "label": match["label"],
                         "message": "Bridge received: " + match["label"]})

    def _connection(self, data):
        host = data.get("host")
        port = data.get("port")
        connect = data.get("connect")
        passphrase = data.get("passphrase", _UNSET)
        clear_passphrase = bool(data.get("clear_passphrase"))
        if host is not None:
            host = str(host).strip()
            if not host or len(host) > 255:
                self._send(400, {"ok": False, "error": "bad host"})
                return
        if port is not None:
            try:
                port = int(port)
            except (TypeError, ValueError):
                self._send(400, {"ok": False, "error": "bad port"})
                return
            if port < 1 or port > 65535:
                self._send(400, {"ok": False, "error": "bad port"})
                return
        if passphrase is not _UNSET:
            if not isinstance(passphrase, str):
                self._send(400, {"ok": False, "error": "bad passphrase"})
                return
            passphrase = passphrase.strip()
            if len(passphrase) > 512:
                self._send(400, {"ok": False, "error": "bad passphrase"})
                return
            if not passphrase:
                passphrase = _UNSET  # blank field = keep the saved one
        pass_changed = SETTINGS.update(
            host=host, port=port,
            desired=(bool(connect) if connect is not None else None),
            passphrase=passphrase, clear_passphrase=clear_passphrase)
        if connect is False:
            LIVE.stop()
        else:
            if pass_changed:
                LIVE.stop()  # reconnect so the new passphrase takes effect
            if connect is True:
                LIVE.start()
            elif pass_changed and SETTINGS.snapshot()["desired"]:
                LIVE.start()
        view = connection_view()
        view["ok"] = True
        self._send(200, view)


if __name__ == "__main__":
    snap = SETTINGS.snapshot()
    print("[bridge] Star Citizen telemetry panel bridge on port %d "
          "[env mock=%s, target %s:%d, desired=%s, grpc=%s]"
          % (PORT, MOCK_MODE, snap["host"], snap["port"],
             snap["desired"], GRPC_AVAILABLE))
    if snap["desired"]:
        LIVE.start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
