"""When a graph database would start to pay off (`graph_scale`, PS-02)."""

import json

from django.core.management.base import BaseCommand, CommandError

from platform_core import graph_scale


class Command(BaseCommand):
    help = (
        "Report the largest knowledge graph's size, its query time and the walk depth "
        "against the limits where a graph database may pay off."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--check", action="store_true", help="Fail when any limit is crossed."
        )
        parser.add_argument(
            "--json", action="store_true", dest="as_json", help="Print the report as JSON."
        )

    def handle(self, *args, check=False, as_json=False, **options):
        found = graph_scale.measure()
        if as_json:
            self.stdout.write(
                json.dumps(
                    {
                        "graphs": found.graphs,
                        "state": found.state,
                        "triggers": [
                            {
                                "key": t.key,
                                "value": t.value,
                                "limit": t.limit,
                                "state": t.state,
                            }
                            for t in found.triggers
                        ],
                    },
                    indent=1,
                )
            )
        else:
            self.stdout.write(f"{found.graphs} graphs recorded.")
            for t in found.triggers:
                value = "not measured" if t.value is None else f"{t.value} {t.unit}".strip()
                self.stdout.write(f"  {t.label}: {value} (limit {t.limit:,.0f}) - {t.state}")
            self.stdout.write(found.verdict)
        if check and found.crossed:
            raise CommandError(
                "Crossed: " + ", ".join(t.label for t in found.crossed) + "."
            )
