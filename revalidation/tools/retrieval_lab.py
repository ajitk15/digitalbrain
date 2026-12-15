"""Ranking variants of graph answers, compared on questions nobody tuned them to.

    .venv/Scripts/python.exe revalidation/tools/retrieval_lab.py [--out file.json]

The benchmark has sixteen questions: enough to notice a regression, too few to
choose a ranking by. So this makes *known-item* questions from the scorecard's
own workspace by rule: a source is picked, some of its words are sampled, and the
right answer is that source. Three kinds, since people ask all three ways:

- **line**: words of one line (a fact as it is written);
- **passage**: words from across one passage (a fact described over a paragraph);
- **source**: words from across the whole document (what it is about).

References (BR-05) and the title's own words are left out: either would give the
answer away. Sources are split in half by a hash of their title before anything
is asked. A variant is chosen on the development half alone; the held-out half
and the benchmark's sixteen are then read once. Words sampled from a document
are not a person's question, so this ranks variants - it is not a quality figure
(tracker F3 stays open). No model is called and nothing real is read or written.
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
KINDS = {"line": 5, "passage": 5, "source": 6}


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
        lines = [x for x in entry.content.splitlines() if len(words_of(x, banned)) >= 7]
        passages = [t for _, _, t in windows(entry.content) if len(words_of(t, banned)) >= 10]
        whole = words_of(entry.content, banned)
        for kind, size in KINDS.items():
            pool = {"line": lines, "passage": passages, "source": [entry.content]}[kind]
            if not pool or len(whole) < 15:
                continue
            for number in range(PER_KIND):
                rng = seeded(entry.title, kind, number)
                found = words_of(rng.choice(pool), banned)
                asked.append({
                    "question": " ".join(rng.sample(found, min(size, len(found)))),
                    "id": str(entry.pk), "kind": kind, "split": split_of(entry.title),
                })
    return asked


def figures(ranks):
    return {
        "asked": len(ranks),
        "found": sum(1 for r in ranks if r),
        "top3": sum(1 for r in ranks if r and r <= 3),
        "mrr": round(sum(1 / r for r in ranks if r) / len(ranks), 3) if ranks else 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out")
    options = parser.parse_args()
    import django

    django.setup()
    from unittest.mock import patch

    from platform_core import graph_ai, scorecard
    from platform_core.models import KnowledgeEntry

    report = {}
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
        made = questions([e for e in entries.values() if e.active])

        def ask(question, **kwargs):
            cited = graph_ai.citations_from(
                ws.app.pk, revision.data, revision.number, question, ready, viewer=owner, **kwargs
            )
            return list(dict.fromkeys(c["id"] for c in cited))

        for name, placed in VARIANTS.items():
            placing = graph_ai.passage_order if placed else lambda *asked: []
            with patch.object(graph_ai, "passage_order", placing):
                rows = [
                    {**q, "rank": next(
                        (n for n, i in enumerate(ask(q["question"]), 1) if i == q["id"]), None
                    )}
                    for q in made
                ]
                report[name] = {
                    split: {
                        kind: figures([
                            r["rank"] for r in rows
                            if r["split"] == split and kind in (r["kind"], "all")
                        ] if kind != "all" else [
                            r["rank"] for r in rows if r["split"] == split
                        ])
                        for kind in (*KINDS, "all")
                    }
                    for split in ("dev", "heldout")
                }
                report[name]["benchmark"] = figures([
                    scorecard.ranks(ask(q["question"]), q["expected"], entries) for q in bench
                ])
                report[name]["benchmark_ranks"] = [
                    scorecard.ranks(ask(q["question"]), q["expected"], entries) for q in bench
                ]
                report[name]["seeded_recall"] = scorecard.agentic(ws, revision)[0]
    for name, found in report.items():
        print(f"\n{name}")
        for split in ("dev", "heldout"):
            print("  ", split, " ".join(
                f"{kind}={f['found']}/{f['asked']} top3={f['top3']} mrr={f['mrr']}"
                for kind, f in found[split].items()
            ))
        print("   benchmark", found["benchmark"], found["benchmark_ranks"], found["seeded_recall"])
    if options.out:
        Path(options.out).write_text(json.dumps(report, indent=1), encoding="utf-8", newline="\n")


#: Whether a source is placed by its best passage as well as its best relationship.
VARIANTS = {"relationships only": False, "relationships and passages": True}


if __name__ == "__main__":
    main()
