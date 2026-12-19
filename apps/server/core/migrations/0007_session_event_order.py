from django.db import migrations


def preserve_history(apps, schema_editor):
    messages = apps.get_model("core", "ChatMessage").objects.using(schema_editor.connection.alias)
    sessions = messages.order_by().values_list("session_id", flat=True).distinct()
    for session_id in list(sessions):
        entries = list(messages.filter(session_id=session_id).order_by("created_at", "id"))
        for index, entry in enumerate(entries):
            entry._order = index
        messages.bulk_update(entries, ["_order"], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0006_agent_runs"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="chatmessage",
            options={},
        ),
        migrations.AlterOrderWithRespectTo(
            name="chatmessage",
            order_with_respect_to="session",
        ),
        migrations.RunPython(preserve_history, migrations.RunPython.noop),
    ]
