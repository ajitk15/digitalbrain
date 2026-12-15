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
from django.urls import reverse
from django.utils import timezone

from .models import ChatMessage, FactoryRun, TaskBaseline, TriageRun
from .services import audit, feature_enabled

DAYS = 30
MAX_MINUTES = 60 * 24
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

    @property
    def minutes(self):
        """Minutes saved, or None where nobody has timed this kind of work."""
        if self.baseline is None:
            return None
        return self.count * (self.baseline.minutes_before - self.baseline.minutes_after)


def _questions(app, since, until):
    """One row per question asked and marked Helpful, counted once an asker."""
    from .ontology import normalise

    answers = ChatMessage.objects.filter(
        application=app,
        role="assistant",
        status="complete",
        rating="helpful",
        created_at__gte=since,
        created_at__lte=until,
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


def _incidents(app, viewer, since, until):
    from .serviceops import hidden_incidents

    runs = (
        TriageRun.objects.filter(
            application=app,
            hypotheses__verdicts__verdict__in=("accepted", "partial"),
            hypotheses__verdicts__created_at__gte=since,
            hypotheses__verdicts__created_at__lte=until,
        )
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


def _tickets(app, viewer, since, until):
    from .code_factory import hidden_tickets

    hidden = hidden_tickets([app], viewer)
    seen, rows = set(), []
    for run in (
        FactoryRun.objects.filter(
            application=app,
            plan__status="approved",
            plan__reviewed_at__gte=since,
            plan__reviewed_at__lte=until,
        )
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
                "at": run.plan.reviewed_at,
                "text": f"{run.ticket_external_id} {run.ticket_title}".strip() or run.plan.title,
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
        "question": lambda: _questions(app, since, until),
        "triage": lambda: _incidents(app, viewer, since, until),
        "analysis": lambda: _tickets(app, viewer, since, until),
    }
    found = []
    for task, label in TaskBaseline.TASKS:
        if not feature_enabled(FEATURE[task], app):
            continue
        rows = read[task]()
        found.append(Saved(task, label, len(rows), baselines.get(task), rows))
    return found


def total(rows):
    """{"minutes", "known", "of"}: minutes over the kinds somebody timed."""
    known = [row.minutes for row in rows if row.minutes is not None]
    return {"minutes": sum(known) if known else None, "known": len(known), "of": len(rows)}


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
