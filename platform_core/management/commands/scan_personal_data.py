"""Scan existing sources for personal data, as new ones are scanned when added.

Only records what `sensitivity.scan` finds, so the source page can say so. It
never restricts anything: labelling is a person's decision. The maintenance
lane does the same a batch at a time (`sensitivity.rescan`); this is all at once.
"""

from django.core.management.base import BaseCommand

from platform_core.models import KnowledgeEntry
from platform_core.sensitivity import SCAN_VERSION, scan


class Command(BaseCommand):
    help = "Record what looks like personal data in existing sources (labels nothing)."

    def add_arguments(self, parser):
        parser.add_argument("--application", help="Only this application id")

    def handle(self, *args, **options):
        entries = KnowledgeEntry.objects.filter(active=True)
        if options["application"]:
            entries = entries.filter(application_id=options["application"])
        flagged = scanned = 0
        fields = ("id", "title", "content", "personal_data", "personal_scanned")
        for entry in entries.only(*fields).iterator():
            found = scan(f"{entry.title}\n{entry.content}")
            scanned += 1
            flagged += bool(found)
            if found != entry.personal_data or entry.personal_scanned != SCAN_VERSION:
                KnowledgeEntry.objects.filter(pk=entry.pk).update(
                    personal_data=found, personal_scanned=SCAN_VERSION
                )
        self.stdout.write(
            f"Scanned {scanned} source(s); {flagged} look like they hold personal data."
        )
