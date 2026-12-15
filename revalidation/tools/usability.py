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
"""

import argparse
import csv
import json
import math
import statistics
import sys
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


def read(rows):
    """(sessions, one SUS score a person, what is wrong with the file)."""
    sessions, scores, wrong, seen = [], {}, [], set()
    for number, row in enumerate(rows, 2):
        row = {key: (value or "").strip() for key, value in row.items() if key}
        if not any(row.values()):
            continue
        who, task = row.get("participant", ""), row.get("task", "")
        flags = [row.get(key, "").casefold() for key in ("completed", "helped")]
        try:
            seconds = float(row.get("seconds") or "nan")
        except ValueError:
            seconds = math.nan
        if not who or not row.get("role") or task not in TASKS:
            wrong.append(f"row {number}: needs a participant, a role and a known task")
        elif (who, task) in seen:
            wrong.append(f"row {number}: {who} did {task} twice; keep the first attempt")
        elif not set(flags) <= {"y", "n"}:
            wrong.append(f"row {number}: completed and helped are y or n")
        elif not seconds > 0:
            wrong.append(f"row {number}: seconds must be a number over 0")
        else:
            seen.add((who, task))
            sessions.append({"who": who, "role": row["role"].casefold(), "task": task,
                             "completed": flags[0] == "y", "helped": flags[1] == "y",
                             "seconds": seconds})
        given = [row.get(key, "") for key in QUESTIONS]
        if any(given):
            if all(value in {"1", "2", "3", "4", "5"} for value in given):
                scores[who] = sus([int(value) for value in given])
            else:
                wrong.append(f"row {number}: q1 to q10 are each 1 to 5")
    return sessions, scores, wrong


def score(rows):
    sessions, scores, wrong = read(rows)
    people = {session["who"]: session["role"] for session in sessions}
    roles = {role: list(people.values()).count(role) for role in sorted(set(people.values()))}
    enough = len(people) >= PEOPLE and all(count >= IN_A_ROLE for count in roles.values())
    alone = sum(1 for s in sessions if s["completed"] and not s["helped"])
    tasks = {}
    for task in TASKS:
        tried = [s for s in sessions if s["task"] == task]
        if not tried:
            continue
        # Somebody who gave up, or was helped, did not do it in the time they took.
        times = [s["seconds"] if s["completed"] and not s["helped"] else math.inf for s in tried]
        middle = statistics.median(times)
        limit = TIME_LIMITS.get(task)
        tasks[task] = {
            "tried": len(tried),
            "unassisted": sum(1 for s in tried if s["completed"] and not s["helped"]),
            "median_seconds": None if math.isinf(middle) else round(middle),
            **({"limit_seconds": limit, "met": middle < limit} if limit else {}),
        }
    average = round(statistics.mean(scores.values()), 1) if scores else None
    checks = {
        "enough_people": enough,
        "unassisted": bool(sessions) and 100 * alone / len(sessions) > UNASSISTED,
        "setup_time": tasks.get("setup", {}).get("met", False),
        "first_answer_time": tasks.get("first_answer", {}).get("met", False),
        "usability_scale": average is not None and average > SUS and len(scores) == len(people),
        "file_is_clean": not wrong,
    }
    return {
        "people": len(people),
        "roles": roles,
        "attempts": len(sessions),
        "unassisted_percent": round(100 * alone / len(sessions), 1) if sessions else None,
        "unassisted_interval": interval(alone, len(sessions)),
        "tasks": tasks,
        "usability_scale": {"people": len(scores), "average": average},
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
