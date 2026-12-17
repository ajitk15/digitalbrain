"""Which of the gates that wait on people or an environment are met? (tracker H5, H6, P2, P5, P7)

    python revalidation/tools/gates.py <evidence folder> [--json FILE]
    python revalidation/tools/gates.py <evidence folder> --bind B9
    python revalidation/tools/gates.py <evidence folder> --package FILE
    python revalidation/tools/gates.py <evidence folder> --verify FILE
    python revalidation/tools/gates.py <evidence folder> --template F6

`revalidation/gates.json` says what each gate needs: figures in the JSON a named
tool writes, and the approval of each role in `approvers`, by different people.
The folder holds those files and an `approvals.json`: a gate's id, then one
approval or a list of them::

    {"B9": {"by": "...", "role": "data-owner", "on": "2027-01-15", "until": "2027-07-14",
            "decision": "approved", "criteria": "<digest>", "evidence": {}, "terms":
            {"maximum_revocation_delay": {"value": 24, "unit": "hours", "scope": "..."}}}}

`--bind` prints the digests an approval must carry: of the gate's criteria, of
each evidence file and of a policy. Change any of them and the approval was for
something else, so it stops counting. It stops after its `until` too, which is at
most `LONGEST_DAYS` after it was given.

Anybody may take a decision back, or refuse: another row, `declined`, `revoked`,
`withdrawn` or `rejected`. It stands until the same person approves on a later day.
A decision in any other word is not guessed at: the gate has no evidence until
somebody writes what was meant.

**attested** - every figure is there and good, and every role approved it, by
this file's word alone; **not met** - a figure is not good enough, or somebody
declined; **invalid evidence** - a figure that cannot be what it says (a share of 90,
a count below nothing, a digest that is not one), or two that contradict each other;
**no evidence** - anything else. `units` in the criteria say what each number is.
There is no "met" here, and never a "go": anybody who can write the folder can write
a name in it, and this tool cannot tell. Somebody has to confirm each approval with
the person named. It also cannot tell whether a figure is true, only that it has not
changed since.

`--package` writes what a release would be decided on - every criterion, digest,
policy version, approval and date - into one file, and prints that file's own
digest. The release owner records the digest where the organization already keeps
decisions (a change record, a signed document); `--verify` says whether the folder
is still what was packaged. The package holds an empty decision and a person's name
in it would change nothing: it is what is being decided on, never the decision.

`--template` prints an empty form of each file a gate reads. Left empty it is no evidence.
"""

import argparse
import functools
import hashlib
import itertools
import json
import math
import re
import subprocess
import sys
import unicodedata
from datetime import date
from pathlib import Path

GATES = Path(__file__).resolve().parents[1] / "gates.json"
MISSING = object()
#: An answer as false as the others, and neither of them: it cannot be what it says.
INVALID = ""
#: What a number can be. `units` in the criteria name one for each number asked for.
KINDS = {
    "count": (lambda held: isinstance(held, int) and held >= 0, "a whole number from 0"),
    "share": (lambda held: 0 <= held <= 1, "a share from 0 to 1"),
    "percent": (lambda held: 0 <= held <= 100, "a percentage from 0 to 100"),
    "amount": (lambda held: held >= 0, "0 or more"),
    "positive": (lambda held: held > 0, "over 0"),
}
#: How far a written share may be from its own counts: three decimal places.
ROUNDED = 0.0005
REFUSALS = {"declined", "revoked", "withdrawn", "rejected"}
#: The longest an approval may say it holds. A year is this tool's, not a policy of
#: anybody's: the release owner may ask for less.
LONGEST_DAYS = 365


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
    # A whole number of any size is one: asking whether it is finite is what overflows.
    return not isinstance(found, bool) and (
        isinstance(found, int) or isinstance(found, float) and math.isfinite(found))


@functools.cache
def units():
    return json.loads(GATES.read_text(encoding="utf-8")).get("units", {})


def impossible(data, path):
    """(None, why) when the number at `path` is missing, (INVALID, why) when it is not one
    of its kind, or None."""
    found = value(data, path)
    if found is MISSING:
        return None, f"{path} is not recorded"
    if not number(found):
        return INVALID, f"{path} is not a number to compare"
    good, wanted = KINDS.get(units().get(path), (lambda held: True, ""))
    return None if good(found) else (INVALID, f"{path} is {found}, and must be {wanted}")


def checked(data, path, test, wanted):
    """(True, False, INVALID, or None for no evidence, what to say about it).

    `phase:<name>.b` is asked of every phase of that name, and the worst answer
    is the answer: a run that held once in three has not held.
    """
    if path.startswith("phase:"):
        name, _, rest = path[6:].partition(".")
        rows = data.get("phases")
        rows = [row for row in rows if isinstance(row, dict) and row.get("phase") == name] \
            if isinstance(rows, list) else []
        answers = [checked(row, rest, test, wanted) for row in rows]
        for state in (False, INVALID, None):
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
    if test == "sha256":
        return hashed(found) or INVALID, f"{path} is not a SHA-256"
    if test == "sums":
        return sums(data, path, wanted)
    if test == "of":
        return share(data, path, *wanted)
    if test == "part":
        return part_of(data, path, *wanted)
    if test == "keys":
        return named_in(found, path, wanted)
    for asked in (path, *([wanted] if isinstance(wanted, str) else [])):
        if wrong := impossible(data, asked):
            return wrong
    if isinstance(wanted, str):
        wanted = value(data, wanted)
    good = found >= wanted if test == ">=" else found <= wanted
    return good, f"{path} is {found}, needs {test} {wanted}"


def hashed(found):
    """Whether this is a SHA-256: two files that both say nothing do not agree on anything."""
    return isinstance(found, str) and bool(re.fullmatch(r"[0-9a-f]{64}", found))


def first_wrong(data, paths):
    """Why one of these numbers cannot be read: what is impossible before what is missing."""
    wrong = [found for path in paths if (found := impossible(data, path))]
    return next((found for found in wrong if found[0] is INVALID), wrong[0] if wrong else None)


def part_of(data, hits, of, all_hits, all_of):
    """Whether these counts can be part of the others: 0 of 80 and 450 of 500 cannot both be.

    The rest is `all_of - of` questions, and its hits are between none and all of them.
    """
    if wrong := first_wrong(data, (hits, of, all_hits, all_of)):
        return wrong
    hit, asked, every, whole = (value(data, key) for key in (hits, of, all_hits, all_of))
    good = 0 <= hit <= asked and 0 <= every - hit <= whole - asked
    return good or INVALID, (
        f"{hits} is {hit} of {asked}, which leaves {every - hit} of the other {whole - asked}")


def named_in(found, path, names):
    """Whether what is listed at `path` is listed under these names and no others."""
    if not isinstance(found, dict):
        return INVALID, f"{path} must hold counts by name"
    others = sorted(set(found) - set(names))
    return not others or INVALID, (
        f"{path} counts {', '.join(others) or 'nothing else'}: it has only {', '.join(names)}")


def sums(data, path, total):
    """Whether the counts listed at `path` add up to the one at `total`."""
    if wrong := impossible(data, total):
        return wrong
    listed, whole = value(data, path), value(data, total)
    good, wanted = KINDS["count"]
    if not isinstance(listed, dict) or not all(number(n) and good(n) for n in listed.values()):
        return INVALID, f"{path} must hold counts, each {wanted}"
    return sum(listed.values()) == whole or INVALID, (
        f"{path} adds up to {sum(listed.values())}, and {total} is {whole}")


def share(data, path, part, whole, least=0):
    """Whether the share at `path` is what its two counts make it, and is at least `least`.

    The counts decide: 8,999 in 10,000 is written 0.9, and is under nine in ten.
    """
    if wrong := first_wrong(data, (path, part, whole)):
        return wrong
    held, hits, of = (value(data, key) for key in (path, part, whole))
    if not of or hits > of:
        return INVALID, f"{part} is {hits} of {of} {whole}"
    if abs(held - hits / of) > ROUNDED:
        return INVALID, f"{path} is {held}, and {hits} of {of} is {hits / of:.4f}"
    return hits / of >= least, f"{path} is {hits} of {of}, needs {least}"


def digest(path):
    """A file's SHA-256, the same whichever way its lines end, or None."""
    try:
        return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    except OSError:
        return None


def figures(gate):
    """Every path a gate reads in its evidence, without the phase it is of."""
    found = set()
    for row in gate.get("evidence", []):
        for path, test, wanted in row["checks"]:
            found.add(path.partition(".")[2] if path.startswith("phase:") else path)
            if test in (">=", "<=", "sums", "of", "part"):  # Also held against figures beside it.
                found |= {key for key in (wanted if isinstance(wanted, list) else [wanted])
                          if isinstance(key, str)}
    return sorted(found)


def criteria(gate):
    """What a gate asks for, as a digest: an approval of other criteria is not one of these."""
    asked = {key: gate.get(key) for key in ("id", "approvers", "evidence", "terms", "policy")}
    asked["units"] = {path: units()[path] for path in figures(gate) if path in units()}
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


def dated(given, key="on"):
    try:
        return date.fromisoformat(said(given, key))
    except ValueError:
        return None


def decision(given):
    return said(given, "decision").casefold()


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
    if decision(given) != "approved" or not all(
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
    until = dated(given, "until")
    if until is None:
        return "the approval does not say until when it holds"
    if not 0 <= (until - on).days <= LONGEST_DAYS:
        return f"the approval must end at most {LONGEST_DAYS} days after it was given"
    if today > until:
        return f"the approval ended on {until}"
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


def judged(rows, gate, folder, today):
    """Each row with why it does not count, or None where it does."""
    bound = binding(gate, folder)
    return [(row, problem(row, gate, bound, today)) for row in rows]


def counting(given, gate, folder, today):
    """The approvals that count, of what approvals.json holds for a gate."""
    rows = given if isinstance(given, list) else [given]
    rows = [row for row in rows if isinstance(row, dict)]
    return [row for row, why in judged(rows, gate, folder, today) if why is None]


def approval(given, gate, folder, today):
    """(True, False or None, what to say) for what approvals.json holds for one gate."""
    needed = gate.get("approvers")
    if not needed or not (gate["evidence"] or gate.get("terms") or gate.get("policy")):
        return None, "the gate does not say who approves it, or what"
    if given is MISSING:
        return None, "approvals.json cannot be read, or holds one name twice"
    if given is None:
        return None, f"nobody has approved it: needs {', '.join(needed)}"
    rows = given if isinstance(given, list) else [given]
    if not all(isinstance(row, dict) for row in rows):
        return None, "the approval is not written as one"
    problems = judged(rows, gate, folder, today)
    good = [row for row, why in problems if why is None]
    for row in rows:
        # A refusal stands until the same person approves on a later day, whoever they are.
        if decision(row) in REFUSALS and not any(
            same(row, other) and dated(row) and dated(other) > dated(row) for other in good
        ):
            return False, f"{decision(row)} by {said(row, 'by') or 'somebody unnamed'}"
    for row in rows:
        if decision(row) not in {"approved", *REFUSALS}:
            return None, (f"{said(row, 'by') or 'somebody unnamed'} decided something this "
                          "cannot read: approved, declined, revoked, withdrawn or rejected")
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

    A profile somebody else agreed is not the approver's own peak. `given` is only the
    approvals that count: one that lapsed agreed nothing.
    """
    named = value(data, path)
    if not isinstance(named, str) or not named.strip():
        return None, f"{path} names nobody"
    approvers = {person(row) for row in given if said(row, "role") == role} - {""}
    if not approvers:
        return None, f"nobody has approved it as {role}"
    return person({"by": named}) in approvers, f"{path} is {named}, not who approved it as {role}"


def other_file(other, folder):
    """What another evidence file holds, and the path asked for in it: `file.json:a.b`."""
    name, _, key = other.partition(":")
    return read(Path(folder) / name) or {}, key, name


def same_as(data, path, other, folder):
    """Whether the digest at `path` is the one another evidence file holds.

    A model measured on other questions than the ones reviewed was measured on nothing.
    """
    beside, key, name = other_file(other, folder)
    here, there = value(data, path), value(beside, key)
    if here is MISSING or there is MISSING:
        return None, f"{path} and the {key} of {name} are not both recorded"
    if not hashed(here) or not hashed(there):
        return INVALID, f"{path} and the {key} of {name} must each be a SHA-256"
    return here == there, f"{path} is not the {key} of {name}"


def equals(data, path, other, folder):
    """Whether the number at `path` is the one another evidence file holds: they are said to
    be about one thing, so two numbers for it are not evidence of either."""
    beside, key, name = other_file(other, folder)
    for held, asked in ((data, path), (beside, key)):
        if wrong := impossible(held, asked):
            return wrong
    here, there = value(data, path), value(beside, key)
    return here == there or INVALID, f"{path} is {here}, and the {key} of {name} is {there}"


def within(data, path, term, given):
    """Whether the figure at `path` is no more than what was agreed as `term`.

    A delay agreed at 24 hours is not met by a deployment that allows 72.
    """
    if wrong := impossible(data, path):
        return wrong
    found = value(data, path)
    rows = given if isinstance(given, list) else [given]
    agreed = [
        row["terms"][term]["value"] for row in rows
        if isinstance(row, dict) and isinstance(row.get("terms"), dict)
        and isinstance(row["terms"].get(term), dict) and number(row["terms"][term].get("value"))
    ]
    if not agreed:
        return None, f"nobody has agreed a {term}"
    return found <= min(agreed), f"{path} is {found}, and {min(agreed)} was agreed"


def person(row):
    """A name as it reads: one person typed two ways is not two people."""
    read_as = unicodedata.normalize("NFKC", said(row, "by"))
    seen = "".join(c for c in read_as if unicodedata.category(c) != "Cf")
    return " ".join(seen.casefold().split())


def same(one, other):
    return bool(person(one)) and person(one) == person(other)


def once(pairs):
    """JSON keeps the last of two keys of one name, so a refusal could hide above it."""
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("One name twice.")
    return dict(pairs)


def read(path):
    try:
        found = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=once)
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def judge(gates, folder, today=None):
    today = today or date.today()
    folder = Path(folder)
    approvals = read(folder / "approvals.json")
    rows = []
    for gate in gates:
        answers = []
        if approvals is not None:
            given = approvals.get(gate["id"])
        else:
            given = MISSING if (folder / "approvals.json").exists() else None
        for wanted in gate["evidence"]:
            data = read(folder / wanted["file"])
            if data is None:
                answers.append(
                    (INVALID, f"{wanted['file']} cannot be read, or holds one name twice")
                    if (folder / wanted["file"]).exists()
                    else (None, f"{wanted['file']} is not here: {wanted['tool']}"))
                continue
            for path, test, against in wanted["checks"]:
                if test == "approver":
                    answers.append(
                        agreed(data, path, against, counting(given, gate, folder, today)))
                elif test == "within":
                    answers.append(within(data, path, against, given))
                elif test == "same":
                    answers.append(same_as(data, path, against, folder))
                elif test == "equals":
                    answers.append(equals(data, path, against, folder))
                else:
                    answers.append(checked(data, path, test, against))
        answers.append(approval(given, gate, folder, today))
        states = [state for state, _ in answers]
        state = ("not met" if False in states else "invalid evidence" if INVALID in states
                 else "no evidence" if None in states else "attested")
        rows.append({
            "id": gate["id"], "title": gate["title"], "state": state,
            "approval_needed_from": gate.get("approvers"),
            "why": [text for good, text in answers if good is not True]
            or [text for _, text in answers],
        })
    attested = sum(1 for row in rows if row["state"] == "attested")
    # Nothing here can be confirmed, so nothing here is met: see the top of this file.
    return {"gates": rows, "met": 0, "attested": attested, "of": len(rows), "go": False}


def revisions(gate, folder):
    """The commits a gate's evidence was recorded at, where it says."""
    found = (read(Path(folder) / row["file"]) or {} for row in gate["evidence"])
    return sorted({row["revision"] for row in found if isinstance(row.get("revision"), str)})


def packaged(gates, folder, today=None):
    """What a release would be decided on, for the person who decides it."""
    folder = Path(folder)
    today = today or date.today()
    states = {row["id"]: row for row in judge(gates, folder, today)["gates"]}
    approvals = read(folder / "approvals.json") or {}
    rows = []
    for gate in gates:
        given = approvals.get(gate["id"]) or []
        bound = binding(gate, folder)
        rows.append({
            "id": gate["id"], "title": gate["title"], "state": states[gate["id"]]["state"],
            "why": states[gate["id"]]["why"], "asks": {
                key: gate[key] for key in ("evidence", "terms", "policy", "approvers")
                if key in gate},
            "criteria": bound["criteria"], "evidence": bound["evidence"],
            "policy": bound.get("policy"), "recorded_at": revisions(gate, folder),
            "approvals": given if isinstance(given, list) else [given],
        })
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=GATES.parent, capture_output=True,
                            text=True, check=False).stdout.strip()
    return {
        "what": "What a release of Digital Brain would be decided on. This is not a decision.",
        "packaged_on": today.isoformat(), "criteria_revision": commit,
        "criteria_file": digest(GATES), "gates": rows,
        "authorization": {
            "decision": None, "release_owner": None, "recorded_in": None,
            "how": "The release owner confirms each approval with the person named, then records "
                   "this file's SHA-256 and the decision in the organization's own approval "
                   "system. Filling these in here authorizes nothing.",
        },
    }


def differences(gates, folder, package):
    """What is no longer as it was packaged: criteria, evidence, policy or approvals."""
    now = {row["id"]: row for row in packaged(gates, folder)["gates"]}
    then = {row.get("id"): row for row in package.get("gates", []) if isinstance(row, dict)}
    found = [f"{pk}: the gate is not in both" for pk in sorted({*now} ^ {*then}, key=str)]
    for pk in (pk for pk in now if pk in then):
        was, is_now = then[pk], now[pk]
        files = {**(was.get("evidence") or {}), **is_now["evidence"]}
        found += [f"{pk}: {name}" for name in files
                  if (was.get("evidence") or {}).get(name) != is_now["evidence"].get(name)]
        found += [f"{pk}: {key}" for key in ("criteria", "policy", "approvals", "state")
                  if was.get(key) != is_now[key]]
    return found


def template(gate):
    """Each file a gate reads, with nothing filled in: what is left empty is no evidence."""
    forms = {}
    for row in gate["evidence"]:
        form = forms.setdefault(row["file"], {})
        for path in figures({"evidence": [{"checks": [
                check for check in row["checks"] if not check[0].startswith("phase:")]}]}):
            place, *above = path.split(".")[::-1]
            held = form
            for part in above[::-1]:
                held[part] = held.get(part) or {}  # A list of counts, then one of them.
                held = held[part]
            held.setdefault(place, None)
        phases = {}
        for path, _, _ in row["checks"]:
            if path.startswith("phase:"):
                name, _, key = path[6:].partition(".")
                phases.setdefault(name, {"phase": name})[key] = None
        if phases:
            form["phases"] = list(phases.values())
    return forms


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read the evidence for each open gate.")
    parser.add_argument("folder")
    parser.add_argument("--json", metavar="FILE")
    parser.add_argument("--bind", metavar="GATE", help="Print what its approval must carry.")
    parser.add_argument("--package", metavar="FILE",
                        help="Write what a release would be decided on, and print its digest.")
    parser.add_argument("--verify", metavar="FILE",
                        help="Say whether the folder is still what that package holds.")
    parser.add_argument("--template", metavar="GATE",
                        help="Print an empty form of each file this gate reads.")
    given = parser.parse_args(argv)
    if not Path(given.folder).is_dir():
        parser.error(f"{given.folder} is not a folder.")
    gates = json.loads(GATES.read_text(encoding="utf-8"))["gates"]
    if asked := given.bind or given.template:
        gate = next((gate for gate in gates if gate["id"] == asked), None)
        if gate is None:
            parser.error(f"{asked} is not a gate.")
        print(json.dumps(
            binding(gate, given.folder) if given.bind else template(gate), indent=1))
        return 0
    if given.verify:
        package = read(Path(given.verify))
        if package is None:
            parser.error(f"{given.verify} is not a package.")
        changed = differences(gates, given.folder, package)
        print("\n".join(changed) or "The folder is what was packaged.")
        print(f"package sha256 {digest(given.verify)}: compare it with the one the release "
              "owner recorded. This is not an approval: no-go")
        return 1
    found = judge(gates, given.folder)
    if given.package:
        Path(given.package).write_text(
            json.dumps(packaged(gates, given.folder), indent=1), encoding="utf-8")
        print(f"package sha256 {digest(given.package)}")
    if given.json:
        Path(given.json).write_text(json.dumps(found, indent=1), encoding="utf-8")
    for row in found["gates"]:
        print(f"{row['state']:<16} {row['id']:<4} {row['title']}")
        for text in row["why"]:
            print(f"{'':<22}{text}")
    print(
        f"{found['met']} of {found['of']} met, {found['attested']} attested but unconfirmed: no-go"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
