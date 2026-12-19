from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from django.db import close_old_connections
from django.utils import timezone

from . import cloud, github, practice
from .inspection import SetupError
from .models import Membership, Project, Role

pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cloud-agent-setup")


class Superseded(Exception):
    pass


def expire(item):
    if item.template_status == Project.Status.BUILDING and (
        not item.setup_started or item.setup_started < timezone.now() - timedelta(minutes=30)
    ):
        Project.objects.filter(
            pk=item.pk, setup_revision=item.setup_revision, template_status=Project.Status.BUILDING
        ).update(
            template_status=Project.Status.FAILED, build_log="Setup timed out or was interrupted. Retry."
        )
        item.refresh_from_db()


def start(item, user):
    if not item.setup_report or item.template_status == Project.Status.BUILDING:
        raise SetupError("Inspect the repository first and wait for any current build.")
    revision = uuid4()
    claimed = Project.objects.filter(pk=item.pk, setup_revision=item.setup_revision).update(
        setup_revision=revision,
        template_status=Project.Status.BUILDING,
        template_id="",
        setup_started=timezone.now(),
        build_log="Queued for setup.",
    )
    if not claimed:
        raise SetupError("Settings changed. Refresh before starting.")
    pool.submit(run, item.pk, revision, user.pk)


def run(pk, revision, user_id):
    close_old_connections()
    active = Project.objects.filter(
        pk=pk, setup_revision=revision, template_status=Project.Status.BUILDING
    )
    lines = []

    def log(message):
        lines.append(message)
        if not active.update(build_log="\n".join(lines)):
            raise Superseded

    try:
        item = active.select_related("organization").first()
        if not item:
            return
        if not Membership.objects.filter(
            organization=item.organization, user_id=user_id, role=Role.ADMIN
        ).exists():
            raise SetupError("The initiating administrator no longer has access.")
        verify = cloud.verify if item.github_repo_id else practice.verify
        template_id = verify(item, log)
        active.update(
            template_id=template_id,
            template_status=Project.Status.READY,
            build_log="\n".join(lines + ["Ready. All setup checks passed."]),
        )
    except Superseded:
        return
    except Exception as exc:
        # SDK and command errors can contain private URLs, output or environment values.
        reason = (
            str(exc)
            if isinstance(exc, (SetupError, github.GitHubError))
            else ("Setup failed at the last logged stage. Check configuration and retry.")
        )
        active.update(
            template_status=Project.Status.FAILED, template_id="", build_log="\n".join(lines + [reason])
        )
    finally:
        close_old_connections()
