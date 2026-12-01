"""Gap analysis and code review replayed against real history, not planted cases.

    manage.py replay_pack <application id> --as <username> --pack stories [--record]
    manage.py replay_pack <application id> --as <username> --pack fixes [--record]

Every other pack measures an agent against cases written for it - planted bugs,
find-and-replace changes, labelled incidents. These ask what history already
answered. **Charges apply**, as each pack's do: every case is asked one-shot and
with tools through the application's own configuration, credential and monthly
budget, receipted as usual. Run deliberately, never by the suite.

The cases are `benchmarks/replay-pack.json`, built by `manage.py replay_mine` from
a ticket and the change that closed it - a merged GitHub pull request
(`github_history`) or a commit of this repository - with the ticket's text as the
application imported it. Its labels come from that change, never from a person or
a model (`labels`): the files it changed that are not tests (`paths`), the line
ranges it changed in each (`hunks`, in the text after it), the definitions those
lines are in (`symbols`), and the references (BR-05...) its added lines name that
the text before did not (`identifiers`).

- **Stories** (QG-02, Code Factory's gap analysis): the ticket is analysed as a run
  analyses it (`analysis_pack.ask_ticket`, an empty triage) over a snapshot that
  reads as the code did *before* the change, and scored on where its plan points:
  recall and precision of the files its items cite against `paths`, the `symbols`
  it names, and the `identifiers` its citations carry.
- **Fixes** (QG-04, code review): the bug is put back - each fixed file's whole text
  after the fix replaced by its whole text before, in a review of its own over a
  snapshot that reads as the code did after the fix - and the review is scored on
  whether a kept finding quotes a line inside a fix hunk or names a fixed symbol.
  Every kept finding that does neither is noise. Tests are not put back: a review
  that sees tests removed has been told.

Both read a snapshot that is not the application's own (`overlay`): the newest
CarePath snapshot holding the case's files, copied - files and relationships as
indexed - into a repository of its own with the case's text swapped in, because a
snapshot cannot be indexed at a past commit. It, the review and every step the
runs wrote are removed whatever happens; nothing is left but the receipts.
Recorded under `benchmarks/replay/stories|fixes/` and kept as an `AgentMeasurement`
with pack `replay-stories` or `replay-fixes` - the agent's ground-truth replay,
beside the pack that decides its switch, never in its place.
"""

import ast
import difflib
import hashlib
import json
import re
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured, ValidationError

from .agent_measurements import mark, measuring

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "benchmarks" / "replay-pack.json"
RECORDS = ROOT / "benchmarks" / "replay"
MODES = ("one_shot", "tools")
KINDS = {"stories": "story", "fixes": "fix"}
#: The `AgentMeasurement.pack` each is kept under, and the agent it measures.
MEASURED = {"stories": ("replay-stories", "gap-analysis"), "fixes": ("replay-fixes", "code-review")}
#: The bar every pack holds: tools at no more than this many times one call.
COST_BAR = 2
#: As the review pack: as many found with at most this share of the noise clears.
NOISE_CREDIT = 0.5
#: A reference as the platform reads one (`ranking.identifiers`): BR-05, C-09, NFR-06.
REFERENCE = re.compile(r"(?<![\w-])[A-Z][A-Z0-9]{0,9}-\d{1,5}(?![\w-])")


# The labels ------------------------------------------------------------------


def lf(text):
    return None if text is None else text.replace("\r\n", "\n")


def is_test(path):
    """A test file: where a change was proven, not where its gap was."""
    name = path.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{path}" or name.startswith("test_") or name.endswith("_test.py")
    )


def hunks(before, after):
    """[[first, last]] lines of `after` a change wrote, 1-based and inclusive. A
    deletion is the line the removed text stood before."""
    old, new = (before or "").splitlines(), (after or "").splitlines()
    found = []
    for tag, _, _, start, end in difflib.SequenceMatcher(None, old, new).get_opcodes():
        if tag == "equal":
            continue
        span = [start + 1, end] if end > start else [max(1, start), max(1, start)]
        if found and span[0] <= found[-1][1] + 1:
            found[-1][1] = max(found[-1][1], span[1])
        else:
            found.append(span)
    return found


def symbols_in(path, text, spans):
    """The innermost definitions of `text` that a changed line falls in, in order."""
    if not path.endswith(".py"):
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    defined = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            defined.append((first, node.end_lineno, node.name))
    named = []
    for start, end in spans:
        for line in range(start, end + 1):
            holding = [d for d in defined if d[0] <= line <= d[1]]
            if holding:
                name = min(holding, key=lambda d: d[1] - d[0])[2]
                if name not in named:
                    named.append(name)
    return named


def added_references(before, after):
    """References the change's added lines name that the text before did not."""
    old = set(REFERENCE.findall(before or ""))
    added = "\n".join(
        line[1:] for line in difflib.unified_diff(
            (before or "").splitlines(), (after or "").splitlines(), lineterm="", n=0
        )
        if line.startswith("+") and not line.startswith("+++")
    )
    return [ref for ref in dict.fromkeys(REFERENCE.findall(added)) if ref not in old]


def labels(files, ticket_key=""):
    """`expect` for a change, by rule from the change alone."""
    paths = sorted(
        path for path, texts in files.items()
        if not is_test(path) and texts.get("after") is not None and texts.get("before")
        != texts.get("after")
    )
    spans = {path: hunks(files[path]["before"], files[path]["after"]) for path in paths}
    symbols, identifiers = [], []
    for path in paths:
        for name in symbols_in(path, files[path]["after"], spans[path]):
            if name not in symbols:
                symbols.append(name)
        for ref in added_references(files[path]["before"], files[path]["after"]):
            if ref not in identifiers and ref != ticket_key:
                identifiers.append(ref)
    return {"paths": paths, "symbols": symbols, "hunks": spans, "identifiers": identifiers}


def make_case(kind, ticket, files, base_sha, fix_sha, source):
    """One case of the pack, its texts with unix line endings."""
    files = {
        path: {"before": lf(texts.get("before")), "after": lf(texts.get("after"))}
        for path, texts in sorted(files.items())
    }
    return {
        "key": ticket["key"],
        "kind": kind,
        "source": source,
        "ticket": {"key": ticket["key"], "title": ticket["title"], "text": lf(ticket["text"])},
        "base_sha": base_sha,
        "fix_sha": fix_sha,
        "files": files,
        "expect": labels(files, ticket["key"]),
    }


def kind_of(text):
    """"fix" for a ticket whose imported Type line says Bug, else "story"."""
    found = re.search(r"^Type:\s*(.+?)\s*$", text or "", re.MULTILINE)
    return "fix" if found and found.group(1).casefold() == "bug" else "story"


def case_key(kind, ticket_key, fix_sha):
    return f"{ticket_key}-{kind}-{fix_sha[:7]}"


# Mining this repository's own history -----------------------------------------

#: Where the CarePath code has lived in this repository, newest last. Paths in a
#: case are relative to it, as the application's snapshot of it reads them.
CAREPATH_ROOTS = ("demo-artifacts/carepath/", "documentation/demo/carepath/")


def _git(*arguments):
    import subprocess

    return subprocess.run(
        ["git", *arguments], cwd=ROOT, capture_output=True, text=True, check=True,
        encoding="utf-8",
    ).stdout


def git_case(commit):
    """({path: {"before", "after"}}, parent sha, commit sha) of one commit of this
    repository, CarePath's files only, at today's CarePath paths. git runs only
    here, on this platform's own repository - never in a folder a person named."""
    import subprocess

    if not re.fullmatch(r"[0-9a-fA-F]{4,40}", commit or ""):
        raise ValidationError("Name a commit by its sha.")
    try:
        sha = _git("rev-parse", "--verify", f"{commit}^{{commit}}").strip()
        parent = _git("rev-parse", "--verify", f"{sha}^").strip()
        listed = _git("show", "--name-status", "--format=", "-M", sha)
    except (OSError, subprocess.CalledProcessError):
        raise ValidationError(f"{commit} and its parent are not in this repository's history.") \
            from None

    def mapped(path):
        for root in CAREPATH_ROOTS:
            if path.startswith(root):
                return path[len(root):]
        return None

    def text_at(ref, path):
        try:
            return _git("show", f"{ref}:{path}")
        except subprocess.CalledProcessError:
            return None

    files = {}
    for line in listed.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status, old, new = parts[0], parts[1], parts[-1]
        if mapped(new) is None:
            continue
        files[mapped(new)] = {
            "before": None if status.startswith("A") else text_at(parent, old),
            "after": None if status.startswith("D") else text_at(sha, new),
        }
    if not files:
        raise ValidationError(f"{commit} changed no CarePath file.")
    return files, parent, sha


def repository_ticket(key):
    """A CarePath ticket's text exactly as the Jira connector imports it from the
    repository's own export (`scorecard.jira_payload`), or None."""
    from unittest.mock import patch

    from .connector_kinds import MAX_BODY_CHARACTERS, jira_records
    from .scorecard import JIRA_SITE, jira_payload

    payload, care_keys = jira_payload()
    config = {"base_url": JIRA_SITE, "auth": "cloud", "account_email": "bot@replay.example"}
    with patch("platform_core.connector_kinds.api_json", return_value=payload):
        records = jira_records(config, "unused")
    for record in records:
        if care_keys.get(record.external_id, record.external_id) == key:
            text = (record.title + "\n\n" + record.body)[:MAX_BODY_CHARACTERS]
            return {"key": key, "title": record.title, "text": text}
    return None


def application_ticket(app, key):
    """The application's own imported ticket for `key`, or None."""
    from .analysis_pack import ticket_for

    entry = ticket_for(app, key)
    if entry is None:
        return None
    return {"key": key, "title": entry.title, "text": entry.content}


def about(cases):
    stories = sum(case["kind"] == "story" for case in cases.values())
    fixes = sum(case["kind"] == "fix" for case in cases.values())
    return (
        "Ground-truth replays (replay_pack): each case is a ticket and the change that "
        "closed it, mined by manage.py replay_mine from history - a merged pull request "
        "or a commit - with the ticket's text as it was imported. The labels come from "
        "that change by rule, never from a person or a model: paths are the files it "
        "changed that are not tests, hunks the line ranges it wrote in each (in the text "
        "after it), symbols the definitions those lines are in, identifiers the "
        "references its added lines name that the text before did not. Paths are "
        "relative to the repository the application indexed. "
        f"{len(cases)} case{'s' if len(cases) != 1 else ''}: {stories} "
        f"stor{'ies' if stories != 1 else 'y'} and {fixes} fix{'es' if fixes != 1 else ''}. "
        "A few cases are a floor, not proof: mine more before reading a verdict as one."
    )


def load_pack(path=None):
    path = Path(path or PACK)
    if not path.is_file():
        raise ValidationError(
            f"{path.name} is missing: build it with manage.py replay_mine, or restore it "
            "from the repository."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def write_pack(path, cases, repository):
    found = {"about": about(cases), "repository": repository, "cases": cases}
    Path(path).write_text(
        json.dumps(found, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return found


def cases_of(pack, which):
    return {key: case for key, case in pack["cases"].items() if case["kind"] == KINDS[which]}


def pack_digest(cases):
    return hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest()


# The snapshot a case reads ---------------------------------------------------


def held_paths(case):
    """The paths a snapshot must hold today for the case to be read against it."""
    return {path for path, texts in case["files"].items() if texts["after"] is not None}


def snapshot_for(app, case):
    """The newest snapshot of this application holding every file the case's change
    left behind, or None."""
    from .models import CodeSnapshot

    wanted = held_paths(case)
    for snapshot in CodeSnapshot.objects.filter(
        repository__application=app, repository__retired_at__isnull=True
    ).order_by("-created_at"):
        held = set(snapshot.files.filter(path__in=wanted).values_list("path", flat=True))
        if held >= wanted:
            return snapshot
    return None


def overlay(user, base, texts):
    """A copy of `base` - every file and relationship as indexed - in a repository
    of its own, with `texts` ({path: text, or None to leave it out}) swapped in.
    The caller removes it with `remove`."""
    from .code_graph_analysis import facts
    from .models import CodeFile, CodeRelationship, CodeRepository, CodeSnapshot

    repository = CodeRepository.objects.create(
        application_id=base.repository.application_id,
        added_by=user,
        provider="local",
        external_id=f"replay-{uuid.uuid4().hex}",
        name=f"{base.repository.name} (replay)"[:240],
        source_url=base.repository.source_url,
        status="ready",
    )
    snapshot = CodeSnapshot.objects.create(
        repository=repository,
        number=1,
        ref=base.ref,
        commit_sha=base.commit_sha,
        manifest_digest="replay",
        analyzer_version=base.analyzer_version,
        complete=base.complete,
        languages=base.languages,
    )
    skip = {"id", "snapshot"}
    fields = [f.name for f in CodeFile._meta.concrete_fields if f.name not in skip]
    rows, old_paths = [], {}
    for item in base.files.all():
        old_paths[item.pk] = item.path
        if item.path in texts:
            if texts[item.path] is None:
                continue
            row = {name: getattr(item, name) for name in fields}
            row.update(facts(item.path, texts[item.path]))
        else:
            row = {name: getattr(item, name) for name in fields}
        rows.append(CodeFile(snapshot=snapshot, **row))
    present = {row.path for row in rows}
    rows += [
        CodeFile(snapshot=snapshot, **facts(path, text))
        for path, text in sorted(texts.items())
        if text is not None and path not in present
    ]
    CodeFile.objects.bulk_create(rows)
    new = dict(CodeFile.objects.filter(snapshot=snapshot).values_list("path", "pk"))
    copied = []
    for edge in CodeRelationship.objects.filter(snapshot=base):
        source, target = new.get(old_paths.get(edge.source_id)), new.get(
            old_paths.get(edge.target_id)
        )
        if source and target:
            copied.append(CodeRelationship(
                snapshot=snapshot, source_id=source, target_id=target, kind=edge.kind,
                confidence=edge.confidence, detail=edge.detail, evidence=edge.evidence,
            ))
    CodeRelationship.objects.bulk_create(copied)
    return snapshot


def remove(snapshot):
    """Everything a replay wrote against its snapshot: reviews, steps, files, the
    snapshot and its repository."""
    from .models import AgentStep, CodeReview

    if snapshot is None:
        return
    repository = snapshot.repository
    reviews = CodeReview.objects.filter(snapshot=snapshot)
    AgentStep.objects.filter(review__in=reviews).delete()
    reviews.delete()
    snapshot.delete()
    repository.delete()


def paths_by_id(snapshot):
    return {f"code:{pk}": path for pk, path in snapshot.files.values_list("pk", "path")}


# Stories ----------------------------------------------------------------------


def named(word, text):
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text or "") is not None


def score_story(case, items, ids):
    expect = case["expect"]
    citations = [c for item in items for c in item["citations"]]
    cited = {ids[c["id"]] for c in citations if str(c.get("id")) in ids}
    wanted = set(expect["paths"])
    said = "\n".join(
        f"{item['title']}\n{item['explanation']}\n"
        + "\n".join(f"{c.get('title', '')}\n{c.get('excerpt', '')}" for c in item["citations"])
        for item in items
    )
    shown = "\n".join(f"{c.get('title', '')}\n{c.get('excerpt', '')}" for c in citations)
    return {
        "paths_expected": len(wanted),
        "paths_cited": len(cited),
        "paths_hit": len(cited & wanted),
        "symbols_expected": len(expect["symbols"]),
        "symbols_named": sum(named(name, said) for name in expect["symbols"]),
        "identifiers_expected": len(expect["identifiers"]),
        "identifiers_cited": sum(named(ref, shown) for ref in expect["identifiers"]),
        "items": len(items),
        "evidenced": sum(bool(item["citations"]) for item in items),
    }


def ask_story(user, app, key, case, mode, version, counted):
    from .analysis_pack import ask_ticket, receipts, ticket_for

    started, since = time.monotonic(), mark()
    row = {"case": key, "mode": mode, **score_story(case, [], {}), "failure": "",
           "rejected": 0, "turns": 0, "tool_calls": 0, "cost": "0", "seconds": 0.0}
    entry = ticket_for(app, case["ticket"]["key"])
    base = snapshot_for(app, case)
    if entry is None:
        row["failure"] = f"No imported ticket here is titled {case['ticket']['key']}."
        return row
    if base is None:
        row["failure"] = "No code snapshot here holds every file the case changed."
        return row
    snapshot = None
    receipt = {}
    try:
        snapshot = overlay(user, base, {
            path: texts["before"] for path, texts in case["files"].items()
        })
        ids = paths_by_id(snapshot)
        items, _, _, rejected, failure = ask_ticket(
            user, app, entry, version, snapshot, mode, receipt
        )
    except (ValidationError, ImproperlyConfigured, OSError, TimeoutError) as refused:
        items, rejected, ids = [], 0, {}
        failure = " ".join(getattr(refused, "messages", [str(refused)]))[:300]
    finally:
        remove(snapshot)
    turns, _, _, amount = receipts(app, user, since, counted)
    row.update(score_story(case, items, ids))
    row.update({
        "failure": failure,
        "rejected": rejected,
        "turns": turns,
        "tool_calls": receipt.get("tool_calls", 0),
        "cost": str(amount),
        "seconds": round(time.monotonic() - started, 1),
    })
    return row


# Fixes ------------------------------------------------------------------------


def located(text, quote):
    """(first, last) line of `quote` in `text`, read without diff markers, or None."""
    lines = [
        line[1:] if line[:1] in {"+", "-", " "} and not line.startswith(("+++", "---")) else line
        for line in (quote or "").replace("\r\n", "\n").split("\n")
    ]
    for candidate in ("\n".join(lines).strip("\n"), (quote or "").strip("\n")):
        if not candidate.strip():
            continue
        at = text.find(candidate)
        if at >= 0:
            first = text.count("\n", 0, at) + 1
            return first, first + candidate.count("\n")
    return None


def fix_hit(case, finding, ids):
    """Whether one kept finding quotes a line the fix wrote, or names what it fixed."""
    expect = case["expect"]
    for quote in finding.get("quotes") or []:
        source, text = str(quote.get("source") or ""), str(quote.get("text") or "")
        path = ids.get(source) or (source[5:] if source.startswith("diff:") else None)
        if path in expect["hunks"]:
            span = located(case["files"][path]["after"], text)
            if span and any(
                span[0] <= last and first <= span[1] for first, last in expect["hunks"][path]
            ):
                return True
        if any(named(name, text) for name in expect["symbols"]):
            return True
    return False


def ask_fix(user, app, key, case, mode, counted):
    from .agent_measurements import case_receipts
    from .code_review import material, review_answer
    from .models import AIUsage
    from .review_pack import build

    started, since = time.monotonic(), mark()
    row = {"case": key, "mode": mode, "found": False, "findings": 0, "noise": 0,
           "dropped": 0, "read": 0, "failure": "", "turns": 0, "tool_calls": 0,
           "cost": "0", "seconds": 0.0}
    base = snapshot_for(app, case)
    edits = [
        {"path": path, "find": case["files"][path]["after"],
         "replace": case["files"][path]["before"]}
        for path in case["expect"]["paths"]
        if case["files"][path]["before"] is not None and case["files"][path]["after"]
    ]
    if base is None:
        row["failure"] = "No code snapshot here holds every file the case changed."
        return row
    if not edits:
        row["failure"] = "The fix changed no file that existed before it."
        return row
    snapshot, result, failure, ids = None, {}, "", {}
    try:
        snapshot = overlay(user, base, {
            path: texts["after"] for path, texts in case["files"].items()
        })
        ids = paths_by_id(snapshot)
        review = build(user, app, snapshot, {"edits": edits})
        citations, _ = material(review, user)
        result = review_answer(review, user, citations, agent=mode == "tools", steps=False)
    except (ValidationError, ImproperlyConfigured, OSError, TimeoutError) as refused:
        failure = " ".join(getattr(refused, "messages", [str(refused)]))[:300]
    finally:
        remove(snapshot)
    findings = result.get("findings", [])
    hits = sum(fix_hit(case, finding, ids) for finding in findings)
    turns, _, _, spent = case_receipts(
        AIUsage.objects.filter(application=app, actor=user, purpose="code_review"),
        since, counted,
    )
    row.update({
        "found": bool(hits),
        "findings": len(findings),
        "noise": len(findings) - hits,
        "dropped": result.get("dropped", 0),
        "read": result.get("read", 0),
        "failure": failure,
        "turns": turns,
        "tool_calls": result.get("tool_calls", 0),
        "cost": str(spent),
        "seconds": round(time.monotonic() - started, 1),
    })
    return row


# A run --------------------------------------------------------------------------


@measuring
def run(user, app, which, modes=MODES, pack=None):
    """Every case of `which` ("stories" or "fixes") every way: the record `save` writes."""
    from .models import AIConfiguration
    from .workbench import access

    if which not in KINDS:
        raise ValidationError("Name the stories or the fixes.")
    pack = pack or load_pack()
    cases = cases_of(pack, which)
    purpose = "plan_drafting" if which == "stories" else "code_review"
    if which == "stories":
        from .code_factory import NO_GRAPH
        from .graphs import published_revision

        access(user, app.pk, "code_factory", write=True)
        published = published_revision(app.pk)
        if published is None:
            raise ValidationError(NO_GRAPH)
    else:
        access(user, app.pk, "code_review", write=True)
    config = AIConfiguration.objects.filter(
        application=app, purpose=purpose, enabled=True
    ).first()
    if config is None:
        raise ValidationError(
            "An owner must set up "
            + ("Code Factory" if which == "stories" else "Code review")
            + " in AI settings first."
        )
    counted, details = set(), []
    for key, case in cases.items():
        for mode in modes:
            if which == "stories":
                details.append(ask_story(user, app, key, case, mode, published.number, counted))
            else:
                details.append(ask_fix(user, app, key, case, mode, counted))
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "replay": which,
        "provider": config.provider,
        "model": config.model,
        "pack": pack_digest(cases),
        "metrics": metrics(details, which, modes),
        "details": details,
    }


def _sum(rows, key):
    return sum(row[key] for row in rows)


def _share(part, whole):
    return round(100 * part / whole, 1) if whole else 0.0


def metrics(details, which, modes=MODES):
    found = {}
    for mode in modes:
        rows = [row for row in details if row["mode"] == mode]
        timing = {
            "failed": sum(bool(row["failure"]) for row in rows),
            "cost": str(sum((Decimal(row["cost"]) for row in rows), Decimal("0"))),
            "turns": _sum(rows, "turns"),
            "tool_calls": _sum(rows, "tool_calls"),
            "seconds": round(_sum(rows, "seconds"), 1),
        }
        if which == "stories":
            expected, cited, hit = (_sum(rows, key) for key in
                                    ("paths_expected", "paths_cited", "paths_hit"))
            found[mode] = {
                "cases": len(rows),
                "paths_expected": expected,
                "paths_hit": hit,
                "paths_cited": cited,
                "recall": _share(hit, expected),
                "precision": _share(hit, cited),
                "symbols_expected": _sum(rows, "symbols_expected"),
                "symbols_named": _sum(rows, "symbols_named"),
                "identifiers_expected": _sum(rows, "identifiers_expected"),
                "identifiers_cited": _sum(rows, "identifiers_cited"),
                "items": _sum(rows, "items"),
                "evidenced": _sum(rows, "evidenced"),
                **timing,
            }
        else:
            found[mode] = {
                "cases": len(rows),
                "found": _sum(rows, "found"),
                "noise": _sum(rows, "noise"),
                "findings": _sum(rows, "findings"),
                **timing,
            }
    return found


def verdict(found):
    """Whether tools clear the bar on history, worded as every pack's verdict is
    (`agent_measurements.state_of`). Which replay it was is read from its figures."""
    if not {"one_shot", "tools"} <= set(found):
        return "Run both ways to compare."
    from .agent_measurements import nothing_compared, why_nothing_compared

    if nothing_compared(found):
        return why_nothing_compared(found)
    alone, tools = found["one_shot"], found["tools"]
    stories = "paths_hit" in alone
    reasons = []
    if tools.get("failed", 0) > alone.get("failed", 0):
        reasons.append(f"{tools['failed']} cases unanswered against {alone['failed']}")
    if stories:
        figures = (
            ("paths_hit", "files the change touched cited"),
            ("symbols_named", "changed definitions named"),
            ("identifiers_cited", "references the change added cited"),
        )
    else:
        figures = (("found", "fixes found"),)
    for figure, said in figures:
        if tools[figure] < alone[figure]:
            reasons.append(f"{tools[figure]} {said} against {alone[figure]}")
    if not stories and tools["noise"] > alone["noise"]:
        reasons.append(f"{tools['noise']} findings that are noise against {alone['noise']}")
    base = Decimal(str(alone["cost"]))
    if base and Decimal(str(tools["cost"])) > COST_BAR * base:
        reasons.append(f"cost ${tools['cost']} against ${alone['cost']} (over {COST_BAR}x)")
    if reasons:
        return "Tools do not clear the bar on this history: " + "; ".join(reasons) + "."
    if all(tools[figure] == alone[figure] for figure, _ in figures):
        if (not stories and alone["noise"]
                and tools["noise"] <= alone["noise"] * NOISE_CREDIT):
            return (
                "Tools clear the bar on this history: they find as many fixes with "
                f"{tools['noise']} findings that are noise against {alone['noise']}."
            )
        return "Tools are no better than one call on this history."
    return "Tools clear the bar on this history."


def save(record, which):
    folder = RECORDS / which
    folder.mkdir(parents=True, exist_ok=True)
    stamp = record["generated_at"][:16].replace(":", "")
    model = re.sub(r"[^\w.-]+", "-", record["model"] or "model")
    from .agent_measurements import unused

    path = unused(folder / f"{stamp}-{model}.json")
    path.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
