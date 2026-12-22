"""Chat: the conversation screens, their submissions, and the streamed answer.

`chat` is a real POST form that answers synchronously through
`workbench.answer_question` with JavaScript off; `chat_stream` is the
EventSource the browser opens otherwise. The worker thread (`answer_worker`,
`run_answer`) owns the provider call and every database write for its
message, and the SSE generator does no ORM work (CLAUDE.md, Chat shape).
Split out of `workbench`, which keeps conversation storage and answering.
"""

import logging
import threading
import uuid
from collections import namedtuple
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from . import agent_catalog, metrics, presenting, usage_surface
from .agent_runtime import streaming
from .models import AIConfiguration, ChatConversation, ChatMessage, KnowledgeEntry
from .services import audit
from .workbench import (
    QuestionForm,
    access,
    answer_question,
    available_modes,
    clear_conversations,
    conversation_context,
    credential_available,
    failure_text,
    graph_version_choices,
    lexical_citations,
    lock_conversation,
    mode_options,
    new_graph_version,
    next_sequence,
    opening_mode,
    requested_mode,
    retention_days,
    retitle,
    retrieval_query,
    unavailable_reason,
    wants_stream,
)

logger = logging.getLogger(__name__)


#: Where the home's box stops.
DRAFT_LENGTH = 500

#: How an answer here would be made: the model, what is switched on, the mode.
AnswerSetup = namedtuple("AnswerSetup", "config ai_enabled graph_ai_enabled mode")


def answer_setup(app, conversation, request=None):
    """Read by a send and by the page alike. With no request, what a new chat opens on."""
    config = AIConfiguration.objects.filter(application=app, purpose="chat").first()
    ai_enabled = bool(config and config.enabled)
    graph_ai_enabled = AIConfiguration.objects.filter(
        application=app, purpose="graph_retrieval", enabled=True
    ).exists()
    # Mode is a property of the conversation. A new conversation may be started in a
    # chosen mode; sending a message can never change it, so a paid mode is never
    # entered by accident.
    if conversation:
        mode = conversation.mode
    elif request is None:
        mode = opening_mode(graph_ai_enabled, ai_enabled)
    else:
        mode = requested_mode(request, graph_ai_enabled, ai_enabled)
    return AnswerSetup(config, ai_enabled, graph_ai_enabled, mode)


@login_required
@require_http_methods(["GET", "POST"])
def chat_draft(request, pk):
    """A question typed on the application's home, in a new chat's composer, unsent.

    It comes in a POST because an address is kept: in the browser's history, in a
    copied link and in any log of requests. Nothing keeps it here either - no
    conversation, no session value, no model - and this is not the view that sends:
    the composer it draws posts to `chat`, and the field is `draft`, which `chat`
    does not read. Opened by its address, which holds no question, it is a new chat.
    """
    app, grant = access(request.user, pk, "chat", also=("knowledge",))
    if request.method == "GET":
        return redirect(f"{reverse('chat', args=[pk])}?new=1")
    draft = request.POST.get("draft", "").strip()[:DRAFT_LENGTH]
    form = QuestionForm(initial={"question": draft})
    return chat_page(request, app, grant, None, form, answer_setup(app, None))


@login_required
@require_http_methods(["GET", "POST"])
def chat(request, pk):
    app, grant = access(request.user, pk, "chat", also=("knowledge",))
    conversations = ChatConversation.objects.filter(application=app, user=request.user)
    selected_id = (
        request.POST.get("conversation")
        if request.method == "POST"
        else request.GET.get("conversation")
    )
    conversation = None
    if selected_id:
        try:
            selected_id = uuid.UUID(selected_id)
        except (ValueError, AttributeError):
            raise Http404 from None
        conversation = get_object_or_404(conversations, pk=selected_id)
    elif request.method == "GET" and request.GET.get("new") != "1":
        conversation = conversations.first()
    if request.method == "POST" and request.POST.get("action") == "clear":
        removed = clear_conversations(request.user, app)
        messages.success(
            request,
            f"Cleared {removed} conversation(s)." if removed else "You had no conversations.",
        )
        return redirect("chat", pk=pk)
    if request.method == "POST":
        form = QuestionForm(request.POST)
    else:
        # A starter question fills the composer and sends nothing: the reader
        # still presses Send, and can change it first. Works without script.
        # Only one this page offers: what a person types never goes in an address
        # (`chat_draft`), and a link somebody else wrote cannot fill the composer.
        starter = request.GET.get("q", "").strip()
        offered = chat_starters(app, request.user) if starter else []
        form = QuestionForm(initial={"question": starter if starter in offered else ""})
        presenting.returned(request, app, conversation)
    setup = answer_setup(app, conversation, request)
    _, ai_enabled, graph_ai_enabled, mode = setup
    if request.method == "POST" and form.is_valid():
        if mode not in dict(available_modes(graph_ai_enabled, ai_enabled)):
            form.add_error(None, unavailable_reason(mode))
        else:
            question = form.cleaned_data["question"]
            submission = submission_key(request)
            claim, first = claim_submission(app, request.user, submission)
            if not first:
                # The same send, again: a browser that lost the first response
                # cannot tell whether it was saved. Show what was saved - or, if
                # the first request is still being handled, say so. Never ask,
                # and pay for, the same question twice.
                destination = reverse("chat", args=[pk]) + (
                    f"?conversation={claim.conversation_id}" if claim.conversation_id else ""
                )
                if not claim.conversation_id:
                    messages.info(
                        request,
                        "That question is still being answered. It appears in your "
                        "conversations when it is done - there is no need to send it again.",
                    )
                if wants_stream(request):
                    return JsonResponse({"duplicate": True, "redirect": destination}, status=409)
                return redirect(destination)
            if mode in {"ai", "graph"} and wants_stream(request):
                # Streaming path: persist the exchange now and let the browser
                # open the event stream. The synchronous branch below stays the
                # no-JavaScript fallback and is never removed.
                try:
                    conversation, placeholder = start_answer(
                        app,
                        request.user,
                        conversation,
                        question,
                        mode,
                        graph_version=new_graph_version(request, app.pk, graph_ai_enabled),
                        submission=submission,
                        profile=chosen_profile(app, request) if conversation is None else None,
                    )
                except ValidationError as refused:
                    release_submission(claim)
                    return JsonResponse({"error": failure_text(refused)}, status=400)
                except Exception:
                    release_submission(claim)
                    raise
                settle_submission(claim, conversation)
                usage_surface.count(app.pk, "browser", "question")
                audit(
                    request.user,
                    "chat.answered",
                    placeholder.pk,
                    app.product.portfolio.organization,
                )
                return JsonResponse(
                    {
                        "conversation": str(conversation.pk),
                        "message": str(placeholder.pk),
                        "stream": reverse("chat-stream", args=[pk, placeholder.pk]),
                        "stop": reverse("chat-stop", args=[pk, placeholder.pk]),
                        "fragment": reverse("chat-message", args=[pk, placeholder.pk]),
                        # Whether a dropped connection may reconnect: with Redis
                        # the answer carries on and is replayed from where the
                        # browser left off; without it, reconnecting would start
                        # the answer again.
                        "resumes": streaming.resumable(),
                    },
                    status=201,
                )
            try:
                conversation = answer_question(
                    request.user,
                    app,
                    conversation,
                    question,
                    mode,
                    graph_version=(
                        conversation.graph_version
                        if conversation
                        else new_graph_version(request, app.pk, graph_ai_enabled)
                    ),
                    submission=submission,
                    profile=chosen_profile(app, request) if conversation is None else None,
                )
                settle_submission(claim, conversation)
                usage_surface.count(app.pk, "browser", "question")
                return redirect(f"{reverse('chat', args=[pk])}?conversation={conversation.pk}")
            except (ValidationError, ImproperlyConfigured) as error:
                # Nothing was saved, so the key is free again. The page that
                # re-renders carries a new one anyway.
                release_submission(claim)
                form.add_error(None, failure_text(error))
            except Exception:
                # Anything else: the key goes back if nothing was saved, so
                # the same retry is answered rather than refused as a repeat.
                release_submission(claim)
                raise
    return chat_page(request, app, grant, conversation, form, setup)


def chat_page(request, app, grant, conversation, form, setup):
    """The chat screen: this conversation, or a new one with `form` in its composer."""
    from .graphs import hidden_sources, published_revision, revision_added, revision_drift

    chat_config, ai_enabled, graph_ai_enabled, mode = setup
    conversations = ChatConversation.objects.filter(application=app, user=request.user)
    chat_key_present = bool(chat_config) and credential_available(chat_config, app)
    graph_versions = graph_version_choices(app.pk) if graph_ai_enabled else []
    published = published_revision(app.pk)
    published_graph = published.number if published else None
    # The revision this conversation actually answers from: its pinned version
    # when it has one, else the latest published. The banner and the answer
    # settings once disagreed - settings said v1 while the banner, measured
    # against the latest, said "answering from version 2".
    answering = published
    if conversation is not None and conversation.graph_version:
        from .models import GraphRevision

        answering = (
            GraphRevision.objects.filter(
                application=app, number=conversation.graph_version, published_at__isnull=False
            )
            .defer("data")
            .first()
            or published
        )
    answering_graph = answering.number if answering else None
    # How far that revision has moved from its sources. Shown, never
    # enforced: reproducibility is why answers come from a snapshot.
    # Counted over what this person may open, like every other count they are shown.
    hidden = hidden_sources(app, request.user) if answering else frozenset()
    published_changed, published_total = (
        revision_drift(answering, app.pk, hidden) if answering else (0, 0)
    )
    published_added = revision_added(answering, app.pk, hidden) if answering else 0
    history_messages = (
        conversation.messages.filter(application=app, user=request.user).order_by(
            "sequence", "created_at", "id"
        )
        if conversation
        else ChatMessage.objects.none()
    )
    history = Paginator(conversations, 20).get_page(request.GET.get("history"))
    history.object_list = list(history.object_list)
    # Which conversations an agent read further for, for their Agent tag.
    agent_catalog.mark(history.object_list, "message__conversation")
    message_pages = Paginator(history_messages, 60)
    message_page = message_pages.get_page(request.GET.get("messages", message_pages.num_pages))
    message_page.object_list = list(message_page.object_list)
    agent_calls = agent_catalog.calls("message", message_page.object_list)
    withhold(message_page.object_list, app, request.user)
    for message in message_page.object_list:
        message.agent_calls = agent_calls.get(message.pk, 0)
        # An answer still marked streaming that no stream in this process is
        # producing: its request was lost, or the server restarted mid-answer.
        # chat.js resumes it; without script, Regenerate is offered.
        live = message.status == "streaming" and streaming.is_live(message.pk)
        message.stranded = message.status == "streaming" and not live
        # With Redis an answer another tab or process is writing can be
        # followed from its first word, so the page picks it up too.
        message.following = live and streaming.resumable()
        message.resumes = streaming.resumable()
    lay_out(message_page.object_list, app)
    return render(
        request,
        "chat.html",
        {
            "application": app,
            "form": form,
            "conversation": conversation,
            "conversations": history,
            "message_page": message_page,
            "ai_enabled": ai_enabled,
            "chat_config": chat_config,
            "chat_key_present": chat_key_present,
            "grant": grant,
            "graph_ai_enabled": graph_ai_enabled,
            "mode": mode,
            "modes": mode_options(ai_enabled, graph_ai_enabled),
            "agent_profiles": agent_profiles(app) if conversation is None else [],
            "graph_versions": graph_versions,
            "retention_days": retention_days(app),
            "published_graph": published_graph,
            "published_changed": published_changed,
            "published_added": published_added,
            "published_total": published_total,
            # A fresh key per rendered composer; chat.js makes a new one after
            # each send it completes without reloading the page.
            "submission": uuid.uuid4(),
            "starters": chat_starters(app, request.user) if conversation is None else [],
            # Asked only of an empty chat: with nothing to read, every question
            # has the same answer, and what helps is a way to add something.
            "nothing_to_search": conversation is None
            and not KnowledgeEntry.objects.filter(application=app)
            .answerable()
            .visible_to(request.user)
            .exists(),
            "can_add": grant.role in {"owner", "contributor"},
            # What the collapsed "Answer settings" line says is in effect.
            "mode_label": dict(CHAT_MODE_LABELS).get(mode, mode),
            "answer_version": answering_graph,
            # A newer published version than the one this conversation is
            # pinned to, named separately rather than as what answers.
            "newer_published": published_graph
            if answering_graph and published_graph and published_graph != answering_graph
            else None,
        },
    )


#: How each answer mode reads on the settings line.
CHAT_MODE_LABELS = (("search", "Source excerpts"), ("ai", "AI answer"), ("graph", "Graph answer"))


def chat_starters(app, user):
    """Questions this person's own readable sources can answer, for an empty chat.

    Suggestions only: each fills the composer and sends nothing. They used to be
    the same three for every application - "How is a release rolled back?" to
    somebody whose library was one recipe - and the first thing offered was a
    question with no answer. See `personal.starters`.
    """
    from .personal import starters

    return starters(app, user)


def submission_key(request):
    """The composer's one-time key, if it is one. Anything else is no key."""
    try:
        return str(uuid.UUID(request.POST.get("submission", "")))
    except ValueError:
        return ""


#: How old a claim with nothing saved under it must be before it is taken for
#: abandoned - its request died, most often in a restart. Longer than any
#: answer may run (the runtimes stop a provider call at 120 seconds) with room
#: to spare, so a request that is merely slow is never answered twice.
CLAIM_ABANDONED_AFTER = timedelta(minutes=5)


def saved_under(app, user, key):
    """The conversation a send with this key saved its exchange in, if it did."""
    return (
        ChatMessage.objects.filter(application=app, user=user, submission=key)
        .values_list("conversation_id", flat=True)
        .first()
    )


def claim_submission(app, user, key):
    """(claim, True) for the request that may answer this key; (claim, False) after.

    The claim is written before anything else, in a transaction of its own, and
    the unique constraint decides the race: of two overlapping requests exactly
    one inserts, and the other is told it is a repeat. No key, no claim.

    A repeat is not always a duplicate of something that exists. If the send
    saved its exchange, the claim is pointed at it, so the repeat is shown it.
    If nothing was saved and the claim is older than any answer can take, its
    request died: the claim is taken over - by exactly one retry, since only one
    guarded delete can succeed - and this send is answered rather than refused
    forever. Otherwise the first request is still working.
    """
    from django.db import IntegrityError

    from .models import ChatSubmission

    if not key:
        return None, True
    for _ in range(2):
        try:
            with transaction.atomic():
                return ChatSubmission.objects.create(application=app, user=user, key=key), True
        except IntegrityError:
            pass
        claim = ChatSubmission.objects.filter(application=app, user=user, key=key).first()
        if claim is None:
            continue  # released between the insert and the read; try again
        saved = saved_under(app, user, key)
        if saved:
            if claim.conversation_id != saved:
                ChatSubmission.objects.filter(pk=claim.pk).update(conversation_id=saved)
                claim.conversation_id = saved
            return claim, False
        cutoff = timezone.now() - CLAIM_ABANDONED_AFTER
        abandoned, _ = ChatSubmission.objects.filter(pk=claim.pk, created_at__lt=cutoff).delete()
        if not abandoned:
            return claim, False
    return ChatSubmission.objects.get(application=app, user=user, key=key), False


def release_submission(claim):
    """Give a key back after a send that failed - but only if it saved nothing.

    Freeing it after the exchange was written would let the same send be asked,
    and paid for, a second time.
    """
    from .models import ChatSubmission

    if claim is None or saved_under(claim.application, claim.user, claim.key):
        return
    ChatSubmission.objects.filter(pk=claim.pk).delete()


def settle_submission(claim, conversation):
    """Point a claim at the conversation its send landed in."""
    from .models import ChatSubmission

    if claim is not None:
        ChatSubmission.objects.filter(pk=claim.pk).update(conversation=conversation)


def resend(request, pk, app, conversation, question, trim_from=None):
    """Re-ask a question, replacing the transcript from `trim_from` on success."""
    destination = f"{reverse('chat', args=[pk])}?conversation={conversation.pk}"
    try:
        answer_question(
            request.user,
            app,
            conversation,
            question,
            conversation.mode,
            graph_version=conversation.graph_version,
            trim_from=trim_from,
        )
    except (ValidationError, ImproperlyConfigured) as error:
        messages.error(request, failure_text(error))
    else:
        usage_surface.count(app.pk, "browser", "question")
    return redirect(destination)


def agent_profiles(app):
    from .profiles import for_application

    return for_application(app)


def chosen_profile(app, request):
    """The owner's agent profile a new conversation was started under, if any."""
    from .profiles import chosen

    return chosen(app, request.POST.get("profile"))


def start_answer(
    app, user, conversation, question, mode, graph_version=None, submission="", profile=None
):
    """Persist the question and an empty assistant row, then hand back the placeholder.

    Written before the provider is contacted so the transcript has somewhere to
    stream into, and so a dropped connection still leaves a record of the ask.
    The question is screened first (`screening.question`): masked where the
    owner's policy says, refused by an owner's filter with a `ValidationError`,
    and the worker reads it back from this row, so the model sees what is stored.
    """
    from . import screening

    asked = screening.question(app.pk, question, user=user)
    question = asked.text
    with transaction.atomic():
        if conversation is None:
            conversation = ChatConversation.objects.create(
                application=app,
                user=user,
                title=question[:120],
                mode=mode,
                graph_version=graph_version,
                profile=profile,
            )
        else:
            lock_conversation(conversation)
        sequence = next_sequence(conversation)
        ChatMessage.objects.create(
            application=app,
            user=user,
            conversation=conversation,
            role="user",
            status="complete",
            body=question,
            mode=mode,
            sequence=sequence,
            submission=submission,
            screening=asked.record,
        )
        placeholder = ChatMessage.objects.create(
            application=app,
            user=user,
            conversation=conversation,
            role="assistant",
            status="streaming",
            body="",
            mode=mode,
            sequence=sequence + 1,
        )
        conversation.save(update_fields=["updated_at"])
    return conversation, placeholder


def finish_answer(message_id, status, body, citations, error="", provider="", model=""):
    """Single guarded write that closes out a streaming message.

    The status predicate makes this idempotent and makes a racing stop a no-op,
    which is what lets exactly one thread own the row.
    """
    from . import screening, tone

    finished = timezone.now()
    flags = measured = None
    if body:
        app_id = ChatMessage.objects.filter(pk=message_id).values_list(
            "application_id", flat=True
        ).first()
        if app_id is not None:
            flags = screening.answer(app_id, body).record
            measured = tone.measure(body, tone.style_for(app_id))
    closed = ChatMessage.objects.filter(pk=message_id, status="streaming").update(
        screening=flags,
        tone=measured,
        status=status,
        body=body,
        citations=citations,
        error=error[:300],
        provider=provider,
        model=model,
        finished_at=finished,
    )
    if closed and metrics.enabled():
        asked = ChatMessage.objects.filter(pk=message_id).values_list("created_at", "mode")
        for created, mode in asked:
            metrics.record("digitalbrain.answer.duration",
                           (finished - created).total_seconds(),
                           mode=mode, provider=provider or "none", outcome=status)
    return closed


def answer_worker(
    user_id, app_id, message_id, question, history, session, mode="ai", graph_version=None
):
    """`run_answer`, on a connection narrowed to its application's rows (tenancy.py).

    A thread of its own has a connection of its own, which no request binds.
    """
    from . import tenancy

    with tenancy.scoped(app_id):
        run_answer(user_id, app_id, message_id, question, history, session, mode, graph_version)


def run_answer(user_id, app_id, message_id, question, history, session, mode, graph_version):
    """Own the provider call and every database write for one streamed answer.

    Runs off the request thread, so it re-resolves its own objects and always
    releases its connection.

    `mode` and `graph_version` carry the conversation's own settings. Without
    them this path answered every conversation as ordinary chat over lexical
    search, including ones the page labelled "Graph answer" and ones pinned to a
    particular published version.
    """
    from django.db import close_old_connections

    from .ai import chat_configuration, stream_chat_answer
    from .models import User

    status, body, citations, error, provider, model = "failed", "", [], "", "", ""
    try:
        user = User.objects.get(pk=user_id)
        app, config, token = chat_configuration(user, app_id, mode=mode)
        provider, model = config.provider, config.model
        query = retrieval_query(question, history)
        if mode == "graph":
            from .graph_ai import graph_citations

            citations_seed = graph_citations(app.pk, query, version=graph_version, user=user)
        else:
            citations_seed = lexical_citations(app, query, user)
        profile = (
            ChatConversation.objects.filter(messages__id=message_id)
            .values_list("profile", flat=True)
            .first()
        )
        from .models import AgentProfile

        if profile:
            profile = AgentProfile.objects.filter(pk=profile, application=app).first()
        # Passed only when there is one, so chat's own call is exactly as before.
        extra = {"profile": profile} if profile else {}
        body, citations = stream_chat_answer(
            user, app, config, token, question, citations_seed, history, session, **extra
        )
        status = "stopped" if session.stopped else "complete"
        session.emit("citations", {"citations": public_citations(citations)})
        if status == "complete":
            title = retitle(user, app, message_id, question, body)
            if title:
                session.emit("title", {"title": title})
    except (ValidationError, ImproperlyConfigured) as failure:
        error = failure_text(failure)
        session.emit("error", {"message": error})
    except (PermissionDenied, Http404):
        error = "Access to this application changed while the answer was in progress."
        session.emit("error", {"message": error})
    except Exception as failure:
        logger.warning(
            "streamed answer failed",
            extra={"event": "chat_answer_failed", "exception_type": type(failure).__name__},
        )
        error = "AI response unavailable."
        session.emit("error", {"message": error})
    finally:
        try:
            if status == "failed" and not body:
                finish_answer(message_id, "failed", "", [], error, provider, model)
            else:
                finish_answer(message_id, status, body, citations, error, provider, model)
            session.emit("done", {"status": status})
        finally:
            session.finish()
            close_old_connections()


def public_citations(citations):
    """Citations as the browser may see them: never the digest."""
    return [{"id": c["id"], "title": c["title"], "excerpt": c["excerpt"]} for c in citations or []]


@login_required
@require_http_methods(["GET"])
def chat_stream(request, pk, message_id):
    """Server-sent events for one assistant message.

    Authorization happens here, before the response is constructed: a permission
    error raised inside the generator would arrive after the 200 headers and
    truncate the body rather than returning 403.
    """
    app, _ = access(request.user, pk, "chat")
    access(request.user, pk, "knowledge")
    message = get_object_or_404(
        ChatMessage, pk=message_id, application=app, user=request.user, role="assistant"
    )
    # A finished answer is still replayed while Redis holds its events: a
    # browser reconnecting after the last word was written must get the words
    # it missed, not a 404. It is never started again - see `stream_answer`.
    if message.status != "streaming" and not streaming.replayable(message.pk):
        raise Http404
    history = conversation_context(message.conversation, app, request.user)
    question = (
        message.conversation.messages.filter(role="user", sequence=message.sequence - 1)
        .values_list("body", flat=True)
        .first()
    )
    if not question:
        raise Http404
    try:
        frames = stream_answer(request, request.user, app, message, question, history)
    except streaming.StreamCapacityError as full:
        return JsonResponse({"error": str(full)}, status=503)
    return event_stream(frames)


def stream_answer(request, user, app, message, question, history, name="chat-answer"):
    """The frames for one answer: its worker started here unless it already runs.

    One definition for the browser's stream and the API's. With Redis a request
    may be a reconnect - it carries `Last-Event-ID` - and then follows the
    answer instead of starting it, on whichever process it reached.
    """
    conversation = message.conversation
    # Only an answer still marked streaming may be started or closed out; a
    # finished one is only ever replayed.
    live = message.status == "streaming"

    def start(session):
        threading.Thread(
            target=answer_worker,
            args=(
                user.pk,
                app.pk,
                message.pk,
                question,
                history,
                session,
                conversation.mode,
                conversation.graph_version,
            ),
            name=f"{name}-{message.pk}",
            daemon=True,
        ).start()

    def interrupted(text):
        finish_answer(message.pk, "failed", text, [], streaming.INTERRUPTED)

    return streaming.attach(
        message.pk,
        request.headers.get("Last-Event-ID"),
        start if live else None,
        interrupted if live else None,
        asynchronous=served_by_event_loop(request),
    )


def served_by_event_loop(request):
    """Whether this request arrived through ASGI, whose response must not block.

    Under `web_server = "uvicorn"` the stream endpoints are routed to Django's
    ASGI handler (`digitalbrain/asgi.py`): this view still runs in a thread,
    but the frames it returns are read by the event loop, so they must be an
    async iterator that awaits rather than one that holds a thread.
    """
    from django.core.handlers.asgi import ASGIRequest

    return isinstance(request, ASGIRequest)


def event_stream(frames):
    response = StreamingHttpResponse(frames, content_type="text/event-stream")
    # No Content-Length, or waitress buffers the whole body instead of chunking.
    response["Cache-Control"] = "no-cache, no-transform"
    response["X-Accel-Buffering"] = "no"
    return response


@login_required
@require_http_methods(["POST"])
def chat_stop(request, pk, message_id):
    """Ask a running answer to stop. The worker still writes the row."""
    app, _ = access(request.user, pk, "chat")
    message = get_object_or_404(
        ChatMessage, pk=message_id, application=app, user=request.user, role="assistant"
    )
    if streaming.request_stop(message.pk):
        return JsonResponse({"status": "stopping"}, status=202)
    # No live stream in this process: close out an orphan left by a restart.
    finish_answer(message.pk, "stopped", message.body, message.citations)
    return JsonResponse({"status": "stopped"}, status=202)


@login_required
@require_http_methods(["GET"])
def chat_message(request, pk, message_id):
    """The server-rendered fragment for one finished message.

    The browser swaps this in when a stream ends so provider Markdown is only
    ever rendered by the trusted template filter, never by JavaScript.
    """
    app, grant = access(request.user, pk, "chat")
    message = get_object_or_404(ChatMessage, pk=message_id, application=app, user=request.user)
    message.agent_calls = agent_catalog.calls("message", [message]).get(message.pk, 0)
    withhold([message], app, request.user)
    lay_out([message], app, question_of(message) if app.simple_view else "")
    return render(
        request,
        "_chat_message.html",
        {
            "message": message,
            "application": app,
            "mode": message.conversation.mode,
            "can_add": grant.role in {"owner", "contributor"},
        },
    )


def question_of(message):
    """The question an answer is to: the last one before it in its conversation."""
    return (
        ChatMessage.objects.filter(
            conversation=message.conversation, role="user", sequence__lt=message.sequence
        )
        .order_by("-sequence")
        .values_list("body", flat=True)
        .first()
        or ""
    )


def lay_out(messages, app, asked=""):
    """How a workspace drawn simply shows an answer that is passages: each on its own,
    under the source it is from, with the lines nearest the question marked as they are
    where the source opens.

    Drawn from the answer's own citations, and only where they are what the stored
    answer says, so nothing is shown that was not answered. `asked` is the question a
    single message answers; in a list it is read on the way past."""
    if not app.simple_view:
        return
    from .reading import blocks, mark
    from .workbench import readable_evidence, shortened

    for message in messages:
        if message.role == "user":
            asked = message.body
            continue
        message.asked = asked
        # For "Find a passage instead". Its own, never the composer's: chat.js renews that
        # one after a send, and a key already used opens the conversation it was used in.
        message.passage_key = uuid.uuid4()
        citations = message.citations or []
        if (
            message.mode != "search"
            or message.status != "complete"
            or message.body != readable_evidence(citations)
        ):
            continue
        message.found_nothing = not citations
        message.passages = []
        for number, citation in enumerate(citations, 1):
            text = shortened(citation["excerpt"])
            found = blocks(text)
            if not found:
                continue
            mark(found, (0, len(text)), asked)
            title = citation.get("title", "")
            if (
                len(found) > 1
                and found[0].kind == "heading"
                and not found[0].marked
                and found[0].text.casefold() == title.casefold()
            ):
                # The title is the line above it already.
                found = found[1:]
            message.passages.append(
                {
                    "chip": {
                        "id": citation.get("id"),
                        "title": title,
                        "graph_version": citation.get("graph_version"),
                        "as_of": citation.get("as_of"),
                        "stands": citation.get("stands", ""),
                        "numbers": [number],
                        "excerpts": [{"number": number, "text": citation["excerpt"]}],
                    },
                    "blocks": found,
                    "line": next((block for block in found if block.marked), found[0]),
                }
            )


def withhold(messages, app, user):
    """Hide a past answer that cites a source this person may no longer open.

    An answer is checked when it is written; access can end afterwards - a Jira
    check that now says no, a list nobody renewed for `EXPIRES_HOURS`. Its text
    may quote the source, so the whole answer and its source chips are held
    back on every later reading, never only the chips (tracker A4). Nothing is
    changed in the database: access restored shows it again.
    """
    from .models import KnowledgeEntry
    from .permissions import path_unrecorded, quoted_sources
    from .permissions import withheld as kept_back

    citations = [
        citation
        for message in messages
        if message.role == "assistant"
        for citation in message.citations or []
    ]
    cited = set().union(*map(quoted_sources, citations))
    if not cited:
        return
    sources = KnowledgeEntry.objects.filter(application=app)
    if not any(map(path_unrecorded, citations)):
        sources = sources.filter(pk__in=_uuids(cited))
    hidden = sources.hidden_ids(user)
    for message in messages:
        if message.role != "assistant":
            continue
        if any(kept_back(citation, hidden) for citation in message.citations or []):
            message.withheld = True
            message.body = ""
            message.citations = []
    date_sources(messages, app)


def date_sources(messages, app):
    """Say how old each cited source is, and whether it still stands.

    A citation is checked as the answer is written, and kept: what it quotes
    can be superseded the next day, and the chip went on reading as current.
    Worked out on reading and never stored. A source that is gone is said to be,
    rather than left undated."""
    from .models import KnowledgeEntry

    cited = [
        citation
        for message in messages
        if message.role == "assistant"
        for citation in message.citations or []
        if citation.get("id")
    ]
    if not cited:
        return
    entries = {
        str(row["pk"]): row
        for row in KnowledgeEntry.objects.filter(
            application=app, pk__in=_uuids({str(citation["id"]) for citation in cited})
        ).values("pk", "created_at", "active", "digest", "sensitivity")
    }
    for citation in cited:
        row = entries.get(str(citation["id"]))
        if row is None:
            citation["stands"] = "removed since"
            continue
        citation["as_of"] = row["created_at"]
        if not row["active"]:
            citation["stands"] = "replaced or retired since"
        elif citation.get("digest") and citation["digest"] != row["digest"]:
            citation["stands"] = "changed since"
        elif row["sensitivity"] == "restricted":
            citation["stands"] = "restricted since"


def _uuids(values):
    found = []
    for value in values:
        try:
            found.append(uuid.UUID(value))
        except (ValueError, TypeError):
            continue
    return found


def owned_conversation(user, app, conversation_id):
    return get_object_or_404(ChatConversation, pk=conversation_id, application=app, user=user)


@login_required
@require_http_methods(["POST"])
def chat_conversation(request, pk, conversation_id):
    """Rename, change mode, or delete one of the signed-in user's own conversations."""
    app, _ = access(request.user, pk, "chat")
    conversation = owned_conversation(request.user, app, conversation_id)
    action = request.POST.get("action")
    organization = app.product.portfolio.organization
    if action == "delete":
        with transaction.atomic():
            audit(request.user, "chat.conversation_deleted", conversation.pk, organization)
            conversation.delete()
        messages.success(request, "Conversation deleted.")
        return redirect("chat", pk=pk)
    if action == "rename":
        title = request.POST.get("title", "").strip()[:120]
        if not title:
            messages.error(request, "Enter a conversation name.")
        else:
            with transaction.atomic():
                conversation.title = title
                # A human name is never overwritten by a generated one.
                conversation.title_locked = True
                conversation.save(update_fields=["title", "title_locked", "updated_at"])
                audit(request.user, "chat.conversation_renamed", conversation.pk, organization)
    elif action == "graph-version":
        raw = request.POST.get("graph_version", "")
        if raw == "":
            conversation.graph_version = None
        else:
            from .graph_ai import available_graph_versions

            try:
                chosen = int(raw)
            except (TypeError, ValueError):
                chosen = None
            if chosen not in available_graph_versions(app.pk):
                messages.error(request, "Choose an available graph version.")
                return redirect(f"{reverse('chat', args=[pk])}?conversation={conversation.pk}")
            conversation.graph_version = chosen
        conversation.save(update_fields=["graph_version", "updated_at"])
    elif action == "mode":
        graph_ai_enabled = AIConfiguration.objects.filter(
            application=app, purpose="graph_retrieval", enabled=True
        ).exists()
        ai_enabled = AIConfiguration.objects.filter(
            application=app, purpose="chat", enabled=True
        ).exists()
        mode = request.POST.get("mode", "")
        if mode not in dict(available_modes(graph_ai_enabled, ai_enabled)):
            messages.error(request, "Choose an available answer mode.")
        else:
            conversation.mode = mode
            conversation.save(update_fields=["mode", "updated_at"])
    else:
        raise Http404
    return redirect(f"{reverse('chat', args=[pk])}?conversation={conversation.pk}")


@login_required
@require_http_methods(["POST"])
def chat_regenerate(request, pk, message_id):
    """Discard an assistant answer and its question, then re-ask the same question."""
    app, _ = access(request.user, pk, "chat")
    access(request.user, pk, "knowledge")
    answer = get_object_or_404(
        ChatMessage, pk=message_id, application=app, user=request.user, role="assistant"
    )
    conversation = answer.conversation
    question = (
        conversation.messages.filter(role="user", sequence=answer.sequence - 1)
        .values_list("body", flat=True)
        .first()
    )
    if not question:
        raise Http404
    if answer.status == "streaming" and streaming.is_live(answer.pk):
        # Still being written by a live stream: replacing it now would race the
        # worker that owns the row.
        messages.info(request, "That answer is still being written. Wait for it to finish.")
        return redirect(f"{reverse('chat', args=[pk])}?conversation={conversation.pk}")
    # The old exchange is removed by answer_question once a replacement exists.
    return resend(request, pk, app, conversation, question, trim_from=answer.sequence - 1)


@login_required
@require_http_methods(["POST"])
def chat_edit(request, pk, message_id):
    """Replace a question and drop everything after it, then re-ask."""
    app, _ = access(request.user, pk, "chat")
    access(request.user, pk, "knowledge")
    original = get_object_or_404(
        ChatMessage, pk=message_id, application=app, user=request.user, role="user"
    )
    conversation = original.conversation
    question = request.POST.get("question", "").strip()[:2000]
    if not question:
        messages.error(request, "Enter a question.")
        return redirect(f"{reverse('chat', args=[pk])}?conversation={conversation.pk}")
    return resend(request, pk, app, conversation, question, trim_from=original.sequence)


@login_required
@require_POST
def chat_helpful(request, pk, message_id):
    """Mark one of your own answers helpful, or take the mark back. A plain POST:
    it works with JavaScript off, and the page is drawn again with the mark."""
    app, _ = access(request.user, pk, "chat")
    message = get_object_or_404(
        ChatMessage, pk=message_id, application=app, user=request.user, role="assistant",
        status="complete",
    )
    rating = "" if message.rating == "helpful" else "helpful"
    ChatMessage.objects.filter(pk=message.pk).update(rating=rating)
    audit(request.user, "chat.answer_rated", message.pk, app.product.portfolio.organization,
          details={"rating": rating or "none"})
    return redirect(
        f"{reverse('chat', args=[pk])}?conversation={message.conversation_id}#message-{message.pk}"
    )
