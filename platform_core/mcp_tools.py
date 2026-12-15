"""More read-only tools for the MCP server (`api.mcp`).

The server used to offer two tools: graph search and a saved triage brief. These
four make it useful from an IDE or another agent without widening anything:

- `fetch_source` - a window of one source's text, only an answerable source
  (active, not restricted) the token's user may be shown (`permissions.permitted`);
- `search_code` - the newest indexed snapshot of each repository, by words, under
  the `code_graph` feature;
- `incident_context` - what the operations graph connects to an incident, the
  walk triage's own pack reads, under `service_ops`;
- `release_status` - which knowledge version answers, the newest draft and its
  release check, and what moved.

**None calls a model**, so none spends; each runs the same `access` checks a
browser request runs, as the token's user, and a feature switched off or a grant
revoked closes it at once. A failure is a tool result with `isError`, never a
protocol error, and names nothing it may not show: an id the user cannot read is
"not found", as everywhere else.
"""

import uuid

from django.core.exceptions import PermissionDenied
from django.http import Http404

SOURCE_WINDOW = 6000
CODE_MATCHES = 10
LINES_PER_FILE = 3
LINE_CHARACTERS = 200
CONTEXT_ITEMS = 12
EXCERPT_CHARACTERS = 600


class ToolError(Exception):
    """A tool's failure, as the caller may read it."""


TOOLS = [
    {
        "name": "fetch_source",
        "description": (
            "Read part of one knowledge source by id, as search results name it. Only an "
            "active source not restricted from AI that this token's user may be shown. "
            "Pass the returned next_offset to read on."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_id": {"type": "string"},
                "offset": {"type": "integer", "minimum": 0},
            },
            "required": ["source_id"],
        },
    },
    {
        "name": "search_code",
        "description": (
            "Search the newest indexed snapshot of each of the application's repositories "
            "by words. Returns the best files with their matching lines."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": CODE_MATCHES},
            },
            "required": ["query"],
        },
    },
    {
        "name": "incident_context",
        "description": (
            "What the operations graph connects to one incident: the changes before it, "
            "similar incidents and their confirmed causes, runbook passages, articles and "
            "automations - each verified against its record now."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"incident_id": {"type": "string"}},
            "required": ["incident_id"],
        },
    },
    {
        "name": "release_status",
        "description": (
            "Which knowledge version answers now, the newest version and its release "
            "check, and whether sources have moved since."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
]
NAMES = {tool["name"] for tool in TOOLS}


def _identity(value):
    try:
        return uuid.UUID(str(value or ""))
    except (ValueError, AttributeError, TypeError):
        return None


def _access(user, app, feature):
    from .workbench import access

    try:
        access(user, app.pk, feature)
    except (PermissionDenied, Http404):
        raise ToolError(f"This token's user cannot use {feature.replace('_', ' ')} here.") from None


def fetch_source(user, app, arguments):
    from .models import KnowledgeEntry
    from .permissions import permitted

    _access(user, app, "knowledge")
    identity = _identity(arguments.get("source_id"))
    entry = (
        KnowledgeEntry.objects.answerable().filter(application=app, pk=identity).first()
        if identity
        else None
    )
    if entry is None or not permitted(entry, user):
        raise ToolError("No such source.")
    offset = arguments.get("offset") or 0
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ToolError("offset must be a whole number.")
    text = entry.content[offset : offset + SOURCE_WINDOW]
    following = offset + len(text)
    return {
        "source_id": str(entry.pk),
        "title": entry.title,
        "offset": offset,
        "length": len(entry.content),
        "text": text,
        "next_offset": following if following < len(entry.content) else None,
    }


def _newest_snapshots(app):
    from .models import CodeSnapshot

    newest = {}
    for snapshot in CodeSnapshot.objects.filter(repository__application=app).select_related(
        "repository"
    ).order_by("repository_id", "-number"):
        newest.setdefault(snapshot.repository_id, snapshot)
    return list(newest.values())


def search_code(user, app, arguments):
    from .agent_runtime.code_tools import terms_of
    from .models import CodeFile

    _access(user, app, "code_graph")
    terms = terms_of(arguments.get("query"))
    if not terms:
        raise ToolError("Provide words to search for.")
    limit = arguments.get("limit")
    limit = limit if isinstance(limit, int) and 1 <= limit <= CODE_MATCHES else CODE_MATCHES
    snapshots = {snapshot.pk: snapshot for snapshot in _newest_snapshots(app)}
    ranked = []
    rows = CodeFile.objects.filter(snapshot_id__in=snapshots).values_list(
        "snapshot_id", "path", "content"
    )
    for snapshot_id, path, content in rows.iterator():
        lowered, place = content.lower(), path.lower()
        present = [term for term in terms if term in lowered or term in place]
        if present:
            hits = sum(lowered.count(term) for term in present)
            ranked.append((-len(present), -hits, path, snapshot_id, content))
    ranked.sort(key=lambda row: row[:3])
    files = []
    for _, _, path, snapshot_id, content in ranked[:limit]:
        scored = []
        for number, line in enumerate(content.splitlines(), start=1):
            count = sum(term in line.lower() for term in terms)
            if count:
                scored.append((-count, number, line.strip()[:LINE_CHARACTERS]))
        scored.sort()
        snapshot = snapshots[snapshot_id]
        files.append(
            {
                "repository": snapshot.repository.name,
                "snapshot": snapshot.number,
                "path": path,
                "lines": [
                    {"line": number, "text": text}
                    for _, number, text in sorted(scored[:LINES_PER_FILE], key=lambda r: r[1])
                ],
            }
        )
    return {"query": " ".join(terms), "matches": len(ranked), "files": files}


def incident_context(user, app, arguments):
    from .permissions import permitted
    from .serviceops import incident_queryset, verified
    from .serviceops_triage import evidence_pack

    _access(user, app, "service_ops")
    identity = _identity(arguments.get("incident_id"))
    incident = incident_queryset(app).filter(pk=identity).first() if identity else None
    if incident is None or not verified(incident) or not permitted(incident, user):
        raise ToolError("No such incident.")
    pack, _ = evidence_pack(app, incident, viewer=user)
    rows = [row for row in pack if row["id"] != str(incident.pk)][:CONTEXT_ITEMS]
    return {
        "incident_id": str(incident.pk),
        "title": incident.title,
        "items": [
            {
                "id": row["id"],
                "kind": row["kind"],
                "title": row["title"],
                "found_via": row.get("path") or "",
                "excerpt": row["excerpt"][:EXCERPT_CHARACTERS],
            }
            for row in rows
        ],
    }


def release_status(user, app, arguments):
    from .lifecycle import summary

    _access(user, app, "knowledge")
    state = summary(app)

    def described(revision):
        if revision is None:
            return None
        return {
            "version": revision.number,
            "published": bool(revision.published_at),
            "release_check": getattr(revision, "release_state", "") or "",
        }

    return {
        "answering": described(state.published),
        "newest": described(state.latest),
        "draft_ready": described(state.draft),
        "published_behind_sources": state.behind,
        "sources_moved": state.moved,
    }


HANDLERS = {
    "fetch_source": fetch_source,
    "search_code": search_code,
    "incident_context": incident_context,
    "release_status": release_status,
}


def call(name, user, app, arguments):
    """(payload, None) or (None, message) for one of `TOOLS`."""
    try:
        return HANDLERS[name](user, app, arguments if isinstance(arguments, dict) else {}), None
    except ToolError as failure:
        return None, str(failure)
