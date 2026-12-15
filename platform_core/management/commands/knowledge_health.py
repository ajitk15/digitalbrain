"""Knowledge health of every application a person may open, as they would see it.

    manage.py knowledge_health --as USERNAME [--json]
"""

import json

from django.core.management.base import BaseCommand, CommandError

from platform_core import knowledge_health
from platform_core.models import User


class Command(BaseCommand):
    help = "Knowledge health per application and summed across a person's portfolio."

    def add_arguments(self, parser):
        parser.add_argument("--as", dest="username", required=True)
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, username, as_json=False, **options):
        user = User.objects.filter(username=username).first()
        if user is None:
            raise CommandError("No such user.")
        result = knowledge_health.portfolio(user)
        if as_json:
            self.stdout.write(json.dumps(result, indent=1))
            return
        for row in result["rows"]:
            self.stdout.write(f"{row['name']}: {row['known']} of {row['total']} measures known")
            for m in row["measures"]:
                if not m["known"]:
                    value = f"unknown - {m['why_unknown']}"
                elif m["kind"] == "share":
                    value = f"{m['numerator']} of {m['denominator']}"
                else:
                    value = str(m["numerator"])
                self.stdout.write(f"  {m['label']}: {value}")
        self.stdout.write(f"Portfolio of {result['applications']}: {result['sums']}")
