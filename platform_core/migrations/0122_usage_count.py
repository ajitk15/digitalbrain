"""Use counted by surface (`usage_surface.py`), with the tenant policy every table
with a required application carries (migration 0091's `secure`)."""

import importlib

import django.db.models.deletion
from django.db import migrations, models

ROW_SECURITY = importlib.import_module("platform_core.migrations.0091_row_security")
#: Read by `test_tenancy` with 0091's `TABLES`.
SECURED = ["platform_core_usagecount"]


def forwards(apps, schema_editor):
    ROW_SECURITY.secure(schema_editor, SECURED)


def backwards(apps, schema_editor):
    ROW_SECURITY.unsecure(schema_editor, SECURED)


class Migration(migrations.Migration):

    dependencies = [
        ('platform_core', '0119_personal_data_scanned_and_marked'),
    ]

    operations = [
        migrations.CreateModel(
            name='UsageCount',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('day', models.DateField()),
                ('surface', models.CharField(max_length=20)),
                ('action', models.CharField(max_length=20)),
                ('count', models.PositiveBigIntegerField(db_default=0, default=0)),
                ('application', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='usage_counts', to='platform_core.application')),
            ],
            options={
                'indexes': [models.Index(fields=['day', 'surface'], name='platform_co_day_1a0312_idx')],
                'constraints': [models.UniqueConstraint(fields=('day', 'application', 'surface', 'action'), name='unique_usage_count')],
            },
        ),
        migrations.RunPython(forwards, backwards, elidable=False),
    ]
