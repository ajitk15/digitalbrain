"""Who a source written from other records reaches, and asking to widen it.

One page (`source-audience`), opened as a popup from the source and from Learned:
who may read it now, who would gain it, the text as every member would see it and
what the redaction rules found, then - for a second owner - the decision. Every
step is a plain POST form; `audience` holds the rules and checks them again.
"""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from . import audience


class AudienceForm(forms.Form):
    title = forms.CharField(max_length=200, label="Title every member will see")
    text = forms.CharField(
        label="Text every member will see", widget=forms.Textarea(attrs={"rows": 12})
    )
    reason = forms.CharField(
        max_length=1000, label="Why every member should be able to read it",
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    acknowledged = forms.BooleanField(required=False)


def panel(app, entry, grant, user, people=None):
    """What the source page and Learned say about a derived source's audience, or
    None for a source that was written from nothing else."""
    from .models import AudienceRequest

    links = audience.links_of(entry)
    if not links:
        return None
    request = (
        AudienceRequest.objects.filter(published=entry, state="approved")
        .select_related("requested_by", "decided_by")
        .first()
    )
    pending = AudienceRequest.objects.filter(entry=entry, state="pending").first()
    rows = [row for found in audience.current(links) for row in found]
    from .permissions import permitted

    shown = [row for row in rows if permitted(row, user)]
    who = audience.readers(
        audience.members(app) if people is None else people,
        entry.access_principals, entry.access_checked_at,
    )
    return {
        "records": shown,
        "withheld": len(links) - len(shown),
        "restricted": entry.access_principals is not None,
        "readers": len(who.reads),
        "members": who.total,
        "published": request,
        "pending": pending,
        "writer": grant.role in {"owner", "contributor"},
    }


@login_required
@require_http_methods(["GET", "POST"])
def source_audience(request, pk, entry_id):
    from .models import AudienceRequest, KnowledgeEntry
    from .workbench import access

    app, grant = access(request.user, pk, "knowledge", write=True)
    entry = get_object_or_404(
        KnowledgeEntry.objects.visible_to(request.user), pk=entry_id, application=app, active=True
    )
    links = audience.links_of(entry)
    if not links:
        raise Http404
    if not audience.may_open_all(links, request.user) and entry.access_principals is not None:
        raise Http404
    owner = grant.role == "owner"
    error = ""
    form = None
    if request.method == "POST":
        action = request.POST.get("action", "")
        seen = request.POST.get("basis", "")
        note = request.POST.get("note", "")
        try:
            if action == "ask":
                form = AudienceForm(request.POST)
                if form.is_valid():
                    audience.ask(
                        request.user, pk, entry_id,
                        form.cleaned_data["title"], form.cleaned_data["text"],
                        form.cleaned_data["reason"], seen,
                        acknowledged=form.cleaned_data["acknowledged"],
                    )
                    messages.success(
                        request,
                        "Asked. It reaches nobody new until another owner who may open the "
                        "same records approves it.",
                    )
                    return redirect("knowledge-detail", pk=pk, entry_id=entry_id)
            elif action in {"approve", "decline"}:
                done = audience.decide(
                    request.user, pk, _request_id(request), action == "approve", seen, note
                )
                if done.state == "stale":
                    messages.warning(
                        request,
                        "Not decided: the source or a record it came from changed after this "
                        "was asked for, so it has to be asked for again.",
                    )
                elif done.state == "approved":
                    messages.success(request, "Every member may read this source now.")
                else:
                    messages.success(request, "Declined. Who may read it has not changed.")
                shown = done.published_id or entry_id
                return redirect("knowledge-detail", pk=pk, entry_id=shown)
            elif action == "take_back":
                done = audience.take_back(request.user, pk, _request_id(request), note)
                messages.success(
                    request,
                    "Taken back. Only people who may open every record it came from can read it."
                    if done.published_id
                    else "Taken back. Who may read it has not changed.",
                )
                return redirect("learned", pk=pk)
            else:
                raise PermissionDenied
        except (AudienceRequest.DoesNotExist, KnowledgeEntry.DoesNotExist):
            raise Http404 from None
        except ValidationError as refused:
            error = " ".join(refused.messages)
    people = audience.members(app)
    who = audience.readers(people, entry.access_principals, entry.access_checked_at)
    pending = (
        AudienceRequest.objects.filter(entry=entry, state="pending")
        .select_related("requested_by")
        .first()
    )
    approved = (
        AudienceRequest.objects.filter(published=entry, state="approved")
        .select_related("requested_by", "decided_by")
        .first()
    )
    restricted = audience.restricted_rows(entry) if entry.access_principals is not None else []
    if form is None:
        form = AudienceForm(
            initial={
                "title": audience.redacted(entry.title, restricted)[:200],
                "text": audience.redacted(entry.content, restricted),
            }
        )
    title = pending.title if pending else form["title"].value() or ""
    text = pending.text if pending else form["text"].value() or ""
    found = audience.findings(app, title, text, restricted, people)
    return render(
        request,
        "source_audience.html",
        {
            "application": app,
            "entry": entry,
            "grant": grant,
            "owner": owner,
            "readers": who,
            "records": [row for rows in audience.current(links) for row in rows]
            if entry.access_principals is not None else [],
            "pending": pending,
            "approved": approved,
            "can_decide": bool(pending) and owner and pending.requested_by_id != request.user.pk,
            "findings": [
                {"rule": audience.FINDINGS[rule], "matched": matched} for rule, matched in found
            ],
            "basis": audience.basis(entry, links),
            "form": form,
            "error": error,
        },
    )


def _request_id(request):
    from .learning import _uuid

    found = _uuid(request.POST.get("request", ""))
    if found is None:
        raise PermissionDenied
    return found
