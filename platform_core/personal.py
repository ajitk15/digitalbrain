"""A personal workspace, and a sample one to practise and present with.

Digital Brain files everything under an organization, a portfolio and a product,
which is right for a company and three decisions too many for one person with a
note to keep. So this makes the four levels and an owner grant at once, and marks
the application as that person's own (`Application.personal_to`).

**It is an offer, taken by a person.** Nothing here is worked out from a role, a
single grant, a demonstration setting or development mode: a workspace exists, and
is drawn simply, only because somebody pressed a button. Who is offered it is who
could have made the four levels by hand - a platform administrator - on a
deployment that wrote `personal_workspaces = true` (`may_create`).

**The simple view is how a page is drawn, never who may open it.** It puts Home,
Library, Conversations and Map first and everything else under More; an owner
switches it on or off for any application, and every screen keeps its own check.

The sample workspace is made of three short, fictional notes about a studio tour
in Kyoto, kept in this file. They go through `workbench.add_knowledge`, the graph
is built by `graphs.rebuild` and published by `release.publish`, and answers come
from `workbench.retrieve`: the same code as anything else, with no model, no
credential and no network. `prepare` then asks it the question the presenter will
ask and looks for the link the Map will show, so "ready" is something that was
tried. Restarting it deletes that application and makes another; it never touches
anything else (`restart`).
"""

import logging
import re
import time
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from .models import (
    AIConfiguration,
    Application,
    ApplicationFeature,
    ApplicationGrant,
    ApplicationShortcut,
    ChatConversation,
    ChatMessage,
    Document,
    KnowledgeEntry,
    KnowledgeGraph,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
    User,
)
from .policy import applications_for, presenting
from .services import FEATURES, audit, feature_enabled
from .source_library import SAMPLE_PREFIX

logger = logging.getLogger(__name__)

OWN, SAMPLE = "own", "sample"

#: What a personal workspace starts with. The rest of the product - code, tickets,
#: incidents, connectors, the API - is one tick away on Settings → Features.
STARTS_WITH = {
    OWN: {"document_uploads", "chat", "knowledge", "usage_reports"},
    SAMPLE: {"chat", "knowledge"},
}
#: (organization, portfolio, product, application) as each is named. Nobody is asked
#: for them, and the simple view never shows the first three.
NAMES = {
    OWN: ("Personal workspace of {user}", "Personal", "Personal", "My workspace"),
    SAMPLE: ("Sample workspace of {user}", "Sample", "Sample", "Sample: Kyoto studio tour"),
}

# ── the sample ────────────────────────────────────────────────────────────────

#: What all three notes are about, so the Map has a link that means something.
SHARED_REFERENCE = "KYOTO-24"
#: Each paragraph is one line: an excerpt keeps a source's own line breaks.
#: Fictional, and the same every time. (key, title, text); the key is part of the
#: source address, which is how a fixture is told from a note somebody added.
FIXTURES = (
    (
        "itinerary",
        "Kyoto studio tour itinerary",
        f"""# Kyoto studio tour itinerary

## {SHARED_REFERENCE} Studio tour booking

A half-day visit to three small workshops in Kyoto, for six people.

## Plan for the day

- 09:30 Meet Haru at the north gate of the garden.
- 10:00 Indigo dyeing studio. You may draw, but not photograph, the pattern books.
- 11:30 Paper workshop, where each person makes two sheets.
- 12:45 Lunch at the noodle shop beside the canal.
- 14:00 The tour ends at the canal bridge.

## Cost

The tour is paid for. Lunch is not included, so carry some cash.
""",
    ),
    (
        "packing",
        "Packing note for the studio tour",
        f"""# What to bring on the Kyoto studio tour

For booking {SHARED_REFERENCE}.

Bring a sketchbook and a bottle of water. The dyeing studio has no photography, so \
a sketchbook is the only way to keep a pattern you like, and there is nowhere to \
buy a drink before lunch.

Wear shoes that slip off easily: two of the three workshops have tatami floors. \
Leave large bags at the hotel.
""",
    ),
    (
        "meeting-point",
        "Meeting point update",
        f"""# Meeting point update

Change to booking {SHARED_REFERENCE}.

The north gate is closed for repairs. Meet Haru at the east gate, beside the \
ticket office, at 09:15 instead of 09:30.

Everything after the first stop is unchanged.
""",
    ),
)
#: Asked while the sample is prepared, and offered to the presenter first.
CHECK_QUESTION = "What should I bring on the Kyoto studio tour?"
#: Words the passage that answers it must hold.
CHECK_WORDS = ("sketchbook", "water")
#: How long the sample waits for a build another worker has already claimed.
MAP_TRIES, MAP_WAIT = 20, 0.25
SAMPLE_STARTERS = (
    CHECK_QUESTION,
    "Where do we meet, and at what time?",
    f"What is booking {SHARED_REFERENCE}?",
)


@dataclass(frozen=True)
class Standing:
    """Where the sample stands, in one word the page can draw and act on."""

    #: "ready", "preparing", "search-only" or "incomplete".
    state: str
    detail: str

    @property
    def searchable(self):
        return self.state in {"ready", "preparing", "search-only"}


# ── who, and which ────────────────────────────────────────────────────────────


def may_create(user):
    """Whether this person is offered a workspace of their own here.

    Making one makes an organization, which only a platform administrator may do
    (`views.create_organization`), so nobody gains a right through this.
    """
    return bool(settings.PERSONAL_WORKSPACES and user.is_active and user.is_platform_admin)


def mine(user, kind, applications=None):
    """This person's own or sample workspace, if they may open it now."""
    if applications is not None:
        return next(
            (
                app
                for app in applications
                if app.personal_to_id == user.pk and app.personal_kind == kind
            ),
            None,
        )
    return applications_for(user).filter(personal_to=user, personal_kind=kind).first()


def is_sample(app):
    return app.personal_kind == SAMPLE


def landing(user, applications):
    """Where signing in goes: their own workspace, while they keep the simple view."""
    app = mine(user, OWN, applications)
    return app if app is not None and app.simple_view else None


# ── making one ────────────────────────────────────────────────────────────────


def create(user, kind=OWN):
    """(application, whether it was made now). Pressing the button twice makes one."""
    if not may_create(user):
        raise PermissionDenied("You may not create a workspace here.")
    try:
        with transaction.atomic():
            # Two presses at once: the second waits here, then finds the first's.
            User.objects.select_for_update().get(pk=user.pk)
            app, made = _existing(user, kind), False
            if app is None:
                app, made = _make(user, kind), True
    except IntegrityError:
        # A database with no row locks: the unique constraint chose between them.
        app, made = _existing(user, kind), False
        if app is None:
            raise
    if kind == SAMPLE:
        if presenting(user):
            # Restarted while it was being shown: this session may reach one
            # application, and it is the new one from here on.
            user.presenting_only = app.pk
        prepare(user, app)
    return app, made


def _existing(user, kind):
    app = Application.objects.filter(personal_to=user, personal_kind=kind).first()
    if app is None:
        return None
    found = mine(user, kind)
    if found is None:
        raise ValidationError(
            "You have this workspace already, but it is switched off or your access to it "
            "ended. Turn it on again under Administration → Organizations."
        )
    return found


def _make(user, kind):
    names = [name.format(user=user.username)[:120] for name in NAMES[kind]]
    product = _product_kept(user, kind)
    if product is None:
        organization = Organization.objects.create(name=names[0])
        OrganizationMember.objects.create(organization=organization, user=user, is_admin=True)
        portfolio = Portfolio.objects.create(organization=organization, name=names[1])
        product = Product.objects.create(portfolio=portfolio, name=names[2])
        audit(user, "organization.created", organization.pk, organization, {"personal": kind})
        audit(user, "portfolio.created", portfolio.pk, organization)
        audit(user, "product.created", product.pk, organization)
    organization = product.portfolio.organization
    app = Application.objects.create(
        product=product, name=names[3], personal_to=user, personal_kind=kind, simple_view=True
    )
    ApplicationGrant.objects.create(application=app, user=user, role="owner", can_approve=True)
    ApplicationFeature.objects.bulk_create(
        ApplicationFeature(application=app, key=key, enabled=False)
        for key in FEATURES
        if key not in STARTS_WITH[kind]
    )
    audit(user, "application.created", app.pk, organization, details={"personal": kind})
    if kind == OWN:
        from .ai import seed_application_ai

        # The provider chosen at setup is ready to switch on, and off until it is:
        # search needs no model, and nothing here may spend before somebody asks.
        seed_application_ai(user, app)
        AIConfiguration.objects.filter(application=app).update(enabled=False)
    else:
        # No configuration, no credential: no task here has a model to call.
        KnowledgeGraph.objects.create(application=app, auto_refresh_declined=True)
    return app


def _product_kept(user, kind):
    """Where the last one of this kind was, so a restarted sample makes no new tree."""
    last = (
        Application.everything.filter(personal_to=user, personal_kind=kind)
        .select_related("product__portfolio__organization")
        .order_by("-created_at")
        .first()
    )
    if last is None:
        return None
    product = last.product
    levels = (product, product.portfolio, product.portfolio.organization)
    kept = all(level.active and level.deleted_at is None for level in levels)
    belongs = OrganizationMember.objects.filter(
        organization=product.portfolio.organization, user=user
    ).exists()
    return product if kept and belongs else None


# ── preparing the sample ──────────────────────────────────────────────────────


def prepare(user, app):
    """Store the three notes, build and publish the Map, then try both. Safe to repeat.

    The notes come first and are enough to search: a Map that cannot be built is
    logged and said (`standing`), and takes nothing away from them.
    """
    from .workbench import add_knowledge

    if not is_sample(app) or app.personal_to_id != user.pk:
        raise PermissionDenied("Only a sample workspace can be prepared.")
    with transaction.atomic():
        held = _fixtures(app)
        for key, title, text in FIXTURES:
            if SAMPLE_PREFIX + key not in held:
                add_knowledge(user, app.pk, title, text, source=SAMPLE_PREFIX + key)
    if not _answers(user, app):
        raise ValidationError(
            "The sample notes were stored, but a search does not find them. Restart the "
            "sample; if it happens again, see the server log."
        )
    try:
        _map(user, app)
    except Exception as failure:
        logger.warning(
            "sample_map_failed",
            extra={"event": "sample_map_failed", "exception_type": type(failure).__name__},
        )
    return standing(app)


def _fixtures(app):
    return set(
        KnowledgeEntry.objects.filter(
            application=app, active=True, source__startswith=SAMPLE_PREFIX
        ).values_list("source", flat=True)
    )


def _answers(user, app):
    """Whether the presenter's question finds the passage that answers it."""
    from .workbench import retrieve

    return any(
        all(word in passage.casefold() for word in CHECK_WORDS)
        for _, _, passage in retrieve(app, CHECK_QUESTION, user)
    )


def _map(user, app):
    from .graphs import published_revision, rebuild
    from .models import GraphRevision
    from .release import publish

    if published_revision(app.pk) is not None:
        return
    # Storing the notes asked the graph lane for a build too. Whichever claims it
    # first does it, so the other waits for its version rather than failing.
    version = None
    for _ in range(MAP_TRIES):
        rebuild(app.pk)
        version = GraphRevision.objects.filter(application=app).order_by("-number").first()
        if version is not None:
            break
        time.sleep(MAP_WAIT)
    if version is None:
        raise RuntimeError("no version was saved")
    sources = {
        edge["knowledge_id"]
        for edge in version.data.get("edges", [])
        if edge.get("reference") and SHARED_REFERENCE in edge.get("evidence", "")
    }
    if len(sources) < len(FIXTURES):
        raise RuntimeError("the shared reference does not join the sample notes")
    publish(user, app, version.number, "The sample workspace's first version.")
    audit(user, "graph.published", app.pk, app.product.portfolio.organization,
          details={"version": version.number, "personal": SAMPLE})


def standing(app):
    """What works in this sample now, from what is stored."""
    from .graphs import published_revision

    if len(_fixtures(app)) < len(FIXTURES):
        return Standing(
            "incomplete", "Some of the sample notes are missing. Restart the sample to put "
            "them back."
        )
    if published_revision(app.pk) is not None:
        return Standing("ready", "Search and the Map are ready.")
    status = (
        KnowledgeGraph.objects.filter(application=app).values_list("status", flat=True).first()
    )
    if status in {"queued", "building"}:
        return Standing("preparing", "Search is ready. The Map is still being drawn.")
    return Standing(
        "search-only",
        "Search is ready. The Map could not be drawn, so this demo is running without it.",
    )


def restart(user):
    """Delete this person's sample and make it again. Returns the new application.

    Not the organization reset (`demo_reset`), which keeps documents and settings:
    a sample is disposable, so it goes whole, and nothing but the application this
    person's row marks as their sample is ever handed to `hierarchy.delete`.
    """
    from . import hierarchy

    if not may_create(user):
        raise PermissionDenied("You may not restart the sample workspace.")
    app = Application.objects.filter(personal_to=user, personal_kind=SAMPLE).first()
    if app is not None:
        # Outside any transaction of ours: files are removed after its commit.
        hierarchy.delete(user, app, app.name, require_disabled=False)
    return create(user, SAMPLE)[0]


def held(app, user):
    """What restarting the sample removes, counted for the confirmation."""
    entries = KnowledgeEntry.objects.filter(application=app, active=True)
    added = entries.exclude(source__startswith=SAMPLE_PREFIX).count()
    return {
        "fixtures": len(FIXTURES),
        "added": added,
        "questions": ChatConversation.objects.filter(application=app).count(),
    }


# ── the simple view ───────────────────────────────────────────────────────────


def set_simple(user, app, on):
    """An owner's choice for an application, already checked by the view."""
    if app.simple_view == on:
        return
    Application.objects.filter(pk=app.pk).update(simple_view=on)
    app.simple_view = on
    audit(
        user,
        "application.simple_view_on" if on else "application.simple_view_off",
        app.pk,
        app.product.portfolio.organization,
    )


@dataclass(frozen=True)
class Milestone:
    label: str
    about: str
    done: bool


def milestones(app, user, sources):
    """The three first steps, from what has really happened. `sources` is how many
    sources this person could search here now."""
    asked = ChatMessage.objects.filter(
        application=app, user=user, role="assistant", status="complete"
    ).exclude(citations=[]).exists()
    opened = ApplicationShortcut.objects.filter(
        user=user, application=app, source_opened_at__isnull=False
    ).exists()
    return (
        Milestone("Add material", "Write a note or add a file.", bool(sources)),
        Milestone("Find a passage", "Ask about it in your own words.", asked),
        Milestone("Open the source", "Check the words where they were written.", opened),
    )


def source_opened(user, app):
    """Remember the first time a person checked an answer against its source here."""
    now = timezone.now()
    row, made = ApplicationShortcut.objects.get_or_create(
        user=user, application=app, defaults={"source_opened_at": now}
    )
    if not made and row.source_opened_at is None:
        ApplicationShortcut.objects.filter(pk=row.pk).update(source_opened_at=now)


# ── questions worth asking ────────────────────────────────────────────────────

#: How many readable sources a page's suggestions are made from, and how much of
#: each is read to find a heading.
STARTER_SOURCES = 3
STARTER_CHARACTERS = 6000
_HEADING = re.compile(r"^#{2,4}\s+(.{3,60}?)\s*#*$", re.MULTILINE)
#: Headings every document has, which say nothing about this one.
_DULL = {
    "overview", "introduction", "summary", "contents", "table of contents", "purpose",
    "scope", "references", "notes", "background", "appendix", "document control",
}


#: A longer title is left out of a starter, and its first heading asked about instead.
STARTER_TITLE = 48


def starters(app, user):
    """Up to three questions this person's own readable sources can answer.

    From titles and headings, with no model: a question is offered because the
    words in it are in a source, not because applications like this one usually
    have an answer. Nothing readable offers nothing, and the page says how to add
    something. Only what they may open and an answer may read is looked at.

    A title is quoted, so "My travel notes" reads as a name rather than as words
    of the sentence; a search reads past the marks (`ranking.words`).
    """
    from django.db.models.functions import Substr

    if is_sample(app):
        return list(SAMPLE_STARTERS) if _fixtures(app) else []
    recent = (
        KnowledgeEntry.objects.filter(application=app)
        .answerable()
        .visible_to(user)
        .order_by("-created_at")
        .annotate(opening=Substr("content", 1, STARTER_CHARACTERS))
        .defer("content")[:STARTER_SOURCES]
    )
    found = []
    for entry in recent:
        title = _name(entry.title)
        if not title:
            continue
        own = title.casefold()
        headings = [
            heading.strip(" .:*_`")
            for heading in _HEADING.findall(entry.opening)
        ]
        heading = next(
            (
                text for text in headings
                if text and text.casefold() not in _DULL and text.casefold() != own
            ),
            "",
        )
        if len(title) > STARTER_TITLE:
            # A long file name cut short reads as nonsense inside a question.
            if heading:
                found.append(f"What do my notes say about {heading}?")
            continue
        found.append(
            f"What does “{title}” say about {heading}?" if heading
            else f"What does “{title}” say?"
        )
    return list(dict.fromkeys(found))


def _name(title):
    """A title as it reads inside a question: no folder, no file ending."""
    name = title.replace("\\", "/").rsplit("/", 1)[-1]
    return re.sub(r"\.[A-Za-z0-9]{1,8}$", "", name).strip()


# ── the simple home ───────────────────────────────────────────────────────────

#: Rows in each of the home's two lists.
RECENT = 4


def home(app, grant, user):
    """What a simple workspace's home draws: resume, recent sources, one next action."""
    from . import attention
    from .documents import can_add_sources
    from .graphs import published_revision
    from .source_library import intake_running, source_state, waiting_documents
    from .workbench import retention_days

    knows = feature_enabled("knowledge", app)
    entries = KnowledgeEntry.objects.filter(application=app, active=True).visible_to(user)
    searchable = entries.answerable().count() if knows else 0
    documents = Document.objects.filter(application=app).exclude(status="deleted")
    waiting = list(documents.exclude(status="ready").order_by("-created_at")[:RECENT])
    reading = intake_running() if waiting_documents(waiting) else True
    recent = []
    for document in waiting:
        recent.append(
            {
                "title": document.name,
                "document": document,
                "entry": None,
                "state": source_state(document, None, knows, reading),
                "at": document.created_at,
            }
        )
    for entry in (
        entries.select_related("document").defer("content").order_by("-created_at")[:RECENT]
        if knows
        else ()
    ):
        recent.append(
            {
                "title": entry.document.name if entry.document else entry.title,
                "document": entry.document,
                "entry": entry,
                "state": source_state(entry.document, entry, knows),
                "at": entry.created_at,
            }
        )
    recent.sort(key=lambda row: row["at"], reverse=True)
    steps = milestones(app, user, searchable)
    # One past its retention is deleted when Chat is next opened, so it is not offered.
    days = retention_days(app)
    kept_since = timezone.now() - timedelta(days=days) if days else None
    writes = attention.writes(grant)
    # Work that stops without this person: a plan to review, an import that failed, a
    # source to check. Files that could not be read are said beside the name already.
    files = reverse("documents", args=[app.pk])
    waiting_here = [
        item for item in attention.items(user, [app], {app.pk: grant}, cycle=False)
        if item.url != files
    ]
    return {
        "attention": waiting_here[: attention.MAX_ITEMS],
        "attention_total": len(waiting_here),
        "searchable": searchable,
        "in_progress": documents.filter(status__in=Document.IN_FLIGHT).count(),
        "could_not_read": documents.filter(status="failed").count(),
        "recent": recent[:RECENT],
        "questions": [
            asked for asked in attention.questions(user, [app], limit=RECENT)
            if kept_since is None or asked.updated_at >= kept_since
        ],
        "milestones": steps,
        "next_step": next((step for step in steps if not step.done), None),
        "can_write": writes and knows,
        "can_upload": can_add_sources(app, grant),
        "published": published_revision(app.pk) if knows else None,
        "can_ask": feature_enabled("chat", app) and knows,
    }


#: Rows the Map's list draws before it stops.
MAP_ROWS = 40


def map_list(drawn):
    """What the Map draws, as rows of text: each shared name, and who names it.

    The same nodes and edges (`graphs.graph_map`), already this person's copy. A
    name only one source uses joins nothing and is left out, as the Map hides it.
    """
    if not drawn:
        return []
    nodes = {node["id"]: node for node in drawn.get("nodes", [])}
    named = {}
    for edge in drawn.get("edges", []):
        for end, other in ((edge["target"], edge["source"]), (edge["source"], edge["target"])):
            source, hub = nodes.get(other), nodes.get(end)
            if source and hub and source.get("knowledge_id") and not hub.get("knowledge_id"):
                example = (edge.get("examples") or [edge])[0]
                named.setdefault(end, {})[other] = {
                    "knowledge_id": source["knowledge_id"],
                    "label": source.get("title") or source["label"],
                    "line": example.get("line"),
                }
    rows = [
        {"label": nodes[hub]["label"], "kind": nodes[hub]["kind"], "sources": list(found.values())}
        for hub, found in named.items()
        if len(found) > 1
    ]
    # A reference first, as the Map opens on them; then whatever joins the most.
    rows.sort(key=lambda row: (row["kind"] != "reference", -len(row["sources"]), row["label"]))
    return rows[:MAP_ROWS]
