import os
import shutil
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from e2b import Sandbox, SandboxQuery

from . import checkout, cloud
from .models import CodingSession as Session
from .models import Membership, PersonalConnection, Role
from .operations import audit
from .sessions import allowed

LEASE = timedelta(minutes=5)
FINAL = {
    "ERRORED": "Launch failed. Check repository access, the default branch and project setup before retrying.",
    "TIMED_OUT": "Time limit reached. Workspace removed.",
    "COMPLETED": "Workspace removed.",
}


def workspace(pk):
    root = Path(settings.SESSION_WORKSPACES).resolve()
    target = root / pk.hex
    if root == Path(root.anchor) or target.resolve() != target or target.parent != root:
        raise ValueError("Invalid workspace.")
    return target


def retry_readonly(func, path, exc):
    # Git marks object files read-only on Windows.
    if not isinstance(exc, PermissionError) or Path(path).is_symlink():
        raise exc
    os.chmod(path, 0o600)
    func(path)


def clean(row):
    if (row.sandbox_id or row.allocating) and (
        not settings.EXTERNAL or (settings.PERSONAL and not PersonalConnection.e2b_key())
    ):
        raise RuntimeError("Reconnect to finish cloud cleanup.")
    if row.sandbox_id:
        Sandbox.kill(row.sandbox_id, api_key=PersonalConnection.e2b_key())
    elif row.allocating:
        # Creation may have succeeded even if its response never reached the database.
        tag = {"session": str(row.pk)}
        pages = Sandbox.list(query=SandboxQuery(metadata=tag), api_key=PersonalConnection.e2b_key())
        while pages.has_next:
            for box in pages.next_items():
                if (box.metadata or {}).get("session") == tag["session"]:
                    Sandbox.kill(box.sandbox_id, api_key=PersonalConnection.e2b_key())
    elif not row.uses_cloud:
        folder = workspace(row.pk)
        if folder.exists():
            shutil.rmtree(folder, onexc=retry_readonly)


def authorized():
    members = Membership.objects.filter(
        organization_id=OuterRef("project__organization_id"), user_id=OuterRef("user_id")
    )
    return Exists(members) & (
        Q(project__github_repo_id__isnull=True) | Exists(members.filter(role=Role.ADMIN))
    )


def start(row, owned):
    item = row.project
    if (
        not allowed(item, row.user)
        or item.setup_revision != row.revision
        or (row.uses_cloud and not PersonalConnection.has_sandbox())
    ):
        raise ValueError("Setup changed.")

    def progress(message, **fields):
        now = timezone.now()
        if not owned.filter(
            authorized(), status="STARTING", deadline__gt=now, project__setup_revision=row.revision
        ).update(detail=message, lease_until=now + LEASE, **fields):
            raise RuntimeError("Launch cancelled")

    if not item.github_repo_id:
        progress("Creating a branch for the sample project.")
        return checkout.practice(workspace(row.pk), row)

    progress("Fetching the current GitHub branch.")
    sha, pack = checkout.session_source(item)
    progress(f"Preparing {item.default_branch} at {sha[:7]}.", base_commit=sha)
    if row.local_snapshot:
        return checkout.local_page(workspace(row.pk), row, sha, pack)
    lifetime = int((row.deadline - timezone.now()).total_seconds())
    if lifetime <= 0:
        raise TimeoutError
    progress("Allocating a private sandbox.", allocating=True)
    box = Sandbox.create(
        template=item.template_id,
        timeout=lifetime,
        secure=True,
        metadata={"session": str(row.pk)},
        idempotency_key=str(row.pk),
        network={"allow_public_traffic": False},
        api_key=PersonalConnection.e2b_key(),
    )
    if not owned.update(sandbox_id=box.sandbox_id, allocating=False):
        box.kill()
        raise RuntimeError("Lost lease")
    cloud.boot(item, progress, box, pack, sha=sha, branch=row.branch_name, lifetime=lifetime)
    return sha


def claim(cleanup_only):
    now = timezone.now()
    rows = Session.objects.filter(deadline__isnull=False)
    active = rows.filter(status__in=["STARTING", "RUNNING"])
    active.filter(deadline__lte=now).update(
        status="STOPPING", close_as="TIMED_OUT", detail="Time limit reached."
    )
    active.exclude(authorized()).update(status="STOPPING", detail="Team access removed.")
    states = ["STOPPING"] if cleanup_only else ["STARTING", "STOPPING"]
    eligible = rows.filter(status__in=states).filter(
        Q(lease_until__isnull=True) | Q(lease_until__lt=now)
    )
    # STOPPING sorts before STARTING in descending order.
    job = eligible.order_by("-status", "created_at").first()
    if job:
        token = uuid4()
        if eligible.filter(pk=job.pk, status=job.status).update(lease=token, lease_until=now + LEASE):
            return Session.objects.filter(pk=job.pk, lease=token), bool(job.lease)


def tick(cleanup_only=False):
    claimed = claim(cleanup_only)
    if not claimed:
        return False
    owned, interrupted = claimed
    row = owned.select_related("user", "project__organization").get()
    if row.status == "STARTING":
        try:
            if interrupted:
                raise RuntimeError("Interrupted launch")
            sha = start(row, owned)
            if owned.filter(
                authorized(),
                status="STARTING",
                deadline__gt=timezone.now(),
                project__setup_revision=row.revision,
            ).update(
                status="RUNNING",
                base_commit=sha,
                detail="Workspace ready.",
                ready_at=timezone.now(),
                lease=None,
                lease_until=None,
            ):
                audit(
                    "session_ready",
                    row.user_id,
                    startup_ms=int((timezone.now() - row.created_at).total_seconds() * 1000),
                )
                return True
        except Exception:
            # Provider exception text may contain credentials.
            owned.filter(status="STARTING").update(detail="Launch failed. Cleaning up.")
        owned.filter(status="STARTING", deadline__lte=timezone.now()).update(
            status="STOPPING", close_as="TIMED_OUT"
        )
        owned.filter(status="STARTING").update(status="STOPPING", close_as="ERRORED")
        row = owned.select_related("project").first()
        if not row:
            return False
    try:
        clean(row)
    except Exception:
        owned.update(
            detail="Cleanup pending. Retrying in 30 seconds.",
            lease_until=timezone.now() + timedelta(seconds=30),
        )
        return True
    audit("session_closed", row.user_id, state=row.close_as)
    owned.update(
        status=row.close_as,
        detail=FINAL[row.close_as],
        ended_at=timezone.now(),
        lease=None,
        lease_until=None,
        sandbox_id="",
        allocating=False,
        agent_run_id=None,
        agent_run_started_at=None,
        agent_status="",
        agent_cancel=False,
        agent_draft="",
    )
    return True
