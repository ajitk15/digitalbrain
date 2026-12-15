"""Who looks after an application's knowledge: sources due a check, what rests on
one, and whether the application could change hands (tracker H1-H3).

By rule, from records the platform already keeps, with no model.

**A document goes stale by age.** One nobody has confirmed or replaced for
`REVIEW_DAYS` is due a check. Only documents: a ticket or an incident an import
brought in is as current as its last import, which Documents says. Being due
changes nothing about answers - the source still verifies and is still cited -
it is work, so it is given to a person with a date (`assign`), shown to them on
their home and the Overview, and ended by their word (`confirm`) or by a newer
version of the source. An assignment grants nothing: it is given only to
somebody who may already change the application's knowledge and open that
source, and one whose access has since gone reads as nobody's.

**What rests on a source** (`source_impact`) is asked before it is changed or
retired: what the published version quotes from it, who cites the references it
defines, which benchmark questions expect it, which incidents it is linked to.
Read for one person, as every screen is.

**What rests on a component or service** (`component_impact`) is asked across
the applications a person may already open ServiceOps in, each read as itself
under `tenancy.scoped`. Nothing joins two applications' graphs; a name both use
is listed under each, as a possible link until both recorded the same identifier
for it (`identity`).

**Handover** (`handover`) is a list of checks an owner can act on, each saying
what it read. A check with nothing to read is unknown, never passed.
"""

from dataclasses import dataclass, field
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max, Q
from django.http import Http404
from django.utils import timezone

from . import tenancy
from .models import (
    ApplicationGrant,
    BenchmarkQuestion,
    Connector,
    GraphRevision,
    KnowledgeEntry,
    OpsEdge,
    OpsNode,
    SourceReview,
)
from .services import audit, feature_enabled, prime_features

#: How long a document stands before somebody should say it is still right.
REVIEW_DAYS = 180
#: How long an assignment may be given for, and gets when nothing is said.
MAX_DUE_DAYS = 365
DUE_DAYS = 14
#: Rows one list draws.
LISTED = 100
#: Applications one component is looked for in at a time.
MAX_APPLICATIONS = 50


def writers(app):
    """Who may be given a source: active, granted now, able to change knowledge."""
    return [
        grant.user
        for grant in ApplicationGrant.objects.filter(
            application=app,
            role__in=("owner", "contributor"),
            user__is_active=True,
        )
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
        .select_related("user")
        .order_by("user__username")
    ]


def stale(app, viewer, now=None):
    """Documents this person may open that are due a check, oldest first."""
    now = now or timezone.now()
    before = now - timedelta(days=REVIEW_DAYS)
    entries = list(
        KnowledgeEntry.objects.filter(
            application=app, active=True, document__isnull=False, created_at__lt=before
        )
        .visible_to(viewer)
        .annotate(confirmed=Max("reviews__confirmed_at"))
        .filter(Q(confirmed__isnull=True) | Q(confirmed__lt=before))
        .only("id", "title", "created_at", "application")
    )
    given = {
        review.entry_id: review
        for review in SourceReview.objects.filter(
            application=app, entry__in=entries, confirmed_at__isnull=True
        ).select_related("assigned_to")
    }
    able = {person.pk for person in writers(app)}
    today = timezone.localdate(now)
    rows = []
    for entry in entries:
        review = given.get(entry.pk)
        holder = review.assigned_to if review and review.assigned_to_id in able else None
        rows.append(
            {
                "entry": entry,
                "as_of": entry.confirmed or entry.created_at,
                "confirmed": entry.confirmed,
                "assigned_to": holder,
                # Given to somebody who has since lost the access it needs.
                "lapsed": bool(review and not holder),
                "due_on": review.due_on if holder else None,
                "overdue": bool(holder and review.due_on < today),
                "mine": bool(holder and holder.pk == viewer.pk),
            }
        )
    return sorted(rows, key=lambda row: (row["as_of"], str(row["entry"].pk)))


def _source(user, app_id, entry_id):
    from .workbench import access

    app, _ = access(user, app_id, "knowledge", write=True)
    entry = (
        KnowledgeEntry.objects.filter(application=app, active=True, pk=entry_id)
        .visible_to(user)
        .first()
    )
    if entry is None:
        raise Http404
    return app, entry


def _organization(app):
    return app.product.portfolio.organization


@transaction.atomic
def assign(user, app_id, entry_id, username, due_on):
    """Ask a person to check a source by a date; asking again moves it."""
    app, entry = _source(user, app_id, entry_id)
    person = next((p for p in writers(app) if p.username == username), None)
    visible = person and (
        KnowledgeEntry.objects.filter(pk=entry.pk).visible_to(person).exists()
    )
    if not visible:
        # One message for both: who may open a source is not said here.
        raise ValidationError("Choose an owner or contributor who can open this source.")
    if not any(row["entry"].pk == entry.pk for row in stale(app, user)):
        raise ValidationError("This source is not due a check.")
    today = timezone.localdate()
    if due_on is None or not today <= due_on <= today + timedelta(days=MAX_DUE_DAYS):
        raise ValidationError(f"Choose a date from today, within {MAX_DUE_DAYS} days.")
    review, _ = SourceReview.objects.update_or_create(
        entry=entry,
        confirmed_at=None,
        defaults={
            "application": app,
            "assigned_to": person,
            "assigned_by": user,
            "due_on": due_on,
        },
    )
    audit(
        user,
        "knowledge.review_assigned",
        entry.pk,
        _organization(app),
        details={
            "application_id": str(app.pk),
            "assigned_to": str(person.pk),
            "due_on": due_on.isoformat(),
        },
    )
    return review


@transaction.atomic
def confirm(user, app_id, entry_id):
    """Somebody who may change it says this source is still correct."""
    app, entry = _source(user, app_id, entry_id)
    now = timezone.now()
    moved = SourceReview.objects.filter(entry=entry, confirmed_at__isnull=True).update(
        confirmed_by=user, confirmed_at=now
    )
    if not moved:
        SourceReview.objects.create(
            application=app,
            entry=entry,
            assigned_to=user,
            assigned_by=user,
            due_on=timezone.localdate(now),
            confirmed_by=user,
            confirmed_at=now,
        )
    audit(
        user,
        "knowledge.review_confirmed",
        entry.pk,
        _organization(app),
        details={"application_id": str(app.pk), "digest": entry.digest},
    )


# ---- What rests on a source, or on a component ----


@dataclass
class Impact:
    """Everything found to rest on one source, as one person may see it."""

    version: int | None = None
    quoted: int = 0
    defines: list = field(default_factory=list)
    cited_by: list = field(default_factory=list)
    questions: list = field(default_factory=list)
    incidents: list = field(default_factory=list)

    @property
    def total(self):
        return len(self.cited_by) + len(self.questions) + len(self.incidents)


def source_impact(app, entry, viewer):
    from .benchmark import matches
    from .graphs import is_reference

    found = Impact()
    revision = (
        GraphRevision.objects.filter(application=app, published_at__isnull=False)
        .order_by("-number")
        .first()
    )
    if revision is not None:
        found.version = revision.number
        nodes = {node["id"]: node for node in revision.data.get("nodes", [])}
        edges = revision.data.get("edges", [])
        own = str(entry.pk)
        mine = [e for e in edges if str(e.get("knowledge_id") or "") == own]
        # A reference repeats a line its section already quotes: counted once.
        found.quoted = sum(1 for edge in mine if not is_reference(edge))
        defined = {
            edge["target"]
            for edge in mine
            if is_reference(edge) and edge.get("relation") == "defines"
        }
        found.defines = sorted(nodes[key]["label"] for key in defined if key in nodes)
        citing = {}
        for edge in edges:
            other = str(edge.get("knowledge_id") or "")
            if edge["target"] in defined and other != own and is_reference(edge):
                citing.setdefault(other, set()).add(nodes[edge["target"]]["label"])
        live = KnowledgeEntry.objects.filter(
            application=app, active=True, pk__in=list(citing)
        ).visible_to(viewer)
        found.cited_by = [
            {"entry": other, "names": sorted(citing[str(other.pk)])}
            for other in live.only("id", "title").order_by("title", "pk")
        ]
    found.questions = [
        question
        for question in BenchmarkQuestion.objects.filter(application=app)
        if matches(entry, question.expected)
    ]
    if feature_enabled("service_ops", app):
        here = OpsNode.objects.filter(application=app, entry=entry).values("pk")
        linked = {
            node
            for pair in OpsEdge.objects.filter(application=app)
            .filter(Q(source__in=here) | Q(target__in=here))
            .values_list("source_id", "target_id")
            for node in pair
        }
        found.incidents = list(
            KnowledgeEntry.objects.filter(
                active=True, ops_nodes__in=linked, ops_nodes__kind="incident"
            )
            .exclude(pk=entry.pk)
            .visible_to(viewer)
            .distinct()
            .only("id", "title")
            .order_by("title", "pk")[:LISTED]
        )
    return found


#: A component's own neighbours worth naming, in the order they are drawn.
AFFECTED = (
    ("incident", "Incidents"),
    ("change", "Changes"),
    ("kb", "Articles"),
    ("passage", "Runbook passages"),
    ("automation", "Automations"),
)


#: Why a record is listed, by the link that joined it; the rest say the link.
WHY = {"on": "CI: {name}", "in": "Service: {name}", "targets": "It targets {name}",
       "covers": "It covers {name}"}


def why(edge, name):
    """The record's own words, or the field of it, that name the component."""
    if edge.relation == "mentions" and edge.detail.get("quote"):
        return edge.detail["quote"][:300]
    return WHY.get(edge.relation, edge.get_relation_display()).format(name=name)


def _named(app, user, wanted):
    """This application's row for a name, or None: what names it, and why."""
    from .ontology import normalise
    from .ops_graph import _live

    shared = {
        node.pk: node
        for node in OpsNode.objects.filter(application=app, kind__in=("component", "service"))
        if normalise(node.label) == wanted
    }
    if not shared:
        return None
    near = {}
    for edge in (
        OpsEdge.objects.filter(application=app)
        .filter(Q(source__in=shared) | Q(target__in=shared))
        .select_related("source__entry", "target__entry")
        .order_by("relation", "pk")
    ):
        name = next(shared[pk].label for pk in (edge.source_id, edge.target_id) if pk in shared)
        for node in (edge.source, edge.target):
            if node.entry_id and node.pk not in near and _live(node.entry, user):
                node.why = why(edge, name)
                near[node.pk] = node
    kinds = [
        (label, sorted((n for n in near.values() if n.kind == kind),
                       key=lambda n: (n.label, str(n.pk))))
        for kind, label in AFFECTED
    ]
    kinds = [(label, nodes[:LISTED], len(nodes)) for label, nodes in kinds if nodes]
    # A component only records this person may not open named is not here.
    if not kinds:
        return None
    label = sorted(node.label for node in shared.values())[0]
    return {"application": app, "name": label, "key": wanted, "kinds": kinds, "identities": []}


def component_impact(user, name):
    """(rows, how many applications were left unread) for a name.

    The name must be a component or service exactly, however it is punctuated:
    `carepath-api` is not `carepath-api-green`. A row also carries what people
    recorded the name to mean there (`identity`), and an application that
    recorded the same system under another name is read for that name too -
    asked only of identifiers on rows this person can already see.
    """
    from .models import ComponentIdentity
    from .ontology import normalise
    from .ops_graph import ensure_current
    from .policy import applications_for
    from .services import FeatureOff
    from .workbench import access

    wanted = normalise(name)
    if not wanted:
        return [], 0
    # Which have ServiceOps on, read for all at once; `access` still decides
    # each one that is opened.
    candidates = list(applications_for(user).order_by("name", "pk"))
    prime_features(candidates)
    candidates = [app for app in candidates if feature_enabled("service_ops", app)]
    opened, rows = {}, []
    for candidate in candidates[:MAX_APPLICATIONS]:
        try:
            app, grant = access(user, candidate.pk, "service_ops")
        except (Http404, PermissionDenied, FeatureOff):
            continue
        opened[app.pk] = (app, grant.role in {"owner", "contributor"})
        with tenancy.scoped(app.pk):
            ensure_current(app)
            row = _named(app, user, wanted)
        if row:
            rows.append(row)
    recorded = {}
    identities = ComponentIdentity.objects.filter(application__in=opened)
    for identity in identities.select_related("set_by").order_by("kind"):
        recorded.setdefault((identity.application_id, identity.key), []).append(identity)
    known = {
        (identity.kind, identity.identifier)
        for row in rows
        for identity in recorded.get((row["application"].pk, wanted), [])
    }
    for (app_id, key), identities in recorded.items():
        if key != wanted and known & {(i.kind, i.identifier) for i in identities}:
            with tenancy.scoped(app_id):
                row = _named(opened[app_id][0], user, key)
            if row:
                rows.append(row)
    for row in rows:
        row["identities"] = recorded.get((row["application"].pk, row["key"]), [])
        row["can_record"] = opened[row["application"].pk][1]
    return rows, max(0, len(candidates) - MAX_APPLICATIONS)


# ---- Handover ----


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    #: True, False, or None: nothing to judge it by.
    ok: bool | None
    detail: str
    url: str = ""


#: Document types somebody taking an application over needs first.
HANDOVER_TYPES = (("runbook", "A runbook"), ("design", "An architecture or design document"))


def handover(app, viewer, now=None):
    """What somebody taking this application over would be missing. Owners only:
    it counts who holds what, as the Access screen does."""
    from django.urls import reverse

    from .graphs import fingerprint
    from .readiness import setup

    def page(name):
        return reverse(name, args=[app.pk])

    people = writers(app)
    owners = ApplicationGrant.objects.filter(
        application=app, role="owner", user__is_active=True
    ).count()
    found = [
        Check(
            "owners",
            "More than one owner",
            owners > 1,
            f"{owners} active owner{'' if owners == 1 else 's'}",
            page("application-access"),
        )
    ]
    state = setup(app)
    found.append(
        Check(
            "setup",
            "Setup is finished",
            state.analysis_ready,
            state.summary or "Every required step is done",
            page("onboarding"),
        )
    )
    published = (
        GraphRevision.objects.filter(application=app, published_at__isnull=False)
        .order_by("-number")
        .only("id", "number", "fingerprint")
        .first()
    )
    if published is None:
        found.append(
            Check("current", "Published knowledge is current", None, "Nothing is published",
                  page("graph"))
        )
    else:
        current = published.fingerprint == fingerprint(app.pk)
        found.append(
            Check(
                "current",
                "Published knowledge is current",
                current,
                f"Version {published.number} "
                + ("is built from today's sources" if current else "is behind its sources"),
                page("graph"),
            )
        )
    documents = list(
        KnowledgeEntry.objects.filter(application=app, active=True, document__isnull=False)
        .visible_to(viewer)
        .only("id", "author", "document_type", "quality")
    )
    if documents:
        by = {}
        for entry in documents:
            by[entry.author_id] = by.get(entry.author_id, 0) + 1
        able = {person.pk for person in people}
        gone = sum(count for author, count in by.items() if author not in able)
        most = max(by.values())
        found.append(
            Check(
                "authors",
                "Documents do not rest on one person",
                len(by) > 1 and most / len(documents) < 0.8,
                f"{most} of {len(documents)} were added by one person",
                page("documents"),
            )
        )
        found.append(
            Check(
                "orphans",
                "Whoever added each document can still look after it",
                not gone,
                f"{gone} of {len(documents)} were added by somebody who can no longer change them"
                if gone
                else f"All {len(documents)}",
                page("documents"),
            )
        )
        due = len(stale(app, viewer, now))
        found.append(
            Check(
                "stale",
                "No document is due a check",
                not due,
                f"{due} of {len(documents)} not confirmed or replaced for {REVIEW_DAYS} days"
                if due
                else f"All {len(documents)} checked within {REVIEW_DAYS} days",
                page("knowledge-health") + "#stale",
            )
        )
        kinds = {
            entry.document_type or ((entry.quality or {}).get("type") or {}).get("key", "")
            for entry in documents
        }
        for key, label in HANDOVER_TYPES:
            found.append(
                Check(key, f"{label} is here", key in kinds,
                      "Found" if key in kinds else "No document reads as one", page("documents"))
            )
    else:
        for key, label in (
            ("authors", "Documents do not rest on one person"),
            ("orphans", "Whoever added each document can still look after it"),
            ("stale", "No document is due a check"),
            *((key, f"{label} is here") for key, label in HANDOVER_TYPES),
        ):
            found.append(Check(key, label, None, "No document has been added", page("documents")))
    schedules = Connector.objects.filter(
        application=app, enabled=True, sync_interval_minutes__gt=0
    )
    total = schedules.count()
    if total:
        # An import runs as whoever made it, and needs them to be an owner still
        # (`connectors.process_next_connector`).
        held = schedules.filter(
            created_by__is_active=True,
            created_by__in=ApplicationGrant.objects.filter(
                application=app, role="owner"
            ).values("user"),
        ).count()
        found.append(
            Check(
                "schedules",
                "Scheduled imports run as somebody who is still an owner",
                held == total,
                f"{held} of {total}",
                page("connectors"),
            )
        )
    return found
