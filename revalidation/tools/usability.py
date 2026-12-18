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

The JSON (`schema` "usability/3") carries what each limit is judged from: `tried`, for
each person by role the tasks they tried; each task's unassisted times, with the number
that were not; and the scale's scores. `scored` makes every other figure from those
three, and `revalidation/tools/gates.py` asks it to again - counts that only added up to
each other let ten people's scales stand beside two attempts (Run 15). It names nobody:
no participant label leaves this tool, and a person's tasks are written without how any
of them went, so neither a time, a failure nor a scale is anybody's. `wrong` is for
whoever keeps the sessions file, and does name a row's participant label.
"""

import argparse
import csv
import functools
import json
import math
import sys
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
SCHEMA = "usability/3"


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
    """(sessions, one SUS score a person, what is wrong with the file), the same in any order."""
    attempts, answers, roles, wrong = {}, {}, {}, []
    for number, row in enumerate(rows, 2):
        row = {key: (value or "").strip() for key, value in row.items() if key}
        if not any(row.values()):
            continue
        who, task = row.get("participant", ""), row.get("task", "")
        role = row.get("role", "").casefold()
        if who and role:
            roles.setdefault(who, set()).add(role)
        flags = [row.get(key, "").casefold() for key in ("completed", "helped")]
        try:
            seconds = float(row.get("seconds") or "nan")
        except ValueError:
            seconds = math.nan
        if not who or not role or task not in TASKS:
            wrong.append(f"row {number}: needs a participant, a role and a known task")
        elif not set(flags) <= {"y", "n"}:
            wrong.append(f"row {number}: completed and helped are y or n")
        elif not (math.isfinite(seconds) and seconds > 0):
            wrong.append(f"row {number}: seconds must be a number over 0")
        else:
            attempts.setdefault((who, task), []).append({
                "who": who, "task": task, "completed": flags[0] == "y",
                "helped": flags[1] == "y", "seconds": seconds})
        given = [row.get(key, "") for key in QUESTIONS]
        if any(given):
            if not who:
                wrong.append(f"row {number}: the scale is answered for nobody")
            elif all(value in {"1", "2", "3", "4", "5"} for value in given):
                answers.setdefault(who, []).append(sus([int(value) for value in given]))
            else:
                wrong.append(f"row {number}: q1 to q10 are each 1 to 5, all ten of them")
    sessions = []
    for (who, task), tried in sorted(attempts.items()):
        if len(tried) > 1:
            wrong.append(f"{who} did {task} {len(tried)} times: one attempt a person a task")
        role = sorted(roles[who])
        if len(role) > 1:
            wrong.append(f"{who} is written as {' and '.join(role)}: one role a person")
        sessions.append({**functools.reduce(worse, tried), "role": role[0]})
    scores = {}
    for who, given in sorted(answers.items()):
        if len(given) > 1:
            wrong.append(f"{who} answered the scale {len(given)} times: once a person")
        else:
            scores[who] = given[0]
    done = {session["who"] for session in sessions}
    wrong += [f"{who} answered the scale and did no task that could be read"
              for who in sorted(set(answers) - done)]
    # The same faults in any order of rows: named by person, then by row.
    return sessions, scores, sorted(set(wrong), key=lambda text: (text.startswith("row "), text))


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
    sessions, scores, wrong = read(rows)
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
    with open(given.file, encoding="utf-8-sig", newline="") as sheet:
        found = score(list(csv.DictReader(sheet)))
    text = json.dumps(found, indent=1)
    if given.json:
        Path(given.json).write_text(text, encoding="utf-8")
    print(text)
    return 0 if found["met"] else 1


if __name__ == "__main__":
    sys.exit(main())
