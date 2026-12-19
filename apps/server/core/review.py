from datetime import timedelta
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from . import changes, github, ui, worker
from .changes import ReviewError
from .models import CodingSession, Review, Role
from .operations import audit
from .publish import Remote
from .sessions import visible

SUITES = {"heading": "Page heading", "pytest": "python -m pytest -q", "npm": "npm test"}
JOBS = {
    "check": "Checking changes",
    "publish": "Publishing reviewed changes",
    "merge": "Merging pull request",
}


def current(row):
    return (
        row.status == "RUNNING"
        and not row.agent_run_id
        and row.deadline
        and row.deadline > timezone.now()
        and row.revision == row.project.setup_revision
    )


def admin(row):
    return row.project.organization.membership_set.filter(user=row.user_id, role=Role.ADMIN).exists()


def can_merge(row, review):
    return bool(
        row.outcome == "PR_CREATED"
        and row.status == "COMPLETED"
        and review
        and review.pr_number
        and review.passed
        and review.checked_at
        and review.approved_at
        and review.candidate
        and not review.merged_at
        and row.commit_sha == review.candidate
        and row.revision == row.project.setup_revision
        and admin(row)
    )


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def page(request, pk):
    if request.method == "POST":
        with transaction.atomic():
            row = get_object_or_404(visible(request.user).select_for_update(), pk=pk)
            review = Review.objects.select_for_update().filter(session=row).first()
            try:
                enqueue(row, review, request.POST)
            except ReviewError as error:
                messages.error(request, str(error))
        return redirect("review", pk)
    row = get_object_or_404(visible(request.user), pk=pk)
    if row.project.github_repo_id and not admin(row):
        return redirect("session", pk)
    review = Review.objects.filter(session=row).first()
    files = changes.sections(review.patch) if review else []
    return ui.screen(
        request,
        "review",
        "Review changes",
        org=row.project.organization,
        row=ui.session_info(row),
        deadline=row.deadline,
        review={
            k: getattr(review, k)
            for k in (
                "error",
                "checked_at",
                "passed",
                "tree",
                "suite",
                "pr_number",
                "merged_at",
                "merge_sha",
                "ticket",
                "candidate",
            )
        }
        if review
        else {},
        project_tests=row.project_tests,
        github=bool(row.project.github_repo_id),
        files=files,
        added=sum(file["added"] for file in files),
        removed=sum(file["removed"] for file in files),
        suite=SUITES.get(review.suite) if review else None,
        live=current(row),
        can_publish=github.can_publish(row.project),
        can_merge=can_merge(row, review) and github.can_publish(row.project),
        progress=JOBS.get(review.job) if review else None,
    )


def enqueue(row, review, data):
    job = data.get("action")
    if (review and review.job) or (row.project.github_repo_id and not admin(row)):
        raise ReviewError("Review is busy or access changed.")
    if job in {"merge", "publish"} and not github.can_publish(row.project):
        raise ReviewError("This repository is read-only. Check Connections.")
    if job == "merge":
        if not can_merge(row, review):
            raise ReviewError("Only a current team admin can merge a finalized pull request.")
    elif not current(row):
        raise ReviewError("Wait for the agent or start a current session to review changes.")
    elif job == "check" and not (review and review.candidate):
        suite = data.get("suite", "heading")
        if suite not in ({"pytest", "npm"} if row.project_tests else {"heading"}):
            raise ReviewError("Select an available check.")
        review = review or Review(session=row)
        review.suite = suite
        review.passed = False
        review.checked_at = None
        review.patch = review.tree = ""
    elif job != "publish" or not review or not review.tree or not review.passed:
        raise ReviewError("Run a passing check on the changes before publishing.")
    if job != "check" and (data.get("ticket") != str(review.ticket) or data.get("approve") != "yes"):
        raise ReviewError("Review the latest changes and explicitly approve this action.")
    review.job = job
    review.ticket = uuid4()
    review.error = ""
    review.started_at = None
    review.save()
    audit("review_queued", row.user_id, operation=job)


def execute(review, owned):
    row = review.session

    def authorize():
        live = CodingSession.objects.filter(
            worker.authorized(),
            pk=row.pk,
            project__setup_revision=row.revision,
            project__repository=row.project.repository,
            project__github_repo_id=row.project.github_repo_id,
            project__default_branch=row.project.default_branch,
        )
        if review.job == "merge":
            allowed = (
                can_merge(row, review) and live.filter(status="COMPLETED", outcome="PR_CREATED").exists()
            )
        else:
            allowed = live.filter(
                status="RUNNING", deadline__gt=timezone.now(), agent_run_id=None
            ).exists()
        if not allowed or not owned.exists():
            raise ReviewError("Session, setup or access changed. Operation stopped.")

    authorize()
    if review.job == "merge":
        sha = Remote(review).merge(authorize)
        with transaction.atomic():
            if owned.update(merged_at=timezone.now(), merge_sha=sha, job=""):
                CodingSession.objects.filter(pk=row.pk).update(outcome="COMMITTED_TO_MAIN")
        return

    with TemporaryDirectory() as folder:
        changes.prepare_base(folder, row)
        workspace = changes.Workspace(row)
        files = workspace.capture()
        tree, patch = changes.build(folder, workspace, files)
        authorize()
        if review.job == "check":
            passed = workspace.check(review.suite)
            if workspace.capture() != files:
                raise ReviewError("Files changed during the check. Review again.")
            authorize()
            owned.update(job="", tree=tree, patch=patch, checked_at=timezone.now(), passed=passed)
            return
        if not review.passed or review.tree != tree or review.patch != patch:
            if not review.candidate:
                owned.update(passed=False, checked_at=None, patch="", tree="")
            raise ReviewError("The changes no longer match the checked diff. Run a new review.")
        sha = changes.commit(folder, review)
        if review.candidate and sha != review.candidate:
            raise ReviewError("The approved commit changed. Publication stopped.")
        review.candidate = sha
        remote = Remote(review)
        authorize()
        if not owned.update(candidate=sha, approved_at=review.approved_at or timezone.now()):
            return
        try:
            remote.push(folder, authorize)
        except CalledProcessError as error:
            if row.project.github_repo_id and b"403" in (error.stderr or b""):
                raise ReviewError(
                    "GitHub denied the push. Check the selected repository, Contents write "
                    "permission and branch rules before retrying."
                ) from None
            raise
        authorize()
        CodingSession.objects.filter(pk=row.pk).update(commit_sha=sha)
        number, url = remote.open_pr(authorize)
        with transaction.atomic():
            if owned.update(pr_number=number, pr_recorded_at=timezone.now(), job=""):
                session = CodingSession.objects.filter(pk=row.pk)
                session.update(outcome="PR_CREATED", pr_url=url)
                session.filter(status="RUNNING").update(
                    status="STOPPING", detail="PR opened. Cleaning up."
                )


def tick():
    now = timezone.now()
    pending = Review.objects.exclude(job="")
    # Never automatically replay an interrupted external write.
    pending.filter(started_at__lt=now - timedelta(minutes=10)).update(
        job="", error="Worker interrupted. Check the remote branch and PR before retrying."
    )
    waiting = pending.filter(started_at=None)
    review = waiting.select_related("session__project__organization").order_by("created_at").first()
    if not review:
        return False
    owned = Review.objects.filter(pk=review.pk, ticket=review.ticket, job=review.job)
    if not owned.filter(started_at=None).update(started_at=now):
        return False
    try:
        execute(review, owned)
        audit("review_finished", review.session.user_id, operation=review.job)
    except (ReviewError, github.GitHubError) as error:
        audit("review_rejected", review.session.user_id, operation=review.job)
        owned.update(job="", error=str(error))
    except Exception:
        owned.update(
            job="",
            error="Operation failed. Check workspace access, Git, tests and repository permissions.",
        )
    return True
