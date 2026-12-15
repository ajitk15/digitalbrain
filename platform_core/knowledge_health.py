"""Application knowledge health, and a portfolio of it (tracker H2, H3).

Read from records the platform already keeps, by rule, with no model. Every
measure carries its numerator and denominator, says what it was measured on
and what to do next, and is **unknown** - never zero, never full marks - when
the records to judge it do not exist. A composite would hide that, so there is
none: the page shows how many measures are known beside the measures.

Every count follows the reader (`KnowledgeEntry.objects.visible_to`): a record
an enforcing connector's source system closes to this person is not counted
for them, as it is not shown to them. Learned questions are shown only to the
roles that may see the inbox (`source_kinds` "writers"); anyone else reads that
measure as unknown, with why.

The portfolio sums numerators and denominators across applications - a share of
all benchmark questions, never a mean of each application's share - over only
the applications `policy.applications_for` gives the person and Knowledge
allows them to open, each read as itself under `tenancy.scoped`.
"""

from dataclasses import asdict, dataclass

#: Ready under the source check: as `source_quality.verdict` rules.
READY_SCORE = 80
#: Applications the browser page reads at a time; the command reads them all.
MAX_APPLICATIONS = 50


@dataclass
class Measure:
    key: str
    label: str
    numerator: int | None
    denominator: int | None
    #: "share" (numerator of denominator), "count" or "yes/no".
    kind: str
    known: bool
    why_unknown: str = ""
    next_step: str = ""
    good_when: str = ""

    @property
    def share(self):
        if not self.known or not self.denominator:
            return None
        return round(self.numerator / self.denominator, 3)

    def as_dict(self):
        found = asdict(self)
        found["share"] = self.share
        return found


def ready(quality):
    """Whether a stored source check reads Ready; None when it was never checked."""
    checks = (quality or {}).get("checks")
    if not checks:
        return None
    points = sum(check.get("points", 0) for check in checks)
    earned = sum(check.get("earned", 0) for check in checks)
    score = round(100 * earned / points) if points else 0
    return score >= READY_SCORE and not any(check.get("state") == "missing" for check in checks)


def measures(app, viewer, role):
    """Each measure of one application, as this person may see it."""
    from .graphs import fingerprint
    from .models import BenchmarkRun, GraphRevision, KnowledgeEntry, LearningCandidate

    entries = KnowledgeEntry.objects.filter(application=app, active=True)
    visible = entries.visible_to(viewer)
    shown = list(visible.only("id", "sensitivity", "quality"))
    checked = [ready(entry.quality) for entry in shown]
    judged = [value for value in checked if value is not None]
    restricted = sum(1 for entry in shown if entry.sensitivity == "restricted")
    published = (
        GraphRevision.objects.filter(application=app, published_at__isnull=False)
        .order_by("-number")
        .only("id", "number", "fingerprint")
        .first()
    )
    run = (
        BenchmarkRun.objects.filter(application=app, revision=published)
        .order_by("-created_at")
        .first()
        if published
        else None
    )
    found = [
        Measure(
            "sources",
            "Sources you can read",
            len(shown),
            None,
            "count",
            True,
            next_step="Add documents or connect a source" if not shown else "",
            good_when="More than none",
        ),
        Measure(
            "ready",
            "Documents whose source check reads Ready",
            sum(judged),
            len(judged),
            "share",
            bool(judged),
            why_unknown="" if judged else "No document has been checked yet",
            next_step="Open Check sources and fix what it names",
            good_when="All of them",
        ),
        Measure(
            "answerable",
            "Sources AI may read (not restricted)",
            len(shown) - restricted,
            len(shown),
            "share",
            bool(shown),
            why_unknown="" if shown else "No sources",
            good_when="As many as your policy allows",
        ),
        Measure(
            "published",
            "A version is published and answers",
            int(bool(published)),
            1,
            "yes/no",
            True,
            next_step="" if published else "Build and publish a version",
            good_when="Yes",
        ),
        Measure(
            "current",
            "The published version is built from today's sources",
            int(bool(published) and published.fingerprint == fingerprint(app.pk)),
            1,
            "yes/no",
            bool(published),
            why_unknown="" if published else "Nothing is published",
            next_step="Publish the newest checked version",
            good_when="Yes",
        ),
    ]
    if run is None:
        found.append(
            Measure(
                "found",
                "Benchmark questions whose source is found",
                None,
                None,
                "share",
                False,
                why_unknown=(
                    "No benchmark questions scored on the published version"
                    if published
                    else "Nothing is published"
                ),
                next_step="Add benchmark questions in Knowledge → Quality",
                good_when="All of them",
            )
        )
    else:
        found.append(
            Measure(
                "found",
                "Benchmark questions whose source is found",
                run.found,
                run.questions,
                "share",
                run.questions > 0,
                why_unknown="" if run.questions else "The benchmark has no questions",
                good_when="All of them",
            )
        )
        found.append(
            Measure(
                "top_three",
                "…and among the first three",
                run.top_three,
                run.questions,
                "share",
                run.questions > 0,
                good_when="All of them",
            )
        )
    if role in ("owner", "contributor"):
        waiting = LearningCandidate.objects.filter(
            application=app, kind__in=("gap", "wrong"), state="open"
        ).count()
        found.append(
            Measure(
                "gaps",
                "Unanswered or wrong answers waiting for a decision",
                waiting,
                None,
                "count",
                True,
                next_step="Decide them in Knowledge → Learned" if waiting else "",
                good_when="None",
            )
        )
    else:
        found.append(
            Measure(
                "gaps",
                "Unanswered or wrong answers waiting for a decision",
                None,
                None,
                "count",
                False,
                why_unknown="Learned questions are shown to owners and contributors",
                good_when="None",
            )
        )
    return found


def health(app, viewer, role):
    """One application's measures. Call it only after `workbench.access`."""
    found = measures(app, viewer, role)
    return {
        "application": str(app.pk),
        "name": app.name,
        "measures": [measure.as_dict() for measure in found],
        "known": sum(1 for measure in found if measure.known),
        "total": len(found),
    }


def portfolio(user, limit=None):
    """Every application this person may open Knowledge in, and their sums.

    With `limit`, the first that many by name, and how many were left out: the
    sums are over the ones read, which the page says."""
    from django.core.exceptions import PermissionDenied
    from django.http import Http404

    from . import tenancy
    from .policy import applications_for
    from .services import FeatureOff, feature_enabled, prime_features
    from .workbench import access

    candidates = list(applications_for(user).order_by("name", "pk"))
    if limit is not None:
        # Which have Knowledge on, read for all at once; `access` below still
        # decides each one that is opened.
        prime_features(candidates)
        candidates = [app for app in candidates if feature_enabled("knowledge", app)]
    left_out = 0 if limit is None else max(0, len(candidates) - limit)
    rows = []
    for candidate in candidates[:limit]:
        try:
            app, grant = access(user, candidate.pk, "knowledge")
        except (Http404, PermissionDenied, FeatureOff):
            continue  # not part of this person's portfolio
        with tenancy.scoped(app.pk):
            rows.append(health(app, user, grant.role))

    def total(key, part):
        values = [
            m[part] for row in rows for m in row["measures"] if m["key"] == key and m["known"]
        ]
        return sum(values) if values else None

    def known_in(key):
        return sum(1 for row in rows for m in row["measures"] if m["key"] == key and m["known"])

    sums = {}
    for key in ("ready", "answerable", "found", "top_three"):
        numerator, denominator = total(key, "numerator"), total(key, "denominator")
        sums[key] = {
            "numerator": numerator,
            "denominator": denominator,
            "share": round(numerator / denominator, 3) if denominator else None,
            "applications_known": known_in(key),
        }
    sums["sources"] = {"total": total("sources", "numerator")}
    sums["published"] = {"applications": total("published", "numerator"), "of": len(rows)}
    found = {"applications": len(rows), "sums": sums, "rows": rows}
    return found if limit is None else {**found, "left_out": left_out}
