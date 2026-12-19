from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0004_session_lifecycle'),
    ]

    operations = [
        migrations.AddField(
            model_name='codingsession',
            name='allocating',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='codingsession',
            name='base_commit',
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name='codingsession',
            name='request_id',
            field=models.UUIDField(editable=False, null=True, unique=True),
        ),
    ]
