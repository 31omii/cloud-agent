from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

from django.core.management.base import BaseCommand
from django.db import OperationalError, close_old_connections, connections

from ... import operations, review
from ...agent import runner
from ...worker import tick


class Command(BaseCommand):
    help = "Start and clean up Cloud Agent session workspaces."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        if options["once"]:
            if not tick() and not review.tick():
                runner.tick()
            return
        done = Event()

        def serve(job):
            try:
                while not done.is_set():
                    close_old_connections()
                    try:
                        if job():
                            continue
                    except OperationalError:
                        self.stderr.write(
                            "Database unavailable. Retrying in two seconds."
                        )
                    done.wait(2)
            finally:
                done.set()
                connections.close_all()

        last = float("-inf")

        def cleanup():
            nonlocal last
            if monotonic() - last >= 10:
                operations.pulse()
                last = monotonic()
            return tick(cleanup_only=True)

        # Reserve a thread for cleanup even while launches and agent turns are busy.
        with ThreadPoolExecutor(max_workers=5) as pool:
            tasks = [
                pool.submit(serve, job)
                for job in (tick, tick, runner.tick, runner.tick, review.tick)
            ]
            try:
                serve(cleanup)
            except KeyboardInterrupt:
                done.set()
            for task in tasks:
                task.result()
