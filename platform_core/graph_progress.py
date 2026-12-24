"""How far a graph run has got: figures the run writes, and how its card reads them.

Nothing here is estimated. A provider call is one opaque block, but a run makes one
call a passage and knows how many it has to make, so what is shown is what was
counted: passages read, of those this run reads. The row holds numbers and a step's
key only (`KnowledgeGraph.progress`) - never a source's title, which somebody who may
open this page may not be allowed to read.
"""

from django.utils import timezone

#: Each step of a run, in order: its key, its name, and when it is taken.
READ, EXTRACT, EMBED, SAVE = "read", "extract", "embed", "save"
LABELS = {
    READ: "Read sources",
    EXTRACT: "Extract relationships",
    EMBED: "Embed for search",
    SAVE: "Save version",
}


def write(run, step, **figures):
    """Keep where a run is. `run` is the run's own claim (`graphs.rebuild`), so one
    that a person stopped, or that another worker took over, writes nothing."""
    run.update(progress={"step": step, **figures}, updated_at=timezone.now())


def steps_for(run):
    """The steps this run takes. One with no model neither extracts nor embeds."""
    from .embeddings import configuration

    if not run.requested_model:
        return [READ, SAVE]
    embeds = configuration(run.application_id) is not None
    return [READ, EXTRACT, *([EMBED] if embeds else []), SAVE]


def card(run, counted=True):
    """What the run card draws, for a run in flight.

    `counted` is False for somebody some sources are hidden from: the figures count
    passages of every source, and a version's size is told only as the reader's own.
    """
    kept = run.progress if isinstance(run.progress, dict) else {}
    queued = run.status == "queued"
    keys = steps_for(run)
    # A claim clears the figures, and a queued row may still hold the last run's.
    step = None if queued else kept.get("step", READ)
    if step not in keys:
        step = None if queued else READ
    at = -1 if step is None else keys.index(step)
    steps = [
        {
            "key": key,
            "label": LABELS[key],
            "state": "done" if index < at else "active" if index == at else "todo",
        }
        for index, key in enumerate(keys)
    ]
    figures = None
    total = kept.get("to_read") or 0
    if counted and not queued and total and at >= keys.index(EXTRACT if EXTRACT in keys else SAVE):
        read = min(kept.get("read") or 0, total)
        figures = {
            "read": read,
            "total": total,
            "percent": read * 100 // total,
            "found": kept.get("found") or 0,
            "reused": kept.get("reused") or 0,
            "later": kept.get("later") or 0,
            # The last call has answered and the run has not moved on yet.
            "reading": read + 1 if step == EXTRACT and read < total else 0,
        }
    return {
        "queued": queued,
        "steps": steps,
        "number": at + 1,
        "of": len(keys),
        "label": LABELS[step] if step else "Waiting to start",
        "figures": figures,
    }
