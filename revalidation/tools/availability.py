"""Is the service up, as somebody outside it sees it? (tracker D6)

    python revalidation/tools/availability.py watch https://brain.example.com --log up.jsonl
    python revalidation/tools/availability.py report up.jsonl --days 30 --target 99.9

`watch` asks `/health/ready` - which reads the database - every `--every` seconds
from wherever it runs, and appends one line an answer: when, whether, how long.
Run it from outside the deployment's own network and host, under whatever
restarts processes there. It sends no credential and keeps nothing of the reply.

`report` turns the log into a percentage. Each answer speaks for the time until
the next one when that comes within its interval and at most half of it more
(`follows`), and for its own interval only when it does not: **time nobody was
watching is unknown, never up**, and so is an answer that was missed (Run 14: one
missed used to be spoken for by the answer before it, two intervals long; Run 15: at
an interval of one second it still was). So two figures are given - of the time
watched, and of the whole window with the unknown counted as down - and the target is
met only by the second, over a window at least as long as agreed. Agreed maintenance
is taken out of the window with `--maintenance windows.json`: [["from", "to"], ...].

`watch` sleeps its interval after each answer, so answers come a little further apart
than that. At one second there is no room for it: a second that slips past is unknown,
which is what it was. Thirty, the default, loses nothing.

**No answer speaks for more than `LONGEST`, whatever it names and whenever the next one
comes.** Asked every hour, a service that was down for fifty minutes of it looks up. The
limit used to hold the interval and not the half of it more: answers 450 seconds apart
that each named 300 read as thirty days up with 864,000 seconds nobody saw (Run 16). And
`watch` refuses a longer interval, so a line that names one was not written by it: it is
not an answer, where it used to be read as if it had said 300.

**A line is an answer only as `watch` writes it** (`sample`): `at` a time, `up` a
JSON true or false - never the string "false", which is not empty and so read as
up - and `every` a whole number of seconds from 1 to `LONGEST`. Anything else is not an
answer, so the time it would have spoken for is unknown, and the report counts such lines.
One that still says when it was written ends the answer before it there (Run 14: every
other line `"up": "false"` read 100% up, each spoken over by the answer before it), and
the window runs to the last line that says when, answer or not: lines nobody can read at
the end of a log are time nobody watched, not a shorter month (Run 16).
Two answers at one moment are the worse of them. Times are read to the whole
second, so every duration is a whole number of seconds and **the target is
compared exactly** (`reaches`): 2,593 seconds down in thirty days is 99.89996%,
which is shown rounded as 99.9 and is under it.

**An outage** is a run of answers that were down with none up between them, as long as
the down seconds in it: inside the window, outside maintenance, and watched. So the
outages add up to the time down, maintenance in the middle of one does not make it two,
and one wholly inside maintenance is none.

**The report carries what it was worked out from** (`schema` "availability/5"):
`observations`, every answer and every line that could not be read from the last answer
at or before the window opened to its end, run together where they came evenly, and the
`maintenance` taken out. `revalidation/tools/gates.py` works every figure out again from
those (`measured`) - figures that only add up to each other said nothing of when anybody
looked (Run 15: a month watched with one answer was attested). Earlier reports do not
carry them, or spoke for more than `LONGEST`, and are not read: run `report` again on the
same log. With `--json` the observations are written to the file and left out of what is
printed, and a report that cannot be made replaces the file too, so the last good one is
never read as this one.

Standard library only, so it runs on a machine with nothing of the platform.
"""

import argparse
import itertools
import json
import math
import re
import sys
import time
import urllib.error
import urllib.request
from bisect import bisect_left, bisect_right
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

PATH = "/health/ready"
TIMEOUT = 10
SCHEMA = "availability/5"
SECOND = timedelta(seconds=1)
DAY = 86400
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
#: The most seconds an answer speaks for, and the longest `watch` waits between two: an
#: outage shorter than the interval can go unseen, and five minutes is already more than a
#: tenth of what 99.9% of thirty days allows. `gates.json` holds the same number, and the
#: gates' reader holds a report to its own.
LONGEST = 300
#: What a line can be, the one that counts least last: two at one moment are the worse.
UP, DOWN, UNREAD = "up", "down", "unread"
KINDS = (UP, DOWN, UNREAD)
RUN = re.compile(r"(\d+) (up|down|unread) every (\d+) after (\d+)", re.ASCII)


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
    return (at, row["up"], every) if every and every <= LONGEST else None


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
    interval and at most half of it more - the probe's own time and whole-second rounding,
    since `watch` sleeps an interval after each answer. Always under two intervals, so an
    answer that was never written is unknown, never up (Run 14; Run 15: at one second this
    was two of them). Past it an answer speaks for its own interval only, and never for
    more than `LONGEST` either way (`measured`)."""
    return (every + every // 2) * SECOND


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


def merged(windows, start, end):
    """(from, to) pairs in whole seconds, inside start..end, in order and none overlapping."""
    found = []
    for since, until in sorted(windows):
        since, until = max(since, start), min(until, end)
        if since >= until:
            continue
        if found and since <= found[-1][1]:
            found[-1] = (found[-1][0], max(found[-1][1], until))
        else:
            found.append((since, until))
    return found


class Outside:
    """How many seconds of a stretch are not maintenance, given `merged` windows."""

    def __init__(self, windows):
        self.windows = windows
        self.starts = [since for since, _ in windows]
        self.before = [0, *itertools.accumulate(until - since for since, until in windows)]

    def until(self, at):
        """Seconds of maintenance before `at`."""
        held = bisect_right(self.starts, at)
        if not held:
            return 0
        return self.before[held - 1] + min(at, self.windows[held - 1][1]) - self.starts[held - 1]

    def __call__(self, start, end):
        return max(end - start - (self.until(end) - self.until(start)), 0)


def reaches(up, counted, target):
    """Whether `up` of `counted` seconds is at least `target` percent, exactly."""
    return counted > 0 and Fraction(up) * 100 >= Fraction(str(target)) * counted


def epoch(at):
    return (at - EPOCH) // SECOND


def iso(seconds):
    return (EPOCH + seconds * SECOND).isoformat()


def report(rows, days, target, maintenance=(), now=None):
    """The report of a log's rows, the window ending at `now` or at the last answer."""
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError("days is a whole number over 0")
    if isinstance(target, bool) or not isinstance(target, int | float) or not (
        math.isfinite(target) and 0 < target <= 100
    ):
        raise ValueError("target is a percentage over 0 and at most 100")
    rows = list(rows)
    lines, untimed = [], 0
    for row in rows:
        if answer := sample(row):
            at, is_up, every = answer
            lines.append((epoch(at), UP if is_up else DOWN, every))
        elif at := written_at(row):
            lines.append((epoch(at), UNREAD, 0))
        else:
            untimed += 1
    answers = [at for at, kind, _ in lines if kind != UNREAD]
    end = epoch(moment(now.isoformat())) if now else max((at for at, _, _ in lines), default=None)
    if not answers or min(answers) > end:
        return {"schema": SCHEMA, "met": False, "ignored_lines": len(rows) - len(answers),
                "why": "nothing was watched"}
    windows = [(epoch(since), epoch(until)) for since, until in windows_of(maintenance)]
    return measured(lines, untimed, days, target, windows, end)


def measured(lines, elsewhere, days, target, windows, end):
    """Every figure of a report, from (second, kind, interval) lines and how many more lines
    were not answers without saying when, or outside the window. `gates.py` asks this of the
    observations a report carries, and they have to make the same report."""
    start = end - days * DAY
    # The order they are read in decides nothing: by when, then the worse of two last, then
    # the one that speaks for less.
    lines = sorted(lines, key=lambda line: (line[0], KINDS.index(line[1]), -line[2]))
    times = [at for at, _, _ in lines]
    # From the last answer that can still be speaking when the window opens.
    speaking = next((at for at, kind, _ in reversed(lines[:bisect_right(times, start)])
                     if kind != UNREAD), start)
    kept = lines[bisect_left(times, speaking):bisect_right(times, end)]
    elsewhere += sum(1 for _, kind, _ in lines if kind == UNREAD) - sum(
        1 for _, kind, _ in kept if kind == UNREAD)
    unread = [at for at, kind, _ in kept if kind == UNREAD]
    answers = [line for line in kept if line[1] != UNREAD]
    if not answers:
        raise ValueError("no answer was given in the window")
    # One a moment: the last is the worst.
    heard = [line for line, after in zip(answers, [*answers[1:], None], strict=True)
             if after is None or after[0] != line[0]]
    windows = merged(windows, start, end)
    outside = Outside(windows)
    up = down = 0
    outages, lasting = [], 0
    for (at, kind, every), after in zip(heard, [*heard[1:], None], strict=True):
        follows_on = after and after[0] - at <= follows(every) // SECOND
        # What could not be read is unknown, never the answer before it: that one stops
        # speaking at the first such line at or after it (Run 14). Whoever speaks next,
        # nobody speaks past `LONGEST`: the half interval more used to (Run 16).
        cut = bisect_left(unread, at)
        until = min(after[0] if follows_on else at + every, at + LONGEST, end,
                    unread[cut] if cut < len(unread) else end)
        counted = outside(max(at, start), until) if until > start else 0
        if kind == UP:
            up += counted
            outages.append(lasting)
            lasting = 0
        else:
            down += counted
            lasting += counted
    outages = [length for length in [*outages, lasting] if length]
    whole = outside(start, end)
    shown = lambda part, of: round(100 * part / of, 4) if of else None  # noqa: E731
    first_at, _, first_every = answers[0]
    long_enough = first_at <= start + 2 * first_every
    met = long_enough and reaches(up, whole, target)
    return {
        "schema": SCHEMA,
        "window": {"days": days, "from": iso(start), "to": iso(end), "seconds": days * DAY},
        "target": target,
        "first_answer": {"at": iso(first_at), "every": first_every},
        # Whole seconds, so the target can be judged again exactly from them.
        "seconds": {"maintenance": days * DAY - whole, "counted": whole, "up": up,
                    "down": down, "unknown": whole - up - down},
        # Left out of every figure below, so it is said: an approver judges it.
        "maintenance": [[iso(since), iso(until)] for since, until in windows],
        "maintenance_minutes": round((days * DAY - whole) / 60, 1),
        # In the observations: those in the window, and the one it opened on.
        "answers": len(answers),
        "ignored_lines": len(unread) + elsewhere,
        "same_moment_answers": len(answers) - len(heard),
        # Rounded to be read. None of these decides anything: `seconds` does.
        "watched_percent": shown(up + down, whole),
        "up_of_time_watched": shown(up, up + down),
        "up_with_unknown_as_down": shown(up, whole),
        "down_minutes": round(down / 60, 1),
        "allowed_down_minutes": round(whole / 60 * (100 - target) / 100, 1),
        "outages": len(outages),
        "longest_outage_minutes": round(max(outages, default=0) / 60, 1),
        "met": met,
        "why": (
            "" if met
            else f"watched for less than {days} days" if not long_enough
            else "nothing is left of the window but maintenance" if not whole
            else "up for less than the target, counting time nobody watched as down"
        ),
        "observations": {"from": iso(kept[0][0]), "elsewhere": elsewhere, "runs": runs(kept)},
    }


def runs(lines):
    """Lines in order as text: how many, what, their interval and the seconds since the line
    before each, so a month watched evenly is two runs and one that was not says where."""
    steps = [0, *(b[0] - a[0] for a, b in itertools.pairwise(lines))]
    told = ((kind, every, step) for (_, kind, every), step in zip(lines, steps, strict=True))
    return [f"{sum(1 for _ in same)} {kind} every {every} after {step}"
            for (kind, every, step), same in itertools.groupby(told)]


def lines_of(start, told, most):
    """The (second, kind, interval) lines `runs` wrote. ValueError for what it never writes,
    and for more than `most` lines."""
    found, at = [], start
    for text in told:
        told_as = RUN.fullmatch(text) if isinstance(text, str) else None
        if not told_as or len(text) > 60:
            raise ValueError(f"{text!r} is not a run of observations")
        count, kind, every, step = (
            int(told_as[1]), told_as[2], int(told_as[3]), int(told_as[4]))
        if not count or len(found) + count > most:
            raise ValueError(f"{text!r} is no lines, or makes more than {most}")
        if not (every == 0 if kind == UNREAD else 1 <= every <= LONGEST):
            raise ValueError(f"{text!r} names an interval that line cannot have")
        found += [(at + step * n, kind, every) for n in range(1, count + 1)]
        at += step * count
    return found


def once(pairs):
    """JSON keeps the last of two keys of one name: `"up": false, "up": true` was up."""
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("one name twice")
    return dict(pairs)


def read(log):
    """What each line holds, or None for a line that is not JSON - one cut short by a stopped
    machine - or that says one thing twice. `report` decides what is an answer."""
    rows = []
    for line in Path(log).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line, object_pairs_hook=once))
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


def interval(text):
    found = positive(text)
    if found > LONGEST:
        raise argparse.ArgumentTypeError(
            f"{text} is over {LONGEST}: an answer speaks for no longer than that")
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
    one.add_argument("--every", type=interval, default=30)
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
    except (OSError, ValueError, TypeError, OverflowError) as failure:
        if given.json:  # What an earlier run wrote there is not this log's.
            Path(given.json).write_text(json.dumps(
                {"schema": SCHEMA, "met": False, "why": "no report could be made"}, indent=1),
                encoding="utf-8")
        parser.error(str(failure))
    if given.json:
        Path(given.json).write_text(
            json.dumps(found, indent=1), encoding="utf-8", newline="\n")
        found.pop("observations", None)  # One line a run: the file holds them.
    print(json.dumps(found, indent=1))
    return 0 if found["met"] else 1


if __name__ == "__main__":
    sys.exit(main())
