"""Tests for bridge/server.py: the live converter, mock frames and markers.

Run from the repo root:  python3 -m unittest bridge/test_server.py

Needs no game, network or third-party package. With protobuf installed
the real generated classes are used, through a serialise/parse round
trip. Without it bridge/proto_standin.py builds stand-ins from the
vendored .proto files: that checks our logic and field names, but it is
not proof of real presence semantics, so WirePresenceTests shows as
skipped. All state files go to a temporary folder.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_TMP = tempfile.mkdtemp(prefix="sc-panel-test-")
for _var, _name in (("BRIDGE_STATE_FILE", "synthetic-settings.json"),
                    ("BRIDGE_LAYOUT_FILE", "layout.json"),
                    ("BRIDGE_MARKERS_FILE", "markers.json"),
                    ("BRIDGE_QTNAMES_FILE", "qtnames.json"),
                    ("BRIDGE_LEARNED_FILE", "learned_places.json")):
    os.environ[_var] = os.path.join(_TMP, _name)
os.environ["BRIDGE_GAMELOG_PATH"] = ""
os.environ["MOCK_MODE"] = "true"
os.environ["BRIDGE_MOCK_ONLY"] = "false"
os.environ["TELEMETRY_HOST"] = "synthetic.invalid"
os.environ["TELEMETRY_PASSPHRASE"] = ""
os.environ["BRIDGE_EVENTS_TOKEN"] = ""

import proto_standin  # noqa: E402
import server  # noqa: E402

try:    # needs protobuf only, not grpcio (server.py put gen/ on the path)
    from sc.game.telemetry.v1 import api_pb2, types_pb2 as T
    Frame = api_pb2.TelemetryStreamResponse
    server.types_pb2 = T
    REAL_PROTOBUF = True
except ImportError:
    REAL_PROTOBUF = False
    _DIR = os.path.join(HERE, "proto", "sc", "game", "telemetry", "v1")
    T = proto_standin.load(os.path.join(_DIR, "types.proto"),
                           os.path.join(_DIR, "api.proto"))
    server.types_pb2 = T
    Frame = T.TelemetryStreamResponse


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


def convert(**frame):
    msg = Frame(**frame)
    if REAL_PROTOBUF:   # over the wire and back, as the game sends it
        msg = Frame.FromString(msg.SerializeToString())
    payload = server.LiveClient(server.SETTINGS)._convert(msg)
    # What the browser will parse: NaN / Infinity must never get here.
    json.dumps(payload, allow_nan=False)
    return payload


def ship(**state):
    state.setdefault("class_name", "ARGO_MOLE")
    return T.VehicleFrame(state=T.VehicleState(**state))


def flying(**instruments):
    return ship(flight=T.VehicleFlight(
        instruments=T.VehicleFlightInstruments(**instruments)))


@unittest.skipUnless(REAL_PROTOBUF, "protobuf is not installed: presence "
                     "on the wire is UNVERIFIED, the converter tests ran "
                     "on stand-ins")
class WirePresenceTests(unittest.TestCase):
    """The proto3 facts the bridge relies on, from real messages."""

    def test_implicit_zero_is_not_sent(self):
        ins = T.VehicleFlightInstruments
        self.assertEqual(ins(speed=0.0).SerializeToString(),
                         ins().SerializeToString())
        with self.assertRaises(ValueError):
            ins().HasField("speed")

    def test_explicit_zero_survives(self):
        ins = T.VehicleFlightInstruments
        back = ins.FromString(ins(altitude=0.0).SerializeToString())
        self.assertTrue(back.HasField("altitude"))
        self.assertFalse(ins().HasField("altitude"))


class ConverterTests(unittest.TestCase):
    def test_nothing_reported_is_none_not_zero(self):
        p = convert()
        self.assertFalse(p["has_vehicle"])
        for key in ("speed_ms", "quantum", "fuel_pct", "shield_pct",
                    "hull_pct", "crimestat", "fps", "ping_ms", "flight",
                    "weapons"):
            self.assertIsNone(p[key], key)
        self.assertEqual(p["states"], {})

    def test_empty_vehicle_message_is_not_a_ship(self):
        p = convert(vehicle=T.VehicleFrame(state=T.VehicleState()))
        self.assertFalse(p["has_vehicle"])
        self.assertEqual(p["states"], {})

    def test_instruments(self):
        p = convert(vehicle=flying(
            speed=212.5, hydrogen_fuel=0.5, quantum_fuel=0.25,
            altitude=1500.0, radar_altitude=900.0, heading=271.5,
            vertical_speed_indicator=-12.5, atmospheric_density=0.5,
            g_meter=T.Gauge(current=2.5, max=8.0)))
        self.assertEqual(p["speed_ms"], 212.5)
        self.assertEqual(p["fuel_pct"], 50.0)
        self.assertEqual(p["nav"]["heading_deg"], 271.5)
        self.assertEqual(p["flight"], {
            "quantum_fuel_pct": 25.0, "altitude_m": 1500.0,
            "radar_altitude_m": 900.0, "vertical_speed_ms": -12.5,
            "atmo_density": 0.5, "g": 2.5, "g_max": 8.0})
        self.assertEqual(p["zero_or_unset"], [])

    def test_explicit_presence_tells_zero_from_absent(self):
        absent = convert(vehicle=flying(speed=1.0))["flight"]
        zero = convert(vehicle=flying(
            speed=1.0, altitude=0.0, quantum_fuel=0.0))["flight"]
        self.assertIsNone(absent["altitude_m"])
        self.assertIsNone(absent["quantum_fuel_pct"])
        self.assertIsNone(absent["g"])
        self.assertEqual(zero["altitude_m"], 0.0)
        self.assertEqual(zero["quantum_fuel_pct"], 0.0)

    def test_implicit_scalars_reading_zero_are_named(self):
        p = convert(vehicle=flying(heading=10.0))
        self.assertEqual(p["speed_ms"], 0.0)
        for key in ("speed_ms", "fuel_pct", "radar_altitude_m",
                    "vertical_speed_ms", "atmo_density"):
            self.assertIn(key, p["zero_or_unset"])
        self.assertNotIn("heading_deg", p["zero_or_unset"])
        # explicit-presence fields never appear there
        self.assertNotIn("altitude_m", p["zero_or_unset"])

    def test_every_live_percentage_is_marked_scale_unverified(self):
        """At any size: a reading over 1.5 doesn't prove the scale."""
        for raw, pct in ((0.87, 87), (1.0, 100), (60.0, 60)):
            p = convert(vehicle=ship(
                health=raw,
                shields=T.VehicleShields(level=raw, faces=[raw, raw]),
                flight=T.VehicleFlight(instruments=T.VehicleFlightInstruments(
                    speed=1.0, hydrogen_fuel=raw, quantum_fuel=raw,
                    boost=T.VehicleThrusterBoost(output=raw,
                                                 reserves=raw)))))
            self.assertEqual((p["fuel_pct"], p["shield_pct"], p["hull_pct"]),
                             (pct, pct, pct))    # conversion unchanged
            self.assertEqual(sorted(p["scale_unverified"]), [
                "fuel_pct", "hull_pct", "quantum_fuel_pct", "shield_pct",
                "vehicle.boost.output", "vehicle.boost.reserves",
                "vehicle.shields.faces"])
            self.assertNotIn("fuel_pct", p["zero_or_unset"])

    def test_unreported_percentages_are_not_marked(self):
        p = convert(vehicle=flying(speed=1.0))
        for key in ("quantum_fuel_pct", "shield_pct", "hull_pct",
                    "vehicle.boost.output"):
            self.assertNotIn(key, p["scale_unverified"])
        # the two marks are separate: a plain 0 still says "or unset"
        self.assertIn("fuel_pct", p["zero_or_unset"])

    def test_non_finite_numbers_become_none(self):
        p = convert(vehicle=flying(speed=float("nan"),
                                   hydrogen_fuel=float("inf"),
                                   altitude=float("-inf")))
        self.assertIsNone(p["speed_ms"])
        self.assertIsNone(p["fuel_pct"])
        self.assertIsNone(p["flight"]["altitude_m"])

    def test_largest_float_means_no_reading(self):
        # Seen live in space: radar_altitude = FLT_MAX.
        p = convert(vehicle=flying(radar_altitude=3.4028234663852886e+38))
        self.assertIsNone(p["flight"]["radar_altitude_m"])

    def test_quantum_is_only_what_was_reported(self):
        spooled = T.VehicleMasterModeState(
            mode=T.VEHICLE_MASTER_MODE_NAVIGATION, spooled=True)
        p = convert(vehicle=ship(master_mode=spooled))
        self.assertIsNone(p["quantum"])
        self.assertTrue(p["states"]["vehicle.master_mode.spooled"])
        for state, label in (("UNSPECIFIED", None), ("OFF", "Off"),
                             ("IDLE", "Idle"), ("ALIGNING", "Spooling"),
                             ("TRAVELING", "In Quantum"),
                             ("COOLDOWN", "Cooldown")):
            p = convert(vehicle=ship(
                master_mode=spooled,
                quantum_travel=T.VehicleQuantumTravel(
                    state=getattr(T, "QUANTUM_TRAVEL_STATE_" + state))))
            self.assertEqual(p["quantum"], label, state)
            self.assertEqual(p["states"]["vehicle.quantum.state"],
                             None if state == "UNSPECIFIED" else state)

    def test_unknown_enum_value_does_not_break_the_stream(self):
        p = convert(vehicle=ship(
            master_mode=T.VehicleMasterModeState(mode=99)))
        self.assertIsNone(p["states"]["vehicle.master_mode"])

    def test_weapons_and_operator_mode(self):
        p = convert(
            actor=T.ActorFrame(state=T.ActorState(
                operator_mode=T.ACTOR_OPERATOR_MODE_MINING)),
            weapons=T.WeaponsFrame(preset_name="Lasers", weapons=[
                T.WeaponState(name="Head", is_powered=True)]))
        self.assertEqual(p["states"]["actor.operator_mode"], "MINING")
        self.assertEqual(p["weapons"], {"preset": "Lasers", "items": [
            {"name": "Head", "powered": True, "ready": False}]})

    def test_contract_progress(self):
        def contract(**kw):
            return convert(actor=T.ActorFrame(state=T.ActorState(
                tracked_contract=T.ActorContract(
                    details=T.ContractDetails(title="Ore run", **kw)
                ))))["nav"]["contract"]
        c = contract(objectives_completed=1, objectives_total=3,
                     ends_at_unix_ms=1700000000000)
        self.assertEqual((c["completed"], c["total"], c["ends_at_ms"]),
                         (1, 3, 1700000000000))
        self.assertIsNone(contract()["ends_at_ms"])


class MockTests(unittest.TestCase):
    def test_mock_and_live_frames_have_the_same_shape(self):
        mock = server.MockState().tick()
        live = convert(vehicle=flying(speed=1.0),
                       weapons=T.WeaponsFrame())
        self.assertEqual(set(mock), set(live))
        self.assertEqual(set(mock["flight"]), set(live["flight"]))
        self.assertEqual(set(mock["weapons"]), set(live["weapons"]))
        self.assertTrue(mock["mock"])
        self.assertFalse(live["mock"])

    def test_screens_share_one_mock_frame(self):
        state = server.MockState()
        ticks = []
        real = state.tick
        state.tick = lambda: ticks.append(1) or real()
        for _ in range(5):
            state.frame()
        self.assertEqual(len(ticks), 1)

    def test_mining_mode_toggles(self):
        state = server.MockState()
        state.apply_action("mine.mode")
        self.assertEqual(state.states["actor.operator_mode"], "MINING")
        state.apply_action("mine.mode")
        self.assertEqual(state.states["actor.operator_mode"], "FLIGHT")

    def test_layout_mock_aliases_exist(self):
        known = set(a["id"] for a in server.ACTIONS)
        for prof in server.default_layout()["profiles"]:
            for sec in prof["sections"]:
                for btn in sec["buttons"]:
                    if btn.get("mockAction"):
                        self.assertIn(btn["mockAction"], known)


class MarkerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=_TMP)
        self.addCleanup(temp.cleanup)
        patch = mock.patch.object(server, "MARKERS_FILE",
                                  os.path.join(temp.name, "synthetic-markers.json"))
        patch.start()
        self.addCleanup(patch.stop)
        self.store = server.MarkerStore()

    def find(self, **extra):
        data = {"kind": "mining", "resource": "Quantainium",
                "system": "Stanton", "zone": "Lyria"}
        data.update(extra)
        return self.store.add(data)

    def test_mining_find(self):
        rev = self.store.rev
        mk = self.find(scu="12.5", note="big rock")
        self.assertEqual((mk["kind"], mk["name"], mk["scu"]),
                         ("mining", "Quantainium", 12.5))
        self.assertNotIn("expiresAt", mk)
        self.assertGreater(self.store.rev, rev)
        self.assertIn(mk["id"],
                      [m["id"] for m in server.MarkerStore().list()])

    def test_amount_is_optional(self):
        self.assertNotIn("scu", self.find())
        self.assertNotIn("scu", self.find(scu=""))

    def test_rejects_bad_finds(self):
        for bad in ({"resource": " "}, {"scu": "lots"}, {"scu": -1},
                    {"scu": "nan"}, {"scu": 1e9}, {"scu": [1]},
                    {"system": "", "zone": ""}):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.find(**bad)

    def test_older_kinds_still_work(self):
        self.assertNotIn("kind", self.store.add({"name": "Parked"}))
        flag = self.store.add({"kind": "danger", "name": "Pirates",
                               "dangerType": "pirates"})
        self.assertIn("expiresAt", flag)

    def test_same_clock_and_uuid_cannot_collide_even_after_reload(self):
        with mock.patch.object(server.time, "time", return_value=1700000000), \
                mock.patch.object(server.uuid, "uuid4") as uid:
            uid.return_value.hex = "repeated"
            first = self.find(resource="Gold")
            second = self.find(resource="Iron")
            self.store = server.MarkerStore()
            third = self.find(resource="Copper")
        self.assertEqual(len({first["id"], second["id"], third["id"]}), 3)
        self.store.delete(second["id"])
        self.assertEqual([m["resource"] for m in server.MarkerStore().list()],
                         ["Gold", "Copper"])

    def test_legacy_ids_still_delete_but_duplicates_are_not_guessed(self):
        old = [{"id": "m123", "name": "First"},
               {"id": "m123", "name": "Unrelated"},
               {"id": "m124", "name": "Unique", "extra": "preserved"}]
        with open(server.MARKERS_FILE, "w") as fh:
            json.dump(old, fh)
        self.store = server.MarkerStore()
        handler = server.Handler.__new__(server.Handler)
        handler._send = mock.Mock()
        with mock.patch.object(server, "MARKERS", self.store):
            handler._markers({"action": "delete", "id": "m123"})
        self.assertEqual(handler._send.call_args.args[0], 409)
        self.assertEqual(self.store.snapshot(), old)
        self.assertEqual(server.MarkerStore().snapshot(), old)
        self.assertTrue(self.store.delete("m124"))
        self.assertEqual(server.MarkerStore().snapshot(), old[:2])

    def test_failed_create_flush_or_replace_does_not_publish_success(self):
        self.find(resource="Existing")
        before = self.store.snapshot()
        rev = self.store.rev
        handler = server.Handler.__new__(server.Handler)
        handler._send = mock.Mock()
        for target in ("tempfile.NamedTemporaryFile", "os.fsync", "os.replace"):
            with self.subTest(target=target), \
                    mock.patch("server." + target, side_effect=OSError("synthetic failure")), \
                    mock.patch.object(server, "MARKERS", self.store):
                handler._markers({"kind": "mining", "resource": "New",
                                  "system": "Stanton"})
                status, body = handler._send.call_args.args
                self.assertEqual(status, 503)
                self.assertFalse(body["ok"])
                self.assertEqual(self.store.rev, rev)
                self.assertEqual(self.store.snapshot(), before)
                self.assertEqual(server.MarkerStore().snapshot(), before)
        self.find(resource="Retry")
        self.assertEqual(self.store.rev, rev + 1)

    def test_failed_delete_keeps_disk_memory_and_revision(self):
        item = self.find()
        before, rev = self.store.snapshot(), self.store.rev
        handler = server.Handler.__new__(server.Handler)
        handler._send = mock.Mock()
        with mock.patch.object(server.os, "replace", side_effect=OSError), \
                mock.patch.object(server, "MARKERS", self.store):
            handler._markers({"action": "delete", "id": item["id"]})
        self.assertEqual(handler._send.call_args.args[0], 503)
        self.assertEqual(self.store.snapshot(), before)
        self.assertEqual(server.MarkerStore().snapshot(), before)
        self.assertEqual(self.store.rev, rev)
        self.assertTrue(self.store.delete(item["id"]))

    def test_failed_expiry_read_reports_failure_without_losing_records(self):
        self.store._persist([{"id": "old", "expiresAt": 1, "name": "Old"}])
        before, rev = self.store.snapshot(), self.store.rev
        handler = server.Handler.__new__(server.Handler)
        handler.path = "/api/markers"
        handler._send = mock.Mock()
        with mock.patch.object(server.os, "replace", side_effect=OSError), \
                mock.patch.object(server, "MARKERS", self.store):
            handler.do_GET()
        self.assertEqual(handler._send.call_args.args[0], 503)
        self.assertEqual(self.store.snapshot(), before)
        self.assertEqual(server.MarkerStore().snapshot(), before)
        self.assertEqual(self.store.rev, rev)
        self.assertEqual(self.store.list(), [])

    def assert_unreadable_store_is_blocked(self, store):
        handler = server.Handler.__new__(server.Handler)
        handler._send = mock.Mock()
        handler.path = "/api/markers"
        with mock.patch.object(server, "MARKERS", store), \
                mock.patch.object(server.os, "replace") as replace:
            handler.do_GET()
            self.assertEqual(handler._send.call_args.args[0], 503)
            for request in ({"name": "New"},
                            {"action": "delete", "id": "old"}):
                handler._markers(request)
                status, body = handler._send.call_args.args
                self.assertEqual(status, 503)
                self.assertFalse(body["ok"])
                self.assertIn("no changes saved", body["error"])
            with self.assertRaises(server.MarkerPersistenceError):
                store.snapshot()
            replace.assert_not_called()
        self.assertEqual(store.rev, 0)

    def test_missing_marker_file_starts_empty_and_can_be_created(self):
        self.assertFalse(os.path.exists(server.MARKERS_FILE))
        self.assertEqual(self.store.list(), [])
        item = self.find()
        self.assertEqual(server.MarkerStore().list(), [item])

    def test_malformed_existing_marker_files_are_never_overwritten(self):
        for raw in (b'{broken', b'{"not":"a list"}', b'null',
                    b'[{}, 7]', b'[{"expiresAt":"bad"}]', b'\xff'):
            with self.subTest(raw=raw):
                with open(server.MARKERS_FILE, "wb") as fh:
                    fh.write(raw)
                store = server.MarkerStore()
                self.assert_unreadable_store_is_blocked(store)
                with open(server.MARKERS_FILE, "rb") as fh:
                    self.assertEqual(fh.read(), raw)

    def test_unreadable_existing_marker_file_is_never_overwritten(self):
        raw = b'[{"id":"old","name":"Synthetic existing marker"}]'
        with open(server.MARKERS_FILE, "wb") as fh:
            fh.write(raw)
        # Portable even when the tests run as root: simulate the read error,
        # then allow writes so this catches an unsafe fallback-to-empty.
        with mock.patch("builtins.open", side_effect=PermissionError):
            store = server.MarkerStore()
        self.assert_unreadable_store_is_blocked(store)
        with open(server.MARKERS_FILE, "rb") as fh:
            self.assertEqual(fh.read(), raw)


class MockOnlyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=_TMP)
        self.addCleanup(temp.cleanup)
        self.path = os.path.join(temp.name, "synthetic-settings.json")
        self.saved = b'{"host":"synthetic.invalid","port":2942,"desired":true}'
        with open(self.path, "wb") as fh:
            fh.write(self.saved)
        patch = mock.patch.object(server, "STATE_FILE", self.path)
        patch.start()
        self.addCleanup(patch.stop)
        self.settings = server.ConnectionSettings()
        self.client = server.LiveClient(self.settings)
        self.handler = server.Handler.__new__(server.Handler)
        self.handler._send = mock.Mock()

    def test_saved_autoconnect_and_direct_loop_never_start_transport(self):
        with mock.patch.object(server, "MOCK_ONLY", True), \
                mock.patch.object(server.threading, "Thread") as thread, \
                mock.patch.object(server.socket, "create_connection") as tcp:
            if self.settings.snapshot()["desired"]:
                self.client.start()
            self.client._run()
            thread.assert_not_called()
            tcp.assert_not_called()
        self.assertTrue(self.settings.desired)
        with open(self.path, "rb") as fh:
            self.assertEqual(fh.read(), self.saved)

    def test_manual_connection_requests_do_not_change_settings(self):
        before = self.settings.snapshot()
        with mock.patch.object(server, "MOCK_ONLY", True), \
                mock.patch.object(server, "SETTINGS", self.settings), \
                mock.patch.object(self.settings, "update") as update, \
                mock.patch.object(server, "LIVE", self.client), \
                mock.patch.object(self.client, "start") as start:
            for data in ({"connect": True, "host": "different.invalid"},
                         {"connect": False}, {"passphrase": "synthetic"}):
                self.handler._connection(data)
                self.assertEqual(self.handler._send.call_args.args[0], 409)
            update.assert_not_called()
            start.assert_not_called()
        self.assertEqual(self.settings.snapshot(), before)
        with open(self.path, "rb") as fh:
            self.assertEqual(fh.read(), self.saved)

    def test_guard_blocks_live_actions_and_keeps_mock_actions(self):
        self.client._stub = mock.Mock()
        self.client.state = "live"
        self.client.latest = {"live": True}
        with mock.patch.object(server, "MOCK_ONLY", True), \
                mock.patch.object(server, "LIVE", self.client), \
                mock.patch.object(server, "STATE", server.MockState()):
            self.assertFalse(self.client.trigger("anything")[0])
            self.client._stub.TriggerGameAction.assert_not_called()
            self.assertIsNone(self.client.payload())
            self.assertEqual(self.client.status()["state"], "mock")
            self.handler._trigger({"id": "mine.mode"})
            status, body = self.handler._send.call_args.args
            self.assertEqual(status, 200)
            self.assertTrue(body["mock"])
            self.assertTrue(body["ok"])

    def test_disabled_guard_keeps_normal_start_and_manual_connect(self):
        with mock.patch.object(server, "MOCK_ONLY", False), \
                mock.patch.object(server, "GRPC_AVAILABLE", True), \
                mock.patch.object(server.threading, "Thread") as thread:
            self.client.start()
            thread.return_value.start.assert_called_once()
        with mock.patch.object(server, "MOCK_ONLY", False), \
                mock.patch.object(server, "SETTINGS", self.settings), \
                mock.patch.object(self.settings, "update", return_value=False) as update, \
                mock.patch.object(server, "LIVE", self.client), \
                mock.patch.object(self.client, "start") as start:
            self.handler._connection({"connect": True})
            self.assertTrue(update.call_args.kwargs["desired"])
            start.assert_called_once()
            self.assertEqual(self.handler._send.call_args.args[0], 200)


class PackagingTests(unittest.TestCase):
    def test_image_gets_every_served_file(self):
        """A page added to STATIC_FILES but not to the Dockerfile works
        locally and 404s in the container."""
        root = os.path.dirname(HERE)
        with open(os.path.join(root, "Dockerfile"), encoding="utf-8") as fh:
            copies = [ln.split()[1:] for ln in fh if ln.startswith("COPY ")]
        for src, _dst in copies:
            self.assertTrue(os.path.exists(os.path.join(root, src)), src)
        targets = [dst for _src, dst in copies]
        for name, _ctype in server.STATIC_FILES.values():
            self.assertIn("/app/" + name.replace(os.sep, "/"), targets)


class QuantumTargetTests(unittest.TestCase):
    """A target picked in the game's map, before the feed names it."""

    PICK = ("<2026-12-31T21:09:07.000Z> [Notice] <Player Selected Quantum "
            "Target - Local> [ItemNavigation][CL][1] | NOT AUTH | "
            "ARGO_MOLE_1[1]|CSCItemNavigation::OnPlayerSelectedQuantumTarget|"
            "Player has selected point %s as their destination, routing "
            "locally [Team_CGP4][QuantumTravel]")
    ARRIVE = ("<2026-12-31T21:12:40.000Z> [Notice] <Quantum Drive Arrived - "
              "Arrived at Final Destination> [ItemNavigation][CL][1] | NOT "
              "AUTH | ARGO_MOLE_1[1]|CSCItemNavigation::OnQuantumDriveArrived|"
              "Quantum Drive has arrived at final destination "
              "[Team_CGP4][QuantumTravel]")
    CANCEL = ("<2026-12-31T21:09:03.683Z> [Notice] "
              "<CMapDisplayStarMap::CancelQuantumRoute> We are requesting a "
              "cancellation of the quantum route [Team_CGP5][UI]")

    def setUp(self):
        server.QTARGET.cancel()

    def test_the_name_is_learned_on_arrival_and_used_next_time(self):
        q = server.QTARGET
        server.ingest_lines([self.PICK % "501"])
        q.on_feed(None)
        self.assertEqual(q.view(), {"point_id": "501", "name": None})
        q.on_feed("Halfway Stop")       # a route with two stops
        q.on_feed(None)
        self.assertIsNone(q.view())
        q.on_feed("Synthetic Port")
        q.on_feed(None)
        server.ingest_lines([self.ARRIVE])
        server.ingest_lines([self.PICK % "501"])
        self.assertEqual(q.view(),
                         {"point_id": "501", "name": "Synthetic Port"})

    def test_a_jump_stopped_in_flight_is_not_an_arrival(self):
        q = server.QTARGET
        abort = ("<2026-12-31T21:12:39.900Z> [Notice] <QT Replica Abort In "
                 "Flight> [QuantumDrive][AbortNotice] From state: "
                 "Flight_In_Progress [Team_CGP4][QuantumTravel]")
        server.ingest_lines([self.PICK % "504"])
        q.on_feed("Halfway Stop")
        server.ingest_lines([abort, self.ARRIVE])
        self.assertEqual(server.EVENTS.since(0)[-1]["type"],
                         "quantum_stopped")
        self.assertNotIn("504", server.QTNAMES.all())
        self.assertIsNone(q.view())
        # an old stop does not turn a later, real arrival into one
        server.ingest_lines([abort.replace("21:12:39", "21:02:39"),
                             self.ARRIVE])
        self.assertEqual(server.EVENTS.since(0)[-1]["type"],
                         "quantum_arrived")

    def test_cancelling_or_stopping_clears_it_and_teaches_nothing(self):
        q = server.QTARGET
        server.ingest_lines([self.PICK % "502", self.CANCEL])
        self.assertIsNone(q.view())
        server.ingest_lines([self.PICK % "502"])
        q.on_feed("Synthetic Port")
        q.on_feed(None)
        self.assertIsNone(q.view())
        server.ingest_lines([self.PICK % "503", self.ARRIVE])
        self.assertNotIn("502", server.QTNAMES.all())
        self.assertNotIn("503", server.QTNAMES.all())


class GameLogTailerTests(unittest.TestCase):
    """Rotation and recovery on synthetic local files. This does not
    exercise a real SMB share or a Docker Desktop mount."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=_TMP)
        self.path = os.path.join(self.dir, "Game.log")
        self.got = []
        patcher = mock.patch.object(server, "ingest_lines", self.got.extend)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write("<t1> old session\n")
        self.tailer = server.GameLogTailer(self.path)
        self.assertEqual(self.poll(), [])   # existing lines are not replayed

    def write(self, text, mode="a", path=None):
        with open(path or self.path, mode, newline="") as fh:
            fh.write(text)

    def poll(self):
        del self.got[:]
        self.tailer.poll()
        return list(self.got)

    def test_append_partial_lines_and_split_utf8(self):
        self.write("one\r\ntw")
        self.assertEqual(self.poll(), ["one"])
        with open(self.path, "ab") as fh:
            fh.write(b"o \xc3")
        self.assertEqual(self.poll(), [])
        with open(self.path, "ab") as fh:
            fh.write(b"\xa9\n")
        self.assertEqual(self.poll(), ["two \u00e9"])
        self.assertEqual(self.poll(), [])

    def test_outage_resumes_without_loss_or_repeat(self):
        away = self.path + ".away"
        self.write("before\n")
        self.assertEqual(self.poll(), ["before"])
        os.rename(self.path, away)
        self.assertEqual(self.tailer.poll(), 10)
        self.assertEqual(self.tailer.status, "not_found")
        self.write("during\n", path=away)
        os.rename(away, self.path)
        self.assertEqual(self.poll(), ["during"])
        self.assertEqual(self.tailer.status, "ok")

    def test_replacement_after_a_gap_reads_from_the_top(self):
        os.remove(self.path)
        self.poll()
        self.write("<t2> new and longer session\nmore\n")
        self.assertEqual(self.poll(), ["<t2> new and longer session", "more"])

    def test_truncation_reads_from_the_top(self):
        self.write("<t2>\n", "w")
        self.assertEqual(self.poll(), ["<t2>"])

    def test_same_size_replacement_is_noticed(self):
        size = os.path.getsize(self.path)
        self.write("<t2> new session\n", "r+")
        self.assertEqual(os.path.getsize(self.path), size)
        st = os.stat(self.path)
        os.utime(self.path, ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 9))
        self.assertEqual(self.poll(), ["<t2> new session"])

    def test_new_inode_for_the_same_log_is_not_a_replacement(self):
        copy = self.path + ".copy"
        shutil.copyfile(self.path, copy)
        self.write("next\n", path=copy)
        os.replace(copy, self.path)
        self.assertEqual(self.poll(), ["next"])

    def test_a_frozen_file_size_does_not_hide_new_lines(self):
        # As seen over SMB through Docker while the game has its log open.
        frozen = os.stat(self.path)
        self.write("new\n")
        with mock.patch.object(server.os, "stat", return_value=frozen), \
                mock.patch.object(server.os, "fstat", return_value=frozen):
            self.assertEqual(self.poll(), ["new"])

    def test_direct_reads_past_a_stale_size(self):
        # Docker's rule, seen live: a direct read that starts at or past
        # the size it has cached returns nothing. That once looked like a
        # new log and replayed every event.
        self.write("x" * 9000 + "\n")
        self.poll()
        stale = os.stat(self.path)
        real = self.tailer._pread

        def pread(fd, pos, count):
            return b"" if pos >= stale.st_size else real(fd, pos, count)
        with mock.patch.object(server.os, "fstat", return_value=stale), \
                mock.patch.object(self.tailer, "_pread", pread):
            for i in range(300):
                line = "%d %s" % (i, "y" * 99)
                self.write(line + "\n")
                self.assertEqual(self.poll(), [line])
            self.assertEqual(self.poll(), [])
            self.assertEqual(self.tailer.poll(), 1)
            self.write("z" * 3000000 + "\n")
            for _ in range(5):      # the backlog arrives in chunks
                self.tailer.poll()
            self.assertGreater(self.tailer.poll(), 2.9)

    def test_a_shorter_or_empty_view_of_the_same_log_never_replays(self):
        first = "<t1> old session " + "z" * 600 + "\n"
        self.write(first, "w")
        self.poll()
        self.write("a\nb\n")
        self.assertEqual(self.poll(), ["a", "b"])
        for view in (first, ""):
            self.write(view, "w")
            self.assertEqual(self.poll(), [])
        self.write(first + "a\nb\nc\n", "w")
        self.assertEqual(self.poll(), ["c"])

    def test_long_logs_cross_block_and_chunk_edges(self):
        lines = ["%07d %s" % (i, "x" * (i % 90)) for i in range(40000)]
        text = "\n".join(lines) + "\n"
        self.assertGreater(len(text), self.tailer.CHUNK + 500000)
        cut = self.tailer.CHUNK + 77
        self.write(text[:cut])
        got = self.poll()
        self.write(text[cut:])
        self.assertEqual(got + self.poll(), lines)

    def test_works_without_direct_or_vectored_reads(self):
        with mock.patch.object(server.os, "O_DIRECT", 0, create=True), \
                mock.patch.object(server.os, "preadv", None, create=True):
            del server.os.preadv
            self.write("plain\n")
            self.assertEqual(self.poll(), ["plain"])
            server.os.preadv = None     # for the patch to undo

    def test_failed_read_reports_and_retries(self):
        self.write("kept\n")
        with mock.patch.object(server.os, "open",
                               side_effect=OSError("share gone")):
            self.assertEqual(self.poll(), [])
        self.assertEqual(self.tailer.status, "not_found")
        self.assertEqual(self.poll(), ["kept"])


if __name__ == "__main__":
    unittest.main()
