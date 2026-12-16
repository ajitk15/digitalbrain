"""Measure, or work out, how fast a board's permission checks can be kept fresh."""

import json
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.http import Http404

from platform_core import permission_rate


class Command(BaseCommand):
    help = (
        "Ask a Jira connector's own permission questions, read-only and bounded, and say "
        "whether its board can be kept fresh. --project does the sums with no request."
    )

    def add_arguments(self, parser):
        parser.add_argument("connector", nargs="?", help="The connector's id.")
        parser.add_argument("--as", dest="username", help="An owner of its application.")
        parser.add_argument("--calls", type=int, default=200)
        parser.add_argument("--project", action="store_true")
        parser.add_argument(
            "--hours", action="store_true",
            help="Say how long this deployment believes a check, with no request (gate B9).",
        )
        parser.add_argument("--records", type=int, default=0)
        parser.add_argument("--members", type=int, default=0)
        parser.add_argument("--ms", type=float, default=0)
        parser.add_argument("--every", type=int, default=60, help="Minutes between imports.")
        parser.add_argument("--json", metavar="FILE", help="Also keep the figures here.")

    def handle(self, *args, connector=None, username=None, calls=200, project=False, records=0,
               members=0, ms=0, every=60, json=None, hours=False, **options):
        if hours:
            found = {"mode": "production" if settings.PRODUCTION else "development",
                     **settings.PERMISSION_CHECKS}
        elif project:
            if min(records, members, every) < 1 or ms <= 0:
                raise CommandError("--project needs --records, --members and --ms.")
            found = {"board": permission_rate.project(records, members, ms, every)}
        else:
            found = self.measured(connector, username, calls)
        text = dumps(found)
        if json:
            Path(json).write_text(text, encoding="utf-8")
        self.stdout.write(text)

    def measured(self, pk, username, calls):
        from platform_core.connectors import credential, owner_access
        from platform_core.models import Connector
        from platform_core.permissions import SUPPORTED

        user = get_user_model().objects.filter(username=username or "").first()
        row = Connector.objects.filter(pk=pk).first() if pk and len(pk) == 36 else None
        if user is None or row is None:
            raise CommandError("Name a connector's id and, with --as, an owner of its application.")
        try:
            app, _ = owner_access(user, row.application_id)
            if row.kind not in SUPPORTED:
                raise CommandError("Only a Jira connector is asked who may open each record.")
            return permission_rate.measure(row, app, credential(app, row.kind), max(1, calls))
        except (PermissionDenied, Http404):
            raise CommandError("Only an owner of its application may measure it.") from None
        except ValidationError as failure:
            raise CommandError(" ".join(failure.messages)) from None


def dumps(found):
    return json.dumps(found, indent=1)
