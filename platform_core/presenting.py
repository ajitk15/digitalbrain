"""Showing the sample workspace to other people, and nothing else.

Focus mode hides the menus of a page; it does not change what a page may show. So
while somebody presents, this session can reach one application, their sample:
`PresentingMiddleware` puts its id on the request's user, `policy.applications_for`
and `organizations_for` read it there, and every list, search, recent item, map and
typed address that starts from them - all of them - holds nothing else. Pages that
read across applications, or show an account, are not served at all (`ROUTES`).
**The server decides this, never a stylesheet.**

It is one session's state, not the person's: another browser they are signed in on
works as before. Nothing of theirs is written, moved or hidden - their notes,
conversations and settings are simply not reachable until Exit demo. The session
gets a new key on the way in and out, so a browser that kept a page to go Back to
has to ask for it again.
"""

import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import personal
from .models import Application
from .policy import application_for

#: The session key: present while this session shows the sample.
KEY = "presenting"
#: Beside it: the checklist put away, and which steps were seen to happen.
HIDDEN, SEEN = "presenting_checklist_hidden", "presenting_seen"
#: What "nothing" is when the sample has gone: an application nobody has.
NOWHERE = uuid.UUID(int=0)

#: Pages inside the sample that a presenter may show.
SAMPLE_ROUTES = {
    "application",
    "application-logo",
    "application-pin",
    "chat",
    "chat-conversation",
    "chat-draft",
    "chat-edit",
    "chat-helpful",
    "chat-message",
    "chat-regenerate",
    "chat-stop",
    "chat-stream",
    "documents",
    "graph",
    "graph-related-code",
    "source-add",
    "source-read",
}
#: Pages that need no application: the demonstration's own, the list a name is
#: searched in (which holds one row), signing out, and what every page loads.
ROUTES = {
    "applications",
    "demo-checklist",
    "demo-exit",
    "demo-restart",
    "demo-script",
    "favicon",
    "live",
    "logo",
    "logout",
    "ready",
    "sample-open",
}
#: Where a person lands by habit: taken to the sample rather than refused.
HOMES = {"dashboard", "overview", "login"}


def active(request):
    """Whether this request belongs to a session that is presenting."""
    return getattr(request, "presenting", False)


class PresentingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.presenting = bool(
            request.user.is_authenticated and request.session.get(KEY)
        )
        if request.presenting:
            # Looked up each time, not kept: a sample restarted in another session
            # is the one shown next, and one that is gone leaves nothing to show.
            request.presented = (
                Application.objects.filter(
                    personal_to=request.user, personal_kind=personal.SAMPLE
                )
                .values_list("pk", flat=True)
                .first()
            )
            request.user.presenting_only = request.presented or NOWHERE
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        if not active(request):
            return None
        match = request.resolver_match
        name = match.url_name
        if name in ROUTES or (name in SAMPLE_ROUTES and kwargs.get("pk") == request.presented):
            return None
        if name in HOMES and request.method == "GET":
            return redirect("application", pk=request.presented) if request.presented else (
                redirect("demo-restart")
            )
        # The same answer as an address that does not exist: what is out of reach
        # is not named to whoever is watching.
        raise Http404


def begin(request, app):
    # What the last page meant to say is about their own work.
    list(messages.get_messages(request))
    request.session[KEY] = True
    request.session.pop(HIDDEN, None)
    request.session[SEEN] = []
    request.session.cycle_key()


def end(request):
    for key in (KEY, HIDDEN, SEEN):
        request.session.pop(key, None)
    list(messages.get_messages(request))
    request.session.cycle_key()


def note(request, step):
    """Tick a checklist step that leaves no record of its own."""
    if active(request) and step not in request.session.get(SEEN, []):
        request.session[SEEN] = [*request.session.get(SEEN, []), step]


# ── the checklist ─────────────────────────────────────────────────────────────


def checklist(request, app):
    """The rehearsal's steps with where each is done and whether it has been.

    Read from what happened - a conversation, an added note - and from the pages
    this session opened, so a tick is never a claim somebody made by clicking it.
    """
    from django.urls import reverse
    from django.utils.http import urlencode

    from .models import ChatConversation, KnowledgeEntry

    seen = request.session.get(SEEN, [])
    chat = reverse("chat", args=[app.pk])
    first = (
        ChatConversation.objects.filter(application=app, user=request.user)
        .order_by("created_at")
        .first()
    )
    asked = f"{chat}?conversation={first.pk}" if first else ""
    added = (
        KnowledgeEntry.objects.filter(application=app, active=True)
        .exclude(source__startswith=personal.SAMPLE_PREFIX)
        .exists()
    )
    question = urlencode({"new": "1", "q": personal.CHECK_QUESTION})
    return [
        {"at": "0:00", "label": "Open the sample", "url": reverse("application", args=[app.pk]),
         "done": True},
        {"at": "0:30", "label": "Ask what to bring", "url": asked or f"{chat}?{question}",
         "done": first is not None},
        {"at": "1:20", "label": "Open the source and check it", "url": asked or f"{chat}?new=1",
         "done": "source" in seen},
        {"at": "2:00", "label": f"See what shares {personal.SHARED_REFERENCE}",
         "url": reverse("graph", args=[app.pk]), "done": "map" in seen},
        {"at": "3:00", "label": "Add a note and find it",
         "url": reverse("source-add", args=[app.pk]) + "?kind=note", "modal": True,
         "done": added},
        {"at": "4:15", "label": "Resume the first question, then restart the sample",
         "url": asked or chat, "done": "resumed" in seen},
    ]


# ── views ─────────────────────────────────────────────────────────────────────


@login_required
@require_POST
def create_workspace(request):
    """"Create my workspace": one press, then its home with a note to write."""
    try:
        app, _ = personal.create(request.user, personal.OWN)
    except ValidationError as refused:
        messages.error(request, " ".join(refused.messages))
        return redirect("overview")
    if not app.simple_view:
        personal.set_simple(request.user, app, True)
    return redirect("application", pk=app.pk)


@login_required
@require_POST
def open_sample(request):
    """"Try the sample workspace": make it if it is not there, then show only it."""
    try:
        app, _ = personal.create(request.user, personal.SAMPLE)
    except ValidationError as refused:
        messages.error(request, " ".join(refused.messages))
        return redirect("overview")
    begin(request, app)
    return redirect("application", pk=app.pk)


@login_required
@require_POST
def exit_demo(request):
    end(request)
    return redirect("dashboard")


@login_required
@require_http_methods(["GET", "POST"])
def restart_demo(request):
    """Ask what goes and what stays, then make the sample again."""
    if not personal.may_create(request.user):
        raise PermissionDenied
    app = Application.objects.filter(
        personal_to=request.user, personal_kind=personal.SAMPLE
    ).first()
    error = ""
    if request.method == "POST":
        try:
            fresh = personal.restart(request.user)
        except ValidationError as refused:
            error = " ".join(refused.messages)
        else:
            begin(request, fresh)
            messages.success(request, "The sample workspace is as it was at the start.")
            return redirect("application", pk=fresh.pk)
    return render(
        request,
        "demo_restart.html",
        {"sample": app, "held": personal.held(app, request.user) if app else None,
         "error": error},
        status=409 if error else 200,
    )


@login_required
@require_GET
def script(request):
    """The presenter's words, minute by minute, on a page that prints."""
    app = personal.mine(request.user, personal.SAMPLE)
    return render(
        request,
        "demo_script.html",
        {"application": app, "question": personal.CHECK_QUESTION,
         "reference": personal.SHARED_REFERENCE},
    )


@login_required
@require_POST
def put_away(request):
    """Hide or bring back the checklist for this session."""
    if request.POST.get("show") == "1":
        request.session.pop(HIDDEN, None)
    else:
        request.session[HIDDEN] = True
    app = personal.mine(request.user, personal.SAMPLE)
    return redirect("application", pk=app.pk) if app else redirect("dashboard")


@login_required
@require_POST
def simple_view(request, pk):
    """An owner draws their application simply, or in full. Nothing else changes."""
    app, _ = application_for(request.user, pk, owner=True)
    personal.set_simple(request.user, app, request.POST.get("simple") == "1")
    messages.success(
        request,
        "This workspace now shows Home, Library, Conversations and Map first."
        if app.simple_view
        else "The full workspace is shown. Settings → Appearance brings the simple view back.",
    )
    return redirect("application", pk=app.pk)
