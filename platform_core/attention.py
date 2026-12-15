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

from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Count, Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone

from .models import ApplicationGrant, Connector, FactoryRun, TriageHypothesis, TriageRun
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


def actions(app):
    """Where to start, one per enabled part of the product, most specific first."""
    found = []
    if feature_enabled("code_factory", app):
        found.append(Action("Analyze a ticket", reverse("plans", args=[app.pk]), "code"))
    if feature_enabled("service_ops", app) and feature_enabled("knowledge", app):
        found.append(Action("Triage an incident", reverse("serviceops", args=[app.pk]), "pulse"))
    if feature_enabled("chat", app):
        found.append(Action("Ask a question", reverse("chat", args=[app.pk]), "chat"))
    if feature_enabled("knowledge", app):
        found.append(Action("Explore knowledge", reverse("graph", args=[app.pk]), "knowledge"))
    return found


def cards(apps):
    apps = list(apps)
    prime_features(apps)
    return [
        {
            "application": app,
            "purposes": [
                {"key": purpose, "label": AREA_LABELS[purpose], "icon": AREA_ICONS[purpose]}
                for purpose in purposes(app)
            ],
            "actions": actions(app),
        }
        for app in apps
    ]


def items(user, apps):
    """What is waiting on this person, most pressing first.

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
    waiting = dict(
        TriageRun.objects.filter(application__in=assessors, status="completed")
        .filter(~Exists(newer), Exists(unassessed))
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

    found.extend(knowledge_waiting(apps, grants))

    # An owner's threat watches past their daily threshold (`screening`).
    from .screening import attention_for as watched

    found.extend(watched(apps, grants))

    detailed = 0
    for app in apps:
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
