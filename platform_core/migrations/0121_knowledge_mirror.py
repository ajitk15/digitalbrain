"""Where published knowledge is mirrored in Git (`mirror.py`), with the tenant
policy every table with a required application carries (migration 0091's
`secure`). One new table: nothing the release before reads is touched."""

import importlib
import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

ROW_SECURITY = importlib.import_module("platform_core.migrations.0091_row_security")
#: Read by `test_tenancy` with 0091's `TABLES`.
SECURED = ["platform_core_knowledgemirror"]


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
            name='KnowledgeMirror',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('repository', models.CharField(max_length=200)),
                ('branch', models.CharField(db_default='digital-brain/knowledge', default='digital-brain/knowledge', max_length=200)),
                ('folder', models.CharField(blank=True, db_default='knowledge', default='knowledge', max_length=200)),
                ('last_version', models.PositiveIntegerField(db_default=0, default=0)),
                ('last_commit_sha', models.CharField(blank=True, db_default='', default='', max_length=64)),
                ('last_committed_at', models.DateTimeField(blank=True, null=True)),
                ('last_error', models.CharField(blank=True, db_default='', default='', max_length=300)),
                ('mirrored_docs', models.JSONField(blank=True, default=dict)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('application', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='knowledge_mirror', to='platform_core.application')),
                ('enabled_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.RunPython(forwards, backwards, elidable=False),
    ]
