"""Feedback and a leaderboard: how each model used here has done, in numbers only.

The reference architecture's "Feedback and leaderboard" box. A person may mark an
answer **Helpful** (`ChatMessage.rating`, a plain POST - `chat_views.chat_helpful`)
or **Wrong** (the existing report, which becomes a Learned candidate). The
leaderboard on AI settings puts, per chat model used here in the window: answers,
the share marked helpful, answers reported wrong, what an answer cost from its
receipts, and that model's newest recorded pack and drift results
(`AgentMeasurement`). Never a question, an answer or who asked.
"""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.utils import timezone

WINDOW_DAYS = 90
#: Receipts that pay for a chat answer.
ANSWER_PURPOSES = ("chat", "graph_retrieval", "chat_search", "reranking")


def rows(app, days=WINDOW_DAYS):
    from .models import AgentMeasurement, AIUsage, ChatMessage, LearningCandidate

    since = timezone.now() - timedelta(days=days)
    answers = (
        ChatMessage.objects.filter(
            application=app, role="assistant", status="complete", created_at__gte=since
        )
        .exclude(model="")
        .values("provider", "model")
        .annotate(answers=Count("id"), helpful=Count("id", filter=Q(rating="helpful")))
    )
    wrong = defaultdict(int)
    for provider, model in LearningCandidate.objects.filter(
        application=app, kind="wrong", message__created_at__gte=since
    ).values_list("message__provider", "message__model"):
        wrong[(provider, model)] += 1
    spend = {
        (row["provider"], row["model"]): row["amount"] or Decimal(0)
        for row in AIUsage.objects.filter(
            application=app, purpose__in=ANSWER_PURPOSES, created_at__gte=since
        )
        .values("provider", "model")
        .annotate(amount=Sum("amount"))
    }
    measured = {}
    for record in AgentMeasurement.objects.filter(application=app).order_by("generated_at"):
        measured[(record.model, record.pack)] = record
    found = []
    for row in answers:
        key = (row["provider"], row["model"])
        count = row["answers"]
        packs = [
            {"pack": pack, "verdict": record.get_verdict_display()}
            for (model, pack), record in measured.items()
            if model == row["model"]
        ]
        found.append(
            {
                "provider": row["provider"],
                "model": row["model"],
                "answers": count,
                "helpful": row["helpful"],
                "helpful_share": round(100 * row["helpful"] / count, 1) if count else 0,
                "wrong": wrong.get(key, 0),
                "wrong_share": round(100 * wrong.get(key, 0) / count, 1) if count else 0,
                "cost_per_answer": (spend.get(key, Decimal(0)) / count) if count else None,
                "packs": sorted(packs, key=lambda item: item["pack"]),
            }
        )
    # Most helpful first, then fewest reported wrong, then most used.
    found.sort(key=lambda item: (-item["helpful_share"], item["wrong_share"], -item["answers"]))
    return found
