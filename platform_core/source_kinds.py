"""The kinds of source Knowledge reads, as one registry.

Documents, code repositories and tickets each had their own listing code and
their own hand-written tab, so a new kind meant a new page *and* new navigation
code, and the onboarding cycle had to know every kind by name. This is the same
pattern as `services.FEATURES`, `ontology.PACKS` and `connector_kinds.KINDS`: one
closed registry, read by the Knowledge tabs (`workspace.source_tabs`) and the
cycle's Feed stage (`lifecycle.stages`). Adding a kind is one entry here plus
its own page; nothing that draws Knowledge needs to change.

It is a way of reading, never of storing: `Document`/`KnowledgeEntry`,
`CodeRepository` and connector records stay exactly where they are, and each
kind's page keeps its own queries, rules and permission checks.

**Code is a kind of source, not a kind of knowledge** (`feeds_graph=False`): it
is read by Code Graph, never by the knowledge graph, so the cycle counts it
apart and nothing here may make the graph read it.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Kind:
    key: str
    #: The tab's label.
    label: str
    #: (one, many), for a count: "1 document", "3 repositories".
    nouns: tuple
    #: The feature that switches the kind on. Each kind is gated on its own, so
    #: an application with only one of them still reaches what it has.
    feature: str
    icon: str
    #: Its page, a url name taking the application id.
    route: str
    #: The `knowledge_view` values its tab is current on: a kind's page and the
    #: pages that read one of its rows.
    views: tuple
    #: Whether the knowledge graph reads it.
    feeds_graph: bool = True
    #: How many it holds for an application *that this person may open*
    #: (`count(app, viewer)`, through `visible_to`), or None when the kind has
    #: nothing to show there (Tickets with no ticket connector). A record an
    #: enforcing connector keeps from someone is not counted for them either:
    #: "12 tickets" to a member shown 9 says three exist they may not open.
    count: object = field(default=None, compare=False)
    #: Whether its tab shows, beyond the feature: None means always.
    shown: object = field(default=None, compare=False)
    #: Only for the people who decide what the application knows - owners and
    #: contributors - because its page is where they decide it.
    writers: bool = False
    #: Drawn after Versions rather than before Graph: the tabs follow the cycle -
    #: feed, build, check, publish - and what using the knowledge taught comes
    #: back once it has run.
    last: bool = False

    def visible(self, app):
        from .services import feature_enabled

        if not feature_enabled(self.feature, app):
            return False
        return self.shown is None or self.shown(app)

    def counted(self, count):
        return f"{count} {self.nouns[0] if count == 1 else self.nouns[1]}"


def _documents(app, viewer=None):
    from .models import KnowledgeEntry

    return (
        KnowledgeEntry.objects.filter(application=app, active=True, document__isnull=False)
        .visible_to(viewer)
        .count()
    )


def _code(app, viewer=None):
    from .models import CodeRepository

    return (
        CodeRepository.objects.filter(application=app, retired_at__isnull=True)
        .exclude(status="documentation")
        .count()
    )


def _tickets(app, viewer=None):
    from .ticket_library import tab_count

    return tab_count(app, viewer)


def _automations(app, viewer=None):
    from .automation_library import tab_count

    return tab_count(app, viewer)


def _has_automations(app):
    # Shown only where something was imported as one, so an application with no
    # automation connector - every Engineering one - never sees an empty tab.
    from .automation_library import automation_entries

    return automation_entries(app).exists()


def _learned(app, viewer=None):
    from .learning import learned_entries

    return learned_entries(app, viewer)


def _has_tickets(app):
    # The Tickets tab shows only when the application imports tickets; the tab
    # carries no count, which read as a problem whenever it was 0.
    return _tickets(app) is not None


#: In the order the tabs show them, before Graph, Quality and Versions (`last` after).
KINDS = {
    "documents": Kind(
        "documents",
        "Documents",
        ("document", "documents"),
        "knowledge",
        "document",
        "documents",
        ("sources", "documents"),
        count=_documents,
    ),
    "code": Kind(
        "code",
        "Code Repos",
        ("repository", "repositories"),
        "code_graph",
        "code-graph",
        "code-repositories",
        ("code",),
        feeds_graph=False,
        count=_code,
    ),
    "tickets": Kind(
        "tickets",
        "Tickets",
        ("ticket", "tickets"),
        "knowledge",
        "audit",
        "tickets",
        ("tickets",),
        count=_tickets,
        shown=_has_tickets,
    ),
    # Records whose header says `Type: Automation`, from any automation
    # connector (`automation_library`). Running one is ServiceOps', not this.
    "automations": Kind(
        "automations",
        "Automations",
        ("automation", "automations"),
        "knowledge",
        "play",
        "knowledge-automations",
        ("automations",),
        count=_automations,
        shown=_has_automations,
    ),
    # What using the knowledge taught, waiting for a person (`learning.py`). Its
    # count is the sources accepted from it, which feed the graph like any other.
    "learned": Kind(
        "learned",
        "Learned",
        ("learned source", "learned sources"),
        "knowledge",
        "pulse",
        "learned",
        ("learned",),
        count=_learned,
        writers=True,
        last=True,
    ),
}


def visible(app, grant=None):
    """The kinds this application's Knowledge shows this person, in tab order.

    A kind for `writers` shows only to an owner or contributor; with no grant
    to go by, it does not show.
    """
    writer = grant is not None and grant.role in {"owner", "contributor"}
    return [
        kind for kind in KINDS.values() if kind.visible(app) and (writer or not kind.writers)
    ]


def fed(app, viewer=None, counts=None):
    """[(kind, count)] for the cycle's Feed stage: every visible kind holding
    something this person may open. No viewer counts only records every member
    may open, never the hidden ones. `counts` is what the page has counted for
    this same person already (`lifecycle.held`), by kind."""
    counts = counts or {}
    found = []
    for kind in KINDS.values():
        if not kind.visible(app):
            continue
        count = (
            counts[kind.key] if kind.key in counts
            else kind.count(app, viewer) if kind.count
            else None
        )
        if count:
            found.append((kind, count))
    return found
