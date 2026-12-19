from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0005_session_checkout'),
    ]

    operations = [
        migrations.AddField(
            model_name='codingsession',
            name='agent_cancel',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='codingsession',
            name='agent_draft',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='codingsession',
            name='agent_status',
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name='personalkey',
            name='provider',
            field=models.CharField(default='openai', max_length=20),
        ),
    ]
