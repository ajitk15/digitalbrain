"""Time saved, only where people timed it (tracker H1, H4).

Minutes saved are outcomes that people accepted, counted from records, times the
difference an owner recorded between how long one took before and takes now
(`TaskBaseline`). With no baseline it is **unknown**: never estimated, never
zero. A task that takes longer now counts against the total, as it should.

**An outcome counts once, and only if a person accepted it:**

- a question whose asker marked the answer Helpful, the same question asked
  again by the same person counting once;
- an incident with an idea somebody accepted, wholly or in part, however many
  runs it took;
- a ticket whose analysis became an approved plan, however many runs it took.

**Each count stands beside what it is out of** (`Saved.of`): questions answered,
incidents triaged and tickets analysed in the same days, counted once the same
way. Three accepted of four is not three of three hundred. And a timing ages:
after `BASELINE_DAYS` it still counts, marked out of date, because how long work
took before the platform changed says less about how long it would take today.

A verdict withdrawn or a mark taken off stops counting, because the records are
read each time. Each figure lists what it counted: incidents and tickets this
person may open by name and link - one the source system hides from them is not
counted for them - and questions only by day, since a conversation is its
asker's own.
"""

from dataclasses import dataclass, field
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from .models import ChatMessage, FactoryRun, TaskBaseline, TriageRun
from .services import audit, feature_enabled

DAYS = 30
MAX_MINUTES = 60 * 24
#: How long a timing stands before it should be taken again.
BASELINE_DAYS = 180
#: The feature each kind of work comes from; one switched off is not listed.
FEATURE = {"question": "chat", "triage": "service_ops", "analysis": "code_factory"}


@dataclass
class Saved:
    task: str
    label: str
    count: int
    baseline: object | None
    #: What was counted: {"at", "text", "url"}, newest first.
    evidence: list = field(default_factory=list)
    #: How many there were to accept, counted once the same way.
    of: int = 0
    now: object = None

    @property
    def baseline_age(self):
        """Days since somebody timed this work, or None where nobody has."""
        if self.baseline is None:
            return None
        return max(0, ((self.now or timezone.now()) - self.baseline.set_at).days)

    @property
    def out_of_date(self):
        return self.baseline is not None and self.baseline_age > BASELINE_DAYS

    @property
    def minutes(self):
        """Minutes saved, or None where nobody has timed this kind of work."""
        if self.baseline is None:
            return None
        return self.count * (self.baseline.minutes_before - self.baseline.minutes_after)


def _questions(app, since, until, accepted=True):
    """One row per question marked Helpful - or answered at all - once an asker."""
    from .ontology import normalise

    answers = ChatMessage.objects.filter(
        application=app,
        role="assistant",
        status="complete",
        created_at__gte=since,
        created_at__lte=until,
        **({"rating": "helpful"} if accepted else {}),
    ).order_by("-created_at", "-pk")
    asked = {
        (row["conversation_id"], row["sequence"]): row["body"]
        for row in ChatMessage.objects.filter(
            application=app, role="user", conversation__in=answers.values("conversation")
        ).values("conversation_id", "sequence", "body")
    }
    seen, rows = set(), []
    for answer in answers.values("pk", "user_id", "conversation_id", "sequence", "created_at"):
        question = asked.get((answer["conversation_id"], answer["sequence"] - 1), "")
        key = (answer["user_id"], normalise(question) or str(answer["pk"]))
        if key in seen:
            continue
        seen.add(key)
        rows.append({"at": answer["created_at"], "text": "A question, private to its asker",
                     "url": ""})
    return rows


def _incidents(app, viewer, since, until, accepted=True):
    """One row per incident with an idea accepted in these days, or any judged
    or triaged in them."""
    from .serviceops import hidden_incidents

    judged = {
        "hypotheses__verdicts__created_at__gte": since,
        "hypotheses__verdicts__created_at__lte": until,
    }
    if accepted:
        chosen = Q(hypotheses__verdicts__verdict__in=("accepted", "partial"), **judged)
    else:
        chosen = Q(**judged) | Q(created_at__gte=since, created_at__lte=until)
    runs = (
        TriageRun.objects.filter(chosen, application=app)
        .exclude(incident__in=hidden_incidents(app, viewer))
        .select_related("incident")
        .only("id", "number", "created_at", "incident__id", "incident__title", "incident__source")
        .distinct()
        .order_by("-created_at", "-pk")
    )
    seen, rows = set(), []
    for run in runs:
        # A re-import is a new row for the same incident: its address is the same.
        key = run.incident.source or str(run.incident_id)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "at": run.created_at,
                "text": run.incident.title,
                "url": reverse("serviceops-run", args=[app.pk, run.pk]),
            }
        )
    return rows


def _tickets(app, viewer, since, until, accepted=True):
    """One row per ticket with a plan approved in these days, or any reviewed
    or analysed in them."""
    from .code_factory import hidden_tickets

    hidden = hidden_tickets([app], viewer)
    reviewed = {"plan__reviewed_at__gte": since, "plan__reviewed_at__lte": until}
    if accepted:
        chosen = Q(plan__status="approved", **reviewed)
    else:
        chosen = Q(**reviewed) | Q(created_at__gte=since, created_at__lte=until)
    seen, rows = set(), []
    for run in (
        FactoryRun.objects.filter(chosen, application=app)
        .select_related("plan")
        .order_by("-created_at", "-pk")
    ):
        if (run.application_id, run.ticket_url) in hidden:
            continue
        key = run.ticket_url or run.ticket_external_id or str(run.pk)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "at": run.plan.reviewed_at if run.plan else run.created_at,
                "text": f"{run.ticket_external_id} {run.ticket_title}".strip()
                or (run.plan.title if run.plan else ""),
                "url": reverse("run-detail", args=[app.pk, run.pk]),
            }
        )
    return rows


def report(app, viewer, days=DAYS, now=None):
    """Each kind of work here: what was accepted, and the time it saved if known."""
    until = now or timezone.now()
    since = until - timedelta(days=days)
    baselines = {row.task: row for row in TaskBaseline.objects.filter(application=app)}
    read = {
        "question": lambda accepted: _questions(app, since, until, accepted),
        "triage": lambda accepted: _incidents(app, viewer, since, until, accepted),
        "analysis": lambda accepted: _tickets(app, viewer, since, until, accepted),
    }
    found = []
    for task, label in TaskBaseline.TASKS:
        if not feature_enabled(FEATURE[task], app):
            continue
        rows, every = read[task](True), read[task](False)
        found.append(
            Saved(task, label, len(rows), baselines.get(task), rows, len(every), until)
        )
    return found


def total(rows):
    """Minutes over the kinds somebody timed, and what that leaves out: the kinds
    nobody has, by name, and how many of the timings are out of date."""
    known = [row.minutes for row in rows if row.minutes is not None]
    return {
        "minutes": sum(known) if known else None,
        "known": len(known),
        "of": len(rows),
        "missing": [row.label for row in rows if row.baseline is None],
        "out_of_date": sum(1 for row in rows if row.out_of_date),
    }


def portfolio(user, apps, days=DAYS, now=None):
    """Time saved over `apps`, which the caller has already narrowed to those this
    person may open: the applications where somebody timed the work, summed, and
    how many have timed nothing. One nobody timed is never read as zero."""
    from . import tenancy

    timed = set(
        TaskBaseline.objects.filter(application__in=apps).values_list("application_id", flat=True)
    )
    found = {"minutes": None, "applications": 0, "of": len(apps), "out_of_date": 0, "rows": []}
    for app in apps:
        if app.pk not in timed:
            continue
        with tenancy.scoped(app.pk):
            sums = total(report(app, user, days, now))
        if sums["minutes"] is None:
            continue
        found["minutes"] = (found["minutes"] or 0) + sums["minutes"]
        found["applications"] += 1
        found["out_of_date"] += sums["out_of_date"]
        found["rows"].append({"application": app, **sums})
    return found


@transaction.atomic
def set_baseline(user, app_id, task, before, after, sample, basis):
    """An owner records how long a kind of work took, and takes, and how they know."""
    from .policy import application_for

    app, _ = application_for(user, app_id, owner=True)
    if task not in FEATURE:
        raise ValidationError("Choose a kind of work.")
    try:
        before, after, sample = int(before), int(after), int(sample)
    except (TypeError, ValueError):
        raise ValidationError("Minutes and tasks timed are whole numbers.") from None
    if not (0 < before <= MAX_MINUTES and 0 <= after <= MAX_MINUTES):
        raise ValidationError(f"Minutes are between 1 and {MAX_MINUTES}.")
    if not 0 < sample <= 10_000:
        raise ValidationError("Say how many tasks were timed: at least one.")
    basis = (basis or "").strip()
    if len(basis) < 10:
        raise ValidationError("Say how it was measured, so the figure can be checked.")
    TaskBaseline.objects.update_or_create(
        application=app,
        task=task,
        defaults={
            "minutes_before": before,
            "minutes_after": after,
            "sample": sample,
            "basis": basis[:300],
            "set_by": user,
        },
    )
    audit(
        user,
        "value.baseline_set",
        app.pk,
        app.product.portfolio.organization,
        details={
            "application_id": str(app.pk),
            "task": task,
            "minutes_before": before,
            "minutes_after": after,
            "sample": sample,
        },
    )
