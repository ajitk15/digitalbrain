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
target and never counts a draft, a question written down twice as two, nor anything
`check` finds wrong: a file edited by hand to say "reviewed" holds no decision, and a
person is the same person however their name is spaced, capitalised or stored (tracker
F8). It names the dataset it counted by digest, so an approval of the count is of that
dataset.

**A decision is about one version of one question** (tracker F8). Two people hold
sheets of one dataset at once, and the question one of them read may be another by
the time their sheet comes back. So each row carries a `binding` - which dataset,
which version of the question (`revision`: its id, words, expected sources, domain,
author, split and how often it was changed) and whose sheet - worked out again from
the dataset when the sheet is read. A row that is of another version, dataset or
person is refused and says to export again; so is one with no binding, or whose cells
no longer show what was exported, since cells are never taken as proof of anything.
A row stays good whatever happens to other questions. The decision kept says which
version it was `of`, and counts only while the question still is that one: edit a
question and its reviews stop holding, a rejection as much as an acceptance, since
leaving a question out changes the score too. What stops holding is moved to
`superseded`, never dropped. Decisions kept before this say nothing of what they
were about, so they do not count: `reopen` sets them aside and they are asked again.
None of it is a signature: whoever can write the JSON can write a review in it.

**There is one reviewed count** (`tally`, tracker F10), and the check, the progress,
every split, every domain and the score all give it. It counts questions, not rows: one
written down twice counts once, by the row with the lowest id and whichever way round
the file lists them, and counts for nothing while its rows stand by different answers or
are in both halves. Counts of rows are named `rows`. A question with no usable source
cannot be accepted or counted, however it got into the file: nothing could be found for
it, and it would be one of the five hundred. `reviewers` are the people whose acceptance
a counted question rests on; `participants` is everybody who decided anything.

**A share says how sure it is** (`share`). Sixteen questions cannot tell 90% from
75%, so each carries its 95% interval and whether that decides anything against
`TOP_THREE`. Two questions that ask the same thing in other words, one on each side
of the split, are pointed out: confirming on one what was tuned on the other
confirms nothing.
"""

import hashlib
import json
import math
import unicodedata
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
#: A source is named by at least this much of its title or link, as on the Quality page:
#: less is part of nearly every title, and whatever ranked first would be the right one.
LABEL_LENGTH = 3
#: Pairs printed for somebody to read side by side; the count beside them is of all.
MAX_PAIRS = 50
SHOWN = ("id", "question", "expected", "domain", "author")
SHEET = (*SHOWN, "decision", "new_expected", "new_domain", "note", "binding")
#: The form of a row's binding. A sheet of another form is exported again.
BINDING = "b1"
#: What a spreadsheet row says when a comma in a cell was taken for the end of one.
SPILLED = "it has more cells than columns: put quotes round a cell with a comma in it"
AGAIN = "export it again with --sheet and decide on what it says now"
REQUIRED = ("id", "question", "expected", "domain", "review")
#: What a kept decision says of itself, each of it text where it is said at all.
DECIDED = ("reviewer", "decision", "at", "of", "note")


@dataclass
class Report:
    errors: list = field(default_factory=list)
    #: The same errors where one record or field is at fault: which record, and which field.
    faults: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)

    @property
    def ok(self):
        return not self.errors


def unseen(char):
    """Whether nobody reading a question could see this: a joiner, or how to draw a letter."""
    return (
        unicodedata.category(char) == "Cf" or char == "\u034f"
        or "\ufe00" <= char <= "\ufe0f" or "\U000e0100" <= char <= "\U000e01ef"
    )


def normalised(question):
    """The question as compared for duplicates: case, punctuation and spacing folded.

    In any alphabet: read as a-z alone, every question in another was the same one.
    A vowel sign or an accent is part of its word - without them two Hindi words are
    one - and the two ways of storing one are the same (Unicode's compatibility
    caseless match). A mark that follows no letter belongs to none.
    """
    text = "".join(c for c in unicodedata.normalize("NFD", question) if not unseen(c))
    for _ in range(2):
        text = unicodedata.normalize("NFKD", text.casefold())
    read = []
    for char in text:
        if char.isalnum() or unicodedata.category(char) in ("Mn", "Mc") and read[-1:] > [" "]:
            read.append(char)
        elif read[-1:] != [" "]:
            read.append(" ")
    return "".join(read).strip()


def who(name):
    """A name as people compare them: an accent is stored in two ways, and neither shows."""
    read_as = unicodedata.normalize("NFKC", str(name or ""))
    seen = "".join(c for c in read_as if unicodedata.category(c) != "Cf")
    return " ".join(seen.casefold().split())


def digest(data):
    """What this dataset says, whichever way its file is laid out."""
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8", "surrogatepass")
    ).hexdigest()


def identity(data):
    """Which dataset this is, through every version of it.

    One that was never given an id is known by what it says now, and the first thing
    written to it keeps that (`pin`): sheets already out are still of this dataset.
    """
    return str(data.get("dataset_id") or digest(data))


def pin(data, dataset):
    data["version"], data["dataset_id"] = data.get("version", 0) + 1, dataset


def named(data):
    return {"name": data.get("name", ""), "version": data.get("version"),
            "id": identity(data), "sha256": digest(data)}


def records(item, key="reviews"):
    """The decisions kept with an item: a file somebody edited may hold anything."""
    rows = item.get(key)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def revision(item):
    """The version of a question a decision is about: all of it that a decision rests on.

    A question changed and changed back is not the one first read - two people argued
    over it in between - so how often it was changed is part of it.
    """
    changes = sum(1 for row in records(item, "superseded") if row.get("decision") == "change")
    return digest([
        str(item.get("id")), item.get("question"), item.get("expected"), item.get("domain"),
        item.get("author", ""), item.get("split") or split_for(str(item.get("id", ""))), changes,
    ])


def binding(data_id, item, reviewer):
    """What a row of a sheet was exported as: the dataset, the question's version, for whom."""
    return ".".join(
        (BINDING, digest(data_id)[:16], revision(item)[:32], digest(who(reviewer))[:16]))


def words(question):
    """What a question asks about: its words, in any alphabet, and the references it names."""
    from .ranking import STOP_WORDS, identifiers, term

    return {term(word) for word in normalised(question).split()
            if word not in STOP_WORDS and (len(word) >= 3 or not word.isascii())
            } | set(identifiers(question))


def near(left, right):
    return bool(left and right) and len(left & right) / len(left | right) >= ALIKE


def usable(label):
    """Whether a source could be found by this."""
    return len(label.strip()) >= LABEL_LENGTH and bool(normalised(label))


def is_text(held):
    """Whether this is text, or nothing at all. A value that is only false is not nothing:
    0, False, [] and {} were read as an empty cell and broke whatever folded one."""
    return held is None or isinstance(held, str)


def history(item, key):
    """Why the decisions kept at `key` cannot be read, or None."""
    rows = item.get(key)
    if rows is None:
        return None
    if not isinstance(rows, list):
        return f"{key} must be a list of decisions"
    for at, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            return f"{key} {at} must be an object: who decided what, and when"
        if wrong := [name for name in DECIDED if not is_text(row.get(name))]:
            return f"{key} {at}: {' and '.join(wrong)} must be text"
    return None


def broken(item):
    """[(field, why)] for a record that cannot be read as a question at all.

    What a value is comes before what it says: nothing else here sees a record whose
    fields are not of the kind they must be, so nothing else has to ask.
    """
    if not isinstance(item, dict):
        return [("", "not a question: it must be an object with " + ", ".join(REQUIRED))]
    if missing := [key for key in REQUIRED if key not in item]:
        return [(missing[0], f"missing {', '.join(missing)}")]
    wrong = []
    if isinstance(item["id"], bool) or not isinstance(item["id"], str | int) or (
        not str(item["id"]).strip()
    ):
        wrong.append(("id", "id must be text"))
    wrong += [(key, f"{key} must be text") for key in ("question", "domain", "author")
              if not is_text(item.get(key)) or key in REQUIRED and item[key] is None]
    if not isinstance(item["expected"], list) or not all(
        isinstance(name, str) for name in item["expected"]
    ):
        wrong.append(("expected", "expected must be a list of source names"))
    if item.get("split") not in SPLITS:
        wrong.append(("split", f"split must be one of {SPLITS}"))
    review = item["review"]
    if not isinstance(review, dict) or review.get("state") not in REVIEW_STATES:
        wrong.append(("review", f"review.state must be one of {REVIEW_STATES}"))
    elif odd := [key for key in ("reviewer", "reviewed_at") if not is_text(review.get(key))]:
        wrong.append(("review", f"review.{odd[0]} must be text"))
    return wrong + [(key, said) for key in ("reviews", "superseded")
                    if (said := history(item, key))]


def readable(data):
    """The records that are questions, whatever else is in the file."""
    items = data.get("items") if isinstance(data, dict) else None
    return [item for item in items if not broken(item)] if isinstance(items, list) else []


def blank(item):
    """The fields that say nothing, without which a question cannot be accepted."""
    said = {
        "question": normalised(item["question"]),
        "expected": item["expected"] and all(usable(name) for name in item["expected"]),
        "domain": normalised(item["domain"]),
        "author": who(item.get("author")),  # Or nobody could say that its reviewer is not.
    }
    return [key for key, found in said.items() if not found]


def structure(data):
    """What is wrong with a dataset before what any question of it says. Never raises."""
    return [fault["error"] for fault in malformed(data)]


def malformed(data):
    """The same, each with the record and the field it is about."""
    if not isinstance(data, dict):
        return [fault("", "a dataset is an object with a version and items")]
    found = []
    if not isinstance(data.get("version"), int) or isinstance(data["version"], bool):
        found.append(fault("version", "version must be an integer"))
    found += [fault(key, f"{key} must be text") for key in ("name", "dataset_id")
              if not is_text(data.get(key))]
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return [*found, fault("items", "items must be a non-empty list")]
    return found + [
        fault(key, wrong, position, item)
        for position, item in enumerate(items, 1) for key, wrong in broken(item)
    ]


def fault(key, wrong, position=None, item=None):
    """One thing that is wrong. `record` is None where it is the dataset itself."""
    return {
        "record": position,
        "id": str(item["id"]) if isinstance(item, dict) and item.get("id") is not None else None,
        "field": key,
        "error": f"{place(position, item)}: {wrong}" if position else wrong,
    }


def place(position, item):
    return f"item {position} ({item.get('id', '?') if isinstance(item, dict) else '?'})"


def questions(items):
    """The rows of each question: one written down twice is still one question."""
    rows = defaultdict(list)
    for item in items:
        if text := normalised(item["question"]):
            rows[text].append(item)
    return list(rows.values())


def alike(items):
    """Pairs of questions that share most of their words, and may ask the same thing."""
    read = [(rows[0], words(rows[0]["question"])) for rows in questions(items)]
    return [
        (one, other)
        for n, (one, left) in enumerate(read)
        for other, right in read[n + 1:]
        if near(left, right)
    ]


#: What its reviewers must each have said for an item to be in this state.
SETTLED = {"reviewed": "accept", "rejected": "reject"}


def undecided(item):
    """Why an item that says it is reviewed, or rejected, is not, or None."""
    review = item["review"]
    state, reviewer = review.get("state"), who(review.get("reviewer"))
    if not reviewer:
        return f"a {state} item names its reviewer"
    if reviewer == who(item.get("author")):
        return f"{state} by its own author"
    if state == "reviewed" and (gaps := blank(item)):
        return f"says it is reviewed, but has no {' or '.join(gaps)}"
    said = decisions(item)
    if said.get(reviewer) != SETTLED[state]:
        return f"says it is {state}, but " + (
            "its decisions are for another version of it, or do not say which: --reopen it"
            if outdated(item) else "nobody's decision is kept")
    if set(said.values()) != {SETTLED[state]}:
        return f"says it is {state}, but its reviewers disagree"
    return None


def standing(item):
    """Where an item is, whatever its file says: settled only by decisions that hold."""
    state = item["review"].get("state")
    return state if state in SETTLED and not undecided(item) else "draft"


def answer(item):
    """The answer an item gives, however its sources are typed and in whatever order."""
    return frozenset(who(name) for name in item["expected"]), who(item["domain"])


def ambiguous(rows, state="reviewed"):
    """Whether the rows of one question, in one state, stand by different answers.

    Two accepted, or one that somebody else rejected. Rejecting the wrong one settles it.
    """
    given = {answer(row) for row in rows if standing(row) == state}
    refused = {answer(row) for row in rows if standing(row) == "rejected"}
    return len(given) > 1 or bool(given & refused)


def stands_for(rows, state="reviewed"):
    """The one row a question is counted and scored by, or None where it counts for nothing."""
    given = [row for row in rows if standing(row) == state and not blank(row)]
    if not given or ambiguous(rows, state) or len({row["split"] for row in rows}) > 1:
        return None
    return min(given, key=lambda row: str(row["id"]))


def reviewed(items):
    """The questions somebody else's acceptance stands behind, one row each."""
    return [row for rows in questions(items) if (row := stands_for(rows))]


def tally(items):
    """How many questions are reviewed, and where: the only count of them there is."""
    rows = reviewed(items)
    return {
        "reviewed": len(rows),
        "by_split": dict(sorted(Counter(row["split"] for row in rows).items())),
        "by_domain": dict(sorted(Counter(row["domain"] for row in rows).items())),
    }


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


def once(pairs):
    """JSON keeps the last of two keys of one name, so a decision could hide above another."""
    names = [name for name, _ in pairs]
    if twice := sorted({name for name in names if names.count(name) > 1}):
        raise ValueError(f"It names {' and '.join(twice)} twice in one record.")
    return dict(pairs)


def load(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=once)
    if not isinstance(data, dict):
        raise ValueError("A dataset is an object with a version and items.")
    items = data.get("items")
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            item.setdefault("split", split_for(str(item.get("id", ""))))
    return data


def check(data):
    """Everything wrong with a dataset, and its counts. Never raises on content."""
    report = Report(faults=malformed(data))
    report.errors = [found["error"] for found in report.faults]
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        return report
    good = readable(data)
    for item_id, count in Counter(str(item["id"]) for item in good).items():
        if count > 1:
            report.errors.append(f"id {item_id} is used {count} times")
    for position, item in enumerate(items, 1):
        if broken(item):
            continue
        found = [
            fault(key, f"{key} is blank" + (
                f", or names a source in under {LABEL_LENGTH} characters"
                if key == "expected" else ""), position, item)
            for key in blank(item)
        ]
        if not found and item["review"]["state"] in SETTLED and (wrong := undecided(item)):
            found = [fault("review", wrong, position, item)]
        report.faults += found
        report.errors += [each["error"] for each in found]
    asked = questions(good)
    for same in asked:
        names = ", ".join(sorted(str(item["id"]) for item in same))
        if len({item["split"] for item in same}) > 1:
            report.errors.append(
                f"held-out leak: the same question is in dev and held-out ({names})")
        elif ambiguous(same):
            report.errors.append(
                f"one question with different answers ({names}): it counts once all but one "
                "of them are rejected, or they agree")
        elif len(same) > 1:
            report.warnings.append(f"duplicate question ({names})" + (
                ": their answers differ" if len({answer(item) for item in same}) > 1 else ""))
    for one, other in alike(good):
        report.warnings.append(
            f"{one['id']} ({one['split']}) and {other['id']} ({other['split']}) may ask "
            "the same thing" + (": one is held out" if one["split"] != other["split"] else "")
        )
    report.counts = {
        "rows": len(items),
        "rows_by_split": dict(Counter(item["split"] for item in good)),
        "rows_by_review_state": dict(Counter(item["review"]["state"] for item in good)),
        "rows_by_domain": dict(Counter(item["domain"] for item in good)),
        "questions": len(asked),
        **tally(good),
    }
    return report


def outdated(item):
    """Decisions kept with an item that are not about it as it now reads, or do not say."""
    now = revision(item)
    return [row for row in records(item) if row.get("of") != now]


def holding(item):
    """Where each decision that holds is kept, by whose it is.

    Somebody's latest, on the item as it now reads. Never its author's, and never the
    acceptance of a question that says nothing to accept.
    """
    now, rows = revision(item), records(item)
    latest = {who(row.get("reviewer")): at for at, row in enumerate(rows)
              if row.get("of") == now
              and who(row.get("reviewer")) not in {"", who(item.get("author"))}}
    return {name: at for name, at in latest.items()
            if rows[at].get("decision") != "accept" or not blank(item)}


def decisions(item):
    """Each reviewer's decision that holds, by name."""
    rows = records(item)
    return {name: rows[at].get("decision") for name, at in holding(item).items()}


def shown(item):
    """What a reviewer sees of an item. A cell a spreadsheet would run is written as text."""
    row = {
        "id": str(item["id"]),
        "question": item["question"],
        "expected": " | ".join(item["expected"]),
        "domain": item["domain"],
        "author": item.get("author") or "",
    }
    return {key: "'" + said if said[:1] in "=+-@" and said else said
            for key, said in row.items()}


def plain(cell):
    """A cell as two are compared: a spreadsheet may unquote it or end its lines otherwise."""
    text = " ".join(str(cell or "").split())
    return text[1:] if text[:1] == "'" and text[1:2] in tuple("=+-@") else text


def sheet(data, reviewer=""):
    """Rows for a reviewer: what is not settled, what they wrote or decided left out."""
    return [
        {**shown(item), "binding": binding(identity(data), item, reviewer)}
        for item in readable(data)
        if standing(item) == "draft" and not (reviewer and (
            who(item.get("author")) == who(reviewer) or who(reviewer) in decisions(item)))
    ]


def spilled(row):
    """Whether a spreadsheet row says something past its last column."""
    return any((cell or "").strip() for cell in row.get(None) or ())


def misread(row, item, wanted):
    """Why a row does not show its reviewer this question as it now reads, or None."""
    given, now = plain(row.get("binding")).split("."), wanted.split(".")
    if len(given) != len(now) or given[0] != now[0]:
        return f"this sheet does not say which version it shows: {AGAIN}"
    for part, said in (
        (1, "this sheet is of another dataset"),
        (3, "this sheet was exported for somebody else"),
        (2, "it has changed since this sheet was exported"),
    ):
        if given[part] != now[part]:
            return f"{said}: {AGAIN}"
    edited = [key for key, text in shown(item).items() if plain(row.get(key)) != plain(text)]
    if edited:
        return (f"edited in the sheet ({', '.join(edited)}): write a change in new_expected or "
                f"new_domain, or {AGAIN}")
    return None


def apply_reviews(data, rows, reviewer, today):
    """Record one person's decisions. Returns (how many, what was refused and why)."""
    if not who(reviewer):
        raise ValueError("Name the reviewer.")
    dataset = identity(data)
    items, ids = ({str(item["id"]): item for item in readable(data)},
                  Counter(str(item["id"]) for item in readable(data)))
    decided = [(plain(row.get("id")), (row.get("decision") or "").strip().casefold(), row)
               for row in rows]
    decided = [row for row in decided if row[1]]
    times = Counter(item_id for item_id, _, _ in decided)
    done, refused = 0, []
    for item_id, decision, row in decided:
        item = items.get(item_id)
        new = [part.strip() for part in (row.get("new_expected") or "").split("|") if part.strip()]
        domain = (row.get("new_domain") or "").strip()
        if item is None:
            refused.append(f"{item_id or '(no id)'}: not in this dataset")
        elif ids[item_id] > 1:
            refused.append(f"{item_id}: {ids[item_id]} questions have this id")
        elif times[item_id] > 1:
            refused.append(f"{item_id}: decided more than once in this sheet")
        elif spilled(row):
            refused.append(f"{item_id}: {SPILLED}")
        elif decision not in DECISIONS:
            refused.append(f"{item_id}: decision must be accept, change or reject")
        elif who(item.get("author")) == who(reviewer):
            refused.append(f"{item_id}: {reviewer} wrote it, so somebody else reviews it")
        elif wrong := misread(row, item, binding(dataset, item, reviewer)):
            refused.append(f"{item_id}: {wrong}")
        elif decisions(item).get(who(reviewer)) == decision:
            refused.append(f"{item_id}: {reviewer} already decided this: {decision}")
        elif decision == "accept" and (gaps := blank(item)):
            refused.append(f"{item_id}: there is no {' or '.join(gaps)} to accept: change it")
        elif decision == "change" and not (new or domain):
            refused.append(f"{item_id}: change needs new_expected or new_domain")
        elif decision == "change" and not (
            all(map(usable, new)) and (not domain or normalised(domain))
        ):
            refused.append(f"{item_id}: name each source in new_expected by at least "
                           f"{LABEL_LENGTH} characters, and new_domain in words")
        elif decision == "change" and (
            (new or item["expected"]) == item["expected"]
            and (domain or item["domain"]) == item["domain"]
        ):
            refused.append(f"{item_id}: it already says that; accept it instead")
        else:
            done += 1
            decide(item, decision, reviewer, today, new, domain, (row.get("note") or "").strip())
    if done:
        pin(data, dataset)
    return done, refused


def add_questions(data, rows, author):
    """Take in what one person wrote, as drafts. Returns (how many, what was refused and why)."""
    author = author.strip()
    if not who(author):
        raise ValueError("Name who wrote them.")
    dataset, items = identity(data), data["items"]
    taken = {str(item.get("id")) for item in items if isinstance(item, dict)}
    held = [(item["id"], normalised(item["question"]), words(item["question"]))
            for item in readable(data)]
    name, number, done, refused = data.get("name") or "q", 0, 0, []
    for line, row in enumerate(rows, 2):
        question, domain = ((row.get(key) or "").strip() for key in ("question", "domain"))
        expected = [part.strip() for part in (row.get("expected") or "").split("|")
                    if part.strip()]
        if spilled(row):
            refused.append(f"row {line}: {SPILLED}")
            continue
        if not (question or domain or expected):
            continue
        plain, read = normalised(question), words(question)
        gaps = [wanted for wanted, good in (
            ("a question", plain), ("a domain", normalised(domain)),
            (f"an expected source of at least {LABEL_LENGTH} characters",
             expected and all(map(usable, expected))),
        ) if not good]
        asked = next((pk for pk, text, _ in held if text == plain), None)
        close = next((pk for pk, _, theirs in held if near(read, theirs)), None)
        if gaps:
            refused.append(f"row {line}: needs {' and '.join(gaps)}")
        elif asked:
            refused.append(f"row {line}: already asked as {asked}")
        elif close:
            refused.append(f"row {line}: may ask the same as {close}; reword it or leave it out")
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
        pin(data, dataset)
    return done, refused


def decide(item, decision, reviewer, today, new, domain, note):
    entry = {"reviewer": reviewer, "decision": decision, "at": today, "of": revision(item)}
    if note:
        entry["note"] = note
    if decision == "change":
        # What it says now is this person's, and earlier decisions were about
        # something else: they are kept as history, not as agreement.
        item["superseded"] = [
            *records(item, "superseded"), *records(item),
            {**entry, "was": item["expected"], "was_domain": item["domain"],
             "was_author": item.get("author", "")}]
        item["expected"] = new or item["expected"]
        item["domain"] = domain or item["domain"]
        item["author"], item["reviews"] = reviewer, []
    else:
        item["reviews"] = [*records(item), entry]
    settle(item)


def settle(item):
    """Set aside what no longer holds, as history, and say where the rest leaves an item."""
    rows, holds = records(item), set(holding(item).values())
    kept = [row for at, row in enumerate(rows) if at in holds]
    if past := [row for at, row in enumerate(rows) if at not in holds]:
        item["superseded"] = [*records(item, "superseded"), *past]
    said = {row.get("decision") for row in kept}
    state = next((state for state, wanted in SETTLED.items() if said == {wanted}), "draft")
    last = kept[-1] if state != "draft" else {}
    item["reviews"] = kept
    item["review"] = {"state": state, "reviewer": last.get("reviewer", ""),
                      "reviewed_at": last.get("at", "")}


def reopen(data):
    """Ask again about each question whose decisions do not hold. Returns their ids.

    A question edited after its review, or reviewed before a decision said what it
    was about. The decisions stay in the file as history.
    """
    dataset = identity(data)
    found = [item for item in readable(data)
             if outdated(item) or item["review"].get("state") in SETTLED and undecided(item)]
    for item in found:
        settle(item)
    if found:
        pin(data, dataset)
    return [str(item["id"]) for item in found]


def progress(data, target=TARGET):
    """How far a dataset is from `target` reviewed questions, and how people agreed."""
    items, report = readable(data), check(data)
    stands = Counter(standing(item) for item in items)
    counts = tally(items)
    # Whose acceptance a counted question rests on. Somebody whose every vote was a
    # rejection, was outdated or was on a second copy took part, and reviewed none of them.
    stood_by = Counter(name for item in reviewed(items) for name in decisions(item))
    took_part = {who(row.get("reviewer")) for item in items
                 for key in ("reviews", "superseded") for row in records(item, key)} - {""}
    twice = [decisions(item) for item in items if len(decisions(item)) > 1]
    agreed = sum(1 for said in twice if len(set(said.values())) == 1)
    across = sorted(sorted((str(one["id"]), str(other["id"]))) for one, other in alike(items)
                    if one["split"] != other["split"])
    return {
        "dataset": named(data if isinstance(data, dict) else {}),
        "ok": report.ok,
        "wrong": report.errors,
        "note": "A count, and it approves nothing: the knowledge owner does, having read the "
                "pairs in to_compare.",
        **counts,
        "target": target,
        "left": max(0, target - counts["reviewed"]),
        "count_reached": counts["reviewed"] >= target,
        "reviewers": len(stood_by),
        "reviewed_each": sorted(stood_by.values(), reverse=True),
        "participants": len(took_part),
        "rows": len(items),
        "waiting": stands["draft"],
        "rejected": stands["rejected"],
        # Questions whose rows stand by different answers: none of them counts.
        "ambiguous": sum(1 for rows in questions(items) if ambiguous(rows)),
        # Questions holding a decision about another version of themselves: --reopen them.
        "stale": sum(1 for item in items if outdated(item)),
        "disputed": sum(1 for item in items if len(set(decisions(item).values())) > 1),
        "judged_twice": len(twice),
        "agreed": agreed,
        # Two wordings of one question, one on each side, would confirm what was tuned.
        "alike_across_splits": len(across),
        "to_compare": across[:MAX_PAIRS],
    }


@dataclass
class Asked:
    """What `benchmark.score` reads from a question."""

    question: str
    expected: str


def chosen(data, split, reviewed_only=True):
    """The questions of one half that are scored: each counted one, and drafts if asked."""
    rows = []
    for same in questions(readable(data)):
        row = stands_for(same)
        if not (row or reviewed_only or any(standing(item) == "reviewed" for item in same)):
            row = stands_for(same, "draft")
        if row and row["split"] == split:
            rows.append(row)
    return rows


def score(app, revision, data, split="dev", reviewed_only=True):
    """Found / in the top three / MRR, overall and per domain, with denominators.

    An item with several acceptable sources is found at the best rank any of
    them reached. Rejected items are never scored; drafts only when asked, and an
    item whose review no longer holds is a draft (`standing`).
    """
    from .benchmark import matches
    from .benchmark import score as rank
    from .models import KnowledgeEntry

    scored = chosen(data, split, reviewed_only)
    asked = [Asked(item["question"], expected) for item in scored for expected in item["expected"]]
    outcomes = iter(rank(app, revision, asked)) if asked else iter(())
    rows = []
    for item in scored:
        ranks = [next(outcomes)["rank"] for _ in item["expected"]]
        found = [r for r in ranks if r is not None]
        rows.append(
            {"id": item["id"], "domain": item["domain"], "rank": min(found) if found else None}
        )

    # A label naming nothing in the library is the label's fault, not the ranking's.
    sources = list(KnowledgeEntry.objects.filter(application=app).answerable())
    answering = {
        item["id"]: [sum(matches(source, name) for source in sources) for name in item["expected"]]
        for item in scored
    }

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
        "no_such_source": [pk for pk, found in answering.items() if not any(found)],
        # Found when any of them is, so a loose label flatters the ranking.
        "several_sources": [pk for pk, found in answering.items() if max(found) > 1],
        "rows": rows,
    }
