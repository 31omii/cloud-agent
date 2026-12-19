import json
from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import OperationalError
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .. import checkout, cloud, github, operations, privacy, vault, worker
from ..agent import provider, runner
from ..models import (
    CodingSession,
    Membership,
    Organization,
    PersonalKey,
    Project,
    RateWindow,
    WorkerPulse,
)
from .test_concurrency import race


def project(team, name="Shop"):
    return Project.objects.create(
        organization=team,
        name=name,
        repository="practice/" + name.lower(),
        template_status="READY",
        template_id=f"practice/{name.lower()}:v1",
    )


def request_session(client, item, title="Demo"):
    return client.post(
        reverse("session_new"),
        {"project": item.pk, "request_id": uuid4(), "title": title, "parallel": "yes"},
    )


@override_settings(MODE="local", OPEN_SIGNUP=False, EXTERNAL=False)
class PersonalSignupTests(TestCase):
    def test_only_the_first_local_registration_succeeds(self):
        url = reverse("account_signup")
        password = "example-only-78-uniq"
        form = {"username": "localowner", "password1": password, "password2": password}
        self.assertEqual(self.client.post(url, form).status_code, 302)
        self.client.logout()
        self.assertFalse(operations.signup_open())
        self.client.post(url, {**form, "username": "latecomer"})
        self.assertEqual(
            list(get_user_model().objects.values_list("username", flat=True)), ["localowner"]
        )


class OperationsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="private-operator")
        self.client.force_login(self.user)
        self.team = Organization.objects.create(name="Private", slug="private")
        Membership.objects.create(user=self.user, organization=self.team, role="ADMIN")
        self.item = project(self.team)
        self.enterContext(override_settings(SESSION_WORKSPACES=self.enterContext(TemporaryDirectory())))

    @override_settings(MAX_USER_SESSIONS=1)
    def test_cross_project_user_limit_and_recovery(self):
        request_session(self.client, self.item)
        extra = project(self.team, "Docs")
        self.assertContains(request_session(self.client, extra), "active session limit")
        self.assertEqual(CodingSession.objects.count(), 1)
        row = CodingSession.objects.get()
        self.client.post(reverse("session_stop", args=[row.pk]))
        self.assertContains(request_session(self.client, extra), "active session limit")
        worker.tick()
        self.assertEqual(request_session(self.client, extra).status_code, 302)

    @override_settings(MAX_TEAM_SESSIONS=1)
    def test_team_limit_includes_other_users(self):
        request_session(self.client, self.item)
        other = get_user_model().objects.create_user(username="coworker")
        Membership.objects.create(user=other, organization=self.team)
        self.client.force_login(other)
        self.assertContains(
            request_session(self.client, project(self.team, "Docs")), "Team active session limit"
        )

    @override_settings(MAX_TURNS=1)
    def test_turn_limit_preserves_review(self):
        request_session(self.client, self.item)
        worker.tick()
        row = CodingSession.objects.get()
        url = reverse("chat", args=[row.pk])
        self.client.post(url, {"message": "Fix cart"})
        runner.tick()
        self.client.post(url, {"message": "Run checks"})
        self.assertFalse(runner.tick())
        self.assertEqual(row.messages.filter(role="USER").count(), 1)
        self.assertTrue(
            self.client.get(reverse("review", args=[row.pk])).context["page"]["data"]["live"]
        )

    @override_settings(MAX_SEARCHES=1, MAX_WRITES=1)
    def test_rate_limits_are_separate_expire_and_allow_stop(self):
        url = reverse("workspace_search")
        with patch.object(operations, "time", return_value=180):
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(self.client.get(url).status_code, 429)
            request_session(self.client, self.item)
            result = request_session(self.client, self.item)
            self.assertEqual(result.status_code, 429)
            self.assertEqual(result["Retry-After"], "60")
            self.assertEqual(
                self.client.post(
                    reverse("session_stop", args=[CodingSession.objects.get().pk])
                ).status_code,
                302,
            )
        with patch.object(operations, "time", return_value=240):
            self.assertEqual(self.client.get(url).status_code, 200)
        operations.pulse()
        self.assertFalse(RateWindow.objects.exists())

    def test_probe_has_no_secrets_and_stale_worker_fails_ready(self):
        client = Client()
        self.assertEqual(client.get("/health/live/").status_code, 200)
        self.assertEqual(client.get("/health/ready/").status_code, 503)
        operations.pulse()
        self.assertEqual(client.get("/health/ready/").json(), {"ok": True})
        WorkerPulse.objects.update(observed_at=timezone.now() - timedelta(seconds=65))
        self.assertEqual(client.get("/health/ready/").status_code, 503)
        with patch.object(operations, "healthy", side_effect=OperationalError("private failure")):
            result = client.get("/health/ready/")
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.json(), {"ok": False})

    def test_metrics_are_aggregate_and_measure_startup(self):
        request_session(self.client, self.item, "private title")
        worker.tick()
        operations.pulse()
        out = StringIO()
        call_command("ops_status", require_worker=True, stdout=out)
        stats = json.loads(out.getvalue())
        self.assertEqual(stats["sessions"], {"RUNNING": 1})
        self.assertGreaterEqual(stats["mean_startup_seconds"], 0)
        self.assertNotIn("private", out.getvalue())

    def test_credential_rejected_before_persistence_and_audit_is_minimal(self):
        canary = "canary-personal-786591"
        with self.assertLogs("cloud_agent.audit", level="INFO") as log:
            self.client.post(reverse("personal_key"), {"key": canary})
            self.client.get("/unknown/path/?q=" + canary)
            result = request_session(self.client, self.item, canary)
            self.assertNotContains(result, canary)
            self.assertFalse(CodingSession.objects.exists())
            request_session(self.client, self.item)
            worker.tick()
            row = CodingSession.objects.get()
            self.client.post(reverse("chat", args=[row.pk]), {"message": "Please use " + canary})
        self.assertFalse(row.messages.exists())
        self.assertNotIn(canary, str(log.output))
        self.assertNotIn(self.user.username, str(log.output))
        self.assertNotIn("/unknown/", str(log.output))
        self.assertNotIn(canary.encode(), bytes(PersonalKey.objects.get().ciphertext))

    def test_headers_asset_boundary_and_private_cache(self):
        result = self.client.get(reverse("privacy"))
        self.assertIn("no-store", result["Cache-Control"])
        self.assertIn("frame-ancestors 'none'", result["Content-Security-Policy"])
        self.assertEqual(result["X-Content-Type-Options"], "nosniff")
        for path in (
            "../templates/base.html",
            "../../../.env",
            "../../server/settings.py",
            "../.local-key",
        ):
            self.assertEqual(self.client.get("/static/" + path).status_code, 404)
        self.assertEqual(self.client.get("/", HTTP_HOST="other.invalid").status_code, 400)

    @override_settings(EXTERNAL=False, MODE="local", OPEN_SIGNUP=False, E2B_API_KEY="ignored")
    def test_offline_blocks_ambient_integrations_and_second_registration(self):
        with (
            patch("requests.sessions.Session.request") as send,
            patch.object(cloud.Sandbox, "create") as create,
        ):
            self.assertFalse(github.configured())
            self.assertIsNone(provider.configuration())
            with self.assertRaises(github.GitHubError):
                github._request("GET", github.API)
            with self.assertRaises(provider.AgentError):
                provider.complete({}, "ignored", {}, None)
            with self.assertRaises(cloud.SetupError):
                cloud.verify(self.item, lambda line: None)
            with patch.object(checkout.subprocess, "run") as run:
                checkout.git(".", "status")
                self.assertEqual(run.call_args.kwargs["env"]["GIT_ALLOW_PROTOCOL"], "file")
            send.assert_not_called()
            create.assert_not_called()
        self.assertContains(Client().get("/accounts/signup/"), "Registration closed")
        self.assertFalse(self.client.get("/privacy/").context["page"]["data"]["external"])

    def test_two_sessions_have_independent_files_and_logs(self):
        for title in ("First", "Second"):
            request_session(self.client, self.item, title)
            worker.tick()
        first, second = CodingSession.objects.order_by("title")
        self.client.post(
            reverse("chat", args=[first.pk]), {"message": "Change heading to One workspace"}
        )
        runner.tick()
        self.assertContains(self.client.get(reverse("session_code", args=[first.pk])), "One workspace")
        self.assertNotContains(self.client.get(reverse("session_code", args=[second.pk])), "One workspace")
        self.assertFalse(second.messages.exists())
        self.assertNotEqual(worker.workspace(first.pk), worker.workspace(second.pk))

    def test_workspace_link_is_refused_without_touching_target(self):
        request_session(self.client, self.item)
        row = CodingSession.objects.get()
        folder = worker.workspace(row.pk)
        with TemporaryDirectory() as temp:
            target = Path(temp)
            marker = target / "keep.txt"
            marker.write_text("untouched")
            try:
                folder.symlink_to(target, target_is_directory=True)
            except OSError:
                # Exercise the same path identity check where Windows disallows symlinks.
                original = Path.resolve
                with patch.object(Path, "resolve", lambda p: target if p == folder else original(p)):
                    with self.assertRaises(ValueError):
                        worker.clean(row)
            else:
                with self.assertRaises(ValueError):
                    worker.clean(row)
                folder.unlink()
            self.assertEqual(marker.read_text(), "untouched")

    def test_vault_rotation_is_atomic(self):
        old, new = Fernet.generate_key(), Fernet.generate_key()
        with override_settings(CLOUD_AGENT_VAULT_KEY=old):
            blob = vault.seal("demo-value")
        key = PersonalKey.objects.create(user=self.user, ciphertext=blob)
        self.item.encrypted_env = b"invalid"
        self.item.save()
        with override_settings(CLOUD_AGENT_VAULT_KEY=new, CLOUD_AGENT_PREVIOUS_KEY=old):
            with self.assertRaises(InvalidToken):
                call_command("rotate_vault", stdout=StringIO())
            key.refresh_from_db()
            self.assertEqual(bytes(key.ciphertext), blob)
            Project.objects.update(encrypted_env=blob)
            call_command("rotate_vault", stdout=StringIO())
        key.refresh_from_db()
        self.assertEqual(Fernet(new).decrypt(bytes(key.ciphertext)), b"demo-value")
        with self.assertRaises(InvalidToken):
            Fernet(old).decrypt(bytes(key.ciphertext))

    def test_secret_fragments_and_common_patterns(self):
        for text in (
            "Authorization: Bearer example",
            "sk-proj-abc",
            "password=example",
            "https://user:pw@example.com",
        ):
            self.assertNotEqual(privacy.redact(text), text)
        self.assertNotIn("prefix-", privacy.draft("Reply prefix-123", ["prefix-123456"]))
        self.assertNotIn("prefix-123456", privacy.draft("Reply prefix-123456 done", ["prefix-123456"]))


class QuotaRace(TransactionTestCase):
    @override_settings(MAX_USER_SESSIONS=1)
    def test_parallel_requests_cannot_exceed_the_limit(self):
        user = get_user_model().objects.create_user(username="owner")
        team = Organization.objects.create(name="Store", slug="store")
        Membership.objects.create(user=user, organization=team)
        projects = iter([project(team), project(team, "Docs")])
        self.client.force_login(user)

        def submit():
            browser = Client()
            browser.cookies.update(self.client.cookies)
            return request_session(browser, next(projects)).status_code

        self.assertCountEqual(race(submit), [200, 302])
        self.assertEqual(CodingSession.objects.count(), 1)
