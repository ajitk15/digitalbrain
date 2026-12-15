"""Published knowledge, copied into Git: one-way, owner-switched, never read back.

**The database is the record.** Graph versions live here as immutable numbered
versions; this mirror commits each *published* one - and code documentation
added to knowledge - to a branch of a GitHub repository an owner named, as
Markdown a person can read and JSON a tool can, one commit per version. Nothing
here reads the repository back: what is in Git is a copy for history, diffing
and review, and changing it changes nothing in the platform.

**Only what may leave, leaves.** A version's export is filtered against the
live sources when it is committed (`shareable`): a source outside
`answerable()` (restricted or retired), one whose system's permissions are
enforced (`access_principals` set - Git has no idea who may read it), and one
the personal-data scan flagged or a person marked never appears, nor any node
or relationship read from it. A relationship whose quote no longer verifies -
the source changed, the digest moved, the quote is gone - is left out by
`release._citations`' rule. The README says how many of each were withheld.
Who published a version, and the reason typed over a warning, stay here:
commit messages carry the version and counts only.

**An owner's switch, re-read on every commit.** `KnowledgeMirror.enabled_by` is
the owner it commits as, like `KnowledgeGraph.auto_publish_by`: an owner
demoted, removed or deactivated stops it (audited `mirror.stopped`) and it
stays off until an owner switches it on again. The credential is the
application's GitHub write credential (`github_write`), the one Code Factory
delivers with, through `github_write.commit_files` - the branch prefix rule
and `safe_path` included, so a mirror never lands on main.

**Asked for, not scanned for.** `release.publish` and `code_docs.add_to_knowledge`
enqueue a `knowledge_mirror` job in their own transaction (the outbox), so a
publish that rolls back - the scorecard's release probes - asks for nothing.
The job commits every published version above `last_version`, in number order,
at most `MAX_VERSIONS` a run (asking again for the rest). A failure is written
to `last_error` - the error's class and a message with the token taken out -
and the next publish, or Mirror now, tries again: a commit is somebody else's
system, so the queue never repeats it by itself.
"""

import hashlib
import json
import logging
import re
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

logger = logging.getLogger(__name__)

JOB = "knowledge_mirror"
DEFAULT_BRANCH = "digital-brain/knowledge"
DEFAULT_FOLDER = "knowledge"
#: Versions committed by one job; more are asked for again.
MAX_VERSIONS = 10
#: Relationships of each kind a version's README lists; graph.json holds them all.
MAX_LISTED = 300
QUOTE_CHARACTERS = 300
FOLDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,63}(/[A-Za-z0-9][A-Za-z0-9._ -]{0,63}){0,4}")


# ── settings ───────────────────────────────────────────────────────────────────


def clean(repository, branch, folder):
    """The three settings as stored, or a refusal naming what is wrong."""
    from .code_graph_ingest import valid_name
    from .github_write import BRANCH_NAME, BRANCH_PREFIX

    repository = (repository or "").strip()
    valid_name(repository)
    branch = (branch or "").strip() or DEFAULT_BRANCH
    if not branch.startswith(BRANCH_PREFIX) or branch == BRANCH_PREFIX:
        raise ValidationError(f"The branch must start with {BRANCH_PREFIX}, so it is never main.")
    if not BRANCH_NAME.fullmatch(branch) or ".." in branch or branch.endswith(("/", ".lock")):
        raise ValidationError("Use letters, numbers, dots, dashes and slashes in the branch.")
    folder = (folder or "").strip().strip("/")
    if folder and (not FOLDER.fullmatch(folder) or folder.split("/")[0] == ".git"):
        raise ValidationError(
            "Name a folder inside the repository: letters, numbers, dots, dashes, spaces."
        )
    return repository, branch, folder


def owner_of(user, app):
    """The owner's grant, or PermissionDenied: the switch is theirs only."""
    from .workbench import access

    _, grant = access(user, app.pk, "knowledge", write=True)
    if grant.role != "owner":
        raise PermissionDenied("Only an owner may mirror knowledge to Git.")
    return grant


def configure(user, app, repository, branch, folder, enabled):
    """Save the mirror's settings and its switch. Audited; refused for anyone but an owner."""
    from .models import KnowledgeMirror
    from .services import audit

    owner_of(user, app)
    repository, branch, folder = clean(repository, branch, folder)
    with transaction.atomic():
        mirror = (
            KnowledgeMirror.objects.select_for_update().filter(application=app).first()
        )
        before = (
            (mirror.repository, mirror.branch, mirror.folder, bool(mirror.enabled_by_id))
            if mirror
            else None
        )
        if mirror is None:
            mirror = KnowledgeMirror(application=app)
        moved = before is not None and before[:3] != (repository, branch, folder)
        mirror.repository, mirror.branch, mirror.folder = repository, branch, folder
        mirror.enabled_by = user if enabled else None
        if moved:
            # A new place starts from nothing: every published version goes there.
            mirror.last_version, mirror.last_commit_sha, mirror.mirrored_docs = 0, "", {}
        mirror.last_error = ""
        mirror.save()
        organization = app.product.portfolio.organization
        details = {"repository": repository, "branch": branch, "folder": folder}
        if before is None or before[3] != bool(enabled):
            audit(user, "mirror.on" if enabled else "mirror.off", app.pk, organization, details)
        if moved:
            audit(user, "mirror.changed", app.pk, organization, details)
        if enabled:
            request(app.pk)
    return mirror


def request(app_id, delay=None):
    """Ask the graph lane to mirror this application. Folds into a waiting request."""
    from .jobs import enqueue

    enqueue(JOB, app_id, application_id=app_id, delay=delay)


def on_change(app_id):
    """From `release.publish` and `code_docs.add_to_knowledge`, inside their transaction."""
    from .models import KnowledgeMirror

    if KnowledgeMirror.objects.filter(application_id=app_id, enabled_by__isnull=False).exists():
        request(app_id)


# ── what may leave ─────────────────────────────────────────────────────────────


def personal(entry):
    return bool(entry["personal_marked"]) or any(
        count for count in (entry["personal_data"] or {}).values()
    )


def shareable(app_id, ids):
    """({id: (title, digest, content)} that may leave, {reason: count} withheld).

    Read now, not when the version was built: a source restricted, retired,
    put under its system's permissions or flagged since is withheld from every
    version committed after that.
    """
    from .audience import published_ids
    from .models import KnowledgeEntry

    ids = {str(pk) for pk in ids if pk}
    # Approved for every member of the application, which Git is not: it knows
    # nothing about who they are (`audience.decide`).
    members_only = {str(pk) for pk in published_ids(ids)}
    rows = {
        str(row["pk"]): row
        for row in KnowledgeEntry.objects.filter(application_id=app_id, pk__in=ids).values(
            "pk", "title", "digest", "content", "active", "sensitivity",
            "access_principals", "personal_data", "personal_marked",
        )
    }
    kept, withheld = {}, {"removed": 0, "retired": 0, "restricted": 0, "permissions": 0,
                          "personal": 0}
    for pk in ids:
        row = rows.get(pk)
        reason = (
            "removed" if row is None
            else "retired" if not row["active"]
            else "restricted" if row["sensitivity"] == "restricted"
            else "permissions" if row["access_principals"] is not None or pk in members_only
            else "personal" if personal(row)
            else None
        )
        if reason:
            withheld[reason] += 1
        else:
            kept[pk] = (row["title"], row["digest"], row["content"])
    return kept, withheld


def verifies(edge, kept):
    """`release._citations`' rule: its source may leave, same digest, exact quote."""
    found = kept.get(edge.get("knowledge_id"))
    evidence = edge.get("evidence")
    return bool(found and evidence and found[1] == edge.get("digest") and evidence in found[2])


def withheld_ids_dropped(node, kept):
    """A copy of a node, without naming a source that may not leave.

    `merge_entities` joins entities across sources, so a node a kept
    relationship reaches can still carry the first source's id and line.
    """
    node = dict(node)
    if node.get("knowledge_id") and node["knowledge_id"] not in kept:
        node.pop("knowledge_id")
        node.pop("line", None)
    return node


def filtered(app_id, revision):
    """A version's sources, nodes and edges with everything that may not leave taken out."""
    data = revision.data or {}
    sources = data.get("sources") or []
    kept, withheld = shareable(app_id, [source.get("id") for source in sources])
    edges, stale, with_source = [], 0, 0
    for edge in data.get("edges") or []:
        if edge.get("knowledge_id") not in kept:
            with_source += 1
        elif verifies(edge, kept):
            edges.append(dict(edge))
        else:
            stale += 1
    nodes_by_id = {node.get("id"): node for node in data.get("nodes") or []}
    ends = {end for edge in edges for end in (edge.get("source"), edge.get("target"))}
    nodes = [
        withheld_ids_dropped(node, kept)
        for node in data.get("nodes") or []
        if node.get("id") in ends
        or (node.get("kind") == "document" and node.get("knowledge_id") in kept)
    ]
    # An edge whose other end was never a node of the version is not drawn.
    present = {node["id"] for node in nodes}
    edges = [
        edge for edge in edges if edge.get("source") in present and edge.get("target") in present
    ]
    return {
        "sources": [
            {"id": source["id"], "title": kept[source["id"]][0], "digest": kept[source["id"]][1]}
            for source in sources
            if source.get("id") in kept
        ],
        "nodes": nodes,
        "edges": edges,
        "labels": {key: node.get("label", "") for key, node in nodes_by_id.items()},
        "withheld": {
            "sources": withheld,
            "relationships_with_source": with_source,
            "relationships_stale": stale,
        },
    }


# ── the files ─────────────────────────────────────────────────────────────────


def joined(*parts):
    return "/".join(part.strip("/") for part in parts if part and part.strip("/"))


def one_line(text, limit=QUOTE_CHARACTERS):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def release_lines(revision):
    from .release import RULES_VERSION

    report = revision.release or {}
    if report.get("rules") != RULES_VERSION:
        return ["Not recorded under today's release rules."]
    against = report.get("against")
    verdict = (
        "passed every check" if report.get("passed")
        else "passed its hard checks, with warnings" if report.get("publishable")
        else "was refused"
    )
    lines = [
        f"Checked against v{against}: {verdict}." if against
        else f"The first version: {verdict} (only the hard checks run with nothing published)."
    ]
    # Labels and outcomes only: a check's detail may name sources this export withholds.
    lines += [
        f"- {'Passed' if check.get('ok') else 'Failed'}: {check.get('label', '')}"
        + ("" if check.get("hard") else " (a warning)")
        for check in report.get("checks") or []
    ]
    if revision.publish_reason:
        lines.append("")
        lines.append("Published over a warning; the reason given is kept in the platform.")
    return lines


def counts(view):
    inferred = sum(1 for edge in view["edges"] if edge.get("inferred"))
    withheld = view["withheld"]
    return {
        "sources": len(view["sources"]),
        "nodes": len(view["nodes"]),
        "relationships": len(view["edges"]),
        "inferred": inferred,
        "structural": len(view["edges"]) - inferred,
        "sources_withheld": sum(withheld["sources"].values()),
        "relationships_withheld": withheld["relationships_with_source"]
        + withheld["relationships_stale"],
    }


def readme(revision, view):
    figures = counts(view)
    withheld = view["withheld"]
    titles = {source["id"]: source["title"] for source in view["sources"]}
    labels = view["labels"]
    published = revision.published_at
    out = [
        f"# Knowledge v{revision.number}",
        "",
        f"Published {published:%Y-%m-%d %H:%M} UTC. "
        + (f"Built with AI ({revision.model})." if revision.model else "Structural only.")
        + " Mirrored from Digital Brain, where the database is the record; this copy is "
        "never read back.",
        "",
        "## Release check",
        "",
        *release_lines(revision),
        "",
        "## Counts",
        "",
        f"- Sources: {figures['sources']}",
        f"- Nodes: {figures['nodes']}",
        f"- Relationships: {figures['relationships']} ({figures['structural']} structural, "
        f"{figures['inferred']} AI-inferred)",
        "",
        "## Withheld from this copy",
        "",
        "Checked against the live sources when this was committed. Nothing withheld is "
        "named here.",
        "",
        f"- Sources restricted from AI: {withheld['sources']['restricted']}",
        f"- Sources retired: {withheld['sources']['retired']}",
        f"- Sources removed: {withheld['sources']['removed']}",
        f"- Sources under their system's permissions: {withheld['sources']['permissions']}",
        f"- Sources flagged or marked as holding personal data: "
        f"{withheld['sources']['personal']}",
        f"- Relationships read from a withheld source: {withheld['relationships_with_source']}",
        f"- Relationships whose quote no longer verifies against its source: "
        f"{withheld['relationships_stale']}",
        "",
        "## Sources",
        "",
    ]
    out += [f"- {one_line(source['title'], 200)} (`{source['id']}`, digest "
            f"`{source['digest'][:12]}`)" for source in view["sources"]] or ["None."]
    for title, inferred in (("Structural relationships", False),
                            ("AI-inferred relationships", True)):
        chosen = [edge for edge in view["edges"] if bool(edge.get("inferred")) == inferred]
        out += ["", f"## {title}", ""]
        if inferred:
            out += ["Proposed by a model and kept only because the quote is in the source, word "
                    "for word.", ""]
        for edge in chosen[:MAX_LISTED]:
            out.append(
                f"- {one_line(labels.get(edge['source']), 120)} — {edge.get('relation', '')} → "
                f"{one_line(labels.get(edge['target']), 120)} "
                f"({one_line(titles.get(edge.get('knowledge_id')), 120)}, line "
                f"{edge.get('line', '?')}): \"{one_line(edge.get('evidence'))}\""
            )
        if not chosen:
            out.append("None.")
        elif len(chosen) > MAX_LISTED:
            out.append(f"- and {len(chosen) - MAX_LISTED} more, in graph.json.")
    return "\n".join(out).rstrip() + "\n"


def graph_json(revision, view):
    return json.dumps(
        {
            "version": revision.number,
            "published_at": revision.published_at.isoformat(timespec="seconds"),
            "model": revision.model,
            "sources": view["sources"],
            "nodes": view["nodes"],
            "edges": view["edges"],
            "withheld": view["withheld"],
        },
        indent=1,
        ensure_ascii=False,
        sort_keys=True,
    ) + "\n"


def index(app, mirror, through):
    """The folder's front page: every published version up to `through`, and the docs."""
    from .models import GraphRevision

    versions = (
        GraphRevision.objects.filter(
            application=app, published_at__isnull=False, number__lte=through
        )
        .order_by("-number")
        .values_list("number", "published_at", "model")
    )
    out = [
        f"# Knowledge: {one_line(app.name, 200)}",
        "",
        "Each published version of this application's knowledge, as Digital Brain published "
        "it, with what may not leave the platform taken out. Copied one way: the platform's "
        "database is the record, and nothing here is read back.",
        "",
        "| Version | Published (UTC) | Built | |",
        "| --- | --- | --- | --- |",
    ]
    out += [
        f"| v{number} | {published:%Y-%m-%d %H:%M} | {one_line(model, 80) or 'Structural only'} "
        f"| [README](versions/v{number}/README.md) · [graph.json](versions/v{number}/graph.json) |"
        for number, published, model in versions
    ]
    docs = sorted((mirror.mirrored_docs or {}).values(), key=lambda row: row.get("path", ""))
    if docs:
        out += ["", "## Code documentation", ""]
        out += [f"- [{row.get('title', row['path'])}]({row['path']})" for row in docs]
    return "\n".join(out).rstrip() + "\n"


def export(app, revision, mirror):
    """The files one version's commit writes, and its counts. Calls no model."""
    view = filtered(app.pk, revision)
    base = joined(mirror.folder, "versions", f"v{revision.number}")
    files = {
        f"{base}/graph.json": graph_json(revision, view),
        f"{base}/README.md": readme(revision, view),
        joined(mirror.folder, "index.md"): index(app, mirror, revision.number),
    }
    return files, counts(view)


def docs_path(doc, mirror):
    return joined(
        mirror.folder, "code-docs", doc.repository.name, f"snapshot-{doc.snapshot.number}.md"
    )


def export_docs(doc, mirror=None):
    """Documentation added to knowledge as Markdown, or None when it may not leave.

    `code_docs.markdown` over a copy with AI paragraphs whose quotes no longer
    hold taken out (`checked_ai`) and traceability narrowed to sources that may
    leave; the knowledge source it became must itself be one that may.
    """
    from types import SimpleNamespace

    from .code_docs import checked_ai, markdown

    entry = doc.knowledge_entry
    if entry is None:
        return None
    kept, _ = shareable(doc.application_id, [entry.pk])
    if str(entry.pk) not in kept:
        return None
    sections = json.loads(json.dumps(doc.sections or {}))
    trace = sections.get("traceability") or {}
    if trace.get("available"):
        named = {
            passage.get("entry")
            for row in trace.get("rows", []) + trace.get("no_code", [])
            for passage in row.get("passages", [])
        }
        allowed, _ = shareable(doc.application_id, named)
        for key in ("rows", "no_code"):
            rows = []
            for row in trace.get(key) or []:
                passages = [p for p in row.get("passages", []) if p.get("entry") in allowed]
                if passages:
                    rows.append({**row, "passages": passages})
            trace[key] = rows
    components, _ = checked_ai(doc)
    view = SimpleNamespace(
        sections=sections,
        created_at=doc.created_at,
        ai_result={**(doc.ai_result or {}), "components": components},
    )
    return markdown(view)


# ── the job ───────────────────────────────────────────────────────────────────


def committer(app, mirror):
    """The owner a mirror commits as, or None once they no longer own it."""
    user = mirror.enabled_by
    if user is None or not user.is_active:
        return None
    try:
        owner_of(user, app)
    except (Http404, PermissionDenied):
        return None
    return user


def safe_message(failure, token):
    """The error's class and, for a refusal written here, its words - never the token."""
    text = type(failure).__name__
    if isinstance(failure, ValidationError):
        said = " ".join(failure.messages)
        if token:
            said = said.replace(token, "[credential]")
        text = f"{text}: {said}"
    return text[:300]


def mirror_job(job):
    """The `knowledge_mirror` job: one application, asked for by a publish or added docs."""
    from .models import Application

    app = Application.objects.filter(pk=job.subject).select_related(
        "product__portfolio__organization"
    ).first()
    if app is not None:
        run(app)


def run(app):
    """Commit what is waiting. Returns how many commits were made."""
    from .models import KnowledgeMirror
    from .secrets import application_secret
    from .services import audit

    mirror = (
        KnowledgeMirror.objects.filter(application=app, enabled_by__isnull=False)
        .select_related("enabled_by")
        .first()
    )
    if mirror is None:
        return 0
    organization = app.product.portfolio.organization
    user = committer(app, mirror)
    if user is None:
        # Like automatic publishing: the authority it ran on is gone, so it
        # stops, says why, and waits for an owner to switch it on again.
        KnowledgeMirror.objects.filter(pk=mirror.pk).update(
            enabled_by=None,
            last_error="Mirroring stopped: the owner who switched it on no longer owns this "
            "application.",
        )
        audit(mirror.enabled_by, "mirror.stopped", app.pk, organization,
              {"reason": "not an owner"})
        return 0
    token = application_secret(app, "github_write")
    if not token:
        KnowledgeMirror.objects.filter(pk=mirror.pk).update(
            last_error="No GitHub write credential is set for this application. Set one on "
            "Credentials, then Mirror now."
        )
        return 0
    try:
        return commit_waiting(app, mirror, user, token, organization)
    except Exception as failure:
        logger.warning(
            "knowledge mirror failed",
            extra={"event": "mirror_failed", "exception_type": type(failure).__name__},
        )
        KnowledgeMirror.objects.filter(pk=mirror.pk).update(
            last_error=safe_message(failure, token)
        )
        return 0


def commit_waiting(app, mirror, user, token, organization):
    from .github_write import commit_files
    from .models import CodeDocumentation, GraphRevision, KnowledgeMirror
    from .services import audit

    made = 0
    waiting = list(
        GraphRevision.objects.filter(
            application=app, published_at__isnull=False, number__gt=mirror.last_version
        ).order_by("number")[: MAX_VERSIONS + 1]
    )
    for revision in waiting[:MAX_VERSIONS]:
        files, figures = export(app, revision, mirror)
        message = (
            f"Knowledge v{revision.number}: {figures['sources']} sources, {figures['nodes']} "
            f"nodes, {figures['relationships']} relationships ({figures['inferred']} "
            f"AI-inferred); withheld {figures['sources_withheld']} sources, "
            f"{figures['relationships_withheld']} relationships"
        )
        sha = commit_files(mirror.repository, mirror.branch, files, message, token)
        mirror.last_version, mirror.last_commit_sha = revision.number, sha
        KnowledgeMirror.objects.filter(pk=mirror.pk).update(
            last_version=revision.number, last_commit_sha=sha,
            last_committed_at=timezone.now(), last_error="",
        )
        audit(user, "mirror.committed", app.pk, organization,
              {"version": revision.number, "sha": sha, "files": len(files)})
        made += 1
    if len(waiting) > MAX_VERSIONS:
        request(app.pk)
    docs = (
        CodeDocumentation.objects.filter(
            application=app, knowledge_entry__isnull=False, knowledge_entry__active=True
        )
        .select_related("repository", "snapshot", "knowledge_entry")
        .order_by("created_at")
    )
    done = dict(mirror.mirrored_docs or {})
    files = {}
    for doc in docs:
        text = export_docs(doc, mirror)
        if text is None:
            continue
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if (done.get(str(doc.pk)) or {}).get("digest") == digest:
            continue
        path = docs_path(doc, mirror)
        files[path] = text
        done[str(doc.pk)] = {
            "digest": digest,
            "path": path.removeprefix(joined(mirror.folder) + "/") if mirror.folder else path,
            "title": f"{doc.repository.name}, snapshot {doc.snapshot.number}",
        }
    if files:
        mirror.mirrored_docs = done
        files[joined(mirror.folder, "index.md")] = index(app, mirror, mirror.last_version)
        sha = commit_files(
            mirror.repository, mirror.branch, files,
            f"Code documentation: {len(files) - 1} file(s)", token,
        )
        KnowledgeMirror.objects.filter(pk=mirror.pk).update(
            mirrored_docs=done, last_commit_sha=sha, last_committed_at=timezone.now(),
            last_error="",
        )
        audit(user, "mirror.committed", app.pk, organization,
              {"documentation": len(files) - 1, "sha": sha, "files": len(files)})
        made += 1
    return made


# ── the card ──────────────────────────────────────────────────────────────────


def state(app):
    from .models import KnowledgeMirror

    return KnowledgeMirror.objects.filter(application=app).first()


@login_required
@require_http_methods(["POST"])
def mirror_view(request, pk):
    """The card on Versions: a plain POST, owner-only. Save, switch off, or Mirror now."""
    from .workbench import access

    app, _ = access(request.user, pk, "knowledge")
    owner_of(request.user, app)
    back = f"{reverse('graph', args=[pk])}?tab=versions"
    action = request.POST.get("action", "save")
    if action == "now":
        mirror = state(app)
        if mirror is None or not mirror.enabled_by_id:
            messages.error(request, "Switch mirroring on first.")
        else:
            request_now(app)
            messages.success(request, "Asked for: the next published version not yet in Git "
                             "is committed in the background.")
        return redirect(back)
    current = state(app)
    if action == "off" and current is None:
        return redirect(back)
    enabled = action != "off" and (
        request.POST.get("enabled") == "on" or action == "on"
    )
    try:
        configure(
            request.user,
            app,
            request.POST.get("repository", current.repository if current else ""),
            request.POST.get("branch", current.branch if current else DEFAULT_BRANCH),
            request.POST.get("folder", current.folder if current else DEFAULT_FOLDER),
            enabled,
        )
    except ValidationError as refused:
        messages.error(request, " ".join(refused.messages))
        return redirect(back)
    messages.success(
        request,
        "Published versions will be committed to Git, filtered of what may not leave."
        if enabled
        else "Mirroring is off. Nothing more is committed; what is in Git stays.",
    )
    return redirect(back)


def request_now(app):
    """Mirror now: clear the last error and ask, as a publish would."""
    from .models import KnowledgeMirror

    with transaction.atomic():
        KnowledgeMirror.objects.filter(application=app).update(last_error="")
        request(app.pk, delay=timedelta(0))
