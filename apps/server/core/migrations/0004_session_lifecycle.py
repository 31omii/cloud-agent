from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0003_project_setup'),
    ]

    operations = [
        migrations.AddField(
            model_name='codingsession',
            name='close_as',
            field=models.CharField(default='COMPLETED', max_length=16),
        ),
        migrations.AddField(
            model_name='codingsession',
            name='deadline',
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name='codingsession',
            name='detail',
            field=models.CharField(blank=True, max_length=220),
        ),
        migrations.AddField(
            model_name='codingsession',
            name='lease',
            field=models.UUIDField(null=True),
        ),
        migrations.AddField(
            model_name='codingsession',
            name='lease_until',
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name='codingsession',
            name='revision',
            field=models.UUIDField(null=True),
        ),
        migrations.AddField(
            model_name='codingsession',
            name='title',
            field=models.CharField(default='Untitled session', max_length=160),
        ),
    ]
