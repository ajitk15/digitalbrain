"""A personal workspace: one person's own notes and files, drawn simply.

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
"""

import re
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import (
    AIConfiguration,
    Application,
    ApplicationFeature,
    ApplicationGrant,
    ApplicationShortcut,
    ChatMessage,
    Document,
    KnowledgeEntry,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
    User,
)
from .policy import application_for, applications_for
from .services import FEATURES, audit, feature_enabled

#: `Application.personal_kind` of a workspace made here. Rows from before the sample
#: workspace was removed may hold "sample": those are ordinary applications now.
OWN = "own"

#: What a personal workspace starts with. The rest of the product - code, tickets,
#: incidents, connectors, the API - is one tick away on Settings → Features.
STARTS_WITH = {"document_uploads", "chat", "knowledge", "usage_reports"}
#: (organization, portfolio, product, application) as each is named. Nobody is asked
#: for them, and the simple view never shows the first three.
NAMES = ("Personal workspace of {user}", "Personal", "Personal", "My workspace")


# ── who, and which ────────────────────────────────────────────────────────────


def may_create(user):
    """Whether this person is offered a workspace of their own here.

    Making one makes an organization, which only a platform administrator may do
    (`views.create_organization`), so nobody gains a right through this.
    """
    return bool(settings.PERSONAL_WORKSPACES and user.is_active and user.is_platform_admin)


def mine(user, applications=None):
    """This person's own workspace, if they may open it now."""
    if applications is not None:
        return next(
            (
                app
                for app in applications
                if app.personal_to_id == user.pk and app.personal_kind == OWN
            ),
            None,
        )
    return applications_for(user).filter(personal_to=user, personal_kind=OWN).first()


def landing(user, applications):
    """Where signing in goes: their own workspace, while they keep the simple view."""
    app = mine(user, applications)
    return app if app is not None and app.simple_view else None


# ── making one ────────────────────────────────────────────────────────────────


def create(user):
    """(application, whether it was made now). Pressing the button twice makes one."""
    if not may_create(user):
        raise PermissionDenied("You may not create a workspace here.")
    try:
        with transaction.atomic():
            # Two presses at once: the second waits here, then finds the first's.
            User.objects.select_for_update().get(pk=user.pk)
            app, made = _existing(user), False
            if app is None:
                app, made = _make(user), True
    except IntegrityError:
        # A database with no row locks: the unique constraint chose between them.
        app, made = _existing(user), False
        if app is None:
            raise
    return app, made


def _existing(user):
    app = Application.objects.filter(personal_to=user, personal_kind=OWN).first()
    if app is None:
        return None
    found = mine(user)
    if found is None:
        raise ValidationError(
            "You have this workspace already, but it is switched off or your access to it "
            "ended. Turn it on again under Administration → Organizations."
        )
    return found


def _make(user):
    names = [name.format(user=user.username)[:120] for name in NAMES]
    product = _product_kept(user)
    if product is None:
        organization = Organization.objects.create(name=names[0])
        OrganizationMember.objects.create(organization=organization, user=user, is_admin=True)
        portfolio = Portfolio.objects.create(organization=organization, name=names[1])
        product = Product.objects.create(portfolio=portfolio, name=names[2])
        audit(user, "organization.created", organization.pk, organization, {"personal": OWN})
        audit(user, "portfolio.created", portfolio.pk, organization)
        audit(user, "product.created", product.pk, organization)
    organization = product.portfolio.organization
    app = Application.objects.create(
        product=product, name=names[3], personal_to=user, personal_kind=OWN, simple_view=True
    )
    ApplicationGrant.objects.create(application=app, user=user, role="owner", can_approve=True)
    ApplicationFeature.objects.bulk_create(
        ApplicationFeature(application=app, key=key, enabled=False)
        for key in FEATURES
        if key not in STARTS_WITH
    )
    audit(user, "application.created", app.pk, organization, details={"personal": OWN})
    from .ai import seed_application_ai

    # The provider chosen at setup is ready to switch on, and off until it is:
    # search needs no model, and nothing here may spend before somebody asks.
    seed_application_ai(user, app)
    AIConfiguration.objects.filter(application=app).update(enabled=False)
    return app


def _product_kept(user):
    """Where a deleted one was filed, so making it again makes no second tree."""
    last = (
        Application.everything.filter(personal_to=user, personal_kind=OWN)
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


@login_required
@require_POST
def create_workspace(request):
    """"Start with my notes": one press, then its home with a note to write."""
    try:
        app, _ = create(request.user)
    except ValidationError as refused:
        messages.error(request, " ".join(refused.messages))
        return redirect("overview")
    if not app.simple_view:
        set_simple(request.user, app, True)
    return redirect("application", pk=app.pk)


@login_required
@require_POST
def simple_view(request, pk):
    """An owner draws their application simply, or in full. Nothing else changes."""
    app, _ = application_for(request.user, pk, owner=True)
    set_simple(request.user, app, request.POST.get("simple") == "1")
    messages.success(
        request,
        "This workspace now shows Home, Library, Conversations and Map first."
        if app.simple_view
        else "The full workspace is shown. Settings → Appearance brings the simple view back.",
    )
    return redirect("application", pk=app.pk)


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
