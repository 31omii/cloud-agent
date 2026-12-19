import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("core", "0010_operations"),
    ]

    operations = [
        migrations.CreateModel(
            name="PersonalConnection",
            fields=[
                (
                    "user",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        primary_key=True,
                        serialize=False,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                ("repository", models.CharField(blank=True, max_length=200)),
                ("repository_id", models.PositiveBigIntegerField(null=True)),
                ("branch", models.CharField(blank=True, max_length=255)),
                ("github_token", models.BinaryField(blank=True, default=bytes)),
                ("allow_publish", models.BooleanField(default=False)),
                ("sandbox_key", models.BinaryField(blank=True, default=bytes)),
            ],
        ),
        migrations.AddField(
            model_name="codingsession",
            name="local_snapshot",
            field=models.BooleanField(default=False),
        ),
    ]
