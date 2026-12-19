from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from ... import vault
from ...models import PersonalConnection, PersonalKey, Project


class Command(BaseCommand):
    help = "With both services stopped, re-encrypt stored values under the configured primary key."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.CLOUD_AGENT_VAULT_KEY or not settings.CLOUD_AGENT_PREVIOUS_KEY:
            raise CommandError(
                "Configure the new primary and the previous vault key first."
            )
        if settings.CLOUD_AGENT_VAULT_KEY == settings.CLOUD_AGENT_PREVIOUS_KEY:
            raise CommandError("Use two different keys.")
        count = 0
        for model, field in (
            (PersonalKey, "ciphertext"),
            (Project, "encrypted_env"),
            (PersonalConnection, "github_token"),
            (PersonalConnection, "sandbox_key"),
        ):
            for row in model.objects.select_for_update().iterator():
                value = getattr(row, field)
                if value:
                    setattr(row, field, vault.seal(vault.unseal(value)))
                    row.save(update_fields=[field])
                    count += 1
        self.stdout.write(f"Re-encrypted {count} values.")
