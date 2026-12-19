import base64
from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .. import builds, cloud, github, inspection, vault
from ..models import Membership, Organization, PersonalKey, Project, Role


@override_settings(SETUP_OPENAI_MODEL="", E2B_API_KEY="")
class SetupTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="developer")
        self.client.force_login(self.owner)
        self.org = Organization.objects.create(name="Shop", slug="shop")
        Membership.objects.create(organization=self.org, user=self.owner, role=Role.ADMIN)
        self.item = Project.objects.create(
            organization=self.org, name="Cart", repository="practice/shop"
        )
        self.args = [self.org.pk, self.item.pk]
        self.page = reverse("setup", args=self.args)
        self.status = reverse("setup_status", args=self.args)

    def submit(self, action, **fields):
        data = {"action": action, "revision": self.item.setup_revision, **fields}
        response = self.client.post(self.page, data)
        self.item.refresh_from_db()
        return response

    def run_build(self):
        with patch.object(builds.pool, "submit") as submit:
            self.submit("build", confirm="yes")
            submit.assert_called_once()
            self.assertEqual(self.item.template_status, "BUILDING")
            self.submit("build", confirm="yes")
            submit.assert_called_once()
            with patch.object(builds, "close_old_connections"):
                builds.run(self.item.pk, self.item.setup_revision, self.owner.pk)
            self.item.refresh_from_db()

    def test_admin_only(self):
        guest = get_user_model().objects.create_user(username="guest")
        self.client.force_login(guest)
        self.assertEqual(self.client.get(self.status).status_code, 404)
        Membership.objects.create(user=guest, organization=self.org)
        self.assertEqual(self.client.get(self.status).status_code, 403)
        self.assertEqual(self.submit("inspect").status_code, 403)
        self.assertFalse(self.item.setup_report)

    def test_guidance_and_stale_form(self):
        stale = self.item.setup_revision
        self.submit("inspect")
        self.submit("apply", revision=stale)
        self.assertFalse(self.item.startup_commands)
        self.submit("ask", question="Which port?")
        self.assertIn("3000", self.item.setup_chat[-1]["reply"])
        self.submit("ask", question="SECRET=hidden")
        self.assertEqual(len(self.item.setup_chat), 1)
        self.assertContains(self.client.get(self.page), "Which port?")
        self.submit("inspect")
        self.assertEqual(self.item.setup_chat, [])

    def test_practice_failure_retry_and_invalidation(self):
        self.submit("inspect")
        self.item.startup_commands = ["untrusted command"]
        self.item.save()
        with patch.object(cloud, "verify") as remote:
            self.run_build()
            self.assertEqual(self.item.template_status, "FAILED")
            self.assertFalse(self.item.can_launch)
            self.submit("apply")
            self.run_build()
            self.assertEqual(self.item.template_status, "READY")
            self.assertIn("HTTP 200", self.item.build_log)
            self.assertTrue(self.client.get(self.status).json()["can_launch"])
            remote.assert_not_called()
        self.client.post(reverse("environment", args=self.args), {"env": "MODE=local"})
        self.item.refresh_from_db()
        self.assertEqual(self.item.template_status, "PENDING")
        self.assertFalse(self.item.template_id)

    def test_obsolete_worker_cannot_publish(self):
        self.submit("inspect")
        self.submit("apply")

        def edit(item, log):
            item.invalidate_setup()
            item.save()
            return "obsolete"

        with patch.object(builds.practice, "verify", side_effect=edit):
            self.run_build()
        self.assertEqual(self.item.template_status, "PENDING")
        self.assertFalse(self.item.template_id)

    def test_interrupted_build_expires(self):
        self.item.template_status = "BUILDING"
        self.item.setup_started = timezone.now() - timedelta(minutes=31)
        self.item.save()
        self.assertEqual(self.client.get(self.status).json()["status"], "FAILED")

    def real_project(self):
        self.org.github_installation_id = 55
        self.org.save()
        self.item.github_repo_id = 71
        self.item.repository = "dev/shop"
        self.item.setup_report = {"sha": "a" * 40}
        self.item.startup_commands = ["npm run dev"]
        self.item.save()

    @patch.object(github, "installation_token", return_value="test")
    @patch.object(github, "_request")
    def test_pinned_node_inspection(self, get, token):
        self.real_project()
        content = b'{"scripts":{"dev":"vite"},"dependencies":{"vite":"1","pg":"1"}}'
        get.side_effect = [
            {"id": 71},
            {"sha": "b" * 40},
            {"tree": [{"type": "blob", "path": "package.json"}]},
            {"content": base64.b64encode(content).decode()},
        ]
        self.submit("inspect")
        token.assert_called_once_with(self.org, 71)
        self.assertEqual(self.item.setup_report["sha"], "b" * 40)
        self.submit("apply")
        self.assertEqual(self.item.dev_server_port, 5173)
        self.assertEqual(self.item.required_services, ["postgres"])
        self.assertEqual(self.item.startup_commands, ["npm run dev"])

    def test_missing_cloud_key_fails_closed(self):
        self.real_project()
        self.submit("build")
        self.assertEqual(self.item.template_status, "PENDING")
        self.run_build()
        self.assertIn("E2B_API_KEY", self.item.build_log)
        self.assertFalse(self.item.can_launch)

    @override_settings(E2B_API_KEY="fixture")
    @patch.object(cloud.checkout, "fetch_pack", return_value=b"fixture")
    @patch.object(cloud.Template, "build")
    @patch.object(cloud.Sandbox, "create")
    def test_remote_cleanup_on_failure_and_success(self, create, build, fetch_pack):
        self.real_project()
        self.item.install_commands = ["npm ci"]
        self.item.migration_commands = ["npm run migrate"]
        self.item.encrypted_env = vault.seal("MODE=practice-secret")
        self.item.save()
        box = create.return_value
        build.return_value.template_id = "runtime"
        box.commands.run.side_effect = RuntimeError("practice-secret")
        self.run_build()
        self.assertEqual(self.item.template_status, "FAILED")
        self.assertNotIn("practice-secret", self.item.build_log)
        box.kill.assert_called_once()
        box.commands.run.side_effect = None
        self.run_build()
        self.assertTrue(self.item.can_launch)
        self.assertEqual(box.kill.call_count, 2)
        calls = box.commands.run.call_args_list
        self.assertTrue(any("chromium --no-first-run" in c.args[0] for c in calls))
        calls = [c for c in calls if c.kwargs.get("user") != "viewer"]
        self.assertIn("npm ci", calls[-4].args[0])
        self.assertIn("migrate", calls[-3].args[0])
        self.assertTrue(calls[-2].kwargs["background"])
        self.assertIn("127.0.0.1:3000", calls[-1].args[0])
        self.assertNotIn("practice-secret", str(build.call_args))
        self.assertNotIn("practice-secret", self.item.build_log)

    @override_settings(SETUP_OPENAI_MODEL="test")
    @patch.object(inspection.requests, "post")
    def test_optional_advice_omits_private_data(self, post):
        self.submit("inspect")
        self.item.instructions = "private-instruction"
        self.item.encrypted_env = vault.seal("SECRET=123")
        self.item.save()
        PersonalKey.objects.create(user=self.owner, ciphertext=vault.seal("fake-key"))
        post.return_value = Mock(
            **{
                "json.return_value": {
                    "output": [{"content": [{"type": "output_text", "text": "Use the suggested port."}]}]
                }
            }
        )
        self.submit("ask", question="Port?")
        post.assert_not_called()
        self.submit("ask", question="Port?", ai="yes")
        payload = str(post.call_args.kwargs["json"])
        for private in ("SECRET", "fake-key", "private-instruction"):
            self.assertNotIn(private, payload)
        self.assertIn("suggested port", self.item.setup_chat[-1]["reply"])

    @patch.object(github, "_request", return_value={"token": "fake"})
    @patch.object(github.jwt, "encode", return_value="signed")
    @patch.object(github.Path, "read_bytes", return_value=b"test")
    @patch.object(github, "configured", return_value=True)
    @override_settings(GH_APP_PRIVATE_KEY_PATH="fake")
    def test_repository_scoped_read_request(self, configured, read, encode, send):
        self.real_project()
        github.installation_token(self.org, self.item.github_repo_id)
        self.assertEqual(
            send.call_args.kwargs["json"], {"repository_ids": [71], "permissions": {"contents": "read"}}
        )
