from django import template
from django.db.models import Exists, OuterRef, Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from platform_core.models import (
    AI_PURPOSES,
    Application,
    ApplicationGrant,
    OrganizationMember,
    Portfolio,
)
from platform_core.policy import applications_for, organizations_for
from platform_core.services import feature_enabled, knowledge_label, purposes, purposes_for

register = template.Library()


@register.inclusion_tag("application_nav.html", takes_context=True)
def application_nav(context):
    """The breadcrumbs, and the setup strip while an application is unfinished.

    The strip rather than a forced redirect: making every screen return here
    would mean seven views honouring a `next` parameter, which is both invasive
    and the usual way an open redirect gets in. This keeps the checklist one
    click away from wherever the work actually happens, and lets somebody look
    around without being dragged back.

    It stops at `analysis_ready` rather than at complete, so an application
    nobody intends to deliver from is not nagged forever.
    """
    from platform_core.readiness import record_completion, setup

    app = context.get("application")
    request = context.get("request")
    user = getattr(request, "user", None)
    state = None
    # `setup_completed_at` is the cheap half of this check and comes first: an
    # application that finished onboarding costs this tag nothing at all, which
    # is why the milestone is recorded rather than recomputed. Answering "is it
    # unfinished?" takes seven queries, and a page render has a budget that
    # test_feature_cache pins.
    match = getattr(request, "resolver_match", None)
    if (
        app is not None
        and app.setup_completed_at is None
        # Not on the checklist itself: the strip there only repeated the next
        # step the page already leads with.
        # Nor on the application's home, whose attention list carries the one
        # setup prompt there (tracker E3): two prompts said the same thing.
        # Nor in the simple view, whose home leads with its own three steps: a
        # person with one note was told on every page to answer about connectors.
        and not app.simple_view
        and getattr(match, "url_name", "")
        not in {"onboarding", "onboarding-connectors", "application"}
        and user is not None
        and getattr(user, "is_authenticated", False)
        # Only for somebody who could act on it: a grant, and the feature that
        # the checklist itself lives behind - Knowledge, which Engineering and
        # Operations both build on.
        and feature_enabled("knowledge", app)
        and (grant := page_grant(context, app, user)) is not None
    ):
        found = setup(app)
        if found.analysis_ready:
            record_completion(app, found)
        else:
            state = found
    owner = state is not None and grant.role == "owner"
    return {"application": app, "setup": state, "setup_owner": owner}


def page_grant(context, app, user):
    """This person's grant here: the page's own, which its view read to open it,
    when that is whose and where it is; else read now. Never somebody else's -
    the Access screens put other people's grants on a page."""
    held = context.get("grant")
    if (
        isinstance(held, ApplicationGrant)
        and held.application_id == app.pk
        and held.user_id == user.pk
    ):
        return held
    return ApplicationGrant.objects.filter(application=app, user=user).first()


def settings_sections(app, grant):
    """The settings screens this user may reach, in display order.

    Single source of truth for both the Settings sub-navigation and the Settings
    tab's own visibility. Each screen keeps its own URL and its own authorization
    check; this only decides what to link to. Note that AI costs is gated on a
    feature switch rather than on ownership, so a contributor can reach Settings
    while an owner-only section list stays empty for them.
    """
    sections = []
    if grant and grant.role == "owner":
        sections.append(
            ("Appearance", "application-identity", {"application-identity"}, "application")
        )
        sections.append(("Features", "application-features", {"application-features"}, "toggle"))
        sections.append(
            ("Industry domain", "application-domain", {"application-domain"}, "graph")
        )
        sections.append(
            (
                "Business capabilities",
                "application-capabilities",
                {"application-capabilities"},
                "network",
            )
        )
        if feature_enabled("chat", app):
            sections.append(("Chat history", "chat-settings", {"chat-settings"}, "history"))
        sections.append(("AI settings", "ai-settings", {"ai-settings", "ai-task"}, "sliders"))
    if feature_enabled("usage_reports", app):
        sections.append(("AI costs", "usage", {"usage"}, "cost"))
    if grant and grant.role == "owner":
        if feature_enabled("connectors", app):
            sections.append(
                (
                    "Connectors",
                    "connectors",
                    {"connectors", "connector-new", "connector-edit"},
                    "plug",
                )
            )
        sections.append(("Credentials", "credentials", {"credentials"}, "lock"))
        sections.append(("People & access", "application-access", {"application-access"}, "people"))
    if grant:
        # Where each agent runs and how it stands here. Any member may look: the
        # page shows names, states and counts, and starts nothing.
        sections.append(("Agents", "agents", {"agents", "agent"}, "agent"))
        # Any member with application access may hold a token; it can never do
        # more than they can.
        sections.append(("API access", "api-tokens", {"api-tokens"}, "key"))
    return sections


@register.inclusion_tag("workspace_menu.html", takes_context=True)
def workspace_menu(context):
    """What reads across every application this person holds, for a page inside none.

    Links only: each page reads its own rows through `applications_for`, so a
    person with one application, or none, opens a shorter page and not a refusal.
    """
    # An address that leads nowhere resolved to nothing, and its page has this menu too.
    match = context["request"].resolver_match
    current = match.url_name if match else ""
    return {
        "items": [
            {"label": label, "icon": name, "url": reverse(route), "current": current == route}
            for label, route, name in (
                ("Applications", "applications", "application"),
                ("Portfolio health", "portfolio-health", "pulse"),
                ("Search knowledge", "portfolio-search", "search"),
                ("Component impact", "component-impact", "network"),
            )
        ]
    }


@register.simple_tag(takes_context=True)
def shell(context):
    """How this page is framed: "presenting", "personal", or "" for the full workspace.

    The frame only. Which pages may be opened is `policy` and `presenting`, and a
    simple frame still links everything else under More.
    """
    from platform_core.presenting import active

    if active(context["request"]):
        return "presenting"
    app = context.get("application")
    return "personal" if app is not None and app.simple_view else ""


#: What a workspace of one's own starts without (`personal.STARTS_WITH`).
MORE_TOOLS = ("code_graph", "code_factory", "connectors", "service_ops")
#: The simple view's own four places: (label, route, icon, pages it is current on).
SIMPLE_MENU = (
    ("Home", "application", "application", {"application"}),
    (
        "Library",
        "documents",
        "document",
        {"documents", "document-detail", "document-delete", "knowledge-detail", "source-add",
         "source-read", "source-check", "source-impact"},
    ),
    ("Conversations", "chat", "chat",
     {"chat", "chat-draft", "chat-report", "chat-conversation"}),
    ("Map", "graph", "network", {"graph", "graph-generate"}),
)


@register.inclusion_tag("personal_menu.html", takes_context=True)
def personal_menu(context):
    """The simple view's rail: four places, and everything else this person may open.

    More holds what the full menu holds, from the same lists - the features that
    are on, the settings screens this grant may reach, what reads across
    workspaces - so nothing is lost by drawing a workspace simply.
    """
    from platform_core.personal import is_sample
    from platform_core.presenting import active

    app = context["application"]
    request = context["request"]
    shown = active(request)
    match = request.resolver_match
    current = match.url_name if match else ""
    tab = request.GET.get("tab", "") if current == "graph" else ""
    knows, chats = feature_enabled("knowledge", app), feature_enabled("chat", app)
    items = [
        {
            "label": label,
            "icon": name,
            "url": reverse(route, args=[app.pk]),
            "current": current in routes and not tab,
        }
        for label, route, name, routes in SIMPLE_MENU
        if route == "application" or (chats if route == "chat" else knows)
    ]
    if shown:
        return {"application": app, "items": items, "presenting": True, "groups": []}
    grant = page_grant(context, app, request.user)

    def link(label, route, name, current_on=None, query=""):
        return {
            "label": label,
            "icon": name,
            "url": reverse(route, args=[app.pk]) + query,
            "current": current in (current_on or {route}),
        }

    work = []
    if knows:
        graph = reverse("graph", args=[app.pk])
        work += [
            {"label": "Quality", "icon": "success", "url": f"{graph}?tab=quality",
             "current": tab == "quality"},
            {"label": "Versions", "icon": "history", "url": f"{graph}?tab=versions",
             "current": tab == "versions"},
        ]
        work.append(link("Setup checklist", "onboarding", "check",
                         {"onboarding", "onboarding-connectors"}))
    if feature_enabled("code_graph", app):
        work.append(link("Code Repos", "code-repositories", "code"))
    if feature_enabled("code_factory", app):
        work.append(link("Code Factory", "plans", "code", {"plans", "plan-detail", "runs"}))
    if knows and feature_enabled("service_ops", app):
        work.append(link("ServiceOps", "serviceops", "pulse"))
    # A workspace of one's own starts without these, and a menu that only lists what
    # is on reads as though they had gone.
    if (
        grant is not None and grant.role == "owner" and not is_sample(app)
        and not all(feature_enabled(key, app) for key in MORE_TOOLS)
    ):
        work.append({
            "label": "Add code, tickets or incidents", "icon": "plus", "current": False,
            "url": reverse("application-features", args=[app.pk]),
        })
    sections = [
        link(label, route, name, routes)
        for label, route, routes, name in settings_sections(app, grant)
    ]
    groups = [{"name": "Work", "items": work}, {"name": "Settings", "items": sections}]
    return {
        "application": app,
        "items": items,
        "presenting": False,
        "groups": [group for group in groups if group["items"]],
        "open": any(item["current"] for group in groups for item in group["items"]),
        "owner": grant is not None and grant.role == "owner",
        "request": request,
    }


@register.simple_tag(takes_context=True)
def may_try_sample(context):
    """Whether this person is offered the sample workspace."""
    from platform_core.personal import may_create

    return may_create(context["request"].user)


@register.inclusion_tag("application_menu.html", takes_context=True)
def application_menu(context):
    app = context["application"]
    request = context["request"]
    grant = page_grant(context, app, request.user)
    current = request.resolver_match.url_name
    # Code Graph is read under Knowledge → Code Repos, so Knowledge is shown when
    # either half is on and opens on the first tab this application has.
    knows = feature_enabled("knowledge", app)
    codes = feature_enabled("code_graph", app)
    definitions = [
        # The application's own page (`views.application_home`): what to do
        # here and what waits on this person. Always shown - it needs no feature.
        # Setup is the application's own, so its checklist keeps Home lit: it
        # used to light Code Factory, in an application with none.
        (
            "Home",
            "application",
            None,
            "application",
            {"application", "onboarding", "onboarding-connectors"},
        ),
        (
            knowledge_label(app),
            "graph" if knows else "code-repositories",
            "knowledge" if knows else "code_graph",
            "knowledge",
            {
                "knowledge",
                "knowledge-detail",
                "graph",
                "documents",
                "tickets",
                "document-detail",
                "document-delete",
                "knowledge-automations",
                "knowledge-health",
                "knowledge-mirror",
                "learned",
                "graph-benchmark",
                "graph-generate",
                "graph-release",
                "source-add",
                "source-audience",
                "source-check",
                "source-impact",
                *(
                    {
                        "code-repositories",
                        "code-graph",
                        "code-graph-add",
                        "code-graph-browse",
                        "code-file",
                        "code-reviews",
                        "code-review",
                        "code-docs",
                    }
                    if codes
                    else ()
                ),
            },
        ),
        # Knowledge, Code Factory: what an application knows - its documents,
        # code and tickets - and the pipeline that reads it. Chat sits after
        # them because it asks questions of that knowledge rather than building
        # it, and putting it between them broke the order somebody sets an
        # application up in.
        (
            "Code Factory",
            "plans",
            "code_factory",
            "code",
            {
                "plans",
                "plan-detail",
                "plan-item",
                "runs",
                "run-detail",
                "run-agent",
                "run-before-after",
                "ticket-new",
            },
        ),
        (
            "ServiceOps",
            "serviceops",
            "service_ops",
            "pulse",
            {
                "serviceops",
                "serviceops-runs",
                "serviceops-run",
                "serviceops-guide",
                "serviceops-incident-new",
                "serviceops-automations",
                "serviceops-testing",
                "serviceops-test-report",
            },
        ),
        ("Chat", "chat", "chat", "chat", {"chat", "chat-report"}),
    ]
    items = [
        {
            "label": label,
            "icon": name,
            "url": reverse(route, args=[app.pk]),
            "current": current in routes,
        }
        for label, route, feature, name, routes in definitions
        if (feature is None or feature_enabled(feature, app))
        and (route != "serviceops" or feature_enabled("knowledge", app))
    ]
    sections = settings_sections(app, grant)
    if sections:
        # The label is always "Settings", never the first section's name: a
        # contributor with usage reports on would otherwise render "AI costs" in
        # the top menu, which is exactly what the feature-gating test forbids.
        routes = {route for _, _, section_routes, _ in sections for route in section_routes}
        items.append(
            {
                "label": "Settings",
                "icon": "settings",
                "url": reverse(sections[0][1], args=[app.pk]),
                "current": current in routes,
            }
        )
    return {"application": app, "items": items}


@register.tag("settings_page")
def settings_page(parser, token):
    """`{% settings_page %}...{% endsettings_page %}`: a settings screen's frame.

    Every settings screen in one sidebar, grouped by what somebody came to do,
    with the page beside it. It used to be two rows of tabs under the
    application's own tab bar - three tiers of tabs, with only the current
    group's screens visible. Each screen still keeps its own URL and its own
    permission check; this only draws the frame. Without an application in the
    context (an organization-level page) it renders the body alone.
    """
    nodelist = parser.parse(("endsettings_page",))
    parser.delete_first_token()
    return SettingsPageNode(nodelist)


class SettingsPageNode(template.Node):
    def __init__(self, nodelist):
        self.nodelist = nodelist

    def render(self, context):
        body = self.nodelist.render(context)
        if context.get("application") is None:
            return body
        navigation = settings_navigation(context)
        if not navigation["groups"]:
            return body
        return render_to_string(
            "settings_nav.html", {**navigation, "body": body}, request=context.get("request")
        )


def settings_navigation(context):
    """Every settings screen this person may open, grouped."""
    app = context["application"]
    request = context["request"]
    grant = page_grant(context, app, request.user)
    current = request.resolver_match.url_name
    items = [
        {
            "label": label,
            "icon": name,
            "url": reverse(route, args=[app.pk]),
            "current": current in routes,
            "group": SETTINGS_GROUPS.get(route, "Advanced"),
        }
        for label, route, routes, name in settings_sections(app, grant)
    ]
    # Grouped by what somebody came to do, not listed in the order screens
    # were built. Each keeps its own URL and its own permission check.
    groups = [
        {"name": group, "icon": icon, "items": found, "url": found[0]["url"]}
        for group, icon in (
            ("Application", "application"),
            ("AI", "sliders"),
            ("Integrations", "plug"),
            ("Access", "people"),
        )
        if (found := [item for item in items if item["group"] == group])
    ]
    current_group = next(
        (group for group in groups if any(item["current"] for item in group["items"])),
        groups[0] if groups else None,
    )
    return {"groups": groups, "current_group": current_group}


#: Which goal each settings screen serves.
SETTINGS_GROUPS = {
    "application-identity": "Application",
    "application-features": "Application",
    "application-domain": "Application",
    "application-capabilities": "Application",
    "chat-settings": "Application",
    "ai-settings": "AI",
    "usage": "AI",
    "agents": "AI",
    "connectors": "Integrations",
    "credentials": "Integrations",
    "api-tokens": "Integrations",
    "application-access": "Access",
}


#: Applications the sidebar lists by name; past it, a count for each product.
TREE_APPLICATIONS = 60


@register.inclusion_tag("organization_tree.html", takes_context=True)
def organization_tree(context):
    request = context["request"]
    selected_app = context.get("application")
    selected_org = context.get("organization")
    org_id = selected_app.organization_id if selected_app else getattr(selected_org, "pk", None)
    # Only organizations this person administers get a "+": showing it anywhere
    # else would open a popup onto a 404, since creating requires org admin.
    # Each "+" creates the next level down - portfolio under an organization,
    # product under a portfolio, application under a product - so the ids of the
    # intermediate levels have to travel with the tree, not just their names.
    administered = set(
        OrganizationMember.objects.filter(user=request.user, is_admin=True).values_list(
            "organization_id", flat=True
        )
    )
    # Read once here for the "+" buttons, and kept for `account_role` below the
    # tree, so the sidebar's name for the person costs no query of its own.
    request.administers_organization = bool(administered)
    tree = {
        org.pk: {
            "id": org.pk,
            "name": org.name,
            "portfolios": {},
            "selected": org.pk == org_id and not selected_app,
            "can_create": org.pk in administered,
        }
        for org in organizations_for(request.user).order_by("name", "id")
    }
    # Scaffolding first, and only where this person administers the organization.
    # The tree used to be assembled purely from applications, which meant a
    # portfolio holding nothing yet could not appear at all: an admin created one
    # and the sidebar did not change, so the create looked as though it had
    # failed. Empty levels are exactly the ones whose "+" is needed next.
    #
    # Portfolios, products and application names are the organization's own
    # shape, and an admin already sees all of them in the organization page's
    # Structure panel. An application this admin holds no grant for is listed
    # but not linked, because the link would land on a 404. Naming it is what
    # the Structure panel already does; opening it still takes a grant, and
    # `accessible` is decided by `applications_for` alone.
    for portfolio in (
        Portfolio.objects.filter(organization_id__in=administered & set(tree))
        .prefetch_related("products")
        .order_by("name", "id")
    ):
        branch = tree[portfolio.organization_id]["portfolios"].setdefault(
            portfolio.pk,
            {"id": portfolio.pk, "name": portfolio.name, "products": {}},
        )
        for product in sorted(portfolio.products.all(), key=lambda item: (item.name, item.pk)):
            branch["products"].setdefault(
                product.pk,
                {
                    "id": product.pk,
                    "name": product.name,
                    "applications": [],
                },
            )

    # One query for both: what this person was granted, and - only in
    # organizations they administer - everything else, marked as not openable.
    # Read as rows, not objects (Run 14): the tree is on every page, and an
    # application with its product and portfolio was three objects a row, for
    # 500 rows past `TREE_APPLICATIONS` of which it draws one.
    granted = applications_for(request.user)
    listed = list(
        Application.objects.filter(
            Q(pk__in=granted.values("pk"))
            | Q(product__portfolio__organization_id__in=administered & set(tree))
        )
        .annotate(accessible=Exists(granted.filter(pk=OuterRef("pk"))))
        .order_by("product__portfolio__name", "product__name", "name", "id")
        .values_list(
            "pk", "name", "active", "logo_digest", "identity_icon", "accessible",
            "product_id", "product__name", "product__portfolio_id",
            "product__portfolio__name", "product__portfolio__organization_id",
            named=True,
        )
    )
    short = len(listed) > TREE_APPLICATIONS
    selected = selected_app.pk if selected_app else None
    # Purposes only for what is drawn: past the limit that is the application
    # somebody is in, whose feature checks are already memoized on its page.
    drawn = [app for app in listed if app.accessible and (not short or app.pk == selected)]
    if len(drawn) == 1 and drawn[0].pk == selected:
        serving = {selected: purposes(selected_app)}
    elif drawn:
        # In bulk: asking each application would be a query per row.
        serving = purposes_for(drawn)
    else:
        serving = {}
    for app in listed:
        org = tree.get(app.product__portfolio__organization_id)
        if org is None:
            continue
        branch = org["portfolios"].setdefault(
            app.product__portfolio_id,
            {"id": app.product__portfolio_id, "name": app.product__portfolio__name,
             "products": {}},
        )
        product = branch["products"].setdefault(
            app.product_id,
            {
                "id": app.product_id,
                "name": app.product__name,
                "applications": [],
            },
        )
        current = bool(app.accessible and app.pk == selected)
        purpose_list = serving.get(app.pk, [])
        purpose = purpose_list[0] if len(purpose_list) == 1 else "both" if purpose_list else ""
        product["applications"].append(
            {
                "id": app.pk,
                "name": app.name,
                "current": current,
                "accessible": app.accessible,
                "active": app.active,
                "logo_digest": app.logo_digest if app.accessible else "",
                "identity_icon": app.identity_icon if app.accessible else "",
                "purpose": purpose,
                "purpose_label": " + ".join(label.title() for label in purpose_list),
            }
        )
    # Past `TREE_APPLICATIONS` a row each was most of every page this person
    # opened. Then a product names how many it holds, as a link to them, and
    # only the branch they are in is open.
    for org in tree.values():
        org["portfolios"] = list(org["portfolios"].values())
        for portfolio in org["portfolios"]:
            portfolio["products"] = list(portfolio["products"].values())
            for product in portfolio["products"]:
                here = [app for app in product["applications"] if app["current"]]
                product["open"] = not short or bool(here)
                if short:
                    product["more"] = sum(
                        1 for app in product["applications"] if app["accessible"]
                    )
                    product["applications"] = here
            portfolio["open"] = not short or any(p["open"] for p in portfolio["products"])
    return {"tree": list(tree.values())}


@register.filter
def hours(minutes):
    """Minutes as hours and minutes: 95 is "1 h 35 min". The sign is kept."""
    whole, rest = divmod(abs(int(minutes)), 60)
    parts = [f"{whole} h"] * bool(whole) + [f"{rest} min"] * bool(rest)
    said = " ".join(parts)
    return ("-" if minutes < 0 else "") + (said or "0 min")


@register.filter
def ago(when):
    """How long ago, in one unit: "5 min ago", "3 days ago"; then the date itself."""
    if not when:
        return ""
    passed = (timezone.now() - when).total_seconds()
    if passed < 60:
        return "just now"
    for size, word, limit in ((60, "min", 60), (3600, "h", 24), (86400, "day", 14)):
        count = int(passed // size)
        if count < limit:
            many = "s" if word == "day" and count != 1 else ""
            return f"{count} {word}{many} ago"
    return date_format(timezone.localtime(when), "j M Y")


@register.filter
def words(text):
    """A space-separated list written in a template, for its loop."""
    return text.split()


@register.simple_tag
def health_cell(row, key):
    """One measure of a `knowledge_health` row, or None where it has none."""
    return next((m for m in row["measures"] if m["key"] == key), None)


#: Per-stage wording: (waiting, active, done, failed). A download stage exists
#: only for documents that arrive as a link; an upload already has its bytes.
_STEP_LABELS = {
    "download": ("Waiting to download", "Downloading", "Downloaded", "Download failed"),
    "upload": ("Uploaded", "Uploaded", "Uploaded", "Upload failed"),
    "convert": (
        "Queued for conversion",
        "Converting to Markdown",
        "Converted",
        "Conversion failed",
    ),
    "ready": ("Ready to search", "Ready to search", "Ready to search", "Not searchable"),
}
_STATE_INDEX = {"waiting": 0, "active": 1, "done": 2, "failed": 3, "todo": 0}


@register.simple_tag
def document_steps(doc):
    """Where a document is on its way in, one entry per stage.

    Read from `Document.status` alone, so it can never claim more than the row
    says. A failure is placed on the download stage when nothing was ever
    downloaded (`sha256` is written with the bytes) and on conversion otherwise,
    which is the same test `documents.retry` uses to decide where to send it back.
    """
    first = "upload" if doc.origin == "upload" else "download"
    status = doc.status
    downloaded = first == "upload" or bool(doc.sha256)
    if status == "pending":
        states = ["waiting", "todo", "todo"]
    elif status == "fetching":
        states = ["active", "todo", "todo"]
    elif status in {"quarantined", "queued"}:
        states = ["done", "waiting", "todo"]
    elif status == "converting":
        states = ["done", "active", "todo"]
    elif status == "ready":
        states = ["done", "done", "done"]
    elif status in {"failed", "rejected"}:
        states = ["done", "failed", "todo"] if downloaded else ["failed", "todo", "todo"]
    else:
        return []
    steps = []
    for key, state in zip((first, "convert", "ready"), states, strict=True):
        label = _STEP_LABELS[key][_STATE_INDEX[state]]
        if key == "convert" and status == "rejected":
            label = "Rejected by scanner"
        steps.append({"key": key, "state": state, "label": label})
    return steps


@register.filter
def evidence_origins(citations):
    """How many pieces of Code Factory evidence came from each place.

    Ticket, knowledge graph, code graph - in that order. A citation stored
    before evidence was labelled counts as knowledge graph when it carries a
    graph version, which every one of those did.
    """
    from collections import Counter

    from platform_core.code_factory_evidence import ORIGINS

    counts, systems = Counter(), {}
    for citation in citations or []:
        legacy = "knowledge_graph" if citation.get("graph_version") else ""
        origin = citation.get("origin") or legacy
        counts[origin] += 1
        if origin == "ticket" and citation.get("system"):
            systems[origin] = f"{citation['system']} ticket"
    return [
        {"key": key, "label": systems.get(key, label), "count": counts[key]}
        for key, label in ORIGINS
        if counts.get(key)
    ]


@register.filter
def origin_name(citation):
    """`code_factory_evidence.origin_name`: where a piece of evidence came from."""
    from platform_core.code_factory_evidence import origin_name

    return origin_name(citation or {})


@register.filter
def target_tag(target, tags):
    """A gap target's tag from `factory_views.target_tags`, or None for a plain name."""
    return (tags or {}).get(target)


@register.filter
def ai_task_label(purpose):
    """A receipt's task by the name AI settings gives it, not its stored key."""
    return dict(AI_PURPOSES).get(purpose, purpose)


@register.filter
def grouped(number):
    """A whole number with thousands separators: 702,168 rather than 702168."""
    try:
        return f"{int(number):,}"
    except (TypeError, ValueError):
        return number


@register.filter
def knowledge_name(application):
    """What the Knowledge screens are called (`services.knowledge_label`)."""
    return knowledge_label(application)


@register.filter
def source_label(url):
    """A readable origin for a link-sourced document.

    The stored URL is the download address, which for GitHub is a long
    raw.githubusercontent path. What a reader wants is where it came from, so
    GitHub collapses to owner/repo and everything else to host plus a short path.
    """
    from urllib.parse import urlparse

    if not url:
        return ""
    parsed = urlparse(url)
    host = (parsed.hostname or "").removeprefix("www.")
    parts = [p for p in (parsed.path or "").split("/") if p]
    if host in {"raw.githubusercontent.com", "github.com"} and len(parts) >= 2:
        tail = parts[-1] if len(parts) > 2 else ""
        return f"{parts[0]}/{parts[1]}" + (f" · {tail}" if tail else "")
    if not parts:
        return host
    return f"{host}/{parts[-1]}" if len(parts[-1]) <= 40 else host


@register.simple_tag
def quality_rule():
    """How a score becomes Ready, Needs work or Poor, in the words the checks use,
    so a list of verdicts never stands without the rule that produced them."""
    from platform_core.source_quality import VERDICT_RULE

    return VERDICT_RULE


@register.simple_tag
def knowledge_features(application):
    """Which halves of Knowledge this application has: its sources and graph
    (the `knowledge` feature) and its code repositories (`code_graph`)."""
    return {
        "knowledge": feature_enabled("knowledge", application),
        "code": feature_enabled("code_graph", application),
    }


@register.simple_tag(takes_context=True)
def source_tabs(context, application):
    """The kinds of source this application's Knowledge shows the person viewing
    it, in tab order (`source_kinds.visible`, with the page's `grant`).

    A page that names no grant has it read once, only to choose tabs: the page
    Learned opens checks the role itself.
    """
    from platform_core.source_kinds import KINDS, visible

    grant = context.get("grant")
    request = context.get("request")
    if grant is None and request is not None and any(k.writers for k in KINDS.values()):
        if "_tab_grant" not in application.__dict__:
            from platform_core.models import ApplicationGrant

            application.__dict__["_tab_grant"] = ApplicationGrant.objects.filter(
                application=application, user_id=request.user.pk
            ).first()
        grant = application.__dict__["_tab_grant"]
    return visible(application, grant)


@register.inclusion_tag("_knowledge_status.html", takes_context=True)
def knowledge_status(context, application):
    """One line on every Knowledge page: what answers, what waits, what is behind.

    `lifecycle.summary`, kept on the application for the rest of the request so a
    page that draws it twice reads it once. Nothing when Knowledge is off: Code
    Repos alone has no version to speak of.

    A page that already worked out `ai_plan` and asks with `ai_plan_in_status`
    has "built without AI" said on this line too, instead of as a banner of its
    own: three stacked strips pushed the page's own work below the first screen
    of a phone. The reason stays in full - it is what an owner acts on.
    """
    if not feature_enabled("knowledge", application):
        return {"status": None}
    if "_knowledge_status" not in application.__dict__:
        from platform_core.lifecycle import summary

        application.__dict__["_knowledge_status"] = summary(application)
    plan = context.get("ai_plan")
    return {
        "application": application,
        "status": application.__dict__["_knowledge_status"],
        "without_ai": plan
        if plan is not None
        and not plan.on
        and context.get("ai_plan_in_status")
        and context.get("knowledge_view") != "versions"
        else None,
    }


@register.simple_tag
def source_rules(entry):
    """The statements `rules.statements` reads from a source marked as rules."""
    if not entry.rules_by_id:
        return []
    from platform_core.rules import statements

    return statements(entry)


@register.simple_tag
def auto_publish_state(application):
    """Who a version publishes itself as, if anyone, and the last thing it noted."""
    from platform_core.models import KnowledgeGraph

    graph = (
        KnowledgeGraph.objects.filter(application=application)
        .select_related("auto_publish_by")
        .only("auto_publish_by", "auto_publish_note")
        .first()
    )
    if graph is None:
        return {"by": None, "note": ""}
    return {"by": graph.auto_publish_by, "note": graph.auto_publish_note}


@register.simple_tag
def knowledge_mirror_state(application):
    """Where published knowledge is mirrored in Git, or None (`mirror.py`)."""
    from platform_core.mirror import state

    return state(application)


@register.simple_tag
def ticket_tab(application):
    """The Tickets tab's count, or None when the application imports no tickets."""
    from platform_core.ticket_library import tab_count

    return tab_count(application)


@register.simple_tag(takes_context=True)
def account_role(context):
    """What the sidebar calls the signed-in person.

    "Workspace member" used to name an organization administrator too. Read
    from what `organization_tree` found, which base.html draws first.
    """
    request = context.get("request")
    user = getattr(request, "user", None)
    if user is None:
        return ""
    if user.is_platform_admin:
        return "Platform administrator"
    if getattr(request, "administers_organization", False):
        return "Organization administrator"
    return "Workspace member"

