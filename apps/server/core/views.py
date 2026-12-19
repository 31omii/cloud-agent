import time
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import github, teams, ui, vault
from .forms import InviteForm, ProjectForm, TeamForm, valid_env
from .models import PersonalKey, Project
from .privacy import sensitive
from .sessions import PERSONAL_SNAPSHOT_MINUTES, allowed


def page(view):
    return never_cache(login_required(require_http_methods(["GET", "POST"])(view)))


def action(view):
    @wraps(view)
    def handle(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except ValidationError as error:
            messages.error(request, error.messages[0])
        except ProtectedError:
            messages.error(request, "This item has coding history and cannot be deleted.")
        except IntegrityError:
            messages.error(request, "That record already exists or has changed. Refresh and try again.")
        except github.GitHubError as error:
            messages.error(request, str(error))
        if kwargs.get("org_id"):
            return redirect("team", kwargs["org_id"])
        return redirect("dashboard")

    return never_cache(login_required(require_POST(handle)))


def unsafe_settings(request, fields, project=None):
    if request.method != "POST":
        return False
    # Reject before binding. Even invalid forms can echo submitted values into React.
    values = (v for key in fields for v in request.POST.getlist(key))
    if sensitive("\n".join(values), request.user, project):
        messages.error(
            request, "Keep credentials out of shared settings. Use the encrypted fields instead."
        )
        return True
    return False


@page
@sensitive_post_parameters()
def team_form(request, org_id=None):
    org = teams.access(request.user, org_id, admin=True)[0] if org_id else None
    if unsafe_settings(request, TeamForm.Meta.fields):
        return redirect(request.path)
    form = TeamForm(request.POST if request.method == "POST" else None, instance=org)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                if org_id:
                    teams.access(request.user, org_id, admin=True, lock=True)
                    org.save(update_fields=["name", "slug"])
                else:
                    org = teams.create_team(request.user, form)
            return redirect("team", org.pk)
        except IntegrityError:
            form.add_error("slug", "That team address is already in use.")
    return ui.screen(
        request, "form", "Edit team" if org else "Create team", org=org, form=ui.fields(form)
    )


@never_cache
@login_required
@require_GET
def team(request, org_id):
    org, admin = teams.access(request.user, org_id)
    controls = {}
    if admin:
        controls = {
            "invites": list(
                org.invite_set.filter(accepted_at=None, expires_at__gt=timezone.now()).values(
                    "id", "email", "role", "expires_at"
                )
            ),
            "form": ui.fields(InviteForm()),
            "app": settings.GH_APP_SLUG if github.configured() else "",
            "account": org.github_account,
            "choices": available_choices(request, org_id),
        }
    return ui.screen(
        request,
        "team",
        org.name,
        org=org,
        slug=org.slug,
        admin=admin,
        id=org.pk,
        members=[
            {"id": m.pk, "name": m.user.username, "role": m.role}
            for m in org.membership_set.select_related("user")
        ],
        projects=[ui.project_link(p) for p in org.project_set.defer("encrypted_env").order_by("name")],
        **controls,
    )


@action
@transaction.atomic
def delete_team(request, org_id):
    org, _ = teams.access(request.user, org_id, admin=True, lock=True)
    if request.POST.get("confirm") != org.slug:
        raise ValidationError("Enter the team slug to confirm deletion.")
    org.delete()
    return redirect("dashboard")


@action
def member(request, org_id, member_id):
    teams.change_member(request.user, org_id, member_id, request.POST.get("role"))
    if not request.user.membership_set.filter(organization_id=org_id).exists():
        return redirect("dashboard")
    return redirect("team", org_id)


@action
def invite(request, org_id):
    org, _ = teams.access(request.user, org_id, admin=True)
    form = InviteForm(request.POST)
    if not form.is_valid():
        raise ValidationError("Check the invitation role and optional email.")
    code = teams.issue_invite(org, **form.cleaned_data)
    # Return it exactly once. Do not include the secret in a URL or flash cookie.
    return ui.screen(request, "invitation", "Invitation code", org=org, code=code)


@action
def revoke(request, org_id, invite_id):
    org, _ = teams.access(request.user, org_id, admin=True)
    get_object_or_404(org.invite_set, pk=invite_id, accepted_at=None).delete()
    return redirect("team", org_id)


@action
@sensitive_post_parameters("code")
def join(request):
    org = teams.accept_invite(request.user, request.POST.get("code", "").strip())
    return redirect("team", org.pk)


def available_choices(request, org_id):
    grant = request.session.get("installation_choices", {})
    if (
        grant.get("org") == str(org_id)
        and grant.get("user") == request.user.pk
        and time.time() - grant.get("time", 0) < 300
    ):
        return grant["choices"]
    return {}


@action
def connect(request, org_id):
    org, _ = teams.access(request.user, org_id, admin=True)
    if request.POST.get("action") == "authorize":
        return redirect(github.authorize(request, org))
    with transaction.atomic():
        org, _ = teams.access(request.user, org_id, admin=True, lock=True)
        if org.project_set.filter(github_repo_id__isnull=False).exists():
            raise ValidationError("Remove linked GitHub projects before changing installations.")
        if request.POST.get("action") == "disconnect":
            org.github_installation_id, org.github_account = None, ""
        else:
            key = request.POST.get("installation")
            choices = available_choices(request, org_id)
            if key not in choices:
                raise ValidationError("Authorize this account first. The selection lasts five minutes.")
            org.github_installation_id, org.github_account = int(key), choices[key]
        org.save(update_fields=["github_installation_id", "github_account"])
        request.session.pop("installation_choices", None)
    return redirect("team", org.pk)


@never_cache
@login_required
@require_GET
def github_callback(request):
    try:
        flow = github.validate_callback(request)
        org, _ = teams.access(request.user, flow["org"], admin=True)
        choices = github.owned_installations(flow, request.GET["code"])
        request.session["installation_choices"] = {
            "org": str(org.pk),
            "user": request.user.pk,
            "time": time.time(),
            "choices": choices,
        }
        if not choices:
            messages.error(request, "No eligible installations found. Install as an owner first.")
        return redirect("team", org.pk)
    except github.GitHubError as error:
        messages.error(request, str(error))
        return redirect("dashboard")


@page
@sensitive_post_parameters()
def project_form(request, org_id, project_id=None):
    org, _ = teams.access(request.user, org_id, admin=True)
    current = get_object_or_404(org.project_set, pk=project_id) if project_id else None
    try:
        catalog = None if current else github.repositories(org)
    except github.GitHubError as error:
        messages.error(request, str(error))
        return redirect("team", org_id)
    if unsafe_settings(request, [*ProjectForm.Meta.fields, "repository"], current):
        return redirect(request.path)
    form = ProjectForm(
        request.POST if request.method == "POST" else None, instance=current, catalog=catalog
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                locked, _ = teams.access(request.user, org_id, admin=True, lock=True)
                if locked.github_installation_id != org.github_installation_id:
                    raise ValidationError("The installation changed. Reload this page.")
                if current:
                    item = get_object_or_404(locked.project_set.select_for_update(), pk=project_id)
                else:
                    entry = next(r for r in catalog if r["name"] == form.cleaned_data["repository"])
                    item = Project(
                        organization=locked,
                        repository=entry["name"],
                        github_repo_id=entry["id"],
                        default_branch=entry["branch"],
                    )
                for field in form.Meta.fields:
                    setattr(item, field, form.cleaned_data[field])
                item.invalidate_setup()
                item.save()
            return redirect("project", org.pk, item.pk)
        except IntegrityError:
            form.add_error(None, "This team already has a project for that repository.")
        except ValidationError as error:
            form.add_error(None, error)
    return ui.screen(
        request,
        "form",
        "Edit project" if current else "Add project",
        org=org,
        form=ui.fields(form),
        project=current.repository if current else "",
        project_form=True,
    )


@never_cache
@login_required
@require_GET
def project(request, org_id, project_id):
    org, admin = teams.access(request.user, org_id)
    item = get_object_or_404(org.project_set, pk=project_id)
    config = None
    if admin:
        config = {
            "instructions": item.instructions,
            "install": item.install_commands,
            "start": item.startup_commands,
            "migrate": item.migration_commands,
            "paths": item.allowed_file_patterns,
            "env": bool(item.encrypted_env),
        }
    return ui.screen(
        request,
        "project",
        item.name,
        org=org,
        item=ui.project_link(item),
        config=config,
        launchable=allowed(item, request.user),
        branch=item.default_branch,
        port=item.dev_server_port,
        minutes=item.max_minutes,
        snapshot_minutes=PERSONAL_SNAPSHOT_MINUTES
        if settings.PERSONAL and item.github_repo_id
        else None,
        budget=item.budget_usd,
        services=item.required_services,
    )


@action
@transaction.atomic
def delete_project(request, org_id, project_id):
    org, _ = teams.access(request.user, org_id, admin=True, lock=True)
    item = get_object_or_404(org.project_set, pk=project_id)
    if request.POST.get("confirm") != item.name:
        raise ValidationError("Enter the project name to confirm deletion.")
    item.delete()
    return redirect("team", org_id)


@action
@sensitive_post_parameters("env")
@transaction.atomic
def environment(request, org_id, project_id):
    org, _ = teams.access(request.user, org_id, admin=True, lock=True)
    item = get_object_or_404(org.project_set.select_for_update(), pk=project_id)
    env = request.POST.get("env", "").strip()
    if request.POST.get("action") == "clear":
        item.encrypted_env = b""
    elif valid_env(env):
        item.encrypted_env = vault.seal(env)
    else:
        messages.error(request, "Use unique NAME=value lines, up to 50,000 characters.")
        return redirect("project", org_id, project_id)
    item.invalidate_setup()
    item.save()
    messages.success(request, "Project environment updated.")
    return redirect("project", org_id, project_id)


@page
@sensitive_post_parameters("key")
def personal_key(request):
    if settings.PERSONAL:
        return redirect("connections")
    keys = PersonalKey.objects.filter(user=request.user)
    if request.method == "POST":
        value = request.POST.get("key", "").strip()
        if request.POST.get("action") == "clear":
            keys.delete()
            messages.success(request, "Personal key removed.")
        elif request.POST.get("provider", "openai") not in {"openai", "openrouter", "vercel"}:
            messages.error(request, "Select a supported provider.")
        elif 8 <= len(value) <= 4096 and not any(c.isspace() for c in value):
            PersonalKey.objects.update_or_create(
                user=request.user,
                defaults={
                    "ciphertext": vault.seal(value),
                    "provider": request.POST.get("provider", "openai"),
                },
            )
            messages.success(request, "Personal key saved.")
        else:
            messages.error(request, "Enter 8–4096 characters without whitespace.")
        return redirect("personal_key")
    return ui.screen(
        request, "key", "Personal model key", configured=keys.values_list("provider", flat=True).first()
    )


def read_api(view):
    @wraps(view)
    def handle(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Sign in first."}, status=401)
        return JsonResponse(view(request, *args, **kwargs))

    return never_cache(require_GET(handle))


@read_api
def my_teams(request):
    rows = request.user.membership_set.select_related("organization")
    return {
        "teams": [{"id": r.organization_id, "name": r.organization.name, "role": r.role} for r in rows]
    }


@read_api
def projects(request, org_id):
    org, _ = teams.access(request.user, org_id)
    return {
        "projects": list(
            org.project_set.values("id", "name", "repository", "default_branch", "template_status")
        )
    }


@read_api
def key_status(request):
    return {"configured": PersonalKey.objects.filter(user=request.user).exists()}


@never_cache
@require_GET
def repos(request, org_id):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Sign in first."}, status=401)
    org, _ = teams.access(request.user, org_id, admin=True)
    try:
        return JsonResponse(
            {
                "practice": not (settings.PERSONAL or org.github_installation_id),
                "repositories": github.repositories(org),
            }
        )
    except github.GitHubError as error:
        return JsonResponse({"error": str(error)}, status=502)
