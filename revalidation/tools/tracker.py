"""Set one tracker row's Status, Tests, Evidence and Remaining columns.

    python revalidation/tools/tracker.py ID STATUS "tests" "evidence" "remaining"
"""
import sys
from pathlib import Path

path = Path(__file__).resolve().parents[2] / "REVALIDATION_TRACKER.md"
row_id, status, tests, evidence, remaining = sys.argv[1:6]
lines = path.read_text(encoding="utf-8").splitlines()
for i, line in enumerate(lines):
    if line.startswith(f"| {row_id} |"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        # ID, section, expected, priority, baseline, owner, status, tests, evidence, remaining
        assert len(cells) == 10, (row_id, len(cells))
        cells[6:10] = [status, tests, evidence, remaining]
        lines[i] = "| " + " | ".join(cells) + " |"
        break
else:
    sys.exit(f"no row {row_id}")
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
