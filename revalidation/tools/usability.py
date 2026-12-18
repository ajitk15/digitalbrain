"""Score observed usability sessions (tracker E11).

    python revalidation/tools/usability.py template sessions.csv
    python revalidation/tools/usability.py score sessions.csv [--json FILE]

One row a person a task, written by whoever watched: `participant` (P01, never a
name), `role`, `task` (a key below), `completed` and `helped` (y/n), `seconds`.
The ten System Usability Scale answers (1 to 5) go on one row of each person, in
q1..q10, after their last task.

A target is met only by enough people: fewer than `PEOPLE` in all, or `IN_A_ROLE`
in a role that took part, is **not enough**, whatever the averages say. Rates
carry their 95% interval, because nine of ten is compatible with six in ten.
Nothing here can be produced by a browser test or estimated: no sessions, no score.

**The order of the rows changes nothing** (Run 13): each person has one role, one
attempt at a task and one complete answer to the scale. A second answer, a second
role or a second attempt is a fault in the file, named in `wrong`, and the file then
meets nothing - it used to keep whichever came last, so the same sessions scored 100
one way round and 0 the other. Where there is such a fault the figures still say
something, and the same thing in any order: the worse attempt is kept, a person's
scale is left out, their role is the first by name. Every limit is compared with the
figure itself, never a rounded one: an average of 80 is not over 80.

**The columns are read before any row is** (`rows_of`, Run 16). The first row names each of
`COLUMNS` once, in any order, and every row after it holds one cell for each. A column named
twice, missing, unnamed or not one of these, or a row with a cell more or fewer, refuses the
file whole: two columns called `helped` used to become one, the last, and ten people who were
all helped scored 100% unassisted. Names are compared as they read (`plain`), and so are
participants and roles - P01 and p01 are one person, not two of the ten.

The JSON (`schema` "usability/4") carries what each limit is judged from: `tried`, for
each person by role the tasks they tried; each task's unassisted times, with the number
that were not; and the scale's scores. `scored` makes every other figure from those
three, and `revalidation/tools/gates.py` asks it to again - counts that only added up to
each other let ten people's scales stand beside two attempts (Run 15). It names nobody:
no participant label leaves this tool, and a person's tasks are written without how any
of them went, so neither a time, a failure nor a scale is anybody's. `wrong` says what is
wrong with the file and not who: that is printed on the error stream, for whoever keeps the
sessions file. A file that cannot be scored still replaces what `--json` names, with a
report that meets nothing, so the last good one is never read as this one.

The same file always makes the same report, byte for byte: whoever holds the sessions
checks a report by scoring them again.
"""

import argparse
import csv
import functools
import json
import math
import sys
import unicodedata
from fractions import Fraction
from pathlib import Path

TASKS = {
    "setup": "Set up an application with the credentials you were given, to its first import",
    "first_answer": "Get an answer you would use, with its source, to a question of your own",
    "find_source": "Open the source behind an answer and say whether it supports it",
    "investigate": "Start from a new incident and say what most likely caused it",
    "fix_gap": "Find a question nothing answered and make it answerable",
    "restrict": "Stop AI reading one source, and check that it did",
}
#: Seconds: setup under 15 minutes, a first useful answer under five.
TIME_LIMITS = {"setup": 15 * 60, "first_answer": 5 * 60}
UNASSISTED, SUS, PEOPLE, IN_A_ROLE = 90, 80, 10, 3
QUESTIONS = tuple(f"q{number}" for number in range(1, 11))
COLUMNS = ("participant", "role", "task", "completed", "helped", "seconds", *QUESTIONS)
SCHEMA = "usability/4"


class Unreadable(ValueError):
    """A sessions file no row of which can be scored: what a report may say of it, and what
    only whoever keeps the file is told, since a cell can hold a participant's label."""

    def __init__(self, said, detail=""):
        super().__init__(said)
        self.detail = f"{said}: {detail}" if detail else said


def plain(text):
    """A name as it reads: without case, spacing or what cannot be seen."""
    read_as = unicodedata.normalize("NFKC", text)
    seen = "".join(c for c in read_as if unicodedata.category(c) != "Cf")
    return " ".join(seen.casefold().split())


def rows_of(path):
    """The rows of a sessions file by column name, a blank one included so that they count as
    a spreadsheet counts them. Unreadable unless the first row names every column once."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as sheet:
            rows = list(csv.reader(sheet, strict=True))
    except OSError as failure:
        raise Unreadable("the sessions file cannot be opened", failure) from None
    except UnicodeDecodeError as failure:
        raise Unreadable("the sessions file is not UTF-8", failure) from None
    except csv.Error as failure:
        raise Unreadable("the sessions file is not comma-separated values", failure) from None
    names = [plain(name) for name in rows[0]] if rows else []
    asked = f"the first row must name each of these once: {', '.join(COLUMNS)}"
    if twice := sorted({name for name in names if names.count(name) > 1}):
        # Only a name this asks for is repeated: a first row of data would hold a label.
        known = ", ".join(name for name in twice if name in COLUMNS) or "a column"
        raise Unreadable(f"{known} is named twice; {asked}", f"it reads {rows[0]}")
    if set(names) != set(COLUMNS):
        raise Unreadable(asked, f"it reads {rows[0] if rows else 'nothing'}")
    wrong = [str(number) for number, row in enumerate(rows[1:], 2)
             if row and len(row) != len(names)]
    if wrong:
        raise Unreadable(f"row {', '.join(wrong)}: not one cell for each of the {len(names)} "
                         "columns")
    return [dict(zip(names, row or [""] * len(names), strict=True)) for row in rows[1:]]


def interval(hits, of):
    """The 95% Wilson interval of a rate, in percent."""
    if not of:
        return None
    z, rate = 1.96, hits / of
    middle = (rate + z * z / (2 * of)) / (1 + z * z / of)
    half = z * math.sqrt(rate * (1 - rate) / of + z * z / (4 * of * of)) / (1 + z * z / of)
    return [round(100 * max(0, middle - half), 1), round(100 * min(1, middle + half), 1)]


def sus(answers):
    """One person's System Usability Scale: odd items up, even items down, of 100."""
    return 2.5 * sum(a - 1 if n % 2 else 5 - a for n, a in enumerate(answers, 1))


def worse(one, other):
    """Of two attempts at one task by one person, the one that counts less: not done or
    helped before done alone, then the longer."""
    def rank(session):
        return (session["completed"] and not session["helped"], -session["seconds"])
    return min(one, other, key=rank)


def read(rows):
    """(sessions, one SUS score a person, what is wrong with the file), the same in any order.
    A fault is (the participant it is about or "", what it says): who is never in a report."""
    attempts, answers, roles, wrong = {}, {}, {}, []
    for number, row in enumerate(rows, 2):
        row = {key: (value or "").strip() for key, value in row.items()}
        if not any(row.values()):
            continue
        who, role = plain(row.get("participant", "")), plain(row.get("role", ""))
        task = row.get("task", "")
        if who and role:
            roles.setdefault(who, set()).add(role)
        flags = [row.get(key, "").casefold() for key in ("completed", "helped")]
        try:
            seconds = float(row.get("seconds") or "nan")
        except ValueError:
            seconds = math.nan
        if not who or not role or task not in TASKS:
            wrong.append(("", f"row {number}: needs a participant, a role and a known task"))
        elif not set(flags) <= {"y", "n"}:
            wrong.append(("", f"row {number}: completed and helped are y or n"))
        elif not (math.isfinite(seconds) and seconds > 0):
            wrong.append(("", f"row {number}: seconds must be a number over 0"))
        else:
            attempts.setdefault((who, task), []).append({
                "who": who, "task": task, "completed": flags[0] == "y",
                "helped": flags[1] == "y", "seconds": seconds})
        given = [row.get(key, "") for key in QUESTIONS]
        if any(given):
            if not who:
                wrong.append(("", f"row {number}: the scale is answered for nobody"))
            elif all(value in {"1", "2", "3", "4", "5"} for value in given):
                answers.setdefault(who, []).append(sus([int(value) for value in given]))
            else:
                wrong.append(("", f"row {number}: q1 to q10 are each 1 to 5, all ten of them"))
    sessions = []
    for (who, task), tried in sorted(attempts.items()):
        if len(tried) > 1:
            wrong.append((who, f"did {task} {len(tried)} times: one attempt a person a task"))
        role = sorted(roles[who])
        if len(role) > 1:
            wrong.append((who, f"is written as {' and '.join(role)}: one role a person"))
        sessions.append({**functools.reduce(worse, tried), "role": role[0]})
    scores = {}
    for who, given in sorted(answers.items()):
        if len(given) > 1:
            wrong.append((who, f"answered the scale {len(given)} times: once a person"))
        else:
            scores[who] = given[0]
    done = {session["who"] for session in sessions}
    wrong += [(who, "answered the scale and did no task that could be read")
              for who in sorted(set(answers) - done)]
    # The same faults in any order of rows: by person, then by row.
    return sessions, scores, sorted(set(wrong), key=lambda fault: (not fault[0], fault))


def median(times):
    """The middle time, where giving up or being helped counts as never finishing. Worked
    out on the times as written (`Fraction`), so the gates' reader reaches the same."""
    ordered = sorted(math.inf if math.isinf(t) else Fraction(str(t)) for t in times)
    if not ordered:
        return math.inf
    half = len(ordered) // 2
    middle = ordered[half] if len(ordered) % 2 else (ordered[half - 1] + ordered[half]) / 2
    return middle if middle == math.inf else float(middle)


def score(rows):
    """The report of these rows. What is wrong is said once a fault, of "somebody"."""
    sessions, scores, wrong = read(rows)
    wrong = sorted((f"somebody {text}" if who else text for who, text in wrong),
                   key=lambda text: (text.startswith("row "), text))
    people = {}
    for session in sessions:
        people.setdefault(session["who"], (session["role"], []))[1].append(session["task"])
    tried = {}
    for role, tasks in sorted(people.values()):
        tried.setdefault(role, []).append(sorted(tasks, key=list(TASKS).index))
    times = {task: [s["seconds"] for s in sessions
                    if s["task"] == task and s["completed"] and not s["helped"]]
             for task in TASKS}
    # Somebody whose every task could not be read took no part in these figures: their
    # scale is named in `wrong`, which already meets nothing.
    return scored(tried, times, [given for who, given in scores.items() if who in people],
                  wrong)


def scored(tried, times, scales, wrong):
    """The report of what was observed: {role: [the tasks each person tried]}, {task: [its
    unassisted times]}, a scale score for each person who answered it once, and what is
    wrong with the file. `gates.py` asks this of a report's own observations, and they
    have to make the same report."""
    tried = {role: sorted(tried[role]) for role in sorted(tried)}
    scales = sorted(scales)
    everybody = [tasks for role in tried.values() for tasks in role]
    roles = {role: len(people) for role, people in tried.items()}
    people, attempts = len(everybody), sum(map(len, everybody))
    tasks = {}
    for task, limit in ((task, TIME_LIMITS.get(task)) for task in TASKS):
        count = sum(1 for done in everybody if task in done)
        if not count:
            continue
        timed = sorted(times.get(task, ()))
        middle = median([*timed, *[math.inf] * (count - len(timed))])
        tasks[task] = {
            "tried": count,
            "unassisted": len(timed),
            # Not rounded: the limit is judged from this, here and by the gates' reader.
            "median_seconds": None if math.isinf(middle) else middle,
            "unassisted_seconds": timed,
            **({"limit_seconds": limit, "met": middle < limit} if limit else {}),
        }
    alone, total = sum(row["unassisted"] for row in tasks.values()), sum(scales)
    checks = {
        "enough_people": people >= PEOPLE and all(n >= IN_A_ROLE for n in roles.values()),
        # 90 of 100 is not more than 90%: compared as whole numbers, never rounded.
        "unassisted": bool(attempts) and alone * 100 > UNASSISTED * attempts,
        "setup_time": tasks.get("setup", {}).get("met", False),
        "first_answer_time": tasks.get("first_answer", {}).get("met", False),
        "usability_scale": bool(scales) and len(scales) == people
        and total > SUS * len(scales),
        "file_is_clean": not wrong,
    }
    return {
        "schema": SCHEMA,
        "people": people,
        "roles": roles,
        "tried": tried,
        "attempts": attempts,
        "unassisted": alone,
        "unassisted_percent": round(100 * alone / attempts, 1) if attempts else None,
        "unassisted_interval": interval(alone, attempts),
        "tasks": tasks,
        "usability_scale": {
            "people": len(scales), "scores": scales, "total": total,
            "average": round(total / len(scales), 1) if scales else None},
        "limits": {"people": PEOPLE, "in_a_role": IN_A_ROLE, "unassisted_percent": UNASSISTED,
                   "usability_scale": SUS, "seconds": TIME_LIMITS},
        "checks": checks,
        "met": all(checks.values()),
        "wrong": wrong,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Score observed usability sessions.")
    parser.add_argument("command", choices=("template", "score"))
    parser.add_argument("file")
    parser.add_argument("--json", metavar="FILE")
    given = parser.parse_args(argv)
    if given.command == "template":
        with open(given.file, "x", encoding="utf-8", newline="") as out:
            csv.writer(out).writerow(COLUMNS)
        print("Tasks:", *(f"  {key}: {said}" for key, said in TASKS.items()), sep="\n")
        return 0
    try:
        rows = rows_of(given.file)
        found, status = score(rows), 1
        told = [f"{who} {text}".strip() for who, text in read(rows)[2]]
    except Unreadable as failure:
        found, told, status = scored({}, {}, [], [str(failure)]), [failure.detail], 2
    text = json.dumps(found, indent=1)
    if given.json:
        Path(given.json).write_text(text, encoding="utf-8", newline="\n")
    print(text)
    for fault in told:
        print(f"{given.file}: {fault}", file=sys.stderr)
    return 0 if found["met"] else status


if __name__ == "__main__":
    sys.exit(main())
