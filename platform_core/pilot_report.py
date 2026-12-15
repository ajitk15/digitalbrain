"""The numbers a pilot report is built from (tracker H4) - counts only.

Everything here is read from records the platform already keeps, over a stated
window, and reported **without any application, person, question or answer
named**: applications are counted, never listed. It is the measured half of
`revalidation/H4-pilot-report-template.md`; the other half - whether a task
was easier, minutes saved, trust - is asked of people and is not inferred here.

Every figure carries its window and its denominator. The window includes its
end: on a clock that ticks every 15 ms (Windows), a record written in the same
tick as the report has exactly the report's time. Estimates (hours saved) are
deliberately absent: the template asks for them from a documented baseline.
"""

from datetime import timedelta

from django.db.models import Count, Q, Sum
from django.utils import timezone


def collect(days=30, now=None):
    from . import usage_surface
    from .models import (
        AIUsage,
        ChatMessage,
        FactoryRun,
        LearningCandidate,
        TriageRun,
        TriageVerdict,
    )

    now = now or timezone.now()
    since = now - timedelta(days=days)
    answers = ChatMessage.objects.filter(role="assistant", created_at__gte=since,
                                         created_at__lte=now)
    chat = answers.aggregate(
        answers=Count("id"),
        complete=Count("id", filter=Q(status="complete")),
        helpful=Count("id", filter=Q(rating="helpful")),
        applications=Count("application", distinct=True),
    )
    chat["reported_wrong"] = LearningCandidate.objects.filter(
        kind="wrong", created_at__gte=since, created_at__lte=now).count()
    chat["unanswered"] = LearningCandidate.objects.filter(
        kind="gap", created_at__gte=since, created_at__lte=now).count()
    triage = TriageRun.objects.filter(created_at__gte=since, created_at__lte=now).aggregate(
        runs=Count("id"), incidents=Count("incident", distinct=True),
        applications=Count("application", distinct=True))
    triage["verdicts"] = TriageVerdict.objects.filter(
        created_at__gte=since, created_at__lte=now).count()
    factory = FactoryRun.objects.filter(created_at__gte=since, created_at__lte=now).aggregate(
        runs=Count("id"),
        delivered=Count("id", filter=Q(status="delivered")),
        failed=Count("id", filter=Q(status="failed")),
        applications=Count("application", distinct=True))
    spend = AIUsage.objects.filter(created_at__gte=since, created_at__lte=now).aggregate(
        receipts=Count("id"), amount=Sum("amount"),
        applications=Count("application", distinct=True))
    spend["amount"] = str(spend["amount"] or 0)
    return {
        "window": {"days": days, "from": since.isoformat(), "to": now.isoformat()},
        "chat": chat,
        "triage": triage,
        "code_factory": factory,
        "ai_spend": spend,
        "surfaces": usage_surface.report(days=days, today=timezone.localdate(now)),
    }
