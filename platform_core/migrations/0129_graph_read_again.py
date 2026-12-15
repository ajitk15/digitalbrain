from django.db import migrations, models


class Migration(migrations.Migration):
    """`KnowledgeGraph.read_again_*`: a requested run that reads every passage again.

    Both columns carry a database default, so the release before - which never
    names them - can still insert a graph row.
    """

    dependencies = [
        ("platform_core", "0128_moderation_purpose"),
    ]

    operations = [
        migrations.AddField(
            model_name="knowledgegraph",
            name="read_again_provider",
            field=models.CharField(blank=True, db_default="", default="", max_length=12),
        ),
        migrations.AddField(
            model_name="knowledgegraph",
            name="read_again_model",
            field=models.CharField(blank=True, db_default="", default="", max_length=160),
        ),
    ]
