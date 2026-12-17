"""Take each guard out of the review and evidence rules in turn: does a test notice?

    .venv/Scripts/python.exe revalidation/tools/review_mutation.py [--json FILE]

Works on a copy of this checkout in a temporary folder, so a run that is stopped leaves
nothing changed here. A guard whose removal no test notices is one nobody would miss.
Tracker F8 and F10 (the dataset), P7 (the gates).
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE = "platform_core/eval_dataset.py"
GATES = "revalidation/tools/gates.py"
INTEGRITY = "platform_core.tests.test_review_integrity."
#: Quickest first: each group is asked only where the one before it noticed nothing.
TESTS = (
    tuple(INTEGRITY + name for name in (
        "SuppliedRegressionTests", "StaleSheetTests", "UnboundSheetTests",
        "ConcurrentReviewerTests", "KeptDecisionTests", "AnyOrderTests")),
    tuple("platform_core.tests.test_eval_dataset." + name for name in (
        "OneCountTests", "ScriptTests", "LabelTests", "ReviewerTests")),
    (INTEGRITY + "HeldOutScoreTests", "platform_core.tests.test_eval_dataset"),
)
GATE_TESTS = (tuple("platform_core.tests.test_open_gates." + name for name in (
    "EvidenceTests", "GatesTests", "ApprovalTests")),)
#: What each guard is, the code that is it, and the code without it.
GUARDS = {
    "an old version of the question is refused": (
        '        (2, "it has changed since this sheet was exported"),\n', ""),
    "another dataset's sheet is refused": (
        '        (1, "this sheet is of another dataset"),\n', ""),
    "somebody else's sheet is refused": (
        '        (3, "this sheet was exported for somebody else"),\n', ""),
    "edited cells are refused": ("    if edited:\n", "    if False:\n"),
    "the expected source is part of a version": ('item.get("expected"), ', ""),
    "the domain is part of a version": ('item.get("domain"),\n', "\n"),
    "the question is part of a version": ('item.get("question"), ', ""),
    "the author is part of a version": ('        item.get("author", ""), ', "        "),
    "the split is part of a version": (
        'item.get("split") or split_for(str(item.get("id", ""))), changes', "changes"),
    "a change made and undone is part of a version": (", changes,\n", ",\n"),
    "a kept decision is held to its version": (
        '              if row.get("of") == now\n              and who', "              if who"),
    "a decision says which version it was of": (
        '"at": today, "of": revision(item)}', '"at": today}'),
    "two decisions in one sheet are refused": (
        "        elif times[item_id] > 1:\n", "        elif False:\n"),
    "a change that changes nothing is refused": (
        '        elif decision == "change" and (\n', "        elif False and (\n"),
    "a rejection needs a decision that holds": (
        'SETTLED = {"reviewed": "accept", "rejected": "reject"}',
        'SETTLED = {"reviewed": "accept"}'),
    "a decision replaced is kept as history": (
        "    if past := [row for at", "    if False and [row for at"),
    "only what holds is counted and scored": (
        "    given = [row for row in rows if standing(row) == state and not blank(row)]\n",
        '    given = [row for row in rows if row["review"].get("state") == state]\n'),
    "a question in both halves counts for neither": (
        ' or len({row["split"] for row in rows}) > 1', ""),
    "a question with two answers counts for neither": (
        "or ambiguous(rows, state) ", ""),
    "an answer somebody rejected is not also accepted": (
        "len(given) > 1 or bool(given & refused)", "len(given) > 1"),
    "two accepted answers are ambiguous": (
        "len(given) > 1 or bool(given & refused)", "bool(given & refused)"),
    "an ambiguous question is an error": (
        "        elif ambiguous(same):\n", "        elif False:\n"),
    "an answer is the same however it is typed": (
        'frozenset(who(name) for name in item["expected"]), who(item["domain"])',
        'frozenset(item["expected"]), item["domain"]'),
    "which row stands for a question does not depend on order": (
        'return min(given, key=lambda row: str(row["id"]))', "return given[0]"),
    "the check gives the one count": (
        '        **tally(good),\n', '        **tally(good), "reviewed": len(good),\n'),
    "a vowel sign is part of a word": (
        'or unicodedata.category(char) in ("Mn", "Mc") and read[-1:] > [" "]', ""),
    "a mark on no letter is not one": (' and read[-1:] > [" "]', ""),
    "a text stored two ways is one text": (
        '        text = unicodedata.normalize("NFKD", text.casefold())\n',
        "        text = text.casefold()\n"),
    "what nobody sees is not compared": (" if not unseen(c))\n    for", ")\n    for"),
    "a source needs letters to be found by": (
        "len(label.strip()) >= LABEL_LENGTH and bool(normalised(label))",
        "len(label.strip()) >= LABEL_LENGTH"),
    "a source needs more than two characters": (
        "len(label.strip()) >= LABEL_LENGTH and bool(normalised(label))",
        "bool(normalised(label))"),
    "every source of a question is one": (
        'item["expected"] and all(usable(name)', 'item["expected"] and any(usable(name)'),
    "a question with no source cannot be accepted": (
        '        elif decision == "accept" and (gaps := blank(item)):\n',
        '        elif False and (gaps := blank(item)):\n'),
    "an acceptance of nothing does not hold": (
        '            if rows[at].get("decision") != "accept" or not blank(item)}',
        "            }"),
    "a change names a source": ("            all(map(usable, new)) and", "            True and"),
    "a question written down names its source": (
        "             expected and all(map(usable, expected))),\n", "             True),\n"),
    "a blank author is an error": (
        '        "author": who(item.get("author")),', '        "author": True,'),
    "a blank domain is an error": (
        '        "domain": normalised(item["domain"]),', '        "domain": True,'),
    "a record that is not a question is not read": (
        "    return [item for item in items if not broken(item)] if",
        "    return [item for item in items if isinstance(item, dict)] if"),
    "a value that is only false is not an empty cell": (
        "    return held is None or isinstance(held, str)\n",
        "    return isinstance(held or '', str)\n"),
    "true is not an id": ('isinstance(item["id"], bool) or ', ""),
    "a kept decision is read only if it can be": (
        "    return wrong + [(key, said) for key in (\"reviews\", \"superseded\")\n"
        "                    if (said := history(item, key))]", "    return wrong"),
    "who reviewed it is text": (
        '    elif odd := [key for key in ("reviewer", "reviewed_at") '
        'if not is_text(review.get(key))]:\n'
        '        wrong.append(("review", f"review.{odd[0]} must be text"))\n', ""),
    "a dataset's own name is text": (
        '    found += [fault(key, f"{key} must be text") for key in ("name", "dataset_id")\n'
        "              if not is_text(data.get(key))]\n", ""),
    "an error says which field it is about": ('        "field": key,\n', '        "field": "",\n'),
    "a cell past the last column is refused in a review": (
        '        elif spilled(row):\n', "        elif False:\n"),
    "a cell past the last column is refused in a question": (
        '        if spilled(row):\n', "        if False:\n"),
    "a reviewer is somebody a counted question rests on": (
        "for item in reviewed(items) for name in decisions(item))",
        "for item in items for name in decisions(item))"),
    "a name counts whatever its case and spacing": (
        '" ".join(seen.casefold().split())', "seen"),
    "a name is one name however it is stored": (
        'unicodedata.normalize("NFKC", str(name or ""))', 'str(name or "")'),
}
GATE_GUARDS = {
    "two digests of nothing do not agree": (
        "    if not hashed(here) or not hashed(there):\n", "    if False:\n"),
    "a digest is a whole one": (
        'isinstance(found, str) and bool(re.fullmatch(r"[0-9a-f]{64}", found))',
        'isinstance(found, str) and bool(re.match(r"[0-9a-f]{63}", found))'),
    "a number is one of its kind": (
        'KINDS.get(units().get(path), (lambda held: True, ""))', '(lambda held: True, "")'),
    "a share ends at one": ("lambda held: 0 <= held <= 1,", "lambda held: 0 <= held,"),
    "a share is not below nothing": ("lambda held: 0 <= held <= 1,", "lambda held: held <= 1,"),
    "a count is whole": ("isinstance(held, int) and held >= 0", "held >= 0"),
    "a count is not below nothing": ("isinstance(held, int) and held >= 0",
                                     "isinstance(held, int)"),
    "an amount is not below nothing": (
        '"amount": (lambda held: held >= 0,', '"amount": (lambda held: True,'),
    "true is not a number": ("not isinstance(found, bool) and (", "("),
    "infinity is not a number": ("and math.isfinite(found)", ""),
    "what is missing is not invalid": (
        '    if found is MISSING:\n        return None, f"{path} is not recorded"\n'
        "    if not number", "    if not number"),
    "invalid evidence is said to be": (
        '"invalid evidence" if INVALID in states', '"no evidence" if INVALID in states'),
    "a file that cannot be read is not a missing one": (
        'if (folder / wanted["file"]).exists()', "if False"),
    "a share is what its counts make it": (
        "    if abs(held - hits / of) > ROUNDED:\n", "    if False:\n"),
    "the counts decide, not the rounded share": (
        "return hits / of >= least,", "return held >= least,"),
    "no more are right than were asked": ("if not of or hits > of:", "if not of:"),
    "both files give one count": ("return here == there or INVALID,", "return True,"),
    "no more are right in part than at all": ("0 <= every - hit <=", "every - hit <="),
    "no more are left right than are left": (" <= whole - asked\n", "\n"),
    "no more of a part are right than it has": ("0 <= hit <= asked and ", ""),
    "only the halves a dataset has are counted": (
        "    return not others or INVALID, (", "    return True, ("),
    "what is impossible is said before what is missing": (
        "    return next((found for found in wrong if found[0] is INVALID), "
        "wrong[0] if wrong else None)", "    return wrong[0] if wrong else None"),
    "the halves add up": ("sum(listed.values()) == whole or INVALID", "True"),
    "what is enforced is a number that can be": (
        "    if wrong := impossible(data, path):\n        return wrong\n"
        "    found = value(data, path)\n    rows", "    found = value(data, path)\n    rows"),
    "an approval is of the units too": (
        '    asked["units"] = {path: units()[path] for path in figures(gate) if path in units()}\n',
        ""),
}


def tested(checkout, tests):
    """The tests that failed, of the first group where any did."""
    for names in tests:
        ran = subprocess.run(
            [sys.executable, "manage.py", "test", *names], cwd=checkout,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", check=False)
        said = ran.stdout + ran.stderr
        failed = sorted({line.split()[1] for line in said.splitlines()
                         if line.startswith(("FAIL: ", "ERROR: "))})
        if ran.returncode and not failed:  # It broke, which is not a test noticing.
            sys.exit(f"The tests did not run:\n{said[-2000:]}")
        if failed:
            return failed
    return []


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", metavar="FILE")
    given = parser.parse_args()
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        checkout = Path(folder) / "checkout"
        tracked = subprocess.run(["git", "ls-files", "-z", "--cached", "--others",
                                  "--exclude-standard"], cwd=ROOT, capture_output=True,
                                 check=True).stdout.decode().split("\0")
        for name in filter(None, tracked):
            if name.startswith(("documentation/", "outputs/", ".claude/", "design/")):
                continue
            (checkout / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, checkout / name)
        shutil.copyfile(ROOT / "config/local.toml", checkout / "config/local.toml")
        for module, tests, guards in (
            (GATES, GATE_TESTS, GATE_GUARDS), (MODULE, TESTS, GUARDS),
        ):
            whole = (checkout / module).read_text(encoding="utf-8")
            if failed := tested(checkout, tests):
                sys.exit(f"The tests fail with nothing taken out: {', '.join(failed)}")
            for guard, (code, without) in guards.items():
                if whole.count(code) != 1:
                    sys.exit(f"{guard}: its code is there {whole.count(code)} times, not once.")
                (checkout / module).write_text(whole.replace(code, without), encoding="utf-8")
                failed = tested(checkout, tests)
                rows.append({"guard": guard, "in": module, "noticed": bool(failed), "by": failed})
                print(f"{'noticed' if failed else 'MISSED':<8} {guard} ({len(failed)} tests)",
                      flush=True)
            (checkout / module).write_text(whole, encoding="utf-8")
    missed = [row["guard"] for row in rows if not row["noticed"]]
    print(f"{len(rows) - len(missed)} of {len(rows)} noticed")
    if given.json:
        Path(given.json).write_text(
            json.dumps({"guards": len(rows), "noticed": len(rows) - len(missed), "rows": rows},
                       indent=1) + "\n", encoding="utf-8")
    return bool(missed)


if __name__ == "__main__":
    sys.exit(main())
