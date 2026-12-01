"""Search across the applications a person may already open (`/search/`).

An architecture review asked that, as applications multiply, people could find
the relevant application's knowledge without knowing which one holds it. This
is that search, and it widens nothing:

- **Only applications the person already holds a grant for** - `policy.
  applications_for`, then `workbench.access(..., "knowledge")` for each, which
  re-reads the grant and the Knowledge switch exactly as a page would. An
  application they cannot open is never searched and never named.
- **Each application is searched as itself**: bound to its own tenant
  (`tenancy.scoped`) and answered by `graph_citations` from its latest
  published version, with the person as the viewer and `spend=False`, as the
  API's search is - no model is called and nothing is charged. Every result is
  a verified citation of that application.
- **Optionally narrowed** by portfolio, product or business capability (an
  application mapped to it, or to one above or below it).

It is a browser page and a plain GET form. It is not on the token API: a token
is bound to one application, which is the point of a token.
"""

from dataclasses import dataclass

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET

from . import tenancy

MAX_APPLICATIONS = 10
PER_APPLICATION = 5
MAX_QUESTION = 500


@dataclass(frozen=True)
class Searched:
    application: object
    version: int
    citations: list
    problem: str = ""


def candidates(user, portfolio="", product="", capability=""):
    """The applications this person may search, narrowed as asked, at most
    `MAX_APPLICATIONS`, and how many more there were."""
    from .capabilities import tree
    from .models import ApplicationCapability, Capability
    from .policy import applications_for
    from .services import FeatureOff
    from .workbench import access

    apps = applications_for(user).select_related("product__portfolio__organization")
    if portfolio:
        apps = apps.filter(product__portfolio_id=portfolio)
    if product:
        apps = apps.filter(product_id=product)
    if capability:
        chosen = Capability.objects.filter(pk=capability).first()
        if chosen is None:
            return [], 0
        found = tree(chosen.organization_id)
        related = set(found.below(str(chosen.pk))) | set(found.above(str(chosen.pk)))
        apps = apps.filter(
            pk__in=ApplicationCapability.objects.filter(capability_id__in=related).values(
                "application_id"
            )
        )
    allowed = []
    for app in apps.order_by("name", "pk"):
        try:
            access(user, app.pk, "knowledge")
        except (Http404, PermissionDenied, FeatureOff):
            continue
        allowed.append(app)
    return allowed[:MAX_APPLICATIONS], max(0, len(allowed) - MAX_APPLICATIONS)


def search(user, question, apps):
    """Each application's verified citations, searched as itself."""
    from .graph_ai import graph_citations, graph_snapshot

    found = []
    for app in apps:
        with tenancy.scoped(app.pk):
            try:
                _, number = graph_snapshot(app.pk)
                citations = graph_citations(app.pk, question, user=user, spend=False)
            except ValidationError as failure:
                found.append(Searched(app, 0, [], " ".join(failure.messages)))
                continue
        found.append(Searched(app, number, citations[:PER_APPLICATION]))
    return found


def merged(found):
    """One list: every application's best citation before any one's second."""
    rows, depth = [], max((len(item.citations) for item in found), default=0)
    for rank in range(depth):
        for item in found:
            if rank < len(item.citations):
                rows.append({"application": item.application, "version": item.version,
                             "citation": item.citations[rank], "rank": rank + 1})
    return rows


def choices(user):
    """The portfolios, products and capabilities this person's applications sit in."""
    from .capabilities import tree
    from .policy import applications_for

    apps = list(applications_for(user).select_related("product__portfolio"))
    portfolios = sorted({(str(a.product.portfolio_id), a.product.portfolio.name) for a in apps},
                        key=lambda pair: pair[1])
    products = sorted({(str(a.product_id), a.product.name) for a in apps},
                      key=lambda pair: pair[1])
    organizations = {a.product.portfolio.organization_id for a in apps}
    capabilities = [
        (node.id, f"{node.code} {node.name}")
        for organization in organizations
        for node in tree(organization).nodes
        if node.active
    ]
    return portfolios, products, capabilities


@login_required
@require_GET
def portfolio_search(request):
    """Search every application this person may open, or some of them."""
    from .services import audit

    question = (request.GET.get("q") or "").strip()[:MAX_QUESTION]
    portfolio = request.GET.get("portfolio", "")
    product = request.GET.get("product", "")
    capability = request.GET.get("capability", "")
    portfolios, products, capabilities = choices(request.user)
    # Only filters among the person's own choices are used; anything else is
    # ignored rather than looked up.
    portfolio = portfolio if portfolio in {pk for pk, _ in portfolios} else ""
    product = product if product in {pk for pk, _ in products} else ""
    capability = capability if capability in {pk for pk, _ in capabilities} else ""
    found, rows, more = [], [], 0
    if question:
        apps, more = candidates(request.user, portfolio, product, capability)
        found = search(request.user, question, apps)
        rows = merged(found)
        audit(
            request.user,
            "search.portfolio",
            request.user.pk,
            details={"applications": len(apps), "results": len(rows)},
        )
    return render(
        request,
        "portfolio_search.html",
        {
            "question": question,
            "portfolio": portfolio,
            "product": product,
            "capability": capability,
            "portfolios": portfolios,
            "products": products,
            "capabilities": capabilities,
            "searched": found,
            "rows": rows,
            "more": more,
            "max_applications": MAX_APPLICATIONS,
        },
    )
