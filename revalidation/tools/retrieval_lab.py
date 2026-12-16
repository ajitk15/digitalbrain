"""Ranking variants of graph answers, compared on questions nobody tuned them to.

    .venv/Scripts/python.exe revalidation/tools/retrieval_lab.py [--heldout] [--out file.json]

The benchmark has sixteen questions: enough to notice a regression, too few to
choose a ranking by. So this makes *known-item* questions from the scorecard's
own workspace by rule: a source is picked, some of its words are sampled, and the
right answer is that source. Several kinds, since people ask in several ways:

- **line**: words of one line (a fact as it is written);
- **passage**: words from across one passage (a fact described over a paragraph);
- **source**: words from across the whole document (what it is about);
- **open line**, **open passage**: the first two, with the title's words left in
  where the text says them, as people do not avoid them;
- **phrase**: neighbouring words of one line, in order;
- **topic**: two words of the title with three of one passage.

References (BR-05) are left out, and the title's own words from the first three:
either would give the answer away. A variant that counts titles is judged unfairly
by those three and too kindly by *topic*, so all are read together. Sources are
split in half by a hash of their title before anything is asked. A variant is
chosen on the development half alone, which is all this prints; `--heldout` asks
the other half, once, of what was chosen. The benchmark's sixteen are a guard
shown with both: a variant that ranks one of them lower is not taken. They have
been read many times, so they are no independent proof of anything.

Words sampled from a document are not a person's question, so this ranks variants
- it is not a quality figure (tracker F3 stays open). No model is called and
nothing real is read or written.
"""

import argparse
import hashlib
import json
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "digitalbrain.settings")

PER_KIND = 4
KINDS = {
    "line": 5, "passage": 5, "source": 6, "open line": 5, "open passage": 5, "phrase": 4,
    "topic": 3,
}


#: What each kind is sampled from, where that is not its own name.
KIND_OF = {"open line": "line", "open passage": "passage", "phrase": "line", "topic": "passage"}
OPEN = ("open line", "open passage", "phrase")
#: The fewest words a text must hold for a question to be made from it.
LEAST = {"line": 7, "passage": 10, "source": 15}


def seeded(*parts):
    return random.Random(hashlib.sha256("|".join(map(str, parts)).encode()).digest())


def split_of(title):
    return "heldout" if hashlib.sha256(title.encode()).digest()[0] % 2 else "dev"


def words_of(text, banned):
    from platform_core.ranking import term, words

    return [w for w in dict.fromkeys(words(text)) if term(w) not in banned and not w.isdigit()]


def questions(entries):
    from platform_core.chunks import windows
    from platform_core.ranking import term, words

    asked = []
    for entry in sorted(entries, key=lambda e: e.title):
        banned = {term(w) for w in words(entry.title)}
        whole = words_of(entry.content, banned)
        if len(whole) < 15:
            continue
        named = [w for w in dict.fromkeys(words(entry.title)) if not w.isdigit()]
        texts = {"line": entry.content.splitlines(), "source": [entry.content]}
        texts["passage"] = [text for _, _, text in windows(entry.content)]
        for kind, size in KINDS.items():
            part, left_out = KIND_OF.get(kind, kind), set() if kind in OPEN else banned
            pool = [t for t in texts[part] if len(words_of(t, left_out)) >= LEAST[part]]
            for number in range(PER_KIND if pool else 0):
                rng = seeded(entry.title, kind, number)
                text = rng.choice(pool)
                if kind == "phrase":
                    said = words(text)
                    start = rng.randrange(max(1, len(said) - size))
                    chosen = said[start : start + size]
                else:
                    found = words_of(text, left_out)
                    chosen = rng.sample(found, min(size, len(found)))
                if kind == "topic":
                    chosen = rng.sample(named, min(2, len(named))) + chosen
                asked.append({
                    "question": " ".join(chosen),
                    "id": str(entry.pk), "kind": kind, "split": split_of(entry.title),
                    "area": entry.title.split("/")[0] if "/" in entry.title else "tickets",
                })
    return asked


def figures(ranks):
    return {
        "asked": len(ranks),
        "found": sum(1 for r in ranks if r),
        "top3": sum(1 for r in ranks if r and r <= 3),
        "mrr": round(sum(1 / r for r in ranks if r) / len(ranks), 3) if ranks else 0,
    }


def against(pairs):
    """How many (rank, rank before) are better and worse; not cited is the worst."""
    last = 99
    return {
        "better": sum(1 for now, was in pairs if (now or last) < (was or last)),
        "worse": sum(1 for now, was in pairs if (now or last) > (was or last)),
        "out_of_top3": sum(1 for now, was in pairs if (was or last) <= 3 < (now or last)),
        "into_top3": sum(1 for now, was in pairs if (now or last) <= 3 < (was or last)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out")
    parser.add_argument("--heldout", action="store_true", help="only what was chosen, once")
    options = parser.parse_args()
    split = "heldout" if options.heldout else "dev"
    import django

    django.setup()
    from unittest.mock import patch

    from platform_core import graph_ai, scorecard
    from platform_core.models import KnowledgeEntry

    report, before = {}, None
    bench = json.loads(
        (scorecard.KIT / "benchmark-questions.json").read_text(encoding="utf-8")
    )
    with scorecard.throwaway_database(), patch(
        "platform_core.embeddings.configuration", return_value=None
    ):
        ws = scorecard.workspace()
        revision = scorecard.publish(ws.app)
        ready = graph_ai.prepare(revision.data)
        owner = ws.people["owner"]
        entries = {str(e.pk): e for e in KnowledgeEntry.objects.filter(application=ws.app)}
        made = [
            q for q in questions([e for e in entries.values() if e.active]) if q["split"] == split
        ]

        def ask(question, **kwargs):
            cited = graph_ai.citations_from(
                ws.app.pk, revision.data, revision.number, question, ready, viewer=owner, **kwargs
            )
            return list(dict.fromkeys(c["id"] for c in cited))

        for name, weights in VARIANTS.items():
            if options.heldout and name not in READ_ONCE:
                continue
            whole, titled = weights or (0, 0)
            placing = graph_ai.passage_order if weights else lambda *asked: {}
            with (
                patch.object(graph_ai, "passage_order", placing),
                patch.object(graph_ai, "WHOLE_WEIGHT", whole),
                patch.object(graph_ai, "TITLE_WEIGHT", titled),
            ):
                got = []
                for q in made:
                    ids = ask(q["question"])
                    got.append(ids.index(q["id"]) + 1 if q["id"] in ids else None)
                before = got if name == BEFORE else before
                kinds, areas = {}, {}
                for q, rank, was in zip(made, got, before or got, strict=True):
                    kinds.setdefault(q["kind"], []).append(rank)
                    areas.setdefault(q["area"], []).append((rank, was))
                bench_ranks = [
                    scorecard.ranks(ask(q["question"]), q["expected"], entries) for q in bench
                ]
                report[name] = {
                    "weights": {"whole": whole, "title": titled} if weights else None,
                    split: {kind: figures(found) for kind, found in kinds.items()}
                    | {"all": figures(got)},
                    "by_area": {area: figures([rank for rank, _ in found]) | against(found)
                                for area, found in sorted(areas.items())},
                    "against_run_5": against(list(zip(got, before or got, strict=True))),
                    "benchmark": figures(bench_ranks),
                    "benchmark_ranks": bench_ranks,
                    "seeded_recall": scorecard.agentic(ws, revision)[0],
                }
    for name, found in report.items():
        print(f"\n{name}")
        print("  ", split, " ".join(
            f"{kind}={f['found']}/{f['asked']} top3={f['top3']} mrr={f['mrr']}"
            for kind, f in found[split].items()
        ))
        print("   against Run 5", found["against_run_5"])
        print("   benchmark", found["benchmark"], found["benchmark_ranks"], found["seeded_recall"])
    if options.out:
        Path(options.out).write_text(json.dumps(report, indent=1), encoding="utf-8", newline="\n")


#: What a source's passages together and its title count for beside its best
#: passage (`graph_ai.WHOLE_WEIGHT`, `TITLE_WEIGHT`); None is relationships alone.
BEFORE, CHOSEN = "best passage (Run 5)", "whole 1.5, title 0.25 (chosen)"
READ_ONCE = (BEFORE, CHOSEN)
VARIANTS = {BEFORE: (0, 0), "relationships only": None, CHOSEN: (1.5, 0.25)} | {
    f"whole {whole}, title {title}": (whole, title)
    for whole in (0, 1, 1.5, 2)
    for title in (0, 0.15, 0.25, 0.35, 0.5)
    if (whole, title) not in ((0, 0), (1.5, 0.25))
}


if __name__ == "__main__":
    main()
