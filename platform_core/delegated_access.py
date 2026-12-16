"""Does each person get only what their own account may open? (tracker A9)

SharePoint and ServiceNow are read with one account, so their records are
imported only where an owner says every member may see them
(`permissions.UNCLASSIFIED`). Reading as each person needs a delegated grant in
the source system, and whether that grant behaves as hoped is a property of the
tenant. This asks it, before anything is built on the answer: for each person's
own token and each record, can they open it - and is that what the person who
runs the source system says it should be?

A scenario is a JSON file that person writes::

    {"system": "servicenow", "site": "https://acme.service-now.com",
     "people": ["reader-a", "reader-b"],
     "records": [{"table": "kb_knowledge", "id": "<sys_id>", "may_open": ["reader-a"]}]}

    {"system": "sharepoint", "people": [...],
     "records": [{"drive": "<drive id>", "id": "<item id>", "may_open": [...]}]}

Each person's token is the mounted secret file `delegated_<name>`, never in the
scenario. Requests are read-only, go through `fetching`, and nothing of a
record is kept or printed: only whether it opened. **An answer that is neither
yes nor no is a failure**, and so is a scenario where nobody is refused
anything - it would pass against a grant that opens everything.

**Access taken away is the half that leaks**, so it is asked twice: run once, have
the administrator remove somebody from a record, take them off its `may_open`, and
run again with the first result (`--before`). `revocation.proved` is true when
somebody could open a record then and cannot now - which says nothing of how long it
took, only that this grant stops.
"""

import hashlib
import re

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError

from digitalbrain.configuration import read_secret

from .fetching import FetchError, fetch
from .sharepoint import GRAPH

SYSTEMS = ("servicenow", "sharepoint")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
#: Ids and table names as each system writes them: nothing that adds to a path.
PART = re.compile(r"[A-Za-z0-9!_.-]{1,200}")
#: A record this account may not open reads as absent or forbidden.
CLOSED = {403, 404}


def checked(scenario):
    """The scenario, or ValidationError saying what is wrong with it."""
    from .connector_kinds import https_base

    if not isinstance(scenario, dict) or scenario.get("system") not in SYSTEMS:
        raise ValidationError("system must be servicenow or sharepoint.")
    people, records = scenario.get("people"), scenario.get("records")
    if not isinstance(people, list) or len(people) < 2 or not all(
        isinstance(name, str) and NAME.fullmatch(name) for name in people
    ):
        raise ValidationError("people must name at least two, in lower case letters and dashes.")
    place = "table" if scenario["system"] == "servicenow" else "drive"
    if not isinstance(records, list) or not records:
        raise ValidationError("records must list at least one.")
    for number, record in enumerate(records, 1):
        if not isinstance(record, dict) or not all(
            isinstance(record.get(key), str) and PART.fullmatch(record[key])
            and ".." not in record[key]
            for key in (place, "id")
        ):
            raise ValidationError(f"Record {number} needs a {place} and an id.")
        if not isinstance(record.get("may_open"), list) or set(record["may_open"]) - set(people):
            raise ValidationError(f"Record {number}: may_open names people of this scenario.")
    if scenario["system"] == "servicenow":
        return {**scenario, "site": https_base(str(scenario.get("site", "")))}
    return scenario


def address(scenario, record):
    if scenario["system"] == "servicenow":
        return (
            f"{scenario['site']}/api/now/table/{record['table']}/{record['id']}"
            "?sysparm_fields=sys_id"
        )
    return f"{GRAPH}/drives/{record['drive']}/items/{record['id']}?$select=id"


def opened(url, token):
    """Whether this token opens it: True, False, or why that could not be told."""
    try:
        fetch(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    except FetchError as failure:
        if failure.status in CLOSED:
            return False
        return f"HTTP {failure.status}" if failure.status else "no answer"
    return True


def label(scenario, record):
    """A record as two runs can name it without keeping the tenant's id."""
    return hashlib.sha256(address(scenario, record).encode()).hexdigest()[:16]


def revocation(before, rows):
    """What became of access the earlier run found and this scenario takes away."""
    opened_then = {(row["key"], row["person"]) for row in before["rows"] if row["opened"] is True}
    taken = [row for row in rows
             if (row["key"], row["person"]) in opened_then and not row["should_open"]]
    still, unclear = (sum(1 for row in taken if row["opened"] is told) for told in (True, None))
    return {"taken_away": len(taken), "still_open": still, "unclear": unclear,
            "proved": bool(taken) and not (still or unclear)}


def run(scenario, before=None):
    scenario = checked(scenario)
    if before is not None and (
        not isinstance(before, dict) or before.get("system") != scenario["system"]
        or not isinstance(before.get("rows"), list)
        or not all(isinstance(row, dict) and {"key", "person", "opened"} <= set(row)
                   for row in before["rows"])
    ):
        raise ValidationError("The earlier result is not one of this system's.")
    tokens = {}
    for name in scenario["people"]:
        try:
            tokens[name] = read_secret(settings.SECRET_DIRECTORY, f"delegated_{name}")
        except ImproperlyConfigured as failure:
            raise ValidationError(str(failure)) from None
    if len(set(tokens.values())) < len(tokens):
        raise ValidationError("Two people have the same token, so this would compare nothing.")
    rows = []
    for number, record in enumerate(scenario["records"], 1):
        for name in scenario["people"]:
            found, wanted = opened(address(scenario, record), tokens[name]), (
                name in record["may_open"]
            )
            rows.append({
                "record": number,
                "key": label(scenario, record),
                "person": name,
                "should_open": wanted,
                "opened": found if isinstance(found, bool) else None,
                "unclear": "" if isinstance(found, bool) else found,
                "as_expected": found is wanted,
            })
    refused = sum(1 for row in rows if not row["should_open"])
    allowed = len(rows) - refused
    return {
        "system": scenario["system"],
        "people": len(scenario["people"]),
        "records": len(scenario["records"]),
        "asked": len(rows),
        "opened_wrongly": sum(1 for r in rows if r["opened"] is True and not r["should_open"]),
        "refused_wrongly": sum(1 for r in rows if r["opened"] is False and r["should_open"]),
        "unclear": sum(1 for r in rows if r["opened"] is None),
        "proves_something": bool(refused and allowed),
        "passed": bool(refused and allowed) and all(row["as_expected"] for row in rows),
        "revocation": revocation(before, rows) if before is not None else None,
        "rows": rows,
    }
