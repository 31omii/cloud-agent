from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0011_personal_connections"),
    ]

    operations = [
        migrations.AddField(
            model_name="review",
            name="merge_sha",
            field=models.CharField(blank=True, max_length=40),
        ),
    ]
