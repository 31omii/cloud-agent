from datetime import timedelta
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from . import ui
from .models import CodingSession as Session
from .models import PersonalConnection, Project, Role
from .operations import audit
from .privacy import sensitive

PERSONAL_SNAPSHOT_MINUTES = 60
ACTIVE = ["STARTING", "RUNNING", "STOPPING"]
COLUMNS = [
    ("Starting", ["STARTING"]),
    ("Running", ["RUNNING", "STOPPING"]),
    ("Needs attention", ["ERRORED", "TIMED_OUT"]),
    ("Closed", ["COMPLETED"]),
]


def visible(user):
    return (
        Session.objects.filter(user=user, project__organization__membership__user=user)
        .select_related("project", "project__organization")
        .order_by("-created_at")
    )


def allowed(item, user):
    if item.template_status != "READY" or not item.template_id:
        return False
    if not item.github_repo_id:
        return item.template_id == item.repository + ":v1" and item.repository in (
            "practice/shop",
            "practice/docs",
        )
    if settings.PERSONAL:
        link = PersonalConnection.current()
        if not link or link.repository_id != item.github_repo_id or link.user_id != user.pk:
            return False
    return bool(
        settings.EXTERNAL
        and item.can_launch
        and (
            (item.local_snapshot and settings.PERSONAL)
            or item.offers_snapshot
            or (item.uses_cloud and PersonalConnection.has_sandbox())
        )
        and item.organization.membership_set.filter(user=user, role=Role.ADMIN).exists()
    )


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def create(request):
    from .agent.chat import connected_model

    projects = Project.objects.filter(organization__membership__user=request.user).select_related(
        "organization"
    )
    selected = request.POST.get("project") or request.GET.get("project")
    choices = [p for p in projects if allowed(p, request.user)]
    item = next((p for p in choices if str(p.pk) == selected), None)
    if not selected and choices:
        item = choices[0]
    title = request.POST.get("title", "").strip()
    request_id = uuid4()
    if request.method == "POST":
        if not item or not selected:
            raise PermissionDenied
        try:
            request_id = UUID(request.POST["request_id"])
        except (KeyError, ValueError):
            raise PermissionDenied
        with transaction.atomic():
            # Serialize user and organization quotas even for distinct projects.
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            item = get_object_or_404(projects.select_for_update(), pk=item.pk)
            if not allowed(item, request.user):
                raise PermissionDenied
            previous = Session.objects.filter(request_id=request_id).first()
            if previous:
                if previous.user_id != request.user.pk or previous.project_id != item.pk:
                    raise PermissionDenied
                return redirect("session", previous.pk)
            runtime = request.POST.get("runtime")
            if runtime is not None and (
                runtime not in {"snapshot", "cloud"} or not item.offers_snapshot
            ):
                raise PermissionDenied
            snapshot = item.local_snapshot or runtime == "snapshot"
            if item.uses_cloud and not snapshot and not PersonalConnection.has_sandbox():
                raise PermissionDenied
            active = Session.objects.filter(status__in=ACTIVE)
            conflict = active.filter(project=item).exists()
            if len(title) > 160:
                title = ""
                messages.error(request, "Enter a session title of up to 160 characters.")
            elif title and sensitive(title, request.user, item):
                title = ""
                messages.error(request, "Keep credentials out of shared session titles.")
            elif active.filter(user=request.user).count() >= settings.MAX_USER_SESSIONS:
                messages.error(
                    request, "Your active session limit is reached. Close another session first."
                )
            elif (
                active.filter(project__organization=item.organization).count()
                >= settings.MAX_TEAM_SESSIONS
            ):
                messages.error(request, "Team active session limit reached. Wait for cleanup.")
            elif conflict and not request.POST.get("parallel"):
                messages.error(
                    request, "Another session is active. Confirm a separate branch to continue."
                )
            elif runtime == "snapshot" and request.POST.get("cloud"):
                messages.error(request, "Choose one runtime for this session.")
            elif item.uses_cloud and not snapshot and not request.POST.get("cloud"):
                messages.error(request, "Confirm paid cloud execution to continue.")
            else:
                pk = uuid4()
                row = Session.objects.create(
                    id=pk,
                    request_id=request_id,
                    title=title or f"{item.name} · {pk.hex[:6]}",
                    user=request.user,
                    project=item,
                    local_snapshot=snapshot,
                    revision=item.setup_revision,
                    branch_name=f"cloud-agent/{pk.hex}",
                    deadline=timezone.now()
                    + timedelta(
                        minutes=PERSONAL_SNAPSHOT_MINUTES
                        if snapshot and settings.PERSONAL
                        else item.max_minutes
                    ),
                    detail="Preparing your workspace…",
                )
                audit("session_queued", request.user.pk, cloud=row.uses_cloud)
                return redirect("session", row.pk)
    active_ids = set(
        Session.objects.filter(project__in=projects, status__in=ACTIVE).values_list(
            "project_id", flat=True
        )
    )
    return ui.screen(
        request,
        "new",
        "New session",
        choices=[
            {
                **ui.project_link(p),
                "team": p.organization.name,
                "minutes": p.max_minutes,
                "branch": p.default_branch,
                "snapshot_minutes": PERSONAL_SNAPSHOT_MINUTES if settings.PERSONAL else p.max_minutes,
                "offers": p.offers_snapshot,
                "cloud": p.uses_cloud and PersonalConnection.has_sandbox(),
                "active": p.pk in active_ids,
                "snapshot": p.local_snapshot,
            }
            for p in choices
        ],
        selected=item.pk if item else "",
        model_ready=bool(connected_model(request.user)),
        request_id=request_id,
        task=title,
    )


def workspace(request, row):
    from .agent.chat import connected_model, session_state

    config = connected_model(request.user)
    return ui.screen(
        request,
        "session",
        row.title,
        org=row.project.organization,
        row=ui.session_info(row),
        created=row.created_at,
        deadline=row.deadline,
        detail=row.detail,
        port=row.project.dev_server_port,
        budget=row.project.budget_usd,
        sample=not row.project.github_repo_id,
        code_only=row.local_snapshot,
        chat=session_state(row),
        config={k: config.get(k) for k in ("provider", "model", "free")} if config else None,
    )


@login_required
@require_POST
@transaction.atomic
def stop(request, pk):
    row = get_object_or_404(visible(request.user).select_for_update(), pk=pk)
    review = getattr(row, "review", None)
    if review and review.job:
        messages.error(request, "Wait for review to finish before stopping.")
        return redirect("review", pk)
    if review and review.candidate and not request.POST.get("acknowledge"):
        messages.error(
            request, "Confirm cleanup on the review page. A remote branch may already exist."
        )
        return redirect("review", pk)
    Session.objects.filter(pk=row.pk, status__in=["STARTING", "RUNNING"]).update(
        status="STOPPING",
        detail="Stop requested. Waiting for cleanup.",
        outcome="" if review and review.candidate else "DISCARDED",
    )
    return redirect("session", pk)
