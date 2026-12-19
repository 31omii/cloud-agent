from django.conf import settings
from django.contrib.messages import get_messages
from django.forms import PasswordInput
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.urls import reverse

from .models import CodingSession, Project


def fields(form):
    """Django owns validation and choice lists. Never repopulate passwords."""
    items = []
    for bound in form:
        field = bound.field
        widget = field.widget
        kind = (
            "password"
            if isinstance(widget, PasswordInput)
            else widget.template_name.rsplit("/", 1)[-1].split(".")[0]
        )
        items.append(
            {
                "name": bound.html_name,
                "label": str(bound.label),
                "type": kind,
                "value": None if kind == "password" else bound.value(),
                "required": field.required,
                "errors": list(bound.errors),
                "options": [(str(key), str(label)) for key, label in getattr(field, "choices", [])],
                "attrs": {
                    k: v
                    for k, v in widget.attrs.items()
                    if k
                    in (
                        "rows",
                        "min",
                        "max",
                        "step",
                        "placeholder",
                        "maxlength",
                        "autocomplete",
                        "aria-label",
                    )
                },
            }
        )
    return {"items": items, "errors": list(form.non_field_errors())}


def project_link(item):
    return {
        "id": item.pk,
        "name": item.name,
        "repo": item.repository,
        "status": item.template_status,
        "url": reverse("project", args=[item.organization_id, item.pk]),
    }


def session_link(row):
    return {
        "id": row.pk,
        "title": row.title,
        "status": row.status,
        "url": reverse("session", args=[row.pk]),
    }


def session_info(row):
    return {
        **session_link(row),
        "project": project_link(row.project),
        "branch": row.branch_name,
        "base": row.base_commit,
        "head": row.commit_sha,
        "target": row.project.default_branch,
        "pr": row.pr_url,
        "runtime": "Code only"
        if row.local_snapshot
        else "E2B"
        if row.uses_cloud
        else "Sample project",
        "outcome": row.outcome,
        "label": row.get_status_display(),
    }


def props(request, name, title, data, org=None):
    user = request.user
    nav = None
    if user.is_authenticated:
        projects = (
            Project.objects.filter(organization__membership__user=user)
            .only("organization_id", "name", "repository", "template_status")
            .order_by("name")
        )
        recent = (
            CodingSession.objects.filter(user=user, project__organization__membership__user=user)
            .only("title", "status")
            .order_by("-created_at")[:6]
        )
        nav = {
            "username": user.get_username(),
            "projects": [project_link(p) for p in projects],
            "recent": [session_link(r) for r in recent],
        }
    return {
        "screen": name,
        "title": title,
        "data": data,
        "nav": nav,
        "personal": settings.PERSONAL,
        "sampleOnly": not settings.EXTERNAL,
        "org": {"name": org.name, "url": reverse("team", args=[org.pk])} if org else None,
        "csrf": get_token(request),
        "notices": [{"text": str(m), "level": m.tags} for m in get_messages(request)],
    }


def screen(request, name, title, *, org=None, **data):
    if request.method == "GET" and request.headers.get("X-Cloud-Page") == "1":
        return JsonResponse({"screen": name, "data": data})
    return render(request, "app.html", {"page": props(request, name, title, data, org)})
