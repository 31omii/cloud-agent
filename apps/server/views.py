from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from packages.shared.contracts import CurrentUser

from .core import ui
from .core.models import CodingSession
from .core.operations import signup_open
from .core.sessions import ACTIVE, COLUMNS, visible


@never_cache
@login_required
@require_GET
def privacy(request):
    return ui.screen(
        request,
        "privacy",
        "Privacy and limits",
        mode=settings.MODE,
        custom_data_dir=settings.DATA_DIR != settings.ROOT,
        external=settings.EXTERNAL,
        database="SQLite"
        if settings.DATABASES["default"]["ENGINE"].endswith("sqlite3")
        else "PostgreSQL",
        active_count=CodingSession.objects.filter(user=request.user, status__in=ACTIVE).count(),
        max_active=settings.MAX_USER_SESSIONS,
        max_team=settings.MAX_TEAM_SESSIONS,
        max_turns=settings.MAX_TURNS,
        signup=settings.OPEN_SIGNUP,
    )


def identity(user) -> CurrentUser:
    return {
        "id": user.pk,
        "username": user.get_username(),
        "providers": sorted(user.socialaccount_set.values_list("provider", flat=True)),
    }


@never_cache
@login_required
@require_GET
def teams_page(request):
    return ui.screen(
        request,
        "teams",
        "Teams",
        teams=[
            {"id": m.organization_id, "name": m.organization.name, "role": m.role}
            for m in request.user.membership_set.select_related("organization").order_by(
                "organization__name"
            )
        ],
    )


def home(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    return ui.screen(request, "home", "Coding workspaces", signup=signup_open())


@never_cache
@login_required
@require_GET
def dashboard(request):
    rows = list(visible(request.user)[:100])
    return ui.screen(
        request,
        "board",
        "Sessions",
        board=[
            {
                "name": name,
                "cards": [
                    {
                        **ui.session_link(r),
                        "label": r.get_status_display(),
                        "branch": r.branch_name,
                        "project": r.project.name,
                        "outcome": r.outcome,
                        "created": r.created_at,
                    }
                    for r in rows
                    if r.status in statuses
                ],
            }
            for name, statuses in COLUMNS
        ],
        has_team=bool(rows) or request.user.membership_set.exists(),
    )


@never_cache
@require_GET
def me(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Sign in first."}, status=401)
    return JsonResponse(identity(request.user))


@require_POST
def sign_out(request):
    logout(request)
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"success": True})
    return redirect("account_login")
