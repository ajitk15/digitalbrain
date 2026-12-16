"""Is the service up, as somebody outside it sees it? (tracker D6)

    python revalidation/tools/availability.py watch https://brain.example.com --log up.jsonl
    python revalidation/tools/availability.py report up.jsonl --days 30 --target 99.9

`watch` asks `/health/ready` - which reads the database - every `--every` seconds
from wherever it runs, and appends one line an answer: when, whether, how long.
Run it from outside the deployment's own network and host, under whatever
restarts processes there. It sends no credential and keeps nothing of the reply.

`report` turns the log into a percentage. Each answer speaks for the time until
the next one, at most twice the interval: **time nobody was watching is unknown,
never up**. So two figures are given - of the time watched, and of the whole
window with the unknown counted as down - and the target is met only by the
second, over a window at least as long as agreed. Agreed maintenance is taken
out of the window with `--maintenance windows.json`: [["from", "to"], ...].

Standard library only, so it runs on a machine with nothing of the platform.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

PATH = "/health/ready"
TIMEOUT = 10


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A sign-in or error page somewhere else is not this service answering."""

    def redirect_request(self, *args, **kwargs):
        return None


def probe(base, opener=None):
    opener = opener or urllib.request.build_opener(NoRedirect)
    began = time.perf_counter()
    try:
        with opener.open(base.rstrip("/") + PATH, timeout=TIMEOUT) as answer:
            up = answer.status == 200 and json.loads(answer.read(4096)).get("status") == "ready"
    except (OSError, ValueError, AttributeError):  # URLError and timeouts are OSErrors.
        up = False
    return {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "up": up,
        "ms": round((time.perf_counter() - began) * 1000),
    }


def watch(base, log, every, count=None):
    if not base.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        raise SystemExit("Watch an https address (http only on this machine).")
    number = 0
    while count is None or number < count:
        row = {**probe(base), "every": every}
        with open(log, "a", encoding="utf-8") as kept:
            kept.write(json.dumps(row) + "\n")
        number += 1
        if count is None or number < count:
            time.sleep(every)


def moment(text):
    found = datetime.fromisoformat(text)
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def outside(start, end, windows):
    """The parts of start..end not inside any of `windows`."""
    parts = [(start, end)]
    for since, until in windows:
        parts = [
            piece
            for a, b in parts
            for piece in ((a, min(b, since)), (max(a, until), b))
            if piece[0] < piece[1]
        ]
    return sum((b - a for a, b in parts), timedelta())


def report(rows, days, target, maintenance=(), now=None):
    rows = sorted(rows, key=lambda row: row["at"])
    if not rows:
        return {"met": False, "why": "nothing was watched"}
    now = now or moment(rows[-1]["at"])
    start = now - timedelta(days=days)
    windows = [(moment(a), moment(b)) for a, b in maintenance]
    up = down = timedelta()
    outages, open_since = [], None
    inside = [row for row in rows if moment(row["at"]) <= now]
    for row, after in zip(inside, [*inside[1:], None], strict=True):
        at = moment(row["at"])
        most = at + timedelta(seconds=2 * row["every"])
        until = min(most, moment(after["at"]) if after else most, now)
        counted = outside(max(at, start), until, windows) if until > start else timedelta()
        if row["up"]:
            up += counted
            if open_since:
                outages.append((open_since, at))
                open_since = None
        else:
            down += counted
            if counted and not open_since:
                open_since = at
    if open_since:
        outages.append((open_since, now))
    whole = outside(start, now, windows)
    watched = up + down
    percent = lambda part, of: round(100 * part / of, 4) if of else None  # noqa: E731
    covered = percent(watched, whole)
    worst = percent(up, whole)
    long_enough = moment(inside[0]["at"]) <= start + timedelta(seconds=2 * inside[0]["every"])
    return {
        "window": {"days": days, "from": start.isoformat(), "to": now.isoformat()},
        "target": target,
        # Left out of every figure below, so it is said: an approver judges it.
        "maintenance_minutes": round(((now - start) - whole).total_seconds() / 60, 1),
        "answers": len(inside),
        "watched_percent": covered,
        "up_of_time_watched": percent(up, watched),
        "up_with_unknown_as_down": worst,
        "down_minutes": round(down.total_seconds() / 60, 1),
        "allowed_down_minutes": round(whole.total_seconds() / 60 * (100 - target) / 100, 1),
        "outages": len(outages),
        "longest_outage_minutes": round(
            max(((b - a).total_seconds() for a, b in outages), default=0) / 60, 1
        ),
        "met": bool(long_enough and worst is not None and worst >= target),
        "why": (
            "" if long_enough and worst is not None and worst >= target
            else f"watched for less than {days} days" if not long_enough
            else "up for less than the target, counting time nobody watched as down"
        ),
    }


def read(log):
    rows = []
    for line in Path(log).read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            moment(row["at"]), bool(row["up"]), float(row["every"])
        except (ValueError, KeyError, TypeError):
            continue  # A line cut short by a stopped machine: time nobody watched.
        rows.append(row)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="Watch a deployment from outside, and report.")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("watch")
    one.add_argument("base")
    one.add_argument("--log", required=True)
    one.add_argument("--every", type=int, default=30)
    one.add_argument("--count", type=int)
    two = commands.add_parser("report")
    two.add_argument("log")
    two.add_argument("--days", type=int, default=30)
    two.add_argument("--target", type=float, default=99.9)
    two.add_argument("--maintenance", metavar="FILE")
    two.add_argument("--json", metavar="FILE")
    given = parser.parse_args(argv)
    if given.command == "watch":
        watch(given.base, given.log, max(1, given.every), given.count)
        return 0
    windows = json.loads(Path(given.maintenance).read_text("utf-8")) if given.maintenance else ()
    found = report(read(given.log), given.days, given.target, windows)
    text = json.dumps(found, indent=1)
    if given.json:
        Path(given.json).write_text(text, encoding="utf-8")
    print(text)
    return 0 if found["met"] else 1


if __name__ == "__main__":
    sys.exit(main())
