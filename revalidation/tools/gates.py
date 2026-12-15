"""Which of the gates that wait on people or an environment are met? (tracker H5, H6)

    python revalidation/tools/gates.py <evidence folder> [--json FILE]

`revalidation/gates.json` says what each gate needs: figures in the JSON a named
tool writes, and a person's approval. The folder holds those files and an
`approvals.json`: {"B9": {"by": "...", "role": "...", "on": "2027-01-15",
"decision": "approved", "note": "..."}}.

Three answers, and no fourth: **met** - every figure is there and good, and a
named person approved it on a date; **not met** - a figure is there and is not
good enough, or they declined; **no evidence** - anything else. A missing file,
a missing figure, a blank name or a date still to come never counts towards
"met", and one gate not met is a no-go. This tool decides nothing: it reads
what people and tools wrote down, so that a gap cannot be read as a pass.
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

GATES = Path(__file__).resolve().parents[1] / "gates.json"
MISSING = object()


def value(data, path):
    """`a.b`, or `phase:<name>.b` for a list of phases. MISSING when it is not there."""
    for part in path.split("."):
        if part.startswith("phase:"):
            rows = data.get("phases", []) if isinstance(data, dict) else []
            data = next((row for row in rows if row.get("phase") == part[6:]), MISSING)
        elif isinstance(data, dict) and part in data:
            data = data[part]
        else:
            return MISSING
        if data is MISSING or data is None:
            return MISSING
    return data


def number(found):
    return isinstance(found, int | float) and not isinstance(found, bool)


def checked(data, path, test, wanted):
    """(True, False or None for no evidence, what to say about it)."""
    found = value(data, path)
    if found is MISSING:
        return None, f"{path} is not recorded"
    if test == "is":
        return found == wanted and type(found) is type(wanted), f"{path} is {found}"
    if isinstance(wanted, str):
        wanted = value(data, wanted)
    if not number(found) or not number(wanted):
        return None, f"{path} is not a number to compare"
    good = found >= wanted if test == ">=" else found <= wanted
    return good, f"{path} is {found}, needs {test} {wanted}"


def approval(given, today):
    """(True, False or None, what to say) for one gate's entry in approvals.json."""
    if not isinstance(given, dict):
        return None, "nobody has approved it"
    if given.get("decision") == "declined":
        return False, f"declined by {given.get('by') or 'somebody unnamed'}"
    if given.get("decision") != "approved" or not all(
        str(given.get(key) or "").strip() for key in ("by", "role", "on")
    ):
        return None, "the approval needs a name, a role, a date and a decision"
    try:
        on = date.fromisoformat(given["on"])
    except (TypeError, ValueError):
        return None, "the approval's date is not a date"
    if on > today:
        return None, "the approval is dated in the future"
    return True, f"approved by {given['by']} ({given['role']}) on {given['on']}"


def read(path):
    try:
        found = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def judge(gates, folder, today=None):
    today = today or date.today()
    folder = Path(folder)
    approvals = read(folder / "approvals.json") or {}
    rows = []
    for gate in gates:
        answers = []
        for wanted in gate["evidence"]:
            data = read(folder / wanted["file"])
            if data is None:
                answers.append((None, f"{wanted['file']} is not here: {wanted['tool']}"))
                continue
            answers += [checked(data, *check) for check in wanted["checks"]]
        answers.append(approval(approvals.get(gate["id"]), today))
        states = [state for state, _ in answers]
        state = ("not met" if False in states else "no evidence" if None in states else "met")
        rows.append({
            "id": gate["id"], "title": gate["title"], "state": state,
            "approval_needed_from": gate["approval"],
            "why": [said for good, said in answers if good is not True]
            or [said for _, said in answers],
        })
    met = sum(1 for row in rows if row["state"] == "met")
    return {"gates": rows, "met": met, "of": len(rows), "go": met == len(rows)}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read the evidence for each open gate.")
    parser.add_argument("folder")
    parser.add_argument("--json", metavar="FILE")
    given = parser.parse_args(argv)
    if not Path(given.folder).is_dir():
        parser.error(f"{given.folder} is not a folder.")
    found = judge(json.loads(GATES.read_text(encoding="utf-8"))["gates"], given.folder)
    if given.json:
        Path(given.json).write_text(json.dumps(found, indent=1), encoding="utf-8")
    for row in found["gates"]:
        print(f"{row['state']:<12} {row['id']:<4} {row['title']}")
        for said in row["why"] if row["state"] != "met" else ():
            print(f"{'':<18}{said}")
    print(f"{found['met']} of {found['of']} met: {'go' if found['go'] else 'no-go'}")
    return 0 if found["go"] else 1


if __name__ == "__main__":
    sys.exit(main())
