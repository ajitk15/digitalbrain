"""When a graph database would start to pay off: an early warning, read from rows.

An architecture review suggested Neo4j or similar for larger graphs (PS-02).
The platform keeps graphs in PostgreSQL on purpose (`graph_store`): one
database keeps tenant row security, backups, transactions and the audit trail
together, retrieval walks at most two typed hops, and the scorecard holds
answers from rows identical to answers from memory. A graph store earns its
place only when one of these turns true, so this measures each and says which:

- **Size** - the relationships in the largest application's newest recorded
  version (`GraphElement` edges still open), against `MAX_RELATIONSHIPS`.
- **Speed** - how long the graph part of an answer takes on that largest graph
  (`RowsGraph.ranked` and the walk, no verification, no model), at the 95th
  percentile over its own benchmark questions, against `MAX_QUERY_MS`.
- **Vectors** - search embeddings stored for the largest application. Searched
  in memory (`embeddings.passage_matrix`), the limit is `MAX_VECTORS`, where
  each process's matrix is the cost; where pgvector's index answers
  (`vector_index`) it is `MAX_INDEXED_VECTORS`, where one HNSW index past
  memory is.
- **Depth** - the hops retrieval may walk (`graph_ai.MAX_HOPS`), against
  `MAX_HOPS`: a decision to walk further is a decision to revisit the store.

Each reads "watch" from `WATCH_SHARE` of its limit and "revisit" at it. The
fourth trigger the review named - one graph across applications - does not
exist by design (each graph is one application's, under row security), so it
is stated, not measured. Counts and times only: no application is named, and
nothing here changes a setting. Administration → Operations shows it,
Overview lists a trigger crossed, `manage.py graph_scale --check` fails on one,
and the scorecard holds CarePath to none.
"""

import math
import threading
import time
from dataclasses import dataclass, field

from django.db.models import Count, Max
from django.utils import timezone

#: Where each trigger says to run the PS-02 spike (Apache AGE inside
#: PostgreSQL first, then Neo4j, compared on the scorecard's graph questions).
MAX_RELATIONSHIPS = 1_000_000
MAX_QUERY_MS = 200.0
MAX_HOPS = 2
#: 200,000 vectors of 512 float32 is 400 MB a process: where pgvector earns it.
MAX_VECTORS = 200_000
#: Where one HNSW index of 512-dimension vectors no longer fits in a modest
#: server's memory (about 2 KB a vector with its graph): shard or move then.
MAX_INDEXED_VECTORS = 5_000_000
#: From this share of a limit a trigger reads "watch".
WATCH_SHARE = 0.5
#: Benchmark questions timed on the largest graph, at most.
PROBE_QUESTIONS = 12
#: A probe is a few graph queries; the console reuses one for this long.
CACHE_SECONDS = 600

OK, WATCH, REVISIT = "ok", "watch", "revisit"


@dataclass(frozen=True)
class Trigger:
    key: str
    label: str
    value: object  # a number, or None when it could not be measured
    limit: float
    unit: str
    note: str = ""

    @property
    def state(self):
        if self.value is None:
            return OK
        if self.value > self.limit or (self.key != "depth" and self.value >= self.limit):
            return REVISIT
        if self.key != "depth" and self.value >= self.limit * WATCH_SHARE:
            return WATCH
        return OK


@dataclass
class Report:
    graphs: int
    largest: int
    triggers: list = field(default_factory=list)
    measured_at: object = None

    @property
    def crossed(self):
        return [t for t in self.triggers if t.state == REVISIT]

    @property
    def state(self):
        states = {t.state for t in self.triggers}
        return REVISIT if REVISIT in states else WATCH if WATCH in states else OK

    @property
    def verdict(self):
        if self.state == REVISIT:
            return (
                "A graph database may now pay off: run the PS-02 spike (Apache AGE inside "
                "PostgreSQL, then Neo4j) and compare them on the scorecard's graph questions."
            )
        if self.state == WATCH:
            return "Past half of a limit: no change needed yet, but keep an eye on it."
        return "PostgreSQL rows are well within every limit: no graph database is needed."


def sizes():
    """{application id: relationships in its newest recorded version}, largest first."""
    from .models import GraphElement

    rows = (
        GraphElement.objects.filter(element="edges", last_number__isnull=True)
        .values("application_id")
        .annotate(relationships=Count("id"))
        .order_by("-relationships")
    )
    return {row["application_id"]: row["relationships"] for row in rows}


def vectors():
    """Stored embeddings in the application that holds the most."""
    from .models import Embedding

    row = (
        Embedding.objects.values("application_id")
        .annotate(count=Count("id"))
        .order_by("-count")
        .first()
    )
    return row["count"] if row else 0


def vector_trigger():
    from .vector_index import indexed

    if indexed():
        return Trigger(
            "vectors",
            "Search embeddings in the largest application",
            vectors(),
            MAX_INDEXED_VECTORS,
            "",
            "indexed by pgvector (HNSW) in PostgreSQL",
        )
    return Trigger(
        "vectors",
        "Search embeddings in the largest application",
        vectors(),
        MAX_VECTORS,
        "",
        "searched in memory; past it, install pgvector and the index is made on deploy",
    )


def percentile(values, share=0.95):
    """The nearest-rank percentile: of twelve timings, the slowest but none."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def probe(app_id, questions=None):
    """(95th-percentile milliseconds, questions timed) for the graph part of an
    answer on this application's newest recorded version, or (None, 0)."""
    from .graph_store import RowsGraph
    from .models import BenchmarkQuestion, GraphRevision

    latest = GraphRevision.objects.filter(application_id=app_id, stored=True).aggregate(
        number=Max("number")
    )["number"]
    if latest is None:
        return None, 0
    revision = (
        GraphRevision.objects.filter(application_id=app_id, number=latest).defer("data").get()
    )
    if questions is None:
        questions = list(
            BenchmarkQuestion.objects.filter(application_id=app_id)
            .order_by("question")
            .values_list("question", flat=True)[:PROBE_QUESTIONS]
        )
    timings = []
    for question in questions[:PROBE_QUESTIONS]:
        graph = RowsGraph(revision)
        started = time.perf_counter()
        graph.walk(graph.ranked(question))
        timings.append((time.perf_counter() - started) * 1000)
    found = percentile(timings)
    return (round(found, 1) if found is not None else None), len(timings)


def measure(app_id=None, questions=None):
    """The report: every graph's size, and the largest graph (or `app_id`) probed."""
    from .graph_ai import MAX_HOPS as hops

    found = sizes()
    target = app_id or next(iter(found), None)
    largest = found.get(target, 0) if target else 0
    timed, asked = probe(target, questions) if target else (None, 0)
    triggers = [
        Trigger(
            "size",
            "Relationships in the largest graph",
            largest,
            MAX_RELATIONSHIPS,
            "",
        ),
        Trigger(
            "speed",
            "Graph query time on the largest graph, 95th percentile",
            timed,
            MAX_QUERY_MS,
            "ms",
            f"over {asked} benchmark question{'s' if asked != 1 else ''}"
            if asked
            else "not measured: the largest graph has no benchmark questions",
        ),
        vector_trigger(),
        Trigger("depth", "Hops retrieval may walk", hops, MAX_HOPS, ""),
    ]
    return Report(len(found), largest, triggers, timezone.now())


_cached = {"at": 0.0, "report": None}
_lock = threading.Lock()


def report():
    """`measure()`, reused for `CACHE_SECONDS` in this process."""
    with _lock:
        if _cached["report"] is None or time.monotonic() - _cached["at"] > CACHE_SECONDS:
            _cached["report"], _cached["at"] = measure(), time.monotonic()
        return _cached["report"]
