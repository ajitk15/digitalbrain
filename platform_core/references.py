"""What a reference is, and where a source defines one - for the graph and the source map alike.

One definition, so the source map's "connected" and the graph's reference
nodes can never disagree about what BR-05 is or which source defines it.
Read by rules, never a model.
"""

import re
from collections import Counter

#: A reference as documents write them: BR-05, C-09, NFR-06, ADR-0002,
#: INC-2026-0814. Upper case, one to six letters, up to four digits a group.
REFERENCE = re.compile(r"(?<![\w-])([A-Z]{1,6})((?:-\d{1,4})+)(?![\w-])")
#: Standards, encodings and severities name a kind of thing, not one thing.
#: `ticket_quality.NOT_REQUIREMENTS`, plus SEV.
NOT_REFERENCES = {"ISO", "UTF", "SHA", "TLS", "HTTP", "UTC", "SEV", "RFC"}
#: Lines of one source starting with a prefix before that prefix is its list.
LIST_LINES = 3
#: A ServiceNow record's number: INC0010001, CHG0030001, KB0010001. No hyphen,
#: so `REFERENCE` never reads one; the Map links records through them.
RECORD_NUMBER = re.compile(
    r"(?<![\w-])(?:INC|CHG|PRB|KB|RITM|REQ|SCTASK|CTASK|TASK)\d{5,10}(?![\w-])"
)
#: An imported record's header names its own key (`connector_kinds.header`).
KEY_LINE = re.compile(r"^Key: (\S+)\s*$")
#: How far into a source its header can be.
HEADER_LINES = 20


def references(text):
    for match in REFERENCE.finditer(text):
        if match.group(1) not in NOT_REFERENCES:
            yield match.group(0)


def prefix(reference):
    return reference.split("-", 1)[0]


def definitions(content):
    """{reference: the 0-based line indexes where this source defines it}.

    A table row whose first filled cell is the reference, a heading that starts
    with it, or a line starting with a prefix that starts three or more lines
    here - a numbered list of them.
    """
    from .graphs import walk

    defined = {}
    for item in walk(content):
        if item.kind == "row":
            first = next((value for value in item.values if value), "")
            match = REFERENCE.match(first.strip().strip("*").strip())
            if match and match.group(1) not in NOT_REFERENCES:
                defined.setdefault(match.group(0), set()).add(item.index)
    leading = []
    for index, line in enumerate(content.splitlines()):
        match = re.match(r"^\s*(#+\s*)?[*_]*" + REFERENCE.pattern, line)
        if match and match.group(2) not in NOT_REFERENCES:
            reference = match.group(2) + match.group(3)
            if match.group(1):
                defined.setdefault(reference, set()).add(index)
            leading.append((reference, index))
    starts = Counter(prefix(reference) for reference, _ in leading)
    for reference, index in leading:
        if starts[prefix(reference)] >= LIST_LINES:
            defined.setdefault(reference, set()).add(index)
    return defined


def defined_in(content):
    """The references this source defines, by where they stand (`definitions`)."""
    return set(definitions(content))


def own_keys(title, content):
    """{reference: 0-based line or None} that a source is itself, as
    `graph_ai.own_names` reads it: the reference its title starts with (CARE-431)
    and the key its imported header states (`Key: KAN-8`). The line is where the
    text says so, None when only the title does. A ServiceNow `Number:` is not a
    reference (no hyphen), so it is `own_names`' alone; the Map reads it as a
    `RECORD_NUMBER`."""
    head = content.splitlines()[:HEADER_LINES]
    found = {}
    match = REFERENCE.match((title or "").strip())
    if match and match.group(1) not in NOT_REFERENCES:
        name = match.group(0)
        found[name] = next(
            (index for index, line in enumerate(head) if line.strip().startswith(name)), None
        )
    for index, line in enumerate(head):
        key = KEY_LINE.match(line.strip())
        if key and REFERENCE.fullmatch(key.group(1)) and prefix(key.group(1)) not in NOT_REFERENCES:
            found.setdefault(key.group(1), index)
            break
    return found
