"""Write the connector x role x surface matrix (tracker A1) from the evidence JSON.

Reads revalidation/evidence/A-disclosure-matrix.json, written by
platform_core.tests.test_disclosure_matrix with REVALIDATION_EVIDENCE set, and
the sharing modes from platform_core.permissions. Prints Markdown.
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
data = json.loads((ROOT / "revalidation/evidence/A-disclosure-matrix.json").read_text("utf-8"))
rows = data["rows"]
people = list(dict.fromkeys(r["person"] for r in rows))
surfaces = list(dict.fromkeys(r["surface"] for r in rows))
states = list(dict.fromkeys(r["state"] for r in rows))
POSITIVE = {"tickets list", "source page", "source impact", "graph export", "keyword retrieval",
            "chat fetch_source tool", "MCP fetch_source"}
cell = defaultdict(list)
for r in rows:
    if r["may_open"]:
        # Only the listing and reading surfaces must show it; a home page or the
        # chat composer does not name a ticket whoever reads it.
        must = r["surface"] in POSITIVE
        mark = "shown" if r["shown"] else ("MISSING" if must else "not named here")
    else:
        mark = "LEAK" if r["shown"] else ("404" if r["status"] == 404 else "hidden")
    cell[(r["surface"], r["person"])].append(mark)

out = open(ROOT / "revalidation/A1-confidentiality-matrix.md", "w", encoding="utf-8")
out.write("# Source confidentiality matrix (generated)\n\n")
out.write(
    f"From `{Path('revalidation/evidence/A-disclosure-matrix.json')}`: {data['checks']} checks, "
    f"{data['denied_checks']} where the reader may not open KAN-1, "
    f"**{data['disclosures']} disclosures**, "
    f"{data['permitted_reads_missing']} permitted reads missing.\n\n"
)
out.write("States, in order: " + "; ".join(states) + ".\n\n")
out.write(
    "Each cell lists the outcome per state: `shown` (may open, shown), `hidden` (200, marker "
    "absent), `404` (not found), `not named here` (may open; the surface does not list tickets), "
    "`LEAK`, `MISSING` (a listing or reading surface failed to show a permitted record). "
    "Repeated outcomes are collapsed.\n\n")
out.write("| Surface | " + " | ".join(people) + " |\n|---|" + "---|" * len(people) + "\n")
for surface in surfaces:
    parts = []
    for person in people:
        marks = cell.get((surface, person), [])
        parts.append(", ".join(f"{m} x{marks.count(m)}" for m in dict.fromkeys(marks)) or "n/a")
    out.write(f"| {surface} | " + " | ".join(parts) + " |\n")

sys.path.insert(0, str(ROOT))
import os  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "digitalbrain.settings")
import django  # noqa: E402

django.setup()
from platform_core.connector_kinds import KINDS  # noqa: E402
from platform_core.permissions import SUPPORTED, why_not_restricted  # noqa: E402

out.write("\n## Connector kinds and the sharing modes they may use\n\n")
out.write("| Kind | Restricted (checked per member) | Every member (owner-approved, audited) | "
          "Unclassified |\n|---|---|---|---|\n")
for key in KINDS:
    restricted = "yes" if key in SUPPORTED else "no - " + why_not_restricted(key)
    out.write(f"| {key} | {restricted} | yes | refused before any call (`require_classified`) |\n")
