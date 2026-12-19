from datetime import timedelta
from uuid import UUID

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, OuterRef, Q
from django.db.models.functions import Coalesce, Greatest
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from . import sessions, teams, ui
from .models import OUTCOMES, ChatMessage, CodingSession, Organization, Project, Review
from .review import SUITES
from .views import read_api

WINDOWS = [("", "All time"), ("1", "Last 24 hours"), ("7", "Last 7 days"), ("30", "Last 30 days")]


def scope(user, org_id):
    if org_id:
        org, _ = teams.access(user, org_id)
        return org, CodingSession.objects.filter(
            project__organization=org, project__organization__membership__user=user
        )
    return None, sessions.visible(user)


def latest(rows):
    # Any missing timestamp falls back to creation, including on SQLite.
    message = ChatMessage.objects.filter(session_id=OuterRef("pk")).reverse().values("created_at")[:1]
    times = [
        message,
        "ended_at",
        "review__checked_at",
        "review__approved_at",
        "review__pr_recorded_at",
        "review__merged_at",
    ]
    return rows.annotate(
        activity=Greatest(*(Coalesce(field, "created_at") for field in times))
    ).order_by("-activity", "-id")


def related(rows):
    return rows.select_related("user", "project__organization", "review").defer(
        "agent_draft",
        "sandbox_id",
        "review__patch",
        "review__ticket",
        "project__encrypted_env",
        "project__build_log",
        "project__setup_chat",
        "project__setup_report",
        "project__instructions",
        "user__password",
        "user__email",
    )


def matching(rows, term):
    if not term:
        return rows
    query = (
        Q(title__icontains=term)
        | Q(project__name__icontains=term)
        | Q(project__organization__name__icontains=term)
        | Q(project__repository__icontains=term)
        | Q(user__username__icontains=term)
        | Q(branch_name__icontains=term)
        | Q(commit_sha__istartswith=term)
        | Q(review__merge_sha__istartswith=term)
        | Q(base_commit__istartswith=term)
    )
    if len(term) in (32, 36):
        try:
            query |= Q(pk=UUID(term))
        except ValueError:
            pass
    number = term.removeprefix("#")
    if number.isascii() and number.isdigit() and len(number) <= 9:
        query |= Q(review__pr_number=int(number))
    return rows.filter(query)


class Filters(forms.Form):
    q = forms.CharField(
        required=False,
        max_length=160,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "aria-label": "Search sessions",
                "placeholder": "Search sessions, branches, PRs…",
            }
        ),
    )
    project = forms.ChoiceField(required=False)
    status = forms.ChoiceField(
        required=False, choices=[("", "All statuses"), *CodingSession.Status.choices]
    )
    days = forms.ChoiceField(required=False, choices=WINDOWS)
    member = forms.ChoiceField(required=False)
    outcome = forms.ChoiceField(
        required=False, choices=[("", "All"), *OUTCOMES.items(), ("none", "No outcome")]
    )

    def __init__(self, data, user, org, rows):
        super().__init__(data)
        projects = Project.objects.filter(organization__membership__user=user)
        if org:
            projects = projects.filter(organization=org)
            authors = rows.order_by("user__username").values_list("user_id", "user__username").distinct()
            self.fields["member"].choices = [("", "All members"), *authors]
        else:
            del self.fields["member"]
        self.fields["project"].choices = [
            ("", "All projects"),
            *(
                (p.pk, p.name if org else f"{p.name} · {p.organization.name}")
                for p in projects.select_related("organization")
                .only("name", "organization__name")
                .order_by("name")
            ),
        ]
        for field, title in (
            ("project", "Project"),
            ("status", "Status"),
            ("days", "Activity period"),
            ("member", "Member"),
        ):
            if field in self.fields:
                self.fields[field].widget.attrs["aria-label"] = title


def listing(request, org_id):
    org, rows = scope(request.user, org_id)
    form = Filters(request.GET, request.user, org, rows)
    rows = latest(rows)
    if not form.is_valid():
        rows = rows.none()
    data = form.cleaned_data
    rows = matching(rows, data.get("q"))
    for key, lookup in (("project", "project_id"), ("status", "status"), ("member", "user_id")):
        if data.get(key):
            rows = rows.filter(**{lookup: data[key]})
    if data.get("days"):
        rows = rows.filter(activity__gte=timezone.now() - timedelta(days=int(data["days"])))
    counts = {
        entry["outcome"]: entry["total"]
        for entry in rows.order_by().values("outcome").annotate(total=Count("pk"))
    }
    tabs = [
        (key, label, sum(counts.values()) if not key else counts.get("" if key == "none" else key, 0))
        for key, label in form.fields["outcome"].choices
    ]
    if outcome := data.get("outcome"):
        rows = rows.filter(outcome="" if outcome == "none" else outcome)
    page = Paginator(related(rows), 20).get_page(request.GET.get("page"))
    return org, form, tabs, page


@never_cache
@login_required
@require_GET
def index(request, org_id=None):
    org, form, tabs, page = listing(request, org_id)
    return ui.screen(
        request,
        "history",
        "Team activity" if org else "Session history",
        org=org,
        form=ui.fields(form),
        tabs=tabs,
        rows=records_data(page, org),
        teams=list(
            Organization.objects.filter(membership__user=request.user)
            .order_by("name")
            .values("id", "name")
        ),
    )


def check_result(row):
    review = getattr(row, "review", None)
    if review and review.checked_at:
        return {"suite": review.suite, "passed": review.passed, "checked_at": review.checked_at}


def detail_url(row, org):
    if org:
        return reverse("activity_detail", args=[org.pk, row.pk])
    return reverse("session", args=[row.pk])


@read_api
def records(request, org_id=None):
    org, form, _, page = listing(request, org_id)
    return {**records_data(page, org), "errors": list(form.errors)}


def pagination(page):
    return {"page": page.number, "pages": page.paginator.num_pages, "total": page.paginator.count}


def records_data(page, org):
    return {
        **pagination(page),
        "sessions": [
            {
                "id": r.pk,
                "title": r.title,
                "project": r.project.name,
                "team": r.project.organization.name,
                "label": r.get_status_display(),
                "repository": r.project.repository,
                "owner": r.user.username,
                "branch": r.branch_name,
                "status": r.status,
                "outcome": r.outcome,
                "activity": r.activity,
                "created_at": r.created_at,
                "ended_at": r.ended_at,
                "commit": r.commit_sha,
                "merge_commit": getattr(getattr(r, "review", None), "merge_sha", ""),
                "pr_url": r.pr_url,
                "practice": not r.project.github_repo_id,
                "check": check_result(r),
                "pr_number": getattr(getattr(r, "review", None), "pr_number", None),
                "url": detail_url(r, org),
            }
            for r in page
        ],
    }


@read_api
def search(request):
    term = request.GET.get("q", "").strip()[:160]
    if not term:
        return {"matches": []}
    user = request.user
    rows = latest(matching(sessions.visible(user), term))
    hits = [
        {
            "name": r.title,
            "note": f"{r.project.name} · {r.get_status_display()}",
            "url": detail_url(r, None),
        }
        for r in related(rows)[:8]
    ]
    projects = (
        Project.objects.filter(organization__membership__user=user)
        .filter(Q(name__icontains=term) | Q(repository__icontains=term))
        .order_by("name")
    )
    for p in projects.only("name", "organization_id", "repository")[:5]:
        hits.append(
            {
                "name": p.name,
                "note": p.repository,
                "url": reverse("project", args=[p.organization_id, p.pk]),
            }
        )
    for org in Organization.objects.filter(membership__user=user, name__icontains=term).order_by("name")[
        :5
    ]:
        hits.append(
            {"name": org.name, "note": "Team activity", "url": reverse("team_history", args=[org.pk])}
        )
    return {"matches": hits}


@never_cache
@login_required
@require_GET
def detail(request, pk, org_id=None):
    org, rows = scope(request.user, org_id)
    row = get_object_or_404(related(rows), pk=pk)
    if not org and row.status in sessions.ACTIVE:
        return sessions.workspace(request, row)
    review = getattr(row, "review", None)
    events = [(row.created_at, "Session created")]
    if review:
        if review.checked_at:
            check = SUITES.get(review.suite, "Check")
            events.append((review.checked_at, f"{check} · {'passed' if review.passed else 'failed'}"))
        if review.approved_at:
            events.append((review.approved_at, "Branch push approved"))
        if review.pr_recorded_at:
            events.append((review.pr_recorded_at, f"PR #{review.pr_number} recorded"))
        if review.merged_at:
            events.append((review.merged_at, "Pull request merged"))
    if row.ended_at:
        events.append((row.ended_at, "Workspace removed"))
    entries = None
    if not org:
        history = row.messages.annotate(position=F("_order") + 1)
        if request.GET.get("tools") == "1":
            history = history.filter(role="SYSTEM", metadata__has_key="tool")
        entries = Paginator(history, 40).get_page(request.GET.get("page"))
    elapsed = max(0, int(((row.ended_at or timezone.now()) - row.created_at).total_seconds()))
    private = {}
    if not org:
        private = {
            "detail": row.detail,
            "attempted": bool(review and review.candidate),
            "tokens_in": row.tokens_in,
            "tokens_out": row.tokens_out,
            "cost": row.cost_usd,
            "pager": pagination(entries),
            "entries": [
                {
                    "role": m.role,
                    "engine": m.engine,
                    "content": m.content,
                    "time": m.created_at,
                    "tool": m.metadata.get("tool"),
                    "suite": m.metadata.get("suite"),
                    "position": m.position,
                }
                for m in entries
            ],
        }
    return ui.screen(
        request,
        "report",
        row.title,
        org=row.project.organization,
        row=ui.session_info(row),
        owner=row.user.username,
        mine=row.user_id == request.user.pk,
        shared=bool(org),
        events=sorted(events),
        reviewed=bool(review),
        pr_number=review.pr_number if review else None,
        merge=review.merge_sha if review else "",
        duration=f"{elapsed // 60}m {elapsed % 60}s",
        **private,
    )


@login_required
@require_POST
@transaction.atomic
def delete(request, pk):
    row = get_object_or_404(sessions.visible(request.user).select_for_update(), pk=pk)
    busy = Review.objects.select_for_update().filter(session=row).exclude(job="").exists()
    if (
        row.status in sessions.ACTIVE
        or not row.ended_at
        or row.agent_run_id
        or busy
        or row.sandbox_id
        or row.allocating
        or row.lease
    ):
        messages.error(request, "Wait for the session, cleanup and review jobs to finish.")
    elif request.POST.get("confirm") != "DELETE":
        messages.error(request, "Type DELETE to confirm removal of this session record.")
    else:
        row.delete()
        messages.success(request, "Session history removed. Published branches and PRs are unchanged.")
        return redirect("history")
    return redirect("session", pk)
