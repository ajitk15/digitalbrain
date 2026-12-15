"""Connectors nobody classified stop importing until an owner classifies them.

Tracker A3. A connector that neither checks per-member access (Jira's "Enforce
source permissions") nor carries an owner's statement that every member may see
what it imports read with one service account and showed everything to every
member. Such connectors are disabled here, with the reason on the row, so the
rule holds even if this release is rolled back: the release before honours
`enabled` and imports nothing from them either. Nothing already imported is
removed or hidden. Reversing this migration enables nothing.
"""

from django.db import migrations

REASON = (
    "Disabled when sharing classification was introduced: before it imports "
    "again, an owner must either enforce source permissions or confirm that every "
    "member of this application may see everything it imports."
)


def disable_unclassified(apps, schema_editor):
    Connector = apps.get_model("platform_core", "Connector")
    Connector.objects.filter(
        enabled=True, enforce_permissions=False, shared_approved_at__isnull=True
    ).update(enabled=False, last_status="failed", last_error=REASON)


class Migration(migrations.Migration):
    dependencies = [("platform_core", "0130_permission_batches_and_sharing")]

    operations = [migrations.RunPython(disable_unclassified, migrations.RunPython.noop)]
