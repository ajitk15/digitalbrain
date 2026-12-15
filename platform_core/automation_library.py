"""Imported automations, listed as automations: Knowledge → Automations.

An automation is the same `KnowledgeEntry` the operations graph joins to an
incident's component and triage suggests - this is a way of reading those rows,
not a store of its own, as `ticket_library` is for tickets. Every source of one
(AWX, Rundeck, Azure Automation, ServiceNow flows, a team's list) reduces it to
one header, `Type: Automation` (`connector_kinds.automation_record`), and that
header is what makes a record one here, with the test `ops_graph` reads by
(`ops_graph.typed`). Before this tab they sat on Documents, where an automation
read "Imported" and "Imported text" and its platform, risk and approver were a
click away.

ServiceOps → Run automation is something else: running an automation for real,
owner only, through an execution connection. This lists what is known; it
starts nothing.
"""

from urllib.parse import urlencode

from django.core.paginator import Paginator

from . import sorting
from .connector_kinds import read_header
from .models import KnowledgeEntry
from .ops_graph import typed
from .sorting import Column
from .source_library import graph_usage, personal

PAGE_SIZE = 50
#: Lowest risk first when sorted up; anything else sorts after these.
RISK_ORDER = {"low": 1, "medium": 2, "high": 3}


def automation_entries(app):
    """Active standalone automation records, restricted ones included: they are
    listed, as Documents lists them, and only kept from models."""
    return KnowledgeEntry.objects.filter(
        application=app, active=True, document__isnull=True
    ).filter(typed("Automation"))


def tab_count(app, viewer=None):
    """How many automations the tab lists for this person, kept on the
    application object per viewer for the request (the tabs and the Feed stage
    each ask)."""
    cache = app.__dict__.setdefault("_automation_count", {})
    key = getattr(viewer, "pk", None)
    if key not in cache:
        cache[key] = automation_entries(app).visible_to(viewer).count()
    return cache[key]


def describe(entry, fields):
    """What a row shows of an automation, from its own header."""
    return {
        "entry": entry,
        "platform": fields.get("Platform", ""),
        # The component it acts on, else the service: what the graph joins it by.
        "target": fields.get("CI", "") or fields.get("Service", ""),
        "service": fields.get("Service", "") if fields.get("CI") else "",
        "risk": fields.get("Risk", ""),
        "approval": fields.get("Approval", ""),
        "state": fields.get("State", ""),
        # The same test the record page applies before linking out.
        "link": entry.source if entry.source.startswith(("https://", "http://")) else "",
    }


COLUMNS = {
    "title": Column("Automation", value=lambda row: row["entry"].title.casefold()),
    "platform": Column("Platform", value=lambda row: row["platform"].casefold() or None),
    "target": Column("Acts on", value=lambda row: row["target"].casefold() or None),
    "risk": Column("Risk", value=lambda row: RISK_ORDER.get(row["risk"].casefold())),
    "approval": Column("Approval", value=lambda row: row["approval"].casefold() or None),
}
DEFAULT_SORT = "title"


def library(app, request):
    """Everything the Automations page shows: the filtered page and its toolbar."""
    # Only what the source system lets this person open (`visible_to`).
    entries = list(
        automation_entries(app).visible_to(request.user).order_by("title", "pk").only(
            "pk", "title", "content", "source", "created_at", "digest", "sensitivity",
            "personal_data", "personal_marked", "masked", "application_id",
        )
    )
    rows = [describe(entry, read_header(entry.content)) for entry in entries]
    platforms = sorted({row["platform"] for row in rows if row["platform"]}, key=str.casefold)
    risks = sorted({row["risk"] for row in rows if row["risk"]},
                   key=lambda risk: (RISK_ORDER.get(risk.casefold(), 9), risk.casefold()))
    chosen = {
        "platform": request.GET.get("platform", ""),
        "risk": request.GET.get("risk", ""),
        "q": request.GET.get("q", "").strip()[:200],
    }
    if chosen["platform"]:
        rows = [row for row in rows if row["platform"] == chosen["platform"]]
    if chosen["risk"]:
        rows = [row for row in rows if row["risk"] == chosen["risk"]]
    if chosen["q"]:
        needle = chosen["q"].casefold()
        rows = [row for row in rows
                if needle in row["entry"].title.casefold()
                or needle in row["entry"].content.casefold()]

    sort, direction = sorting.choose(request, COLUMNS, DEFAULT_SORT)
    rows = sorting.ordered(rows, COLUMNS[sort], direction)
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    shown = list(page.object_list)
    usage = graph_usage(app, [row["entry"] for row in shown])
    for row in shown:
        row["personal"] = personal(row["entry"])
        row["versions"] = usage.get(str(row["entry"].pk), [])
    page.object_list = shown
    return {
        "page": page,
        "platforms": platforms,
        "risks": risks,
        "chosen": chosen,
        "query": chosen["q"],
        "extra_query": urlencode(
            {key: chosen[key] for key in ("platform", "risk") if chosen[key]}
            | sorting.carried(sort, direction, COLUMNS, DEFAULT_SORT)
        ),
        "sort": sort,
        "direction": direction,
        "filtered": any(chosen.values()),
        "total": len(entries),
        "matching": page.paginator.count,
        "columns": sorting.headers(request, COLUMNS, sort, direction),
        "can_run": app_runs_automations(app),
    }


def app_runs_automations(app):
    """Whether ServiceOps is on here, so the page can say where running happens."""
    from .services import feature_enabled

    return feature_enabled("service_ops", app)
