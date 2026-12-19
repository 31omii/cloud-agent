from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.http import require_POST

from ..models import PersonalKey, Review, Role
from ..privacy import sensitive
from ..sessions import visible
from . import commands
from .provider import configuration


def connected_model(user):
    config = configuration()
    if config and PersonalKey.objects.filter(user=user, provider=config["provider"]).exists():
        return config
    return None


def snapshot(user, pk):
    row = visible(user).filter(pk=pk).first()
    if not row:
        return None
    return session_state(row)


def session_state(row):
    recent = list(row.messages.reverse()[:100])
    version = str(recent[0]._order) if recent else ""
    return {
        "status": row.status,
        "version": version,
        "current": bool(
            row.revision == row.project.setup_revision
            and row.deadline
            and row.deadline > timezone.now()
        ),
        "busy": bool(row.agent_run_id),
        "approval": commands.pending(row, recent),
        "progress": row.agent_status.split(":", 1)[0],
        "draft": row.agent_draft,
        "cost": str(row.cost_usd),
        "tokens": row.tokens_in + row.tokens_out,
        "entries": [
            {
                "role": m.role,
                "content": m.content,
                "engine": m.engine,
                "tool": bool(m.metadata.get("tool")),
            }
            for m in reversed(recent)
        ],
    }


@login_required
@require_POST
@transaction.atomic
def submit(request, pk):
    row = get_object_or_404(visible(request.user).select_for_update(), pk=pk)
    action = request.POST.get("action")
    if action in ("approve_command", "deny_command"):
        if not commands.decide(row, request.POST.get("ticket"), action == "approve_command"):
            messages.error(
                request, "This command is no longer awaiting your approval. Check the session."
            )
        return redirect("session", pk)
    if action == "cancel":
        if row.agent_run_id:
            if row.agent_status == commands.WAITING:
                row.agent_run_started_at = None
            row.agent_cancel = True
            row.agent_status = "Cancelling"
            row.save(update_fields=["agent_cancel", "agent_status", "agent_run_started_at"])
        return redirect("session", pk)
    text = request.POST.get("message", "").strip()
    engine = request.POST.get("engine", "local")
    use_model = engine != "local"
    config = connected_model(request.user) if use_model else None
    project = row.project
    if (
        row.status != "RUNNING"
        or not row.deadline
        or row.deadline <= timezone.now()
        or row.revision != project.setup_revision
    ):
        messages.error(request, "This workspace is no longer current. Start a new session.")
    elif row.agent_run_id:
        messages.error(request, "Wait for the current task or cancel it first.")
    elif row.messages.filter(role="USER").count() >= settings.MAX_TURNS:
        messages.error(
            request, "Session task limit reached. Review your changes or start a new session."
        )
    elif Review.objects.filter(session=row).exclude(job="", candidate="").exists():
        messages.error(
            request, "Review is in progress or publication has started. Open Review changes."
        )
    elif not 1 <= len(text) <= 3000 or sensitive(text, request.user, project):
        messages.error(request, "Enter up to 3,000 characters and keep credentials out of chat.")
    elif project.github_repo_id and not use_model:
        messages.error(request, "Connect a model and send your request from the session.")
    elif (
        project.github_repo_id
        and not project.organization.membership_set.filter(user=request.user, role=Role.ADMIN).exists()
    ):
        messages.error(request, "Only project administrators can send tasks to this repository.")
    elif use_model and (not config or engine != config["provider"]):
        messages.error(request, "Check your model connection and API key, then try again.")
    else:
        Review.objects.filter(session=row).update(
            passed=False, checked_at=None, patch="", tree="", error=""
        )
        prompt = row.messages.create(role="USER", content=text, metadata={"config": config})
        row.agent_run_id = prompt.pk
        row.agent_status = "Queued"
        row.agent_cancel = False
        row.save(update_fields=["agent_run_id", "agent_status", "agent_cancel"])
    return redirect("session", pk)
