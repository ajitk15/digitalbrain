"""Which system a record on a page came from, for the small logo drawn beside it.

A closed registry like `services.FEATURES`: each system a connector, an upload
or a person here can bring a record in from. `system_of` reads it by rules from
the record itself - an automation's `Platform:` header line, a document's
origin, the address its connector recorded - so the same record always shows
the same logo, and a record nothing names is "Added here", never a guess.

Display only: nothing ranks, cites or decides by it, and no model reads it.
`code_factory_evidence.source_system` stays as it is, because its labels are in
the evidence titles Code Factory's agents read.
"""

import re
import uuid
from dataclasses import dataclass

from django.db.models.functions import Substr


@dataclass(frozen=True)
class System:
    key: str
    label: str
    #: A connector imports it; anything else was uploaded, learned or added here.
    connector: bool = True


SYSTEMS = {
    system.key: system
    for system in (
        System("servicenow", "ServiceNow"),
        System("jira", "Jira"),
        System("github", "GitHub"),
        System("sharepoint", "SharePoint"),
        System("rundeck", "Rundeck"),
        System("awx", "Ansible AWX"),
        System("azure_automation", "Azure Automation"),
        System("automation_list", "Automation list"),
        System("upload", "Uploaded document", connector=False),
        System("folder", "Uploaded folder", connector=False),
        System("link", "Web link", connector=False),
        System("learned", "Learned here", connector=False),
        System("code", "Code documentation", connector=False),
        System("manual", "Added here", connector=False),
    )
}

#: An automation's `Platform:` line, as `connector_kinds.automation_record` writes it.
PLATFORMS = {
    "rundeck": "rundeck",
    "awx": "awx",
    "azure automation": "azure_automation",
    "servicenow flow designer": "servicenow",
}

#: How much of a record's text is read for its header lines.
HEAD_CHARACTERS = 2000

#: Document.origin to the system it names.
ORIGINS = {"github": "github", "sharepoint": "sharepoint", "link": "link", "folder": "folder"}

#: A ServiceNow record address: `<instance>/nav_to.do?uri=...` or `<table>.do?sys_id=...`.
SERVICENOW_ADDRESS = re.compile(r"\.do\?|service-now\.com")


def system_of(source, document_origin="", fields=None):
    """The `System` one record came from: `source` is the address its connector
    recorded, `document_origin` its document's origin, `fields` its header."""
    from .code_knowledge import DERIVED_PREFIX, LEARNED_PREFIX

    fields = fields or {}
    if fields.get("Type", "").casefold() == "automation":
        return SYSTEMS[PLATFORMS.get(fields.get("Platform", "").casefold(), "automation_list")]
    address = (source or "").casefold()
    if address.startswith(LEARNED_PREFIX):
        return SYSTEMS["learned"]
    if address.startswith(DERIVED_PREFIX):
        return SYSTEMS["code"]
    if document_origin:
        return SYSTEMS[ORIGINS.get(document_origin, "upload")]
    if SERVICENOW_ADDRESS.search(address):
        return SYSTEMS["servicenow"]
    if "/browse/" in address or "atlassian.net" in address:
        return SYSTEMS["jira"]
    if "github.com/" in address:
        return SYSTEMS["github"]
    if "sharepoint.com" in address:
        return SYSTEMS["sharepoint"]
    if address.startswith(("https://", "http://")):
        return SYSTEMS["link"]
    return SYSTEMS["manual"]


def for_entries(app, ids):
    """{entry id: System} for the given knowledge entries of `app`, in one query.

    An id that is not an entry of this application (a passage id, a foreign
    record) is simply absent, so the page draws no logo for it."""
    from .connector_kinds import read_header
    from .models import KnowledgeEntry

    wanted = set()
    for value in ids:
        try:
            wanted.add(uuid.UUID(str(value)))
        except ValueError:
            continue
    if not wanted:
        return {}
    # A record's header is its first lines, so only they are read - never a
    # runbook's whole text.
    rows = (
        KnowledgeEntry.objects.filter(application=app, pk__in=wanted)
        .annotate(head=Substr("content", 1, HEAD_CHARACTERS))
        .values_list("pk", "source", "document__origin", "head")
    )
    return {
        str(pk): system_of(source, origin or "", read_header(content))
        for pk, source, origin, content in rows
    }


def present(systems):
    """The distinct systems among `systems`, connectors first, in registry order."""
    keys = {system.key for system in systems if system}
    ordered = [system for key, system in SYSTEMS.items() if key in keys]
    return sorted(ordered, key=lambda system: not system.connector)
