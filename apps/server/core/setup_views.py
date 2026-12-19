import re
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from . import builds, github, inspection, teams, ui
from .models import PersonalConnection, Project
from .privacy import redact, saved_values, sensitive
from .sessions import allowed


def load(request, org_id, project_id):
    org, _ = teams.access(request.user, org_id, admin=True)
    item = get_object_or_404(org.project_set, pk=project_id)
    builds.expire(item)
    return item


def mutate(item, **fields):
    saved = Project.objects.filter(pk=item.pk, setup_revision=item.setup_revision).update(
        setup_revision=uuid4(), **fields
    )
    if not saved:
        raise inspection.SetupError("Another request changed the setup. Reload and try again.")


def submit(request, item):
    action = request.POST.get("action")
    if request.POST.get("revision") != str(item.setup_revision):
        raise inspection.SetupError("This page is out of date. Review the current settings.")
    if item.template_status == Project.Status.BUILDING:
        raise inspection.SetupError("A build is already in progress.")
    reset = dict(
        template_status=Project.Status.PENDING, template_id="", setup_started=None, build_log=""
    )
    if action == "inspect":
        report = inspection.inspect_project(item)
        mutate(item, **reset, setup_report=report, setup_chat=[])
    elif not item.setup_report:
        raise inspection.SetupError("Inspect the repository first.")
    elif action == "apply":
        report = item.setup_report
        mutate(
            item,
            **reset,
            install_commands=report["install"],
            startup_commands=report["start"],
            migration_commands=report["migrate"],
            required_services=report["services"],
            dev_server_port=report["port"],
        )
        messages.success(request, "Suggested settings saved. Review before building.")
    elif action == "ask":
        question = request.POST.get("question", "").strip()
        if (
            not 1 <= len(question) <= 500
            or re.search(r"=|://", question)
            or sensitive(question, request.user, item)
        ):
            raise inspection.SetupError(
                "Ask a short setup question without credentials, URLs or assignments."
            )
        reply = inspection.answer(item, question, request.user, request.POST.get("ai") == "yes")
        reply = redact(reply, saved_values(request.user, item))
        # Guidance alone does not invalidate a launch that already uses this recipe.
        if not Project.objects.filter(
            pk=item.pk, setup_revision=item.setup_revision, setup_chat=item.setup_chat
        ).update(setup_chat=(item.setup_chat + [{"question": question, "reply": reply}])[-12:]):
            raise inspection.SetupError("Setup changed. Refresh and ask again.")
    elif action == "local_page":
        name = "index.html"
        if (
            not settings.PERSONAL
            or not item.github_repo_id
            or name not in item.setup_report.get("files", [])
        ):
            raise inspection.SetupError("The selected commit needs index.html at its root.")
        if item.allowed_file_patterns and name not in item.allowed_file_patterns:
            raise inspection.SetupError(f"Add {name} to the allowed file patterns first.")
        mutate(
            item,
            template_id="local:" + name,
            template_status=Project.Status.READY,
            build_log=f"Code editing enabled for {name}. Project commands are disabled.",
        )
    elif action == "build":
        if item.github_repo_id and not settings.ALLOW_E2B:
            raise inspection.SetupError("Metered E2B execution is disabled.")
        if item.github_repo_id and request.POST.get("confirm") != "yes":
            raise inspection.SetupError("Confirm cloud execution after reviewing the commands.")
        builds.start(item, request.user)
    else:
        raise inspection.SetupError("Unknown setup action.")


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def setup(request, org_id, project_id):
    item = load(request, org_id, project_id)
    if request.method == "POST":
        try:
            submit(request, item)
        except (github.GitHubError, inspection.SetupError) as error:
            messages.error(request, str(error))
        response = redirect("setup", org_id, project_id)
        if request.POST.get("action") == "ask":
            response["Location"] += "?guide=open#guide"
        return response
    return ui.screen(
        request,
        "setup",
        f"Set up {item.name}",
        org=item.organization,
        item=ui.project_link(item),
        revision=item.setup_revision,
        branch=item.default_branch,
        github=bool(item.github_repo_id),
        chat=item.setup_chat,
        log=item.build_log,
        template=item.template_id,
        saved={
            "install": item.install_commands,
            "start": item.startup_commands,
            "migrate": item.migration_commands,
            "services": item.required_services,
            "port": item.dev_server_port,
        },
        report=item.setup_report,
        launchable=allowed(item, request.user),
        cloud_enabled=PersonalConnection.has_sandbox(),
        allow_e2b=settings.ALLOW_E2B,
        ai_enabled=bool(settings.SETUP_OPENAI_MODEL),
    )


@never_cache
@login_required
@require_GET
def status(request, org_id, project_id):
    item = load(request, org_id, project_id)
    return JsonResponse(
        {
            "status": item.template_status,
            "log": item.build_log,
            "can_launch": allowed(item, request.user),
        }
    )
