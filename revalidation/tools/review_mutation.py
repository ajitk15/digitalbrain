"""Take each guard out of the review rules in turn: does a test notice? (tracker F8)

    .venv/Scripts/python.exe revalidation/tools/review_mutation.py [--json FILE]

Works on a copy of this checkout in a temporary folder, so a run that is stopped leaves
nothing changed here. A guard whose removal no test notices is one nobody would miss.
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
INTEGRITY = "platform_core.tests.test_review_integrity."
#: Quickest first: the second needs a database, and is asked only where the first noticed nothing.
TESTS = (
    tuple(INTEGRITY + name for name in (
        "SuppliedRegressionTests", "StaleSheetTests", "UnboundSheetTests",
        "ConcurrentReviewerTests", "KeptDecisionTests", "AnyOrderTests")),
    (INTEGRITY + "HeldOutScoreTests", "platform_core.tests.test_eval_dataset"),
)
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
        '            if row.get("of") == now\n            and who', "            if who"),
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
        "    if past := [row for place", "    if False and [row for place"),
    "only what holds is scored": (
        'standing(item) in (("reviewed",)', 'item["review"].get("state") in (("reviewed",)'),
    "a question written twice is counted once": (
        "reviewed = once(", "reviewed = list("),
    "a question written twice is scored once": (
        "chosen = once(\n", "chosen = list(\n"),
    "a name counts whatever its case and spacing": (
        '" ".join(seen.casefold().split())', "seen"),
    "a name is one name however it is stored": (
        'unicodedata.normalize("NFKC", str(name or ""))', 'str(name or "")'),
}


def tested(checkout):
    """The tests that failed, of the first group where any did."""
    for names in TESTS:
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
        whole = (checkout / MODULE).read_text(encoding="utf-8")
        if failed := tested(checkout):
            sys.exit(f"The tests fail with nothing taken out: {', '.join(failed)}")
        for guard, (code, without) in GUARDS.items():
            if whole.count(code) != 1:
                sys.exit(f"{guard}: its code is there {whole.count(code)} times, not once.")
            (checkout / MODULE).write_text(whole.replace(code, without), encoding="utf-8")
            failed = tested(checkout)
            rows.append({"guard": guard, "noticed": bool(failed), "by": failed})
            print(f"{'noticed' if failed else 'MISSED':<8} {guard} ({len(failed)} tests)",
                  flush=True)
    missed = [row["guard"] for row in rows if not row["noticed"]]
    print(f"{len(rows) - len(missed)} of {len(rows)} noticed")
    if given.json:
        Path(given.json).write_text(
            json.dumps({"guards": len(rows), "noticed": len(rows) - len(missed), "rows": rows},
                       indent=1) + "\n", encoding="utf-8")
    return bool(missed)


if __name__ == "__main__":
    sys.exit(main())
