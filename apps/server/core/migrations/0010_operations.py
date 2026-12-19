from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0009_session_history"),
    ]

    operations = [
        migrations.CreateModel(
            name="RateWindow",
            fields=[
                ("bucket", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("minute", models.BigIntegerField(db_index=True)),
                ("count", models.PositiveIntegerField(default=0)),
            ],
        ),
        migrations.CreateModel(
            name="WorkerPulse",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("observed_at", models.DateTimeField()),
            ],
        ),
        migrations.AddField(
            model_name="codingsession",
            name="ready_at",
            field=models.DateTimeField(null=True),
        ),
    ]
