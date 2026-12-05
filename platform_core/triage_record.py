"""A triage run laid out as a root cause analysis, and its surroundings in brief.

Nothing here calls a model or changes what a model reads. Each part of the
analysis is one of three things, and the page says which:

* the AI's ideas, already verified quote by quote - the root cause and the other
  causes considered;
* what rules read from records already kept - the problem statement, historical
  events, workaround and suggested automations, from the evidence pack the run
  stored, so an older run shows what that run saw and not what surrounds the
  incident today;
* what people recorded - the permanent fix, from the outcome someone recorded
  on an idea (the actual cause where they named it), or ServiceNow's own
  "Caused by change".

The incident card above already says what failed, where and how badly, so none
of that is repeated here: the problem statement says what kind of problem it is.

Every figure out of 100 is one the triage scorer already computes
(`serviceops_triage.precedent_match`, `change_timing`, the run's and each idea's
confidence), the operations graph's own similarity, or an automation's fit
(`automation_fit`, below, with its weights in one place and every reason that
earned a point listed beside it).
"""

import re
from datetime import timedelta

from .models import KnowledgeEntry, TriageVerdict

#: Runs drawn on the incident page, newest first; the rest are under All runs.
RUNS_SHOWN = 5
#: Items of one kind drawn in Around the incident before the rest fold away.
AROUND_SHOWN = 3
#: The longest a workaround's resolution note is shown before it is cut.
WORKAROUND_CHARACTERS = 320
#: What each kind of reason adds to an automation's fit, out of 100, by the
#: words `ops_graph.automation_rows` starts it with. Strongest first: what fixed
#: a similar incident, then what treats a symptom this one shows, then what an
#: applicable article names, then merely sharing the component or service -
#: which alone never suggests an automation.
FIT_POINTS = (("resolved ", 50), ("remediates ", 35), ("named in ", 25), ("targets ", 15))
#: How the incident page names a recorded outcome, as `_triage_verdicts.html` does.
VERDICT_LABELS = {"accepted": "Useful", "partial": "Partly useful", "rejected": "Not right"}
#: Words that say a change takes something away. A change sentence must hold one
#: beside the name of an earlier fix before the page says it may undo that fix:
#: a change that only names it may be the fix itself.
REMOVING = re.compile(
    r"\b(?:remov\w*|revert\w*|roll(?:s|ed|ing)? back|rollback|undo\w*|undid|disabl\w*|"
    r"drop(?:s|ped|ping)?|delet\w*|lift(?:s|ed|ing)?|relax\w*|bypass\w*|no longer|"
    r"(?:turn|switch)(?:s|ed|ing)? off)\b",
    re.IGNORECASE,
)
#: A sentence that denies the removal ("is not removed") says nothing either way.
DENYING = re.compile(r"\b(?:not|never)\b|n't\b", re.IGNORECASE)


def percent(value):
    return round(float(value or 0) * 100)


def band(score):
    """The triage scorer's own bands, so every figure on the page reads alike."""
    from .serviceops_triage import BAND_LABELS, INSUFFICIENT_BELOW, LOW_BELOW

    key = (
        "insufficient"
        if score < INSUFFICIENT_BELOW * 100
        else "low"
        if score < LOW_BELOW * 100
        else "medium"
    )
    return key, BAND_LABELS[key]


def records(app, ids):
    """{id: (number, title, fields, description)} for records of this application only."""
    from .serviceops import fields_and_description

    found = {}
    for entry in KnowledgeEntry.objects.filter(application=app, pk__in=set(ids)):
        fields, description = fields_and_description(entry)
        found[str(entry.pk)] = (fields.get("Number", ""), entry.title, fields, description)
    return found


def sentences(text):
    """`text` as sentences, a line break ending one too."""
    return [
        sentence.strip()
        for line in (text or "").splitlines()
        for sentence in re.split(r"(?<=[.!?])\s+", line)
        if sentence.strip()
    ]


def _names(text, name):
    return re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text) is not None


def undone_fixes(changes, precedents):
    """{change id: what it may undo} - a recent change whose own words remove
    what a similar incident was resolved with. By rule, never a model.

    `changes` are {"id", "number", "title", "text"} (title and description),
    `precedents` {"id", "number", "title", "note"} (the close note), strongest
    first. A precedent's fix is named by its number or by a reference its close
    note gives (`references.references`: A-1, BR-05); a change undoes it when one
    sentence of the change names it beside a word that takes something away
    (`REMOVING`) and does not deny it. The first precedent a change matches is
    kept, with both sentences quoted from the records as they stand."""
    from .references import RECORD_NUMBER, references

    found = {}
    for change in changes:
        said = sentences(f"{change['title']}\n{change['text']}")
        for precedent in precedents:
            note = sentences(precedent["note"])
            names = list(
                dict.fromkeys(
                    ([precedent["number"]] if precedent["number"] else [])
                    + [name for sentence in note for name in references(sentence)]
                    + [match.group(0) for sentence in note for match in
                       RECORD_NUMBER.finditer(sentence)]
                )
            )
            # A change never undoes a fix by naming itself.
            names = [name for name in names if name != change["number"]]
            hit = next(
                (
                    (name, sentence)
                    for sentence in said
                    if REMOVING.search(sentence) and not DENYING.search(sentence)
                    for name in names
                    if _names(sentence, name)
                ),
                None,
            )
            if hit:
                name, sentence = hit
                fix = next((line for line in note if _names(line, name)), "")
                found[change["id"]] = {
                    "name": name,
                    "removes": sentence,
                    "fix": fix,
                    "precedent": {
                        key: precedent[key] for key in ("id", "number", "title")
                    },
                }
                break
    return found


def run_undone(app, run, found=None):
    """`undone_fixes` over one run's own evidence, each record read as it
    stands now in this application - the page's lead, the cause picker's
    extra option and the verdict's check all ask this, so they agree."""
    evidence = run.evidence or []
    if found is None:
        found = records(app, [row["id"] for row in evidence])

    def row_of(row, **extra):
        number, title, *_ = found.get(row["id"], ("", row.get("title", ""), {}))
        return {"id": row["id"], "number": number, "title": title or row.get("title", ""),
                **extra}

    return undone_fixes(
        [
            row_of(row, text=found[row["id"]][3])
            for row in evidence
            if row.get("kind") == "change" and row["id"] in found
        ],
        [
            row_of(row, note=found[row["id"]][2].get("Close notes", ""))
            for row in evidence
            if row.get("kind") == "precedent" and row["id"] in found
        ],
    )


def undone_line(finding):
    """What a change may undo, as the problem statement says it, before the
    similar incident's own sentence is quoted."""
    precedent = finding["precedent"]["number"] or finding["precedent"]["title"]
    if finding["name"] == finding["precedent"]["number"]:
        return f"It removes what {precedent} was closed with:"
    return f"It removes {finding['name']}, from how {precedent} was closed:"


def short(text, limit=WORKAROUND_CHARACTERS):
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def unquoted(text, quotes):
    """`text` without the sentences any of `quotes` already shows."""
    quotes = [quote for quote in quotes if len(quote) >= 20]
    kept = [
        sentence
        for sentence in re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
        if sentence and not any(sentence in quote or quote in sentence for quote in quotes)
    ]
    return " ".join(kept)


def automation_fit(reasons):
    """(score out of 100, band key, band label) for one suggested automation."""
    score = 0
    for reason in reasons:
        score += next((points for start, points in FIT_POINTS if reason.startswith(start)), 0)
    score = min(100, score)
    return (score, *band(score))


def automation_reason(reason):
    """One reason the graph gave, as a sentence a responder reads."""
    for start, sentence in (
        ("resolved ", "It resolved {}, a similar incident, before."),
        ("remediates ", "It remediates {}, a symptom this incident shows."),
        ("named in ", "{}, an article that applies here, names it."),
        ("targets ", "It targets {}, which this incident is on."),
    ):
        if reason.startswith(start):
            rest = reason[len(start):]
            if start == "resolved " and rest.endswith(" before"):
                rest = rest[: -len(" before")]
            return sentence.format(rest)
    return reason[:1].upper() + reason[1:] + "."


def automation_reasons(reasons):
    """Every reason as a sentence, the places it targets joined into one - a
    component and a service are one fact about where it acts, not two."""
    targets = [reason[len("targets "):] for reason in reasons if reason.startswith("targets ")]
    sentences = [
        automation_reason(reason) for reason in reasons if not reason.startswith("targets ")
    ]
    if targets:
        sentences.append(f"It targets {_joined(targets)}, which this incident is on.")
    return sentences


def _joined(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def record(app, run, hypotheses, fields):
    """The sections of one finished run's analysis. `hypotheses` are labelled."""
    # Imported here: serviceops_triage imports serviceops, which imports this.
    from .serviceops_triage import _date

    evidence = run.evidence or []
    found = records(app, [row["id"] for row in evidence])

    def named(row):
        number, title, *_ = found.get(row["id"], ("", row.get("title", ""), {}))
        return {"id": row["id"], "number": number, "title": title or row.get("title", "")}

    precedents = [row for row in evidence if row.get("kind") == "precedent"]
    changes = [row for row in evidence if row.get("kind") == "change"]
    related = [row for row in evidence if row.get("kind") == "related_open"]
    opened = _date(fields.get("Opened"))

    problem = []
    if precedents:
        first = named(precedents[0])
        more = len(precedents) - 1
        problem.append(
            (
                "It has happened before.",
                f"{first['number'] or first['title']} failed in a similar way and was resolved"
                + (f", and {more} more like it" if more else "")
                + ".",
                "",
            )
        )
    else:
        problem.append(
            ("No precedent was found.", "No resolved incident matches it closely enough.", "")
        )
    # A change whose own words remove what a similar incident was closed with
    # is the strongest lead rules can find, so it is said first among changes.
    undone = run_undone(app, run, found)
    if changes:
        nearest = min(
            changes,
            key=lambda row: (row["id"] not in undone, float(row.get("hours_before") or 0)),
        )
        finding = undone.get(nearest["id"])
        problem.append(
            (
                "A change may undo the last fix." if finding else "Something changed just before.",
                f"{named(nearest)['number'] or named(nearest)['title']} started on the same "
                f"component {float(nearest.get('hours_before') or 0):g} hours before it opened."
                + (f" {undone_line(finding)}" if finding else ""),
                finding["fix"] if finding else "",
            )
        )
    if related:
        problem.append(
            (
                "It may be one event.",
                f"{len(related)} other open incident"
                f"{'s look' if len(related) != 1 else ' looks'} like the same event.",
                "",
            )
        )
    else:
        problem.append(
            (
                "It is one incident, not a wave.",
                "No other open incident looks like the same event.",
                "",
            )
        )
    if fields.get("Problem"):
        problem.append(
            ("ServiceNow links a problem.", f"It is tracked as {fields['Problem']}.", "")
        )

    # The timeline says when, and what kind of record; why each matched, and by
    # how much, is in Around the incident, so it is not said again here.
    history = []
    for row in precedents:
        theirs = found.get(row["id"], ("", "", {}))[2]
        history.append(
            {
                **named(row),
                "at": _date(theirs.get("Resolved")) or _date(theirs.get("Opened")),
                "what": "A similar incident, resolved.",
            }
        )
    for row in changes:
        hours = float(row.get("hours_before") or 0)
        history.append(
            {
                **named(row),
                "at": opened - timedelta(hours=hours) if opened else None,
                "what": "A change on this component.",
            }
        )
    history.sort(key=lambda item: item["at"].timestamp() if item["at"] else 0)
    history.append(
        {"id": "", "number": "", "title": "This incident", "at": opened,
         "what": "Opened.", "raw": fields.get("Opened", "")}
    )

    # What was done last time: the similar incident's close note, less every
    # sentence an idea already quotes as evidence, so the diagnosis is read once.
    quoted = [
        " ".join(citation.get("quote", "").split())
        for hypothesis in hypotheses
        for citation in getattr(hypothesis, "labelled_citations", [])
    ]
    workaround = None
    for row in precedents:
        theirs = found.get(row["id"], ("", "", {}))[2]
        note = theirs.get("Close notes") or row.get("excerpt", "")
        if note:
            rest = unquoted(note, quoted)
            workaround = {**named(row), "text": short(rest), "quoted": rest != note.strip()}
            break

    # The outcome a person recorded on this run's ideas, "Not right" aside: the
    # latest that named the actual cause, else the latest at all. A withdrawn
    # verdict is deleted, so it is never read here.
    recorded = list(
        TriageVerdict.objects.filter(hypothesis__run=run)
        .exclude(verdict="rejected")
        .select_related("actual_cause", "user", "hypothesis")
        .order_by("-created_at")
    )
    verdict = next((item for item in recorded if item.actual_cause_id), None) or next(
        iter(recorded), None
    )
    fix = None
    if verdict:
        fix = {
            "label": VERDICT_LABELS.get(verdict.verdict, verdict.verdict),
            "idea": verdict.hypothesis.title or verdict.hypothesis.statement[:120],
            # Shown here and nowhere else: the idea's own list skips it.
            "verdict_id": str(verdict.pk),
            "hypothesis_id": str(verdict.hypothesis_id),
            "on_root": bool(hypotheses) and verdict.hypothesis_id == hypotheses[0].pk,
            "by": verdict.user,
            "at": verdict.created_at,
            "note": verdict.note,
            "id": "",
            "number": "",
            "title": "",
        }
        if verdict.actual_cause_id:
            number, title, *_ = records(app, [verdict.actual_cause_id]).get(
                str(verdict.actual_cause_id), ("", verdict.actual_cause.title, {})
            )
            fix.update(id=str(verdict.actual_cause_id), number=number, title=title)

    automations = []
    for row in evidence:
        if row.get("kind") != "automation":
            continue
        score, key, label = automation_fit(row.get("reasons", []))
        automations.append(
            {
                **named(row),
                "reasons": automation_reasons(row.get("reasons", [])),
                "fit": score,
                "band": key,
                "label": label,
            }
        )
    automations.sort(key=lambda item: -item["fit"])

    # Which system each record named here came from, for the logo beside it.
    from . import source_systems

    citations = [
        citation
        for hypothesis in hypotheses
        for citation in getattr(hypothesis, "labelled_citations", [])
    ]
    systems = source_systems.for_entries(
        app,
        [row["id"] for row in evidence]
        + [citation["id"] for citation in citations]
        + ([fix["id"]] if fix and fix["id"] else []),
    )
    for item in history + automations + citations + [workaround or {}, fix or {}]:
        if item.get("id"):
            item["system"] = systems.get(str(item["id"]))

    return {
        "problem": problem,
        "root_cause": hypotheses[0] if hypotheses else None,
        "others": hypotheses[1:],
        "history": history,
        "workaround": workaround,
        "fix": fix,
        "caused_by_change": fields.get("Caused by change", ""),
        "automations": automations,
    }


def around(app, walk):
    """Everything the graph found around the incident, one group per kind,
    strongest kind first - each item with the figure the graph or the scorer
    gives it, why it matched, its record's opening words and the path the graph
    walked to reach it. Every row is the walk's own, so nothing here re-ranks.

    The first `AROUND_SHOWN` of a kind are drawn; the rest fold under "more".
    A kind triage relies on (a change, a precedent, an open incident alike) is
    drawn even when empty, because "none found" is part of the answer."""
    from .serviceops_triage import change_timing, precedent_match

    def record(row, **extra):
        return {
            "entry_id": row["entry"].pk,
            "name": row["entry"].title,
            "number": row.get("fields", {}).get("Number", ""),
            "via": _via(row.get("path", [])),
            **extra,
        }

    from . import source_systems

    groups = []

    def group(kind, label, items, empty=""):
        singular, _, plural = label.partition("|")
        if items or empty:
            groups.append(
                {
                    "kind": kind,
                    "label": plural if len(items) > 1 and plural else singular,
                    "count": len(items),
                    "shown": items[:AROUND_SHOWN],
                    "more": items[AROUND_SHOWN:],
                    "empty": "" if items else empty,
                }
            )

    group(
        "confirmed",
        "Confirmed cause|Confirmed causes",
        [
            record(
                row,
                why=f"Confirmed by {row['confirmed_by']} as the cause of {row['cause_of']}",
                at=row.get("confirmed_at"),
                excerpt=row.get("note", ""),
                chip="Confirmed",
                tone="strong",
            )
            for row in walk["confirmed"]
        ],
    )
    from .serviceops import fields_and_description

    def text_of(row):
        return {
            "id": str(row["entry"].pk),
            "number": row.get("fields", {}).get("Number", ""),
            "title": row["entry"].title,
        }

    undone = undone_fixes(
        [
            {**text_of(row), "text": fields_and_description(row["entry"])[1]}
            for row in walk["changes"]
        ],
        [
            {**text_of(row), "note": row.get("fields", {}).get("Close notes", "")}
            for row in walk["precedents"]
        ],
    )
    group(
        "change",
        "Recent change|Recent changes",
        [
            record(
                row,
                why=f"Same component · started {row['hours_before']:g} h before",
                excerpt=row.get("excerpt", ""),
                chip=f"Timing {percent(change_timing(row['hours_before']))}%",
                title="How much its timing counts in the confidence score: halved for every "
                "six hours between the change and the incident",
                tone="lead",
                undoes=undone.get(str(row["entry"].pk)),
            )
            for row in walk["changes"]
        ],
        empty="No change on this component in the 48 hours before it opened.",
    )
    group(
        "precedent",
        "Similar, resolved",
        [
            record(
                row,
                why=_sentence(
                    " · ".join(row["reasons"] + row.get("differences", []))
                    + (f" · closed as {row['close_code']}" if row.get("close_code") else "")
                ),
                excerpt=row.get("excerpt", ""),
                chip=f"Match {percent(precedent_match(row['reasons']))}%",
                title="How closely it matches, as the confidence score counts it: "
                "component, service, environment and symptoms",
                tone="alike",
            )
            for row in walk["precedents"]
        ],
        empty="None yet. A missing match is not evidence that the incident is new.",
    )
    group(
        "related",
        "Open, maybe the same event",
        [
            record(
                row,
                incident=True,
                why="Same symptoms"
                if row["same_fingerprint"]
                else "Shared symptoms: " + ", ".join(row["shared"][:3]),
                chip=f"Alike {percent(row['similarity'])}%",
                title="How alike the two reports are, weighting rare words above common ones",
                tone="alike",
            )
            for row in walk["related"]
        ],
        empty="No other open incident looks like the same event.",
    )
    group(
        "article",
        "Knowledge article|Knowledge articles",
        [
            record(
                row,
                why=_sentence(
                    " · ".join(row["reasons"])
                    + (f" · {row['fields']['Category']}" if row["fields"].get("Category") else "")
                ),
                excerpt=row.get("excerpt", ""),
            )
            for row in walk.get("articles") or []
        ],
    )
    group(
        "passage",
        "Runbook passage|Runbook passages",
        [
            {
                "entry_id": row["id"],
                "name": row["title"],
                "number": "",
                "via": _via(row.get("path", [])),
                "why": f"Quote-checked, from published knowledge v{row['graph_version']}",
                "excerpt": _plain(row.get("excerpt", "")),
            }
            for row in walk.get("passages") or []
        ],
        empty=""
        if walk.get("graph_available")
        else "No knowledge is published yet: publish a version under Knowledge to add "
        "runbook and design passages here.",
    )
    items = []
    for row in walk.get("automations") or []:
        score, key, _ = automation_fit(row["reasons"])
        items.append(
            record(
                row,
                why=" ".join(automation_reasons(row["reasons"])),
                chip=f"Fit {score}/100",
                title="How well it fits this incident: 50 for resolving a similar incident, "
                "35 for remediating a symptom it shows, 25 for being named in an article that "
                "applies, 15 for targeting its component or service",
                tone="strong" if key == "medium" else "lead" if key == "low" else "",
                automation=True,
                number="",
            )
        )
    group("automation", "Automation|Automations", items)
    # Which system each record came from, for the logo beside it: one query.
    systems = source_systems.for_entries(
        app, [item["entry_id"] for group_ in groups for item in group_["shown"] + group_["more"]]
    )
    for group_ in groups:
        for item in group_["shown"] + group_["more"]:
            item["system"] = systems.get(str(item["entry_id"]))
    return groups


def _via(path):
    """The hop between this incident and the record - the component, service or
    symptom the graph walked through. The ends are this incident and the record
    itself, which the line already names."""
    return path[1] if len(path) > 2 and path[1] else ""


def _plain(text):
    """A passage's words without the Markdown marks around them."""
    return " ".join(re.sub(r"[`*]+", "", text).split()).strip(" |")


def _sentence(text):
    return text[:1].upper() + text[1:]
