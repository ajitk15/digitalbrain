"""What the Overview shows: where to start in each application, and what needs you.

The Overview used to count organizations and applications and link each one to
its knowledge. Neither tells somebody arriving what to do. This answers two
questions instead, for the applications the person holds a grant on:

* what can I do here - one action per enabled part of the product;
* what is waiting on me - a plan to review, a run to carry on, a failed run or
  import, ideas to assess, a version to publish or a source to resync, setup to
  finish.

Everything is scoped by the caller's own grants. An item only appears for
someone who can act on it: plans for approvers, imports for owners, assessments
for anyone but a viewer. Read-only: nothing here writes.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Count, Exists, Min, OuterRef, Q
from django.urls import reverse
from django.utils import timezone

from .models import (
    ApplicationGrant,
    ChatConversation,
    Connector,
    Document,
    FactoryRun,
    KnowledgeEntry,
    TriageHypothesis,
    TriageRun,
)
from .services import AREA_ICONS, AREA_LABELS, feature_enabled, prime_features, purposes

#: How long a failed run stays on the list. After that it is history, and the
#: run list is where history lives.
FAILED_RUN_WINDOW = timedelta(days=14)
#: The Overview shows this many; the rest are on the full list, one click away.
MAX_ITEMS = 8
#: Unfinished applications whose setup is read in full for their item: the
#: rest get an item that says only that setup is not finished. Reading every
#: one cost about fourteen queries each - 1.4 s for an Overview of 500
#: applications (`manage.py bench_overview`, tracker G1) - to draw at most
#: MAX_ITEMS items. An application's own home always reads its own.
SETUP_DETAIL = MAX_ITEMS

#: A grant's role as a person reads it.
ROLES = dict(ApplicationGrant.Role.choices)

#: What kind of thing is waiting, in the order the full list offers them as
#: filters. A kind is a fixed label, never data.
KINDS = {
    "review": "Plans to review",
    "delivery": "Runs to carry on",
    "failure": "Failures",
    "assessment": "Ideas to assess",
    "knowledge": "Knowledge to publish or resync",
    "setup": "Setup to finish",
    "screening": "Watches past their threshold",
}


@dataclass(frozen=True)
class Action:
    label: str
    url: str
    icon: str
    #: One word for a row of applications, where the row says which one.
    short: str = ""
    #: What somebody gets from it, for a page with room to say so.
    about: str = ""


@dataclass(frozen=True)
class Item:
    application: object
    text: str
    url: str
    icon: str
    action: str
    #: "attention" for something waiting on a decision, "problem" for a failure.
    tone: str = "attention"
    #: Which of `KINDS` this is, for filtering the full list.
    kind: str = "review"


def actions(app, role=""):
    """Where to start, one per enabled part of the product, most specific first.

    Named for what `role` may do there: a viewer reads analyses and
    investigations and starts neither (`policy.CAPABILITIES`), so inviting one
    to "Triage an incident" opened a page with no such button.
    """
    reads = role == ApplicationGrant.Role.VIEWER
    found = []
    if feature_enabled("code_factory", app):
        found.append(
            Action(
                "View ticket analyses" if reads else "Analyze a ticket",
                reverse("plans", args=[app.pk]),
                "code",
                "Analyses" if reads else "Analyze",
                "Read each ticket's gaps, its plan and the evidence behind them."
                if reads
                else "Compare a ticket with the code and what is published, then plan the change.",
            )
        )
    if feature_enabled("service_ops", app) and feature_enabled("knowledge", app):
        found.append(
            Action(
                "View investigations" if reads else "Triage an incident",
                reverse("serviceops", args=[app.pk]),
                "pulse",
                "Incidents" if reads else "Triage",
                "Read what was found for each incident and what people confirmed."
                if reads
                else "Gather past incidents, changes and runbooks, and see what to check first.",
            )
        )
    if feature_enabled("chat", app):
        found.append(
            Action(
                "Ask a question",
                reverse("chat", args=[app.pk]),
                "chat",
                "Ask",
                "Every answer links to the passage it came from.",
            )
        )
    if feature_enabled("knowledge", app):
        found.append(
            Action(
                "Explore knowledge",
                reverse("graph", args=[app.pk]),
                "knowledge",
                "Explore",
                "See what its documents, tickets and components have in common.",
            )
        )
    return found


def cards(apps, user=None, grants=None):
    """Each application with what it is for and where this person starts in it.

    `grants` is this person's own, {application id: grant}, where the caller has
    read them."""
    apps = list(apps)
    roles = (
        {app_id: grant.role for app_id, grant in grants.items()}
        if grants is not None
        else dict(
            ApplicationGrant.objects.filter(user=user, application__in=apps).values_list(
                "application_id", "role"
            )
        )
        if user is not None
        else {}
    )
    prime_features(apps)
    return [
        {
            "application": app,
            "purposes": [
                {"key": purpose, "label": AREA_LABELS[purpose], "icon": AREA_ICONS[purpose]}
                for purpose in purposes(app)
            ],
            "actions": actions(app, roles.get(app.pk, "")),
            "role": ROLES.get(roles.get(app.pk, ""), ""),
        }
        for app in apps
    ]


def rows(apps, waiting, states, marks):
    """Each card of `cards` with where its application stands, for a list of them.

    Nothing is read here: `waiting` is `items` for this person, `states` is
    {application id: `lifecycle.summary`} and `marks` their `shortcuts.marks`.
    """
    counted = Counter(item.application.pk for item in waiting)
    for card in apps:
        pk = card["application"].pk
        mark = marks.get(pk)
        card.update(
            state=states.get(pk),
            waiting=counted[pk],
            pinned=bool(mark and mark.pinned_at),
            visited_at=mark.visited_at if mark else None,
        )
    return apps


def questions(user, apps, limit=3):
    """The conversations this person was in last, in applications they may open now.

    Their own, so nothing here is anybody else's; an application whose grant
    ended, or whose chat is switched off, takes its conversations with it.
    """
    open_to = [
        app.pk for app in apps if feature_enabled("chat", app) and feature_enabled("knowledge", app)
    ]
    if not open_to:
        return []
    return list(
        ChatConversation.objects.filter(user=user, application__in=open_to)
        .select_related("application")
        .only("title", "updated_at", "application__name")[:limit]
    )


def next_task(found, starts, role):
    """The one thing this person's home puts first, as (item, start action).

    What waits on them, most pressing first. Setup waits on an owner alone, so
    anyone else is pointed at their own work instead: the question a viewer can
    ask, or the first thing a contributor can start.
    """
    for item in found:
        if item.kind != "setup" or role == ApplicationGrant.Role.OWNER:
            return item, None
    if role == ApplicationGrant.Role.VIEWER:
        starts = sorted(starts, key=lambda action: action.icon != "chat")
    return None, starts[0] if starts else None


def writes(grant):
    """Whether this grant may add, retry or remove a source."""
    return grant.role in {ApplicationGrant.Role.OWNER, ApplicationGrant.Role.CONTRIBUTOR}


def items(user, apps, grants=None, states=None, cycle=True):
    """What is waiting on this person, most pressing first.

    `grants` ({application id: this person's grant}) and `states`
    ({application id: `lifecycle.summary`}) are what the page has read already in
    this request; anything missing is read here. `cycle=False` leaves out setup and
    publishing, which a workspace drawn simply keeps under More (`personal.home`).

    All of it: the caller shows the first MAX_ITEMS and says how many there are,
    so a long list is never cut short without saying so. Each query is bounded in
    the database - live states, a recent window, the latest run per incident -
    rather than loading history and discarding it here.
    """
    from .factory_views import self_approval_allowed

    apps = list(apps)
    if not apps:
        return []
    # Every rule below asks about features: read them for all at once.
    prime_features(apps)
    if grants is None:
        grants = {
            grant.application_id: grant
            for grant in ApplicationGrant.objects.filter(user=user, application__in=apps)
        }
    by_id = {app.pk: app for app in apps}
    found = []

    recent = timezone.now() - FAILED_RUN_WINDOW
    factory_apps = [
        app for app in apps if app.pk in grants and feature_enabled("code_factory", app)
    ]
    runs = (
        FactoryRun.objects.filter(application__in=factory_apps)
        .filter(
            Q(status__in=["awaiting_review", "prepared"])
            | Q(status="failed", finished_at__gte=recent)
        )
        .select_related("plan")
        .order_by("-created_at")
    )
    # A run names its ticket: not one this person may not open (`hidden_tickets`).
    from .code_factory import hidden_tickets

    hidden = hidden_tickets(factory_apps, user)
    for run in runs:
        if (run.application_id, run.ticket_url) in hidden:
            continue
        app = by_id[run.application_id]
        grant = grants[app.pk]
        url = reverse("run-detail", args=[app.pk, run.pk])
        name = f"Run {run.number} · {run.ticket_external_id or run.ticket_title[:40]}"
        mine = user.pk in {run.requested_by_id, run.acting_user_id}
        plan_status = run.plan.status if run.plan else ""
        # The same rule the approval screen enforces: an author may not review
        # their own plan unless this deployment allows self-approval. The
        # prompt once invited authors to a review the screen then refused.
        may_review = grant.can_approve and (
            run.plan is None or run.plan.author_id != user.pk or self_approval_allowed()
        )
        if run.status == "awaiting_review" and plan_status == "pending" and may_review:
            found.append(
                Item(
                    app,
                    f"{name}: a plan is waiting for your review",
                    url,
                    "code",
                    "Review the plan",
                    kind="review",
                )
            )
        elif (
            run.status == "awaiting_review"
            and plan_status == "approved"
            and (mine or grant.can_approve)
        ):
            found.append(
                Item(
                    app,
                    f"{name}: approved, waiting for its next step",
                    url,
                    "code",
                    "Carry on",
                    kind="delivery",
                )
            )
        elif run.status == "prepared" and (mine or grant.can_approve):
            found.append(
                Item(
                    app,
                    f"{name}: ready to open a pull request",
                    url,
                    "github",
                    "Open it",
                    kind="delivery",
                )
            )
        elif run.status == "failed" and mine:
            found.append(
                Item(
                    app, f"{name}: failed", url, "error", "See why", tone="problem", kind="failure"
                )
            )

    owned = [app for app in apps if getattr(grants.get(app.pk), "role", "") == "owner"]
    for connector in Connector.objects.filter(
        application__in=owned, enabled=True, last_status="failed"
    ).order_by("name"):
        app = by_id[connector.application_id]
        if feature_enabled("connectors", app):
            found.append(
                Item(
                    app,
                    f"{connector.name} import failed",
                    reverse("connectors", args=[app.pk]),
                    "plug",
                    "See why",
                    tone="problem",
                    kind="failure",
                )
            )

    # A document that could not be read answers nothing, and only its own page
    # said so: whoever uploaded it and left never heard. It waits until somebody
    # retries or removes it, so it has no window.
    writers = [app for app in apps if app.pk in grants and writes(grants[app.pk])]
    for app_id, count in (
        Document.objects.filter(application__in=writers, status="failed")
        .values_list("application_id")
        .annotate(count=Count("pk"))
        .order_by("application_id")
    ):
        app = by_id[app_id]
        if feature_enabled("knowledge", app):
            found.append(
                Item(
                    app,
                    f"{count} document{'' if count == 1 else 's'} could not be read",
                    reverse("documents", args=[app.pk]),
                    "error",
                    "See why",
                    tone="problem",
                    kind="failure",
                )
            )

    # Sources this person was asked to check. Read through `visible_to`: one the
    # source system closes to them is not their work any more.
    for row in (
        KnowledgeEntry.objects.filter(
            application__in=writers,
            active=True,
            reviews__assigned_to=user,
            reviews__confirmed_at__isnull=True,
        )
        .visible_to(user)
        .values("application_id")
        .annotate(count=Count("pk"), due=Min("reviews__due_on"))
        .order_by("application_id")
    ):
        app = by_id[row["application_id"]]
        if feature_enabled("knowledge", app):
            late = row["due"] < timezone.localdate()
            found.append(
                Item(
                    app,
                    f"{row['count']} source{'' if row['count'] == 1 else 's'} to check, "
                    f"{'was due' if late else 'due'} {row['due']:%d %b}",
                    reverse("knowledge-health", args=[app.pk]) + "#stale",
                    "document",
                    "Check them",
                    tone="problem" if late else "attention",
                    kind="knowledge",
                )
            )

    # Records an enforcing connector has not checked for `EXPIRES_HOURS`: closed
    # to every answer, owners' included, until an import checks them again. Only
    # what has waited that long - a record imported a minute ago is closed too,
    # correctly, and is no news (`permissions.backlog`).
    from .permissions import SUPPORTED, backlog

    for connector in Connector.objects.filter(
        application__in=owned, enabled=True, enforce_permissions=True, kind__in=SUPPORTED
    ).order_by("name"):
        app = by_id[connector.application_id]
        if not feature_enabled("connectors", app):
            continue
        overdue = backlog(connector, app)["overdue"]
        if overdue:
            found.append(
                Item(
                    app,
                    f"{connector.name}: {overdue} record{'' if overdue == 1 else 's'}"
                    " hidden from answers, permission check overdue",
                    reverse("connectors", args=[app.pk]),
                    "lock",
                    "See why",
                    tone="problem",
                    kind="failure",
                )
            )

    assessors = [
        app
        for app in apps
        if getattr(grants.get(app.pk), "role", "viewer") != "viewer"
        and feature_enabled("service_ops", app)
        and feature_enabled("knowledge", app)
    ]
    # Each incident's latest run only, as the ServiceOps list counts them: ideas
    # on a run that a newer one replaced are not waiting on anyone. Counted in
    # the database, so the cost does not grow with every run ever made.
    newer = TriageRun.objects.filter(
        application_id=OuterRef("application_id"),
        incident_id=OuterRef("incident_id"),
        number__gt=OuterRef("number"),
    )
    unassessed = TriageHypothesis.objects.filter(run=OuterRef("pk"), verdicts__isnull=True)
    # Not a run about an incident its source system hides from this person: the
    # list this opens leaves it out, so counting it would send them to nothing.
    hidden = (
        KnowledgeEntry.objects.filter(application__in=assessors).hidden_ids(user)
        if assessors
        else set()
    )
    waiting = dict(
        TriageRun.objects.filter(application__in=assessors, status="completed")
        .filter(~Exists(newer), Exists(unassessed))
        .exclude(incident__in=hidden)
        .order_by()
        .values("application_id")
        .annotate(count=Count("pk"))
        .values_list("application_id", "count")
    )
    for app_id, count in waiting.items():
        app = by_id[app_id]
        found.append(
            Item(
                app,
                f"{count} triaged incident{'s' if count != 1 else ''} "
                "with ideas nobody has assessed",
                reverse("serviceops", args=[app.pk]) + "?show=unassessed",
                "pulse",
                "Assess them",
                kind="assessment",
            )
        )

    # The knowledge cycle's waiting work (`lifecycle.attention`): a draft ready
    # to publish, a published version behind its sources, origins that moved.
    # Read for every application at once (`attention_for`): per application,
    # the Overview's queries grew with every grant a person held.
    from .lifecycle import attention_for as knowledge_waiting

    if cycle:
        found.extend(knowledge_waiting(apps, grants, states))

    # An owner's threat watches past their daily threshold (`screening`).
    from .screening import attention_for as watched

    found.extend(watched(apps, grants))

    detailed = 0
    for app in apps if cycle else ():
        if (
            app.setup_completed_at is None
            and app.pk in grants
            and feature_enabled("knowledge", app)
        ):
            from .readiness import setup

            owner = getattr(grants.get(app.pk), "role", "") == "owner"
            if detailed >= SETUP_DETAIL:
                # True without reading it: setup was never marked finished.
                found.append(
                    Item(
                        app,
                        "Setup not finished" if owner
                        else "Setup in progress: an owner finishes it.",
                        reverse("onboarding", args=[app.pk]),
                        "empty",
                        "Continue setup" if owner else "See setup progress",
                        kind="setup",
                    )
                )
                continue
            detailed += 1
            state = setup(app)
            if not state.analysis_ready:
                # The one setup prompt (tracker E3): the strip is not drawn on
                # the home page, which carries this item. An owner is told the
                # next step; anyone else who an owner is waiting on nothing from
                # is told who finishes it and what already works (E4).
                found.append(
                    Item(
                        app,
                        f"Setup: {state.summary}"
                        if owner
                        else f"Setup in progress ({state.summary.split(' - ')[0].lower()}): "
                        "an owner finishes it. You can already look around.",
                        reverse("onboarding", args=[app.pk]),
                        "empty",
                        "Continue setup" if owner else "See setup progress",
                        kind="setup",
                    )
                )

    # Failures first: something broke. Then decisions waiting on a person.
    found.sort(key=lambda item: item.tone != "problem")
    return found
