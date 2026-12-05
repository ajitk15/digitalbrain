"""Business capabilities: an organization's L1/L2/L3 hierarchy, and what serves each.

An architecture review asked for applications, domains and capabilities to be
mapped the same way across many applications. This is that map, kept by rules
and people, never by a model:

- **The hierarchy belongs to the organization** (`Capability`). Its
  administrators add, rename, move and retire capabilities, or import a CSV.
  A capability with no parent is L1, its children L2, and so on to any depth.
  Nothing here grants anything: administering the tree opens no application.
- **An application's owner maps it to the capabilities it serves**
  (`ApplicationCapability`). That mapping is the only thing that changes what
  AI extraction reads: the mapped capabilities and those under them are written
  to `Application.capability_names` (`refresh`), and `ontology.with_capabilities`
  adds a Capability type and its two relations to the prompt, the cache rubric
  and the fingerprint. An application mapped to nothing reads exactly as before.
- **A source's capability is detected by rule, and a person's choice wins**
  (`of`). The rule reads the source's own title and headings for a capability's
  name, code or keywords, and chooses one only when it is clearly ahead - a
  source that names two is tagged with neither. Failing that, an application
  serving exactly one capability lends it to every source. Each answer says
  which it was and which lines chose it, like a document's type.
- **Answers may rank the question's capability first** (`boost`, Phase 2 of the
  review). Off unless an owner switches it on, and with no match or no tags the
  order is exactly the order without it.

Renaming or retiring a capability changes the list mapped applications offer
their model, so their next AI run reads every passage again; answers already
paid for under a list are kept under it (`graph_ai.rubric`).
"""

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction

from .document_types import MARKDOWN_HEADING

#: A source needs this much evidence, and this far ahead of the next
#: capability, to be tagged by rule. A title naming one is enough by itself.
MIN_SCORE = 3
MIN_MARGIN = 2
TITLE_WEIGHT = 3
HEADING_WEIGHT = 1
#: How much of a source without headings - a ticket, a record - is read.
OPENING = 600
#: Headings past this many are not read: a long handbook names everything.
MAX_HEADINGS = 60
#: The deepest level the screens draw; the model allows more.
MAX_LEVEL = 6
CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
CSV_HEADER = ("code", "name", "parent_code", "keywords")
MAX_IMPORT_ROWS = 1000


@dataclass(frozen=True)
class Node:
    """One capability as the screens and the rules read it."""

    id: str
    code: str
    name: str
    parent_id: str
    level: int
    keywords: tuple
    active: bool
    description: str = ""


@dataclass
class Tree:
    """An organization's capabilities, parents before children."""

    nodes: list
    by_id: dict = field(default_factory=dict)
    children: dict = field(default_factory=dict)

    def __post_init__(self):
        self.by_id = {node.id: node for node in self.nodes}
        self.children = defaultdict(list)
        for node in self.nodes:
            self.children[node.parent_id].append(node)

    def below(self, node_id):
        """The capability and every one under it, active or not."""
        found, queue = [], [node_id]
        while queue:
            current = queue.pop(0)
            if current in self.by_id:
                found.append(current)
            queue.extend(child.id for child in self.children.get(current, ()))
        return found

    def above(self, node_id):
        """The capability's parents, nearest first."""
        found, current = [], self.by_id.get(node_id)
        while current and current.parent_id in self.by_id:
            current = self.by_id[current.parent_id]
            found.append(current.id)
        return found

    def path(self, node_id):
        """"Care delivery › Patient access › Scheduling"."""
        names = [self.by_id[i].name for i in reversed(self.above(node_id))]
        return " › ".join(names + [self.by_id[node_id].name])


def tree(organization_id):
    """The organization's capabilities as a tree, retired ones included."""
    from .models import Capability

    rows = list(
        Capability.objects.filter(organization_id=organization_id).values(
            "id", "code", "name", "parent_id", "keywords", "active", "description", "position"
        )
    )
    by_parent = defaultdict(list)
    for row in rows:
        by_parent[str(row["parent_id"]) if row["parent_id"] else ""].append(row)
    ordered = []

    def visit(parent, level):
        for row in sorted(by_parent.get(parent, ()), key=lambda r: (r["position"], r["code"])):
            ordered.append(
                Node(
                    id=str(row["id"]),
                    code=row["code"],
                    name=row["name"],
                    parent_id=parent,
                    level=level,
                    keywords=tuple(_keywords(row["keywords"])),
                    active=row["active"],
                    description=row["description"],
                )
            )
            visit(str(row["id"]), level + 1)

    visit("", 1)
    return Tree(ordered)


def _keywords(text):
    return [word.strip() for word in (text or "").split(",") if word.strip()]


def mapped_ids(app):
    """The capabilities the owner mapped this application to, as ids."""
    from .models import ApplicationCapability

    return {
        str(pk)
        for pk in ApplicationCapability.objects.filter(application=app).values_list(
            "capability_id", flat=True
        )
    }


def served(app, found=None):
    """The active capabilities this application serves: those mapped and every
    one under them, parents first - what extraction and the rules may name."""
    found = found or tree(app.organization_id)
    chosen = set()
    for pk in mapped_ids(app):
        chosen.update(found.below(pk))
    return [node for node in found.nodes if node.id in chosen and node.active]


def prompt_line(node):
    return f"{node.name} ({node.code})"


def refresh(app):
    """Write what extraction reads after a mapping or a capability changed.

    Returns True when it changed, and then asks the graph lane to look again:
    the fingerprint now names another list.
    """
    from .graphs import request_refresh
    from .models import Application

    lines = "\n".join(sorted(prompt_line(node) for node in served(app)))
    if lines == app.capability_names:
        return False
    Application.objects.filter(pk=app.pk).update(capability_names=lines)
    app.capability_names = lines
    transaction.on_commit(lambda: request_refresh(app.pk))
    return True


def refresh_organization(organization_id):
    """`refresh` every application mapped to one of the organization's capabilities."""
    from .models import Application

    ids = set(
        Application.objects.filter(
            capability_links__capability__organization_id=organization_id
        ).values_list("pk", flat=True)
    ) | set(
        Application.objects.filter(product__portfolio__organization_id=organization_id)
        .exclude(capability_names="")
        .values_list("pk", flat=True)
    )
    return sum(refresh(app) for app in Application.objects.filter(pk__in=ids))


# ── the rules ────────────────────────────────────────────────────────────────


def phrases(node):
    """The words that name a capability: its name, its code and its keywords."""
    found = [node.name, *node.keywords]
    if len(node.code) >= 3:
        found.append(node.code)
    return [p for p in dict.fromkeys(p.strip() for p in found) if p]


#: Separators a file name or a code uses between words: "deployment-runbook.md"
#: names deployment, and "CD.PA" is the same code wherever it is written.
SEPARATORS = re.compile(r"[-_/.]+")


def _normal(text):
    return " ".join(SEPARATORS.sub(" ", text.casefold()).split())


def _pattern(phrase):
    return re.compile(r"(?<!\w)" + re.escape(_normal(phrase)) + r"(?!\w)")


_PATTERNS = {}


def named(phrase, text):
    """True when `text` names `phrase` as whole words, any case or separator."""
    pattern = _PATTERNS.get(phrase)
    if pattern is None:
        pattern = _PATTERNS[phrase] = _pattern(phrase)
    return bool(pattern.search(_normal(text)))


def headings(text):
    """A source's headings, or its opening when it has none."""
    found = []
    for line in (text or "").splitlines():
        match = MARKDOWN_HEADING.match(line.strip())
        if match:
            found.append(match.group(2))
            if len(found) >= MAX_HEADINGS:
                break
    return found or [(text or "")[:OPENING]]


@dataclass(frozen=True)
class Detection:
    capability: str
    score: int
    lines: tuple


def choose(scores, nodes, found, minimum, margin):
    """The one capability clearly ahead, or None.

    A parent named beside its own child is not a rival: the deeper one is the
    more exact answer, so ancestors of another candidate are set aside first.
    """
    candidates = {pk: score for pk, score in scores.items() if score >= minimum}
    for pk in list(candidates):
        if any(pk in found.above(other) for other in candidates if other != pk):
            candidates.pop(pk)
    ranked = sorted(candidates.items(), key=lambda item: (-item[1], nodes[item[0]].code))
    if not ranked:
        return None
    if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < margin:
        return None
    return ranked[0]


def detect(title, content, nodes, found):
    """The capability a source's own title and headings name, or None."""
    scores, lines = Counter(), defaultdict(list)
    heads = headings(content)
    for node in nodes:
        for phrase in phrases(node):
            if named(phrase, title or ""):
                scores[node.id] += TITLE_WEIGHT
                lines[node.id].append(title)
            for line in heads:
                if named(phrase, line):
                    scores[node.id] += HEADING_WEIGHT
                    lines[node.id].append(line.strip())
                    break
    chosen = choose(scores, {n.id: n for n in nodes}, found, MIN_SCORE, MIN_MARGIN)
    if chosen is None:
        return None
    pk, score = chosen
    return Detection(pk, score, tuple(dict.fromkeys(lines[pk]))[:3])


def matched(question, nodes, found):
    """The capability a question names, or None: any phrase counts, once."""
    scores = Counter()
    for node in nodes:
        scores[node.id] = sum(1 for phrase in phrases(node) if named(phrase, question or ""))
    chosen = choose(scores, {n.id: n for n in nodes}, found, 1, 1)
    return chosen[0] if chosen else None


@dataclass(frozen=True)
class Answer:
    """A source's capability and why: "person", "rule" or "application"."""

    capability: object  # Node or None
    source: str
    lines: tuple = ()
    detected: object = None  # what the rules would choose, when a person chose


def of(entry, app=None, found=None, nodes=None):
    """The capability a source serves: a person's choice, else the rules', else
    the application's only one. `Answer(None, "")` when none applies."""
    app = app or entry.application
    found = found or tree(app.organization_id)
    nodes = nodes if nodes is not None else served(app, found)
    if not nodes:
        return Answer(None, "")
    rule = detect(entry.title, entry.content, nodes, found)
    detected = found.by_id.get(rule.capability) if rule else None
    if entry.capability_id and str(entry.capability_id) in found.by_id:
        return Answer(found.by_id[str(entry.capability_id)], "person", detected=detected)
    if rule:
        return Answer(detected, "rule", rule.lines)
    top = [pk for pk in mapped_ids(app) if pk in found.by_id and found.by_id[pk].active]
    if len(top) == 1:
        return Answer(found.by_id[top[0]], "application")
    return Answer(None, "")


#: (application, capability list, entry, digest) -> the capability id the
#: rules chose, or "". A function of exactly those, so a process keeps them.
_TAGS = {}
TAG_CACHE_SIZE = 20000


def tagged(app):
    """{source id: (capability id, "person" | "rule" | "application")} for the
    application's active sources that have one.

    Only the sources whose text, or the capability list, changed since this
    process last read them are read again.
    """
    from .models import KnowledgeEntry

    if not app.capability_names:
        return {}
    found = tree(app.organization_id)
    nodes = served(app, found)
    if not nodes:
        return {}
    top = [pk for pk in mapped_ids(app) if pk in found.by_id and found.by_id[pk].active]
    fallback = top[0] if len(top) == 1 else ""
    rows = list(
        KnowledgeEntry.objects.filter(application=app, active=True).values_list(
            "pk", "digest", "capability_id"
        )
    )
    rules, missing = {}, {}
    for pk, digest, chosen in rows:
        key = (str(app.pk), app.capability_names, str(pk), digest)
        if key in _TAGS:
            rules[str(pk)] = _TAGS[key]
        elif not (chosen and str(chosen) in found.by_id):
            missing[pk] = key
    if missing:
        if len(_TAGS) > TAG_CACHE_SIZE:
            _TAGS.clear()
        for pk, title, content in KnowledgeEntry.objects.filter(pk__in=list(missing)).values_list(
            "pk", "title", "content"
        ):
            rule = detect(title, content, nodes, found)
            _TAGS[missing[pk]] = rules[str(pk)] = rule.capability if rule else ""
    result = {}
    for pk, _, chosen in rows:
        if chosen and str(chosen) in found.by_id:
            result[str(pk)] = (str(chosen), "person")
        elif rules.get(str(pk)):
            result[str(pk)] = (rules[str(pk)], "rule")
        elif fallback:
            result[str(pk)] = (fallback, "application")
    return result


def tags(app):
    """{source id: capability id}, however each was decided."""
    return {pk: capability for pk, (capability, _) in tagged(app).items()}


# ── ranking (Phase 2) ────────────────────────────────────────────────────────


def ranking_on(app_id):
    from .models import KnowledgeGraph

    return KnowledgeGraph.objects.filter(
        application_id=app_id, capability_ranking=True
    ).exists()


def preferred(app_id, question):
    """The sources an answer should rank first for this question: those tagged
    with the capability it names or one under it. Empty - nothing moves - when
    ranking is off, no capability is mapped or the question names none."""
    from .models import Application

    if not question or not ranking_on(app_id):
        return frozenset()
    app = Application.objects.filter(pk=app_id).first()
    if app is None or not app.capability_names:
        return frozenset()
    found = tree(app.organization_id)
    nodes = served(app, found)
    chosen = matched(question, nodes, found)
    if chosen is None:
        return frozenset()
    wanted = set(found.below(chosen))
    return frozenset(pk for pk, tag in tags(app).items() if tag in wanted)


def boost(items, preferred_ids, source_of):
    """`items` with those whose source is preferred first, otherwise in order.

    A stable sort on one key, so with nothing preferred - or everything - the
    order is exactly the order it was given.
    """
    if not preferred_ids:
        return items
    return sorted(items, key=lambda item: 0 if str(source_of(item)) in preferred_ids else 1)


# ── coverage ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Coverage:
    node: Node
    path: str
    person: int
    rule: int
    application: int
    entities: int

    @property
    def total(self):
        return self.person + self.rule + self.application


def coverage(app, published=None):
    """Per capability this application serves: sources tagged by a person, by
    the rules and by the application's single capability, and the Capability
    entities with that name in the published version. Counts only."""
    from .ontology import normalise

    found = tree(app.organization_id)
    nodes = served(app, found)
    if not nodes:
        return []
    by = Counter(tagged(app).values())
    entities = Counter()
    if published is not None:
        names = {normalise(node.name): node.id for node in nodes}
        for node in published.data.get("nodes", []):
            if node.get("type") == "Capability":
                hit = names.get(normalise(node.get("label", "")))
                if hit:
                    entities[hit] += 1
    return [
        Coverage(
            node,
            found.path(node.id),
            by[(node.id, "person")],
            by[(node.id, "rule")],
            by[(node.id, "application")],
            entities[node.id],
        )
        for node in nodes
    ]


def bars(rows):
    """Each coverage row's segments as a share of the largest row, so rows compare.

    Whole percentages, for the stylesheet's width classes; a segment with any
    source is at least 1% so it never vanishes.
    """
    top = max((row.total for row in rows), default=0)

    def share(count):
        return max(1, round(100 * count / top)) if count and top else 0

    return [
        {
            "row": row,
            "person": share(row.person),
            "rule": share(row.rule),
            "application": share(row.application),
        }
        for row in rows
    ]


# ── changes, each audited ────────────────────────────────────────────────────


def _clean(form):
    code = (form.get("code") or "").strip()
    name = " ".join((form.get("name") or "").split())
    if not CODE.match(code):
        raise ValidationError(
            "A code is 1-40 letters, digits, dots, dashes or underscores, such as CD.PA.SCH."
        )
    if not name or len(name) > 120:
        raise ValidationError("A capability needs a name of at most 120 characters.")
    keywords = ", ".join(_keywords(form.get("keywords")))[:300]
    description = (form.get("description") or "").strip()[:2000]
    return code, name, keywords, description


def _parent(organization, code_or_id, exclude=None):
    from .models import Capability

    value = (code_or_id or "").strip()
    if not value:
        return None
    query = Capability.objects.filter(organization=organization)
    parent = query.filter(code=value).first()
    if parent is None:
        try:
            parent = query.filter(pk=value).first()
        except (ValidationError, ValueError):
            parent = None
    if parent is None:
        raise ValidationError(f"No capability {value} in this organization.")
    if exclude is not None:
        found = tree(organization.pk)
        if str(parent.pk) in found.below(str(exclude.pk)):
            raise ValidationError("A capability cannot sit under itself or one under it.")
    if parent_level(parent) >= MAX_LEVEL:
        raise ValidationError(f"Capabilities go {MAX_LEVEL} levels deep at most.")
    return parent


def parent_level(capability):
    level, current = 1, capability
    while current.parent_id:
        current = current.parent
        level += 1
    return level


def create(user, organization, form):
    from .models import Capability
    from .services import audit

    code, name, keywords, description = _clean(form)
    if Capability.objects.filter(organization=organization, code=code).exists():
        raise ValidationError(f"{code} is already a capability here.")
    parent = _parent(organization, form.get("parent"))
    with transaction.atomic():
        capability = Capability.objects.create(
            organization=organization,
            parent=parent,
            code=code,
            name=name,
            keywords=keywords,
            description=description,
            position=Capability.objects.filter(organization=organization, parent=parent).count(),
        )
        audit(user, "capability.created", capability.pk, organization, {"code": code})
    return capability


def change(user, organization, capability, form):
    from .models import Capability
    from .services import audit

    code, name, keywords, description = _clean(form)
    if (
        Capability.objects.filter(organization=organization, code=code)
        .exclude(pk=capability.pk)
        .exists()
    ):
        raise ValidationError(f"{code} is already a capability here.")
    parent = _parent(organization, form.get("parent"), exclude=capability)
    changed = [
        name_
        for name_, old, new in (
            ("code", capability.code, code),
            ("name", capability.name, name),
            ("keywords", capability.keywords, keywords),
            ("description", capability.description, description),
            ("parent", capability.parent_id, parent.pk if parent else None),
        )
        if old != new
    ]
    if not changed:
        return capability
    with transaction.atomic():
        capability.code, capability.name = code, name
        capability.keywords, capability.description, capability.parent = (
            keywords,
            description,
            parent,
        )
        capability.save()
        audit(
            user, "capability.changed", capability.pk, organization, {"fields": changed}
        )
        refresh_organization(organization.pk)
    return capability


def set_active(user, organization, capability, active):
    from .services import audit

    if capability.active == active:
        return
    with transaction.atomic():
        capability.active = active
        capability.save(update_fields=["active"])
        audit(
            user,
            "capability.restored" if active else "capability.retired",
            capability.pk,
            organization,
            {"code": capability.code},
        )
        refresh_organization(organization.pk)


def import_csv(user, organization, text):
    """Add or update capabilities from `code,name,parent_code,keywords` rows.

    All or nothing: a row that does not hold refuses the whole import and says
    which. A parent may come later in the file. Returns (added, updated).
    """
    from .models import Capability
    from .services import audit

    reader = csv.reader(io.StringIO(text or ""))
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if rows and tuple(cell.strip().casefold() for cell in rows[0][:4]) == CSV_HEADER:
        rows = rows[1:]
    if not rows:
        raise ValidationError("Paste at least one row: code, name, parent code, keywords.")
    if len(rows) > MAX_IMPORT_ROWS:
        raise ValidationError(f"At most {MAX_IMPORT_ROWS} rows at a time.")
    parsed, seen = [], set()
    for number, row in enumerate(rows, start=1):
        cells = [cell.strip() for cell in row] + ["", "", "", ""]
        form = {"code": cells[0], "name": cells[1], "keywords": cells[3]}
        try:
            code, name, keywords, _ = _clean(form)
        except ValidationError as error:
            raise ValidationError(f"Row {number}: {error.messages[0]}") from None
        if code in seen:
            raise ValidationError(f"Row {number}: {code} appears twice.")
        seen.add(code)
        parsed.append((number, code, name, cells[2], keywords))
    existing = {c.code: c for c in Capability.objects.filter(organization=organization)}
    known = set(existing) | seen
    for number, code, _, parent_code, _ in parsed:
        if parent_code and parent_code not in known:
            raise ValidationError(f"Row {number}: no capability {parent_code} to sit under.")
        if parent_code == code:
            raise ValidationError(f"Row {number}: {code} cannot sit under itself.")
    added = updated = 0
    with transaction.atomic():
        for _, code, name, _, keywords in parsed:
            if code in existing:
                capability = existing[code]
                if (capability.name, capability.keywords) != (name, keywords):
                    capability.name, capability.keywords = name, keywords
                    capability.save(update_fields=["name", "keywords"])
                    updated += 1
            else:
                existing[code] = Capability.objects.create(
                    organization=organization, code=code, name=name, keywords=keywords
                )
                added += 1
        for position, (_, code, _, parent_code, _) in enumerate(parsed):
            capability = existing[code]
            parent = existing.get(parent_code) if parent_code else None
            if capability.parent_id != (parent.pk if parent else None) or (
                capability.position != position
            ):
                capability.parent, capability.position = parent, position
                capability.save(update_fields=["parent", "position"])
        found = tree(organization.pk)
        for node in found.nodes:
            if node.level > MAX_LEVEL:
                raise ValidationError(f"{node.code} is deeper than {MAX_LEVEL} levels.")
            if node.id in found.above(node.id):
                raise ValidationError(f"{node.code} sits under itself.")
        if len(found.nodes) != len(existing):
            raise ValidationError("The import would leave a capability under itself.")
        audit(
            user,
            "capability.imported",
            organization.pk,
            organization,
            {"added": added, "updated": updated},
        )
        refresh_organization(organization.pk)
    return added, updated


def set_mapping(user, app, capability_ids):
    """Map the application to exactly these capabilities of its organization."""
    from .models import ApplicationCapability, Capability
    from .services import audit

    wanted = set(
        str(pk)
        for pk in Capability.objects.filter(
            organization_id=app.organization_id, active=True, pk__in=list(capability_ids)
        ).values_list("pk", flat=True)
    )
    before = mapped_ids(app)
    if wanted == before:
        return False
    with transaction.atomic():
        ApplicationCapability.objects.filter(application=app).exclude(
            capability_id__in=wanted
        ).delete()
        for pk in wanted - before:
            ApplicationCapability.objects.create(application=app, capability_id=pk)
        audit(
            user,
            "application.capabilities_set",
            app.pk,
            app.product.portfolio.organization,
            {"capabilities": len(wanted)},
        )
        refresh(app)
    return True


def set_ranking(user, app, enabled):
    from .models import KnowledgeGraph
    from .services import audit

    graph, _ = KnowledgeGraph.objects.get_or_create(application=app)
    if graph.capability_ranking == enabled:
        return False
    KnowledgeGraph.objects.filter(pk=graph.pk).update(capability_ranking=enabled)
    audit(
        user,
        "knowledge.capability_ranking_on" if enabled else "knowledge.capability_ranking_off",
        app.pk,
    )
    return True


def set_source(user, app, entry, capability_id):
    """A person's capability for a source; blank goes back to the rules."""
    from .models import KnowledgeEntry
    from .services import audit

    chosen = None
    if capability_id:
        allowed = {node.id for node in served(app)}
        if str(capability_id) not in allowed:
            raise ValidationError("Choose one of the capabilities this application serves.")
        chosen = capability_id
    if str(entry.capability_id or "") == str(chosen or ""):
        return False
    with transaction.atomic():
        KnowledgeEntry.objects.filter(pk=entry.pk).update(capability_id=chosen)
        entry.capability_id = chosen
        audit(
            user,
            "knowledge.capability_set",
            entry.pk,
            details={"capability": str(chosen) if chosen else "detected"},
        )
    return True
