"""Counts for a pilot report over a window - no application or person named.

    manage.py pilot_report [--days 30] [--json FILE]
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand

from platform_core import pilot_report


class Command(BaseCommand):
    help = "Print the measured, anonymized counts a pilot report is built from."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30)
        parser.add_argument("--json", metavar="FILE")

    def handle(self, *args, days, json=None, **options):
        report = pilot_report.collect(days=days)
        text = _dumps(report)
        if json:
            Path(json).write_text(text, encoding="utf-8")
        self.stdout.write(text)


def _dumps(report):
    return json.dumps(report, indent=1, default=str)
