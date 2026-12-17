"""ServiceOps' incident list: every incident the reader may open, a page at a time.

The list used to load the newest hundred whole and filter, count and sort those:
an old incident nobody had triaged was on no page, and "Needs triage" counted
the newest hundred's. Now every incident counts. Only the head of each record is
read (`HEAD`: the connector's header lines, which hold everything a row shows),
so thousands cost what a hundred whole ones did, and a page draws `PAGE`.

**What the list was asked for goes with the reader** (`STATE`): an incident's
link carries the filters, the search, the order and the page, its "Back to the
list" returns to exactly that with the row in focus, and the last order chosen
is kept for the session. Known keys only, encoded again here - never a URL a
request supplied.

**Rows may be one line each** (`?rows=compact`, kept for the session): for a
queue of long titles. The title is cut by the stylesheet alone, so the link
still says all of it to a screen reader and on hover, and Preview shows it whole.
"""

from os.path import commonprefix
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models.functions import Substr

from . import agent_catalog, sorting
from .models import Connector, TriageHypothesis
from .source_library import TAG_FIELDS, personal

#: Characters of each record read for its row: title, blank line, header lines.
HEAD = 6000
#: Incidents read for the list, newest first; past it the page says so.
LIMIT = 10_000
PAGE = 50
#: What a list link carries, in the order it is written.
STATE = ("show", "priority", "q", "sort", "dir", "page")
#: The session's last chosen order, per application.
ORDER = "incident_order"
#: The session's last chosen row height, in every application.
ROWS = "incident_rows"
SHOWS = {"all", "untriaged", "unassessed"}


def state(params):
    """The list's own parameters from a request, encoded; "" when it has none."""
    kept = [(key, params[key][:200]) for key in STATE if params.get(key)]
    return urlencode(kept)


def order(request, app, columns):
    """(column, direction): the heading clicked, else this session's last one.

    `?sort=newest` is the way back to the order the list opens in.
    """
    kept = request.session.get(ORDER, {})
    asked = request.GET.get("sort", "")
    if asked:
        sort, direction = sorting.choose(request, columns)
        now = [sort, direction] if sort else None
        if kept.get(str(app.pk)) != now:
            kept = {key: value for key, value in kept.items() if key != str(app.pk)}
            if now:
                kept[str(app.pk)] = now
            request.session[ORDER] = kept
        return sort, direction
    sort, direction = kept.get(str(app.pk)) or (None, "")
    if sort not in columns or direction not in sorting.DIRECTIONS:
        return None, ""
    return sort, direction


def compact(request):
    """Whether rows are one line: what was just asked for, else this session's last."""
    asked = request.GET.get("rows", "")
    if asked in {"compact", "full"} and asked != request.session.get(ROWS, "full"):
        request.session[ROWS] = asked
    return request.session.get(ROWS) == "compact"


def rows(app, user):
    """(one row an incident this person may open, whether any were left out)."""
    from .serviceops import incident_queryset, is_finished, latest_runs, priority_tone, read_fields

    latest = latest_runs(app)
    waiting = set(
        TriageHypothesis.objects.filter(
            run__application=app, run__status="completed", verdicts__isnull=True
        ).values_list("run_id", flat=True)
    )
    entries = list(
        incident_queryset(app)
        .visible_to(user)
        .order_by("-created_at", "-pk")
        .annotate(head=Substr("content", 1, HEAD))
        .only("pk", "title", "source", "created_at", *TAG_FIELDS)[: LIMIT + 1]
    )
    found = []
    for entry in entries[:LIMIT]:
        fields, _ = read_fields(entry.head)
        run = latest.get(entry.pk)
        found.append(
            {
                "entry": entry,
                "number": fields.get("Number", ""),
                "priority": fields.get("Priority", ""),
                "priority_tone": priority_tone(fields.get("Priority")),
                "state": fields.get("State") or fields.get("Status", ""),
                "service": fields.get("Service", ""),
                "component": fields.get("CI", ""),
                "fields": fields,
                "last_run": run,
                # Only the latest run's ideas wait: a newer run replaced the rest.
                "needs_assessment": bool(
                    run and run.status == "completed" and run.pk in waiting
                ),
                "finished": is_finished(fields),
            }
        )
    return found, len(entries) > LIMIT


#: The least a title must share with another on the page to be worth setting back.
SHARED = 16


def split_titles(titles):
    """{title: (what it shares with another title here, what tells it apart)}.

    A monitoring tool opens every title with the same words, so a column of them
    reads alike until the point where it is cut. Whole words only, compared with
    the title's nearest neighbours in order, which is where its longest shared
    beginning is. The two halves are the whole title: nothing is left out.
    """
    ordered = sorted(set(titles))
    split = {}
    for at, title in enumerate(ordered):
        beside = ordered[max(at - 1, 0):at] + ordered[at + 1:at + 2]
        shared = max((commonprefix((title, other)) for other in beside), key=len, default="")
        shared = shared[: shared.rfind(" ") + 1]
        split[title] = (shared, title[len(shared):]) if len(shared) >= SHARED else ("", title)
    return split


def opened(fields, entry):
    """(when, what that time is): when it was opened, else when it was imported."""
    from .serviceops_triage import _date

    at = _date(fields.get("Opened"))
    return (at, "opened") if at else (entry.created_at, "imported")


def matches(item, words):
    text = " ".join(
        (item["number"], item["entry"].title, item["service"], item["component"], item["state"])
    ).casefold()
    return all(word in text for word in words)


def listing(request, app):
    """Everything the list draws: the page of rows, its filters and their counts."""
    from .serviceops import INCIDENT_COLUMNS, needs_triage

    everything, cut = rows(app, request.user)
    query = request.GET.get("q", "").strip()[:120]
    words = query.casefold().split()
    found = [item for item in everything if matches(item, words)] if words else everything
    # Counted within the search, so a chip never promises rows it will not show.
    counts = {
        "all": len(found),
        "untriaged": sum(1 for item in found if needs_triage(item)),
        "unassessed": sum(1 for item in found if item["needs_assessment"]),
    }
    # The list opens on what needs doing: incidents nobody has triaged yet.
    # "All" is an explicit choice (?show=all). With nothing left to triage, or a
    # search, the default shows everything rather than an empty list.
    asked = request.GET.get("show", "")
    show = asked or ("untriaged" if counts["untriaged"] and not words else "all")
    show = show if show in SHOWS else "all"
    priorities = sorted({item["priority_tone"] for item in found} - {"unknown"})
    priority = request.GET.get("priority", "")
    priority = priority if priority in priorities else ""
    if show == "untriaged":
        found = [item for item in found if needs_triage(item)]
    elif show == "unassessed":
        found = [item for item in found if item["needs_assessment"]]
    if priority:
        found = [item for item in found if item["priority_tone"] == priority]
    # Newest first until a heading is clicked, as the list always opened.
    sort, direction = order(request, app, INCIDENT_COLUMNS)
    if sort:
        found = sorting.ordered(found, INCIDENT_COLUMNS[sort], direction)
    page = Paginator(found, PAGE).get_page(request.GET.get("page"))
    shown = list(page.object_list)
    titles = split_titles(item["entry"].title for item in shown)
    for item in shown:
        item["shared"], item["apart"] = titles[item["entry"].title]
        item["at"], item["at_word"] = opened(item["fields"], item["entry"])
        # "2" beside a column of other figures is a number; P2 is a priority.
        item["priority_label"] = (
            f"P{item['priority']}" if item["priority"].isdigit() else item["priority"]
        )
        # The same PHI / PII tag the Tickets tab draws on this record.
        item["personal"] = personal(item["entry"])
    # Which latest runs an agent read further for, for their Agent tag.
    agent_catalog.mark([item["last_run"] for item in shown if item["last_run"]], "triage")
    page.object_list = shown
    here = {"show": show, "priority": priority, "q": query}
    here |= {"sort": sort, "dir": direction} if sort else {}
    here = {key: value for key, value in here.items() if value}
    return {
        "page": page,
        "incidents": shown,
        "matching": page.paginator.count,
        "total": len(everything),
        "cut": LIMIT if cut else 0,
        "show": show,
        "priority": priority,
        "priorities": priorities,
        "query": query,
        "counts": counts,
        "columns": sorting.headers(request, INCIDENT_COLUMNS, sort, direction),
        "sorted_by": INCIDENT_COLUMNS[sort].label if sort else "",
        # Page links carry everything but the search, which `pagination.html` adds.
        "extra_query": urlencode({k: v for k, v in here.items() if k != "q"}),
        "unsorted": urlencode(
            {k: v for k, v in here.items() if k not in {"sort", "dir"}} | {"sort": "newest"}
        ),
        "search": urlencode({"q": query}) if query else "",
        "compact": compact(request),
        # What an incident's link carries, so it can come back to this page.
        "state": urlencode(here | ({"page": page.number} if page.number > 1 else {})),
        "incident_sources": (
            # Only asked when there is nothing to list: it decides the one thing
            # the empty screen offers an owner - connect a source, or run the
            # import from the one they have.
            None
            if everything
            else Connector.objects.filter(
                application=app, enabled=True, kind__in=("servicenow", "jira")
            ).exists()
        ),
    }


def peek(request, app):
    """The incident drawn beside the list (`?peek=`), or None.

    What a person reads to decide whether to open it: its facts and its first
    lines. Read again by id through the same rules, so an id from another
    application, or one this person may not open, draws nothing.
    """
    import uuid

    from .serviceops import (
        fields_and_description,
        incident_queryset,
        latest_runs,
        priority_tone,
        verified,
    )

    try:
        wanted = uuid.UUID(request.GET.get("peek", ""))
    except ValueError:
        return None
    entry = incident_queryset(app).visible_to(request.user).filter(pk=wanted).first()
    if entry is None or not verified(entry):
        return None
    fields, description = fields_and_description(entry)
    return {
        "entry": entry,
        "number": fields.get("Number", ""),
        "priority": fields.get("Priority", ""),
        "priority_tone": priority_tone(fields.get("Priority")),
        "facts": [
            (label, fields[key])
            for label, key in (
                ("State", "State"),
                ("Status", "Status"),
                ("Service", "Service"),
                ("Component (CI)", "CI"),
                ("Environment", "Environment"),
                ("Assignment group", "Assignment group"),
                ("Opened", "Opened"),
                ("Resolved", "Resolved"),
            )
            if fields.get(key)
        ],
        "description": description[:700],
        "more": len(description) > 700,
        "last_run": latest_runs(app).get(entry.pk),
    }
