"""What a component's name means, as a person recorded it (Run 5, H10).

Two applications naming `patient-api` may mean one service or two. The records
cannot say: a name is all an import gives. So a match by name is only ever a
**possible** link, and becomes a **confirmed** one when both applications
recorded the same stable identifier for it - a repository, or the id it has in
a CMDB or service catalogue. Two different identifiers of one kind say the
opposite: one name, different systems.

Recorded by an owner or contributor of the application, about a component or
service a record they can open names, audited, and removed by clearing it. It
decides how links across applications are labelled and nothing else: not what
anyone may open, nor what an answer or a triage reads.
"""

import re
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404

from .models import ComponentIdentity, OpsEdge, OpsNode
from .services import audit

_CATALOGUE = re.compile(r"[a-z0-9][a-z0-9._:/-]{1,119}", re.IGNORECASE)
#: `code_graph_ingest.valid_name`, case folded: GitHub reads names that way.
KINDS = dict(ComponentIdentity.KINDS)


def clean(kind, value):
    """The identifier as it is compared, or a refusal saying what one looks like."""
    from .code_graph_ingest import valid_name

    value = (value or "").strip()
    if kind == "repository":
        try:
            return "/".join(valid_name(value)).casefold()
        except ValidationError:
            raise ValidationError("A repository is written owner/name.") from None
    if kind != "catalogue":
        raise ValidationError("Choose what kind of identifier this is.")
    if not _CATALOGUE.fullmatch(value):
        raise ValidationError(
            "A catalogue id is 2 to 120 letters, digits and . _ : / - with no spaces."
        )
    return value.casefold()


def named_here(app, user, name):
    """The component or service node this person can see named, or None."""
    from .ontology import normalise
    from .ops_graph import _live

    key = normalise(name or "")
    if not key:
        return None
    nodes = [
        node
        for node in OpsNode.objects.filter(application=app, kind__in=("component", "service"))
        if normalise(node.label) == key
    ]
    touching = Q(source__in=nodes) | Q(target__in=nodes)
    edges = OpsEdge.objects.filter(touching, application=app)
    for edge in edges.select_related("source__entry", "target__entry"):
        if any(n.entry_id and _live(n.entry, user) for n in (edge.source, edge.target)):
            return next(n for n in nodes if n.pk in (edge.source_id, edge.target_id))
    return None


@transaction.atomic
def record(user, app_id, name, kind, value):
    """Say which system a name means here; an empty value takes it back."""
    from .ontology import normalise
    from .workbench import access

    app, _ = access(user, app_id, "service_ops", write=True)
    node = named_here(app, user, name)
    if node is None:
        raise Http404
    if kind not in KINDS:
        raise ValidationError("Choose what kind of identifier this is.")
    key = normalise(node.label)
    if not (value or "").strip():
        gone, _ = ComponentIdentity.objects.filter(application=app, key=key, kind=kind).delete()
        if gone:
            _audit(user, app, "component.identity_removed", node.label, kind)
        return None
    identity, _ = ComponentIdentity.objects.update_or_create(
        application=app,
        key=key,
        kind=kind,
        defaults={"name": node.label, "identifier": clean(kind, value), "set_by": user},
    )
    _audit(user, app, "component.identified", node.label, kind)
    return identity


def _audit(user, app, action, name, kind):
    audit(
        user,
        action,
        app.pk,
        app.product.portfolio.organization,
        details={"application_id": str(app.pk), "component": name[:200], "kind": kind},
    )


@dataclass
class Group:
    """Applications drawn together, and how far that can be believed."""

    #: "confirmed" (one identifier recorded by two or more), "disputed" (they
    #: share one identifier and disagree on another), "identified" (recorded by
    #: one application only) or "possible" (the name is all there is).
    state: str
    rows: list = field(default_factory=list)
    identifiers: list = field(default_factory=list)


def grouped(rows):
    """(groups, how many different systems carry the name) for impact rows.

    Rows that share an identifier are one group, through any chain of them; rows
    with none are one "possible" group, last. Systems are counted only where two
    identifiers of one kind differ: a repository and a catalogue id cannot be
    compared, so they never count as two.
    """
    groups = []
    for row in rows:
        ids = {(i.kind, i.identifier) for i in row["identities"]}
        if not ids:
            continue
        joined = [g for g in groups if ids & g["ids"]]
        merged = {"ids": set(ids), "rows": [row]}
        for group in joined:
            merged["ids"] |= group["ids"]
            merged["rows"] = group["rows"] + merged["rows"]
            groups.remove(group)
        groups.append(merged)
    found = []
    for group in groups:
        kinds = [kind for kind, _ in group["ids"]]
        state = (
            "disputed" if len(kinds) != len(set(kinds))
            else "confirmed" if len(group["rows"]) > 1
            else "identified"
        )
        identifiers = [(KINDS[kind], value) for kind, value in sorted(group["ids"])]
        together = [row for row in rows if row in group["rows"]]
        found.append(Group(state, together, identifiers))
    order = ("confirmed", "disputed", "identified")
    found.sort(key=lambda group: (order.index(group.state), -len(group.rows)))
    systems = max(
        (len({v for g in groups for k, v in g["ids"] if k == kind}) for kind in KINDS), default=0
    )
    unknown = [row for row in rows if not row["identities"]]
    if unknown:
        found.append(Group("possible", unknown))
    return found, systems
