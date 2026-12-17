"""Ranking variants of graph answers, compared on questions nobody tuned them to.

    .venv/Scripts/python.exe revalidation/tools/retrieval_lab.py [--heldout] [--out file.json]
        [--each] [--sample NAME] [--gap] [--ideas]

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

`--each` keeps every question's rank under each variant, and where each thing a
source is placed by put the expected one (`placed`): what a figure hides, and how a
lower rank is explained. It names a question by its source, kind and number, never by
its words. A half read that way is no longer held out, so `--sample NAME` draws other
questions by the same rules. They are fresh questions about the same sources: a check
that a choice was not fitted to the first sample, and no more independent than that.

`--gap` asks another thing: how a source is placed as fewer of a question's words are
in it. Four words of one passage, then some of them swapped for words two or more
*other* sources say and this one does not - what a person does who says "rotated"
where the document says "replaced". Ordering by words cannot win those back.

`--ideas` tries what would win back the questions the chosen order ranks lower: the
best line counting for more, and the question's words standing side by side in the
text. On the development half only, like every choice.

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
#: Words in a question of `gaps`: what "How are API tokens issued and rotated?" has.
GAP = 4
#: The fewest words a text must hold for a question to be made from it.
LEAST = {"line": 7, "passage": 10, "source": 15}


def seeded(*parts):
    return random.Random(hashlib.sha256("|".join(map(str, parts)).encode()).digest())


def split_of(title):
    return "heldout" if hashlib.sha256(title.encode()).digest()[0] % 2 else "dev"


def words_of(text, banned):
    from platform_core.ranking import term, words

    return [w for w in dict.fromkeys(words(text)) if term(w) not in banned and not w.isdigit()]


def questions(entries, sample=""):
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
                rng = seeded(entry.title, kind, number, *([sample] if sample else []))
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
                    "name": f"{entry.title} | {kind} | {number}",
                    "area": entry.title.split("/")[0] if "/" in entry.title else "tickets",
                })
    return asked


def gaps(entries, sample=""):
    """Questions of `GAP` words, all of them the source's own, then fewer and fewer."""
    from platform_core.chunks import windows
    from platform_core.ranking import term, words

    held = {entry.pk: {term(w) for w in words(entry.content)} for entry in entries}
    said = {}
    for entry in entries:
        for word in words_of(entry.content, set()):
            said.setdefault(term(word), (word, set()))[1].add(entry.pk)
    asked = []
    for entry in sorted(entries, key=lambda e: e.title):
        banned = {term(w) for w in words(entry.title)}
        pool = [found for _, _, text in windows(entry.content)
                if len(found := words_of(text, banned)) >= LEAST["passage"]]
        others = sorted(
            word for key, (word, where) in said.items()
            if key not in held[entry.pk] | banned and len(where) >= 2
        )
        for number in range(PER_KIND * 2 if pool and others else 0):
            rng = seeded(entry.title, "gap", number, sample)
            own, strange = rng.sample(rng.choice(pool), GAP), rng.sample(others, GAP)
            for kept in range(GAP, 0, -1):
                asked.append({
                    "question": " ".join(own[:kept] + strange[kept:]),
                    "id": str(entry.pk), "kind": f"{kept} of {GAP} words its own",
                    "split": split_of(entry.title), "area": "gap",
                    "name": f"{entry.title} | {kept} of {GAP} | {number}",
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


def idea(line, pairs):
    """The chosen order with the best line counting `line` times, and `pairs` for the share
    of the question's neighbouring words that stand side by side in the source too."""
    from platform_core import graph_ai
    from platform_core.ranking import term, words

    chosen, beside = graph_ai.passage_order, {}

    def neighbours(text):
        said = [term(word) for word in words(text)]
        return set(zip(said, said[1:], strict=False))

    def order(question, sources, active, matched):
        scores, asked = chosen(question, sources, active, matched), neighbours(question)
        for key in list(scores):
            if pairs and asked:
                held = beside.setdefault(key, neighbours(active[key].content))
                scores[key] += pairs * len(asked & held) / len(asked) * graph_ai.place(1)
            scores[key] /= line
        return scores

    return order


def offered(app, question, live, active):
    """Run 9's order, kept to compare with: the passages the database's own search offers,
    each source placed by its best and (1.5) by all of them together, and by its title."""
    from collections import Counter

    from platform_core import chunks, graph_ai
    from platform_core.ranking import BM25, query_terms
    from platform_core.workbench import chunk_counts

    query = query_terms(question)
    if not query:
        return {}
    rows = list(chunks.matching(chunks.searchable(app).filter(entry_id__in=live), question))
    passages, together = [chunk_counts(row) for row in rows], {}
    for row, (counts, length) in zip(rows, passages, strict=True):
        held, size = together.get(row.entry_id, (Counter(), 0))
        held.update({term: counts[term] for term in query if term in counts})
        together[row.entry_id] = held, size + length
    best = dict.fromkeys(
        rows[at].entry_id for _, at in BM25(counts=passages).rank_covering(query))
    whole = [list(together)[at] for _, at in BM25(counts=together.values()).rank_covering(query)]
    scores = Counter()
    for order, weight in ((best, 1), (whole, 1.5)):
        for rank, pk in enumerate(order, 1):
            scores[str(pk)] += weight * graph_ai.place(rank)
    titles = {key: entry.title for key, entry in active.items() if entry.pk in live}
    for key, share in graph_ai.named(question, titles).items():
        scores[key] += 0.25 * share * graph_ai.place(1)
    return scores


def placed(expected, question, sources, active, matched):
    """The place each signal alone gives the expected source, in numbers only.

    `relationship` is its best line's; `passage`, `whole` and `about` are what
    `graph_ai.passage_order` adds up; `title` is the share of the question its title
    holds; `holds` is how many of the question's `terms` its text holds at all.
    """
    from platform_core import graph_ai
    from platform_core.ranking import BM25, query_terms
    from platform_core.workbench import passage_counts, whole_counts

    query = query_terms(question)
    live = [active[key] for key in matched[: graph_ai.MAX_PLACED]
            if key in active and sources.get(key) == active[key].digest]
    found = {"terms": len(query), "sources_matched": len(live),
             "relationship": matched.index(expected) + 1 if expected in matched else None}
    if expected not in {str(entry.pk) for entry in live}:
        return found
    passages = [(str(e.pk), counted) for e in live for counted in passage_counts(e)]
    whole = BM25(counts=[whole_counts(e) for e in live])
    best = BM25(counts=[counted for _, counted in passages]).rank_covering(query)
    orders = {
        "passage": list(dict.fromkeys(passages[at][0] for _, at in best)),
        "whole": [str(live[at].pk) for _, at in whole.rank_covering(query)],
        "about": [str(live[at].pk) for _, at in whole.about(query)],
    }
    titles = {k: e.title for k, e in active.items() if sources.get(k) == e.digest}
    counts, length = whole_counts(active[expected])
    return found | {
        name: order.index(expected) + 1 if expected in order else None
        for name, order in orders.items()
    } | {
        "title": round(graph_ai.named(question, titles).get(expected, 0), 2),
        "holds": sum(1 for term in query if term in counts), "words": length,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--each", action="store_true", help="keep every question's rank")
    parser.add_argument("--sample", default="", help="name another draw of questions")
    parser.add_argument("--gap", action="store_true", help="words the source does not say")
    parser.add_argument("--ideas", action="store_true", help="two ideas, development only")
    parser.add_argument("--out")
    parser.add_argument("--heldout", action="store_true", help="only what was chosen, once")
    options = parser.parse_args()
    if options.ideas and options.heldout:
        parser.error("An idea is judged on the development half.")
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
            q for q in (gaps if options.gap else questions)(
                [e for e in entries.values() if e.active], options.sample)
            if q["split"] == split
        ]
        each = {q["name"]: {} for q in made}

        def ask(question, **kwargs):
            cited = graph_ai.citations_from(
                ws.app.pk, revision.data, revision.number, question, ready, viewer=owner, **kwargs
            )
            return list(dict.fromkeys(c["id"] for c in cited))

        def run_9(question, sources, active, matched):
            """The order before this one: whatever passages the database offered."""
            if not (live := {e.pk for k, e in active.items() if sources.get(k) == e.digest}):
                return {}
            return offered(ws.app, question, live, active)

        tried = {name: VARIANTS[name] for name in READ_ONCE} | IDEAS if options.ideas else VARIANTS
        for name, weights in tried.items():
            if (options.heldout or options.gap) and name not in READ_ONCE:
                continue
            placing = idea(**weights) if isinstance(weights, dict) else {
                "none": lambda *asked: {}, "run 9": run_9}.get(weights, graph_ai.passage_order)
            whole, about, titled = weights if isinstance(weights, tuple) else (1, 1, 0.25)
            with (
                patch.object(graph_ai, "passage_order", placing),
                patch.object(graph_ai, "WHOLE_WEIGHT", whole),
                patch.object(graph_ai, "ABOUT_WEIGHT", about),
                patch.object(graph_ai, "TITLE_WEIGHT", titled),
            ):
                got = []
                for q in made:
                    ids = ask(q["question"])
                    got.append(ids.index(q["id"]) + 1 if q["id"] in ids else None)
                    each[q["name"]][name] = got[-1]
                before = got if name == BEFORE else before
                kinds, areas = {}, {}
                for q, rank, was in zip(made, got, before or got, strict=True):
                    kinds.setdefault(q["kind"], []).append(rank)
                    areas.setdefault(q["area"], []).append((rank, was))
                bench_ranks = [
                    scorecard.ranks(ask(q["question"]), q["expected"], entries) for q in bench
                ]
                report[name] = {
                    "weights": {"whole": whole, "about": about, "title": titled}
                    if isinstance(weights, tuple) else weights,
                    split: {kind: figures(found) for kind, found in kinds.items()}
                    | {"all": figures(got)},
                    "by_area": {area: figures([rank for rank, _ in found]) | against(found)
                                for area, found in sorted(areas.items())},
                    "against_run_9": against(list(zip(got, before or got, strict=True))),
                    "benchmark": figures(bench_ranks),
                    "benchmark_ranks": bench_ranks,
                    "seeded_recall": scorecard.agentic(ws, revision)[0],
                }
        if options.each:
            for q in made:
                if len(set(each[q["name"]].values())) > 1:
                    seen = {}

                    def signals(*asked, seen=seen, expected=q["id"]):
                        seen.update(placed(expected, *asked))
                        return {}

                    with patch.object(graph_ai, "passage_order", signals):
                        ask(q["question"])
                    each[q["name"]]["placed"] = seen
    for name, found in report.items():
        print(f"\n{name}")
        print("  ", split, " ".join(
            f"{kind}={f['found']}/{f['asked']} top3={f['top3']} mrr={f['mrr']}"
            for kind, f in found[split].items()
        ))
        print("   against Run 9", found["against_run_9"])
        print("   benchmark", found["benchmark"], found["benchmark_ranks"], found["seeded_recall"])
    if options.out:
        kept = {"split": split, "sample": options.sample or "first", "variants": report}
        Path(options.out).write_text(
            json.dumps(kept | {"each": each} if options.each else report, indent=1),
            encoding="utf-8", newline="\n",
        )


#: What the whole of a source, how much of it is about the question, and its title count
#: for beside its best passage (`graph_ai.WHOLE_WEIGHT`, `ABOUT_WEIGHT`, `TITLE_WEIGHT`).
BEFORE, CHOSEN = "Run 9", "whole 1, about 1, title 0.25 (chosen)"
READ_ONCE = (BEFORE, CHOSEN)
IDEAS = {
    f"line {line}, side by side {pairs}": {"line": line, "pairs": pairs}
    for line, pairs in ((1.5, 0), (2, 0), (3, 0), (1, 0.25), (1, 0.5), (1, 1), (1.5, 0.5))
}
VARIANTS = {BEFORE: "run 9", "relationships only": "none", CHOSEN: (1, 1, 0.25)} | {
    f"whole {whole}, about {about}, title {title}": (whole, about, title)
    for whole in (0, 0.5, 1, 1.5)
    for about in (0, 0.5, 1, 1.5)
    for title in (0.15, 0.25, 0.35)
    if (whole, about, title) != (1, 1, 0.25)
}


if __name__ == "__main__":
    main()
