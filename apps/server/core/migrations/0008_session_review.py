import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0007_session_event_order"),
    ]

    operations = [
        migrations.CreateModel(
            name="Review",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("job", models.CharField(blank=True, max_length=12)),
                ("ticket", models.UUIDField(default=uuid.uuid4)),
                ("started_at", models.DateTimeField(null=True)),
                ("error", models.CharField(blank=True, max_length=220)),
                ("suite", models.CharField(default="heading", max_length=12)),
                ("checked_at", models.DateTimeField(null=True)),
                ("passed", models.BooleanField(default=False)),
                ("tree", models.CharField(blank=True, max_length=40)),
                ("patch", models.TextField(blank=True)),
                ("approved_at", models.DateTimeField(null=True)),
                ("candidate", models.CharField(blank=True, max_length=40)),
                ("pr_number", models.PositiveIntegerField(null=True)),
                ("merged_at", models.DateTimeField(null=True)),
                (
                    "session",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="review",
                        to="core.codingsession",
                    ),
                ),
            ],
            options={
                "abstract": False,
            },
        ),
    ]
