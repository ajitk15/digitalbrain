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


def said(question):
    """A question as two people would call it the same one."""
    return " ".join(question.split()).casefold()


def suggested(app, user):
    """The first conversation in which the suggested question was really answered: the
    answer is complete and quotes the passage that holds it. None until there is one."""
    from .models import ChatMessage

    asked = [
        (message.conversation_id, message.sequence)
        for message in ChatMessage.objects.filter(application=app, user=user, role="user")
        .only("body", "conversation_id", "sequence")
        .order_by("created_at")
        if said(message.body) == said(personal.CHECK_QUESTION)
    ]
    for conversation, sequence in asked:
        quoted = ChatMessage.objects.filter(
            conversation=conversation, role="assistant", status="complete", sequence=sequence + 1
        ).values_list("citations", flat=True)
        if any(
            all(word in citation.get("excerpt", "").casefold() for word in personal.CHECK_WORDS)
            for citations in quoted
            for citation in citations
        ):
            return conversation
    return None


def found_again(app, user, added):
    """Whether an answer quotes one of the notes added during the demonstration."""
    from .models import ChatMessage

    if not added:
        return False
    answers = ChatMessage.objects.filter(
        application=app, user=user, role="assistant", status="complete"
    ).values_list("citations", flat=True)
    return any(citation.get("id") in added for citations in answers for citation in citations)


def returned(request, app, conversation):
    """Coming back to the suggested question, after looking at something else."""
    if (
        active(request)
        and conversation is not None
        and "map" in request.session.get(SEEN, [])
        and conversation.pk == suggested(app, request.user)
    ):
        note(request, "resumed")


def checklist(request, app):
    """The rehearsal's steps with where each is done and whether it has been.

    Read from what happened - an answer that quotes the passage, a note an answer found -
    and from the pages this session opened, so a tick is never a claim somebody made by
    clicking it. Nothing that was asked is kept for this: it is looked up in the sample's
    own conversations, and only its answer counts.
    """
    from django.urls import reverse
    from django.utils.http import urlencode

    from .models import KnowledgeEntry

    seen = request.session.get(SEEN, [])
    chat, home = reverse("chat", args=[app.pk]), reverse("application", args=[app.pk])
    first = suggested(app, request.user)
    asked = f"{chat}?conversation={first}" if first else ""
    added = {
        str(pk)
        for pk in KnowledgeEntry.objects.filter(application=app, active=True)
        .exclude(source__startswith=personal.SAMPLE_PREFIX)
        .values_list("pk", flat=True)
    }
    found = found_again(app, request.user, added)
    question = f"{chat}?" + urlencode({"new": "1", "q": personal.CHECK_QUESTION})
    if added and not found:
        add = {"label": "Ask about your note", "url": f"{home}#home-question",
               "about": "The note is saved. Ask for something only it says."}
    else:
        add = {"label": "Add a note and find it", "modal": True,
               "url": reverse("source-add", args=[app.pk]) + "?kind=note",
               "about": "Save something new, then ask about it."}
    return [
        {"key": "open", "at": "0:00", "label": "Open the sample", "url": home, "done": True,
         "about": "Three made-up notes, and nothing of yours."},
        {"key": "ask", "at": "0:30", "label": "Ask what to bring", "url": asked or question,
         "done": first is not None, "about": "Choose the first suggested question."},
        {"key": "source", "at": "1:20", "label": "Check it in the source",
         "url": asked or question, "done": "source" in seen,
         "about": "Open the source beside the answer. The line it quoted is marked."},
        {"key": "map", "at": "2:00", "label": "Open the Map",
         "url": reverse("graph", args=[app.pk]), "done": "map" in seen,
         "about": f"Choose {personal.SHARED_REFERENCE}: three notes name the same booking."},
        {"key": "add", "at": "3:00", "done": found, **add},
        {"key": "resume", "at": "4:15", "label": "Go back to the first question",
         "url": asked or chat, "done": "resumed" in seen,
         "about": "It is under Continue, where it was left."},
        # Never ticked: doing it is what empties this list.
        {"key": "restart", "at": "4:40", "label": "Restart the sample", "modal": True,
         "url": reverse("demo-restart"), "done": False,
         "about": "Puts the three notes back for the next person, and starts this list again."},
    ]


# ── views ─────────────────────────────────────────────────────────────────────


@login_required
@require_POST
def create_workspace(request):
    """"Start with my notes": one press, then its home with a note to write."""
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
    """"Explore the sample": make it if it is not there, then show only it."""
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
