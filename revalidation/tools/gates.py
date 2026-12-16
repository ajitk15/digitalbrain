"""Which of the gates that wait on people or an environment are met? (tracker H5, H6, P2)

    python revalidation/tools/gates.py <evidence folder> [--json FILE]
    python revalidation/tools/gates.py <evidence folder> --bind B9

`revalidation/gates.json` says what each gate needs: figures in the JSON a named
tool writes, and the approval of each role in `approvers`, by different people.
The folder holds those files and an `approvals.json`: a gate's id, then one
approval or a list of them::

    {"B9": {"by": "...", "role": "data-owner", "on": "2027-01-15", "decision": "approved",
            "criteria": "<digest>", "evidence": {}, "terms": {"maximum_revocation_delay":
            {"value": 24, "unit": "hours", "scope": "..."}}}}

`--bind` prints the digests an approval must carry: of the gate's criteria, of
each evidence file and of a policy. Change any of them and the approval was for
something else, so it stops counting.

**attested** - every figure is there and good, and every role approved it, by
this file's word alone; **not met** - a figure is not good enough, or somebody
declined; **no evidence** - anything else. There is no "met" here, and never a
"go": anybody who can write the folder can write a name in it, and this tool
cannot tell. Somebody has to confirm each approval with the person named. It
also cannot tell whether a figure is true, only that it has not changed since.
"""

import argparse
import hashlib
import itertools
import json
import re
import sys
from datetime import date
from pathlib import Path

GATES = Path(__file__).resolve().parents[1] / "gates.json"
MISSING = object()


def value(data, path):
    """`a.b`. MISSING when it is not there."""
    for part in path.split("."):
        if isinstance(data, dict) and part in data:
            data = data[part]
        else:
            return MISSING
        if data is MISSING or data is None:
            return MISSING
    return data


def number(found):
    return isinstance(found, int | float) and not isinstance(found, bool)


def checked(data, path, test, wanted):
    """(True, False or None for no evidence, what to say about it).

    `phase:<name>.b` is asked of every phase of that name, and the worst answer
    is the answer: a run that held once in three has not held.
    """
    if path.startswith("phase:"):
        name, _, rest = path[6:].partition(".")
        rows = data.get("phases")
        rows = [row for row in rows if isinstance(row, dict) and row.get("phase") == name] \
            if isinstance(rows, list) else []
        answers = [checked(row, rest, test, wanted) for row in rows]
        for state in (False, None):
            for good, text in answers:
                if good is state:
                    return good, f"{name}: {text}"
        return (True, f"{path} held in all {len(rows)}") if rows else (
            None, f"{path} is not recorded")
    found = value(data, path)
    if found is MISSING:
        return None, f"{path} is not recorded"
    if test == "is":
        return found == wanted and type(found) is type(wanted), f"{path} is {found}"
    if test == "commit":
        # Not a branch, and not files changed since it: something to go back to.
        good = isinstance(found, str) and bool(re.fullmatch(r"[0-9a-f]{40}", found))
        return good is wanted, f"{path} is {found or 'empty'}, needs a commit"
    if isinstance(wanted, str):
        wanted = value(data, wanted)
    if not number(found) or not number(wanted):
        return None, f"{path} is not a number to compare"
    good = found >= wanted if test == ">=" else found <= wanted
    return good, f"{path} is {found}, needs {test} {wanted}"


def digest(path):
    """A file's SHA-256, the same whichever way its lines end, or None."""
    try:
        return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    except OSError:
        return None


def criteria(gate):
    """What a gate asks for, as a digest: an approval of other criteria is not one of these."""
    asked = {key: gate.get(key) for key in ("id", "approvers", "evidence", "terms", "policy")}
    return hashlib.sha256(json.dumps(asked, sort_keys=True).encode()).hexdigest()


def binding(gate, folder):
    """The digests an approval of `gate` must carry for what is in `folder` now."""
    bound = {
        "criteria": criteria(gate),
        "evidence": {row["file"]: digest(Path(folder) / row["file"]) for row in gate["evidence"]},
    }
    if policy := gate.get("policy"):
        bound["policy"] = {
            "version": policy["version"], "sha256": digest(GATES.parent / policy["file"]),
        }
    return bound


def said(given, key):
    found = given.get(key)
    return found.strip() if isinstance(found, str) else ""


def dated(given):
    try:
        return date.fromisoformat(said(given, "on"))
    except ValueError:
        return None


def term_problem(wanted, given):
    found = given.get(wanted["name"]) if isinstance(given, dict) else None
    if not isinstance(found, dict) or not number(found.get("value")):
        return f"gives no number for {wanted['name']}"
    if found.get("unit") != wanted["unit"] or found.get("scope") != wanted["scope"]:
        return f"{wanted['name']} must be in {wanted['unit']} for {wanted['scope']}"
    if not wanted["over"] < found["value"] <= wanted["at_most"]:
        return f"{wanted['name']} must be over {wanted['over']} and at most {wanted['at_most']}"
    return None


def problem(given, gate, bound, today):
    """Why this is not an approval of this gate as it stands, or None."""
    if given.get("decision") != "approved" or not all(
        said(given, key) for key in ("by", "role", "on")
    ):
        return "the approval needs a name, a role, a date and a decision"
    if said(given, "role") not in gate["approvers"]:
        return f"{given['role']} is not a role this gate needs"
    on = dated(given)
    if on is None:
        return "the approval's date is not a date"
    if on > today:
        return "the approval is dated in the future"
    if given.get("criteria") != bound["criteria"]:
        return "the approval does not name these criteria: --bind prints their digest"
    if None in bound["evidence"].values() or given.get("evidence", {}) != bound["evidence"]:
        return "the approval was not given for this evidence as it is now"
    if "policy" in bound and (
        bound["policy"]["sha256"] is None or given.get("policy") != bound["policy"]
    ):
        return "the approval was not given for this version of the policy"
    return next(filter(None, (
        term_problem(wanted, given.get("terms")) for wanted in gate.get("terms", ())
    )), None)


def approval(given, gate, folder, today):
    """(True, False or None, what to say) for what approvals.json holds for one gate."""
    needed = gate.get("approvers")
    if not needed or not (gate["evidence"] or gate.get("terms") or gate.get("policy")):
        return None, "the gate does not say who approves it, or what"
    if given is None:
        return None, f"nobody has approved it: needs {', '.join(needed)}"
    rows = given if isinstance(given, list) else [given]
    if not all(isinstance(row, dict) for row in rows):
        return None, "the approval is not written as one"
    bound = binding(gate, folder)
    problems = [(row, problem(row, gate, bound, today)) for row in rows]
    good = [row for row, why in problems if why is None]
    for row in rows:
        # A refusal stands until the same person approves on a later day, whoever they are.
        if row.get("decision") == "declined" and not any(
            same(row, other) and dated(row) and dated(other) > dated(row) for other in good
        ):
            return False, f"declined by {said(row, 'by') or 'somebody unnamed'}"
    by_role = [[row for row in good if said(row, "role") == role] for role in needed]
    for chosen in itertools.product(*by_role):
        if len({person(row) for row in chosen}) == len(needed):
            return True, "; ".join(
                f"approved by {row['by']} ({row['role']}) on {row['on']}" for row in chosen
            )
    if all(by_role):
        return None, "each role must be a different person"
    missing = [role for role, found in zip(needed, by_role, strict=True) if not found]
    why = [f"{said(row, 'by') or 'unnamed'}: {reason}" for row, reason in problems if reason]
    return None, "; ".join([f"no approval that counts from {', '.join(missing)}", *why])


def agreed(data, path, role, given):
    """Whether who the evidence names at `path` is who approved it in `role`.

    A profile somebody else agreed is not the approver's own peak.
    """
    named = value(data, path)
    if not isinstance(named, str) or not named.strip():
        return None, f"{path} names nobody"
    rows = given if isinstance(given, list) else [given]
    approvers = {person(row) for row in rows
                 if isinstance(row, dict) and said(row, "role") == role} - {""}
    if not approvers:
        return None, f"nobody has approved it as {role}"
    return person({"by": named}) in approvers, f"{path} is {named}, not who approved it as {role}"


def within(data, path, term, given):
    """Whether the figure at `path` is no more than what was agreed as `term`.

    A delay agreed at 24 hours is not met by a deployment that allows 72.
    """
    found = value(data, path)
    rows = given if isinstance(given, list) else [given]
    agreed = [
        row["terms"][term]["value"] for row in rows
        if isinstance(row, dict) and isinstance(row.get("terms"), dict)
        and isinstance(row["terms"].get(term), dict) and number(row["terms"][term].get("value"))
    ]
    if not number(found) or not agreed:
        return None, f"{path} and an agreed {term} are not both numbers"
    return found <= min(agreed), f"{path} is {found}, and {min(agreed)} was agreed"


def person(row):
    return " ".join(said(row, "by").casefold().split())


def same(one, other):
    return bool(person(one)) and person(one) == person(other)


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
            for path, test, against in wanted["checks"]:
                asked = {"approver": agreed, "within": within}.get(test)
                answers.append(
                    asked(data, path, against, approvals.get(gate["id"])) if asked
                    else checked(data, path, test, against)
                )
        answers.append(approval(approvals.get(gate["id"]), gate, folder, today))
        states = [state for state, _ in answers]
        state = ("not met" if False in states else "no evidence" if None in states else "attested")
        rows.append({
            "id": gate["id"], "title": gate["title"], "state": state,
            "approval_needed_from": gate.get("approvers"),
            "why": [text for good, text in answers if good is not True]
            or [text for _, text in answers],
        })
    attested = sum(1 for row in rows if row["state"] == "attested")
    # Nothing here can be confirmed, so nothing here is met: see the top of this file.
    return {"gates": rows, "met": 0, "attested": attested, "of": len(rows), "go": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read the evidence for each open gate.")
    parser.add_argument("folder")
    parser.add_argument("--json", metavar="FILE")
    parser.add_argument("--bind", metavar="GATE", help="Print what its approval must carry.")
    given = parser.parse_args(argv)
    if not Path(given.folder).is_dir():
        parser.error(f"{given.folder} is not a folder.")
    gates = json.loads(GATES.read_text(encoding="utf-8"))["gates"]
    if given.bind:
        gate = next((gate for gate in gates if gate["id"] == given.bind), None)
        if gate is None:
            parser.error(f"{given.bind} is not a gate.")
        print(json.dumps(binding(gate, given.folder), indent=1))
        return 0
    found = judge(gates, given.folder)
    if given.json:
        Path(given.json).write_text(json.dumps(found, indent=1), encoding="utf-8")
    for row in found["gates"]:
        print(f"{row['state']:<12} {row['id']:<4} {row['title']}")
        for text in row["why"]:
            print(f"{'':<18}{text}")
    print(
        f"{found['met']} of {found['of']} met, {found['attested']} attested but unconfirmed: no-go"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
