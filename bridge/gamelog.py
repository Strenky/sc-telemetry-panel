"""Game.log event parser for the SC telemetry bridge.

Star Citizen's Game.log carries events the telemetry stream does
not: quantum targets and arrivals, contract state changes, and
location changes (jurisdiction / armistice announcements). Line
formats change between patches, so every pattern here is anchored
on a line that really appears in bridge/samples/Game.sample.log
(a live Alpha 5.0 session, 2026-12-28).

That sample session flew in Nyx and ran no contracts, so the
contract patterns ride the sample's own notification line format
(<SHUDEvent_OnNotification> Added notification "...") with the
game's standard contract notification texts; they will be verified
against the first real contract log that shows up.

An event is a dict: {"type", "time", ...} plus only the fields its
pattern extracts. Unknown lines parse to None.
"""

import re
from datetime import datetime

_TIME_RX = re.compile(
    r"^<(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)>")

_NOTIFICATION = (r'<SHUDEvent_OnNotification> Added notification '
                 r'"([^"]*)" \[\d+\] to queue\.')


def line_time(line):
    m = _TIME_RX.match(line)
    return m.group(1) if m else None


# --- per-type builders: (match, line) -> fields dict or None -------

def _quantum_target(m, line):
    return {"point_id": m.group(1)}


def _quantum_arrived(m, line):
    fields = {}
    v = re.search(r"\|\s*([A-Za-z0-9_]+?)_\d+\[", line)
    if v:
        fields["ship"] = v.group(1)
    return fields


def _notification_text(m):
    return m.group(1).strip()


def _title_after(text, prefix_rx):
    m = re.match(prefix_rx, text)
    if not m:
        return None
    return m.group(1).strip().rstrip(":").strip()


def _contract_accepted(m, line):
    title = _title_after(_notification_text(m),
                         r"Contract Accepted\b:?\s*(.*)$")
    return {"title": title} if title is not None else None


def _contract_objective(m, line):
    text = _notification_text(m)
    objective = _title_after(
        text, r"(?:New Objective|Objective Updated|"
              r"Objective Completed)\b:?\s*(.*)$")
    if objective is None:
        return None
    return {"objective": objective if objective else text}


def _contract_completed(m, line):
    title = _title_after(_notification_text(m),
                         r"Contract (?:Complete|Completed)\b:?\s*(.*)$")
    return {"title": title} if title is not None else None


def _contract_failed(m, line):
    title = _title_after(_notification_text(m),
                         r"Contract Failed\b:?\s*(.*)$")
    return {"title": title} if title is not None else None


_LOCATION_PREFIXES = ("Entered ", "Entering ", "Leaving ")


def _location(m, line):
    text = _notification_text(m)
    for prefix in _LOCATION_PREFIXES:
        if text.startswith(prefix):
            subject = text[len(prefix):]
            subject = subject.split(" - ")[0].rstrip(":").strip()
            if not subject:
                return None
            return {"place": subject,
                    "label": text.rstrip(":").strip()}
    return None


# --- the pattern table: name, regex, builder -----------------------

PATTERNS = [
    ("quantum_target",
     re.compile(r"<Player Selected Quantum Target[^>]*>"
                r".*selected point (\d+) as their destination"),
     _quantum_target),
    ("quantum_arrived",
     re.compile(r"<Quantum Drive Arrived[^>]*>"),
     _quantum_arrived),
    ("contract_accepted",
     re.compile(_NOTIFICATION), _contract_accepted),
    ("contract_objective",
     re.compile(_NOTIFICATION), _contract_objective),
    ("contract_completed",
     re.compile(_NOTIFICATION), _contract_completed),
    ("contract_failed",
     re.compile(_NOTIFICATION), _contract_failed),
    ("location",
     re.compile(_NOTIFICATION), _location),
]

EVENT_TYPES = [name for name, _rx, _fn in PATTERNS]


def parse_line(line):
    """Parse one Game.log line into an event dict, or None."""
    if not line:
        return None
    when = line_time(line)
    for name, rx, build in PATTERNS:
        m = rx.search(line)
        if not m:
            continue
        fields = build(m, line)
        if fields is None:
            continue
        event = {"type": name, "time": when}
        event.update(fields)
        return event
    return None


def parse_lines(lines):
    """Parse an iterable of lines, keeping only the events."""
    events = []
    for line in lines:
        event = parse_line(line)
        if event:
            events.append(event)
    return events


def is_jump_abort(line):
    """A jump was stopped in flight. The game then logs "Arrived at
    Final Destination" as well, a fraction of a second later."""
    return "<QT Replica Abort In Flight>" in line


def seconds_between(earlier, later):
    """Seconds between two event times, or None."""
    try:
        a, b = [datetime.strptime(t.split(".")[0].rstrip("Z"),
                                  "%Y-%m-%dT%H:%M:%S")
                for t in (earlier, later)]
    except (AttributeError, ValueError):
        return None
    return (b - a).total_seconds()


def is_route_cancel(line):
    """The player cancelled the quantum route in the game's map."""
    return "<CMapDisplayStarMap::CancelQuantumRoute>" in line


# Orbital markers are not events (a body registers six of them at
# a time; they would flood the events card). The bridge counts
# them per parent body instead, so the map can draw the ticks.
_OM_RE = re.compile(
    r"<OM Nav Point Registering> OM (\d+) parent (\d+) type (\d+)")


def parse_om_line(line):
    """Return {"om_id", "parent_id"} for an orbital-marker
    registration line, else None. Ids are the game's raw entity
    ids; naming the parent is the caller's problem."""
    m = _OM_RE.search(line)
    if not m:
        return None
    return {"om_id": m.group(1), "parent_id": m.group(2)}
