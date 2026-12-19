import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods
from e2b import Sandbox

from . import github, ui, vault
from .models import (
    CodingSession,
    Membership,
    Organization,
    PersonalConnection,
    PersonalKey,
    Project,
    Review,
)


def check_key(kind, value):
    if not value or len(value) > 4096 or not value.isascii() or any(c.isspace() for c in value):
        return False
    try:
        if kind == "openrouter":
            if not value.startswith("sk-or-"):
                return False
            response = requests.get(
                "https://openrouter.ai/api/v1/key",
                headers={"Authorization": "Bearer " + value},
                allow_redirects=False,
                timeout=(4, 10),
            )
            return response.status_code == 200 and isinstance(response.json().get("data"), dict)
        if kind == "e2b" and value.startswith("e2b_"):
            Sandbox.list(limit=1, api_key=value, request_timeout=10).next_items()
            return True
    except Exception:
        # Network errors can contain provider-side details. Never echo a response body.
        return False
    return False


def busy():
    return (
        CodingSession.objects.filter(status__in=["STARTING", "RUNNING", "STOPPING"]).exists()
        or Project.objects.filter(template_status="BUILDING").exists()
        or Review.objects.exclude(job="").exists()
    )


def update(user, data):
    kind = data.get("service")
    if kind not in {"github", "openrouter", "e2b"}:
        raise github.GitHubError("Choose a connection.")
    clear = data.get("action") == "clear"
    value = data.get("key", "").strip()
    repo = None
    if not clear:
        if kind == "github":
            name = data.get("repository", "").strip().removeprefix("https://github.com/").rstrip("/")
            if len(name) > 200 or (
                value
                and (
                    not value.startswith("github_pat_")
                    or len(value) > 512
                    or not value.isascii()
                    or any(c.isspace() for c in value)
                )
            ):
                raise github.GitHubError(
                    "Use a fine-grained token for one repository or leave the token blank."
                )
            repo = github.inspect_repository(name, value)
            if data.get("publish") == "yes":
                github.check_push_access(repo["full_name"], value)
            if repo["full_name"].lower() in {"practice/shop", "practice/docs"}:
                raise github.GitHubError("That name is reserved for practice.")
        elif not check_key(kind, value):
            raise github.GitHubError(
                "Could not verify this key. Check its provider, permissions and network. No changes saved."
            )
    with transaction.atomic():
        if busy():
            raise github.GitHubError(
                "Finish setup, reviews and active sessions before changing connections."
            )
        if get_user_model().objects.count() != 1:
            raise PermissionDenied
        link, _ = PersonalConnection.objects.get_or_create(user=user)
        secret = vault.seal(value) if value and not clear else b""
        if kind == "openrouter":
            keys = PersonalKey.objects.filter(user=user)
            if clear:
                keys.delete()
            else:
                PersonalKey.objects.update_or_create(
                    user=user, defaults={"provider": kind, "ciphertext": secret}
                )
        elif kind == "github":
            link.github_token = secret
            link.repository = repo["full_name"] if repo else ""
            link.repository_id = repo["id"] if repo else None
            link.branch = repo["default_branch"] if repo else ""
            link.allow_publish = bool(secret and data.get("publish") == "yes")
            link.save(
                update_fields=["github_token", "repository", "repository_id", "branch", "allow_publish"]
            )
        else:
            link.sandbox_key = secret
            link.save(update_fields=["sandbox_key"])
    return "Connection removed locally." if clear else "Connection verified and saved."


@transaction.atomic
def open_project(user):
    link = PersonalConnection.objects.select_for_update().filter(user=user).first()
    if not link or not link.repository_id:
        raise github.GitHubError("Link a repository first.")
    projects = Project.objects.filter(
        organization__membership__user=user, organization__membership__role="ADMIN"
    )
    project = projects.filter(github_repo_id=link.repository_id).first()
    if not project:
        org = Organization.objects.filter(
            membership__user=user, membership__role="ADMIN", slug="personal"
        ).first()
        if not org:
            if Organization.objects.filter(slug="personal").exists():
                raise github.GitHubError("Add this repository through a team you administer.")
            org = Organization.objects.create(name="Personal", slug="personal")
            Membership.objects.create(organization=org, user=user, role="ADMIN")
        if org.project_set.filter(repository=link.repository).exists():
            raise github.GitHubError("A different repository already uses that name in this team.")
        project = Project.objects.create(
            organization=org,
            name=link.repository.split("/")[-1],
            repository=link.repository,
            github_repo_id=link.repository_id,
            default_branch=link.branch,
            allowed_file_patterns=["index.html"],
            max_minutes=10,
        )
    return redirect("setup", project.organization_id, project.pk)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("key")
def page(request):
    if (
        not settings.PERSONAL
        or not settings.EXTERNAL
        or settings.OPEN_SIGNUP
        or request.META.get("REMOTE_ADDR") not in {"127.0.0.1", "::1"}
        or get_user_model().objects.count() != 1
    ):
        raise PermissionDenied
    if request.method == "POST":
        try:
            if request.POST.get("action") == "project":
                return open_project(request.user)
            messages.success(request, update(request.user, request.POST))
        except github.GitHubError as error:
            messages.error(request, str(error))
        return redirect("connections")
    link = PersonalConnection.current()
    return ui.screen(
        request,
        "connections",
        "Connections",
        repository=link.repository if link else "",
        starter=settings.STARTER_REPOSITORY,
        branch=link.branch if link else "",
        publish=bool(link and link.allow_publish),
        router=PersonalKey.objects.filter(user=request.user, provider="openrouter").exists(),
        sandbox=bool(link and link.sandbox_key),
        metered=settings.ALLOW_E2B,
    )
