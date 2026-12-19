from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import Mock, PropertyMock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .. import worker
from ..models import CodingSession, Membership, Organization, Project


class Sessions(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(override_settings(SESSION_WORKSPACES=tmp.name))
        self.user = get_user_model().objects.create_user(username="demo")
        self.org = Organization.objects.create(name="Cart", slug="cart")
        self.member = Membership.objects.create(user=self.user, organization=self.org, role="ADMIN")
        self.item = Project.objects.create(
            name="Web",
            repository="practice/shop",
            organization=self.org,
            template_id="practice/shop:v1",
            template_status="READY",
        )
        self.client.force_login(self.user)

    def enqueue(self, **extra):
        return self.client.post(
            reverse("session_new"),
            {"request_id": uuid4(), "project": self.item.pk, "title": "Test task", **extra},
        )

    def test_automatic_title_is_stable_on_retry(self):
        key = uuid4()
        for _ in range(2):
            response = self.enqueue(title="   ", request_id=key)
            self.assertEqual(response.status_code, 302)
        row = CodingSession.objects.get()
        self.assertEqual(row.title, f"Web · {row.pk.hex[:6]}")
        self.assertFalse(row.uses_cloud)

    def test_two_workspaces_and_stop(self):
        self.enqueue()
        self.assertTrue(worker.tick())
        first = CodingSession.objects.get()
        self.assertEqual(first.status, "RUNNING")
        self.assertIn(first.branch_name, (worker.workspace(first.pk) / ".git" / "HEAD").read_text())
        self.enqueue()
        self.assertEqual(CodingSession.objects.count(), 1)
        self.enqueue(parallel="on")
        worker.tick()
        second = CodingSession.objects.exclude(pk=first.pk).get()
        self.assertEqual(second.status, "RUNNING")
        self.assertNotEqual(first.branch_name, second.branch_name)
        self.client.post(reverse("session_stop", args=[first.pk]))
        worker.tick()
        first.refresh_from_db()
        self.assertFalse(worker.workspace(first.pk).exists())
        self.assertTrue(worker.workspace(second.pk).exists())
        self.assertEqual(first.status, "COMPLETED")
        self.member.delete()
        worker.tick()
        self.assertFalse(worker.workspace(second.pk).exists())

    @patch.object(worker.checkout, "practice")
    def test_removed_member_cannot_start_queued_session(self, local):
        self.enqueue()
        self.member.delete()
        self.assertTrue(worker.tick())
        local.assert_not_called()
        self.assertEqual(CodingSession.objects.get().status, "COMPLETED")

    def test_stale_setup_and_unready(self):
        self.enqueue()
        self.item.invalidate_setup()
        self.item.save()
        worker.tick()
        self.assertEqual(CodingSession.objects.get().status, "ERRORED")
        self.assertEqual(self.enqueue().status_code, 403)

    def test_expiry_and_isolation(self):
        self.enqueue()
        row = CodingSession.objects.get()
        self.client.force_login(get_user_model().objects.create_user(username="other"))
        self.assertEqual(self.client.get(reverse("session", args=[row.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("session_stop", args=[row.pk])).status_code, 404)
        self.assertEqual(self.enqueue().status_code, 403)
        row.deadline = timezone.now() - timedelta(seconds=1)
        row.save()
        worker.tick()
        row.refresh_from_db()
        self.assertEqual(row.status, "TIMED_OUT")

    def test_reap_expired_claim(self):
        self.enqueue()
        row = CodingSession.objects.get()
        row.lease = uuid4()
        row.lease_until = timezone.now() + timedelta(seconds=15)
        row.save()
        self.assertFalse(worker.tick())
        worker.workspace(row.pk).mkdir()
        row.lease_until = timezone.now() - timedelta(seconds=1)
        row.save()
        worker.tick()
        row.refresh_from_db()
        self.assertFalse(worker.workspace(row.pk).exists())
        self.assertEqual(row.status, "ERRORED")

    @override_settings(E2B_API_KEY="test")
    @patch.object(worker.cloud, "boot")
    @patch.object(worker.checkout, "session_source", return_value=("b" * 40, b"archive"))
    @patch.object(worker, "Sandbox")
    def test_remote_approval_and_cleanup(self, sandbox, fetch_pack, boot):
        self.item.setup_report = {"sha": "c" * 40}
        self.item.github_repo_id = 27
        self.item.repository = "dev/shop"
        self.item.template_id = "runtime"
        self.item.save()
        sandbox.create.return_value.sandbox_id = "abc"
        self.enqueue()
        self.assertFalse(CodingSession.objects.exists())
        self.enqueue(cloud="on")
        worker.tick()
        row = CodingSession.objects.get()
        self.assertEqual(row.status, "RUNNING")
        self.assertEqual(boot.call_args.kwargs["branch"], row.branch_name)
        self.client.post(reverse("session_stop", args=[row.pk]))
        worker.tick()
        sandbox.kill.assert_called_once_with("abc", api_key="test")

    def test_replayed_request_returns_same_session(self):
        key = uuid4()
        first = self.enqueue(request_id=key)
        second = self.enqueue(request_id=key, parallel="on")
        self.assertEqual(first.url, second.url)
        self.assertEqual(CodingSession.objects.count(), 1)
        self.assertEqual(self.enqueue(request_id="invalid").status_code, 403)

    def test_stop_during_launch_cannot_publish_running(self):
        self.enqueue()
        row = CodingSession.objects.get()
        stop = reverse("session_stop", args=[row.pk])

        def cancel(folder, session):
            self.client.post(stop)
            return "b" * 40

        with patch.object(worker.checkout, "practice", side_effect=cancel):
            worker.tick()
        self.client.post(stop)
        row.refresh_from_db()
        self.assertEqual(row.status, "COMPLETED")
        self.assertIsNotNone(row.ended_at)

    def test_cleanup_retry_keeps_state_until_success(self):
        self.enqueue()
        row = CodingSession.objects.get()
        self.client.post(reverse("session_stop", args=[row.pk]))
        with patch.object(worker, "clean", side_effect=RuntimeError("private")):
            worker.tick(cleanup_only=True)
        row.refresh_from_db()
        self.assertEqual(row.status, "STOPPING")
        self.assertNotIn("private", row.detail)
        self.assertFalse(worker.tick())
        row.lease_until = timezone.now() - timedelta(seconds=1)
        row.save()
        self.assertTrue(worker.tick(cleanup_only=True))
        row.refresh_from_db()
        self.assertEqual(row.status, "COMPLETED")

    @override_settings(E2B_API_KEY="test")
    @patch.object(worker, "Sandbox")
    def test_reconcile_interrupted_creation_by_session_tag(self, sandbox):
        self.enqueue()
        row = CodingSession.objects.get()
        row.lease = uuid4()
        row.lease_until = timezone.now() - timedelta(seconds=1)
        row.allocating = True
        row.save()
        pages = sandbox.list.return_value
        type(pages).has_next = PropertyMock(side_effect=[True, False])
        pages.next_items.return_value = [
            Mock(metadata={"session": str(row.pk)}, sandbox_id="orphan"),
            Mock(metadata={"session": "someone-else"}, sandbox_id="other"),
        ]
        worker.tick()
        row.refresh_from_db()
        self.assertEqual(row.status, "ERRORED")
        self.assertFalse(row.allocating)
        self.assertEqual(sandbox.list.call_args.kwargs["query"].metadata, {"session": str(row.pk)})
        sandbox.kill.assert_called_once_with("orphan", api_key="test")

    @override_settings(E2B_API_KEY="test")
    @patch.object(worker, "Sandbox")
    def test_admin_demotion_stops_cloud_session(self, sandbox):
        self.item.github_repo_id = 73
        self.item.template_id = "runtime"
        self.item.setup_report = {"sha": "a" * 40}
        self.item.save()
        self.enqueue(cloud="on")
        CodingSession.objects.update(status="RUNNING", sandbox_id="running")
        self.member.role = "MEMBER"
        self.member.save()
        worker.tick(cleanup_only=True)
        sandbox.kill.assert_called_once_with("running", api_key="test")
        self.assertEqual(self.enqueue(cloud="on").status_code, 403)

    @override_settings(E2B_API_KEY="test")
    @patch.object(worker, "Sandbox")
    @patch.object(worker.checkout, "session_source", return_value=("b" * 40, b"fixture"))
    def test_real_boot_sequence_on_simulated_sandbox(self, fetch, sandbox):
        self.item.github_repo_id = 73
        self.item.template_id = "runtime"
        self.item.setup_report = {"sha": "a" * 40}
        self.item.startup_commands = ["npm start"]
        self.item.save()
        self.enqueue(cloud="on")
        box = sandbox.create.return_value
        box.sandbox_id = "cloud"
        worker.tick()
        row = CodingSession.objects.get()
        self.assertEqual(row.status, "RUNNING")
        self.assertEqual(row.base_commit, "b" * 40)
        self.assertIn(row.base_commit, box.commands.run.call_args_list[0].args[0])
        self.item.refresh_from_db()
        self.assertEqual(self.item.setup_report["sha"], "a" * 40)
        self.assertIn("git switch -c " + row.branch_name, box.commands.run.call_args_list[0].args[0])
        self.assertTrue(any("127.0.0.1:3000" in c.args[0] for c in box.commands.run.call_args_list))
        self.assertFalse(sandbox.create.call_args.kwargs["network"]["allow_public_traffic"])
        self.assertEqual(sandbox.create.call_args.kwargs["idempotency_key"], str(row.pk))

    @override_settings(E2B_API_KEY="test")
    @patch.object(worker, "Sandbox")
    @patch.object(worker.checkout, "session_source", return_value=("b" * 40, b"fixture"))
    def test_failed_boot_destroys_sandbox_and_hides_secrets(self, fetch, sandbox):
        self.item.github_repo_id = 73
        self.item.template_id = "runtime"
        self.item.setup_report = {"sha": "a" * 40}
        self.item.save()
        self.enqueue(cloud="on")
        box = sandbox.create.return_value
        box.sandbox_id = "failed"
        box.commands.run.side_effect = RuntimeError("private data")
        worker.tick()
        row = CodingSession.objects.get()
        self.assertEqual(row.status, "ERRORED")
        self.assertNotIn("private data", row.detail)
        self.assertEqual(row.sandbox_id, "")
        sandbox.kill.assert_called_once_with("failed", api_key="test")
