"""Which surface people use, counted in the database (PS-03).

The browser is one way in; the REST graph search, the MCP endpoint, the chat
API, the triage API and the automation API are the others. Metrics are pushed
to a collector the console cannot read, so whether a dedicated screen still
earns its cost is answered here instead: one row a day per application, surface
and action, holding a number and nothing else - never who asked, what was asked
or what came back.

`count` is called once where each use is accepted, by the code that knows which
surface it is. It never fails or slows the request it counts: one statement in
a savepoint of its own, and any error is logged by class name and forgotten.
"""

import logging
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count, F, Sum
from django.utils import timezone

logger = logging.getLogger(__name__)

#: Every way in, in the order the console lists them.
SURFACES = ("browser", "rest", "mcp", "chat_api", "triage_api", "automation_api")
#: What was done through it.
ACTIONS = ("question", "search", "tool_call", "triage", "automation", "factory_run")
LABELS = {
    "browser": "Browser",
    "rest": "REST graph search",
    "mcp": "MCP (IDE and agents)",
    "chat_api": "Chat API",
    "triage_api": "Triage API",
    "automation_api": "Automation API",
}
#: The words the request metric's `surface` label may carry: the surfaces, and
#: SCIM provisioning, which is a route but nobody's use of the platform.
ROUTE_SURFACES = SURFACES + ("provisioning",)
#: Route names, by prefix, and the surface each belongs to. Anything not named
#: is the browser.
ROUTE_PREFIXES = (
    ("api-mcp", "mcp"),
    ("api-chat", "chat_api"),
    ("api-triage", "triage_api"),
    ("api-automation", "automation_api"),
    ("api-", "rest"),
    ("scim-", "provisioning"),
)
WINDOW_DAYS = 30


def count(app_id, surface, action, *, day=None):
    """Add one to today's count. Never raises."""
    if surface not in SURFACES or action not in ACTIONS:
        logger.warning("usage_count_failed", extra={"event": "usage_count_failed",
                                                    "error": "UnknownSurface"})
        return
    from .models import UsageCount

    day = day or timezone.localdate()
    key = {"day": day, "application_id": app_id, "surface": surface, "action": action}
    try:
        with transaction.atomic():
            if UsageCount.objects.filter(**key).update(count=F("count") + 1):
                return
            try:
                with transaction.atomic():
                    UsageCount.objects.create(**key, count=1)
            except IntegrityError:
                # Another request made today's row first.
                UsageCount.objects.filter(**key).update(count=F("count") + 1)
    except Exception as failure:  # noqa: BLE001 - a count must never cost the request
        logger.warning("usage_count_failed", extra={"event": "usage_count_failed",
                                                    "error": type(failure).__name__})


def surface_of(url_name):
    """The surface a resolved route belongs to - a word from `ROUTE_SURFACES`."""
    for prefix, surface in ROUTE_PREFIXES:
        if (url_name or "").startswith(prefix):
            return surface
    return "browser"


def _totals(start, end):
    from .models import UsageCount

    rows = (
        UsageCount.objects.filter(day__gte=start, day__lt=end)
        .values("surface")
        .annotate(total=Sum("count"), applications=Count("application", distinct=True))
    )
    return {row["surface"]: row for row in rows}


def report(days=WINDOW_DAYS, today=None):
    """Use by surface over the last `days` days, against the `days` before. Numbers only."""
    today = today or timezone.localdate()
    end = today + timedelta(days=1)
    start = end - timedelta(days=days)
    current = _totals(start, end)
    previous = _totals(start - timedelta(days=days), start)
    total = sum(row["total"] for row in current.values())
    rows = []
    for surface in SURFACES:
        now = current.get(surface, {}).get("total", 0)
        before = previous.get(surface, {}).get("total", 0)
        rows.append({
            "surface": surface,
            "label": LABELS[surface],
            "count": now,
            "share": round(100 * now / total, 1) if total else 0,
            "applications": current.get(surface, {}).get("applications", 0),
            "previous": before,
            "change": now - before,
            "change_percent": round(100 * (now - before) / before, 1) if before else None,
        })
    return {"days": days, "total": total, "rows": rows}
