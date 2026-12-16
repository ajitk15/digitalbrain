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

**Writing and reviewing happen in a spreadsheet** (tracker F3). `add_questions` reads
the rows somebody wrote - question, expected, domain - as drafts of theirs, and
refuses one already asked or worded almost as another. `sheet` writes the items a
person has not decided; they fill in `decision` - accept, change or reject - and
`apply_reviews` reads it back. Nobody reviews a question they wrote, a `change`
makes the reviewer its author and so waits for somebody else, and two people who
disagree leave it a draft until it is settled. `progress` counts towards the
target and never counts a draft, nor anything `check` finds wrong: a file edited by
hand to say "reviewed" holds no decision, and a person is the same person however
their name is spaced or capitalised (tracker F8). It names the dataset it counted by
digest, so an approval of the count is of that dataset.

**A share says how sure it is** (`share`). Sixteen questions cannot tell 90% from
75%, so each carries its 95% interval and whether that decides anything against
`TOP_THREE`. Two questions that ask the same thing in other words, one on each side
of the split, are pointed out: confirming on one what was tuned on the other
confirms nothing.
"""

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

SPLITS = ("dev", "heldout")
REVIEW_STATES = ("draft", "reviewed", "rejected")
#: The share of items a split assignment puts in held-out, when an item has none.
HELDOUT_SHARE = 0.2
#: Reviewed questions wanted before a score is called a measurement (F3).
TARGET = 500
#: The share of questions whose right source should be among the first three (F6).
TOP_THREE = 0.9
#: How much of their words two questions share before somebody should read both.
ALIKE = 0.75
#: What a reviewer may write in the sheet's decision column.
DECISIONS = ("accept", "change", "reject")
SHEET = ("id", "question", "expected", "domain", "author", "decision", "new_expected",
         "new_domain", "note")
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


def who(name):
    """A name as people compare them."""
    return " ".join(str(name or "").casefold().split())


def digest(data):
    """What this dataset says, whichever way its file is laid out."""
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def named(data):
    return {"name": data.get("name", ""), "version": data.get("version"),
            "sha256": digest(data)}


def words(question):
    from .ranking import terms

    return set(terms(str(question)))


def near(left, right):
    return bool(left and right) and len(left & right) / len(left | right) >= ALIKE


def alike(items):
    """Pairs of questions that share most of their words, and may ask the same thing."""
    read = [(item, words(item.get("question", ""))) for item in items if isinstance(item, dict)]
    return [
        (one, other)
        for n, (one, left) in enumerate(read)
        for other, right in read[n + 1:]
        if near(left, right) and normalised(one["question"]) != normalised(other["question"])
    ]


def undecided(item):
    """Why an item that says it is reviewed is not, or None."""
    review = item["review"]
    if not review.get("reviewer"):
        return "a reviewed item names its reviewer"
    if who(review["reviewer"]) == who(item.get("author")):
        return "reviewed by its own author"
    said = {name: decision for name, decision in decisions(item).items()
            if name != who(item.get("author"))}
    if said.get(who(review["reviewer"])) != "accept":
        return "says it is reviewed, but nobody's decision is kept"
    if set(said.values()) != {"accept"}:
        return "says it is reviewed, but its reviewers disagree"
    return None


def share(hits, of, target=TOP_THREE):
    """A share, its 95% Wilson interval, and whether that decides it against `target`."""
    if not of:
        return {"share": None, "interval": None, "against_target": "too few to say"}
    z, rate = 1.96, hits / of
    middle = (rate + z * z / (2 * of)) / (1 + z * z / of)
    half = z * math.sqrt(rate * (1 - rate) / of + z * z / (4 * of * of)) / (1 + z * z / of)
    low, high = max(0, middle - half), min(1, middle + half)
    return {
        "share": round(rate, 3), "interval": [round(low, 3), round(high, 3)],
        "against_target": "reached" if low >= target else "below" if high < target
        else "too few to say",
    }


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
        if state == "reviewed" and (wrong := undecided(item)):
            report.errors.append(f"{where}: {wrong}")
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
    for one, other in alike([same[0] for same in by_text.values()]):
        report.warnings.append(
            f"{one['id']} ({one.get('split')}) and {other['id']} ({other.get('split')}) may ask "
            "the same thing"
            + (": one is held out" if one.get("split") != other.get("split") else "")
        )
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


def decisions(item):
    """Each reviewer's latest decision on an item as it now reads, by name."""
    return {who(row["reviewer"]): row["decision"] for row in item.get("reviews", [])}


def sheet(data, reviewer=""):
    """Rows for a reviewer: what is not settled, what they wrote or decided left out."""
    rows = []
    for item in data["items"]:
        if item["review"].get("state") != "draft":
            continue
        if reviewer and (who(item.get("author")) == who(reviewer)
                         or who(reviewer) in decisions(item)):
            continue
        row = {
            "id": item["id"],
            "question": item["question"],
            "expected": " | ".join(item["expected"]),
            "domain": item["domain"],
            "author": item.get("author", ""),
        }
        # A cell a spreadsheet would run as a formula is written as text.
        rows.append({key: "'" + text if text[:1] in "=+-@" and text else text
                     for key, text in row.items()})
    return rows


def apply_reviews(data, rows, reviewer, today):
    """Record one person's decisions. Returns (how many, what was refused and why)."""
    if not reviewer.strip():
        raise ValueError("Name the reviewer.")
    items = {str(item["id"]): item for item in data["items"]}
    done, refused = 0, []
    for row in rows:
        item_id = (row.get("id") or "").strip().lstrip("'")
        decision = (row.get("decision") or "").strip().casefold()
        if not decision:
            continue
        item = items.get(item_id)
        new = [part.strip() for part in (row.get("new_expected") or "").split("|") if part.strip()]
        domain = (row.get("new_domain") or "").strip()
        if item is None:
            refused.append(f"{item_id or '(no id)'}: not in this dataset")
        elif decision not in DECISIONS:
            refused.append(f"{item_id}: decision must be accept, change or reject")
        elif who(item.get("author")) == who(reviewer):
            refused.append(f"{item_id}: {reviewer} wrote it, so somebody else reviews it")
        elif decision == "change" and not (new or domain):
            refused.append(f"{item_id}: change needs new_expected or new_domain")
        elif (row.get("question") or "").strip().lstrip("'") not in {"", item["question"]}:
            refused.append(f"{item_id}: the question was edited in the sheet")
        else:
            done += 1
            decide(item, decision, reviewer, today, new, domain, (row.get("note") or "").strip())
    if done:
        data["version"] = data.get("version", 0) + 1
    return done, refused


def add_questions(data, rows, author):
    """Take in what one person wrote, as drafts. Returns (how many, what was refused and why)."""
    author = author.strip()
    if not author:
        raise ValueError("Name who wrote them.")
    items, taken = data["items"], {str(item.get("id")) for item in data["items"]}
    held = [(item["id"], normalised(item["question"]), words(item["question"])) for item in items]
    name, number, done, refused = data.get("name") or "q", 0, 0, []
    for place, row in enumerate(rows, 2):
        question, domain = ((row.get(key) or "").strip() for key in ("question", "domain"))
        expected = [part.strip() for part in (row.get("expected") or "").split("|")
                    if part.strip()]
        if not (question or domain or expected):
            continue
        plain, read = normalised(question), words(question)
        asked = next((pk for pk, text, _ in held if text == plain), None)
        close = next((pk for pk, _, theirs in held if near(read, theirs)), None)
        if not (question and domain and expected):
            refused.append(f"row {place}: needs a question, an expected source and a domain")
        elif asked:
            refused.append(f"row {place}: already asked as {asked}")
        elif close:
            refused.append(f"row {place}: may ask the same as {close}; reword it or leave it out")
        else:
            while (item_id := f"{name}-{number:03d}") in taken or not number:
                number += 1
            taken.add(item_id)
            held.append((item_id, plain, read))
            items.append({
                "id": item_id, "question": question, "expected": expected, "domain": domain,
                "split": split_for(item_id), "author": author,
                "review": {"state": "draft", "reviewer": "", "reviewed_at": ""},
            })
            done += 1
    if done:
        data["version"] = data.get("version", 0) + 1
    return done, refused


def decide(item, decision, reviewer, today, new, domain, note):
    entry = {"reviewer": reviewer, "decision": decision, "at": today}
    if note:
        entry["note"] = note
    if decision == "change":
        # What it says now is this person's, and earlier decisions were about
        # something else: they are kept as history, not as agreement.
        item["superseded"] = [*item.get("superseded", []), *item.get("reviews", []),
                              {**entry, "was": item["expected"], "was_domain": item["domain"]}]
        item["expected"] = new or item["expected"]
        item["domain"] = domain or item["domain"]
        item["author"], item["reviews"] = reviewer, []
        item["review"] = {"state": "draft", "reviewer": "", "reviewed_at": ""}
        return
    item["reviews"] = [row for row in item.get("reviews", [])
                       if who(row["reviewer"]) != who(reviewer)]
    item["reviews"].append(entry)
    said = set(decisions(item).values())
    state = "draft" if len(said) > 1 else "reviewed" if said == {"accept"} else "rejected"
    item["review"] = {
        "state": state,
        "reviewer": reviewer if state != "draft" else "",
        "reviewed_at": today if state != "draft" else "",
    }


def progress(data, target=TARGET):
    """How far a dataset is from `target` reviewed questions, and how people agreed."""
    items = data["items"]
    report = check(data)
    reviewed = [item for item in items
                if item["review"].get("state") == "reviewed" and not undecided(item)]
    twice = [decisions(item) for item in items if len(decisions(item)) > 1]
    agreed = sum(1 for said in twice if len(set(said.values())) == 1)
    by_domain = Counter(item["domain"] for item in reviewed)
    return {
        "dataset": named(data),
        "ok": report.ok,
        "wrong": report.errors,
        "alike_across_splits": sum(
            1 for one, other in alike(items) if one.get("split") != other.get("split")),
        "reviewed": len(reviewed),
        "target": target,
        "left": max(0, target - len(reviewed)),
        "met": len(reviewed) >= target,
        "waiting": sum(1 for item in items if item["review"].get("state") == "draft"),
        "rejected": sum(1 for item in items if item["review"].get("state") == "rejected"),
        "disputed": sum(1 for item in items if len(set(decisions(item).values())) > 1),
        "by_split": dict(Counter(item.get("split") for item in reviewed)),
        "by_domain": dict(sorted(by_domain.items())),
        "reviewers": len({name for item in items for name in decisions(item)}),
        "judged_twice": len(twice),
        "agreed": agreed,
    }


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
    from .benchmark import matches
    from .benchmark import score as rank
    from .models import KnowledgeEntry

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

    # A label naming nothing in the library is the label's fault, not the ranking's.
    sources = list(KnowledgeEntry.objects.filter(application=app).answerable())
    nowhere = [
        item["id"] for item in chosen
        if not any(matches(source, name) for name in item["expected"] for source in sources)
    ]

    def figures(selected):
        total = len(selected)
        found = [row["rank"] for row in selected if row["rank"] is not None]
        top3 = sum(1 for r in found if r <= 3)
        return {
            "questions": total,
            "found": len(found),
            "top3": top3,
            "mrr": round(sum(1 / r for r in found) / total, 3) if total else None,
            "top_three": share(top3, total),
        }

    domains = sorted({row["domain"] for row in rows})
    return {
        "dataset": named(data),
        "split": split,
        "reviewed_only": reviewed_only,
        "overall": figures(rows),
        "by_domain": {
            domain: figures([r for r in rows if r["domain"] == domain]) for domain in domains
        },
        "misses": [row["id"] for row in rows if row["rank"] is None],
        "no_such_source": nowhere,
        "rows": rows,
    }
