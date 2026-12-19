from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0008_session_review"),
    ]

    operations = [
        migrations.AddField(
            model_name="review",
            name="pr_recorded_at",
            field=models.DateTimeField(null=True),
        ),
        migrations.AddIndex(
            model_name="chatmessage",
            index=models.Index(fields=["session", "_order"], name="session_log_order"),
        ),
    ]
