"""An evaluation dataset that can grow to hundreds of reviewed questions (tracker F2).

The benchmark questions (`BenchmarkQuestion`) are an owner's short list for
release checks. A dataset meant to say how good retrieval is needs more: who
wrote and who reviewed each question, a frozen held-out split that tuning never
reads, a domain to report by, and checks that the same question is not counted
twice or leaked from held-out into development.

A dataset is one JSON file::

    {"name": "carepath", "version": 3, "items": [
      {"id": "cp-001", "question": "...", "expected": ["KAN-4"],
       "domain": "privacy", "split": "dev",
       "author": "...", "review": {"state": "reviewed", "reviewer": "...",
                                    "reviewed_at": "2026-12-01"}}]}

`expected` names sources the way the benchmark does (`benchmark.matches`: a
title or source substring). Only `reviewed` items count towards a reported
score unless asked otherwise, and every figure carries its denominator. Scoring
goes through `benchmark.score` - the ranking and verification an answer uses -
so it calls no model and costs nothing. Nothing here writes to the database.
"""

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

SPLITS = ("dev", "heldout")
REVIEW_STATES = ("draft", "reviewed", "rejected")
#: The share of items a split assignment puts in held-out, when an item has none.
HELDOUT_SHARE = 0.2
REQUIRED = ("id", "question", "expected", "domain", "review")


@dataclass
class Report:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)

    @property
    def ok(self):
        return not self.errors


def normalised(question):
    """The question as compared for duplicates: case, punctuation and spacing folded."""
    return " ".join(re.findall(r"[a-z0-9]+", question.casefold()))


def split_for(item_id):
    """A stable split for an item that has none: the same id always lands the same way."""
    bucket = int(hashlib.sha256(item_id.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "heldout" if bucket < HELDOUT_SHARE else "dev"


def load(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for item in data.get("items", []):
        item.setdefault("split", split_for(str(item.get("id", ""))))
    return data


def check(data):
    """Everything wrong with a dataset, and its counts. Never raises on content."""
    report = Report()
    if not isinstance(data.get("version"), int):
        report.errors.append("version must be an integer")
    items = data.get("items")
    if not isinstance(items, list) or not items:
        report.errors.append("items must be a non-empty list")
        return report
    ids = Counter(str(item.get("id")) for item in items)
    for item_id, count in ids.items():
        if count > 1:
            report.errors.append(f"id {item_id} is used {count} times")
    by_text = defaultdict(list)
    for position, item in enumerate(items, 1):
        where = f"item {position} ({item.get('id', '?')})"
        missing = [key for key in REQUIRED if key not in item]
        if missing:
            report.errors.append(f"{where}: missing {', '.join(missing)}")
            continue
        if not isinstance(item["expected"], list) or not all(
            isinstance(e, str) and e.strip() for e in item["expected"]
        ):
            report.errors.append(f"{where}: expected must be a list of source names")
        if item.get("split") not in SPLITS:
            report.errors.append(f"{where}: split must be one of {SPLITS}")
        review = item["review"] if isinstance(item["review"], dict) else {}
        state = review.get("state")
        if state not in REVIEW_STATES:
            report.errors.append(f"{where}: review.state must be one of {REVIEW_STATES}")
        if state == "reviewed":
            if not review.get("reviewer"):
                report.errors.append(f"{where}: a reviewed item names its reviewer")
            elif review.get("reviewer") == item.get("author"):
                report.errors.append(f"{where}: reviewed by its own author")
        by_text[normalised(item["question"])].append(item)
    for same in by_text.values():
        if len(same) > 1:
            splits = {item.get("split") for item in same}
            names = ", ".join(str(item.get("id")) for item in same)
            if len(splits) > 1:
                report.errors.append(
                    f"held-out leak: the same question is in dev and held-out ({names})"
                )
            else:
                report.warnings.append(f"duplicate question ({names})")
    states = Counter(
        item.get("review", {}).get("state")
        for item in items
        if isinstance(item.get("review"), dict)
    )
    report.counts = {
        "items": len(items),
        "by_split": dict(Counter(item.get("split") for item in items)),
        "by_review_state": dict(states),
        "by_domain": dict(Counter(item.get("domain") for item in items)),
        "reviewed": states.get("reviewed", 0),
    }
    return report


@dataclass
class Asked:
    """What `benchmark.score` reads from a question."""

    question: str
    expected: str


def score(app, revision, data, split="dev", reviewed_only=True):
    """Found / in the top three / MRR, overall and per domain, with denominators.

    An item with several acceptable sources is found at the best rank any of
    them reached. Rejected items are never scored; drafts only when asked.
    """
    from .benchmark import score as rank

    chosen = [
        item
        for item in data["items"]
        if item.get("split") == split
        and item["review"].get("state") != "rejected"
        and (item["review"].get("state") == "reviewed" or not reviewed_only)
    ]
    asked = [Asked(item["question"], expected) for item in chosen for expected in item["expected"]]
    outcomes = iter(rank(app, revision, asked)) if asked else iter(())
    rows = []
    for item in chosen:
        ranks = [next(outcomes)["rank"] for _ in item["expected"]]
        found = [r for r in ranks if r is not None]
        rows.append(
            {"id": item["id"], "domain": item["domain"], "rank": min(found) if found else None}
        )

    def figures(selected):
        total = len(selected)
        found = [row["rank"] for row in selected if row["rank"] is not None]
        return {
            "questions": total,
            "found": len(found),
            "top3": sum(1 for r in found if r <= 3),
            "mrr": round(sum(1 / r for r in found) / total, 3) if total else None,
        }

    domains = sorted({row["domain"] for row in rows})
    return {
        "split": split,
        "reviewed_only": reviewed_only,
        "overall": figures(rows),
        "by_domain": {
            domain: figures([r for r in rows if r["domain"] == domain]) for domain in domains
        },
        "misses": [row["id"] for row in rows if row["rank"] is None],
        "rows": rows,
    }
