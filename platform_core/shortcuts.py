"""Finding one application among many: the switcher, recents and pins.

The Overview drew a full card for every application a person holds, and the
sidebar a row for each: 1.6 MB of page at 500 (`manage.py bench_overview`), with
the one they wanted somewhere in it. Now the Overview shows the pinned and
recent ones, and the top bar's "Find an application" (Ctrl+K) reaches any other:
type part of its name, press Enter.

`applications` is the one page behind all of it. `static/switcher.js` fetches
that page and lists its rows under the box, so there is no second search and no
fragment; with script off the same box is an ordinary form that opens it.

**Nothing here is access.** Every list starts from `policy.applications_for`:
a shortcut only orders what the person may open now, so a revoked grant leaves
recents, pins, results and counts together.
"""

import logging
from dataclasses import dataclass
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .models import ApplicationGrant, ApplicationShortcut
from .policy import application_for, applications_for

logger = logging.getLogger("digitalbrain.shortcuts")

#: Full cards the Overview draws; past this it shows pinned and recent first.
MAX_CARDS = 12
#: Rows on one page of the list, which is also what the switcher fetches.
PAGE = 50
#: What the list may be narrowed by, and what a pin there comes back to.
FILTERS = ("q", "portfolio", "product", "show", "page")
#: The session key naming the application open now: one write as it changes.
OPEN = "open_application"


@dataclass(frozen=True)
class Row:
    application: object
    role: str
    pinned: bool
    visited_at: object
    purposes: tuple = ()
    place: str = ""


def whereabouts(app, user):
    """Where an application sits, in the words that tell it from another of its name.

    The three levels above somebody's own workspace are made for it and named after it
    (`personal.NAMES`), so they say nothing: what it is says more."""
    from .personal import is_sample

    if app.personal_to_id is None:
        product = app.product
        portfolio = product.portfolio
        return f"{portfolio.organization.name} / {portfolio.name} / {product.name}"
    if app.personal_to_id != user.pk:
        return app.product.portfolio.organization.name
    return "Made-up notes to practise on" if is_sample(app) else "Your own"


def marks(user):
    """{application id: its shortcut} for this person, whatever they may open."""
    return {row.application_id: row for row in ApplicationShortcut.objects.filter(user=user)}


def standing(app, found):
    """Sort key: pinned, then most recently opened, then by name."""
    mark = found.get(app.pk)
    pinned = bool(mark and mark.pinned_at)
    visited = mark.visited_at.timestamp() if mark and mark.visited_at else 0
    return (not pinned, -visited, app.name.casefold(), str(app.pk))


def featured(user, apps, limit=MAX_CARDS, found=None):
    """The applications the Overview draws in full, and whether any were left out.

    `found` is `marks(user)` where the caller has read them.

    Pinned first, then the ones opened last, then by name - whether or not any
    are left out, so a pin does the same thing for three applications as for 300.
    """
    apps = list(apps)
    found = marks(user) if found is None else found
    return sorted(apps, key=lambda app: standing(app, found))[:limit], len(apps) > limit


def match(app, words):
    """How well an application answers a search, lower first; None when it does not.

    Every word must be somewhere in its name or where it sits. Its name counts
    before its product or portfolio, and a name that starts with the search
    before one that merely holds it.
    """
    name = app.name.casefold()
    product = app.product
    place = " ".join(
        (product.name, product.portfolio.name, product.portfolio.organization.name)
    ).casefold()
    if not all(word in name or word in place for word in words):
        return None
    whole = " ".join(words)
    if name == whole:
        return 0
    if name.startswith(whole):
        return 1
    if any(part.startswith(words[0]) for part in name.split()) and all(
        word in name for word in words
    ):
        return 2
    return 3 if all(word in name for word in words) else 4


def find(user, query="", portfolio="", product="", pinned=False):
    """This person's applications narrowed and ordered: (these, all of them, marks)."""
    found = marks(user)
    everything = apps = list(applications_for(user))
    if portfolio:
        apps = [app for app in apps if str(app.product.portfolio_id) == portfolio]
    if product:
        apps = [app for app in apps if str(app.product_id) == product]
    if pinned:
        apps = [app for app in apps if app.pk in found and found[app.pk].pinned_at]
    words = query.casefold().split()
    if words:
        ranked = [(match(app, words), app) for app in apps]
        ranked = [(rank, app) for rank, app in ranked if rank is not None]
        ranked.sort(key=lambda item: (item[0], *standing(item[1], found)))
        return [app for _, app in ranked], everything, found
    return sorted(apps, key=lambda app: standing(app, found)), everything, found


@login_required
@require_GET
def applications(request):
    """Every application this person may open: searched, filtered, pinned first."""
    from .services import AREA_LABELS, prime_features, purposes

    query = request.GET.get("q", "").strip()[:120]
    portfolio = request.GET.get("portfolio", "")
    product = request.GET.get("product", "")
    pinned = request.GET.get("show") == "pinned"
    apps, everything, found = find(request.user, query, portfolio, product, pinned)
    page = Paginator(apps, PAGE).get_page(request.GET.get("page"))
    shown = list(page.object_list)
    prime_features(shown)
    roles = {
        grant.application_id: grant
        for grant in ApplicationGrant.objects.filter(user=request.user, application__in=shown)
    }
    page.object_list = [
        Row(
            app,
            roles[app.pk].get_role_display() if app.pk in roles else "",
            bool(app.pk in found and found[app.pk].pinned_at),
            found[app.pk].visited_at if app.pk in found else None,
            tuple(AREA_LABELS[purpose] for purpose in purposes(app)),
            whereabouts(app, request.user),
        )
        for app in shown
    ]
    # Only places this person holds something in: the filter names no other.
    places = {}
    for app in everything:
        place = app.product.portfolio
        places.setdefault(str(place.pk), f"{place.organization.name} / {place.name}")
    chosen = next(
        (app.product.name for app in apps if product and str(app.product_id) == product), ""
    )
    kept = {
        "portfolio": portfolio if portfolio in places else "",
        "product": product if chosen else "",
        "show": "pinned" if pinned else "",
    }
    kept = {key: value for key, value in kept.items() if value}
    return render(
        request,
        "applications.html",
        {
            "page": page,
            "total": page.paginator.count,
            "query": query,
            "portfolio": portfolio if portfolio in places else "",
            "product": product if chosen else "",
            "product_name": chosen,
            "pinned": pinned,
            "portfolios": sorted(places.items(), key=lambda item: item[1].casefold()),
            "narrowed": bool(query or portfolio or product or pinned),
            "extra_query": urlencode(kept),
        },
    )


@login_required
@require_POST
def pin(request, pk):
    """Pin or unpin one application for this person; a preference, so not audited."""
    app, _ = application_for(request.user, pk)
    wanted = request.POST.get("pinned") == "1"
    ApplicationShortcut.objects.update_or_create(
        user=request.user,
        application=app,
        defaults={"pinned_at": timezone.now() if wanted else None},
    )
    if request.POST.get("next") == "applications":
        # Back to the list as it was filtered: known keys, encoded again here.
        kept = urlencode(
            {key: request.POST[key][:120] for key in FILTERS if request.POST.get(key)}
        )
        return redirect(reverse("applications") + (f"?{kept}" if kept else ""))
    return redirect("application", pk=app.pk)


def visited(user, app_id):
    """Note that this person has an application open now. Never fails the page."""
    try:
        with transaction.atomic():
            ApplicationShortcut.objects.update_or_create(
                user=user, application_id=app_id, defaults={"visited_at": timezone.now()}
            )
    except DatabaseError as error:
        logger.warning("visit_not_kept", extra={"event": "shortcuts.visit_not_kept",
                                                "error": type(error).__name__})


class VisitMiddleware:
    """Keep the recents: one write as a person moves to another application.

    Only a page that answered: a 200 page under `applications/<pk>/` means the
    view already read this person's grant (no grant is a 404). Moving around
    inside one application writes nothing, so no page there costs a query more.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        route = getattr(request.resolver_match, "route", "") or ""
        if (
            request.method == "GET"
            and response.status_code == 200
            and route.startswith("applications/<uuid:pk>/")
            and request.user.is_authenticated
            and not response.streaming
            and response.get("Content-Type", "").startswith("text/html")
        ):
            pk = request.resolver_match.kwargs["pk"]
            if request.session.get(OPEN) != str(pk):
                request.session[OPEN] = str(pk)
                visited(request.user, pk)
        return response
