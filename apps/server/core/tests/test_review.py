import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .. import changes, checkout, github, review, worker
from ..agent import runner
from ..models import CodingSession, Membership, Organization, Project, Review
from ..publish import Remote


class ReviewTests(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(SESSION_WORKSPACES=tmp))
        self.user = get_user_model().objects.create_user(username="reviewer")
        self.client.force_login(self.user)
        team = Organization.objects.create(name="Shop", slug="shop")
        self.member = Membership.objects.create(user=self.user, organization=team, role="ADMIN")
        self.project = Project.objects.create(
            organization=team,
            name="Web",
            repository="practice/shop",
            template_status="READY",
            template_id="practice/shop:v1",
        )
        self.client.post(
            reverse("session_new"), {"project": self.project.pk, "request_id": uuid4(), "title": "Cart"}
        )
        worker.tick()
        self.row = CodingSession.objects.get()
        self.url = reverse("review", args=[self.row.pk])
        self.chat = reverse("chat", args=[self.row.pk])
        self.folder = worker.workspace(self.row.pk)
        self.page = self.folder / "index.html"
        self.remote = Path(tmp) / "published" / (self.row.pk.hex + ".git")
        self.client.post(self.chat, {"message": "Fix empty cart"})
        runner.tick()

    def post(self, action, **extra):
        return self.client.post(self.url, {"action": action, **extra})

    def run_job(self, action="check", **extra):
        if action != "check":
            extra.update(approve="yes", ticket=Review.objects.get().ticket)
        self.post(action, **extra)
        self.assertTrue(review.tick())
        result = Review.objects.get()
        self.row.refresh_from_db()
        return result

    def test_full_review_push_cleanup_and_separate_merge(self):
        item = self.run_job()
        self.assertTrue(item.passed, item.error)
        self.assertIn("+        <h1>Your cart is empty</h1>", item.patch)
        self.assertEqual(changes.sections(item.patch)[0]["added"], 1)
        self.assertContains(self.client.get(self.url), r"\u003Ch1\u003EYour cart is empty")
        self.assertFalse(self.remote.exists())
        item = self.run_job("publish")
        self.assertEqual(self.row.outcome, "PR_CREATED", item.error)
        self.assertIsNotNone(item.pr_recorded_at)
        self.assertEqual(changes.git(self.remote, "rev-parse", "main").strip(), self.row.base_commit)
        self.assertIn(
            "Your cart is empty", changes.git(self.remote, "show", self.row.branch_name + ":index.html")
        )
        self.assertTrue(worker.tick())
        self.assertFalse(self.folder.exists())
        self.assertTrue(self.client.get(self.url).context["page"]["data"]["can_merge"])
        self.post("publish", approve="yes", ticket=item.ticket)
        self.assertFalse(review.tick())
        item = self.run_job("merge")
        self.assertEqual(self.row.outcome, "COMMITTED_TO_MAIN", item.error)
        self.assertEqual(item.merge_sha, self.row.commit_sha)
        self.post("merge", approve="yes", ticket=item.ticket)
        self.assertFalse(review.tick())
        self.assertEqual(changes.git(self.remote, "rev-parse", "main").strip(), self.row.commit_sha)
        self.assertContains(self.client.get(self.url), "COMMITTED_TO_MAIN")

    def test_check_required_csrf_and_no_implicit_approval(self):
        self.assertEqual(
            Client(enforce_csrf_checks=True).post(self.url, {"action": "check"}).status_code, 403
        )
        self.post("publish")
        self.assertFalse(review.tick())
        item = self.run_job()
        self.post("publish", ticket=item.ticket)
        self.post("publish", ticket=uuid4(), approve="yes")
        self.assertFalse(review.tick())
        self.assertFalse(self.remote.exists())

    def test_owner_only_and_revocation_while_queued(self):
        other = get_user_model().objects.create_user(username="other")
        Membership.objects.create(organization=self.project.organization, user=other, role="ADMIN")
        item = self.run_job()
        self.post("publish", approve="yes", ticket=item.ticket)
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.post("check").status_code, 404)
        self.member.delete()
        review.tick()
        self.assertFalse(self.remote.exists())

    def test_failed_check_blocks_publish(self):
        self.page.write_text("<p>empty</p>")
        item = self.run_job()
        self.assertTrue(item.checked_at)
        self.assertFalse(item.passed)
        self.post("publish", approve="yes", ticket=item.ticket)
        self.assertFalse(review.tick())
        self.assertFalse(self.client.get(self.url).context["page"]["data"]["review"]["passed"])

    def test_new_turn_invalidates_evidence_and_pending_review_blocks_chat(self):
        self.post("check")
        self.client.post(self.chat, {"message": "Run checks"})
        self.assertFalse(runner.tick())
        review.tick()
        self.client.post(self.chat, {"message": "Run checks"})
        self.assertFalse(Review.objects.get().passed)
        self.post("check")
        self.assertFalse(review.tick())

    def test_changed_after_approval(self):
        item = self.run_job()
        self.post("publish", approve="yes", ticket=item.ticket)
        self.page.write_text("<h1>Another change</h1>")
        review.tick()
        self.assertIn("no longer match", Review.objects.get().error)
        self.assertFalse(self.remote.exists())

    def test_changed_during_check(self):
        def modify(*args):
            self.page.write_text("<h1>modified</h1>")
            return True

        with patch.object(changes.Workspace, "check", side_effect=modify):
            self.assertIn("during", self.run_job().error)

    def test_block_untracked_secret_and_empty_diff(self):
        extra = self.folder / "extra.py"
        extra.write_text("untracked")
        self.assertIn("untracked", self.run_job().error)
        extra.unlink()
        self.page.write_text("<h1>password=do-not-display</h1>")
        item = self.run_job()
        self.assertIn("Sensitive", item.error)
        self.assertNotIn("do-not-display", item.patch)
        changes.git(self.folder, "restore", "index.html")
        self.assertIn("No changes", self.run_job().error)

    def test_discard_preserves_review_without_publication(self):
        self.run_job()
        self.client.post(reverse("session_stop", args=[self.row.pk]))
        worker.tick()
        self.row.refresh_from_db()
        self.assertEqual(self.row.outcome, "DISCARDED")
        self.assertFalse(self.remote.exists())
        self.assertFalse(self.folder.exists())
        self.assertContains(self.client.get(self.url), "DISCARDED")

    def test_retry_after_partial_push_and_double_click(self):
        item = self.run_job()
        for _ in range(2):
            self.post("publish", approve="yes", ticket=item.ticket)
        with patch.object(Remote, "open_pr", side_effect=TimeoutError("secret")):
            review.tick()
        self.assertFalse(review.tick())
        item.refresh_from_db()
        self.assertNotIn("secret", item.error)
        first = item.candidate
        result = self.run_job("publish")
        self.assertEqual(self.row.outcome, "PR_CREATED", result.error)
        self.assertEqual(self.row.commit_sha, first)
        self.assertEqual(
            changes.git(self.remote, "rev-list", "--count", self.row.branch_name).strip(), "2"
        )

    def test_retry_after_partial_push_checks_main_again(self):
        self.run_job()
        with patch.object(Remote, "open_pr", side_effect=TimeoutError):
            item = self.run_job("publish")
        changes.git(self.remote, "update-ref", "refs/heads/main", item.candidate)
        with patch.object(Remote, "open_pr") as create:
            self.assertIn("target branch moved", self.run_job("publish").error)
            create.assert_not_called()

    def test_no_branch_overwrite_or_unauthorized_merge(self):
        self.run_job()
        with patch.object(Remote, "open_pr", side_effect=TimeoutError):
            self.run_job("publish")
        changes.git(
            self.remote, "update-ref", "refs/heads/" + self.row.branch_name, self.row.base_commit
        )
        item = self.run_job("publish")
        self.assertIn("Another commit", item.error)
        self.assertEqual(
            changes.git(self.remote, "rev-parse", self.row.branch_name).strip(), self.row.base_commit
        )

    def test_member_cannot_merge(self):
        self.run_job()
        item = self.run_job("publish")
        worker.tick()
        self.member.role = "MEMBER"
        self.member.save()
        self.post("merge", approve="yes", ticket=item.ticket)
        self.assertFalse(review.tick())

    def test_stale_worker_and_expired_session(self):
        self.post("check")
        Review.objects.update(started_at=timezone.now() - timedelta(minutes=12))
        self.assertFalse(review.tick())
        self.assertIn("interrupted", Review.objects.get().error)
        self.post("check")
        CodingSession.objects.update(deadline=timezone.now() - timedelta(seconds=1))
        review.tick()
        self.assertFalse(Review.objects.get().passed)

    @patch.object(github, "installation_token", return_value="write")
    @patch.object(github, "_request")
    def test_github_pr_reuse_and_sha_pinned_merge(self, api, token):
        item = self.run_job()
        row = item.session
        project = row.project
        project.repository = "team/demo"
        project.github_repo_id = 10
        item.candidate = row.commit_sha = "a" * 40
        item.pr_number = 12
        head = {"ref": row.branch_name, "sha": row.commit_sha, "repo": {"id": 10}}
        base = {"ref": "main", "sha": row.base_commit, "repo": {"id": 10}}
        pr = {"number": 12, "head": head, "base": base, "merged": False, "state": "open"}
        repo = {"full_name": "team/demo", "id": 10, "default_branch": "main"}
        api.side_effect = [repo, [], pr, [pr], pr, {"merged": True, "sha": "d" * 40}]
        remote = Remote(item)
        token.assert_called_once_with(project.organization, 10, publish=True)
        for _ in range(2):
            self.assertEqual(remote.open_pr(lambda: None), (12, "https://github.com/team/demo/pull/12"))
        self.assertEqual(sum(call.args[0] == "POST" for call in api.call_args_list), 1)
        self.assertEqual(remote.merge(lambda: None), "d" * 40)
        self.assertEqual(api.call_args.kwargs["json"], {"sha": row.commit_sha})
        head["sha"] = "c" * 40
        api.side_effect = [pr]
        with self.assertRaises(changes.ReviewError):
            remote.merge(lambda: None)

    def test_merge_requires_intact_approval_and_test_evidence(self):
        self.run_job()
        item = self.run_job("publish")
        worker.tick()
        for field, value in (("passed", False), ("approved_at", None), ("checked_at", None)):
            with self.subTest(field=field):
                Review.objects.update(**{field: value})
                self.post("merge", approve="yes", ticket=item.ticket)
                self.assertFalse(review.tick())
                Review.objects.update(**{field: getattr(item, field)})

    @patch.object(github, "installation_token", return_value="fixture")
    @patch.object(github, "_request")
    def test_merge_recovery_and_refusal(self, api, token):
        item = self.run_job()
        row = item.session
        row.project.repository = "team/demo"
        row.project.github_repo_id = 10
        item.pr_number = 1
        item.candidate = row.commit_sha = "a" * 40
        repo = {"id": 10, "full_name": "team/demo", "default_branch": "main"}
        pr = {
            "head": {"ref": row.branch_name, "sha": row.commit_sha, "repo": repo},
            "base": {"ref": "main", "sha": row.base_commit, "repo": repo},
            "state": "open",
            "merged": False,
        }
        api.return_value = repo
        remote = Remote(item)
        api.side_effect = [
            {**pr, "state": "closed"},
            {**pr, "base": {**pr["base"], "sha": "b" * 40}},
            {**pr, "merged": True, "merge_commit_sha": "c" * 40},
        ]
        for _ in range(2):
            with self.assertRaises(changes.ReviewError):
                remote.merge(lambda: self.fail("Unexpected merge attempt"))
        recovered = remote.merge(lambda: self.fail("Already merged"))
        self.assertEqual(recovered, "c" * 40)
        self.assertTrue(all(call.args[0] == "GET" for call in api.call_args_list))
        for response in ({"merged": False}, {"merged": True, "sha": "malformed"}):
            api.side_effect = [pr, response]
            with self.assertRaises(changes.ReviewError):
                remote.merge(lambda: None)

    @patch.object(github, "installation_token", return_value="test-only")
    @patch.object(changes.Sandbox, "connect")
    def test_cloud_round_trip_with_local_git_transport(self, connect, token):
        # Redirect only the GitHub endpoint to a disposable two-commit Git repository.
        source = self.folder.parent / "source.git"
        changes.git(self.folder, "init", "-q", "--bare", "-b", "main", str(source))
        changes.git(self.folder, "add", "index.html")
        changes.git(
            self.folder,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "Pinned parent",
        )
        changes.git(self.folder, "push", "-q", str(source), "HEAD:refs/heads/main")
        parent = changes.git(source, "rev-parse", "main").strip()
        project = self.project
        project.github_repo_id = 42
        project.repository = "team/demo"
        project.allowed_file_patterns = ["index.html"]
        project.setup_report = {"sha": "d" * 40}
        project.save()
        CodingSession.objects.update(base_commit=parent, sandbox_id="fake")
        original_git = checkout.git

        def transport(folder, *args, **kwargs):
            remote = "https://github.com/team/demo.git"
            args = tuple(source.as_uri() if arg == remote else arg for arg in args)
            return original_git(folder, *args, **kwargs)

        def command(script, **options):
            data = json.loads(options["envs"]["CLOUD_AGENT_TOOL"])
            self.assertNotIn("test-only", script + str(options))
            if data["name"] == "run_check":
                self.assertEqual(data["args"]["suite"], "pytest")
                output = "PASS 2 passed"
            else:
                output = json.dumps({"index.html": "<h1>Cloud</h1>"})
            return type("Result", (), {"stdout": output})

        connect.return_value.commands.run.side_effect = command
        repo = {"id": 42, "full_name": "team/demo", "default_branch": "main"}

        def api(method, url, token, **kwargs):
            if url.endswith("/repos/team/demo"):
                return repo
            if method == "GET":
                return []
            self.assertEqual(kwargs["json"]["base"], "main")
            sha = changes.git(source, "rev-parse", self.row.branch_name).strip()
            return {
                "head": {"sha": sha, "ref": self.row.branch_name, "repo": repo},
                "base": {"ref": "main", "repo": repo},
                "state": "open",
                "number": 9,
            }

        with (
            patch.object(checkout, "git", side_effect=transport),
            patch.object(github, "_request", side_effect=api),
        ):
            item = self.run_job(suite="pytest")
            self.assertTrue(item.passed, item.error)
            item = self.run_job("publish")
            self.assertEqual(self.row.pr_url, "https://github.com/team/demo/pull/9", item.error)
        self.assertEqual(changes.git(source, "rev-parse", self.row.branch_name + "^").strip(), parent)
        self.assertEqual(changes.git(source, "rev-parse", "main").strip(), parent)
        self.assertEqual(
            changes.git(source, "show", self.row.branch_name + ":index.html"), "<h1>Cloud</h1>"
        )

    def test_old_approval_invalid_after_same_diff_checked_again(self):
        original = self.run_job()
        newer = self.run_job()
        self.assertNotEqual(original.ticket, newer.ticket)
        self.post("publish", approve="yes", ticket=original.ticket)
        self.assertFalse(review.tick())

    def test_stale_project_blocks_queued_publication(self):
        item = self.run_job()
        self.post("publish", approve="yes", ticket=item.ticket)
        Project.objects.update(setup_revision=uuid4())
        review.tick()
        self.assertFalse(self.remote.exists())
        self.assertIn("access changed", Review.objects.get().error)