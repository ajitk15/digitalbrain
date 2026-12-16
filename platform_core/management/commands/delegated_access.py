"""Check, against a real tenant, that each person's own token opens only their records."""

import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from platform_core import delegated_access


class Command(BaseCommand):
    help = (
        "Ask SharePoint or ServiceNow, as each person in a scenario file, whether they may "
        "open each record, and compare with what the file says. Read-only; see "
        "platform_core/delegated_access.py."
    )

    def add_arguments(self, parser):
        parser.add_argument("scenario")
        parser.add_argument("--json", metavar="FILE", help="Keep the result: no record's content.")
        parser.add_argument("--before", metavar="FILE",
                            help="The result kept before somebody's access was taken away.")

    def handle(self, *args, scenario, json=None, before=None, **options):
        try:
            given, earlier = load(scenario), load(before) if before else None
            found = delegated_access.run(given, earlier)
        except (OSError, ValueError) as failure:
            raise CommandError(f"Cannot read {scenario}: {type(failure).__name__}") from None
        except ValidationError as failure:
            raise CommandError(" ".join(failure.messages)) from None
        text = dumps(found)
        if json:
            Path(json).write_text(text, encoding="utf-8")
        self.stdout.write(text)
        if not found["passed"]:
            raise CommandError("The grant does not behave as the scenario says it should.")


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def dumps(found):
    return json.dumps(found, indent=1)
