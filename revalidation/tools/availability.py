"""Is the service up, as somebody outside it sees it? (tracker D6)

    python revalidation/tools/availability.py watch https://brain.example.com --log up.jsonl
    python revalidation/tools/availability.py report up.jsonl --days 30 --target 99.9

`watch` asks `/health/ready` - which reads the database - every `--every` seconds
from wherever it runs, and appends one line an answer: when, whether, how long.
Run it from outside the deployment's own network and host, under whatever
restarts processes there. It sends no credential and keeps nothing of the reply.

`report` turns the log into a percentage. Each answer speaks for the time until
the next one when that comes within its interval and half of it more (`follows`), and
for its own interval only when it does not: **time nobody was watching is unknown,
never up**, and so is an answer that was missed (Run 14: one missed used to be spoken
for by the answer before it, two intervals long). So two figures are given - of the
time watched, and of the whole window with the unknown counted as down - and the
target is met only by the
second, over a window at least as long as agreed. Agreed maintenance is taken
out of the window with `--maintenance windows.json`: [["from", "to"], ...].

**A line is an answer only as `watch` writes it** (`sample`): `at` a time, `up` a
JSON true or false - never the string "false", which is not empty and so read as
up - and `every` a whole number of seconds over 0. Anything else is not an answer,
so the time it would have spoken for is unknown, and the report counts such lines. One
that still says when it was written ends the answer before it there (Run 14: every
other line `"up": "false"` read 100% up, each spoken over by the answer before it).
Two answers at one moment are the worse of them. Times are read to the whole
second, so every duration is a whole number of seconds and **the target is
compared exactly** (`reaches`): 2,593 seconds down in thirty days is 99.89996%,
which is shown rounded as 99.9 and is under it. `revalidation/tools/gates.py`
recomputes the same from the seconds the report gives (`schema` "availability/3": a
report the collector wrote before Run 14 credited a missed answer, and is not read).

Standard library only, so it runs on a machine with nothing of the platform.
"""

import argparse
import bisect
import json
import math
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

PATH = "/health/ready"
TIMEOUT = 10
SCHEMA = "availability/3"
SECOND = timedelta(seconds=1)
DAY = 86400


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
    """A time to the whole second, UTC where it names no offset. ValueError if it is not one."""
    if not isinstance(text, str):
        raise ValueError(f"{text!r} is not a time")
    found = datetime.fromisoformat(text)
    return (found if found.tzinfo else found.replace(tzinfo=UTC)).replace(microsecond=0)


def seconds(held):
    """A whole number of seconds over 0 - a fraction of one is dropped - or None."""
    if isinstance(held, bool) or not isinstance(held, int | float):
        return None
    if not math.isfinite(held) or held < 1:
        return None
    return int(held)


def sample(row):
    """(when, up, every) for an answer as `watch` writes it, or None: never a guess."""
    if not isinstance(row, dict) or not isinstance(row.get("up"), bool):
        return None
    every = seconds(row.get("every"))
    try:
        at = moment(row.get("at"))
    except (ValueError, TypeError, OverflowError):
        return None
    return None if every is None else (at, row["up"], every)


def written_at(row):
    """When a line that is not an answer says it was written, or None."""
    if not isinstance(row, dict):
        return None
    try:
        return moment(row.get("at"))
    except (ValueError, TypeError, OverflowError):
        return None


def follows(every):
    """The longest gap after which the next answer still takes over from this one: its
    interval and half of it more - the probe's own time and whole-second rounding, since
    `watch` sleeps an interval after each answer. Past that an answer speaks for its own
    interval only, so an answer that was never written is unknown, never up (Run 14)."""
    return (every + max(1, every // 2)) * SECOND


def windows_of(maintenance):
    """Agreed maintenance as (from, to) pairs. ValueError for one that is not a window."""
    found = []
    for pair in maintenance:
        if not isinstance(pair, list | tuple) or len(pair) != 2:
            raise ValueError(f"maintenance {pair!r} is not [from, to]")
        since, until = moment(pair[0]), moment(pair[1])
        if not since < until:
            raise ValueError(f"maintenance {pair[0]} to {pair[1]} ends before it starts")
        found.append((since, until))
    return found


def outside(start, end, windows):
    """The parts of start..end not inside any of `windows`, overlapping or not."""
    parts = [(start, end)]
    for since, until in windows:
        parts = [
            piece
            for a, b in parts
            for piece in ((a, min(b, since)), (max(a, until), b))
            if piece[0] < piece[1]
        ]
    return sum((b - a for a, b in parts), timedelta())


def reaches(up, counted, target):
    """Whether `up` of `counted` seconds is at least `target` percent, exactly."""
    return counted > 0 and Fraction(up) * 100 >= Fraction(str(target)) * counted


def report(rows, days, target, maintenance=(), now=None):
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError("days is a whole number over 0")
    if isinstance(target, bool) or not isinstance(target, int | float) or not (
        math.isfinite(target) and 0 < target <= 100
    ):
        raise ValueError("target is a percentage over 0 and at most 100")
    rows = list(rows)
    found = [answer for row in rows if (answer := sample(row))]
    # By when, not by how it is written; of two answers at one moment the down one comes
    # last, so it is the one that speaks for the time after it.
    found.sort(key=lambda answer: (answer[0], not answer[1]))
    ignored = len(rows) - len(found)
    # Lines that are not answers but say when they were written: an answer stops speaking
    # at the first of them at or after it, so what could not be read is unknown - never
    # the answer before it, which used to speak over it (Run 14).
    unread = sorted(at for row in rows if sample(row) is None and (at := written_at(row)))
    if not found:
        return {"schema": SCHEMA, "met": False, "ignored_lines": ignored,
                "why": "nothing was watched"}
    now = moment(now.isoformat()) if now else found[-1][0]
    start = now - timedelta(days=days)
    windows = windows_of(maintenance)
    up = down = timedelta()
    outages, open_since = [], None
    inside = [answer for answer in found if answer[0] <= now]
    twice = sum(1 for one, two in zip(inside, inside[1:], strict=False) if one[0] == two[0])
    for (at, is_up, every), after in zip(inside, [*inside[1:], None], strict=True):
        spoken = after[0] if after and after[0] - at <= follows(every) else at + every * SECOND
        cut = bisect.bisect_left(unread, at)
        until = min(spoken, unread[cut] if cut < len(unread) else spoken, now)
        counted = outside(max(at, start), until, windows) if until > start else timedelta()
        if is_up:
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
    whole_s, up_s, down_s = whole // SECOND, up // SECOND, down // SECOND
    maintenance_s = days * DAY - whole_s
    shown = lambda part, of: round(100 * part / of, 4) if of else None  # noqa: E731
    first_at, _, first_every = inside[0]
    long_enough = first_at <= start + first_every * 2 * SECOND
    good = reaches(up_s, whole_s, target)
    met = bool(long_enough and good)
    return {
        "schema": SCHEMA,
        "window": {"days": days, "from": start.isoformat(), "to": now.isoformat(),
                   "seconds": days * DAY},
        "target": target,
        "first_answer": {"at": first_at.isoformat(), "every": first_every},
        # Whole seconds, so the target can be judged again exactly from them.
        "seconds": {"maintenance": maintenance_s, "counted": whole_s, "up": up_s,
                    "down": down_s, "unknown": whole_s - up_s - down_s},
        # Left out of every figure below, so it is said: an approver judges it.
        "maintenance_minutes": round(maintenance_s / 60, 1),
        "answers": len(inside),
        "ignored_lines": ignored,
        "same_moment_answers": twice,
        # Rounded to be read. None of these decides anything: `seconds` does.
        "watched_percent": shown(up_s + down_s, whole_s),
        "up_of_time_watched": shown(up_s, up_s + down_s),
        "up_with_unknown_as_down": shown(up_s, whole_s),
        "down_minutes": round(down_s / 60, 1),
        "allowed_down_minutes": round(whole_s / 60 * (100 - target) / 100, 1),
        "outages": len(outages),
        "longest_outage_minutes": round(
            max(((b - a).total_seconds() for a, b in outages), default=0) / 60, 1
        ),
        "met": met,
        "why": (
            "" if met
            else f"watched for less than {days} days" if not long_enough
            else "nothing is left of the window but maintenance" if not whole_s
            else "up for less than the target, counting time nobody watched as down"
        ),
    }


def read(log):
    """What each line holds, or None for a line that is not JSON - one cut short by a stopped
    machine. `report` decides what is an answer."""
    rows = []
    for line in Path(log).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            rows.append(None)
    return rows


def positive(text):
    try:
        found = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text} is not a whole number") from None
    if found < 1:
        raise argparse.ArgumentTypeError(f"{text} is not over 0")
    return found


def percent(text):
    try:
        found = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text} is not a number") from None
    if not (math.isfinite(found) and 0 < found <= 100):
        raise argparse.ArgumentTypeError(f"{text} is not a percentage over 0, at most 100")
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description="Watch a deployment from outside, and report.")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("watch")
    one.add_argument("base")
    one.add_argument("--log", required=True)
    one.add_argument("--every", type=positive, default=30)
    one.add_argument("--count", type=positive)
    two = commands.add_parser("report")
    two.add_argument("log")
    two.add_argument("--days", type=positive, default=30)
    two.add_argument("--target", type=percent, default=99.9)
    two.add_argument("--maintenance", metavar="FILE")
    two.add_argument("--json", metavar="FILE")
    given = parser.parse_args(argv)
    if given.command == "watch":
        watch(given.base, given.log, given.every, given.count)
        return 0
    try:
        windows = (json.loads(Path(given.maintenance).read_text("utf-8"))
                   if given.maintenance else ())
        if not isinstance(windows, list | tuple):
            raise ValueError("the maintenance file is a list of [from, to]")
        found = report(read(given.log), given.days, given.target, windows)
    except (OSError, ValueError, TypeError) as failure:
        parser.error(str(failure))
    text = json.dumps(found, indent=1)
    if given.json:
        Path(given.json).write_text(text, encoding="utf-8")
    print(text)
    return 0 if found["met"] else 1


if __name__ == "__main__":
    sys.exit(main())
