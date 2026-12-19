import json

from django.core.management.base import BaseCommand, CommandError

from ...operations import metrics


class Command(BaseCommand):
    help = "Emit aggregate JSON for retained sessions without user or repository identifiers."

    def add_arguments(self, parser):
        parser.add_argument("--require-worker", action="store_true")

    def handle(self, *args, **options):
        snapshot = metrics()
        self.stdout.write(json.dumps(snapshot))
        if options["require_worker"] and not snapshot["worker_healthy"]:
            raise CommandError("Session worker heartbeat expired.")
