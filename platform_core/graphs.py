"""Reproducible, application-scoped structural knowledge graphs with source evidence."""

import hashlib
import json
import logging
import re
import threading
import time
from collections import OrderedDict, namedtuple
from dataclasses import dataclass, field
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Max
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_http_methods

from . import graph_progress
from . import references as reference_rules
from .graph_ai import MAX_EXTRACTION_SOURCES, rubric
from .hierarchy import is_live
from .model_catalog import MODEL_CHOICES
from .models import AIConfiguration, Document, GraphRevision, KnowledgeEntry, KnowledgeGraph
from .ontology import CORE, PACKS, for_application, with_capabilities
from .services import audit, feature_enabled
from .workbench import access

logger = logging.getLogger(__name__)

#: What one source may add to a graph: nodes, and table rows plus lines of
#: text. Per source, so a graph grows with its library and what a source
#: contributes never depends on what else is in it - these were the whole
#: graph's limits once, with at most `MAX_SOURCES` (100) sources, oldest first.
MAX_NODES_PER_SOURCE = 6000
MAX_RECORDS_PER_SOURCE = 2000
#: Sources whose structure each process keeps, by digest (`fragment`).
FRAGMENT_CACHE = 4096


def sources_for(app_id):
    # Answerable, not just active: a restricted source is never built into a
    # graph, and every citation is verified against this, so restricting one
    # also takes it out of published versions at once.
    #
    # Oldest first. Which sources go to the model first, and which of two
    # sources naming the same value labels its node, follow this order - by id
    # alone that was by UUID, so random, and a source edited (a new entry, so
    # a new UUID) could jump the extraction queue.
    return (
        KnowledgeEntry.objects.filter(application_id=app_id)
        .answerable()
        .order_by("created_at", "id")
    )


def fingerprint(app_id, domain=None):
    """What a build would read now. `domain` is the application's ontology, for a
    caller already holding the application (`lifecycle.summary`); otherwise it is
    read here."""
    # Sorted by id, not in build order, so a change of order is not a change.
    records = sorted(sources_for(app_id).values_list("id", "digest"))
    config = AIConfiguration.objects.filter(
        application_id=app_id, purpose="graph_generation", enabled=True
    ).first()
    return _fingerprint(records, config, domain or for_application(app_id))


def fingerprints(apps):
    """{application id: `fingerprint`} for a list, in two queries however long.

    The same rule, read in bulk, for a page that judges many applications at
    once (the Overview's Attention): `fingerprint` per application was a query
    over its sources and one over its settings each. `test_overview` holds the
    two equal.
    """
    apps = list(apps)
    records = {app.pk: [] for app in apps}
    for app_id, pk, digest in (
        KnowledgeEntry.objects.filter(application__in=apps)
        .answerable()
        .order_by()
        .values_list("application_id", "id", "digest")
    ):
        records[app_id].append((pk, digest))
    configs = {}
    for config in AIConfiguration.objects.filter(
        application__in=apps, purpose="graph_generation", enabled=True
    ).order_by("pk"):
        configs.setdefault(config.application_id, config)
    from .ontology import for_app

    return {
        app.pk: _fingerprint(sorted(records[app.pk]), configs.get(app.pk), for_app(app))
        for app in apps
    }


def _fingerprint(records, config, domain):
    ai_settings = [config.provider, config.model, str(config.configured_by_id)] if config else None
    settings = {
        "generator": "structural-v3",
        "ai": ai_settings,
        "limits": ["per-source", MAX_NODES_PER_SOURCE, MAX_RECORDS_PER_SOURCE],
        "sources": [(str(pk), digest) for pk, digest in records],
    }
    if not domain.plain:
        # Only a pack or a capability list is named, so choosing neither leaves
        # every graph's fingerprint as it was and rebuilds nothing.
        settings["ontology"] = rubric(domain)
    return hashlib.sha256(json.dumps(settings, separators=(",", ":")).encode()).hexdigest()


def cells(line):
    return [
        cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))
    ]


def is_table_line(line):
    stripped = line.strip()
    return stripped.startswith("|") and "|" in stripped[1:]


def is_separator(values):
    """A Markdown table's `| --- | :--: |` line: structure, not a row."""
    return bool(values) and all(re.fullmatch(r":?-{2,}:?", v.replace(" ", "")) for v in values)


def is_bold_row(lines, index):
    """A table row whose every cell is filled and wholly bold: `| **Step** | **Owner** |`."""
    if index >= len(lines) or not is_table_line(lines[index]):
        return False
    values = cells(lines[index])
    return all(re.fullmatch(r"\*\*[^*]+\*\*", value) for value in values)


Line = namedtuple("Line", "kind index text headers values")


def walk(content):
    """What the graph reads in a source, one `Line` at a time.

    "header" starts a table, "row" is a table row under it, "section" is a
    line of text. Separators, and table lines with no header above them, yield
    nothing. The source check (`source_quality`) reads the same walk, so what it
    says about a table cannot disagree with what `build_graph` made of it.
    """
    lines = content.splitlines()
    headers = None
    promoted = None
    for index, line in enumerate(lines):
        if is_table_line(line):
            values = cells(line)
            if is_separator(values):
                continue
            if index == promoted:
                headers = [value.strip("*").strip() for value in values]
                yield Line("header", index, line, headers, None)
                continue
            if index + 1 < len(lines) and is_separator(cells(lines[index + 1])):
                headers = values
                # MarkItDown writes a Word table whose header row is not marked
                # as one as a blank header, then the real header in bold as the
                # first row. That row is the header: read as a record it named
                # every column "column N" and joined nothing to anything.
                if not any(values) and is_bold_row(lines, index + 2):
                    promoted = index + 2
                    continue
                yield Line("header", index, line, values, None)
            elif headers:
                yield Line("row", index, line, headers, values)
            continue
        headers = None
        if line.strip() and not line.strip().startswith("|"):
            yield Line("section", index, line, None, None)


@dataclass
class Fragment:
    """What one source adds to a graph: its own nodes and edges, and what it counted."""

    nodes: dict = field(default_factory=dict)
    edges: list = field(default_factory=list)
    rows: int = 0
    included_rows: int = 0
    sections: int = 0
    included_sections: int = 0
    empty_cells: int = 0
    duplicate_rows: int = 0
    capped: bool = False
    defined: int = 0
    cited: int = 0


_fragments = OrderedDict()
_fragments_lock = threading.Lock()


def fragment(namespace, entry):
    """`entry`'s structure, built from it alone, and kept by what it was built from.

    A node's id is a digest of the application and what the node is, so a
    value two sources share is one node either way; `build_graph` keeps the
    first source's copy. The cache key is everything the fragment reads - the
    application, the entry, its title and its digest - so a source that did
    not change is not read again by the next rebuild.
    """
    key = (namespace, str(entry.pk), entry.title, entry.digest)
    with _fragments_lock:
        if key in _fragments:
            _fragments.move_to_end(key)
            return _fragments[key]
    made = structure(namespace, entry)
    with _fragments_lock:
        _fragments[key] = made
        while len(_fragments) > FRAGMENT_CACHE:
            _fragments.popitem(last=False)
    return made


def node_key(namespace, kind, identity):
    """A node's id: what it is, in which application - so a value or a reference
    two sources share is one node."""
    return hashlib.sha256(f"{namespace}:{kind}:{identity}".encode()).hexdigest()[:24]


def structure(namespace, entry):
    found = Fragment()
    nodes, edges = found.nodes, found.edges

    def node(kind, identity, label, **extra):
        key = node_key(namespace, kind, identity)
        if key not in nodes:
            if len(nodes) >= MAX_NODES_PER_SOURCE:
                return None
            nodes[key] = {"id": key, "kind": kind, "label": label[:120], **extra}
        return key

    def edge(start, end, relation, line, evidence, **extra):
        if start and end:
            edges.append(
                {
                    "source": start,
                    "target": end,
                    "relation": relation[:100],
                    "knowledge_id": str(entry.pk),
                    "line": line,
                    "evidence": evidence[:1000],
                    "digest": entry.digest,
                    **extra,
                }
            )

    definitions = reference_rules.definitions(entry.content)
    own = reference_rules.own_keys(entry.title, entry.content)

    def refer(start, index, line):
        """Line `index` of this source names references: link each to its shared node."""
        for name in dict.fromkeys(reference_rules.references(line)):
            if name in own:
                continue
            target = node("reference", name, name, prefix=reference_rules.prefix(name))
            defines = index in definitions.get(name, ())
            if target:
                found.defined += defines
                found.cited += not defines
            edge(start, target, "defines" if defines else "cites", index + 1, line,
                 reference=True)

    document = node("document", str(entry.pk), entry.title, knowledge_id=str(entry.pk))
    lines = entry.content.splitlines()
    for name, index in own.items():
        # A ticket is its own key: "CARE-431" elsewhere is a reference to it.
        target = node("reference", name, name, prefix=reference_rules.prefix(name))
        found.defined += bool(target)
        # Quoted from the line that says so; a title alone is not in the text,
        # so it is no quote.
        edge(document, target, "defines", index + 1 if index is not None else None,
             lines[index] if index is not None else "", reference=True)
    row_seen = set()
    local_included = 0
    for item in walk(entry.content):
        index, line = item.index, item.text
        if item.kind == "row":
            headers, values = item.headers, item.values
            found.rows += 1
            signature = tuple(values)
            if signature in row_seen:
                found.duplicate_rows += 1
            row_seen.add(signature)
            found.empty_cells += sum(not value for value in values)
            if (
                local_included >= MAX_RECORDS_PER_SOURCE
                or len(nodes) + 1 + len(values) > MAX_NODES_PER_SOURCE
            ):
                found.capped = True
                continue
            label = next((value for value in values if value), f"Row {index + 1}")
            record = node(
                "record",
                f"{entry.pk}:{index}",
                label,
                knowledge_id=str(entry.pk),
                line=index + 1,
            )
            edge(document, record, "contains record", index + 1, line)
            for column, value in enumerate(values):
                if not value:
                    continue
                name = headers[column] if column < len(headers) else f"column {column + 1}"
                name = name or f"column {column + 1}"
                value_node = node(
                    "value",
                    json.dumps([name.casefold(), value]),
                    f"{name}: {value}",
                    field=name,
                    value=value[:1000],
                )
                edge(record, value_node, name, index + 1, line)
            refer(record, index, line)
            found.included_rows += 1
            local_included += 1
        elif item.kind == "section":
            found.sections += 1
            if local_included >= MAX_RECORDS_PER_SOURCE or len(nodes) >= MAX_NODES_PER_SOURCE:
                found.capped = True
                continue
            text = line.lstrip("# ").strip()
            section = node(
                "section",
                f"{entry.pk}:{index}",
                text,
                knowledge_id=str(entry.pk),
                line=index + 1,
            )
            edge(document, section, "contains section", index + 1, line)
            refer(section, index, line)
            found.included_sections += 1
            local_included += 1
    return found


def is_reference(edge):
    """An edge from a line to a reference it names (`structure`).

    It repeats a line its section or record edge already quotes, so it is a way
    of drawing the sources' links, never a citation of its own: retrieval, the
    walk, the expansion and code links all leave it out.
    """
    return bool(edge.get("reference"))


def linking_references(nodes, edges):
    """Reference nodes named by two or more sources: the links between documents."""
    sources = {}
    for edge in edges:
        if is_reference(edge) and nodes.get(edge["target"], {}).get("kind") == "reference":
            sources.setdefault(edge["target"], set()).add(edge.get("knowledge_id"))
    return sum(1 for found in sources.values() if len(found) > 1)


def build_graph(entries, source_count=None):
    """The structural graph of `entries`, one source at a time.

    Each source's fragment is its own (`fragment`), merged in source order:
    nodes keep the order they first appear in and the first source's copy of a
    shared node, edges keep their order - so the result is exactly what one
    pass over every source made, and a rebuild after one change reads one.
    """
    namespace = str(entries[0].application_id) if entries else ""
    if any(str(entry.application_id) != namespace for entry in entries):
        raise ValueError("Graph sources must belong to one application.")
    nodes, edges, source_refs = {}, [], []
    total_rows = included_rows = missing_values = duplicate_rows = capped_sources = 0
    total_sections = included_sections = defined = cited = 0
    for entry in entries:
        source_refs.append({"id": str(entry.pk), "title": entry.title, "digest": entry.digest})
        found = fragment(namespace, entry)
        # Copies: what is built from the graph may change a node or an edge,
        # and the cached fragment must stay what the source said.
        for key, made in found.nodes.items():
            if key not in nodes:
                nodes[key] = dict(made)
        edges += [dict(made) for made in found.edges]
        total_rows += found.rows
        included_rows += found.included_rows
        total_sections += found.sections
        included_sections += found.included_sections
        missing_values += found.empty_cells
        duplicate_rows += found.duplicate_rows
        capped_sources += found.capped
        defined += found.defined
        cited += found.cited
    source_count = len(source_refs) if source_count is None else source_count

    connected = {endpoint for e in edges for endpoint in [e["source"], e["target"]]}
    isolated = sum(key not in connected for key in nodes)
    coverage = round(
        100 * (included_rows + included_sections) / max(1, total_rows + total_sections), 1
    )
    warnings = []
    if capped_sources:
        warnings.append(f"{capped_sources} source(s) reached the row or node limit for one source.")
    if missing_values:
        warnings.append(f"{missing_values} empty table cells were found.")
    if duplicate_rows:
        warnings.append(f"{duplicate_rows} repeated table rows were found.")
    if isolated:
        warnings.append(f"{isolated} node(s) have no relationships.")
    if not nodes:
        warnings.append("Add a knowledge source or upload documents to generate a graph.")
    quality = {
        "result": "Needs attention" if warnings else "Structural checks passed",
        "source_count": source_count,
        "processed_sources": len(source_refs),
        "nodes": len(nodes),
        "edges": len(edges),
        "table_rows": total_rows,
        "included_rows": included_rows,
        "sections": total_sections,
        "included_sections": included_sections,
        "coverage_percent": coverage,
        "empty_cells": missing_values,
        "duplicate_rows": duplicate_rows,
        "isolated_nodes": isolated,
        "references": {
            "nodes": sum(1 for n in nodes.values() if n["kind"] == "reference"),
            "defined": defined,
            "cited": cited,
            "linking": linking_references(nodes, edges),
        },
        "warnings": warnings,
        "provenance_percent": 100 if edges else None,
        "method": "Deterministic Markdown structure v3",
        "semantic_accuracy": "Not measured; no inferred semantic relationships.",
    }
    return {"nodes": list(nodes.values()), "edges": edges, "sources": source_refs}, quality


#: What an imported record's `Type:` line makes it on the Map. Any other type
#: (a Jira Bug, Story or Task) is a ticket.
RECORD_KINDS = {
    "incident": "incident",
    "change": "change",
    "change request": "change",
    "automation": "automation",
    "knowledge": "kb",
    "knowledge article": "kb",
    "kb": "kb",
}
RECORD_LABELS = {
    "ticket": "Ticket",
    "incident": "Incident",
    "change": "Change",
    "automation": "Automation",
    "kb": "Knowledge article",
}
#: Header lines of an imported record the Map reads (`connector_kinds.header`).
HEADER_FIELD = re.compile(r"^(Type|Number|CI|Service): (.+)$")
#: The header fields that place a record: (field, node kind, how it reads).
PLACES = (("CI", "component", "is on"), ("Service", "service", "part of"))
#: A table value shared by more sources than this is a label ("Status: Done"),
#: not a link worth drawing between documents on the Map.
MAX_VALUE_FANOUT = 6
#: Quoted lines an aggregated Map edge keeps for the inspector, and how much of
#: each: the whole line is one click away on its source's page.
MAP_EXAMPLES = 3
MAP_QUOTE = 240


def drawn_references(app_id, data):
    """Reference nodes and edges for a version saved before `structure` made them.

    Read from the version itself - each section's and row's quoted line - with
    the ids and relations `structure` gives them, so a version built since
    draws the same. Which lines define a reference is read from the source's
    text only while it is the text the version was built from; otherwise every
    line cites, never a guess.
    """
    namespace = str(app_id)
    digests = {str(source["id"]): source.get("digest") for source in data.get("sources", [])}
    titles = {str(source["id"]): source.get("title") or "" for source in data.get("sources", [])}
    texts = {
        str(pk): content
        for pk, content, digest in KnowledgeEntry.objects.filter(
            application_id=app_id, pk__in=list(digests)
        ).values_list("pk", "content", "digest")
        if digest == digests.get(str(pk))
    }
    definitions = {key: reference_rules.definitions(text) for key, text in texts.items()}
    owns = {key: reference_rules.own_keys(titles[key], texts.get(key, "")) for key in digests}
    documents = {
        node["knowledge_id"]: node["id"]
        for node in data.get("nodes", [])
        if node.get("kind") == "document" and node.get("knowledge_id")
    }
    nodes, edges = {}, []

    def refer(name, start, key, line, evidence, relation):
        node_id = node_key(namespace, "reference", name)
        nodes.setdefault(node_id, {"id": node_id, "kind": "reference", "label": name,
                                   "prefix": reference_rules.prefix(name)})
        edges.append({"source": start, "target": node_id, "relation": relation,
                      "knowledge_id": key, "line": line, "evidence": evidence,
                      "digest": digests.get(key), "reference": True})

    for key, own in owns.items():
        lines = texts.get(key, "").splitlines()
        for name, index in own.items():
            if key in documents:
                refer(name, documents[key], key, index + 1 if index is not None else None,
                      lines[index] if index is not None and index < len(lines) else "", "defines")
    for edge in data.get("edges", []):
        if edge.get("relation") not in {"contains section", "contains record"}:
            continue
        key, line = edge.get("knowledge_id"), edge.get("line")
        for name in dict.fromkeys(reference_rules.references(edge.get("evidence") or "")):
            if name in owns.get(key, {}):
                continue
            defines = isinstance(line, int) and line - 1 in definitions.get(key, {}).get(name, ())
            refer(name, edge["target"], key, line, edge.get("evidence", ""),
                  "defines" if defines else "cites")
    return nodes, edges


def hidden_sources(app, user):
    """The ids of this application's sources a person may not see, any version's."""
    return KnowledgeEntry.objects.filter(application=app).hidden_ids(user)


def for_viewer(data, hidden):
    """A version's data with what this person may not see taken out.

    A source the source system does not let them open goes, with every edge it
    quoted and every node only those edges reached - its document, sections and
    records, and a value or reference no other source shares. A node another
    source still reaches stays, without the line that pointed into the hidden
    source. The stored version is never changed: this is a copy, drawn for one
    reader, and the same version reads whole to someone on every list.
    """
    if not hidden:
        return data
    every = data.get("edges", [])
    reached = {end for edge in every for end in (edge.get("source"), edge.get("target"))}
    edges = [edge for edge in every if str(edge.get("knowledge_id") or "") not in hidden]
    still = {end for edge in edges for end in (edge.get("source"), edge.get("target"))}
    nodes = []
    for node in data.get("nodes", []):
        if node["id"] in still:
            if str(node.get("knowledge_id") or "") in hidden:
                node = {k: v for k, v in node.items() if k not in {"knowledge_id", "line"}}
            nodes.append(node)
        elif node["id"] not in reached and str(node.get("knowledge_id") or "") not in hidden:
            nodes.append(node)  # Joined to nothing to begin with: nothing to hide.
    kept = {node["id"] for node in nodes}
    shown = dict(data)
    shown["nodes"] = nodes
    shown["edges"] = [e for e in edges if e.get("source") in kept and e.get("target") in kept]
    shown["sources"] = [s for s in data.get("sources", []) if str(s.get("id")) not in hidden]
    if isinstance(data.get("ai_sources"), dict):
        shown["ai_sources"] = {
            key: value for key, value in data["ai_sources"].items() if key not in hidden
        }
    return shown


def quality_for(quality, data, hidden, source_count):
    """A version's counts as this person's copy of it holds them.

    How many sources a version read counts records they may not open, so a
    reader with some hidden is told the size of what they can see instead.
    """
    if not hidden or not quality:
        return quality
    read = len(data.get("sources", []))
    return {
        **quality,
        "processed_sources": read,
        "source_count": max(source_count, read),
        "coverage_percent": round(100 * read / max(source_count, read, 1), 1),
        "nodes": len(data.get("nodes", [])),
        "edges": len(data.get("edges", [])),
    }


def graph_map(app_id, data):
    """The Map view: one node per source, joined through what they share.

    Drawn from a version's own nodes and edges - nothing is read again and
    nothing here is evidence. A source links to a reference it defines or
    cites (`structure`), to an AI entity it shares with another source, and,
    when the page asks, to a table value two to `MAX_VALUE_FANOUT` sources
    hold. Each source-to-node pair is one edge, `defines` above `cites`, with
    how many lines say so and the first few of them.
    """
    from .document_types import BY_KEY, STAGE_LABELS, STAGES

    nodes = {node["id"]: node for node in data.get("nodes", [])}
    all_edges = data.get("edges", [])
    sources = data.get("sources", [])
    ids = [str(source["id"]) for source in sources]
    if not any(is_reference(edge) for edge in all_edges):
        # Built before references were nodes (`structural-v3`): read them from
        # the version's own quoted lines, so every version draws its links.
        drawn, linked = drawn_references(app_id, data)
        nodes = {**nodes, **drawn}
        all_edges = all_edges + linked
    meta = {
        str(pk): (document_id, person, (quality or {}).get("type") or {})
        for pk, document_id, person, quality in KnowledgeEntry.objects.filter(
            application_id=app_id, pk__in=ids
        ).values_list("pk", "document_id", "document_type", "quality")
    }
    document_of = {
        node["knowledge_id"]: node["id"]
        for node in nodes.values()
        if node.get("kind") == "document" and node.get("knowledge_id")
    }
    # An imported record's header, as its own quoted lines hold it: what it is
    # (Type), its number, and the configuration item and service it is on.
    header = {}
    for edge in all_edges:
        line = edge.get("line")
        if edge.get("relation") != "contains section" or not isinstance(line, int):
            continue
        if line > reference_rules.HEADER_LINES:
            continue
        found = HEADER_FIELD.match((edge.get("evidence") or "").strip())
        if found:
            fields = header.setdefault(edge.get("knowledge_id"), {})
            fields.setdefault(found.group(1), (found.group(2).strip(), edge))
    shown, edges = {}, {}
    for source in sources:
        key = str(source["id"])
        node_id = document_of.get(key)
        if not node_id:
            continue
        document_id, person, typed = meta.get(key, (True, "", {}))
        type_key = person or typed.get("key") or ""
        title = source.get("title") or nodes[node_id]["label"]
        fields = header.get(key, {}) if document_id is None else {}
        record_type = fields.get("Type", ("", None))[0]
        number = fields.get("Number", ("", None))[0]
        # An imported record is what its Type line says - an incident, a change,
        # an automation - or a ticket; one named only by its key (CARE-431 - ...)
        # is a ticket too. A record typed in by hand is a document like any other.
        if record_type:
            kind = RECORD_KINDS.get(record_type.casefold(), "ticket")
        elif document_id is None and reference_rules.REFERENCE.match(title.strip()):
            kind = "ticket"
        else:
            kind = "document"
        if kind == "document":
            # By its file name: the folder and the extension are what every
            # CarePath title shares.
            label = title.rsplit("/", 1)[-1].rsplit(".", 1)[0] or title
        elif reference_rules.RECORD_NUMBER.fullmatch(number):
            label = number
        else:
            key_match = reference_rules.REFERENCE.match(title.strip())
            label = key_match.group(0) if key_match else title
        stage = STAGES.get(type_key, "other") if kind == "document" else kind
        shown[node_id] = {
            "id": node_id,
            "kind": kind,
            "label": label,
            "title": title,
            "knowledge_id": key,
            "stage": stage,
            "stage_label": STAGE_LABELS.get(stage, "Other") if kind == "document"
            else RECORD_LABELS[kind],
            "doc_type": BY_KEY[type_key].label if type_key in BY_KEY else record_type,
        }

    def link(document, target, relation, edge):
        pair = (document, target)
        found = edges.get(pair)
        if found is None:
            found = edges[pair] = {
                "source": document,
                "target": target,
                "relation": relation,
                "knowledge_id": edge.get("knowledge_id"),
                "line": edge.get("line"),
                "count": 0,
                "examples": [],
            }
        elif relation == "defines" and found["relation"] != "defines":
            found["relation"] = "defines"
        found["count"] += 1
        if edge.get("evidence") and len(found["examples"]) < MAP_EXAMPLES:
            found["examples"].append(
                {"line": edge.get("line"), "evidence": edge["evidence"][:MAP_QUOTE]}
            )

    # A source's own key (a ticket's CARE-431) is the source itself on the Map:
    # a document citing CARE-431 points at the ticket, not at a twin beside it.
    own = {
        edge["target"]: edge["source"]
        for edge in all_edges
        if is_reference(edge) and edge["source"] in shown and edge["relation"] == "defines"
    }
    # A record's number is the record too, so another that names CHG0030001
    # points at that change.
    for key, fields in header.items():
        number = fields.get("Number", ("", None))[0]
        if document_of.get(key) in shown and reference_rules.RECORD_NUMBER.fullmatch(number):
            own[node_key(str(app_id), "reference", number)] = document_of[key]
    holders = {}
    for edge in all_edges:
        document = document_of.get(edge.get("knowledge_id"))
        if not document or document not in shown:
            continue
        if edge.get("relation") in {"contains section", "contains record"}:
            for number in dict.fromkeys(
                reference_rules.RECORD_NUMBER.findall(edge.get("evidence") or "")
            ):
                number_id = node_key(str(app_id), "reference", number)
                if number_id in own:
                    if own[number_id] != document:
                        link(document, own[number_id], "cites", edge)
                    continue
                nodes.setdefault(number_id, {"id": number_id, "kind": "reference",
                                             "label": number, "prefix": number[:3]})
                link(document, number_id, "cites", edge)
                holders.setdefault(number_id, set()).add(document)
        target = nodes.get(edge.get("target"), {})
        if is_reference(edge) and target.get("kind") == "reference":
            if target["id"] in own:
                if own[target["id"]] != document:
                    link(document, own[target["id"]], "cites", edge)
                continue
            link(document, target["id"], edge["relation"], edge)
            holders.setdefault(target["id"], set()).add(document)
        elif target.get("kind") == "value":
            holders.setdefault(target["id"], set()).add(document)
        elif edge.get("relation") == "mentions entity" and target.get("kind") == "entity":
            holders.setdefault(target["id"], set()).add(document)
    for node_id, documents in holders.items():
        node = nodes[node_id]
        kind = node["kind"]
        if kind == "value" and not 1 < len(documents) <= MAX_VALUE_FANOUT:
            continue
        if kind == "entity" and len(documents) < 2:
            continue
        entry = {"id": node_id, "kind": kind, "label": node["label"], "sources": len(documents)}
        if kind == "reference":
            entry["prefix"] = node.get("prefix", "")
            entry["defined_by"] = sum(
                1 for document in documents if edges[(document, node_id)]["relation"] == "defines"
            )
        if kind == "entity":
            entry["type"] = node.get("type", "")
        shown[node_id] = entry
    for edge in all_edges:
        document = document_of.get(edge.get("knowledge_id"))
        target = edge.get("target")
        if document not in shown or target not in shown or is_reference(edge):
            continue
        kind = shown[target]["kind"]
        if kind == "value":
            link(document, target, "shares", edge)
        elif kind == "entity" and edge.get("relation") == "mentions entity":
            link(document, target, "mentions", edge)
    # The configuration item a record is on is the operational link between an
    # incident and the changes made to the same thing; the service every record
    # names is drawn too, and the page leaves it off until asked.
    places = {}
    for key, fields in header.items():
        document = document_of.get(key)
        if document not in shown:
            continue
        for name, kind, relation in PLACES:
            if name not in fields:
                continue
            value, edge = fields[name]
            place = node_key(str(app_id), kind, value.casefold())
            places.setdefault(place, (kind, value, set()))[2].add(document)
            link(document, place, relation, edge)
    for place, (kind, value, documents) in places.items():
        shown[place] = {"id": place, "kind": kind, "label": value, "sources": len(documents)}
    # What the model said between two shared entities, as quoted.
    typed = [
        {
            "source": edge["source"],
            "target": edge["target"],
            "relation": edge["relation"],
            "knowledge_id": edge.get("knowledge_id"),
            "line": edge.get("line"),
            "inferred": True,
            "count": 1,
            "examples": [{"line": edge.get("line"),
                          "evidence": edge.get("evidence", "")[:MAP_QUOTE]}],
        }
        for edge in all_edges
        if edge.get("inferred") and edge.get("source") in shown and edge.get("target") in shown
        and shown[edge["source"]]["kind"] == shown[edge["target"]]["kind"] == "entity"
    ]
    return {"layer": "map", "nodes": list(shown.values()), "edges": list(edges.values()) + typed}


def set_stage(app_id, stage):
    """Record the step a run is actually in, for the page to display."""
    KnowledgeGraph.objects.filter(application_id=app_id).update(
        stage=stage, updated_at=timezone.now()
    )


def rebuild(app_id):
    before = fingerprint(app_id)
    graph, _ = KnowledgeGraph.objects.get_or_create(application_id=app_id)
    if graph.status == "ready" and graph.fingerprint == before:
        return True
    if graph.status == "building" and graph.fingerprint == before:
        return False
    # Only a run someone explicitly queued may spend money. A rebuild triggered by
    # a source change reaches here with some other status, and must not consume a
    # request left over from an earlier attempt - that would be a paid call nobody
    # asked for, which is exactly what requested_* exists to prevent.
    requested = graph.status == "queued"
    claimed = KnowledgeGraph.objects.filter(
        pk=graph.pk, status=graph.status, fingerprint=graph.fingerprint
    ).update(
        status="building",
        fingerprint=before,
        stage="Reading sources",
        progress=None,
        started_at=graph.started_at or timezone.now(),
        updated_at=timezone.now(),
    )
    if not claimed:
        return False
    from .keepalive import KeepAlive

    # Touched while it runs, so age means a stopped worker (`STALL_MINUTES`).
    # Handed this claim's own filter: it stops touching once the run is saved,
    # failed or stopped by a person.
    ours = KnowledgeGraph.objects.filter(pk=graph.pk, status="building", fingerprint=before)
    with KeepAlive(ours, every=KEEPALIVE_SECONDS):
        return _build(app_id, graph, before, requested, ours)


def _build(app_id, graph, before, requested, ours):
    """The claimed run's work: read, enrich if asked, save. `rebuild` holds the claim."""
    entries = list(sources_for(app_id))
    if not entries:
        # Nothing to read is not a version. Saving one put an empty "Version 1"
        # on an application with no documents and no tickets, which read as a
        # graph that had been built and found nothing. Idle with the fingerprint
        # of no sources holds the worker off until one arrives; a request made
        # meanwhile is dropped rather than spent later on something unasked.
        KnowledgeGraph.objects.filter(pk=graph.pk, fingerprint=before, status="building").update(
            status="idle",
            data={},
            quality={},
            stage="",
            started_at=None,
            requested_provider="",
            requested_model="",
            updated_at=timezone.now(),
        )
        return True
    data, quality = build_graph(entries)
    figures = {}
    # AI enrichment runs only for a run someone asked for, with the model they
    # chose. A background rebuild keeps the structural graph current and never
    # incurs provider charges on its own.
    config = requested_configuration(graph) if requested else None
    if config is None and graph.requested_model and not requested:
        # A stale request from a failed attempt: clear it so no later rebuild
        # picks it up, and leave this one structural.
        KnowledgeGraph.objects.filter(pk=graph.pk).update(requested_provider="", requested_model="")
    if config and entries:
        from .graph_ai import GenerationStopped, enrich_graph

        def counted(**latest):
            figures.update(latest)
            graph_progress.write(ours, graph_progress.EXTRACT, **figures)

        set_stage(app_id, f"Extracting relationships with {config.model}")
        counted()
        try:
            # Asked between calls, never during one: a call in flight is
            # finished and recorded, and every answer is already cached.
            data, quality = enrich_graph(
                app_id,
                config,
                entries,
                data,
                quality,
                should_stop=lambda: not ours.exists(),
                # Only while the run asks the model the read-again named: an
                # automatic run with another model never discards its answers.
                answered_by=graph.read_again_model
                if graph.read_again_model == config.model
                else None,
                on_progress=counted,
            )
        except GenerationStopped:
            # Someone pressed Stop; `stop_generation` already said so on the row.
            return True
        except Exception as failure:
            # ValidationError messages are already sanitized for display; anything
            # else is an internal fault and must not be echoed to the page.
            from .ai import failure_message

            reason = failure_message(
                failure, "Graph generation stopped unexpectedly. See the server log."
            )
            KnowledgeGraph.objects.filter(
                pk=graph.pk, fingerprint=before, status="building"
            ).update(status="failed", stage="Generation failed", failure_reason=reason)
            raise
        from . import embeddings

        if embeddings.configuration(app_id):
            # Only in a run someone requested, like extraction: a background
            # rebuild never spends. Unchanged texts are already stored and cost
            # nothing. A failure here costs the version its vectors, never the
            # relationships it has already paid for.
            set_stage(app_id, "Embedding for search")
            graph_progress.write(ours, graph_progress.EMBED, **figures)
            try:
                quality["embeddings"] = embeddings.index(
                    graph.requested_by or config.configured_by,
                    entries[0].application,
                    data,
                    entries,
                )
            except Exception as failure:
                logger.warning("embedding_failed", extra={"event": "embedding_failed"})
                quality["warnings"].append(
                    " ".join(failure.messages)
                    if isinstance(failure, ValidationError)
                    else "Embedding stopped unexpectedly. See the server log."
                )
                quality["warnings"].append(
                    "This version has no new search embeddings; questions rank by words "
                    "and by any vectors already stored."
                )
    elif entries:
        from .graph_ai import enrich_graph

        # No model is called: the AI relationships already extracted from text
        # that has not changed are carried into this version. A background
        # rebuild used to drop every one of them, leaving a structural draft
        # as the latest version and the AI one unpublishable once any of its
        # sources moved - so getting them back meant paying again.
        data, quality = enrich_graph(app_id, None, entries, data, quality)
        # A version with no AI says why on its own Quality notes, so nobody has to
        # guess whether it was a choice, a missing credential or the budget. One
        # that carried earlier answers forward names their model and has AI.
        if not quality.get("model"):
            reason = (
                "Structural only was chosen for this run."
                if requested and not graph.requested_model
                else automatic_ai(entries[0].application, graph).reason
                or "No AI run was requested for this version."
            )
            quality.setdefault("warnings", []).append(f"Built without AI: {reason}")
    set_stage(app_id, "Saving version")
    graph_progress.write(ours, graph_progress.SAVE, **figures)
    with transaction.atomic():
        locked = KnowledgeGraph.objects.select_for_update().get(pk=graph.pk)
        if fingerprint(app_id) != before:
            return False
        if locked.status == "failed":
            # Stopped by a person after the last call: what they stopped is not
            # saved as a version behind their back.
            return True
        if (
            locked.status == "ready"
            and locked.fingerprint == before
            and GraphRevision.objects.filter(pk=locked.version).exists()
        ):
            locked.status = "ready"
            locked.save(update_fields=["status"])
            return True
        number = (
            GraphRevision.objects.filter(application_id=app_id).aggregate(latest=Max("number"))[
                "latest"
            ]
            or 0
        ) + 1
        revision = GraphRevision.objects.create(
            application_id=app_id,
            number=number,
            fingerprint=before,
            data=data,
            quality=quality,
            # A carried-forward version names the model its relationships came from.
            provider=config.provider if config else quality.get("provider", ""),
            model=config.model if config else quality.get("model", ""),
        )
        # Its elements as rows too, in this transaction, so the two commit together.
        from .graph_store import record

        record(revision)
        # Every saved version is scored against the benchmark questions. After
        # commit, so a failed benchmark can never undo the save, and free: it
        # calls no model.
        from .benchmark import run_after_save

        transaction.on_commit(lambda pk=revision.pk: run_after_save(pk))
        if config and quality.get("capped") and quality.get("extraction_calls"):
            # Stopped at its call limit having paid for something: the rest of
            # the library is read by the next automatic run, not left unread.
            transaction.on_commit(lambda: continue_extraction(app_id))
        locked.data, locked.quality = data, quality
        locked.fingerprint = before
        locked.version = revision.pk
        locked.status = "ready"
        # The request is spent; a later automatic rebuild must not repeat a paid run.
        locked.requested_provider = ""
        locked.requested_model = ""
        if locked.read_again_model and (quality.get("read_again") or {}).get("left") == 0:
            # Every passage is now that model's: the read-again is done.
            locked.read_again_provider = ""
            locked.read_again_model = ""
        locked.stage = ""
        locked.started_at = None
        locked.failure_reason = ""
        locked.save()
    return True


def requested_configuration(graph):
    """The AI settings for this run, or None when no enrichment was requested.

    Falls back to the application's saved graph model when a run was requested
    without naming one.
    """
    if not graph.requested_model:
        return None
    config = AIConfiguration.objects.filter(
        application_id=graph.application_id, purpose="graph_generation", enabled=True
    ).first()
    if config is None:
        return None
    # A per-run choice overrides the saved default without changing it.
    config.provider = graph.requested_provider or config.provider
    config.model = graph.requested_model
    if graph.requested_by_id:
        config.configured_by_id = graph.requested_by_id
    return config


def published_revision(app_id):
    """The newest published snapshot, or None.

    Without its graph: most callers ask only whether there is one, or which
    sources it read (`graph_store.recorded_sources`), and loading the whole
    graph for that was a read of every node on every chat page. Reading
    `.data` still works and costs the one query it always did.
    """
    return (
        GraphRevision.objects.filter(application_id=app_id, published_at__isnull=False)
        .defer("data")
        .order_by("-published_at", "-number")
        .first()
    )


def publish_revision(user, app_id, number, reason=""):
    """Make one snapshot the answer for chat and Code Factory, if its release check allows.

    `release.publish` checks it against what answers now: a hard failure is
    refused, a soft one needs `reason`. Returns the revision.
    """
    from .models import Application
    from .release import publish

    app = Application.objects.get(pk=app_id)
    return publish(user, app, number, reason)[0]


def refresh_graph(app_id):
    """Bring one application's graph up to date with its sources.

    Returns "rebuilt", "waiting" (documents are still converting) or "current"
    (nothing to do, or nothing this application should have done for it).
    """
    from .models import Application

    app = (
        Application.objects.select_related("product__portfolio__organization")
        .filter(pk=app_id)
        .first()
    )
    if (
        app is None
        or not is_live(app)
        or not feature_enabled("knowledge", app)
    ):
        return "current"
    # Nothing is rebuilt while intake is still running. Waiting for the
    # whole batch rather than for each file is what keeps one import to one
    # version instead of one version per document.
    if Document.objects.filter(application_id=app_id, status__in=Document.IN_FLIGHT).exists():
        return "waiting"
    graph = KnowledgeGraph.objects.filter(application_id=app_id).first()
    current_fingerprint = fingerprint(app_id)
    # Failed or interrupted paid calls are not automatically repeated on every worker
    # tick. "idle" is a graph a demonstration reset cleared: it waits to be asked
    # for, and a source change is what brings the worker back to it.
    if (
        graph
        and graph.fingerprint == current_fingerprint
        and graph.status in {"failed", "building", "idle"}
    ):
        return "current"
    if graph is not None and graph.fingerprint == current_fingerprint and graph.status == "ready":
        return "current"
    # Every version is built with AI unless an owner said otherwise - the first
    # one too, which is why a missing row is made here rather than in rebuild:
    # an upload into a new application used to become a structural v1 nobody
    # had chosen. A placeholder row ("building", never started) and a reset's
    # "idle" row are a first version waiting in the same way.
    if graph is None:
        graph, _ = KnowledgeGraph.objects.get_or_create(application_id=app_id)
    if graph.fingerprint != current_fingerprint and (
        graph.status in {"ready", "failed", "idle"}
        or (graph.status == "building" and graph.started_at is None)
    ):
        arm_auto_refresh(app, graph)
    try:
        rebuild(app_id)
    except Exception:
        KnowledgeGraph.objects.filter(application_id=app_id).update(status="failed")
        raise
    return "rebuilt"


#: How long a refresh waits for converting documents before looking again.
WAIT_FOR_INTAKE_SECONDS = 10


def refresh_job(job):
    """The `graph_refresh` job: one application, asked for by a change to it."""
    from .jobs import Later

    if refresh_graph(job.subject) == "waiting":
        raise Later(WAIT_FOR_INTAKE_SECONDS)


def request_refresh(app_id, delay=None):
    """Ask the graph lane to look at this application. Folds into a waiting request."""
    from .jobs import enqueue

    enqueue("graph_refresh", app_id, application_id=app_id, delay=delay)


def candidate_applications():
    """Every application that has, or has had, something to build a graph from."""
    return set(
        KnowledgeEntry.objects.filter(active=True).values_list("application_id", flat=True)
    ) | set(KnowledgeGraph.objects.values_list("application_id", flat=True))


def process_next_graph():
    """Scan every application and rebuild the first stale graph found.

    The graph lane no longer runs this: it takes `graph_refresh` jobs, written
    when something changes, with `reconcile_if_due` as the safety net. It is
    kept as the one call that brings everything current, which is what tests
    and a one-off catch-up want.
    """
    # Also revisit existing graphs after the final source has been removed.
    for app_id in sorted(candidate_applications(), key=str):
        if refresh_graph(app_id) == "rebuilt":
            return True
    return False


#: How often the graph lane asks about every application anyway. A change
#: writes its own job; this catches what changed without one - a feature
#: switched on for everyone by a command, an organization reactivated, a job
#: lost with a database restore - and the work that waited while the worker
#: was stopped, since the first pass runs as the lane starts.
RECONCILE_INTERVAL = 600
_last_reconciled = None


def reconcile_if_due():
    global _last_reconciled
    now = time.monotonic()
    if _last_reconciled is not None and now - _last_reconciled < RECONCILE_INTERVAL:
        return False
    _last_reconciled = now
    for app_id in candidate_applications():
        request_refresh(app_id, delay=timedelta(0))
    return False


@dataclass
class AutomaticAI:
    """What the next version will be built with when nobody presses Generate."""

    on: bool
    provider: str = ""
    model: str = ""
    payer: object = None
    reason: str = ""
    #: The person named on the row lost access and is no longer charged.
    lost: str = ""

    @property
    def label(self):
        wanted = f"{self.provider}:{self.model}"
        for _, group in MODEL_CHOICES:
            for value, text in group:
                if value == wanted:
                    return text
        return self.model

    @property
    def choice(self):
        """The Generate form's value for this model, so it is the one selected."""
        return f"{self.provider}:{self.model}" if self.on else ""


def default_payer(app):
    """The application's first owner still able to open it, or None.

    Who a version is charged to when no owner has named themselves. A receipt
    names a person (`AIUsage.actor`) while the bill is the application's own
    credential and budget, so this decides attribution, never whose money.
    """
    from django.db.models import Q

    from .models import ApplicationGrant

    grant = (
        ApplicationGrant.objects.filter(application=app, role="owner", user__is_active=True)
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
        .select_related("user")
        .order_by("pk")
        .first()
    )
    return grant.user if grant else None


def may_be_charged(user, app):
    from django.http import Http404

    try:
        if user is None or not user.is_active:
            raise PermissionDenied
        access(user, app.pk, "knowledge", write=True)
    except (PermissionDenied, Http404):
        return False
    return True


def automatic_ai(app, graph=None):
    """Whether the next version is built with AI, by which model and as whom - or why not.

    **On unless an owner switched it off.** It used to be off unless an owner
    switched it on, so every version a source change made was structure alone
    and Quality had nothing to compare it with: the owner of the demonstration
    had asked for AI on every version many times, and got it only from the
    Generate button. Traded deliberately, like "Every AI task starts on": the
    spend is bounded the same ways - only new or changed sources go to the
    model, the monthly budget and the gateway apply, every call has a receipt,
    and the result is a draft until someone publishes it.

    The worker reads this before a rebuild and the pages read it before anyone
    uploads, so what a page says will happen is what happens. Each refusal is a
    sentence a person can act on, and is written on the structural version it
    leaves, so a version without AI always says why.
    """
    from . import budget
    from .ai import credential_problem

    if graph is not None and graph.auto_refresh_declined:
        return AutomaticAI(False, reason="An owner switched automatic AI enrichment off.")
    config = AIConfiguration.objects.filter(
        application=app, purpose="graph_generation", enabled=True
    ).first()
    if config is None or not config.model:
        return AutomaticAI(False, reason="Graph generation is switched off in AI settings.")
    named = graph.auto_refresh_by if graph is not None and graph.auto_refresh_by_id else None
    lost = ""
    payer = named
    if named is not None and not may_be_charged(named, app):
        lost = f"{named.username} may no longer change this application's knowledge."
        payer = None
    if payer is None:
        # Its query is the check: an active owner whose grant has not expired. The
        # rest of `access` - a live tree and Knowledge switched on - is what
        # `refresh_graph` asked before it got here, and what the page needed to draw.
        payer = default_payer(app)
    if payer is None:
        return AutomaticAI(
            False, reason="No owner of this application can be charged for it.", lost=lost
        )
    problem = credential_problem(app, config.provider)
    if problem:
        return AutomaticAI(False, reason=problem, lost=lost)
    try:
        budget.check(app.pk)
    except ValidationError as refusal:
        return AutomaticAI(False, reason=" ".join(refusal.messages), lost=lost)
    return AutomaticAI(True, config.provider, config.model, payer, lost=lost)


def arm_auto_refresh(app, graph, stage="Queued (automatic AI enrichment)"):
    """Turn a source change into an incremental AI run, or record why it cannot.

    As the owner `automatic_ai` names, re-checked here, like a connector's
    schedule: someone who can no longer change this application's knowledge is
    no longer charged, and the reason is kept on the row for the page.
    """
    plan = automatic_ai(app, graph)
    if plan.lost:
        KnowledgeGraph.objects.filter(pk=graph.pk).update(
            auto_refresh_by=None, auto_refresh_note=f"Automatic refresh stopped: {plan.lost}"
        )
    if not plan.on:
        return False
    provider, model = plan.provider, plan.model
    if graph.read_again_model:
        # A read-again under way is finished with the model it was asked for,
        # not the saved one - else its continuation would read the rest with
        # the model being compared against.
        from .ai import credential_problem

        provider = graph.read_again_provider or provider
        model = graph.read_again_model
        if provider != plan.provider and credential_problem(app, provider):
            return False
    armed = KnowledgeGraph.objects.filter(pk=graph.pk, status=graph.status).update(
        status="queued",
        fingerprint="",
        stage=stage,
        started_at=timezone.now(),
        failure_reason="",
        requested_provider=provider,
        requested_model=model,
        requested_by=plan.payer,
    )
    if armed:
        details = {"provider": provider, "model": model, "automatic": True}
        if graph.read_again_model:
            details["read_again"] = True
        audit(
            plan.payer,
            "graph.generation_requested",
            app.pk,
            app.product.portfolio.organization,
            details=details,
        )
    return bool(armed)


def set_auto_refresh(request, app, pk):
    """The owner's switch for `arm_auto_refresh`. Off clears who pays."""
    graph, _ = KnowledgeGraph.objects.get_or_create(application=app)
    enabled = request.POST.get("enabled") == "on"
    if (
        enabled
        and not AIConfiguration.objects.filter(
            application=app, purpose="graph_generation", enabled=True
        ).exists()
    ):
        messages.error(request, "Enable Graph generation in AI settings first.")
        return redirect("graph-generate", pk=pk)
    # Off is remembered as a choice, because on is the default: an empty payer
    # alone would read as "nobody chose", and the next change would build with AI.
    KnowledgeGraph.objects.filter(pk=graph.pk).update(
        auto_refresh_by=request.user if enabled else None,
        auto_refresh_declined=not enabled,
        auto_refresh_note="",
    )
    audit(
        request.user,
        "graph.auto_refresh_on" if enabled else "graph.auto_refresh_off",
        app.pk,
        app.product.portfolio.organization,
    )
    messages.success(
        request,
        "AI relationships will be kept current as sources change, charged to you. "
        "New versions are still drafts until published."
        if enabled
        else "Automatic AI enrichment is off. New versions are built from structure alone "
        "until it is switched on again or someone generates with a model.",
    )
    return redirect("graph", pk=pk)


#: Characters `invoke_ai` adds around one window - the question, the source's id
#: and digest - generously, for the estimate's ceiling.
CALL_OVERHEAD = 500
#: How long the next automatic run waits after one stopped at its call limit.
CONTINUE_DELAY = timedelta(seconds=5)


@dataclass
class DomainImpact:
    """What following one ontology would cost from here: no model is called to say so."""

    pack: object
    sources: int
    #: Windows every answerable source is read in, the same text counted once.
    passages: int
    #: Of them, answered under this ontology before - kept, so free.
    read: int
    runs: int
    #: The most the rest can cost at the entered rates; None with no graph model saved.
    ceiling: object
    model: str
    #: False when the model's rates are both zero: spend, and the budget, read $0.
    priced: bool = True

    @property
    def left(self):
        return self.passages - self.read

    @property
    def cost(self):
        """The ceiling as the page says it."""
        if self.ceiling is None:
            return ""
        if 0 < self.ceiling < 0.01:
            return "under $0.01"
        return f"${self.ceiling:,.2f}"


def read_again_offer(app):
    """What "Read every passage again" would ask: passages, a run's calls, who answered so far.

    The same windows and cache `graph_ai.enrich_graph` reads, under the
    application's own ontology, so "answered by" is what a run would otherwise
    reuse. No model is called.
    """
    from collections import Counter

    from .graph_ai import READ_AGAIN_CALLS, cached_answers, window_key, windows

    keys = {
        window_key(entry.title, text)
        for entry in sources_for(app.pk).only("id", "title", "content")
        for text in windows(entry.content)[0]
    }
    answers = cached_answers(app.pk, keys, for_application(app.pk)) if keys else {}
    return {
        "passages": len(keys),
        "calls": READ_AGAIN_CALLS,
        "answered": Counter(
            result.get("model") or "an unrecorded model" for result, _ in answers.values()
        ).most_common(),
    }


def domain_impacts(app):
    """{pack key: DomainImpact} for every ontology, the current one included.

    The same windows and cache keys `graph_ai.enrich_graph` uses, so "already
    read" is exactly what a run would not pay for again, and the gateway's own
    reservation arithmetic, so the ceiling is the most a run could be charged.
    """
    from decimal import Decimal
    from math import ceil

    from .gateway import estimate
    from .graph_ai import (
        EXTRACTION_TOKENS,
        MAX_EXTRACTION_SOURCES,
        cached_answers,
        instructions,
        window_key,
        windows,
    )

    entries = list(sources_for(app.pk).only("id", "title", "content"))
    passages = {}
    for entry in entries:
        for text in windows(entry.content)[0]:
            passages.setdefault(window_key(entry.title, text), len(entry.title) + len(text))
    config = AIConfiguration.objects.filter(
        application=app, purpose="graph_generation", enabled=True
    ).first()
    configured = config is not None and bool(config.model)
    found = {}
    for listed in PACKS.values():
        # What a run would really ask under it: the pack plus this
        # application's business capabilities, as `for_application` builds it.
        pack = with_capabilities(listed, app.capability_names)
        done = set(cached_answers(app.pk, set(passages), pack))
        left = [size for key, size in passages.items() if key not in done]
        prompt = len(instructions(None if pack.plain else pack)) + CALL_OVERHEAD
        found[pack.key] = DomainImpact(
            pack=listed,
            sources=len(entries),
            passages=len(passages),
            read=len(passages) - len(left),
            runs=ceil(len(left) / MAX_EXTRACTION_SOURCES),
            ceiling=sum(
                (estimate(config, prompt + size, EXTRACTION_TOKENS) for size in left), Decimal(0)
            )
            if configured
            else None,
            model=config.model if configured else "",
            priced=configured and bool(config.input_rate or config.output_rate),
        )
    return found


def change_ontology(user, app, key):
    """Make `key` the application's ontology. Returns (message level, sentence).

    Refused while a run is in flight, so one version is never judged under two
    ontologies. Answers paid for under the previous one are kept in the cache,
    under its rubric, but not carried into this one: the refresh it asks for
    regenerates the graph, and `continue_extraction` keeps going until every
    passage is read under the new one. Changing back reads the kept answers.
    """
    if key not in PACKS:
        return "error", "Choose one of the listed industry domains."
    if run_in_flight(KnowledgeGraph.objects.filter(application=app).first()):
        return "info", "A graph generation is running. Change the domain once it finishes."
    before = app.ontology
    if key == before:
        return "info", f"AI extraction already follows {PACKS[key].label}."
    type(app).objects.filter(pk=app.pk).update(ontology=key)
    app.ontology = key
    audit(
        user,
        "graph.ontology_changed",
        app.pk,
        app.product.portfolio.organization,
        details={"from": before or "core", "to": key or "core"},
    )
    request_refresh(app.pk)
    plan = automatic_ai(app, KnowledgeGraph.objects.filter(application=app).first())
    return "success", (
        f"AI extraction now follows {PACKS[key].label}. The graph is being regenerated "
        + (
            f"and every source read again with {plan.model}, charged to {plan.payer.username}, "
            "in as many runs as it takes. Each version is a draft until it is published."
            if plan.on
            else f"from structure only for now: {plan.reason} AI relationships return when "
            "someone generates with a model."
        )
    )


def set_ontology(request, app, pk):
    """The Generate popup's old domain form, kept working: a real POST target that
    a bookmarked page or script may still use. Settings → Industry domain is
    where it is changed now (`domain_settings`)."""
    level, sentence = change_ontology(request.user, app, request.POST.get("ontology", ""))
    getattr(messages, level)(request, sentence)
    return redirect("graph-generate", pk=pk)


@login_required
@require_http_methods(["GET", "POST"])
def domain_settings(request, pk):
    """Settings → Industry domain: the ontology AI extraction follows, owner-only.

    It says what a change will do before anything is saved - the graph is
    regenerated, how many passages are read again and the most that can cost,
    who pays or why AI will not run, what keeps answering - and a change takes
    a ticked box saying so. A plain form: it works with JavaScript off.
    """
    from .policy import application_for

    app, grant = application_for(request.user, pk, owner=True)
    chosen, error = app.ontology, ""
    if request.method == "POST":
        chosen = request.POST.get("ontology", "")
        if request.POST.get("understood") != "on":
            error = (
                "Tick the box to confirm that the graph will be regenerated and provider "
                "charges apply."
            )
        else:
            level, sentence = change_ontology(request.user, app, chosen)
            if level != "error":
                getattr(messages, level)(request, sentence)
                return redirect("application-domain", pk=pk)
            error = sentence
    graph = KnowledgeGraph.objects.filter(application=app).select_related("auto_refresh_by").first()
    impacts = domain_impacts(app)
    current = PACKS.get(app.ontology, CORE)
    return render(
        request,
        "application_domain.html",
        {
            "application": app,
            "grant": grant,
            "current": current,
            "chosen": chosen if chosen in PACKS else app.ontology,
            "error": error,
            "choices": [impacts[pack.key] for pack in PACKS.values()],
            "progress": impacts[current.key],
            "ai_plan": automatic_ai(app, graph),
            "running": run_in_flight(graph),
            "published": published_revision(app.pk),
            "auto_publish": bool(graph and graph.auto_publish_by_id),
            "knowledge_on": feature_enabled("knowledge", app),
            "masking_on": masking_on(app),
            "max_calls": MAX_EXTRACTION_SOURCES,
        },
    )


def masking_on(app):
    """Whether this application masks personal data before storing it."""
    from .models import PersonalDataPolicy

    return PersonalDataPolicy.objects.filter(application=app, enabled=True).exists()


def continue_extraction(app_id):
    """After an AI version stopped at its call limit with passages left, arm the next run.

    One run makes at most `MAX_EXTRACTION_SOURCES` calls, so a library larger
    than that - or any library after its ontology changed, when nothing is
    cached under the new one - used to be read 25 windows at a time and then
    left: the version's fingerprint matched, so nothing asked again. Each run
    here is an automatic one, so `automatic_ai` decides it as for a source
    change - the owner's switch, the payer's grant, the credential, the budget.
    It ends: `rebuild` asks only after a run that paid for a new answer, every
    answer is cached, and a run that pays for none asks nothing.
    """
    from .models import Application

    app = (
        Application.objects.select_related("product__portfolio__organization")
        .filter(pk=app_id)
        .first()
    )
    graph = (
        KnowledgeGraph.objects.filter(application_id=app_id).select_related("auto_refresh_by").first()
    )
    if (
        app is None
        or graph is None
        or graph.status != "ready"
        or not is_live(app)
        or not feature_enabled("knowledge", app)
    ):
        return False
    if not arm_auto_refresh(app, graph, stage="Queued (reading the passages left)"):
        return False
    request_refresh(app_id, delay=CONTINUE_DELAY)
    return True


def revision_added(revision, app_id, hidden=frozenset()):
    """Sources added since this revision was saved: `revision_drift`'s blind spot.

    `hidden` - what this reader may not open - is counted by neither."""
    from .graph_store import recorded_sources

    recorded = {source["id"] for source in recorded_sources(revision)}
    known = recorded | set(hidden)
    return sum(
        1 for pk in sources_for(app_id).values_list("id", flat=True) if str(pk) not in known
    )


def revision_drift(revision, app_id, hidden=frozenset()):
    """How far a revision has moved from its sources: (changed, recorded).

    Counts the sources this revision recorded whose digest has since changed
    or which are no longer active. It cannot see sources *added* afterwards -
    the same blind spot `publish_revision` has - so it answers "how much of
    what this version read is still true", not "is this version current".

    Not blocking on drift is deliberate: answering from a published snapshot
    is the whole point. Not telling anyone was never decided on purpose, which
    is why this is also read for the revision that is currently answering.
    """
    from .graph_store import recorded_sources

    current = {str(pk): digest for pk, digest in sources_for(app_id).values_list("id", "digest")}
    recorded = [source for source in recorded_sources(revision) if source["id"] not in hidden]
    # A record with no digest cannot be shown to still read, so it counts as
    # drifted rather than raising - older revisions may predate the field.
    changed = sum(1 for source in recorded if current.get(source["id"]) != source.get("digest"))
    return changed, len(recorded)


def operations_shown(app, selected, active_graph):
    """Whether the Map of this version carries the live operations layer.

    Where ServiceOps is on, on the version that answers (published) and the
    newest one (the working graph): today's incidents beside a snapshot from
    months ago would read as what that version knew. An older version's page
    says where the layer is instead.
    """
    if not feature_enabled("service_ops", app):
        return False
    if selected is None or selected.published_at:
        return True
    return bool(active_graph and selected.pk == active_graph.version)


def revision_readable(revision, app_id):
    return revision_drift(revision, app_id)[0] == 0


#: How often a running build touches its row (`keepalive.KeepAlive`).
KEEPALIVE_SECONDS = 30

#: How long a "building" run may go quiet before it is treated as interrupted.
#:
#: A live run is never quiet that long: `rebuild` touches its row every
#: `KEEPALIVE_SECONDS` on a thread of its own, through the opaque provider call
#: too, so only a stopped worker ages - the property every other lane's
#: `KeepAlive` gives it. The window used to have to outlast the whole extraction
#: timeout (fifteen minutes), because nothing was written during a call; an
#: application whose worker died sat locked for that long. Several intervals,
#: so a delayed touch never reads as a death and re-offers Retry under a live,
#: billing run.
STALL_MINUTES = 3


def run_in_flight(graph):
    """True while a generation is queued or actively running.

    A "building" row that has not been touched for STALL_MINUTES is treated as
    interrupted rather than live, so a crashed worker cannot wedge an application
    out of ever generating again.
    """
    if graph is None or graph.status not in {"queued", "building"}:
        return False
    if graph.status == "queued":
        return True
    # A newly created row defaults to "building" without any run behind it;
    # started_at is written when a run is actually claimed, so it distinguishes
    # a live run from a placeholder.
    if graph.started_at is None:
        return False
    return graph.updated_at > timezone.now() - timedelta(minutes=STALL_MINUTES)


def stop_generation(user, app):
    """Stop a queued or running generation. Returns whether there was one.

    The run notices between model calls (`enrich_graph`'s `should_stop`) and
    saves nothing; the call in progress, if any, is finished and recorded like
    every paid call. Answers already paid for stay cached, so the next run reads
    them without charge.
    """
    stopped = KnowledgeGraph.objects.filter(
        application=app, status__in=["queued", "building"]
    ).update(
        status="failed",
        stage="Stopped",
        failure_reason=(
            f"Stopped by {user.get_username()}. Answers already paid for are kept, "
            "and the next run reuses them without charge."
        ),
        requested_provider="",
        requested_model="",
        read_again_provider="",
        read_again_model="",
        updated_at=timezone.now(),
    )
    if stopped:
        audit(user, "graph.generation_stopped", app.pk, app.product.portfolio.organization)
    return bool(stopped)


def claim_generation(user, app, provider="", model="", read_again=False):
    """Arm the graph row for one run, or say why not. Returns (claimed, reason).

    Split out of `queue_generation` because there are now two ways to ask for
    the same thing - the Generate form, and a finished Code Factory run offering
    to bring this application's knowledge back in line with the code it just
    changed. Two copies of "is a run already in flight" is exactly the drift
    that would let both finish and bill the application twice.

    It takes a user rather than a request: the second caller has no form.

    `read_again` asks the model about every passage, not only the ones with no
    cached answer (`KnowledgeGraph.read_again_model`) - how a second model is
    compared with the first. Any request replaces a read-again under way.
    """
    if model:
        # Refused here, at the button, rather than queued and failed on the
        # worker: a run with no credential can only fail, and used to say
        # "stopped unexpectedly" while the reason sat in a banner above it.
        from .ai import credential_problem

        configured = AIConfiguration.objects.filter(
            application=app, purpose="graph_generation", enabled=True
        ).first()
        problem = credential_problem(app, provider or (configured.provider if configured else ""))
        if problem:
            return False, problem
    graph, _ = KnowledgeGraph.objects.get_or_create(application=app)
    if run_in_flight(graph):
        # Re-arming the row under a live run would let both finish and bill twice.
        return False, (
            "A graph generation is already running for this application. "
            "Watch its progress below; start another once it finishes."
        )
    claimed = KnowledgeGraph.objects.filter(pk=graph.pk, status=graph.status).update(
        status="queued",
        fingerprint="",
        stage="Queued",
        started_at=timezone.now(),
        failure_reason="",
        requested_provider=provider,
        requested_model=model,
        requested_by=user,
        read_again_provider=provider if read_again and model else "",
        read_again_model=model if read_again else "",
    )
    if not claimed:
        # Something else claimed the row between the check and here.
        return False, "A graph generation was just started by someone else."
    request_refresh(app.pk, delay=timedelta(0))
    audit(
        user,
        "graph.generation_requested",
        app.pk,
        app.product.portfolio.organization,
        details={"provider": provider, "model": model or "structural only"}
        | ({"read_again": True} if read_again and model else {}),
    )
    return True, ""


def queue_generation(request, app, pk):
    """Queue a graph run, optionally enriched with a chosen model.

    The model is a per-run choice: it does not change the application's saved
    graph settings, and it is recorded on the snapshot it produces.
    """
    choice = request.POST.get("model_choice", "structural")
    if choice == "structural":
        provider, model = "", ""
    else:
        known = {value for _, group in MODEL_CHOICES for value, _ in group if value != "custom"}
        if choice not in known:
            messages.error(request, "Choose an available model.")
            return redirect("graph", pk=pk)
        provider, model = choice.split(":", 1)
        config = AIConfiguration.objects.filter(
            application=app, purpose="graph_generation", enabled=True
        ).first()
        if config is None:
            messages.error(
                request,
                "Enable Graph generation in AI settings before generating an enriched graph.",
            )
            return redirect("graph", pk=pk)
    read_again = bool(model) and request.POST.get("read_again") == "on"
    claimed, refusal = claim_generation(request.user, app, provider, model, read_again)
    if not claimed:
        messages.info(request, refusal)
        return redirect("graph", pk=pk)
    messages.success(
        request,
        f"Graph generation queued using {model}"
        + (", reading every passage again" if read_again else "")
        + ". Provider charges may apply. Publish the new version when you are happy with it."
        if model
        else "Structural graph generation queued. No AI model is used and nothing is charged.",
    )
    return redirect("graph", pk=pk)


def source_summary(app_id):
    from .source_map import summary

    return summary(app_id) if sources_for(app_id).exists() else None


@login_required
@require_http_methods(["GET", "POST"])
def graph_generate(request, pk):
    """The generate form on its own URL, so it can be a popup.

    `static/modal.js` lifts <main> out of a real page and posts the form back to
    the same address, so this must render and submit on its own - with
    JavaScript off the button is an ordinary link to an ordinary form. The POST
    path is `queue_generation`, unchanged, so the popup and the plain page
    cannot diverge.
    """
    from .ai import credential_problem

    app, grant = access(request.user, pk, "knowledge")
    if grant.role not in {"owner", "contributor"}:
        raise PermissionDenied("Only an owner or contributor may generate a graph.")
    if request.method == "POST":
        access(request.user, pk, "knowledge", write=True)
        if request.POST.get("action") == "auto_refresh":
            # Owner-only: it commits the application to spending on its own.
            if grant.role != "owner":
                raise PermissionDenied("Only an owner may switch automatic refresh.")
            return set_auto_refresh(request, app, pk)
        if request.POST.get("action") == "ontology":
            # Owner-only: it decides what every later AI run is paid to read.
            if grant.role != "owner":
                raise PermissionDenied("Only an owner may change the industry domain.")
            return set_ontology(request, app, pk)
        return queue_generation(request, app, pk)
    graph = KnowledgeGraph.objects.filter(application=app).select_related("auto_refresh_by").first()
    saved = AIConfiguration.objects.filter(
        application=app, purpose="graph_generation", enabled=True
    ).first()
    return render(
        request,
        "graph_generate.html",
        {
            "application": app,
            "grant": grant,
            "graph": graph,
            "ai_plan": automatic_ai(app, graph),
            # The saved model is selected: AI is the default here too, and
            # structural only is something a person picks on purpose - unless
            # the saved model cannot be reached, when pre-selecting it offered
            # a button that could only fail.
            "default_choice": f"{saved.provider}:{saved.model}"
            if saved and credential_problem(app, saved.provider) is None
            else "structural",
            "credential_problem": credential_problem(app, saved.provider) if saved else None,
            "model_choices": MODEL_CHOICES,
            "has_versions": GraphRevision.objects.filter(application=app).exists(),
            # Said, never enforced: a source that needs work still goes in.
            "source_summary": source_summary(app.pk),
            "graph_ai_configured": AIConfiguration.objects.filter(
                application=app, purpose="graph_generation", enabled=True
            ).exists(),
            "ontology": PACKS.get(app.ontology, CORE),
            "read_again": read_again_offer(app),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def graph_view(request, pk):
    app, grant = access(request.user, pk, "knowledge")
    if request.method == "POST":
        access(request.user, pk, "knowledge", write=True)
        action = request.POST.get("action")
        if action == "publish":
            # The Versions table opens the release check (`release_view`); this
            # is the same publish for a form posted from before it existed.
            from .release import publish, published

            number = request.POST.get("version", "")
            try:
                revision, report = publish(
                    request.user, app, int(number), request.POST.get("reason", "")
                )
            except (TypeError, ValueError):
                return HttpResponse("Invalid graph version.", status=400)
            except ValidationError as error:
                messages.error(request, " ".join(error.messages))
                return redirect(f"{reverse('graph', args=[pk])}?tab=versions")
            published(request, app, revision, report)
            return redirect(f"{reverse('graph', args=[pk])}?tab=versions")
        if action == "generate":
            return queue_generation(request, app, pk)
        if action == "stop":
            if grant.role not in {"owner", "contributor"}:
                raise PermissionDenied("Only an owner or contributor may stop a generation.")
            if stop_generation(request.user, app):
                messages.success(
                    request,
                    "Stopping. The call in progress, if any, finishes and is recorded; nothing "
                    "else is sent and no version is saved.",
                )
            else:
                messages.info(request, "There is no generation running to stop.")
            return redirect("graph", pk=pk)
        if action != "retry":
            return HttpResponse("Unknown graph action.", status=400)
        if run_in_flight(KnowledgeGraph.objects.filter(application=app).first()):
            messages.info(request, "That generation is still running. Watch its progress below.")
            return redirect("graph", pk=pk)
        target = KnowledgeGraph.objects.filter(application=app, status__in=["failed", "building"])
        if target.filter(status="building").exists():
            target = target.filter(updated_at__lt=timezone.now() - timedelta(minutes=STALL_MINUTES))
        queued = target.update(status="queued", fingerprint="", stage="Queued")
        if queued:
            request_refresh(app.pk, delay=timedelta(0))
        messages.success(
            request,
            "Eligible failed or interrupted graph generation queued. Provider charges may apply."
            if queued
            else "There is no failed or interrupted generation to retry.",
        )
        return redirect("graph", pk=pk)
    active_graph = KnowledgeGraph.objects.filter(application=app).first()
    graph = active_graph
    current = bool(graph and graph.status == "ready" and graph.fingerprint == fingerprint(pk))
    selected = None
    version_number = request.GET.get("version")
    if version_number:
        if not version_number.isdecimal() or len(version_number) > 9:
            return HttpResponse("Invalid graph version.", status=400)
        selected = get_object_or_404(GraphRevision, application=app, number=int(version_number))
        current = revision_readable(selected, pk)
        graph = selected
    # Requesting a regenerate clears the working graph's fingerprint, which used to
    # blank this whole screen until the run finished - and strand the user if it
    # failed. The last good version is still perfectly viewable, and the published
    # one is what Chat answers from regardless, so keep showing it and report the
    # run in a banner instead of replacing the workspace with it.
    showing_fallback = False
    if not current and selected is None:
        fallback = published_revision(pk) or (
            GraphRevision.objects.filter(application=app).order_by("-number").first()
        )
        if fallback and revision_readable(fallback, pk):
            graph, selected, current, showing_fallback = fallback, fallback, True, True
    status = (
        "ready"
        if current
        else (
            "unavailable"
            if selected
            else "failed"
            if active_graph and active_graph.status == "failed"
            else "idle"
            if active_graph and active_graph.status == "idle"
            else "building"
        )
    )
    if selected is None and current:
        selected = GraphRevision.objects.filter(pk=graph.version, application=app).first()
    # Everything drawn or exported below is this person's copy (`for_viewer`).
    hidden = hidden_sources(app, request.user)
    data = for_viewer(graph.data, hidden) if graph and current else None
    readable = sources_for(pk).exclude(pk__in=hidden) if hidden else sources_for(pk)
    quality = quality_for(graph.quality, data, hidden, readable.count()) if data else None
    if request.GET.get("format") == "json":
        if not current:
            return JsonResponse({"status": status}, status=409)
        response = HttpResponse(
            json.dumps(
                {
                    "application_id": str(app.pk),
                    "version": str(graph.version),
                    "version_number": selected.number if selected else None,
                    "fingerprint": graph.fingerprint,
                    "graph": data,
                    "quality": quality,
                }
            ),
            content_type="application/json",
        )
        response["Content-Disposition"] = f'attachment; filename="graph-{app.pk}.json"'
        return response
    if data:
        from .presenting import note

        # A page that says the Map is still being drawn has not shown one.
        note(request, "map")
    published = published_revision(pk)
    latest_revision = GraphRevision.objects.filter(application=app).first()
    # Drift on the revision that is actually answering. Display only - the
    # answer still comes from the snapshot, which is the point of publishing.
    published_changed, published_total = (
        revision_drift(published, pk, hidden) if published else (0, 0)
    )
    published_added = revision_added(published, pk, hidden) if published else 0
    # The Sources rail reuses the documents screen's own gating rather than
    # reimplementing it, so one set of rules governs both places.
    from .documents import LinkForm, intake_enabled
    from .link_sources import sharepoint_available
    from .personal import map_list
    from .source_library import lane_running

    can_upload = bool(
        intake_enabled()
        and feature_enabled("document_uploads", app)
        and grant.role in {"owner", "contributor"}
    )
    recent_documents = list(
        Document.objects.filter(application=app)
        .exclude(status="deleted")
        .order_by("-created_at")[:12]
    )
    document_total = Document.objects.filter(application=app).exclude(status="deleted").count()
    # A connector import is a source with no Document behind it, so the rail's
    # own list can never be the source count. Counted rather than subtracted:
    # a document whose conversion failed has no entry either, so the two
    # totals do not differ by one thing.
    imported_total = KnowledgeEntry.objects.filter(
        application=app, active=True, document__isnull=True
    ).count()
    tab = request.GET.get("tab", "graph")
    if tab not in {"graph", "quality", "versions"}:
        tab = "graph"
    health = None
    graph_themes = graph_overview = None
    operations_layer = False
    if graph and current:
        from .graph_quality import health_report, node_themes

        health = health_report(data, quality)
        if tab == "graph":
            # The canvas colours by the same Graphify themes the Quality table
            # lists. A clustering failure falls back to colouring by kind; it is
            # never a reason not to show the graph.
            try:
                graph_themes = node_themes(data)
            except Exception:
                logger.warning("graph_themes_failed", extra={"event": "graph_themes_failed"})
            graph_overview = graph_map(pk, data)
            operations_layer = operations_shown(app, selected, active_graph)
            if operations_layer:
                # One graph screen: the live operations layer is laid onto the
                # Map (`ops_graph.map_layer`). Like the themes, a failure there
                # is logged and the Map is drawn without it.
                from .ops_graph import map_layer

                try:
                    graph_overview = map_layer(app, graph_overview, request.user)
                except Exception:
                    logger.warning(
                        "operations_layer_failed", extra={"event": "operations_layer_failed"}
                    )
    versions = Paginator(GraphRevision.objects.filter(application=app).defer("data"), 20).get_page(
        request.GET.get("page")
    )
    if tab == "versions":
        # One query for the page's scores, not one per row.
        from .benchmark import latest_runs

        scores = latest_runs(app, list(versions.object_list))
        for revision in versions.object_list:
            revision.benchmark = scores.get(revision.pk)
    glance = quality_notes = quality_summary = reading = sources_drawn = None
    if tab == "quality" and health:
        # Benchmark is no longer a tab of its own: this version's score is one
        # of the Quality headlines, and its questions open as a popup.
        from .benchmark import latest_runs
        from .graph_quality import ai_reading, at_a_glance, notes, quality_overview, source_map

        scored = latest_runs(app, [selected]).get(selected.pk) if selected else None
        glance = at_a_glance(health, quality, readable.count(), scored)
        quality_summary = quality_overview(health, glance, quality)
        quality_notes = notes(graph.quality.get("warnings"))
        reading = ai_reading(graph.quality)
        sources_drawn = source_map(health["documents"])
    trend = capability_coverage = None
    if tab == "quality":
        from .capabilities import bars, coverage
        from .graph_trend import trend as version_trend

        trend = version_trend(app)
        capability_coverage = bars(coverage(app, published)) if app.capability_names else None
    return render(
        request,
        "graph.html",
        {
            "application": app,
            "grant": grant,
            "graph": graph if current else None,
            "graph_data": data,
            "graph_status": status,
            "selected_revision": selected,
            "code_links_enabled": feature_enabled("code_graph", app),
            "knowledge_view": tab,
            "operations_built_at": parse_datetime(
                ((graph_overview or {}).get("operations") or {}).get("built_at") or ""
            ),
            "operations_held_back": tab == "graph" and bool(graph_overview)
            and feature_enabled("service_ops", app) and not operations_layer,
            "trend": trend,
            "capability_coverage": capability_coverage,
            "active_version": active_graph.version if active_graph else None,
            "versions": versions,
            "source_count": readable.count(),
            "graph_quality": quality,
            # Another version's size counts records this person may not open.
            "sizes_hidden": bool(hidden),
            "published": published,
            "latest_revision": latest_revision,
            "published_changed": published_changed,
            "published_added": published_added,
            "published_total": published_total,
            "is_published": bool(selected and selected.published_at),
            "ai_plan": automatic_ai(app, KnowledgeGraph.objects.filter(application=app).first()),
            "model_choices": MODEL_CHOICES,
            "graph_ai_configured": AIConfiguration.objects.filter(
                application=app, purpose="graph_generation", enabled=True
            ).exists(),
            "generating": bool(active_graph and active_graph.status in {"queued", "building"}),
            # Progress for a live run, and whether a retry is even possible: the
            # page must not offer a button that would start a second paid run.
            "run": active_graph if run_in_flight(active_graph) else None,
            "run_card": graph_progress.card(active_graph, counted=not hidden)
            if run_in_flight(active_graph)
            else None,
            "run_model": (active_graph.requested_model or "structural only")
            if active_graph
            else "",
            "showing_fallback": showing_fallback,
            "failure_reason": active_graph.failure_reason if active_graph else "",
            "run_failed": bool(
                active_graph and active_graph.status == "failed" and not run_in_flight(active_graph)
            ),
            "can_retry": bool(
                active_graph
                and not run_in_flight(active_graph)
                and active_graph.status in {"failed", "building"}
            ),
            "health": health,
            "glance": glance,
            "quality_notes": quality_notes,
            "quality_summary": quality_summary,
            "ai_reading": reading,
            "source_map": sources_drawn,
            "can_write": grant.role in {"owner", "contributor"},
            "graph_themes": graph_themes,
            "graph_map": graph_overview,
            # The simple view's list of the same links, and whether anything draws maps.
            "map_list": map_list(graph_overview) if app.simple_view else None,
            "map_worker_quiet": app.simple_view
            and run_in_flight(active_graph)
            and not lane_running("graph"),
            "can_upload": can_upload,
            "recent_documents": recent_documents,
            "link_form": LinkForm(),
            "sharepoint_ready": sharepoint_available(app),
            "document_total": document_total,
            "imported_total": imported_total,
            "pending_documents": Document.objects.filter(
                application=app, status__in=Document.IN_FLIGHT
            ).count(),
        },
    )
