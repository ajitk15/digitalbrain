"""The business capability screens (`capabilities.py`).

Three, each with its own permission check and audit event:

- the organization's Capabilities page, for its administrators, which grants
  nothing inside any application;
- an application's Settings → Business capabilities, for its owners: which
  capabilities it serves, how its sources are tagged, and whether answers rank
  the question's capability first;
- a source's capability, on its page, for anyone who may change knowledge.

Every form is a plain POST that works without JavaScript.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from . import capabilities
from .models import Capability, KnowledgeGraph
from .policy import application_for, organization_for


@login_required
@require_http_methods(["GET", "POST"])
def organization_capabilities(request, pk):
    """The organization's capability hierarchy, for its administrators only."""
    organization = organization_for(request.user, pk, admin=True)
    error, form = "", {}
    if request.method == "POST":
        action = request.POST.get("action", "")
        form = request.POST
        try:
            if action == "add":
                capability = capabilities.create(request.user, organization, request.POST)
                messages.success(request, f"Added {capability.code} {capability.name}.")
            elif action in {"change", "retire", "restore"}:
                capability = get_object_or_404(
                    Capability, organization=organization, pk=request.POST.get("capability")
                )
                if action == "change":
                    capabilities.change(request.user, organization, capability, request.POST)
                    messages.success(request, f"Saved {capability.code}.")
                else:
                    capabilities.set_active(
                        request.user, organization, capability, action == "restore"
                    )
                    messages.success(
                        request,
                        f"{'Restored' if action == 'restore' else 'Retired'} {capability.code}.",
                    )
            elif action == "import":
                added, updated = capabilities.import_csv(
                    request.user, organization, request.POST.get("rows", "")
                )
                messages.success(request, f"Imported: {added} added, {updated} updated.")
            else:
                error = "Unknown action."
            if not error:
                return redirect("organization-capabilities", pk=organization.pk)
        except ValidationError as refused:
            error = refused.messages[0]
    found = capabilities.tree(organization.pk)
    counts = {}
    for capability_id in Capability.objects.filter(organization=organization).values_list(
        "application_links__application_id", "pk"
    ):
        application_id, cap = capability_id
        if application_id:
            counts[str(cap)] = counts.get(str(cap), 0) + 1
    rows = [
        {"node": node, "path": found.path(node.id), "applications": counts.get(node.id, 0)}
        for node in found.nodes
    ]
    return render(
        request,
        "organization_capabilities.html",
        {
            "organization": organization,
            "rows": rows,
            "parents": [node for node in found.nodes if node.active],
            "error": error,
            "form": form,
            "edit": request.GET.get("edit", ""),
            "max_level": capabilities.MAX_LEVEL,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def application_capabilities(request, pk):
    """Settings → Business capabilities: what this application serves, owner-only."""
    app, grant = application_for(request.user, pk, owner=True)
    if request.method == "POST":
        action = request.POST.get("action", "map")
        if action == "map":
            changed = capabilities.set_mapping(
                request.user, app, request.POST.getlist("capability")
            )
            messages.success(
                request,
                "Saved. The next AI run reads this application's sources for these "
                "capabilities."
                if changed
                else "Nothing changed.",
            )
        elif action in {"ranking_on", "ranking_off"}:
            capabilities.set_ranking(request.user, app, action == "ranking_on")
            messages.success(
                request,
                "Answers rank sources of the question's capability first."
                if action == "ranking_on"
                else "Answers rank as they did before.",
            )
        return redirect("application-capabilities", pk=pk)
    found = capabilities.tree(app.organization_id)
    mapped = capabilities.mapped_ids(app)
    graph = KnowledgeGraph.objects.filter(application=app).first()
    from .graphs import published_revision

    return render(
        request,
        "application_capabilities.html",
        {
            "application": app,
            "grant": grant,
            "nodes": [node for node in found.nodes if node.active or node.id in mapped],
            "mapped": mapped,
            "coverage": capabilities.coverage(app, published_revision(app.pk)),
            "ranking": bool(graph and graph.capability_ranking),
            "organization_id": app.organization_id,
        },
    )


def panel(app, entry):
    """What a source page shows of its capability, or None when the application
    serves none."""
    found = capabilities.tree(app.organization_id)
    nodes = capabilities.served(app, found)
    if not nodes:
        return None
    return {
        "answer": capabilities.of(entry, app, found, nodes),
        "choices": [(node.id, found.path(node.id)) for node in nodes],
        "chosen": str(entry.capability_id or ""),
    }


def set_source_capability(request, app, entry):
    """A person says which capability a source serves, or hands it back to the rules."""
    from .knowledge_views import back_to_source

    try:
        changed = capabilities.set_source(
            request.user, app, entry, request.POST.get("capability", "")
        )
    except ValidationError as refused:
        messages.error(request, refused.messages[0])
    else:
        messages.success(
            request,
            "Saved." if changed else "Nothing changed.",
        )
    return back_to_source(request, app, entry)
