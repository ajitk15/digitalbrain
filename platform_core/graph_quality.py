"""Structural health signals derived from a stored graph.

Pure functions over the graph dict: no database, no AI, no provider calls. Every
number here is recomputed from `data["nodes"]` / `data["edges"]` at render time,
so it works identically for the live graph and for any saved revision.

Two deliberate departures from the reference design this panel is modelled on:

* There is no "average confidence" score. This platform stores no per-edge
  confidence, and inventing one would contradict the standing rule against
  assigned-but-unmeasured quality numbers. What is reported instead is the
  evidence rate: the share of relationships that quote their source, which is a
  fact about the data rather than a judgement about it.
* Provenance bands are Extracted / Inferred / Unquoted, not the reference's
  Extracted / Inferred / Ambiguous / Unknown. The latter two would be permanently
  zero here and would imply a scoring system that does not exist. Note that
  "Inferred" is not a synonym for low quality: AI relationships are accepted only
  after their quote and both entity names are verified against the source.
"""

import logging
import re

logger = logging.getLogger(__name__)

#: Themes the Health panel lists; the rest are counted, not shown.
THEMES_SHOWN = 6
#: A cluster smaller than this is a stray pair, not a theme.
MIN_THEME = 3

#: An orphan share above this reads as a fragmented extraction.
ORPHAN_LIMIT = 15.0
#: Below this, the graph has no dominant connected body.
LARGEST_COMPONENT_FLOOR = 60.0


def _percent(part, whole):
    return round(100 * part / whole, 1) if whole else 0.0


def components(nodes, edges):
    """Connected-component count and the size of the largest, via union-find."""
    parent = {node["id"]: node["id"] for node in nodes}

    def find(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for edge in edges:
        left, right = edge.get("source"), edge.get("target")
        if left not in parent or right not in parent:
            continue
        a, b = find(left), find(right)
        if a != b:
            parent[a] = b

    sizes = {}
    for key in parent:
        root = find(key)
        sizes[root] = sizes.get(root, 0) + 1
    return len(sizes), (max(sizes.values()) if sizes else 0)


def cross_document_links(nodes, edges):
    """Nodes that genuinely join two or more documents.

    A node with no `knowledge_id` belongs to no one source: a value node, keyed on
    its field/value pair, a reference node (BR-05, keyed on the reference, made
    wherever a line names one), and an AI entity merged across sources. One
    reached from two documents' edges is a join between them.
    """
    owner = {node["id"]: node.get("knowledge_id") for node in nodes}
    reach = {}
    for edge in edges:
        source_document = edge.get("knowledge_id")
        if not source_document:
            continue
        for endpoint in (edge.get("source"), edge.get("target")):
            if endpoint in owner and not owner[endpoint]:
                reach.setdefault(endpoint, set()).add(source_document)
    return sum(1 for documents in reach.values() if len(documents) > 1)


def provenance_bands(edges):
    """How relationships are evidenced, in the three categories the data supports.

    Integer percentages are computed here rather than in the template because the
    stacked bar is sized by CSS classes: the Content-Security-Policy forbids inline
    style attributes, so a width cannot be interpolated into the markup.
    """
    inferred = sum(1 for edge in edges if edge.get("inferred"))
    unquoted = sum(1 for edge in edges if not edge.get("inferred") and not edge.get("evidence"))
    extracted = len(edges) - inferred - unquoted
    bands = {
        "extracted": extracted,
        "inferred": inferred,
        "unquoted": unquoted,
        "total": len(edges),
    }
    for name in ("extracted", "inferred", "unquoted"):
        bands[f"{name}_pct"] = int(round(_percent(bands[name], len(edges))))
    return bands


def document_share(data):
    """Each source's share of the graph, by nodes attributed to it.

    Labelled as a share of the graph rather than as coverage of the document: the
    stored quality report aggregates rows across all sources, so what fraction of
    one document made it into the graph is not recoverable from saved data.
    """
    titles = {str(source["id"]): source.get("title", "") for source in data.get("sources", [])}
    counts = {}
    for node in data.get("nodes", []):
        key = node.get("knowledge_id")
        if key:
            counts[key] = counts.get(key, 0) + 1
    total = sum(counts.values())
    rows = [
        {
            "id": key,
            "title": titles.get(key, "Removed source"),
            "nodes": value,
            "percent": _percent(value, total),
        }
        for key, value in counts.items()
    ]
    rows.sort(key=lambda row: row["nodes"], reverse=True)
    return rows


def communities(nodes, edges):
    """Leiden communities from Graphify, largest first: (graph, [(label, members)]).

    One partition for every place that shows themes - the Quality table and the
    canvas - so a theme is the same set of nodes, in the same position, on both.
    Graphify seeds its partitioner, so the answer is the same on every render.
    Each theme is named after its most-connected node, which is Graphify's own
    LLM-free labelling, so a name is always a real node label and never an
    invented summary. Clusters under `MIN_THEME` are stray pairs, not themes.
    """
    import networkx as nx
    from graphify.cluster import cluster, label_communities_by_hub

    graph = nx.Graph()
    for node in nodes:
        graph.add_node(node["id"], label=node.get("label", ""))
    for edge in edges:
        left, right = edge.get("source"), edge.get("target")
        if left in graph and right in graph and left != right:
            graph.add_edge(left, right)
    if not graph.number_of_edges():
        return graph, []
    found = {key: members for key, members in cluster(graph).items() if len(members) >= MIN_THEME}
    labels = label_communities_by_hub(graph, found)
    ordered = [(labels[key][:80], members) for key, members in found.items()]
    ordered.sort(key=lambda pair: (-len(pair[1]), pair[0]))
    return graph, ordered


def themes(nodes, edges):
    """What the graph is about, as clusters of densely linked nodes.

    Cohesion is the share of possible links inside the theme that exist; it
    describes the structure, not correctness.
    """
    from graphify.cluster import cohesion_score

    graph, found = communities(nodes, edges)
    owner = {node["id"]: node.get("knowledge_id") for node in nodes}
    total = graph.number_of_nodes()
    rows = [
        {
            "rank": rank,
            "label": label,
            "nodes": len(members),
            "percent": _percent(len(members), total),
            "documents": len({owner[m] for m in members if owner.get(m)}),
            "cohesion": round(100 * cohesion_score(graph, members)),
        }
        for rank, (label, members) in enumerate(found, start=1)
    ]
    # A theme inside one source says what the source chart already says; one
    # that spans sources is what joins them, so the Quality tab lists those.
    joining = [row for row in rows if row["documents"] > 1]
    return {
        "count": len(rows),
        "rows": rows[:THEMES_SHOWN],
        "joining": joining[:THEMES_SHOWN],
        "single": len(rows) - len(joining),
    }


def node_themes(data):
    """Each node's theme, for the canvas to colour, filter and group by.

    `membership` maps a node id to its theme's position in `themes`; a node in
    no theme is absent. The canvas colours the first `THEMES_SHOWN` - the same
    ones the Quality table lists - and folds the rest into "Other".
    """
    _, found = communities(data.get("nodes", []), data.get("edges", []))
    return {
        "themes": [{"label": label, "nodes": len(members)} for label, members in found],
        "membership": {
            member: index for index, (_, members) in enumerate(found) for member in members
        },
    }


def health_report(data, quality):
    """Structural signals for the Health panel.

    `quality` is the report saved with the graph; its counts are reused rather
    than recomputed wherever they exist, so this panel can never contradict the
    warnings shown beside it.
    """
    nodes = data.get("nodes", [])
    edges = data.get("edges", [])
    node_count = quality.get("nodes") or len(nodes)
    edge_count = quality.get("edges") or len(edges)
    orphans = quality.get("isolated_nodes")
    if orphans is None:
        connected = {e for edge in edges for e in (edge.get("source"), edge.get("target"))}
        orphans = sum(1 for node in nodes if node["id"] not in connected)

    total_components, largest = components(nodes, edges)
    orphan_percent = _percent(orphans, node_count)
    largest_percent = _percent(largest, node_count)
    bands = provenance_bands(edges)
    evidenced = bands["extracted"] + bands["inferred"]

    issues = []
    if orphan_percent > ORPHAN_LIMIT:
        issues.append(
            f"{orphans} node(s) ({orphan_percent}%) are orphans with no relationships."
        )
    if total_components > max(3, node_count // 20):
        issues.append(
            f"The graph is fragmented into {total_components} disconnected pieces "
            f"(largest holds {largest_percent}% of nodes)."
        )
    if node_count and largest_percent < LARGEST_COMPONENT_FLOOR:
        issues.append(
            f"No dominant cluster: the largest piece holds only {largest_percent}% of nodes."
        )
    if edge_count and bands["unquoted"]:
        issues.append(f"{bands['unquoted']} relationship(s) do not quote a source.")

    # Informational, so it never changes the grade, and a clustering failure
    # hides the table rather than the whole panel.
    try:
        found_themes = themes(nodes, edges)
    except Exception:
        logger.warning("graph_themes_failed", extra={"event": "graph_themes_failed"})
        found_themes = None

    return {
        "themes": found_themes,
        "grade": "Good" if not issues else ("Fair" if len(issues) == 1 else "Poor"),
        "issues": issues,
        "nodes": node_count,
        "edges": edge_count,
        "orphans": orphans,
        "orphan_percent": orphan_percent,
        "components": total_components,
        "largest_percent": largest_percent,
        "cross_document": cross_document_links(nodes, edges),
        "evidence_percent": _percent(evidenced, edge_count),
        "evidenced_edges": evidenced,
        "bands": bands,
        "documents": document_share(data),
    }


#: At or above this a headline reads as good; at or above FAIR_AT, fair.
GOOD_AT = 90
FAIR_AT = 60

#: The word each tone is said with, beside its icon: never colour alone.
STATUS = {
    "good": "On track",
    "fair": "Room to improve",
    "poor": "Needs attention",
    "none": "Not measured",
}
#: The verdict's own words, which weigh every check rather than one.
VERDICT = {
    "good": "In good shape",
    "fair": "Room to improve",
    "poor": "Needs attention",
    "none": "Not enough to judge",
}


def _tone(percent):
    return "good" if percent >= GOOD_AT else "fair" if percent >= FAIR_AT else "poor"


def _plural(count, word, plural=None):
    return f"{count} {word if count == 1 else plural or word + 's'}"


def at_a_glance(health, quality, source_count, benchmark=None):
    """The five checks the Quality tab opens with, each a figure, a bar and a line.

    The line says what the check means, never the finding again: the figure
    is the finding, and the next steps say what to do about it. Nothing new is
    measured - every figure is one the stored graph or its run report holds.
    `benchmark` is this version's latest BenchmarkRun, or None if unscored.
    """
    processed = quality.get("processed_sources") or 0
    total = max(source_count or 0, processed)
    read = _percent(processed, total)
    largest = health.get("largest_percent", 0)
    pieces = health.get("components", 0)
    shared = health.get("cross_document", 0)
    orphans = health.get("orphan_percent", 0)
    cards = [
        {
            "key": "sources",
            "question": "Sources read",
            "figure": f"{processed}",
            "unit": f"of {total}",
            "percent": read,
            "tone": _tone(read),
            "meaning": "A source left out can never be cited.",
        },
        {
            "key": "evidence",
            "question": "Links that quote their source",
            "figure": f"{health['evidence_percent']:g}%",
            "unit": f"{health.get('evidenced_edges', 0)} of {health.get('edges', 0)}",
            "percent": health["evidence_percent"],
            "tone": _tone(health["evidence_percent"]),
            "meaning": "Only quoted links can be cited in an answer.",
        }
        if health.get("edges", 1)
        # No link at all is nothing to judge, never "0% quoted".
        else {
            "key": "evidence", "question": "Links that quote their source",
            "figure": "No links", "unit": "", "percent": None, "tone": "none",
            "meaning": "Only quoted links can be cited in an answer.",
        },
        {
            "key": "connected",
            "question": "Joined into one piece",
            "figure": f"{largest:g}%",
            "unit": "of nodes",
            "percent": largest,
            "tone": _tone(largest),
            "meaning": " · ".join(
                [
                    _plural(pieces, "piece"),
                    f"{_plural(shared, 'value')} shared between documents",
                    "none unconnected" if not orphans else f"{orphans:g}% unconnected",
                ]
            ),
        },
    ]
    kept = quality.get("semantic_relationships")
    proposed = (kept or 0) + (quality.get("rejected_relationships") or 0)
    if kept is None:
        cards.append(
            {
                "key": "ai", "question": "AI proposals kept", "figure": "Not used",
                "unit": "", "percent": None, "tone": "none",
                "meaning": "Built from the sources' structure alone.",
            }
        )
    elif not proposed:
        cards.append(
            {
                "key": "ai", "question": "AI proposals kept", "figure": "None",
                "unit": "proposed", "percent": None, "tone": "none",
                "meaning": "AI read its sources and proposed no relationships.",
            }
        )
    else:
        kept_percent = _percent(kept, proposed)
        cards.append(
            {
                "key": "ai", "question": "AI proposals kept", "figure": f"{kept}",
                "unit": f"of {proposed}", "percent": kept_percent,
                "tone": _tone(kept_percent),
                "meaning": "Kept only when its quote is found in the source.",
            }
        )
    if benchmark and benchmark.questions:
        found = _percent(benchmark.found, benchmark.questions)
        cards.append(
            {
                "key": "retrieval",
                "question": "Answers find the right source",
                "figure": f"{benchmark.found}",
                "unit": f"of {benchmark.questions}",
                "percent": found,
                "tone": _tone(found),
                "meaning": "Test questions that cite the source they should.",
                "run": benchmark,
            }
        )
    else:
        cards.append(
            {
                "key": "retrieval",
                "question": "Answers find the right source",
                "figure": "Not measured",
                "unit": "",
                "percent": None,
                "tone": "none",
                "meaning": "Scored on your test questions, free.",
            }
        )
    for card in cards:
        card["status"] = STATUS[card["tone"]]
        card["percent_class"] = (
            min(100, max(0, round(card["percent"]))) if card["percent"] is not None else None
        )
    return cards


def _sentence(clauses):
    """Clauses joined into one sentence: "a", "a and b", "a, b and c"."""
    if not clauses:
        return ""
    text = clauses[0] if len(clauses) == 1 else ", ".join(clauses[:-1]) + " and " + clauses[-1]
    return text[0].upper() + text[1:] + "."


def quality_overview(health, cards, quality=None):
    """One verdict over every check, and what to do next in order of what helps answers most.

    The headline weighs all five checks, so it can never say "healthy" above a
    check that is not; its sentence carries no figure, since the checks show
    them. Each step names the checks it moves and the screen that does it.
    """
    if not health.get("nodes"):
        return {
            "title": "Start with your source material",
            "detail": "There is not enough graph data to assess quality yet.",
            "actions": [{
                "key": "sources",
                "title": "Add sources and generate a graph",
                "detail": "Quality signals appear when the graph contains knowledge.",
                "route": "documents", "label": "View sources", "tone": "none",
                "affects": [],
            }],
            "more": [], "additional": 0, "tone": "none", "status": VERDICT["none"],
        }
    by_key = {card["key"]: card for card in cards}
    quality = quality or {}

    def tone(key):
        return by_key.get(key, {}).get("tone", "none")

    unquoted = health.get("bands", {}).get("unquoted", 0)
    coverage = quality.get("coverage_percent")
    incomplete = bool(
        coverage is not None and coverage < 100
        and (quality.get("table_rows", 0) or quality.get("sections", 0))
    )
    waiting = bool(quality.get("unread_windows") or quality.get("pending_sources"))
    refused = quality.get("rejected_relationships") or 0
    structure_sound = tone("sources") == "good" and tone("evidence") == "good"
    question = {key: card["question"] for key, card in by_key.items()}

    actions = []
    if unquoted:
        actions.append({
            "key": "unquoted",
            "title": "Fix the sources behind unquoted links",
            "detail": "A link with no quote can't support a cited answer. Correct the "
            "source, then generate the graph again.",
            "route": "documents", "label": "Review sources", "tone": "poor",
            "affects": [question.get("evidence")],
        })
    if tone("sources") in {"fair", "poor"}:
        actions.append({
            "key": "sources",
            "title": "Bring the remaining sources into the graph",
            "detail": "A source that failed to convert, or is still converting, is not read.",
            "route": "documents", "label": "View sources", "tone": tone("sources"),
            "affects": [question.get("sources")],
        })
    if incomplete:
        actions.append({
            "key": "coverage",
            "title": "Split very large sources",
            "detail": "The limits on one source left some of its rows and sections out.",
            "route": "documents", "label": "Review sources", "tone": "fair",
            "affects": ["Detailed checks"],
        })
    if refused and tone("ai") in {"fair", "poor"}:
        actions.append({
            "key": "refused",
            "title": "Find out why AI's proposals were refused",
            "detail": "A proposal is dropped when its quote, or a name it joins, is not in "
            "the source word for word. Another model may suit these sources better.",
            "route": "ai-task", "route_arg": "graph_generation",
            "label": "Graph generation settings", "tone": tone("ai"), "owner": True,
            "affects": [question.get("ai")],
        })
    if waiting:
        actions.append({
            "key": "waiting",
            "title": "Let AI read the sources it has not reached",
            "detail": "The next AI run continues where this one stopped and reuses "
            "everything already read, free.",
            "route": "graph-generate", "modal": True, "paid": True, "writers": True,
            "label": "Generate graph", "tone": "fair",
            "affects": [question.get("connected"), question.get("ai")],
        })
    if tone("retrieval") == "none":
        actions.append({
            "key": "questions",
            "title": "Add test questions",
            "detail": "A handful of questions, each with the source it should cite. "
            "Every version is then scored on them.",
            "route": "graph-benchmark", "modal": True,
            "label": "Add test questions", "tone": "none",
            "affects": [question.get("retrieval")],
        })
    elif tone("retrieval") in {"fair", "poor"}:
        actions.append({
            "key": "questions",
            "title": "Review the questions that missed their source",
            "detail": "Each shows where the expected source ranked, if it was found at all.",
            "route": "graph-benchmark", "modal": True, "run": by_key["retrieval"].get("run"),
            "label": "See the questions", "tone": tone("retrieval"),
            "affects": [question.get("retrieval")],
        })
    if tone("connected") in {"fair", "poor"} or health.get("orphan_percent", 0) > ORPHAN_LIMIT:
        actions.append({
            "key": "pieces",
            "title": "Join the separate pieces",
            "detail": "Sources join where they share a reference or a value: spell shared "
            "values the same way everywhere and reuse column headers.",
            "route": "graph", "label": "Open the Map", "tone": tone("connected"),
            "affects": [question.get("connected")],
        })

    measured = [card["tone"] for card in cards if card["tone"] != "none"]
    overall = "poor" if "poor" in measured else "fair" if "fair" in measured else "good"
    if overall == "good" and (tone("retrieval") == "none" or incomplete):
        overall = "fair"

    if unquoted or tone("evidence") in {"fair", "poor"}:
        title = "Some links can't be cited"
    elif health.get("edges") == 0:
        title = "Nothing is linked yet"
    elif tone("sources") in {"fair", "poor"}:
        title = "Some sources are not in the graph"
    elif incomplete:
        title = "Some source content was left out"
    elif tone("retrieval") == "poor":
        title = "Answers miss their sources"
    elif tone("ai") == "poor" and structure_sound:
        title = (
            "Solid structure. AI has barely started."
            if waiting
            else "Solid structure. AI adds little."
        )
    elif tone("connected") == "poor":
        title = "The knowledge is in separate pieces"
    elif tone("retrieval") == "fair":
        title = "Answers often miss their sources"
    elif tone("ai") == "fair":
        title = "AI adds less than it could"
    elif tone("connected") == "fair":
        title = "Some knowledge stands apart"
    elif tone("retrieval") == "none":
        title = "In good shape, but untested"
    else:
        title = "In good shape"

    if unquoted:
        first = "Some links carry no quote, so they can't be cited."
    elif tone("sources") in {"fair", "poor"}:
        first = "Some sources are not in the graph yet."
    elif structure_sound:
        first = "Everything in the graph can be cited."
    else:
        first = ""
    clauses = []
    if tone("ai") == "poor":
        clauses.append("what AI adds on top is missing")
    elif tone("ai") == "fair":
        clauses.append("some of what AI proposed was refused")
    retrieval_said = {
        "none": "answers have not been tested yet",
        "poor": "answers miss their expected source too often",
        "fair": "answers sometimes miss their expected source",
        "good": "answers find the source they should",
    }
    clauses.append(retrieval_said[tone("retrieval")])
    detail = " ".join(part for part in (first, _sentence(clauses)) if part)

    return {
        "title": title,
        "detail": detail,
        "actions": actions[:3],
        "more": actions[3:],
        "additional": max(len(actions) - 3, 0),
        "tone": overall,
        "status": VERDICT[overall],
    }


def ai_reading(quality):
    """How far AI has read this version's sources, in windows: None when no AI ran.

    A window is one stretch of one source read in one call; the next AI run
    continues with the unread ones and reads nothing twice.
    """
    windows = quality.get("windows") or 0
    if not windows or quality.get("semantic_relationships") is None:
        return None
    unread = min(quality.get("unread_windows") or 0, windows)
    read = windows - unread
    read_pct = round(100 * read / windows)
    return {
        "windows": windows,
        "read": read,
        "unread": unread,
        "read_pct": read_pct,
        "unread_pct": 100 - read_pct,
    }


#: The source chart's drawing box, in SVG user units; the SVG scales to its card.
MAP_WIDTH, MAP_HEIGHT = 1000, 220
#: Blocks drawn one by one; the rest are one block, so a large library stays legible.
MAP_BLOCKS = 12
#: Rough width of one character of a block's label, for cutting it to fit.
MAP_CHARACTER = 7.2


def _squarify(values, x, y, width, height):
    """Rectangles for `values` (descending, summing to the box's area), squarified."""
    rects = []
    values = list(values)
    while values:
        short = min(width, height)
        row = [values[0]]

        def worst(items, short=short):
            total = sum(items)
            side = total / short
            return max(max(side * side / v, v / (side * side)) for v in items if v)

        index = 1
        while index < len(values) and worst(row + [values[index]]) <= worst(row):
            row.append(values[index])
            index += 1
        values = values[index:]
        total = sum(row)
        if width >= height:
            column = total / height if height else 0
            offset = y
            for value in row:
                step = value / column if column else 0
                rects.append((x, offset, column, step))
                offset += step
            x, width = x + column, width - column
        else:
            band = total / width if width else 0
            offset = x
            for value in row:
                step = value / band if band else 0
                rects.append((offset, y, step, band))
                offset += step
            y, height = y + band, height - band
    return rects


def _fit(text, width):
    room = max(int((width - 16) / MAP_CHARACTER), 0)
    if len(text) <= room:
        return text
    return text[: max(room - 1, 0)].rstrip() + "…" if room > 3 else ""


def source_map(documents):
    """Each source as a block sized by its share of the graph's nodes, laid out as SVG.

    The `MAP_BLOCKS` largest are drawn one by one and the rest as one block.
    Shading follows rank in four steps of one hue (magnitude, not identity), and
    each block keeps its full title for its tooltip and the list beside it.
    """
    shown = [row for row in documents if row.get("nodes")]
    if not shown:
        return None
    blocks = [
        {"title": row["title"], "percent": row["percent"], "nodes": row["nodes"],
         "rest": False}
        for row in shown[:MAP_BLOCKS]
    ]
    rest = shown[MAP_BLOCKS:]
    if rest:
        blocks.append({
            "title": f"{len(rest)} more source{'s' if len(rest) != 1 else ''}",
            "percent": round(sum(row["percent"] for row in rest), 1),
            "nodes": sum(row["nodes"] for row in rest),
            "rest": True,
        })
    nodes = sum(block["nodes"] for block in blocks)
    area = MAP_WIDTH * MAP_HEIGHT
    rects = _squarify(
        [block["nodes"] * area / nodes for block in blocks], 0, 0, MAP_WIDTH, MAP_HEIGHT
    )
    drawn = []
    for rank, (block, (x, y, width, height)) in enumerate(zip(blocks, rects, strict=True)):
        shade = "rest" if block["rest"] else str(min(1 + rank * 4 // len(blocks), 4))
        tall = height >= 46
        drawn.append({
            **block,
            "x": round(x, 1), "y": round(y, 1),
            "width": round(max(width - 3, 0), 1), "height": round(max(height - 3, 0), 1),
            "shade": shade,
            "label": _fit(block["title"], width) if height >= 24 else "",
            "share": f"{block['percent']:g}%" if width >= 48 and height >= 24 else "",
            "tall": tall,
            "text_x": round(x + 9, 1),
            "title_y": round(y + 19, 1),
            "share_y": round(y + height - 12, 1) if tall else round(y + 19, 1),
        })
    for block in drawn:
        if not block["tall"] and block["label"] and block["share"]:
            # One line: the share takes the label's place when both cannot fit.
            both = _fit(block["title"], block["width"] - 52)
            block["label"] = both
            block["share_x"] = round(block["x"] + block["width"] - 8, 1)
        else:
            block["share_x"] = block["text_x"]
    return {"width": MAP_WIDTH, "height": MAP_HEIGHT, "blocks": drawn}


#: Run notes the Quality tab already shows elsewhere, so repeating them says the
#: same thing twice: as a figure, as AI's reading bar, or as a next step. Older
#: versions stored them, so they are recognised by their wording rather than
#: stopped at the source.
_SHOWN_ELSEWHERE = (
    re.compile(r"^\d+ empty table cells were found\.?$"),
    re.compile(r"^\d+ repeated table rows were found\.?$"),
    re.compile(r"^\d+ unsupported or invalid AI relationship\(s\) were excluded\.?$"),
    re.compile(r"^\d+ source\(s\) are not extracted yet\b"),
    re.compile(r"^\d+ of \d+ passages are read under .+ so far\.?$"),
)


def notes(warnings):
    """A version's run notes, without the ones a figure, bar or step already states."""
    return [
        warning
        for warning in warnings or []
        if not any(pattern.match(warning.strip()) for pattern in _SHOWN_ELSEWHERE)
    ]
