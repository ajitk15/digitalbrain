"""Business capabilities (`capabilities.py`): an organization's hierarchy, which
applications serve which, a source's capability and the ranking switch."""

import importlib
import uuid

import django.db.models.deletion
from django.db import migrations, models

ROW_SECURITY = importlib.import_module("platform_core.migrations.0091_row_security")
#: Read by `test_tenancy` with 0091's `TABLES`. `Capability` belongs to an
#: organization, not an application, so code alone decides who reads it.
SECURED = ["platform_core_applicationcapability"]


def forwards(apps, schema_editor):
    ROW_SECURITY.secure(schema_editor, SECURED)


def backwards(apps, schema_editor):
    ROW_SECURITY.unsecure(schema_editor, SECURED)


class Migration(migrations.Migration):

    dependencies = [
        ('platform_core', '0119_personal_data_scanned_and_marked'),
    ]

    operations = [
        migrations.AddField(
            model_name='application',
            name='capability_names',
            field=models.TextField(blank=True, db_default='', default=''),
        ),
        migrations.AddField(
            model_name='knowledgegraph',
            name='capability_ranking',
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.CreateModel(
            name='Capability',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('code', models.CharField(max_length=40)),
                ('name', models.CharField(max_length=120)),
                ('description', models.TextField(blank=True)),
                ('keywords', models.CharField(blank=True, max_length=300)),
                ('position', models.PositiveIntegerField(default=0)),
                ('active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='capabilities', to='platform_core.organization')),
                ('parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='children', to='platform_core.capability')),
            ],
            options={
                'ordering': ['position', 'code'],
            },
        ),
        migrations.CreateModel(
            name='ApplicationCapability',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('application', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='capability_links', to='platform_core.application')),
                ('capability', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='application_links', to='platform_core.capability')),
            ],
        ),
        migrations.AddField(
            model_name='knowledgeentry',
            name='capability',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='platform_core.capability'),
        ),
        migrations.AddConstraint(
            model_name='capability',
            constraint=models.UniqueConstraint(fields=('organization', 'code'), name='unique_capability_code'),
        ),
        migrations.AddConstraint(
            model_name='applicationcapability',
            constraint=models.UniqueConstraint(fields=('application', 'capability'), name='unique_application_capability'),
        ),
        migrations.RunPython(forwards, backwards, elidable=False),
    ]
