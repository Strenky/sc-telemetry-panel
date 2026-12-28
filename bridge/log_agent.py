#!/usr/bin/env python3
"""Star Citizen Game.log agent for the gaming PC.

Tails Game.log once a second and posts new lines to the bridge
(POST /api/events) with the shared X-Bridge-Token header. The
bridge parses the lines into events for the panel; this script
only moves text. Standard library only, no GPU, one short sleep
per cycle: it stays far under 1% CPU.

Run it on the gaming PC (see the README for the exact command):

    python log_agent.py --bridge http://192.168.1.114:8420 --token <token>

The token can also come from the BRIDGE_EVENTS_TOKEN environment
variable; it is never printed. If the bridge is unreachable, at
most the last 200 lines are kept and retried; older lines are
dropped rather than flooding the bridge later.
"""

import argparse
import json
import os
import sys
import time
import urllib.request

DEFAULT_LOG = (r"C:\Program Files\Roberts Space Industries"
               r"\StarCitizen\LIVE\Game.log")
MAX_BUFFER = 200


def lower_priority():
    """Keep the game first: drop this process below normal
    priority where the OS allows it. Best effort only."""
    try:
        if sys.platform.startswith("win"):
            import ctypes
            below_normal = 0x00004000
            kernel32 = ctypes.windll.kernel32
            kernel32.SetPriorityClass(
                kernel32.GetCurrentProcess(), below_normal)
        else:
            os.nice(10)
    except Exception:
        pass


# A direct connection, always: the bridge is on the LAN, and a
# system or environment proxy would only get in the way.
_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}))


def post_lines(bridge, token, lines):
    body = json.dumps({"lines": lines}).encode("utf-8")
    req = urllib.request.Request(
        bridge.rstrip("/") + "/api/events", data=body,
        headers={"Content-Type": "application/json",
                 "X-Bridge-Token": token},
        method="POST")
    with _OPENER.open(req, timeout=5) as resp:
        return resp.status == 200


def main():
    parser = argparse.ArgumentParser(
        description="Tail Game.log and post new lines to the "
                    "SC telemetry bridge.")
    parser.add_argument(
        "--log", default=os.environ.get("GAMELOG_PATH",
                                        DEFAULT_LOG),
        help="path to Game.log (default: %(default)s)")
    parser.add_argument(
        "--bridge",
        default=os.environ.get("BRIDGE_URL",
                               "http://localhost:8420"),
        help="bridge base URL (default: %(default)s)")
    parser.add_argument(
        "--token",
        default=os.environ.get("BRIDGE_EVENTS_TOKEN", ""),
        help="shared events token (or BRIDGE_EVENTS_TOKEN)")
    args = parser.parse_args()
    if not args.token:
        print("No token: pass --token or set BRIDGE_EVENTS_TOKEN.")
        return 2

    lower_priority()
    print("Tailing %s" % args.log)
    print("Posting new lines to %s/api/events" % args.bridge)
    print("Ctrl+C to stop.")
    # One visible bridge check up front, so a bad address, a
    # firewall or a wrong token shows itself immediately instead
    # of failing silently in the loop below.
    try:
        if post_lines(args.bridge, args.token, []):
            print("Bridge check: OK.")
    except Exception as exc:
        print("Bridge check FAILED: %s" % (exc,))
        print("Will keep retrying once a second.")

    fh = None
    offset = 0
    ino = None
    buf = ""
    pending = []
    announced_missing = False
    last_error = ""
    while True:
        try:
            try:
                pst = os.stat(args.log)
            except OSError:
                if fh is not None:
                    try:
                        fh.close()
                    except OSError:
                        pass
                    fh = None
                if not announced_missing:
                    print("Game.log not found yet; waiting.")
                    announced_missing = True
                time.sleep(2)
                continue
            announced_missing = False
            if fh is None:
                fh = open(args.log, "rb")
                ino = pst.st_ino
                fh.seek(0, os.SEEK_END)  # only new lines
                offset = fh.tell()
            elif pst.st_ino != ino or pst.st_size < offset:
                # The game restarted and wrote a fresh log:
                # read the new file from the top.
                fh.close()
                fh = open(args.log, "rb")
                ino = pst.st_ino
                offset = 0
                buf = ""
            if pst.st_size > offset:
                fh.seek(offset)
                data = fh.read()
                offset = fh.tell()
                if data:
                    buf += data.decode("utf-8", "replace")
                    parts = buf.split("\n")
                    buf = parts.pop()
                    pending.extend(p.rstrip("\r") for p in parts)
                    if len(pending) > MAX_BUFFER:
                        pending = pending[-MAX_BUFFER:]
            if pending:
                try:
                    if post_lines(args.bridge, args.token,
                                  pending):
                        pending = []
                        if last_error:
                            print("Bridge connection restored.")
                            last_error = ""
                except Exception as exc:
                    # Bridge unreachable: keep the buffer (capped
                    # above) and retry next cycle. Say so once per
                    # distinct error, never once a second.
                    msg = "post failed: %s" % (exc,)
                    if msg != last_error:
                        print("Bridge unreachable (%s); "
                              "buffering lines." % (exc,))
                        last_error = msg
        except KeyboardInterrupt:
            print("Stopped.")
            return 0
        except Exception as exc:
            # Never die on a surprise (a sharing violation while
            # the game holds the log, a stat race, ...): report
            # it once and keep tailing.
            msg = "loop: %r" % (exc,)
            if msg != last_error:
                print("Error: %r — retrying." % (exc,))
                last_error = msg
            try:
                if fh is not None:
                    fh.close()
            except Exception:
                pass
            fh = None
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
