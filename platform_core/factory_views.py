"""Code Factory's screens: plans, runs, each agent's report, and review.

Split out of `workbench` along a line it already had: the chat and knowledge
views there, the Code Factory views here. Access goes through the same
`workbench.access`, so nothing about who may see or approve what moved.
"""

import json
import re
from types import SimpleNamespace

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import models, transaction
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseNotAllowed,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from . import agent_catalog, usage_surface
from .code_factory import visible_plans, visible_runs
from .model_catalog import MODEL_CHOICES
from .models import (
    AIConfiguration,
    ChangePlan,
    KnowledgeEntry,
)
from .services import audit
from .workbench import access, published_graph_version


def plans(request, pk):
    """Start a run, and see the ones this application has made.

    This used to carry a second way to make a change plan - a form somebody
    filled in, with an AI-drafted first attempt - and a list of every plan an
    application held. Neither survived contact with the pipeline: a plan is
    what a run produces, it is read on the run that produced it, and the list
    was a worse route to the same thing with no ticket and no stage on it.

    The drafting POST paths went with the list. They had no page posting to
    them, which is code claiming a capability the product does not offer.
    """
    from .code_factory import NO_GRAPH, model_problem, ticket_choices
    from .models import Connector, FactoryRun

    app, grant = access(request.user, pk, "code_factory")
    connectors = Connector.objects.filter(application=app, enabled=True)
    if request.method == "POST" and request.POST.get("action") == "analyse":
        from .code_factory import start_run

        access(request.user, pk, "code_factory", write=True)
        entry = get_object_or_404(
            KnowledgeEntry, pk=request.POST.get("ticket"), application=app, active=True
        )
        connector = Connector.objects.filter(
            pk=request.POST.get("connector"), application=app
        ).first()
        try:
            run = start_run(request.user, pk, entry, connector=connector)
        except ValidationError as error:
            # A run with nothing to cite is refused rather than queued, so this
            # is an answer to give the person now, not a 500.
            messages.error(request, " ".join(error.messages))
            return redirect("plans", pk=pk)
        usage_surface.count(app.pk, "browser", "factory_run")
        messages.success(
            request,
            f"Queued analysis of {entry.title}. Its stages appear below as it runs.",
        )
        return redirect("run-detail", pk=pk, run_id=run.pk)
    if request.method == "POST" and request.POST.get("action") == "manual":
        return ticket_new(request, pk)
    if request.method == "POST":
        return HttpResponseNotAllowed(["GET"])
    mine = visible_runs(FactoryRun.objects.filter(application=app), app, request.user)
    runs_shown = list(mine.prefetch_related("phases", "events")[:5])
    tickets = ticket_choices(app, viewer=request.user)
    return render(
        request,
        "plans.html",
        {
            "application": app,
            "grant": grant,
            # Analysis is refused without one, so the form is not offered either:
            # a button that can only fail is worse than a sentence saying why.
            "published_graph": published_graph_version(app.pk),
            "unblock": dict(
                zip(
                    ("title", "detail", "url", "button", "modal"),
                    graph_unblock(app, grant),
                    strict=True,
                )
            )
            if not published_graph_version(app.pk)
            else None,
            # The same words start_run and execute refuse with (CLAUDE.md: NO_GRAPH).
            "no_graph": NO_GRAPH,
            # And the same check start_run makes before it queues anything.
            "model_problem": model_problem(app),
            # Where it is fixed: no model chosen is AI settings, no key is Credentials.
            "model_chosen": AIConfiguration.objects.filter(
                application=app, purpose="plan_drafting", enabled=True
            )
            .exclude(model="")
            .exists(),
            "runs": agent_catalog.mark(list(runs_shown), "run"),
            "more_runs": mine.count() > len(runs_shown),
            "active": any(run.in_flight for run in runs_shown),
            "tickets": tickets,
            # With a graph and no ticket the form used to vanish and leave nothing
            # in its place, which read as a broken page rather than a missing import.
            "no_tickets": dict(
                zip(
                    ("title", "detail", "url", "button"),
                    tickets_unblock(app, grant, connectors, request.user),
                    strict=True,
                )
            )
            if not tickets
            else None,
            # Tickets → "Plan a change" opens here with its ticket chosen. Only
            # a choice already in the list can be selected, so the parameter
            # cannot offer a ticket the list would not.
            "selected_ticket": request.GET.get("ticket", ""),
            "connectors": connectors,
            # The queue an analysis runs against defaults to the connector that
            # imported most recently - the one whose tickets are on screen -
            # rather than to "any". With a single connector configured, "any" and
            # "that one" are the same choice, and the template drops it.
            "default_connector": connectors.order_by(
                models.F("last_synced_at").desc(nulls_last=True), "name"
            ).first(),
        },
    )


def graph_unblock(app, grant):
    """What stands between this application and a published graph, as one step.

    Code Factory cannot analyse without a published graph, and used to say so
    in a paragraph. This names the exact next thing - publish the draft that
    exists, generate one from the sources that exist, or add sources - and
    what doing it unlocks. Returns (headline, detail, url, button, modal).
    """
    from .graphs import sources_for
    from .models import GraphRevision

    can_act = grant.role in {"owner", "contributor"}
    draft = GraphRevision.objects.filter(application=app).order_by("-number").first()
    if draft is not None:
        return (
            f"Publish graph version {draft.number}",
            "A draft is ready. Publishing it lets Code Factory analyse tickets against it; "
            "every gap a run finds will cite evidence from it.",
            reverse("graph", args=[app.pk]) + "?tab=versions",
            "Review and publish" if can_act else "",
            False,
        )
    if sources_for(app.pk).exists():
        return (
            "Generate a graph",
            "Sources are in, but no graph has been built from them yet. Generate one, "
            "publish it, and tickets can be analysed.",
            reverse("graph-generate", args=[app.pk]),
            "Generate a graph" if can_act else "",
            True,
        )
    return (
        "Add sources first",
        "Code Factory compares tickets with what this application's documents say. "
        "Add requirements and design documents, then generate and publish a graph.",
        reverse("source-add", args=[app.pk]),
        "Add sources" if can_act else "",
        True,
    )


def tickets_unblock(app, grant, connectors, viewer):
    """Why no imported ticket is offered to this person, as one step.

    `ticket_choices` drops what is retired, restricted or hidden by the source's
    own permissions, and a connector that never imported, or failed, imports
    nothing - five different fixes behind one empty list. This says which,
    from records already kept. Returns (headline, detail, url, button); the
    Connectors screen is owner-only, so only an owner gets its button.
    """
    imported = KnowledgeEntry.objects.filter(application=app, active=True).exclude(source="")
    open_connectors = "Open Connectors" if grant.role == "owner" else ""
    connectors_url = reverse("connectors", args=[app.pk])
    if imported.exists():
        answerable = imported.answerable()
        if not answerable.exists():
            return (
                "Every imported ticket is restricted",
                f"{imported.count()} imported record(s) are marked restricted, and a "
                "restricted source is never handed to AI. Lift the restriction on the "
                "tickets a run should read.",
                reverse("tickets", args=[app.pk]),
                "Open Tickets" if grant.role == "owner" else "",
            )
        # The switch is the connector's own "Enforce source permissions" box:
        # off (the default), its records are visible at once, no import needed.
        enforcing = connectors.filter(enforce_permissions=True).order_by("name").first()
        where = enforcing.name if enforcing else "the Jira connector"
        return (
            "Imported tickets are hidden from you by Jira's permissions",
            f"{answerable.count()} ticket(s) were imported with Enforce source permissions "
            "on, and none lists your account among the people Jira lets browse it. Either "
            f"turn off Enforce source permissions on {where}, which makes them visible at "
            "once, or keep it on and make your email address here match your Jira "
            "account's (an operator can link the two with manage.py link_identity), then "
            "import again.",
            reverse("connector-edit", args=[app.pk, enforcing.pk])
            if enforcing
            else connectors_url,
            (f"Edit {enforcing.name}" if enforcing else open_connectors)
            if grant.role == "owner"
            else "",
        )
    connector = connectors.order_by(
        models.F("last_attempt_at").desc(nulls_last=True), "name"
    ).first()
    if connector is None:
        return (
            "Connect Jira or ServiceNow",
            "Code Factory analyses tickets imported from a connector. Add one and import, "
            "or enter a ticket by hand with New ticket.",
            connectors_url,
            "Add a connector" if grant.role == "owner" else "",
        )
    if connector.last_status == "failed":
        return (
            f"The last import from {connector.name} failed",
            connector.last_error or "It did not say why. Try Import again on Connectors.",
            connectors_url,
            open_connectors,
        )
    if connector.last_status == "empty":
        return (
            f"{connector.name} found no tickets",
            connector.last_error
            or "Its last import returned nothing. Check its filter (the JQL for Jira).",
            connectors_url,
            open_connectors,
        )
    return (
        f"Import tickets from {connector.name}",
        "The connector is saved but has not imported anything yet. Press Import on "
        "Connectors, or give it a schedule.",
        connectors_url,
        open_connectors,
    )


@login_required
@require_http_methods(["GET", "POST"])
def ticket_new(request, pk):
    """Enter a ticket by hand, on a page of its own.

    Opened as a popup from Code Factory by `modal.js`, which fetches this URL
    and lifts its `<main>`; with JavaScript off the button navigates here. The
    ticket is kept on the run alone and never becomes knowledge - see
    `code_factory.start_run`.
    """
    from .code_factory import NO_GRAPH, model_problem, start_run

    app, _ = access(request.user, pk, "code_factory", write=True)
    published = published_graph_version(app.pk)
    title = request.POST.get("title", "")[:300]
    description = request.POST.get("description", "")
    # What start_run would refuse, said before anyone types a ticket.
    blocked = (NO_GRAPH if not published else model_problem(app)) or ""
    error = blocked
    if request.method == "POST":
        try:
            run = start_run(request.user, pk, title=title, body=description)
        except ValidationError as refusal:
            error = " ".join(refusal.messages)
        else:
            usage_surface.count(app.pk, "browser", "factory_run")
            messages.success(
                request,
                f"Queued analysis of {run.ticket_title}. Its stages appear below as it runs.",
            )
            return redirect("run-detail", pk=pk, run_id=run.pk)
    return render(
        request,
        "ticket_new.html",
        {
            "application": app,
            "published_graph": published,
            "title": title,
            "description": description,
            "error": error,
            "blocked": blocked,
        },
    )


def snapshot_paths(run, paths):
    """Which of these paths the run's pinned Code Graph snapshot holds.

    What tags a file as coming from the code graph: the design phase names
    files from the snapshot's structure, and offline implementation reads their
    contents from it. Asked only about the paths on screen - a snapshot can hold
    thousands of files.
    """
    paths = {path for path in paths if path}
    if run is None or not run.code_snapshot_id or not paths:
        return set()
    from .models import CodeFile

    return set(
        CodeFile.objects.filter(snapshot_id=run.code_snapshot_id, path__in=paths).values_list(
            "path", flat=True
        )
    )


IDENTIFIER = re.compile(r"[A-Za-z_]\w*")


def target_tags(run, targets):
    """What each gap target is, for the tag beside it: {target: {"kind", "path"}}.

    "code" is a file the pinned snapshot holds, "new" a file the change would
    create, "symbol" a function or class the snapshot defines (in "path").
    Paths are read with `repository_path`, the rule implementation uses to
    decide what to open, so a tag never says "new file" about something no
    change will write - it used to say so of every function, setting, endpoint
    and requirement a plan named. Any other target is a name and has no tag.
    """
    from django.db.models import Q

    from .code_factory_agents import repository_path
    from .models import CodeFile

    targets = [target for target in dict.fromkeys(targets) if target]
    if run is None or not run.code_snapshot_id or not targets:
        return {}
    paths = {target: repository_path(target) for target in targets}
    held = snapshot_paths(run, paths.values())
    tags = {
        target: {"kind": "code" if path in held else "new", "path": path}
        for target, path in paths.items()
        if path
    }
    names = [target for target in targets if not paths[target] and IDENTIFIER.fullmatch(target)]
    if names:
        condition = Q()
        for name in names:
            condition |= Q(content__contains=name)
        defined = {}
        for path, symbols in (
            CodeFile.objects.filter(snapshot_id=run.code_snapshot_id)
            .filter(condition)
            .values_list("path", "symbols")
        ):
            for symbol in symbols or ():
                if isinstance(symbol, dict) and symbol.get("name"):
                    defined.setdefault(symbol["name"], path)
        tags.update(
            {name: {"kind": "symbol", "path": defined[name]} for name in names if name in defined}
        )
    return tags


@login_required
@require_http_methods(["GET"])
def plan_item(request, pk, plan_id, item_id):
    """One gap, with the evidence behind it.

    A page rather than a panel because `modal.js` opens it by fetching this URL
    and lifting its `<main>`: there is no fragment mode, and with JavaScript off
    the link simply navigates here. Read-only - choosing whether to implement it
    is a decision about the whole plan and stays on the review form, where it is
    made once.
    """
    from .code_factory_evidence import ticket_label, ticket_passages
    from .models import FactoryRun
    from .permissions import withheld as kept_back

    app, grant = access(request.user, pk, "code_factory")
    plan = get_object_or_404(
        visible_plans(ChangePlan.objects.all(), app, request.user), application=app, pk=plan_id
    )
    item = get_object_or_404(plan.items, pk=item_id)
    run = FactoryRun.objects.filter(plan=plan).select_related("code_snapshot__repository").first()
    # A quotation from a source this person may not open is withheld, and said
    # to be: the requester was shown it, the reader is not (`visible_to`).
    hidden = KnowledgeEntry.objects.filter(application=app).hidden_ids(request.user)
    withheld = [c for c in item.citations if kept_back(c, hidden)]
    if withheld:
        item.citations = [c for c in item.citations if not kept_back(c, hidden)]
    return render(
        request,
        "plan_item.html",
        {
            "application": app,
            "grant": grant,
            "plan": plan,
            "item": item,
            "run": run,
            "target_tags": target_tags(run, item.targets),
            "ticket_label": ticket_label(run),
            # Only a gap the analysis classed as stated in the ticket is pointed
            # back into it; the others are found by comparison, not stated.
            "ticket_passages": ticket_passages(run, item) if item.category == "stated" else [],
            "withheld": len(withheld),
        },
    )


@login_required
@require_http_methods(["GET"])
def runs(request, pk):
    """Every run this application has ever made, newest first.

    Separate from the Code Factory screen because that screen is for starting
    work and this one is for looking back at it: a run is kept for as long as
    the application is, and ten rows on a busy application is not a history.
    """
    from .models import FactoryRun

    app, grant = access(request.user, pk, "code_factory")
    page = Paginator(
        visible_runs(FactoryRun.objects.filter(application=app), app, request.user)
        .prefetch_related("phases"),
        20,
    ).get_page(request.GET.get("page"))
    return render(
        request,
        "runs.html",
        {
            "application": app,
            "grant": grant,
            "page": page,
            "active": any(run.in_flight for run in agent_catalog.mark(page, "run")),
        },
    )


#: The agents of stage four, in order, with what each one is for. Named here
#: rather than read from the phase rows so a row exists before its phase does:
#: "not started yet" is the state somebody is looking at before they press the
#: button, and a missing row cannot say it.
AGENT_ROW = (
    ("work_order", "Work order", "Decides what each file must end up doing"),
    ("implementation", "Implementation", "Writes the new contents of each file"),
    ("tests", "Test author", "Writes the tests that prove the change"),
    ("review", "Change review", "Reads the finished files against the approved items"),
    ("verification", "Pre-write checks", "Re-reads every file before anything is written"),
    ("delivery", "Pull request", "Branches, commits and opens a draft"),
)


#: Each implementation agent in full, for the popup its row opens. The row keeps
#: the one-line version in AGENT_ROW. `model` says whether the agent calls one:
#: the last two are deterministic code, and naming a model for them would be
#: inventing a fact.
AGENT_EXPLAINED = {
    "work_order": {
        "does": "Reads every approved gap together and decides, for each file the "
        "change touches, what that file must end up doing and how to tell.",
        "reads": "The approved gaps, and the current contents of each file they name.",
        "produces": "One intent and a short list of checks per file, plus any approved "
        "gap that no file could satisfy.",
        "never": "Writes code. It only states what each file is for.",
        "model": True,
    },
    "implementation": {
        "does": "Writes the new contents of each file, one file at a time, against the "
        "intent the work order set for it.",
        "reads": "The work order, the approved gaps, each file as it is now, and - "
        "read-only - the code those files import and the modules the gaps name, so "
        "it calls existing code as it really is.",
        "produces": "A complete new version of every file it changes or creates.",
        "never": "Touches the repository. The files are held here until you publish.",
        "model": True,
    },
    "tests": {
        "does": "Writes the tests that prove the change. It uses the test files the "
        "approved gaps name; when they name none, it picks one per changed source file "
        "from the repository's own layout, extending an existing test where there is one.",
        "reads": "The approved gaps, the files the implementation agent wrote, any "
        "existing test file it is extending, and which test framework and CI the "
        "repository is configured with - so new tests use what is already there.",
        "produces": "New or updated test files.",
        "never": "Runs the tests. The repository's own CI does, once a pull request exists.",
        "model": True,
    },
    "review": {
        "does": "Reads each finished file against the approved gap and intent it was "
        "written for, and rejects anything that falls short or goes further.",
        "reads": "The work order and every file the other agents wrote.",
        "produces": "A keep or reject decision per file, with the reason for each rejection.",
        "never": "Edits a file. A rejected file is simply left out of the change.",
        "model": True,
    },
    "verification": {
        "does": "Re-reads every file just before anything is written, so nothing lands "
        "on top of a change somebody else made in the meantime.",
        "reads": "Each target file as it is now, compared with the version the agents read.",
        "produces": "A list of the files checked, and the new paths confirmed still absent.",
        "never": "Calls a model. These are fixed checks: paths, elisions and staleness.",
        "model": False,
    },
    "delivery": {
        "does": "Creates a branch, commits the kept files and opens a draft pull request.",
        "reads": "The files that survived review, and the confirmed repository and branch.",
        "produces": "A branch and a draft pull request. Nothing is merged.",
        "never": "Calls a model, or runs anything without your Yes on the summary.",
        "model": False,
    },
}

#: "claude-sonnet-5" as people say it, from the same catalogue AI settings offers.
MODEL_LABELS = {
    value.split(":", 1)[1]: label
    for _, group in MODEL_CHOICES
    for value, label in group
    if ":" in value
}


def agent_model(name, phase, configured):
    """The model an agent used, or would use, and which of the two this is.

    Recorded on the phase once it has run, because the setting can change
    afterwards; before that, the application's Code Factory model, since every
    model-backed agent asks through the `plan_drafting` configuration.
    """
    if not AGENT_EXPLAINED[name]["model"]:
        return {"label": "No model", "source": "deterministic", "id": ""}
    if phase is not None and phase.model:
        return {
            "label": MODEL_LABELS.get(phase.model, phase.model),
            "source": "used",
            "id": f"{phase.provider}:{phase.model}" if phase.provider else phase.model,
        }
    if configured is not None:
        return {
            "label": MODEL_LABELS.get(configured.model, configured.model),
            "source": "configured",
            "id": f"{configured.provider}:{configured.model}",
        }
    return {"label": "No model configured", "source": "missing", "id": ""}


#: What an agent's failure means, for someone who is not reading the code.
#: Keyed on the start of the recorded error, which `code_factory` writes.
FAILURE_EXPLAINED = (
    (
        "did not return usable JSON",
        "The agent must answer in a fixed, machine-readable format (JSON) so its "
        "answer can be checked before anything is used. This reply could not be read "
        "in that format, so it was set aside and nothing was written. It is usually a "
        "one-off slip by the model; rerunning normally works.",
    ),
    (
        "returned no usable file changes",
        "The agent answered, but gave back no file it had actually changed, so "
        "nothing was written. When it says why above, that reason is the model's "
        "own; the usual one is that the change depends on a file it was not shown, "
        "which a plan naming that file fixes.",
    ),
    (
        "did not return a JSON object",
        "The agent answered in JSON, but not in the shape it was asked for, so the "
        "answer was set aside and nothing was written. Rerunning normally works.",
    ),
)


def failure_explained(error):
    for fragment, explanation in FAILURE_EXPLAINED:
        if fragment in (error or ""):
            return explanation
    return ""


def analysis_view(run, phases_by_name, items):
    """The Analysis stage as results first and log second.

    It used to be the run log alone - about twenty timestamped lines where
    "Code Factory switched on" and "Gap analysis found 7 item(s)" looked the
    same. Everything here is read from what the phases already recorded, so the
    cards cannot say more than the receipt does.
    """
    from .code_factory import AGENTS, BUILD_A, BUILD_B, language_gap
    from .code_factory_evidence import ticket_label as code_factory_ticket_label
    from .code_graph_analysis import describe_languages
    from .models import ITEM_CATEGORIES
    from .templatetags.workspace import evidence_origins

    triage_phase = phases_by_name.get("triage")
    triage = (triage_phase.output or {}) if triage_phase and triage_phase.status == "ok" else {}
    analysis_phase = phases_by_name.get("analysis")
    snapshot = run.code_snapshot
    languages = getattr(snapshot, "languages", None) or []
    counts = {}
    for item in items:
        counts[item.category] = counts.get(item.category, 0) + 1
    steps = []
    for name in BUILD_A:
        phase = phases_by_name.get(name)
        steps.append(
            {
                "label": AGENTS.get(name, name),
                "status": phase.status if phase else "pending",
                "model": MODEL_LABELS.get(phase.model, phase.model) if phase else "",
                "seconds": (
                    round(phase.duration_ms / 1000, 1) if phase and phase.duration_ms else None
                ),
                "tokens": (
                    f"{phase.prompt_tokens:,} in / {phase.completion_tokens:,} out"
                    if phase and phase.prompt_tokens
                    else ""
                ),
                "error": (phase.error or "")[:200] if phase else "",
            }
        )
    # Analysis is everything before implementation was asked for. Later
    # problems - a review that failed, a CI result - belong to later stages,
    # and listing them here made the analysis read as if it had gone wrong.
    events = list(run.events.all())
    later = next(
        (
            index
            for index, event in enumerate(events)
            if event.phase in BUILD_B or event.message.startswith("Implementation requested")
        ),
        len(events),
    )
    events = events[:later]
    return {
        "triage": triage,
        "evidence": {
            "graph_version": run.graph_version,
            "verified": analysis_phase.citations_verified if analysis_phase else 0,
            "rejected": analysis_phase.citations_rejected if analysis_phase else 0,
            "snapshot": snapshot,
            "languages": describe_languages(languages) if languages else "",
            # How many of the gaps' quotations each source supplied, so the
            # card shows one row per source - not a total beside a breakdown
            # of the same total, which read as the gap count said twice.
            "quotes": {
                row["key"]: row["count"]
                for row in evidence_origins([c for item in items for c in item.citations])
            },
            "ticket": code_factory_ticket_label(run),
        },
        "language_gap": language_gap(snapshot) if snapshot else "",
        "gaps": [
            {"key": key, "label": label, "count": counts[key]}
            for key, label in ITEM_CATEGORIES
            if counts.get(key)
        ],
        "gap_total": len(items),
        "steps": steps,
        "problems": [event for event in events if event.level == "problem"],
    }


def tests_unrun(phase):
    """The sentence for a change whose new tests nothing will run, or ""."""
    from .repo_testing import ci_summary

    if phase is None or phase.status != "ok":
        return ""
    setup = (phase.output or {}).get("setup") or {}
    if setup.get("known") and not setup.get("ci"):
        return ci_summary(setup)
    return ""


def code_factory_model(app):
    return AIConfiguration.objects.filter(
        application=app, purpose="plan_drafting", enabled=True
    ).first()


def agent_report(name, label, waiting, phase, run, configured=None):
    """One agent's row: what it is for, or what it actually did.

    A finished agent should say what happened in *this* run rather than repeat
    its job description - "Passed" is true of every successful check and tells
    a reader nothing. Each one reports from its own recorded output, which is
    the same output the phase receipt is built from.
    """
    # A folder run delivers by writing into the folder; the row says so rather
    # than describing a pull request it will never open.
    local = bool(run.delivered_to) or bool(
        run.proposed_repository and "/" not in run.proposed_repository
    )
    if name == "delivery" and local:
        label, waiting = "Write to folder", "Writes the files into the folder, when you say yes"
        if run.delivered_to:
            written = run.changes.count()
            return {
                "name": name,
                "label": label,
                "detail": (
                    f"Wrote {written} file(s) into {run.delivered_to}. Nothing was committed."
                ),
                "status": "ok",
                "model": agent_model(name, None, configured),
            }
    if phase is None:
        # A run that has already been through this stage and has no row for an
        # agent never had that agent: it predates it. Saying "waiting" about
        # something that was never going to happen is worse than saying so.
        # The pull request is the one agent a prepared run has not reached yet
        # by design: it waits for a Yes on the summary, so it is waiting, not
        # missing.
        awaiting_yes = name == "delivery" and run.status == "prepared"
        past = run.status in {"prepared", "delivered", "complete"} and not awaiting_yes
        if awaiting_yes:
            waiting = "Waiting for your Yes on the summary below. Nothing is written until then."
        return {
            "name": name,
            "label": label,
            "detail": "Did not run: this run predates this agent." if past else waiting,
            "status": "absent" if past else "pending",
            "model": agent_model(name, None, configured),
        }
    output = phase.output or {}
    detail = waiting
    explanation = ""
    if phase.status == "failed":
        detail = phase.error[:200] or "Failed, with no reason recorded."
        explanation = failure_explained(phase.error)
    elif phase.status == "skipped":
        detail = output.get("reason", "Nothing for it to do.")
    elif phase.status == "running":
        detail = "Working."
    elif phase.status == "ok":
        if name == "work_order":
            order, leftover = output.get("order", {}), output.get("leftover", [])
            detail = f"Set an intent for {len(order)} file(s)"
            detail += (
                f"; {len(leftover)} approved item(s) no file could satisfy." if leftover else "."
            )
        elif name == "implementation":
            files = output.get("files", [])
            # Runs recorded before "new" meant "shown no contents" counted every
            # snapshot read as new; the snapshot itself says which existed.
            held = (
                set(run.code_snapshot.files.values_list("path", flat=True))
                if run.code_snapshot_id
                else set()
            )
            created = [item for item in files if item.get("new") and item.get("path") not in held]
            named = ", ".join(item.get("path", "") for item in files[:3])
            detail = f"Wrote {len(files)} file(s)"
            detail += f", {len(created)} of them new" if created else ""
            detail += f": {named}" + ("…" if len(files) > 3 else "") + "."
        elif name == "tests":
            from django.conf import settings

            from .repo_testing import ci_summary

            files = output.get("files", [])
            detail = (
                f"Wrote {len(files)} test file(s): {', '.join(files[:3])}."
                if files
                else "Nothing to add: the implementation already wrote the tests."
            )
            setup = output.get("setup") or {}
            chosen = setup.get("python") or setup.get("javascript")
            if chosen:
                detail += f" Framework: {chosen}."
            if local and settings.CODE_FACTORY_LOCAL_TESTS:
                detail += " A folder has no CI: run them on the Tests stage below."
            elif setup.get("known") and not setup.get("ci"):
                detail += f" {ci_summary(setup)}"
        elif name == "review":
            kept, rejected = output.get("kept", []), output.get("rejected", [])
            detail = f"Passed {len(kept)} file(s)"
            if rejected:
                first = rejected[0]
                detail += (
                    f"; rejected {len(rejected)}, including {first.get('path', '')}"
                    f" — {first.get('reason', 'no reason given')}"
                )
            orphaned = output.get("orphaned", [])
            if orphaned:
                detail += (
                    f"; dropped {len(orphaned)} test file(s) written for rejected code: "
                    + ", ".join(item.get("path", "") for item in orphaned[:3])
                )
            detail += "."
        elif name == "verification":
            checked, created = output.get("checked", []), output.get("created", [])
            detail = f"Re-read {len(checked)} file(s); none had moved"
            detail += f", and {len(created)} new path(s) were still absent." if created else "."
        elif name == "delivery":
            detail = (
                f"Committed to {output.get('branch', 'a branch')} and opened a draft pull request."
            )
    if phase.prompt_tokens:
        detail += f" ({phase.prompt_tokens:,} in / {phase.completion_tokens:,} out tokens)"
    return {
        "name": name,
        "label": label,
        "detail": detail,
        "explanation": explanation,
        "status": phase.status,
        "model": agent_model(name, phase, configured),
    }


def agent_calls_by_phase(run):
    """{phase name: tool calls} its agent made reading the run's snapshot."""
    from django.db.models import Count

    from .models import AgentStep

    return dict(
        AgentStep.objects.filter(run_id=run.pk).values_list("phase").annotate(n=Count("id"))
    )


@login_required
@require_http_methods(["GET", "POST"])
def run_agent(request, pk, run_id, name):
    """One implementation agent of one run: what it is for and what it did.

    A page rather than a panel, because `modal.js` opens it by fetching this URL
    and lifting its `<main>`; with JavaScript off the link simply navigates
    here. Read-only. Everything shown is what the phase recorded - its output
    is model text, so the template escapes it like any other.
    """
    from .code_factory_build import request_preparation
    from .models import FactoryRun

    app, grant = access(request.user, pk, "code_factory")
    run = get_object_or_404(
        visible_runs(FactoryRun.objects.select_related("plan"), app, request.user),
        pk=run_id,
        application=app,
    )
    labels = {key: label for key, label, _ in AGENT_ROW}
    if name not in labels:
        raise Http404
    phase = run.phases.filter(name=name).first()
    output = (phase.output or {}) if phase else {}
    # Rerunning an agent is rerunning the implementation: the agents feed one
    # another, so one of them alone would be working from a stale input. The
    # pull request is not offered here - it writes to somebody's repository,
    # and that decision belongs on the summary where the Yes is asked for.
    can_rerun = bool(
        phase
        and phase.status == "failed"
        and run.status == "failed"
        and name != "delivery"
        and grant.can_approve
        and run.plan
        and run.plan.status == "approved"
        and not run.pull_request_url
    )
    if request.method == "POST":
        try:
            if not can_rerun:
                raise ValidationError("This agent cannot be rerun from here.")
            request_preparation(request.user, pk, run.pk)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(
                request, "The implementation agents are running again. Watch them below."
            )
        return redirect(f"{reverse('run-detail', args=[pk, run.pk])}#stage-4")
    from .agent_catalog import step_rows
    from .models import AgentStep

    steps, repeated = step_rows(
        AgentStep.objects.filter(run_id=run.pk, phase=name).order_by("sequence")
    )
    return render(
        request,
        "run_agent.html",
        {
            "application": app,
            "run": run,
            "name": name,
            "steps": steps,
            "steps_repeated": repeated,
            "agent_calls": agent_calls_by_phase(run).get(name, 0),
            "label": labels[name],
            "explained": AGENT_EXPLAINED[name],
            "phase": phase,
            "model": agent_model(name, phase, code_factory_model(app)),
            "output": output,
            "order": sorted((output.get("order") or {}).items()),
            "events": run.events.filter(phase=name).order_by("sequence"),
            "can_rerun": can_rerun,
            "explanation": failure_explained(phase.error) if phase else "",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def run_detail(request, pk, run_id):
    """One run, step by step, while it happens and afterwards.

    The events are the narration and the phases are the receipt; both are shown
    because they answer different questions. Read-only on purpose: approving the
    plan and confirming the repository are decisions with their own gates, and
    this page links to them rather than growing a second copy of either.
    """
    from django.conf import settings

    from . import code_factory, code_factory_build, code_factory_evidence
    from .code_factory import confirm_repository
    from .code_factory_agents import local_repository
    from .code_factory_build import (
        REFRESH_TARGETS,
        decline_refresh,
        discard,
        publish,
        refresh_after,
        request_preparation,
        write_credential,
    )
    from .code_factory_local import (
        apply_local,
        run_local_tests,
        set_up_environment,
        test_environment,
    )
    from .code_factory_picture import before_after
    from .models import FactoryRun
    from .readiness import setup

    app, grant = access(request.user, pk, "code_factory")
    # A run about a ticket this person may not open reads as not found.
    run = get_object_or_404(
        visible_runs(FactoryRun.objects.select_related("plan", "code_snapshot"), app, request.user),
        pk=run_id,
        application=app,
    )
    if request.method == "POST":
        access(request.user, pk, "code_factory", write=True)
        action = request.POST.get("action")
        try:
            if action == "review" and run.plan:
                review_plan(
                    request.user,
                    pk,
                    run.plan.pk,
                    request.POST.get("decision"),
                    request.POST.get("note", ""),
                    chosen=request.POST.getlist("item"),
                    declared=bool(request.POST.get("items_declared")),
                )
                messages.success(request, "Decision recorded.")
            elif action == "confirm-repository":
                if not grant.can_approve:
                    raise PermissionDenied
                confirm_repository(
                    run, request.POST.get("repository"), request.POST.get("base_branch")
                )
                messages.success(request, "Repository confirmed.")
            elif action == "retry-analysis":
                code_factory.retry_analysis(request.user, pk, run.pk)
                messages.success(request, "Analysis queued again. Its stages appear below.")
            elif action == "prepare":
                # Queued for the worker rather than run here: it is several
                # model calls and a series of reads, and holding the request
                # open for it would mean a blank page with nothing to report.
                request_preparation(request.user, pk, run.pk)
                messages.success(
                    request, "The implementation agents are running. Watch them below."
                )
            elif action == "publish":
                url = publish(request.user, pk, run.pk)
                messages.success(request, f"Draft pull request opened: {url}")
            elif action == "apply-local":
                folder = apply_local(request.user, pk, run.pk)
                messages.success(request, f"The change was written to {folder}.")
            elif action == "set-up-tests":
                # One press: make the .venv, then run the tests with it.
                ready, summary = set_up_environment(request.user, pk, run.pk)
                if not ready:
                    messages.error(request, f"The .venv was not set up: {summary}")
                else:
                    conclusion, summary = run_local_tests(request.user, pk, run.pk)
                    if conclusion == "success":
                        messages.success(request, f".venv set up, and the tests passed: {summary}")
                    else:
                        messages.error(
                            request, f".venv set up, but the tests did not pass: {summary}"
                        )
            elif action == "run-tests":
                conclusion, summary = run_local_tests(request.user, pk, run.pk)
                if conclusion == "success":
                    messages.success(request, f"Tests passed: {summary}")
                else:
                    messages.error(request, f"Tests did not pass: {summary}")
            elif action == "discard":
                discard(request.user, pk, run.pk)
                messages.success(request, "The prepared change was discarded. Nothing was written.")
            elif action == "refresh":
                for line in refresh_after(request.user, pk, run.pk, request.POST.getlist("target")):
                    messages.success(request, line)
            elif action == "refresh-decline":
                decline_refresh(request.user, pk, run.pk)
                messages.success(
                    request,
                    "Recorded. This application's documents and graphs are left as "
                    "they are, and this run stops asking.",
                )
            else:
                raise ValidationError("Unknown action.")
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        return redirect("run-detail", pk=pk, run_id=run.pk)

    checks = [
        step for step in setup(app).steps if step.gate == "analysis" or step.key == "github_write"
    ]
    phases_by_name = {phase.name: phase for phase in run.phases.all()}
    items = list(run.plan.items.order_by("sequence")) if run.plan else []
    analysis = analysis_view(run, phases_by_name, items)
    if run.code_snapshot:
        # A pre-check the run itself can answer: whether the code it pinned is
        # code it can see the structure of.
        checks.append(
            SimpleNamespace(
                ok=not analysis["language_gap"],
                label="Every code language parsed"
                if not analysis["language_gap"]
                else "Some code is in a language that is not parsed",
            )
        )
    configured = code_factory_model(app)
    agents = [
        agent_report(name, label, waiting, phases_by_name.get(name), run, configured)
        for name, label, waiting in AGENT_ROW
    ]
    # Which of them read the run's code with tools, and how much: the Agent tag.
    calls = agent_calls_by_phase(run)
    for agent in agents:
        agent["agent_calls"] = calls.get(agent["name"], 0)
    # How long since the run last said anything. A working run that has gone
    # quiet is worth showing before the reclaimer decides it is dead: a spinner
    # that means nothing is worse than a number that means something.
    quiet_for = None
    if run.status in code_factory_build.WORKING:
        quiet_for = int(
            (timezone.now() - code_factory_build.last_sign_of_life(run)).total_seconds() // 60
        )
    plan = run.plan
    reviewable = bool(
        plan
        and plan.status == "pending"
        and grant.can_approve
        and (plan.author_id != request.user.pk or self_approval_allowed())
    )
    can_retry_analysis = bool(
        run.status == "failed" and run.plan is None and grant.role in {"owner", "contributor"}
    )
    changes = list(run.changes.all()) if run.status in {"prepared", "delivered"} else []
    # A written folder run's .venv, or the commands that make one: its tests
    # must pass before Refresh is asked.
    environment = test_environment(run)
    return render(
        request,
        "run_detail.html",
        {
            "application": app,
            "grant": grant,
            "run": run,
            "events": run.events.all(),
            "phases": run.phases.all(),
            "items": plan.items.order_by("sequence") if plan else (),
            "active": run.in_flight,
            # Each stage section's state, keyed by its number as a string so the
            # template can say `stage_state.3`. Read from `run.stages`, the same
            # list the header strip and every run list render.
            "stage_state": {str(stage["number"]): stage["state"] for stage in run.stages},
            # A run that stopped before producing a plan failed in analysis, and
            # can be queued again on the same record.
            "can_retry_analysis": can_retry_analysis,
            "next": dict(
                zip(
                    ("tone", "title", "detail", "anchor", "button"),
                    next_action(
                        run, grant, request.user, reviewable, can_retry_analysis, environment
                    ),
                    strict=True,
                )
            ),
            "failed_agent": next((agent for agent in agents if agent["status"] == "failed"), None),
            # Section one: the gate, as green ticks rather than a page.
            "checks": checks,
            "checks_passed": sum(1 for step in checks if step.ok),
            "accepted_count": plan.items.exclude(status="rejected").count() if plan else 0,
            "agents": agents,
            "quiet_for": quiet_for,
            "stall_after": int(code_factory_build.STALL_AFTER.total_seconds() // 60),
            "reviewable": reviewable,
            "changes": changes,
            "ticket_label": code_factory_evidence.ticket_label(run),
            # Which shown paths the pinned snapshot holds: a gap's target found
            # there, or a change whose original was read from it, is tagged as
            # coming from the code graph.
            "snapshot_paths": snapshot_paths(run, [change.path for change in changes]),
            "target_tags": target_tags(
                run,
                [target for item in (plan.items.all() if plan else ()) for target in item.targets],
            ),
            # Said on the summary, before anyone opens a pull request: tests that
            # nothing runs are not evidence, and a green PR would not say so.
            "tests_unrun": tests_unrun(phases_by_name.get("tests")),
            "analysis": analysis,
            "can_deliver": bool(
                plan and plan.status == "approved" and grant.can_approve and not run.delivered
            ),
            # A repository read from a folder on this server delivers into that
            # folder rather than to a pull request, when the operator allows it.
            "local_repository": local_repository(run),
            "local_write": settings.CODE_FACTORY_LOCAL_WRITE,
            "local_tests": settings.CODE_FACTORY_LOCAL_TESTS,
            "test_environment": environment,
            "write_credential": bool(write_credential(app)),
            # Offered once the change exists and its tests have stopped moving.
            # The stage itself decides when to show; this is only the vocabulary
            # it renders, so the list and the wording live in one place.
            "refresh_targets": REFRESH_TARGETS,
            # Only once somebody asked for the refresh: before that there is no
            # "after" to show, and the stage is asking a question instead.
            "before_after": before_after(run) if run.refresh_choice == "queued" else None,
            "refresh_stage": next((stage for stage in run.stages if stage["number"] == 7), None),
        },
    )


@login_required
@require_http_methods(["GET"])
def run_before_after(request, pk, run_id):
    """The before-and-after drawings at full size, on a page of their own.

    Opened as a popup from the run's Refresh stage by `modal.js`; with script
    off the small drawing is a plain link here. Nothing is computed that the
    run page does not already show.
    """
    from .code_factory_picture import before_after
    from .models import FactoryRun

    app, _ = access(request.user, pk, "code_factory")
    run = get_object_or_404(
        visible_runs(FactoryRun.objects.all(), app, request.user), pk=run_id, application=app
    )
    shown = before_after(run) if run.refresh_choice == "queued" else None
    if not shown or not shown.get("picture"):
        raise Http404
    return render(
        request,
        "run_before_after.html",
        {"application": app, "run": run, "picture": shown["picture"]},
    )


def next_action(run, grant, user, reviewable, can_retry_analysis, environment=None):
    """The one thing this reader should do next on a run, or why there is none.

    Every stage already carries its own controls; a reader still had to scan
    seven of them to find the one that wanted them. This names it at the top,
    using the same conditions the stages use, so the two cannot disagree - and
    it only offers an action to someone the stage would let take it.
    Returns (tone, title, detail, anchor, button) - anchor and button empty
    when there is nothing to do but wait.
    """
    plan = run.plan
    if run.in_flight:
        return ("working", "Nothing to do yet", "The run is working. This page follows it.", "", "")
    if run.status == "failed":
        if can_retry_analysis:
            return (
                "problem",
                "Analysis failed",
                run.error or "It stopped before a plan.",
                "#stage-2",
                "Retry the analysis",
            )
        if plan and plan.status == "approved" and grant.can_approve and not run.pull_request_url:
            return (
                "problem",
                "The implementation agents failed",
                run.error or "An agent stopped without an answer.",
                "#stage-4",
                "Run the agents again",
            )
        return ("problem", "This run failed", run.error or "See the stages below.", "", "")
    if plan and plan.status == "rejected":
        return (
            "done",
            "The plan was rejected",
            "Nothing was written, and nothing more is asked of this run.",
            "",
            "",
        )
    if run.status == "awaiting_review" and plan and plan.status == "pending":
        if reviewable:
            return (
                "attention",
                "Review the plan",
                f"{plan.items.count()} item(s), each with its evidence. Untick what you do "
                "not want, then approve or reject.",
                "#stage-3",
                "Review the plan",
            )
        if grant.can_approve and plan.author_id == user.pk:
            return (
                "waiting",
                "Waiting for a second approver",
                "You wrote this plan, so somebody else approves it.",
                "",
                "",
            )
        return (
            "waiting",
            "Waiting for review",
            "Somebody with approval rights on this application decides.",
            "",
            "",
        )
    if run.status == "awaiting_review" and plan and plan.status == "approved":
        if not grant.can_approve:
            return (
                "waiting",
                "Approved - waiting for an approver to carry on",
                "Only somebody with approval rights starts the implementation.",
                "",
                "",
            )
        if not run.repository_confirmed:
            return (
                "attention",
                "Confirm the repository",
                f"{run.proposed_repository or 'The repository'} was guessed from the ticket. "
                "Confirm where a pull request would go before anything is written.",
                "#stage-4",
                "Confirm it",
            )
        return (
            "attention",
            "Run the implementation agents",
            "They write the change here, not to the repository. Several model calls.",
            "#stage-4",
            "Run the agents",
        )
    if run.status == "prepared" and run.code_snapshot_id and (
        run.code_snapshot.repository.provider == "local"
    ):
        if grant.can_approve:
            return (
                "attention",
                "Decide on writing the change",
                "Read what was written, then write it into the folder - or discard it, "
                "and nothing is written anywhere.",
                "#stage-5",
                "Read the summary",
            )
        return ("waiting", "Waiting for an approver to write the change", "", "", "")
    if run.status == "delivered" and run.delivered_to and environment is not None:
        # Refresh waits for the tests; say which of the three steps is next.
        button = grant.can_approve
        if not environment["ready"]:
            return (
                "attention",
                "Set up the folder's test environment",
                f"{environment['folder']} has no .venv. Set one up from the Tests stage - "
                "it installs the folder's dependencies, then runs the tests.",
                "#stage-6",
                "Set it up" if button else "",
            )
        if run.checks_state == "failed":
            summary = next((check.get("summary") for check in run.checks), "") or ""
            return (
                "problem",
                "The tests did not pass",
                (summary + ". " if summary else "")
                + "Fix the folder and run them again; Refresh waits until they pass.",
                "#stage-6",
                "Run the tests again" if button else "",
            )
        if run.checks_state != "ok":
            return (
                "attention" if button else "waiting",
                "Run the tests",
                "The change is written. Its tests must pass before knowledge is "
                "refreshed with it.",
                "#stage-6",
                "Run the tests" if button else "",
            )
    if run.status == "delivered" and run.delivered_to:
        return (
            "done",
            "Written to the folder",
            "Bring knowledge and code up to date with the change.",
            "#stage-7",
            "Refresh",
        )
    if run.status == "prepared":
        if grant.can_approve:
            return (
                "attention",
                "Decide on the pull request",
                "Read what was written, then open a draft pull request - or discard it, "
                "and nothing is written anywhere.",
                "#stage-5",
                "Read the summary",
            )
        return ("waiting", "Waiting for an approver to open the pull request", "", "", "")
    if run.status == "delivered":
        return (
            "done",
            "Pull request opened",
            "The repository's own checks run on it; their results appear below.",
            "#stage-6",
            "See the checks",
        )
    if run.status == "complete":
        return ("done", "Done", "Nothing more is asked of this run.", "", "")
    return ("waiting", run.get_status_display(), "", "", "")


def self_approval_allowed():
    """Whether one person may approve a plan they wrote.

    On unless a deployment writes `allow_self_approval = false`. Most instances
    are run by one person, and whoever starts a run authors its plan, so the
    off default deadlocked every new instance at the review gate. Two-person
    review is that one line, in every mode, production included.

    What did not change is that it is never silent. `ChangePlan` records the
    approver, so a plan approved by its author says so in the audit record; and
    `review_plan` still refuses
    outright when the setting is off.
    """
    from django.conf import settings

    return bool(getattr(settings, "ALLOW_SELF_APPROVAL", True))


def code_source_holds(app, source):
    """A code citation still stands: the file is in this application's snapshot,
    unchanged. Snapshots are immutable, so this fails only if one was removed."""
    from .models import CodeFile

    valid = CodeFile.objects.filter(
        pk=source["id"].removeprefix("code:"),
        digest=source["digest"],
        snapshot__repository__application=app,
    ).exists()
    link = source.get("knowledge_link")
    if valid and link:
        from .code_knowledge import links
        from .models import CodeSnapshot, GraphRevision

        revision = GraphRevision.objects.filter(application=app, number=link["revision"]).first()
        snapshot = CodeSnapshot.objects.filter(
            pk=link["snapshot"], repository__application=app
        ).select_related("repository").first()
        if not revision or not snapshot:
            return False
        from .permissions import EVERYONE

        # Whether the stored link still holds - a check, shown nothing new.
        current, _ = links(
            revision, snapshot, node_id=link["node_id"], file_id=link["file_id"], viewer=EVERYONE
        )
        valid = any(item == link for item in current)
    return valid


@transaction.atomic
def review_plan(user, app_id, plan_id, decision, note, chosen=None, declared=False):
    """Approve or reject a plan, and say which of its items are in.

    Choosing items is part of reviewing rather than a step beside it: the
    reviewer is deciding what will be built, and deciding it once - at the same
    moment, in the same submission - is what keeps "what was approved" and "what
    was delivered" the same set. Nothing can change it afterwards, because a
    plan is only reviewable while it is pending.

    `declared` distinguishes "none of them" from "this caller said nothing about
    items", for the reason the features form has the same marker: an unticked
    checkbox is simply absent from a POST, and without the marker a reviewer who
    ticked nothing and a caller that has never heard of items look identical.
    Without it every item stands, which is what happened before this existed.
    """
    app, grant = access(user, app_id, "code_factory")
    plan = get_object_or_404(
        visible_plans(ChangePlan.objects.select_for_update(), app, user),
        pk=plan_id,
        application=app,
    )
    if not grant.can_approve or (plan.author_id == user.pk and not self_approval_allowed()):
        raise PermissionDenied("A different user with approval permission must review this plan.")
    if decision not in {"approved", "rejected"} or plan.status != "pending":
        raise ValidationError("This plan has already been reviewed or the decision is invalid.")
    if not note.strip() or len(note) > 2000:
        raise ValidationError("Enter a review note of up to 2,000 characters.")
    selected = set(chosen or ())
    if decision == "approved" and declared and not selected:
        # Approving nothing is not an approval. Saying so beats writing a plan
        # whose every item is rejected and then failing at implementation with
        # "none of the files the design named could be read".
        raise ValidationError("Choose at least one item to implement, or reject the plan instead.")
    current = {
        str(e.pk): e.digest for e in KnowledgeEntry.objects.filter(application=app, active=True)
    }
    if decision == "approved":
        # A source entry with no digest cannot be re-checked, so it cannot be
        # approved: refused in the same words rather than raising KeyError,
        # which is what a plan written before the digest was recorded did.
        if any("digest" not in source for source in plan.sources):
            raise ValidationError(
                "This plan did not record the digest of its evidence, so it "
                "cannot be verified. Submit a fresh plan."
            )
        if any(
            not code_source_holds(app, s) if s["id"].startswith("code:")
            else current.get(s["id"]) != s["digest"]
            for s in plan.sources
        ):
            raise ValidationError("A pinned source was archived or changed. Submit a fresh plan.")
    accepted = plan.items.count()
    if declared:
        # Recorded per item rather than as a list on the plan, because every
        # consumer already asks the item: target_paths, the implementation
        # prompt and the pull request body all exclude a rejected one.
        plan.items.filter(pk__in=selected).update(status="accepted")
        plan.items.exclude(pk__in=selected).update(status="rejected")
        accepted = len(selected)
    plan.status = decision
    plan.reviewed_by = user
    plan.reviewed_at = timezone.now()
    plan.review_note = note
    plan.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
    audit(
        user,
        f"plan.{decision}",
        plan.pk,
        app.product.portfolio.organization,
        details={
            "digest": plan.digest,
            "items_accepted": accepted,
            "items_total": plan.items.count(),
            # Whoever reads this later must be able to tell a reviewed change
            # from one its own author waved through.
            "self_approved": plan.author_id == user.pk,
        },
    )
    return plan


@login_required
@require_http_methods(["GET", "POST"])
def plan_detail(request, pk, plan_id):
    from .code_factory import confirm_repository
    from .code_factory_build import prepare, publish, write_credential
    from .code_factory_evidence import ticket_label
    from .rules import for_run

    app, grant = access(request.user, pk, "code_factory")
    plan = get_object_or_404(
        visible_plans(ChangePlan.objects.all(), app, request.user), application=app, pk=plan_id
    )
    run = plan.runs.first()
    if request.method == "POST" and request.POST.get("action") == "confirm-repository":
        # The repository was guessed - from ticket text, or from this
        # application's registry when the ticket named nothing. Confirming it
        # is a person saying "yes, that one"; whoever can file a ticket does
        # not get to decide where this platform writes.
        access(request.user, pk, "code_factory", write=True)
        if run is None or not grant.can_approve:
            raise PermissionDenied
        try:
            confirmed = confirm_repository(
                run, request.POST.get("repository"), request.POST.get("base_branch")
            )
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
            return redirect("plan-detail", pk=pk, plan_id=plan_id)
        audit(
            request.user,
            "factory.repository_confirmed",
            run.pk,
            app.product.portfolio.organization,
            details={"repository": confirmed, "base_branch": run.base_branch},
        )
        messages.success(request, "Repository confirmed. Delivery can now be requested.")
        return redirect("plan-detail", pk=pk, plan_id=plan_id)
    if request.method == "POST" and request.POST.get("action") == "deliver":
        try:
            # Kept working for anything pointing here, but it now stops at the
            # summary: the pull request is its own decision on the run page.
            prepare(request.user, pk, run.pk if run else None)
            url = publish(request.user, pk, run.pk if run else None)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, f"Draft pull request opened: {url}")
        return redirect("plan-detail", pk=pk, plan_id=plan_id)
    if request.method == "POST":
        try:
            review_plan(
                request.user,
                pk,
                plan_id,
                request.POST.get("decision"),
                request.POST.get("note", ""),
                chosen=request.POST.getlist("item"),
                declared=bool(request.POST.get("items_declared")),
            )
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        return redirect("plan-detail", pk=pk, plan_id=plan_id)
    if request.GET.get("download") == "1":
        if plan.status != "approved":
            raise Http404
        payload = {
            "id": str(plan.pk),
            "application": str(app.pk),
            "title": plan.title,
            "proposal": plan.proposal,
            "validation": plan.validation,
            "sources": plan.sources,
            "digest": plan.digest,
            "review_note": plan.review_note,
        }
        response = HttpResponse(json.dumps(payload, indent=2), content_type="application/json")
        response["Content-Disposition"] = f'attachment; filename="plan-{plan.pk}.json"'
        return response
    return render(
        request,
        "plan_detail.html",
        {
            "application": app,
            "plan": plan,
            "can_review": grant.can_approve
            and (plan.author_id != request.user.pk or self_approval_allowed())
            and plan.status == "pending",
            # Why not, in the words of the rule that says not. A review form
            # that is simply absent reads as a missing feature.
            "no_review_because": (
                ""
                if grant.can_approve
                and (plan.author_id != request.user.pk or self_approval_allowed())
                and plan.status == "pending"
                else f"This plan was already {plan.get_status_display().lower()}."
                if plan.status != "pending"
                else "You wrote this plan, so somebody else has to review it. "
                "Approving your own work would make the gate a formality."
                if plan.author_id == request.user.pk
                else "You do not hold approval rights on this application."
            ),
            "run": run,
            # What an owner said the work must keep, that applies to this ticket
            # (`rules.for_run`): a check for the reviewer, never a gate.
            "rules": for_run(run, plan) if run else [],
            "ticket_label": ticket_label(run),
            "target_tags": target_tags(
                run, [target for item in plan.items.all() for target in item.targets]
            ),
            "can_deliver": bool(
                run and grant.can_approve and plan.status == "approved" and not run.pull_request_url
            ),
            "write_credential": bool(write_credential(app)),
        },
    )
