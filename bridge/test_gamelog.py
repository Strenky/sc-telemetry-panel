"""Tests for bridge/gamelog.py, run over the real sample log.

Run from the repo root:  python3 -m unittest bridge/test_gamelog.py

The sample session (bridge/samples/Game.sample.log) flew in Nyx and
ran no contracts, so the contract event types are expected to be
absent from it; every type the parser DOES find in the sample is
checked to appear at least once, and the three types known to be
in the sample (location, quantum_target, quantum_arrived) are
asserted outright.
"""

import os
import sys
import unittest
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gamelog  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "samples", "Game.sample.log")

# Real lines, copied verbatim from the sample.
LINE_QT_TARGET = (
    '<2026-12-28T20:31:27.802Z> [Notice] <Player Selected Quantum '
    'Target - Local> [ItemNavigation][CL][35428] | NOT AUTH | '
    'ANVL_Liberator_1025042732678[1025042732678]|'
    'CSCItemNavigation::OnPlayerSelectedQuantumTarget|Player has '
    'selected point 991536298696 as their destination, routing '
    'locally [Team_CGP4][QuantumTravel]')
LINE_QT_ARRIVED = (
    '<2026-12-28T20:34:00.546Z> [Notice] <Quantum Drive Arrived - '
    'Arrived at Final Destination> [ItemNavigation][CL][35428] | '
    'NOT AUTH | ANVL_Liberator_1025042732678[1025042732678]|'
    'CSCItemNavigation::OnQuantumDriveArrived|Quantum Drive has '
    'arrived at final destination [Team_CGP4][QuantumTravel]')
LINE_LOCATION = (
    '<2026-12-28T19:54:34.307Z> [Notice] <SHUDEvent_OnNotification> '
    'Added notification "Entered Ungoverned Jurisdiction: " [1] to '
    'queue. New queue size: 2, MissionId: '
    '[00000000-0000-0000-0000-000000000000], ObjectiveId: [] '
    '[Team_CoreGameplayFeatures][Missions][Comms]')
LINE_NOISE = (
    '<2026-12-28T19:54:15.047Z> [Notice] <OM Nav Point Registering> '
    'OM 995515422418 parent 991536242194 type 2 '
    'hasQuantumTravelData 1 server 0 client 1 '
    '[Team_CGP4][QuantumTravel]')


class ParseLineTests(unittest.TestCase):
    def test_quantum_target(self):
        ev = gamelog.parse_line(LINE_QT_TARGET)
        self.assertIsNotNone(ev)
        self.assertEqual(ev["type"], "quantum_target")
        self.assertEqual(ev["point_id"], "991536298696")
        self.assertEqual(ev["time"], "2026-12-28T20:31:27.802Z")

    def test_quantum_arrived(self):
        ev = gamelog.parse_line(LINE_QT_ARRIVED)
        self.assertIsNotNone(ev)
        self.assertEqual(ev["type"], "quantum_arrived")
        self.assertEqual(ev["ship"], "ANVL_Liberator")

    def test_location(self):
        ev = gamelog.parse_line(LINE_LOCATION)
        self.assertIsNotNone(ev)
        self.assertEqual(ev["type"], "location")
        self.assertEqual(ev["place"], "Ungoverned Jurisdiction")

    def test_unknown_line_ignored(self):
        self.assertIsNone(gamelog.parse_line(LINE_NOISE))
        self.assertIsNone(gamelog.parse_line(""))
        self.assertIsNone(gamelog.parse_line("not a log line"))


class SampleTests(unittest.TestCase):
    def test_sample_events(self):
        with open(SAMPLE, "r", encoding="utf-8",
                  errors="replace") as fh:
            events = gamelog.parse_lines(fh)
        self.assertTrue(events, "no events parsed from the sample")
        found = {}
        for ev in events:
            self.assertIn(ev["type"], gamelog.EVENT_TYPES)
            self.assertIn("time", ev)
            self.assertIsNotNone(ev["time"])
            found[ev["type"]] = found.get(ev["type"], 0) + 1
        # Every type the parser finds in the sample appears at
        # least once (that is this loop); the types known to be in
        # this session's log must be among them.
        for expected in ("location", "quantum_target",
                         "quantum_arrived"):
            self.assertIn(expected, found,
                          "expected %s events in the sample" % expected)
        print("sample events by type: %s" % (found,))


class OrbitalMarkerTests(unittest.TestCase):
    def test_verbatim_line(self):
        line = ("<2026-12-28T19:54:15.047Z> [Notice] "
                "<OM Nav Point Registering> OM 995515422418 "
                "parent 991536242194 type 2 hasQuantumTravelData 1 "
                "server 0 client 1 [Team_CGP4][QuantumTravel]")
        om = gamelog.parse_om_line(line)
        self.assertEqual(om["om_id"], "995515422418")
        self.assertEqual(om["parent_id"], "991536242194")
        # an OM line is not an event
        self.assertIsNone(gamelog.parse_line(line))

    def test_sample_parents_have_six_each(self):
        parents = defaultdict(set)
        with open(SAMPLE) as fh:
            for line in fh:
                om = gamelog.parse_om_line(line)
                if om:
                    parents[om["parent_id"]].add(om["om_id"])
        self.assertTrue(parents)
        for parent, oms in parents.items():
            self.assertEqual(len(oms), 6,
                             "parent %s has %d OMs" %
                             (parent, len(oms)))


if __name__ == "__main__":
    unittest.main()
