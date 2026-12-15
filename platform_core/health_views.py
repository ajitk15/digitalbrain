"""The pages over `knowledge_health`, `stewardship` and `value`.

Health (one application): its measures, the documents due a check and who has
them, time saved, and - for owners - whether it could change hands. Impact (one
source, or a component across applications). Portfolio health: the same measures
summed over the applications this person may open Knowledge in. Every action is
a plain POST.
"""

from datetime import date, timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import identity, knowledge_health, stewardship, value
from .models import Application, ComponentIdentity, KnowledgeEntry
from .workbench import access


@login_required
@require_http_methods(["GET", "POST"])
def application_health(request, pk):
    app, grant = access(request.user, pk, "knowledge")
    if request.method == "POST":
        return _act(request, app)
    due = stewardship.stale(app, request.user)
    saved = value.report(app, request.user)
    today = timezone.localdate()
    can_write = grant.role in {"owner", "contributor"}
    return render(
        request,
        "health.html",
        {
            "application": app,
            "grant": grant,
            "knowledge_view": "health",
            "health": knowledge_health.health(app, request.user, grant.role),
            "stale": due[: stewardship.LISTED],
            "stale_total": len(due),
            "unassigned": sum(1 for row in due if not row["assigned_to"]),
            "review_days": stewardship.REVIEW_DAYS,
            "writers": stewardship.writers(app) if can_write and due else [],
            "can_write": can_write,
            "today": today,
            "due_default": today + timedelta(days=stewardship.DUE_DAYS),
            "due_latest": today + timedelta(days=stewardship.MAX_DUE_DAYS),
            "handover": (
                stewardship.handover(app, request.user) if grant.role == "owner" else None
            ),
            "saved": saved,
            "saved_total": value.total(saved),
            "saved_days": value.DAYS,
            "baseline_days": value.BASELINE_DAYS,
        },
    )


def _act(request, app):
    action = request.POST.get("action")
    back = reverse("knowledge-health", args=[app.pk])
    try:
        if action == "assign":
            try:
                due = date.fromisoformat(request.POST.get("due_on", ""))
            except ValueError:
                due = None
            stewardship.assign(
                request.user, app.pk, _id(request), request.POST.get("assigned_to", ""), due
            )
            messages.success(request, "Assigned. It is on their home until it is confirmed.")
            back += "#stale"
        elif action == "confirm":
            stewardship.confirm(request.user, app.pk, _id(request))
            messages.success(request, "Confirmed as still correct.")
            back += "#stale"
        elif action == "baseline":
            back += "#time-saved"
            value.set_baseline(
                request.user,
                app.pk,
                request.POST.get("task", ""),
                request.POST.get("minutes_before"),
                request.POST.get("minutes_after"),
                request.POST.get("sample"),
                request.POST.get("basis"),
            )
            messages.success(request, "Saved. Time saved is worked out from it.")
        else:
            raise ValidationError("Unknown action.")
    except ValidationError as failure:
        messages.error(request, " ".join(failure.messages))
    return redirect(back)


def _id(request):
    """The posted source id; anything that is not one is no source."""
    import uuid

    from django.http import Http404

    try:
        return uuid.UUID(request.POST.get("entry", ""))
    except ValueError:
        raise Http404 from None


@login_required
@require_GET
def source_impact(request, pk, entry_id):
    app, grant = access(request.user, pk, "knowledge")
    entry = get_object_or_404(
        KnowledgeEntry.objects.filter(application=app, active=True).visible_to(request.user),
        pk=entry_id,
    )
    return render(
        request,
        "source_impact.html",
        {
            "application": app,
            "grant": grant,
            "entry": entry,
            "knowledge_view": "health",
            "impact": stewardship.source_impact(app, entry, request.user),
        },
    )


@login_required
@require_GET
def component_impact(request):
    name = request.GET.get("q", "").strip()[:200]
    rows, more = stewardship.component_impact(request.user, name) if name else ([], 0)
    groups, systems = identity.grouped(rows)
    return render(
        request,
        "component_impact.html",
        {
            "name": name,
            "rows": rows,
            "groups": groups,
            "systems": systems,
            "kinds": ComponentIdentity.KINDS,
            "more": more,
            "limit": stewardship.MAX_APPLICATIONS,
        },
    )


@login_required
@require_POST
def component_identity(request, pk):
    """Record which system a component's name means in one application."""
    try:
        saved = identity.record(
            request.user,
            pk,
            request.POST.get("name", "")[:300],
            request.POST.get("kind", ""),
            request.POST.get("identifier", ""),
        )
        messages.success(
            request,
            "Recorded. Applications that recorded the same identifier are linked."
            if saved
            else "Removed.",
        )
    except ValidationError as failure:
        messages.error(request, " ".join(failure.messages))
    asked = urlencode({"q": request.POST.get("q", "")[:200]})
    return redirect(f"{reverse('component-impact')}?{asked}")


@login_required
@require_GET
def portfolio_health(request):
    found = knowledge_health.portfolio(request.user, limit=knowledge_health.MAX_APPLICATIONS)
    apps = list(
        Application.objects.filter(pk__in=[row["application"] for row in found["rows"]]).order_by(
            "name", "pk"
        )
    )
    return render(
        request,
        "portfolio_health.html",
        {
            "portfolio": found,
            "saved": value.portfolio(request.user, apps),
            "saved_days": value.DAYS,
        },
    )
