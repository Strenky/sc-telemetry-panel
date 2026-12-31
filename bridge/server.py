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
  GET  /                 panel page (iPad)
  GET  /map              star map page (gaming-PC Chrome)
  GET  /theme.css, /vendor/leaflet/leaflet.js,
       /vendor/leaflet/leaflet.css
                         static files — a fixed dictionary of exact
                         paths only (STATIC_FILES); anything else 404s
  GET  /api/places/learned
  POST /api/places/learned
                         places the map met in the feed but did not
                         have in places.json, and where they were
                         placed ("Place this"); persisted in
                         learned_places.json next to markers.json
                         (BRIDGE_LEARNED_FILE), at most 500
  GET  /api/markers      saved markers; danger flags (kind "danger",
  POST /api/markers      dangerType, expiresAt) lapse after an hour;
                         mining finds (kind "mining", resource, scu)
                         are the pilot's own log and never lapse.
                         "markers_rev" in the SSE payload moves when
                         the list changes, so other screens refetch
  POST /api/map-focus    {"placeName": "..."} — the iPad asks the map
                         page to fly to a place; the latest focus rides
                         the SSE payload as "map_focus" {place, n}
  GET  /api/actions      triggerable actions (live list when connected,
                         otherwise the mock list); each action carries its
                         "holdable" flag
  GET  /api/telemetry    SSE stream (~5 updates/sec), mock or live data.
                         Payloads carry a "states" dict (see _convert and
                         MockState) that stateful panel tiles bind to,
                         plus the vehicle's raw "class_name" for
                         profile auto-follow. "flight" and "weapons"
                         carry the HUD's instruments. A value the
                         game left out is null where the schema can
                         tell; a plain proto3 number that reads 0 may
                         be zero or unsent and is named in
                         "zero_or_unset". Every live percentage is
                         named in "scale_unverified": the schema
                         doesn't document the gauges' scale (see
                         _pct). "has_vehicle" says whether
                         a ship is being sent at all.
  GET  /api/connection   connection settings + status
  POST /api/connection   {"host","port","connect":true|false,
                          "passphrase":"..." (blank/absent = keep saved),
                          "clear_passphrase":true}
  GET  /api/layout       the panel layout document (profiles / sections /
                         buttons), seeded with starter profiles for
                         Kevin's hangar on first run. Carries an integer
                         "rev" that increments on every accepted save.
  POST /api/layout       replace the layout document (validated, then
                         persisted atomically to BRIDGE_LAYOUT_FILE).
                         The posted "rev" must match the current rev:
                         a stale screen posting an old rev gets
                         409 {"ok": false, "error": "layout changed
                         elsewhere", "layout": <current>} and nothing
                         is overwritten. The SSE payload carries
                         "layout_rev" so other screens notice a change
                         and reload the layout themselves.
  POST /api/ship         {"ship": "galaxy"|"mole"}  switch mock ship
  POST /api/trigger      {"id": "<action>"}         trigger action -> ack
  GET  /api/events?since=<id>
                         parsed Game.log events (bridge/gamelog.py)
                         newer than the given id, plus the newest id
                         as "latest". The SSE payload carries the
                         newest id as "events_rev" so pages know
                         when to fetch. Sources: the log agent
                         (POST below), the bridge's own tailer when
                         BRIDGE_GAMELOG_PATH is set, or mock events
                         when no log is configured.
  POST /api/events       {"lines": ["...", ...]} — the log agent on
                         the gaming PC posts new Game.log lines.
                         Requires the X-Bridge-Token header to match
                         BRIDGE_EVENTS_TOKEN (401 otherwise; the
                         token is never logged).

Layout model (docs/panel-layout-strategy.md): a button is a reference —
{"action": live action id, "mockAction": optional mock-mode alias id,
"label": override, "state": states-dict key, "stateValue": enum value
for radio/enum bindings, "invert": bool}. Position is array order.
Profiles match ships on exact "matchClassNames" or tolerant "matchKeys"
(normalised substring of the stream's class_name). The panel resolves
the active profile: layout "pinnedProfile" (manual override) wins, else
"autoFollowShip" follows the stream, else "activeProfile".
"""

import errno
import hmac
import json
import math
import mmap
import os
import random
import re
import socket
import sys
import threading
import time
import tempfile
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gamelog

PORT = int(os.environ.get("BRIDGE_PORT", "8420"))
# MOCK_MODE=false means "try to be live": the bridge auto-connects on
# boot to the saved/env host. The panel still shows mock data until a
# live stream is actually flowing.
MOCK_MODE = os.environ.get("MOCK_MODE", "true").lower() == "true"
# Explicit rollout guard. Unlike MOCK_MODE, saved intent and panel requests
# cannot override it. It never rewrites the saved connection settings.
MOCK_ONLY = os.environ.get("BRIDGE_MOCK_ONLY", "false").lower() == "true"
ENV_HOST = os.environ.get("TELEMETRY_HOST", "host.docker.internal")
ENV_TPORT = int(os.environ.get("TELEMETRY_PORT", "2942"))
PASSPHRASE = os.environ.get("TELEMETRY_PASSPHRASE", "")
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.environ.get(
    "BRIDGE_STATE_FILE", os.path.join(HERE, "connection.json"))
LAYOUT_FILE = os.environ.get(
    "BRIDGE_LAYOUT_FILE", os.path.join(HERE, "layout.json"))
MARKERS_FILE = os.environ.get(
    "BRIDGE_MARKERS_FILE", os.path.join(HERE, "markers.json"))
# Static files: a fixed dictionary of exact request paths -> (file
# name relative to the panel dir, Content-Type). Paths are NEVER built
# from the request; anything not listed here 404s. In Docker the files
# are copied next to the server; locally they live in ../panel.
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/map": ("map.html", "text/html; charset=utf-8"),
    "/data/places.json":
        (os.path.join("data", "places.json"), "application/json"),
    "/theme.css": ("theme.css", "text/css"),
    "/vendor/leaflet/leaflet.js":
        (os.path.join("vendor", "leaflet", "leaflet.js"),
         "application/javascript"),
    "/vendor/leaflet/leaflet.css":
        (os.path.join("vendor", "leaflet", "leaflet.css"), "text/css"),
}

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
    "galaxy": {"name": "RSI Galaxy", "role": "Hauler", "max_speed": 138,
               "class_name": "RSI_Galaxy"},
    "mole":   {"name": "Argo MOLE", "role": "Mining", "max_speed": 160,
               "class_name": "ARGO_MOLE"},
}

# Representative subset of plausible triggerable actions, grouped.
# Live mode replaces this with the game's own ListTriggerableActions list.
# "holdable" mirrors the game's flag: momentary actions get the panel's
# ack flash only, never a latched state.
ACTIONS = [
    {"group": "Flight", "id": "flight.gear",        "label": "Landing Gear", "holdable": False},
    {"group": "Flight", "id": "flight.vtol",        "label": "VTOL Mode", "holdable": False},
    {"group": "Flight", "id": "flight.scm",         "label": "SCM Mode", "holdable": False},
    {"group": "Flight", "id": "flight.nav",         "label": "NAV Mode", "holdable": False},
    {"group": "Flight", "id": "flight.spool",       "label": "Spool Quantum Drive", "holdable": False},
    {"group": "Flight", "id": "flight.boost",       "label": "Boost", "holdable": True},
    {"group": "Flight", "id": "flight.decouple",    "label": "Decoupled Mode", "holdable": False},
    {"group": "Flight", "id": "flight.speedlimiter", "label": "Speed Limiter", "holdable": False},
    {"group": "Flight", "id": "flight.atc",         "label": "ATC Request", "holdable": False},
    {"group": "Systems", "id": "sys.power",         "label": "Power On/Off", "holdable": False},
    {"group": "Systems", "id": "sys.shields",       "label": "Shields Up", "holdable": False},
    {"group": "Systems", "id": "sys.weapons",       "label": "Weapons Power", "holdable": False},
    {"group": "Systems", "id": "sys.engines",       "label": "Engines Power", "holdable": False},
    {"group": "Systems", "id": "sys.lights",        "label": "Exterior Lights", "holdable": False},
    {"group": "Systems", "id": "sys.selfstatus",    "label": "Self Status", "holdable": False},
    {"group": "Mining", "id": "mine.mode",          "label": "Mining Mode", "holdable": False},
    {"group": "Mining", "id": "mine.lasertype",     "label": "Laser Type", "holdable": False},
    {"group": "Mining", "id": "mine.consumable1",   "label": "Consumable 1", "holdable": False},
    {"group": "Mining", "id": "mine.consumable2",   "label": "Consumable 2", "holdable": False},
    {"group": "Mining", "id": "mine.consumable3",   "label": "Consumable 3", "holdable": False},
    {"group": "Mining", "id": "mine.laser",        "label": "Mining Laser", "holdable": True},
    {"group": "Mining", "id": "mine.jettison",      "label": "Jettison Cargo", "holdable": False},
    {"group": "Mining", "id": "mine.fracture",      "label": "Fracture Mode", "holdable": False},
    {"group": "Mining", "id": "mine.extract",       "label": "Extraction Mode", "holdable": False},
    {"group": "Mining", "id": "mine.saddlebags",    "label": "Eject Saddle Bags", "holdable": False},
    {"group": "Cargo/Doors", "id": "door.ramp",     "label": "Rear Ramp", "holdable": False},
    {"group": "Cargo/Doors", "id": "door.bay",      "label": "Cargo Bay Doors", "holdable": False},
    {"group": "Cargo/Doors", "id": "door.all",      "label": "Open All Doors", "holdable": False},
    {"group": "Cargo/Doors", "id": "door.lock",     "label": "Lock All Doors", "holdable": False},
    {"group": "Cargo/Doors", "id": "door.elevator", "label": "Cargo Elevator", "holdable": False},
]


def _default_states():
    """Fake rich vehicle state, same keys the live converter emits.

    Values mirror the binding table in docs/panel-layout-strategy.md:
    bools, deployment/master-mode/quantum enum strings, Availability
    dicts {"enabled","active"}, and countermeasure counts.
    """
    avail = lambda active=True: {"enabled": True, "active": active}
    return {
        "vehicle.lights_enabled": False,
        "vehicle.flight.gear": "DEPLOYED",
        "vehicle.flight.vtol": "RETRACTED",
        "vehicle.flight.landed": True,
        "vehicle.doors.open": "CLOSED",
        "vehicle.doors.lock": "UNLOCKED",
        "vehicle.power.powerplants": True,
        "vehicle.power.engines": True,
        "vehicle.power.weapons": True,
        "vehicle.power.coolers": True,
        "vehicle.power.life_support": True,
        "vehicle.power.gravity_generators": True,
        "vehicle.power.sensors": True,
        "vehicle.power.shield_generators": True,
        "vehicle.power.shield_emitters": True,
        "vehicle.master_mode": "SCM",
        "vehicle.master_mode.spooled": False,
        "vehicle.quantum.state": "IDLE",
        "vehicle.quantum.spool_ratio": 0.0,
        "vehicle.quantum.calibration_ratio": 0.0,
        "vehicle.boost.engaged": False,
        "vehicle.boost.output": 0.0,
        "vehicle.boost.reserves": 1.0,
        "vehicle.boost.critical": False,
        "vehicle.annunciators.pwr": "NOMINAL",
        "vehicle.annunciators.wpn": "NOMINAL",
        "vehicle.annunciators.thr": "NOMINAL",
        "vehicle.annunciators.shld": "NOMINAL",
        "vehicle.annunciators.cool": "MINOR_ON",
        "vehicle.annunciators.qdrv": "NOMINAL",
        "vehicle.annunciators.radr": "NOMINAL",
        "vehicle.annunciators.prox": "NOMINAL",
        "vehicle.annunciators.hit": "NOMINAL",
        "vehicle.annunciators.misl": "NOMINAL",
        "vehicle.shields.faces": [100, 97, 91, 95, 99, 88],
        "vehicle.ifcs.coupled": avail(True),
        "vehicle.ifcs.esp": avail(True),
        "vehicle.ifcs.gravity_compensation": avail(True),
        "vehicle.ifcs.g_safe": avail(True),
        "vehicle.ifcs.cruise_mode": avail(False),
        "vehicle.ifcs.speed_limiter": avail(False),
        "vehicle.ifcs.proximity_assist": avail(True),
        "vehicle.ifcs.stability": avail(True),
        "vehicle.ifcs.wind_compensation": avail(True),
        "vehicle.advanced_hud": False,
        "actor.operator_mode": "FLIGHT",
        "weapons.staggered_fire": False,
        "weapons.gimbals_locked": False,
        "weapons.use_lag_pips": False,
        "weapons.use_single_pips": False,
        "weapons.use_fading_pips": True,
        "weapons.precision_lines": True,
        "weapons.countermeasures.decoy": 30,
        "weapons.countermeasures.noise": 10,
    }


# Mock navigation: a three-stop Stanton loop so the Map tab has a live
# route to chart without the game. Distances are plausible, not real.
# "Mock Relay Station" is deliberately missing from places.json, so
# mock mode exercises the map's learned places (an unknown
# destination, then an unknown location with no body).
MOCK_ROUTE = [
    {"system": "Stanton", "body": "Crusader", "zone": "Seraphim Station",
     "dest": "Hurston", "dest_id": "mock-hurston",
     "dist_m": 19540000000.0},
    {"system": "Stanton", "body": "Hurston", "zone": "Everus Harbor",
     "dest": "Mock Relay Station", "dest_id": "mock-relay",
     "dist_m": 31200000000.0},
    {"system": "Stanton", "body": "", "zone": "Mock Relay Station",
     "dest": "Crusader", "dest_id": "mock-crusader",
     "dist_m": 27800000000.0},
]


# Mock hardpoints per ship. Invented names, only ever shown while the
# page says MOCK.
MOCK_WEAPONS = {
    "galaxy": ["Mock Turret L", "Mock Turret R"],
    "mole": ["Mock Mining Head 1", "Mock Mining Head 2",
             "Mock Mining Head 3"],
}


class MockState:
    """Fake ship state that drifts plausibly so the panel feels alive."""

    def __init__(self):
        self.lock = threading.Lock()
        self.ship = "galaxy"
        self.speed = 0.0
        self.quantum = "Idle"          # Idle | Spooling | In Quantum | Cooldown
        self.fuel = 87.4               # hydrogen, %
        self.qfuel = 92.0              # quantum fuel, %
        self.altitude = 1200.0         # m above the mock body
        self.vspeed = 0.0              # m/s
        self.g = 1.0
        self.shields = 100.0           # %
        self.hull = 100.0              # %
        self.crimestat = 0
        self.fps = 58
        self.ping = 32                 # ms
        self._qtimer = 0
        self.states = _default_states()
        self._transitions = {}         # states key -> [final value, ticks left]
        self._nav_leg = 0              # index into MOCK_ROUTE
        self._q_total = 25             # ticks the current jump lasts
        self.heading = 128.0           # degrees, drifts as it flies
        self._contract_ends_ms = int((time.time() + 5400) * 1000)
        self._frame_lock = threading.Lock()
        self._frame = None
        self._frame_at = 0.0

    def set_ship(self, key):
        with self.lock:
            if key in SHIPS:
                self.ship = key
                self.speed = 0.0
                self.quantum = "Idle"
                return True
            return False

    # -- mock action side effects --------------------------------------
    def _deploy(self, key, deployed):
        """Gear/VTOL-style toggle with a brief transition state."""
        cur = self.states.get(key)
        if deployed:
            if cur != "DEPLOYED":
                self.states[key] = "DEPLOYING"
                self._transitions[key] = ["DEPLOYED", 5]
        else:
            if cur != "RETRACTED":
                self.states[key] = "RETRACTING"
                self._transitions[key] = ["RETRACTED", 5]

    def _toggle_avail(self, key):
        av = self.states.get(key)
        if isinstance(av, dict):
            av["active"] = not av.get("active")

    def apply_action(self, action_id):
        """Flip mock states when a (mock or live-style) action fires,
        so stateful tiles are testable without the game."""
        with self.lock:
            s = self.states
            if action_id in ("flight.gear", "v_toggle_landing_system"):
                self._deploy("vehicle.flight.gear",
                             s.get("vehicle.flight.gear")
                             in ("RETRACTED", "RETRACTING"))
                if s.get("vehicle.flight.gear") in ("DEPLOYING", "DEPLOYED"):
                    s["vehicle.flight.landed"] = False
            elif action_id in ("flight.vtol", "v_vtol_toggle"):
                self._deploy("vehicle.flight.vtol",
                             s.get("vehicle.flight.vtol")
                             in ("RETRACTED", "RETRACTING"))
            elif action_id in ("sys.lights", "v_lights"):
                s["vehicle.lights_enabled"] = not s["vehicle.lights_enabled"]
            elif action_id == "v_lights_on":
                s["vehicle.lights_enabled"] = True
            elif action_id == "v_lights_off":
                s["vehicle.lights_enabled"] = False
            elif action_id in ("sys.power", "v_power_toggle"):
                s["vehicle.power.powerplants"] = \
                    not s["vehicle.power.powerplants"]
            elif action_id in ("sys.engines", "v_power_toggle_thrusters"):
                s["vehicle.power.engines"] = not s["vehicle.power.engines"]
            elif action_id in ("sys.weapons", "v_power_toggle_weapons"):
                s["vehicle.power.weapons"] = not s["vehicle.power.weapons"]
            elif action_id in ("sys.shields", "v_power_toggle_shields"):
                s["vehicle.power.shield_generators"] = \
                    not s["vehicle.power.shield_generators"]
            elif action_id in ("flight.scm", "v_master_mode_set_scm"):
                s["vehicle.master_mode"] = "SCM"
            elif action_id in ("flight.nav", "v_master_mode_set_nav"):
                s["vehicle.master_mode"] = "NAVIGATION"
            elif action_id == "v_master_mode_cycle":
                s["vehicle.master_mode"] = (
                    "NAVIGATION" if s["vehicle.master_mode"] == "SCM"
                    else "SCM")
            elif action_id in ("flight.decouple",
                               "v_ifcs_vector_decoupling_toggle"):
                self._toggle_avail("vehicle.ifcs.coupled")
            elif action_id in ("flight.speedlimiter",
                               "v_ifcs_speed_limiter_toggle"):
                self._toggle_avail("vehicle.ifcs.speed_limiter")
            elif action_id in ("mine.mode", "v_set_mining_mode"):
                s["actor.operator_mode"] = (
                    "FLIGHT" if s["actor.operator_mode"] == "MINING"
                    else "MINING")
            elif action_id in ("flight.boost", "v_boost"):
                s["vehicle.boost.engaged"] = True
                self._transitions["vehicle.boost.engaged"] = [False, 4]
            elif action_id == "v_open_all_doors":
                s["vehicle.doors.open"] = "OPENED"
            elif action_id == "v_close_all_doors":
                s["vehicle.doors.open"] = "CLOSED"
            elif action_id in ("door.all", "v_toggle_all_doors"):
                s["vehicle.doors.open"] = (
                    "CLOSED" if s["vehicle.doors.open"] == "OPENED"
                    else "OPENED")
            elif action_id == "v_lock_all_doors":
                s["vehicle.doors.lock"] = "LOCKED"
            elif action_id == "v_unlock_all_doors":
                s["vehicle.doors.lock"] = "UNLOCKED"
            elif action_id in ("door.lock",):
                s["vehicle.doors.lock"] = (
                    "UNLOCKED" if s["vehicle.doors.lock"] == "LOCKED"
                    else "LOCKED")
            elif action_id in ("door.ramp",
                               "door.bay",
                               "door.elevator"):
                s["vehicle.doors.open"] = (
                    "CLOSED" if s["vehicle.doors.open"] == "OPENED"
                    else "OPENED")
            elif action_id == "v_weapon_pip_toggle_lead_lag":
                s["weapons.use_lag_pips"] = not s["weapons.use_lag_pips"]
            elif action_id == "v_weapon_pip_set_lead":
                s["weapons.use_lag_pips"] = False
            elif action_id == "v_weapon_pip_set_lag":
                s["weapons.use_lag_pips"] = True
            elif action_id == "v_weapon_pip_fade_toggle":
                s["weapons.use_fading_pips"] = \
                    not s["weapons.use_fading_pips"]
            elif action_id == "v_weapon_pip_fade_on":
                s["weapons.use_fading_pips"] = True
            elif action_id == "v_weapon_pip_fade_off":
                s["weapons.use_fading_pips"] = False
            elif action_id == "v_weapon_pip_prec_line_toggle":
                s["weapons.precision_lines"] = \
                    not s["weapons.precision_lines"]
            elif action_id == "v_weapon_pip_prec_line_on":
                s["weapons.precision_lines"] = True
            elif action_id == "v_weapon_pip_prec_line_off":
                s["weapons.precision_lines"] = False
            elif action_id == \
                    "v_weapon_pip_combination_type_set_single":
                s["weapons.use_single_pips"] = True
            elif action_id == \
                    "v_weapon_pip_combination_type_set_combined_weapon_group":
                s["weapons.use_single_pips"] = False
            elif action_id == "v_weapon_pip_combination_type_toggle":
                s["weapons.use_single_pips"] = \
                    not s["weapons.use_single_pips"]
            elif action_id == "v_countermeasures_decoy":
                if s["weapons.countermeasures.decoy"] > 0:
                    s["weapons.countermeasures.decoy"] -= 1
            elif action_id == "v_countermeasures_noise":
                if s["weapons.countermeasures.noise"] > 0:
                    s["weapons.countermeasures.noise"] -= 1

    def tick(self):
        with self.lock:
            ship = SHIPS[self.ship]
            # Speed wanders; sometimes settles near cruise.
            self.speed += random.uniform(-14, 14)
            self.speed = max(0.0, min(ship["max_speed"], self.speed))
            # Heading drifts gently; holds steadier in quantum.
            drift = 0.4 if self.quantum == "In Quantum" else 1.6
            self.heading = (self.heading
                            + random.uniform(-drift, drift)) % 360.0
            # Quantum state machine on a loose timer.
            self._qtimer -= 1
            if self._qtimer <= 0:
                if self.quantum == "Idle" and random.random() < 0.25:
                    self.quantum, self._qtimer = "Spooling", 4
                elif self.quantum == "Spooling":
                    self.quantum, self._qtimer = "In Quantum", 25
                    self._q_total = self._qtimer
                    self.speed = 0.0
                elif self.quantum == "In Quantum":
                    self.quantum, self._qtimer = "Cooldown", 8
                    self._nav_leg = (self._nav_leg + 1) % \
                        len(MOCK_ROUTE)
                elif self.quantum == "Cooldown":
                    self.quantum, self._qtimer = "Idle", 30
                else:
                    self._qtimer = 10
            if self.quantum == "In Quantum":
                self.qfuel = max(0.0, self.qfuel - 0.05)
            self.fuel = max(0.0, self.fuel - 0.002)
            self.shields = max(72.0, min(100.0, self.shields + random.uniform(-1.5, 1.5)))
            self.hull = max(97.0, min(100.0,
                                      self.hull + random.uniform(-0.15, 0.15)))
            self.fps = max(24, min(90, self.fps + random.randint(-3, 3)))
            self.ping = max(18, min(90, self.ping + random.randint(-2, 2)))
            # Instruments: a gentle climb and descent near the body.
            self.vspeed = max(-40.0, min(
                40.0, self.vspeed + random.uniform(-6, 6)))
            self.altitude = max(80.0, min(
                9000.0, self.altitude + self.vspeed * 0.2))
            self.g = max(0.2, min(4.5, self.g + random.uniform(-0.25, 0.25)))
            # Settle any in-flight state transitions (gear deploying…).
            for key in list(self._transitions):
                final, left = self._transitions[key]
                left -= 1
                if left <= 0:
                    self.states[key] = final
                    del self._transitions[key]
                else:
                    self._transitions[key] = [final, left]
            # Keep the rich states in step with the quantum state machine.
            s = self.states
            if self.speed > 5:
                s["vehicle.flight.landed"] = False
            # Shield faces hover around the overall shield level, each
            # with its own offset, so the shield faces move plausibly.
            s["vehicle.shields.faces"] = [
                int(round(max(0.0, min(
                    100.0, self.shields + off + random.uniform(-2, 2)))))
                for off in (0, -3, -9, -5, -1, -12)]
            # Boost: output (%) spools up while engaged and drains the
            # reserves (0..1); both recover once it lets go.
            if s["vehicle.boost.engaged"]:
                s["vehicle.boost.output"] = round(min(
                    100.0, s["vehicle.boost.output"]
                    + random.uniform(10, 30)), 1)
                s["vehicle.boost.reserves"] = round(max(
                    0.0, s["vehicle.boost.reserves"] - 0.03), 3)
            else:
                s["vehicle.boost.output"] = round(max(
                    0.0, s["vehicle.boost.output"]
                    - random.uniform(15, 35)), 1)
                s["vehicle.boost.reserves"] = round(min(
                    1.0, s["vehicle.boost.reserves"] + 0.008), 3)
            s["vehicle.boost.critical"] = \
                s["vehicle.boost.reserves"] < 0.2
            if self.quantum == "Spooling":
                s["vehicle.quantum.state"] = "ALIGNING"
                s["vehicle.master_mode.spooled"] = True
                s["vehicle.quantum.spool_ratio"] = min(
                    1.0, s["vehicle.quantum.spool_ratio"] + 0.25)
            elif self.quantum == "In Quantum":
                s["vehicle.quantum.state"] = "TRAVELING"
                s["vehicle.quantum.spool_ratio"] = 1.0
                if s["vehicle.flight.gear"] == "DEPLOYED":
                    s["vehicle.flight.gear"] = "RETRACTED"
                s["vehicle.flight.landed"] = False
            elif self.quantum == "Cooldown":
                s["vehicle.quantum.state"] = "COOLDOWN"
                s["vehicle.master_mode.spooled"] = False
            else:
                s["vehicle.quantum.state"] = "IDLE"
                s["vehicle.master_mode.spooled"] = False
                s["vehicle.quantum.spool_ratio"] = 0.0
            return {
                "mock": True,
                "live": False,
                "has_vehicle": True,
                "ship": ship["name"],
                "ship_key": self.ship,
                "class_name": ship["class_name"],
                "role": ship["role"],
                "speed_ms": round(self.speed, 1),
                "quantum": self.quantum,
                "fuel_pct": round(self.fuel, 1),
                "shield_pct": round(self.shields),
                "hull_pct": int(round(self.hull)),
                "crimestat": self.crimestat,
                "fps": self.fps,
                "ping_ms": self.ping,
                "states": json.loads(json.dumps(self.states)),
                "nav": self._mock_nav(),
                "flight": self._mock_flight(),
                "weapons": {
                    "preset": "Mock preset",
                    "items": [
                        {"name": name,
                         "powered": s["vehicle.power.weapons"],
                         "ready": s["vehicle.power.weapons"]
                         and self.quantum != "In Quantum"}
                        for name in MOCK_WEAPONS[self.ship]]},
                "zero_or_unset": [],
                "scale_unverified": [],  # mock numbers are percents
                "ts": int(time.time()),
            }

    def frame(self):
        """The current mock frame. Every open screen streams it, but the
        mock ship moves once per interval however many are watching."""
        with self._frame_lock:
            now = time.monotonic()
            if self._frame is None or now - self._frame_at >= 0.18:
                self._frame = self.tick()
                self._frame_at = now
            return dict(self._frame)

    def _mock_flight(self):
        """Same shape as _flight_block(). In quantum there is no body
        below, so the altitude fields go null as they do live."""
        near = self.quantum != "In Quantum"
        return {
            "quantum_fuel_pct": round(self.qfuel, 1),
            "altitude_m": round(self.altitude, 1) if near else None,
            "radar_altitude_m":
                round(max(0.0, self.altitude - 60.0), 1) if near else None,
            "vertical_speed_ms": round(self.vspeed, 1) if near else 0.0,
            "atmo_density":
                round(max(0.0, 1.0 - self.altitude / 9000.0), 3)
                if near else 0.0,
            "g": round(self.g, 2),
            "g_max": 8.0,
        }

    def _mock_nav(self):
        """Nav block shaped like the live converter's, so the Map tab
        demos identically with or without the game."""
        leg = MOCK_ROUTE[self._nav_leg]
        contract = {"title": "Cargo Run — Stanton",
                    "objective": "Deliver 24 SCU to " + leg["dest"],
                    "giver": "Mock Logistics",
                    "completed": self._nav_leg,
                    "total": len(MOCK_ROUTE),
                    "ends_at_ms": self._contract_ends_ms}
        if self.quantum == "In Quantum":
            frac = (self._qtimer / float(self._q_total)) \
                if self._q_total else 0.0
            return {
                "location": {
                    "hierarchy": [{"id": "stanton",
                                   "name": leg["system"]}],
                    "jurisdiction": None, "armistice": False},
                "quantum": {
                    "destination": leg["dest"],
                    "destination_id": leg["dest_id"],
                    "eta_s": round(48.0 * frac, 1),
                    "remaining_m": round(leg["dist_m"] * frac)},
                "heading_deg": round(self.heading, 1),
                "contract": contract,
                "player": "MockPilot",
            }
        quantum = None
        if self.quantum == "Spooling":
            quantum = {"destination": leg["dest"],
                       "destination_id": leg["dest_id"],
                       "eta_s": None, "remaining_m": None}
        hierarchy = [{"id": "stanton", "name": "Stanton"}]
        if leg["body"]:
            hierarchy.append({"id": leg["body"].lower(),
                              "name": leg["body"]})
        hierarchy.append({"id": "", "name": leg["zone"]})
        return {
            "location": {
                "hierarchy": hierarchy,
                "jurisdiction": leg["body"] or None,
                "armistice": bool(leg["body"])},
            "quantum": quantum,
            "heading_deg": round(self.heading, 1),
            "contract": contract,
            "player": "MockPilot",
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

# ------------------------------------------------------------------- layout
#
# The panel layout (profiles -> sections -> buttons) lives server-side
# in LAYOUT_FILE, edited as a whole from the panel via GET/POST
# /api/layout. See docs/panel-layout-strategy.md for the model.
#
# Starter profiles cover Kevin's whole hangar. Button "action" ids were
# verified 2026-12-19 against the live game's ListTriggerableActions
# capture (191 actions; see live-fix/mapping-notes.md) — earlier guessed
# v_* ids were remapped or dropped to match. Any id a future patch stops
# exposing degrades gracefully — skipped in Use mode, shown as "missing"
# in Edit mode, where it can be rebound from the real action list.
# "mockAction" is the mock-mode alias so the same profiles work against
# the bridge's mock action list.
# "matchClassNames" are plausible exact class_names (unverified — the
# stream's real strings vary by patch); "matchKeys" do the real work:
# normalised substrings of class_name (e.g. "galaxy", "mole").

def _btn(action, label, mock=None, state=None, value=None, invert=False):
    b = {"action": action, "label": label}
    if mock:
        b["mockAction"] = mock
    if state:
        b["state"] = state
    if value is not None:
        b["stateValue"] = value
    if invert:
        b["invert"] = True
    return b


def _sec(sid, title, buttons, columns=3):
    return {"id": sid, "title": title, "columns": columns,
            "buttons": buttons}


def _flight_sec():
    return _sec("sec-flight", "Flight", [
        _btn("v_toggle_landing_system", "Landing Gear", "flight.gear",
             "vehicle.flight.gear", "DEPLOYED"),
        _btn("v_vtol_toggle", "VTOL", "flight.vtol",
             "vehicle.flight.vtol", "DEPLOYED"),
        _btn("v_lights", "Lights", "sys.lights",
             "vehicle.lights_enabled"),
        _btn("v_toggle_qdrive_engagement", "Spool Quantum",
             "flight.spool", "vehicle.quantum.state"),
        _btn("v_ifcs_vector_decoupling_toggle", "Decoupled",
             "flight.decouple", "vehicle.ifcs.coupled", None, True),
        _btn("v_ifcs_speed_limiter_toggle", "Speed Limiter",
             "flight.speedlimiter", "vehicle.ifcs.speed_limiter"),
    ])


def _master_sec():
    return _sec("sec-master", "Master Modes", [
        _btn("v_master_mode_set_scm", "SCM", "flight.scm",
             "vehicle.master_mode", "SCM"),
        _btn("v_master_mode_set_nav", "NAV", "flight.nav",
             "vehicle.master_mode", "NAVIGATION"),
        _btn("v_master_mode_cycle", "Cycle Mode"),
    ])


def _power_sec():
    return _sec("sec-power", "Power", [
        _btn("v_power_toggle", "Power", "sys.power",
             "vehicle.power.powerplants"),
        _btn("v_power_toggle_thrusters", "Engines", "sys.engines",
             "vehicle.power.engines"),
        _btn("v_power_toggle_weapons", "Weapons", "sys.weapons",
             "vehicle.power.weapons"),
        _btn("v_power_toggle_shields", "Shields", "sys.shields",
             "vehicle.power.shield_generators"),
    ])


def _systems_sec():
    return _sec("sec-systems", "Systems", [
        _btn("v_open_all_doors", "Doors Open", "door.all",
             "vehicle.doors.open", "OPENED"),
        _btn("v_lock_all_doors", "Doors Lock", "door.lock",
             "vehicle.doors.lock", "LOCKED"),
    ])


def _cargo_sec():
    return _sec("sec-cargo", "Cargo & Doors", [
        _btn("v_open_all_doors", "Open All Doors", "door.all",
             "vehicle.doors.open", "OPENED"),
        _btn("v_close_all_doors", "Close All Doors"),
        _btn("v_toggle_all_doors", "Toggle Doors", "door.all",
             "vehicle.doors.open", "OPENED"),
        _btn("v_lock_all_doors", "Lock All Doors", "door.lock",
             "vehicle.doors.lock", "LOCKED"),
        _btn("v_unlock_all_doors", "Unlock All Doors"),
    ])


def _mining_sec():
    return _sec("sec-mining", "Mining", [
        _btn("v_set_mining_mode", "Mining Mode", "mine.mode",
             "actor.operator_mode", "MINING"),
        _btn("v_toggle_mining_laser_type", "Laser Type",
             "mine.lasertype"),
        _btn("v_mining_use_consumable1", "Consumable 1",
             "mine.consumable1"),
        _btn("v_mining_use_consumable2", "Consumable 2",
             "mine.consumable2"),
        _btn("v_mining_use_consumable3", "Consumable 3",
             "mine.consumable3"),
        _btn("v_jettison_volatile_cargo", "Jettison Volatile Cargo",
             "mine.jettison"),
    ])


def _combat_sec():
    return _sec("sec-combat", "Combat", [
        _btn("v_weapon_staggered_fire_toggle", "Staggered Fire", None,
             "weapons.staggered_fire"),
        _btn("v_weapon_gimbals_state_toggle", "Gimbals Lock", None,
             "weapons.gimbals_locked"),
    ])


def _pip_sec():
    # Mirrors the PIP Settings section Kevin added to his live layout
    # on Dec 19 (same ids, labels, order); the bindings below are the
    # WeaponsSettings bools the bridge now streams. Lead and Combined
    # are the inverses of the lag/single bools, hence invert=True.
    return _sec("sec-pip", "PIP Settings", [
        _btn("v_weapon_pip_toggle_lead_lag", "Lead / Lag", None,
             "weapons.use_lag_pips"),
        _btn("v_weapon_pip_set_lead", "Set Lead", None,
             "weapons.use_lag_pips", None, True),
        _btn("v_weapon_pip_set_lag", "Set Lag", None,
             "weapons.use_lag_pips"),
        _btn("v_weapon_pip_fade_toggle", "PIP Fade", None,
             "weapons.use_fading_pips"),
        _btn("v_weapon_pip_prec_line_toggle", "Precision Line", None,
             "weapons.precision_lines"),
        _btn("v_weapon_pip_combination_type_set_combined_weapon_group",
             "Combined PIP", None, "weapons.use_single_pips", None, True),
        _btn("v_weapon_pip_combination_type_set_single", "Single PIP",
             None, "weapons.use_single_pips"),
    ], 5)


def _salvage_sec():
    return _sec("sec-salvage", "Salvage", [
        _btn("v_set_salvage_mode", "Salvage Mode"),
        _btn("v_salvage_focus_fracture", "Fracture Focus"),
        _btn("v_salvage_focus_disintegrate", "Disintegrate Focus"),
        _btn("v_salvage_toggle_gimbal_mode", "Gimbal Mode"),
        _btn("tractor_beam_vehicle_increase_distance",
             "Tractor Beam +"),
        _btn("tractor_beam_vehicle_decrease_distance",
             "Tractor Beam -"),
    ])


def _profile(pid, name, class_names, keys, sections):
    return {"id": pid, "name": name,
            "matchClassNames": class_names, "matchKeys": keys,
            "sections": sections}


def default_layout():
    """Seed layout: an 'All Ships' fallback (curated superset — it uses
    the same live ids + mock aliases as the ship profiles, so it works
    in both modes, unlike a raw dump of whichever action list happened
    to be live at seed time) plus one profile per ship in the hangar.
    Stable Flight / Master Modes / Power / Systems core with the role
    section swapped in per ship (GameGlass/CDYN pattern)."""
    profiles = [
        _profile("all", "All Ships", [], [], [
            _flight_sec(), _master_sec(), _cargo_sec(), _mining_sec(),
            _combat_sec(), _pip_sec(), _power_sec(), _systems_sec()]),
        _profile("galaxy", "RSI Galaxy", ["RSI_Galaxy"], ["galaxy"], [
            _flight_sec(), _master_sec(), _cargo_sec(),
            _power_sec(), _systems_sec()]),
        _profile("mole", "Argo MOLE", ["ARGO_MOLE"], ["mole"], [
            _flight_sec(), _master_sec(), _mining_sec(),
            _power_sec(), _systems_sec()]),
        _profile("pisces", "C8 Pisces",
                 ["ANVL_Pisces", "ANVL_C8_Pisces"], ["pisces", "c8"], [
                     _flight_sec(), _master_sec(), _cargo_sec(),
                     _power_sec(), _systems_sec()]),
        _profile("ursa", "Ursa Medivac",
                 ["RSI_Ursa", "RSI_Ursa_Medivac"], ["ursa"], [
                     _sec("sec-vehicle", "Vehicle", [
                         _btn("v_lights", "Lights", "sys.lights",
                              "vehicle.lights_enabled"),
                         _btn("v_power_toggle", "Power", "sys.power",
                              "vehicle.power.powerplants"),
                         _btn("v_power_toggle_thrusters", "Engines",
                              "sys.engines", "vehicle.power.engines"),
                     ]),
                     _cargo_sec(), _systems_sec()]),
        _profile("salvation", "RSI Salvation", ["RSI_Salvation"],
                 ["salvation"], [
                     _flight_sec(), _master_sec(), _salvage_sec(),
                     _power_sec(), _systems_sec()]),
        _profile("golem", "Drake Golem", ["DRAK_Golem"], ["golem"], [
            _flight_sec(), _master_sec(), _mining_sec(),
            _power_sec(), _systems_sec()]),
        _profile("moth", "MOTH", [], ["moth"], [
            _flight_sec(), _master_sec(), _power_sec(), _systems_sec()]),
        _profile("gladius", "Aegis Gladius", ["AEGS_Gladius"],
                 ["gladius"], [
                     _flight_sec(), _master_sec(), _combat_sec(),
                     _pip_sec(), _power_sec(), _systems_sec()]),
        _profile("hornet", "F7C-M Super Hornet Mk II",
                 ["ANVL_Hornet_F7CM", "ANVL_F7C_M_Super_Hornet_MkII"],
                 ["hornet", "f7c"], [
                     _flight_sec(), _master_sec(), _combat_sec(),
                     _pip_sec(), _power_sec(), _systems_sec()]),
        _profile("raft", "Argo RAFT", ["ARGO_RAFT"], ["raft"], [
            _flight_sec(), _master_sec(), _cargo_sec(),
            _power_sec(), _systems_sec()]),
        _profile("arrow", "Anvil Arrow", ["ANVL_Arrow"], ["arrow"], [
            _flight_sec(), _master_sec(), _combat_sec(),
            _pip_sec(), _power_sec(), _systems_sec()]),
        _profile("fury", "Mirai Fury", ["MRAI_Fury"], ["fury"], [
            _flight_sec(), _master_sec(), _combat_sec(),
            _pip_sec(), _power_sec(), _systems_sec()]),
    ]
    return {
        "version": 1,
        "rev": 0,
        "activeProfile": "all",
        "autoFollowShip": True,
        "pinnedProfile": None,
        "showStatusStrip": False,
        "profiles": profiles,
    }


def _clean_str(value, cap):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:cap] if value else None


def validate_layout(doc):
    """Validate + normalise a layout document. Raises ValueError."""
    if not isinstance(doc, dict):
        raise ValueError("layout must be an object")
    profiles_in = doc.get("profiles")
    if not isinstance(profiles_in, list) or not profiles_in:
        raise ValueError("layout.profiles must be a non-empty list")
    if len(profiles_in) > 40:
        raise ValueError("too many profiles")
    profiles = []
    seen_ids = set()
    for p in profiles_in:
        if not isinstance(p, dict):
            raise ValueError("profile must be an object")
        pid = _clean_str(p.get("id"), 64)
        name = _clean_str(p.get("name"), 80)
        if not pid or not name:
            raise ValueError("profile needs id and name")
        if pid in seen_ids:
            raise ValueError("duplicate profile id: " + pid)
        seen_ids.add(pid)
        sections_in = p.get("sections")
        if not isinstance(sections_in, list) or len(sections_in) > 30:
            raise ValueError("profile %s: bad sections" % pid)
        sections = []
        for sec in sections_in:
            if not isinstance(sec, dict):
                raise ValueError("section must be an object")
            sid = _clean_str(sec.get("id"), 64) or "sec"
            title = _clean_str(sec.get("title"), 80) or "Section"
            try:
                columns = int(sec.get("columns", 3))
            except (TypeError, ValueError):
                columns = 3
            columns = max(2, min(6, columns))
            buttons_in = sec.get("buttons")
            if not isinstance(buttons_in, list) or len(buttons_in) > 200:
                raise ValueError("section %s: bad buttons" % sid)
            buttons = []
            for b in buttons_in:
                if not isinstance(b, dict):
                    raise ValueError("button must be an object")
                action = _clean_str(b.get("action"), 160)
                if not action:
                    raise ValueError("button needs an action id")
                btn = {"action": action,
                       "label": _clean_str(b.get("label"), 80) or action}
                mock = _clean_str(b.get("mockAction"), 160)
                if mock:
                    btn["mockAction"] = mock
                state = _clean_str(b.get("state"), 120)
                if state:
                    btn["state"] = state
                if "stateValue" in b:
                    sv = b["stateValue"]
                    if isinstance(sv, str):
                        sv = sv.strip()[:40]
                        if sv:
                            btn["stateValue"] = sv
                    elif isinstance(sv, bool) or \
                            isinstance(sv, (int, float)):
                        btn["stateValue"] = sv
                if b.get("invert"):
                    btn["invert"] = True
                buttons.append(btn)
            sections.append({"id": sid, "title": title,
                             "columns": columns, "buttons": buttons})
        prof = {"id": pid, "name": name, "sections": sections}
        for field, cap in (("matchClassNames", 120), ("matchKeys", 64)):
            vals = p.get(field)
            cleaned = []
            if isinstance(vals, list):
                for v in vals[:20]:
                    v = _clean_str(v, cap)
                    if v:
                        cleaned.append(v)
            prof[field] = cleaned
        profiles.append(prof)
    active = _clean_str(doc.get("activeProfile"), 64) or "all"
    if active not in seen_ids:
        active = profiles[0]["id"]
    pinned = _clean_str(doc.get("pinnedProfile"), 64)
    if pinned not in seen_ids:
        pinned = None
    # Optimistic-concurrency revision (see LayoutStore.save). A layout
    # saved before rev existed has none -> 0, so the first save from any
    # tab still lands; anything not a sane non-negative int is also 0,
    # which then conflicts (409) once the stored rev has advanced.
    rev = doc.get("rev")
    if isinstance(rev, bool) or not isinstance(rev, int) \
            or rev < 0 or rev > 10 ** 12:
        rev = 0
    return {
        "version": 1,
        "rev": rev,
        "activeProfile": active,
        "autoFollowShip": bool(doc.get("autoFollowShip", True)),
        "pinnedProfile": pinned,
        "showStatusStrip": bool(doc.get("showStatusStrip", False)),
        "profiles": profiles,
    }


class LayoutConflict(Exception):
    """A save arrived carrying a stale rev: another screen saved first.
    Carries the current stored document so the caller can hand it back
    (409) and the stale screen can refresh instead of clobbering."""

    def __init__(self, current):
        Exception.__init__(self, "layout changed elsewhere")
        self.current = current


class LayoutStore:
    """Persisted panel layout, mirroring ConnectionSettings' pattern
    (same atomic tmp + os.replace write). Seeds the hangar starter
    profiles on first run.

    Saves are optimistic-concurrency checked on the document's integer
    "rev": the posted rev must equal the stored rev, and an accepted
    save is stored with rev + 1. A tab left open on an old layout
    therefore gets a LayoutConflict instead of silently overwriting a
    newer layout edited on another screen."""

    def __init__(self):
        self.lock = threading.Lock()
        self.doc = None
        try:
            with open(LAYOUT_FILE) as fh:
                self.doc = validate_layout(json.load(fh))
        except Exception:
            self.doc = None
        if self.doc is None:
            self.doc = default_layout()
            self._persist(self.doc)

    def _persist(self, doc):
        tmp = LAYOUT_FILE + ".tmp"
        try:
            parent = os.path.dirname(LAYOUT_FILE)
            if parent and not os.path.isdir(parent):
                os.makedirs(parent)
            with open(tmp, "w") as fh:
                json.dump(doc, fh)
            os.replace(tmp, LAYOUT_FILE)
        except Exception as exc:
            print("[bridge] could not persist layout: %s" % exc)

    def get(self):
        with self.lock:
            return json.loads(json.dumps(self.doc))

    def rev(self):
        """Current layout revision, for the SSE payload (layout_rev)."""
        with self.lock:
            return self.doc.get("rev", 0)

    def save(self, doc):
        cleaned = validate_layout(doc)  # raises ValueError
        with self.lock:
            current_rev = self.doc.get("rev", 0)
            if cleaned["rev"] != current_rev:
                raise LayoutConflict(
                    json.loads(json.dumps(self.doc)))
            cleaned["rev"] = current_rev + 1
            self.doc = cleaned
            self._persist(cleaned)
            return json.loads(json.dumps(cleaned))


LAYOUT = LayoutStore()


class MarkerPersistenceError(Exception):
    pass


class MarkerConflictError(Exception):
    pass


class MarkerStore:
    """Persisted personal map markers for the Map tab: a name pinned to
    a named location (system / body / zone) with an optional note.
    Same atomic tmp + os.replace write as the layout store. The game
    feed names where you are but gives no coordinates, so a marker is
    a place name, not a point — the panel plots it on its body."""

    def __init__(self):
        self.lock = threading.Lock()
        self.items = []
        self.rev = 0    # moves on every change, for the SSE payload
        self._load_failed = False
        try:
            with open(MARKERS_FILE) as fh:
                data = json.load(fh)
            if not isinstance(data, list) or not all(
                    isinstance(m, dict) for m in data):
                raise ValueError("invalid marker list")
            # Invalid expiry values cannot safely participate in pruning.
            # Unknown fields and legacy string IDs remain unchanged.
            for marker in data:
                expiry = marker.get("expiresAt")
                if expiry is not None and (
                        not isinstance(expiry, (int, float)) or
                        not math.isfinite(expiry)):
                    raise ValueError("invalid marker expiry")
            self.items = data
        except FileNotFoundError:
            pass  # Only a missing file is an empty store.
        except (OSError, ValueError, OverflowError):
            self._load_failed = True

    def _ensure_loaded(self):
        if self._load_failed:
            raise MarkerPersistenceError(
                "Existing marker data could not be read; no changes saved. "
                "Restore or repair the file, then restart the bridge.")

    def _persist(self, items):
        """Publish memory/revision only after the atomic disk write succeeds."""
        self._ensure_loaded()
        tmp = None
        try:
            parent = os.path.dirname(MARKERS_FILE) or "."
            os.makedirs(parent, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                    mode="w", dir=parent, prefix=".markers-",
                    suffix=".tmp", delete=False) as fh:
                tmp = fh.name
                json.dump(items, fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, MARKERS_FILE)
        except (OSError, TypeError, ValueError) as exc:
            raise MarkerPersistenceError("Could not save markers; try again") from exc
        finally:
            if tmp is not None and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        self.items = items
        self.rev += 1

    DANGER_TYPES = ("pirates", "interdiction", "other")
    DANGER_TTL_S = 3600

    def _prune(self):
        """Drop expired danger flags (caller holds the lock). Ordinary
        markers carry no expiresAt and are never dropped."""
        now = time.time()
        keep = [m for m in self.items
                if not m.get("expiresAt") or m["expiresAt"] > now]
        if len(keep) != len(self.items):
            self._persist(keep)

    def list(self):
        with self.lock:
            self._ensure_loaded()
            self._prune()
            return json.loads(json.dumps(self.items))

    def snapshot(self):
        """Read a committed result without starting another disk write."""
        with self.lock:
            self._ensure_loaded()
            return json.loads(json.dumps(self.items))

    def add(self, data):
        self._ensure_loaded()
        kind = data.get("kind") or "marker"
        if kind not in ("marker", "danger", "mining"):
            raise ValueError("unknown marker kind")
        # A mining find is named after what was found.
        name = _clean_str(
            data.get("resource" if kind == "mining" else "name"), 60)
        if not name:
            raise ValueError("a mining find needs a resource"
                             if kind == "mining"
                             else "marker needs a name")
        marker = {
            "name": name,
            "system": _clean_str(data.get("system"), 40) or "",
            "body": _clean_str(data.get("body"), 60) or "",
            "zone": _clean_str(data.get("zone"), 80) or "",
            "note": _clean_str(data.get("note"), 140) or "",
            "created": int(time.time()),
        }
        if kind == "danger":
            dtype = data.get("dangerType") or "other"
            if dtype not in self.DANGER_TYPES:
                raise ValueError("unknown danger type")
            # Private flags only: they live on this bridge and lapse
            # after an hour, whatever the page asks for.
            marker["kind"] = "danger"
            marker["dangerType"] = dtype
            marker["expiresAt"] = int(time.time()) + self.DANGER_TTL_S
        if kind == "mining":
            marker["kind"] = "mining"
            marker["resource"] = name
            if not (marker["system"] or marker["body"] or marker["zone"]):
                raise ValueError("a mining find needs a location")
            scu = data.get("scu")
            if scu is not None and scu != "":
                try:
                    scu = float(scu)
                except (TypeError, ValueError):
                    raise ValueError("scu must be a number")
                if not 0 <= scu <= 100000:   # also rejects NaN
                    raise ValueError("scu out of range")
                marker["scu"] = round(scu, 2)
        with self.lock:
            # Check even UUID collisions (and legacy IDs) under the lock.
            used = {m.get("id") for m in self.items
                    if isinstance(m.get("id"), str)}
            base = "m" + uuid.uuid4().hex
            marker_id, suffix = base, 0
            while marker_id in used:
                suffix += 1
                marker_id = "%s-%d" % (base, suffix)
            marker["id"] = marker_id
            now = time.time()
            keep = [m for m in self.items
                    if not m.get("expiresAt") or m["expiresAt"] > now]
            self._persist(keep + [marker])
            return dict(marker)

    def delete(self, marker_id):
        with self.lock:
            self._ensure_loaded()
            if not marker_id:
                raise ValueError("marker id required")
            matches = [i for i, m in enumerate(self.items)
                       if m.get("id") == marker_id]
            if len(matches) > 1:
                # Old files may already contain timestamp collisions. Do not
                # guess which record the user meant, or rewrite their IDs.
                raise MarkerConflictError("Duplicate marker id; nothing deleted")
            if not matches:
                return False
            i = matches[0]
            self._persist(self.items[:i] + self.items[i + 1:])
            return True


MARKERS = MarkerStore()

# ------------------------------------------------------------- live gRPC client

def _pct(value):
    """Game gauges arrive as fractions (0..1) or percents; normalize to %.
    None when the game sent something that is not a finite number.
    The schema doesn't document the scale, so this is a guess at every
    value (a true 1% would come out as 100%). Live payloads therefore
    name every percentage in "scale_unverified"."""
    value = float(value or 0.0)
    if not math.isfinite(value):
        return None
    return round(value * 100, 1) if value <= 1.5 else round(value, 1)


def _pct_int(value):
    pct = _pct(value)
    return None if pct is None else int(round(pct))


# The game sends the largest float32 for "no reading" (seen live on
# radar_altitude, 2026-12-31).
_NO_READING = 3.4e38


def _num(value, digits=1):
    """A finite float, rounded, else None. NaN / Infinity would make
    the SSE frame invalid JSON and the pages would drop it whole."""
    value = float(value)
    if not math.isfinite(value) or abs(value) >= _NO_READING:
        return None
    return round(value, digits)


def _enum(enum_type, value, prefix):
    """An enum value's short name. None for UNSPECIFIED (proto3's "not
    set") and for a value newer than our vendored schema: Name() raises
    on those, which would otherwise drop the whole stream."""
    try:
        name = enum_type.Name(value).replace(prefix, "")
    except ValueError:
        return None
    return None if name == "UNSPECIFIED" else name


# Presence in proto3. Fields marked `optional`, and all sub-messages,
# have explicit presence: HasField() says whether the game sent them,
# and a missing one becomes None. Plain scalars (speed, heading,
# hydrogen_fuel, shields.level, every bool...) have none: a 0 on the
# wire and a field never sent look identical. Those are passed through
# as they read, and the numeric ones reading 0 are named in the
# payload's "zero_or_unset" list so a page can say "0, or not reported"
# instead of claiming either.

def _flight_block(ins, implicit):
    """The HUD's instruments, from VehicleFlightInstruments. implicit()
    records a plain scalar that reads 0 (see above)."""
    has_alt = ins.HasField("altitude")
    has_g = ins.HasField("g_meter")
    implicit("radar_altitude_m", ins.radar_altitude)
    implicit("vertical_speed_ms", ins.vertical_speed_indicator)
    implicit("atmo_density", ins.atmospheric_density)
    if has_g:
        implicit("g", ins.g_meter.current)
        implicit("g_max", ins.g_meter.max)
    return {
        "quantum_fuel_pct": (_pct(ins.quantum_fuel)
                             if ins.HasField("quantum_fuel") else None),
        "altitude_m": _num(ins.altitude) if has_alt else None,
        "radar_altitude_m": _num(ins.radar_altitude),
        "vertical_speed_ms": _num(ins.vertical_speed_indicator),
        "atmo_density": _num(ins.atmospheric_density, 3),
        "g": _num(ins.g_meter.current, 2) if has_g else None,
        "g_max": _num(ins.g_meter.max, 2) if has_g else None,
    }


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


# QuantumTravelState -> the display words the pages already use.
QUANTUM_LABELS = {"OFF": "Off", "IDLE": "Idle", "ALIGNING": "Spooling",
                  "TRAVELING": "In Quantum", "COOLDOWN": "Cooldown"}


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
        if MOCK_ONLY:
            return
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
        if MOCK_ONLY:
            return {"state": "mock", "error": "", "live": False}
        with self.lock:
            return {"state": self.state, "error": self.error,
                    "live": self.state == "live" and
                            (time.time() - self.latest_at) < 3.0}

    def payload(self):
        if MOCK_ONLY:
            return None
        with self.lock:
            if (self.state == "live" and self.latest is not None
                    and (time.time() - self.latest_at) < 3.0):
                return self.latest
            return None

    # -- connection loop --------------------------------------------------
    def _run(self):
        while not MOCK_ONLY and not self._stop.is_set():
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
                    QTARGET.on_feed((payload["nav"]["quantum"] or {})
                                    .get("destination"))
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
        class_name = ""
        role = ""
        # None = the game did not report it. The pages draw a dash.
        speed = None
        quantum = None
        fuel = None
        shields = None
        crime = None
        hull = None
        flight = None
        weapons = None
        has_vehicle = False
        states = {}
        nav = {"location": None, "quantum": None, "heading_deg": None,
               "contract": None, "player": ""}
        zero_or_unset = []
        scale_unverified = []

        def implicit(name, raw):
            if raw == 0:
                zero_or_unset.append(name)

        def scaled(name, *values):
            if any(value is not None for value in values):
                scale_unverified.append(name)

        if resp.HasField("actor"):
            if resp.actor.HasField("state"):
                crime = int(resp.actor.state.crime_stat)
                implicit("crimestat", crime)
            if resp.actor.state.HasField("operator_mode"):
                states["actor.operator_mode"] = _enum(
                    types_pb2.ActorOperatorMode,
                    resp.actor.state.operator_mode,
                    "ACTOR_OPERATOR_MODE_")
            astate = resp.actor.state
            nav["player"] = astate.player_name or ""
            if astate.HasField("location"):
                loc = astate.location
                nav["location"] = {
                    "hierarchy": [
                        {"id": h.id or "", "name": h.display_name or ""}
                        for h in loc.hierarchy],
                    "jurisdiction": (
                        loc.jurisdiction.display_name
                        if loc.HasField("jurisdiction") else None),
                    "armistice": bool(loc.armistice_zone),
                }
            if astate.HasField("tracked_contract") and \
                    astate.tracked_contract.HasField("details"):
                det = astate.tracked_contract.details
                nav["contract"] = {
                    "title": det.title or "",
                    "objective": (
                        det.current_objective.text
                        if det.HasField("current_objective") else ""),
                    "giver": det.giver_name or "",
                    "completed": int(det.objectives_completed),
                    "total": int(det.objectives_total),
                    "ends_at_ms": (int(det.ends_at_unix_ms)
                                   if det.HasField("ends_at_unix_ms")
                                   else None),
                }
        if resp.HasField("game") and resp.game.HasField("debug"):
            dbg = resp.game.debug
            if dbg.fps:
                self._fps = int(round(dbg.fps))
            if dbg.HasField("network") and dbg.network.ping_ms:
                self._ping = int(round(dbg.network.ping_ms))
        if resp.HasField("weapons"):
            w = resp.weapons
            weapons = {
                "preset": w.preset_name or "",
                "items": [{"name": i.name or "",
                           "powered": bool(i.is_powered),
                           "ready": bool(i.ready_to_fire)}
                          for i in w.weapons]}
            if w.HasField("settings"):
                states["weapons.staggered_fire"] = \
                    bool(w.settings.staggered_fire)
                states["weapons.gimbals_locked"] = \
                    bool(w.settings.gimbals_locked)
                states["weapons.use_lag_pips"] = \
                    bool(w.settings.use_lag_pips)
                states["weapons.use_single_pips"] = \
                    bool(w.settings.use_single_pips)
                states["weapons.use_fading_pips"] = \
                    bool(w.settings.use_fading_pips)
                states["weapons.precision_lines"] = \
                    bool(w.settings.precision_lines)
            for cm in w.countermeasures:
                tname = _enum(types_pb2.Countermeasures.CountermeasureType,
                              cm.type, "COUNTERMEASURE_TYPE_")
                if tname:
                    states["weapons.countermeasures." + tname.lower()] = \
                        int(cm.amount)
        # On foot the game may still send an empty vehicle message; its
        # default values are not readings.
        if resp.HasField("vehicle") and resp.vehicle.HasField("state"):
            v = resp.vehicle.state
            has_vehicle = bool(v.class_name or v.name or
                               v.HasField("flight"))
        if has_vehicle:
            ship = v.class_name or v.name or "—"
            class_name = v.class_name or ""
            role = v.manufacturer or ""
            states["vehicle.lights_enabled"] = bool(v.lights_enabled)
            if v.HasField("doors"):
                states["vehicle.doors.open"] = _enum(
                    types_pb2.VehicleDoorState.DoorOpenState,
                    v.doors.open_state, "DOOR_OPEN_STATE_")
                states["vehicle.doors.lock"] = _enum(
                    types_pb2.VehicleDoorState.DoorLockState,
                    v.doors.lock_state, "DOOR_LOCK_STATE_")
            if v.HasField("annunciators"):
                ann = v.annunciators
                for fname in ("pwr", "wpn", "thr", "shld", "cool",
                              "qdrv", "radr", "prox", "hit", "misl"):
                    states["vehicle.annunciators." + fname] = _enum(
                        types_pb2.VehicleAnnunciator.AnnunciatorState,
                        getattr(ann, fname), "ANNUNCIATOR_STATE_")
            if v.HasField("flight"):
                fl = v.flight
                if fl.HasField("instruments"):
                    ins = fl.instruments
                    speed = _num(ins.speed)
                    nav["heading_deg"] = _num(ins.heading)
                    fuel = _pct(ins.hydrogen_fuel)
                    implicit("speed_ms", ins.speed)
                    implicit("heading_deg", ins.heading)
                    implicit("fuel_pct", ins.hydrogen_fuel)
                    flight = _flight_block(ins, implicit)
                    scaled("fuel_pct", fuel)
                    scaled("quantum_fuel_pct", flight["quantum_fuel_pct"])
                if fl.HasField("state"):
                    fst = fl.state
                    states["vehicle.flight.landed"] = bool(fst.is_landed)
                    for fname in ("gear", "vtol", "transformation"):
                        if fst.HasField(fname):
                            states["vehicle.flight." + fname] = _enum(
                                types_pb2.VehicleComponentDeploymentState,
                                getattr(fst, fname),
                                "VEHICLE_COMPONENT_DEPLOYMENT_STATE_")
                if fl.HasField("settings"):
                    st = fl.settings
                    for fname in ("ifcs_coupled", "ifcs_esp",
                                  "ifcs_gravity_compensation", "ifcs_g_safe",
                                  "ifcs_cruise_mode", "ifcs_speed_limiter",
                                  "ifcs_proximity_assist",
                                  "ifcs_proximity_assist_landing",
                                  "ifcs_stability", "ifcs_core",
                                  "ifcs_wind_compensation",
                                  "ifcs_command_behaviour"):
                        if st.HasField(fname):
                            av = getattr(st, fname)
                            # key style matches the mock states and the
                            # panel bindings: vehicle.ifcs.<name>
                            states["vehicle." + fname.replace("_", ".", 1)] = {
                                "enabled": bool(av.enabled),
                                "active": bool(av.active)}
                    states["vehicle.advanced_hud"] = bool(
                        st.advanced_hud_enabled_scm
                        or st.advanced_hud_enabled_nav)
                if fl.HasField("instruments") and \
                        fl.instruments.HasField("boost"):
                    boost = fl.instruments.boost
                    states["vehicle.boost.engaged"] = bool(boost.engaged)
                    # output is normalised to a percent like the other
                    # gauges; reserves stays the raw 0..1 ratio it has
                    # always been in this dict.
                    states["vehicle.boost.output"] = _pct(boost.output)
                    states["vehicle.boost.reserves"] = \
                        _num(boost.reserves, 3)
                    states["vehicle.boost.critical"] = \
                        bool(boost.critical)
                    implicit("vehicle.boost.reserves", boost.reserves)
                    for key in ("vehicle.boost.output",
                                "vehicle.boost.reserves"):
                        scaled(key, states[key])
            if v.HasField("power"):
                pw = v.power
                for fname in ("powerplants", "engines", "weapons",
                              "coolers", "life_support",
                              "gravity_generators", "sensors",
                              "shield_generators", "shield_emitters"):
                    states["vehicle.power." + fname] = \
                        bool(getattr(pw, fname))
            if v.HasField("shields"):
                shields = _pct_int(v.shields.level)
                implicit("shield_pct", v.shields.level)
                states["vehicle.shields.faces"] = [
                    _pct_int(f) for f in v.shields.faces]
                scaled("shield_pct", shields)
                scaled("vehicle.shields.faces",
                       *states["vehicle.shields.faces"])
            if v.HasField("health"):
                hull = _pct_int(v.health)
                scaled("hull_pct", hull)
            if v.HasField("master_mode"):
                states["vehicle.master_mode"] = _enum(
                    types_pb2.VehicleMasterMode, v.master_mode.mode,
                    "VEHICLE_MASTER_MODE_")
                states["vehicle.master_mode.spooled"] = \
                    bool(v.master_mode.spooled)
            if v.HasField("quantum_travel"):
                qt = v.quantum_travel
                qname = _enum(types_pb2.QuantumTravelState, qt.state,
                              "QUANTUM_TRAVEL_STATE_")
                states["vehicle.quantum.state"] = qname
                # The reported state only: nothing is inferred when the
                # game sends no quantum_travel, or leaves it unspecified.
                quantum = QUANTUM_LABELS.get(qname)
                states["vehicle.quantum.spool_ratio"] = \
                    _num(qt.spool_ratio, 3)
                states["vehicle.quantum.calibration_ratio"] = \
                    _num(qt.calibration_ratio, 3)
                if qt.HasField("destination"):
                    nav["quantum"] = {
                        "destination": qt.destination.display_name or "",
                        "destination_id": qt.destination.id or "",
                        "eta_s": (_num(qt.eta_seconds)
                                  if qt.HasField("eta_seconds")
                                  else None),
                        "remaining_m": (
                            _num(qt.remaining_distance_m)
                            if qt.HasField("remaining_distance_m")
                            else None),
                    }
        return {
            "mock": False,
            "live": True,
            "has_vehicle": has_vehicle,
            "ship": ship,
            "ship_key": None,
            "class_name": class_name,
            "role": role,
            "speed_ms": speed,
            "quantum": quantum,
            "fuel_pct": fuel,
            "shield_pct": shields,
            "hull_pct": hull,
            "crimestat": crime,
            "fps": self._fps or None,
            "ping_ms": self._ping or None,
            "states": states,
            "nav": nav,
            "flight": flight,
            "weapons": weapons,
            "zero_or_unset": zero_or_unset,
            "scale_unverified": scale_unverified,
            "ts": int(time.time()),
        }

    # -- actions ------------------------------------------------------------
    def trigger(self, action_name):
        """Returns (ok, game_status_name, message)."""
        if MOCK_ONLY:
            return (False, "MOCK_ONLY", "Live transport is disabled")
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

def load_static(relpath):
    """Read one of the fixed static files: next to the server first
    (Docker), then under ../panel (local checkout)."""
    for path in (os.path.join(HERE, relpath),
                 os.path.join(HERE, "..", "panel", relpath)):
        if os.path.exists(path):
            with open(path, "rb") as fh:
                return fh.read()
    return None


class MapFocus:
    """The latest place the iPad asked the map page to fly to.
    A monotonically increasing counter lets the map page tell a new
    request from the one it already handled."""

    def __init__(self):
        self.lock = threading.Lock()
        self.place = ""
        self.n = 0

    def set(self, place):
        with self.lock:
            self.place = place
            self.n += 1
            return {"place": self.place, "n": self.n}

    def snapshot(self):
        with self.lock:
            return {"place": self.place, "n": self.n}


MAP_FOCUS = MapFocus()


# ------------------------------------------------------- game log events

class EventStore:
    """The last 300 parsed Game.log events. Each stored event gets
    an increasing id so pages can ask only for what is newer than
    the last id they saw (GET /api/events?since=<id>)."""

    MAX = 300

    def __init__(self):
        self.lock = threading.Lock()
        self.events = []
        self.next_id = 1

    def add(self, event):
        with self.lock:
            stored = dict(event)
            stored["id"] = self.next_id
            self.next_id += 1
            self.events.append(stored)
            if len(self.events) > self.MAX:
                del self.events[:len(self.events) - self.MAX]
            return stored

    def since(self, since_id):
        with self.lock:
            return [dict(e) for e in self.events
                    if e["id"] > since_id]

    def latest_id(self):
        with self.lock:
            return self.next_id - 1


EVENTS = EventStore()
EVENTS_TOKEN = os.environ.get("BRIDGE_EVENTS_TOKEN", "")
GAMELOG_PATH = os.environ.get("BRIDGE_GAMELOG_PATH", "")
_agent_last_post = [0.0]  # time.time() of the last accepted POST


class OmStore:
    """Orbital-marker counts per parent body, from the Game.log
    OM Nav Point registrations. Parents are the game's raw entity
    ids; the panel maps them to chart places through the ids it
    learns from the feed. rev bumps whenever a count changes, and
    rides the telemetry stream so the panel refetches on change."""

    def __init__(self):
        self.lock = threading.Lock()
        self.parents = {}
        self.rev = 0

    def add(self, parent_id, om_id):
        with self.lock:
            seen = self.parents.setdefault(parent_id, set())
            if om_id not in seen:
                seen.add(om_id)
                self.rev += 1

    def snapshot(self):
        with self.lock:
            return {"parents": {k: len(v)
                                for k, v in self.parents.items()},
                    "rev": self.rev}


OMS = OmStore()

QTNAMES_FILE = os.environ.get("BRIDGE_QTNAMES_FILE", "") or \
    os.path.join(os.path.dirname(os.path.abspath(MARKERS_FILE)),
                 "qtnames.json")


class QtNameStore:
    """Quantum-target id -> destination name pairs, learned by the
    panel from the telemetry feed (a Game.log quantum_target event
    carries only a point id; the feed's quantum.destination names
    it). Persisted next to markers.json so names survive restarts
    and later events resolve. The token is never involved: this is
    the panel's own LAN API, like markers."""

    def __init__(self):
        self.lock = threading.Lock()
        self.names = {}
        try:
            with open(QTNAMES_FILE) as fh:
                data = json.load(fh)
            if isinstance(data, dict) and \
                    isinstance(data.get("names"), dict):
                self.names = {str(k): str(v)
                              for k, v in data["names"].items()}
        except Exception:
            self.names = {}

    def _persist(self):
        tmp = QTNAMES_FILE + ".tmp"
        try:
            parent = os.path.dirname(QTNAMES_FILE)
            if parent and not os.path.isdir(parent):
                os.makedirs(parent)
            with open(tmp, "w") as fh:
                json.dump({"names": self.names}, fh)
            os.replace(tmp, QTNAMES_FILE)
        except Exception as exc:
            print("[bridge] could not persist qtnames: %s" % exc)

    def all(self):
        with self.lock:
            return dict(self.names)

    def put(self, qid, name):
        with self.lock:
            if self.names.get(qid) == name:
                return False
            self.names[qid] = name
            self._persist()
            return True


QTNAMES = QtNameStore()

LEARNED_FILE = os.environ.get("BRIDGE_LEARNED_FILE", "") or \
    os.path.join(os.path.dirname(os.path.abspath(MARKERS_FILE)),
                 "learned_places.json")
_LEARNED_ID = re.compile(r"^learned-[a-z0-9-]{1,72}$")
_PLACE_REF = re.compile(r"^[a-z0-9-]{1,72}$")


class LearnedPlaceStore:
    """Places the map met in the feed but did not have in
    panel/data/places.json (an unknown quantum destination or
    location), plus where Kevin later placed them with "Place this".
    Persisted next to markers.json with the same atomic write; the
    shipped places.json is never written by the bridge."""

    MAX = 500
    TYPES = ("unknown", "station", "landing zone", "outpost",
             "lagrange", "other")

    def __init__(self):
        self.lock = threading.Lock()
        self.places = []
        try:
            with open(LEARNED_FILE) as fh:
                data = json.load(fh)
            if isinstance(data, dict) and \
                    isinstance(data.get("places"), list):
                self.places = [p for p in data["places"]
                               if isinstance(p, dict) and
                               _LEARNED_ID.match(str(p.get("id", "")))]
        except Exception:
            self.places = []

    def _persist(self):
        tmp = LEARNED_FILE + ".tmp"
        try:
            parent = os.path.dirname(LEARNED_FILE)
            if parent and not os.path.isdir(parent):
                os.makedirs(parent)
            with open(tmp, "w") as fh:
                json.dump({"places": self.places}, fh)
            os.replace(tmp, LEARNED_FILE)
        except Exception as exc:
            print("[bridge] could not persist learned places: %s" % exc)

    def all(self):
        with self.lock:
            return json.loads(json.dumps(self.places))

    @classmethod
    def clean(cls, data):
        pid = str(data.get("id", ""))
        if not _LEARNED_ID.match(pid):
            raise ValueError("bad learned place id")
        name = _clean_str(data.get("name"), 80)
        system = _clean_str(data.get("system"), 40)
        if not name or not system or not _PLACE_REF.match(system):
            raise ValueError("name and system required")
        ptype = data.get("type") or "unknown"
        if ptype not in cls.TYPES:
            raise ValueError("unknown place type")
        parent = data.get("parentId") or system
        if not _PLACE_REF.match(str(parent)):
            raise ValueError("bad parentId")
        place = {"id": pid, "name": name, "system": system,
                 "type": ptype, "parentId": str(parent),
                 "placed": bool(data.get("placed"))}
        gid = _clean_str(data.get("gameId"), 40)
        if gid:
            place["gameId"] = gid
        return place

    def put(self, data):
        place = self.clean(data)
        with self.lock:
            for i, old in enumerate(self.places):
                if old.get("id") == place["id"]:
                    if old.get("gameId") and not place.get("gameId"):
                        place["gameId"] = old["gameId"]
                    if old == place:
                        return place
                    self.places[i] = place
                    self._persist()
                    return place
            if len(self.places) >= self.MAX:
                raise ValueError("learned place list is full")
            self.places.append(place)
            self._persist()
            return place


LEARNED = LearnedPlaceStore()


class QuantumTarget:
    """The target picked in the game's map, before the drive starts.

    The feed names a destination only once the drive is working on it;
    until then only Game.log knows, and it gives a bare point id. The
    two are paired on arrival at the final destination: the last place
    the feed named is then the one that was picked, also when the route
    had several stops."""

    def __init__(self):
        self.lock = threading.Lock()
        self.point_id = None
        self.shown = False
        self.fed = None         # last destination the feed named
        self.aborted_at = None  # log time of a jump stopped in flight

    def abort(self, line):
        with self.lock:
            self.aborted_at = gamelog.line_time(line)

    def on_event(self, event, line=""):
        """May relabel the event: the game logs an arrival also for a
        jump that was stopped half way."""
        with self.lock:
            if event["type"] == "quantum_arrived":
                gap = gamelog.seconds_between(self.aborted_at,
                                              event["time"])
                self.aborted_at = None
                if gap is not None and 0 <= gap <= 5:
                    event["type"] = "quantum_stopped"
                    self._clear()
            kind = event["type"]
            if kind == "quantum_target":
                self.point_id = event.get("point_id")
                self.shown = bool(self.point_id)
                self.fed = None
            elif kind == "quantum_arrived" and \
                    "Final Destination" in line:
                if self.point_id and self.fed:
                    QTNAMES.put(self.point_id, self.fed)
                self._clear()

    def cancel(self):
        with self.lock:
            self._clear()

    def _clear(self):
        self.point_id = self.fed = None
        self.shown = False

    def on_feed(self, destination):
        """The live feed's destination name, or None."""
        with self.lock:
            if destination:
                self.fed = destination
            elif self.fed:
                self.shown = False      # the jump ended or was stopped

    def view(self):
        with self.lock:
            if not self.shown:
                return None
            return {"point_id": self.point_id,
                    "name": QTNAMES.all().get(self.point_id)}


QTARGET = QuantumTarget()


def ingest_lines(lines):
    """Parse raw Game.log lines into the event store (and the
    orbital-marker counts). Returns how many events the lines
    produced."""
    count = 0
    for line in lines:
        om = gamelog.parse_om_line(line)
        if om:
            OMS.add(om["parent_id"], om["om_id"])
            continue
        if gamelog.is_jump_abort(line):
            QTARGET.abort(line)
            continue
        if gamelog.is_route_cancel(line):
            QTARGET.cancel()
            continue
        event = gamelog.parse_line(line)
        if event:
            QTARGET.on_event(event, line)
            EVENTS.add(event)
            count += 1
    return count


class GameLogTailer(threading.Thread):
    """Tails BRIDGE_GAMELOG_PATH (a read-only mount of the game's
    LIVE folder) without ever writing to it. Checks the file every
    second and reads only the end of it.

    The reported size is not trusted. The game keeps its log open, and
    over SMB through Docker Desktop the size then stays frozen, for
    stat and for ordinary reads alike. An O_DIRECT read skips that
    cache and sees the new lines, but returns nothing if it starts
    past the stale size, so each read starts at or before that size
    (measured 2026-12-31).

    The log is recognised by its opening bytes, which carry the
    session's start time, not by inode: a network share or a Docker
    mount may give the same file a new inode. So after an outage the
    same log resumes where it stopped, and a different log (the game
    restarted) is read from the top. The file is opened only to read,
    never held open, so the game can rename or replace it.

    While the file is unreachable the status reads "not_found" and
    the retry interval is 10s, with one console line per transition,
    never a stream of errors."""

    HEAD_BYTES = 512
    BLOCK = 4096            # O_DIRECT needs aligned offsets and buffers
    CHUNK = 256 * BLOCK

    def __init__(self, path):
        threading.Thread.__init__(self)
        self.daemon = True
        self.path = path
        self.status = "not_found"
        self._chunk = mmap.mmap(-1, self.CHUNK)     # page-aligned
        self._head = None      # opening bytes; None until first opened
        self._offset = 0
        self._reread = 0       # bytes read again by the last check
        self._buf = b""        # an unfinished last line

    def run(self):
        while True:
            time.sleep(self.poll())

    def poll(self):
        """One check of the file. Returns seconds until the next."""
        try:
            lines = self._read_new()
        except OSError:
            if self.status != "not_found":
                self.status = "not_found"
                print("[bridge] game log not found: %s "
                      "(retrying every 10s)" % self.path)
            return 10
        self.status = "ok"
        if lines:
            ingest_lines(lines)
        # The longer the size stays stale, the more each check re-reads.
        # Keep that to about 1 MB a second.
        return min(10, max(1, self._reread / 1e6))

    def _open(self):
        direct = getattr(os, "O_DIRECT", 0)     # Linux only
        if direct:
            try:
                return os.open(self.path, os.O_RDONLY | direct)
            except OSError as exc:
                if exc.errno != errno.EINVAL:   # not supported here
                    raise
        return os.open(self.path, os.O_RDONLY | getattr(os, "O_BINARY", 0))

    def _pread(self, fd, pos, count):
        if not hasattr(os, "preadv"):   # Windows
            os.lseek(fd, pos, os.SEEK_SET)
            return os.read(fd, count)
        if count > len(self._chunk):
            self._chunk = mmap.mmap(-1, count)
        n = os.preadv(fd, [memoryview(self._chunk)[:count]], pos)
        return self._chunk[:n]

    def _read_from(self, fd, offset):
        """Bytes from offset to the end of the file; b"" if none."""
        size = os.fstat(fd).st_size     # may lag behind, see above
        start = min(offset, max(size - 1, 0))
        start -= start % self.BLOCK
        self._reread = offset - start
        # One read has to span from there to past the offset.
        want = offset - start + self.CHUNK
        want += -want % self.BLOCK
        out, pos = [], start
        while True:
            part = self._pread(fd, pos, want)
            out.append(part)
            pos += len(part)
            if len(part) < want:
                break       # the end; anything newer waits a second
        return b"".join(out)[offset - start:]

    def _read_new(self):
        fd = self._open()
        try:
            head = self._pread(fd, 0, self.BLOCK)[:self.HEAD_BYTES]
            if self._head is None:
                offset, buf = os.fstat(fd).st_size, b""
                offset += len(self._read_from(fd, offset))
                data = b""      # first open: only new lines
                print("[bridge] tailing game log: %s" % self.path)
            elif not head:
                return []       # emptied, or not readable just yet
            elif head.startswith(self._head):
                # The same log, even if a stale view looks shorter:
                # reading it again from the top would repeat events.
                offset, buf = self._offset, self._buf
                data = self._read_from(fd, offset)
            else:
                offset, buf = 0, b""
                data = self._read_from(fd, 0)
                print("[bridge] game log replaced; reading from the top")
                QTARGET.cancel()
        finally:
            os.close(fd)
        # Only now, so a failed read is retried from the same place.
        self._head = head
        self._offset = offset + len(data)
        parts = (buf + data).split(b"\n")
        self._buf = parts.pop()
        return [p.rstrip(b"\r").decode("utf-8", "replace") for p in parts]


TAILER = GameLogTailer(GAMELOG_PATH) if GAMELOG_PATH else None


def gamelog_status():
    """Where events are coming from, for the connection view and
    the SSE payload: "ok" (tailing the file), "not_found",
    "agent" (the log agent posted recently), "mock", or "off"."""
    if GAMELOG_PATH:
        return TAILER.status if TAILER else "not_found"
    if _agent_last_post[0] and \
            time.time() - _agent_last_post[0] < 90:
        return "agent"
    if LIVE.status()["state"] != "live":
        return "mock"
    return "off"


class MockEventGenerator(threading.Thread):
    """When no log is configured and the bridge is serving mock
    telemetry, invent plausible events on a loose timer, in the
    same shapes the parser produces, so the EVENTS card can be
    exercised without the game."""

    PLACES = ["Seraphim Station", "Everus Harbor", "Delamar",
              "Levski", "Crusader", "Hurston"]
    TITLES = ["Vanduul-Tech Smugglers", "Missing Shipment",
              "Bounty Certification", "Cargo Run: Scrap"]

    def __init__(self):
        threading.Thread.__init__(self)
        self.daemon = True

    def _now(self):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def _event(self, step):
        kind = step % 6
        place = self.PLACES[step % len(self.PLACES)]
        title = self.TITLES[step % len(self.TITLES)]
        if kind == 0:
            return {"type": "location", "time": self._now(),
                    "place": place, "label": "Entered " + place}
        if kind == 1:
            if step % 12 == 1:
                # A bare point id, like the real log: the panel
                # resolves it from the feed's destination_id.
                return {"type": "quantum_target",
                        "time": self._now(),
                        "point_id": "mock-hurston"}
            return {"type": "quantum_target", "time": self._now(),
                    "place": place}
        if kind == 2:
            return {"type": "quantum_arrived", "time": self._now(),
                    "place": place, "ship": "ANVL_Liberator"}
        if kind == 3:
            return {"type": "contract_accepted",
                    "time": self._now(), "title": title}
        if kind == 4:
            return {"type": "contract_objective",
                    "time": self._now(),
                    "objective": "Deliver the cargo to " + place}
        return {"type": "contract_completed", "time": self._now(),
                "title": title}

    def run(self):
        step = 0
        time.sleep(6)
        while True:
            if not GAMELOG_PATH and \
                    LIVE.status()["state"] != "live":
                EVENTS.add(self._event(step))
                step += 1
            time.sleep(random.uniform(18, 40))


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
        "mock_only": MOCK_ONLY,
        "gamelog": gamelog_status(),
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
        parts = urllib.parse.urlsplit(self.path)
        path = parts.path
        if path in STATIC_FILES:
            relpath, ctype = STATIC_FILES[path]
            body = load_static(relpath)
            if body is None:
                self._send(404, {"error": "not found"})
            else:
                self._send(200, body, ctype)
        elif path == "/api/events":
            query = urllib.parse.parse_qs(parts.query)
            try:
                since = int(query.get("since", ["0"])[0])
            except (TypeError, ValueError):
                since = 0
            self._send(200, {"events": EVENTS.since(since),
                             "latest": EVENTS.latest_id()})
        elif path == "/api/actions":
            st = LIVE.status()
            if st["state"] == "live" and LIVE.actions:
                groups = {}
                for a in LIVE.actions:
                    groups.setdefault(a["group"], []).append(
                        {"id": a["id"], "label": a["label"],
                         "holdable": bool(a.get("holdable"))})
                self._send(200, {"mock": False, "live": True,
                                 "groups": groups})
            else:
                groups = {}
                for a in ACTIONS:
                    groups.setdefault(a["group"], []).append(
                        {"id": a["id"], "label": a["label"],
                         "holdable": bool(a.get("holdable"))})
                self._send(200, {"mock": True, "live": False,
                                 "groups": groups})
        elif path == "/api/layout":
            self._send(200, LAYOUT.get())
        elif path == "/api/markers":
            try:
                self._send(200, {"markers": MARKERS.list()})
            except MarkerPersistenceError as exc:
                self._send(503, {"ok": False, "error": str(exc)})
        elif path == "/api/oms":
            self._send(200, OMS.snapshot())
        elif path == "/api/qtnames":
            self._send(200, {"names": QTNAMES.all()})
        elif path == "/api/places/learned":
            self._send(200, {"places": LEARNED.all()})
        elif path == "/api/connection":
            self._send(200, connection_view())
        elif path == "/api/telemetry":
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
                    payload = STATE.frame()
                else:
                    payload = dict(payload)
                    # Picked in the game's map, drive not started yet.
                    payload["quantum_target"] = QTARGET.view()
                st = LIVE.status()
                payload["conn_state"] = st["state"]
                payload["conn_error"] = st["error"]
                # Lets screens notice a layout saved elsewhere and
                # reload it (see the panel's SSE handler).
                payload["layout_rev"] = LAYOUT.rev()
                # Latest iPad map-focus request (see /api/map-focus).
                payload["map_focus"] = MAP_FOCUS.snapshot()
                # Newest Game.log event id, so pages fetch
                # /api/events only when it moves.
                payload["events_rev"] = EVENTS.latest_id()
                payload["om_rev"] = OMS.rev
                payload["markers_rev"] = MARKERS.rev
                payload["gamelog"] = gamelog_status()
                self.wfile.write(
                    ("data: " + json.dumps(payload) + "\n\n").encode())
                self.wfile.flush()
                time.sleep(0.2)  # ~5 updates/sec
        except (BrokenPipeError, ConnectionResetError):
            pass  # client went away; normal

    def do_POST(self):
        data = self._body_json()
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/events":
            self._events_post(data)
        elif path == "/api/trigger":
            self._trigger(data)
        elif path == "/api/layout":
            try:
                saved = LAYOUT.save(data)
            except LayoutConflict as exc:
                self._send(409, {"ok": False,
                                 "error": "layout changed elsewhere",
                                 "layout": exc.current})
                return
            except ValueError as exc:
                self._send(400, {"ok": False, "error": str(exc)})
                return
            self._send(200, {"ok": True, "layout": saved})
        elif path == "/api/markers":
            self._markers(data)
        elif path == "/api/qtnames":
            qid = _clean_str(data.get("id"), 80)
            name = _clean_str(data.get("name"), 80)
            if not qid or not name:
                self._send(400, {"ok": False,
                                 "error": "id and name required"})
                return
            QTNAMES.put(qid, name)
            self._send(200, {"ok": True})
        elif path == "/api/places/learned":
            try:
                place = LEARNED.put(data)
            except ValueError as exc:
                self._send(400, {"ok": False, "error": str(exc)})
                return
            self._send(200, {"ok": True, "place": place,
                             "places": LEARNED.all()})
        elif path == "/api/map-focus":
            place = _clean_str(data.get("placeName"), 80)
            if not place:
                self._send(400, {"ok": False,
                                 "error": "placeName required"})
                return
            self._send(200, {"ok": True,
                             "map_focus": MAP_FOCUS.set(place)})
        elif path == "/api/connection":
            self._connection(data)
        elif path == "/api/ship":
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
        STATE.apply_action(match["id"])
        self._send(200, {"ok": True, "mock": True, "live": False,
                         "id": match["id"], "label": match["label"],
                         "message": "Bridge received: " + match["label"]})

    def _events_post(self, data):
        """The log agent on the gaming PC posts new Game.log lines.
        The shared token is required and is never logged; an unset
        token on the bridge rejects everything."""
        token = self.headers.get("X-Bridge-Token") or ""
        if not EVENTS_TOKEN or \
                not hmac.compare_digest(token, EVENTS_TOKEN):
            self._send(401, {"ok": False,
                             "error": "unauthorized"})
            return
        lines = data.get("lines")
        if not isinstance(lines, list):
            self._send(400, {"ok": False,
                             "error": "lines required"})
            return
        clean = [str(line) for line in lines[:2000]]
        count = ingest_lines(clean)
        _agent_last_post[0] = time.time()
        self._send(200, {"ok": True, "received": len(clean),
                         "events": count,
                         "latest": EVENTS.latest_id()})

    def _markers(self, data):
        try:
            if data.get("action") == "delete":
                if MARKERS.delete(str(data.get("id") or "")):
                    self._send(200, {"ok": True,
                                     "markers": MARKERS.snapshot()})
                else:
                    self._send(404, {"ok": False,
                                     "error": "unknown marker"})
                return
            marker = MARKERS.add(data)
            self._send(200, {"ok": True, "marker": marker,
                             "markers": MARKERS.snapshot()})
        except MarkerPersistenceError as exc:
            self._send(503, {"ok": False, "error": str(exc)})
        except MarkerConflictError as exc:
            self._send(409, {"ok": False, "error": str(exc)})
        except ValueError as exc:
            self._send(400, {"ok": False, "error": str(exc)})

    def _connection(self, data):
        if MOCK_ONLY:
            self._send(409, {"ok": False, "mock_only": True,
                             "error": "Mock-only mode: connection settings "
                                      "are unchanged; live transport is disabled"})
            return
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
    print("[bridge] game log events: path=%s, agent token %s"
          % (GAMELOG_PATH or "(none)",
             "set" if EVENTS_TOKEN else "unset"))
    if TAILER:
        TAILER.start()
    MockEventGenerator().start()
    # Mock orbital markers: six around every planet and moon, in
    # the chart's place ids, so the map's OM ticks can be
    # exercised without the game. Real counts arrive from the
    # log agent (or the shared-folder tailer) keyed by game ids.
    for _body in ("hurston", "crusader", "arccorp", "microtech",
                  "aberdeen", "magda", "arial", "ita", "cellin",
                  "daymar", "yela", "lyria", "wala", "calliope",
                  "clio", "euterpe", "pyro1", "pyro2", "pyro3",
                  "pyro4", "pyro5", "pyro6", "nyx1", "nyx2",
                  "nyx3", "delamar"):
        for _n in range(6):
            OMS.add(_body, "%s-om%d" % (_body, _n))
    if snap["desired"]:
        LIVE.start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
