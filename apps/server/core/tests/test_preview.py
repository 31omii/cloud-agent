import asyncio
import json
from datetime import timedelta
from subprocess import PIPE
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .. import checkout, display, preview, worker
from ..agent import runner
from ..inspection import SetupError
from ..models import CodingSession, Membership, Organization, Project


class PreviewTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(SESSION_WORKSPACES=root))
        self.user = get_user_model().objects.create_user(username="pilot")
        self.client.force_login(self.user)
        team = Organization.objects.create(name="Studio", slug="studio")
        self.member = Membership.objects.create(organization=team, user=self.user, role="ADMIN")
        self.project = Project.objects.create(
            name="Cart",
            organization=team,
            repository="practice/shop",
            template_status="READY",
            template_id="practice/shop:v1",
        )
        self.client.post(
            reverse("session_new"),
            {"request_id": uuid4(), "project": self.project.pk, "title": "Review"},
        )
        self.row = CodingSession.objects.get()
        self.url = reverse("session_code", args=[self.row.pk])

    def test_code_tracks_session_edits_and_redacts_values(self):
        url = reverse("session_code", args=[self.row.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        worker.tick()
        response = self.client.get(url)
        self.assertIn("no-store", response["Cache-Control"])
        original = response.json()
        self.assertEqual(original["files"], ["index.html"])
        self.assertIsNone(original["original"])
        self.client.post(reverse("chat", args=[self.row.pk]), {"message": "Fix empty cart"})
        runner.tick()
        updated = self.client.get(url).json()
        self.assertIn("Your cart is empty", updated["text"])
        self.assertEqual(updated["original"], original["text"])
        root = worker.workspace(self.row.pk)
        (root / "index.html").write_text("token=sample-secret-value")
        self.assertNotContains(self.client.get(url), "sample-secret-value")
        self.client.post(reverse("session_stop", args=[self.row.pk]))
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_static_browser_reads_pinned_blobs_and_refuses_unknown_paths(self):
        worker.tick()
        root = worker.workspace(self.row.pk)
        for name in ("README.md", ".env", "credentials.json", "large.txt"):
            (root / name).write_text("x" * 120001 if name == "large.txt" else "base")
        checkout.git(root, "add", ".")
        checkout.git(
            root,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=local@example.org",
            "commit",
            "-qm",
            "fixtures",
        )
        sha = checkout.git(root, "rev-parse", "HEAD", stdout=PIPE).stdout.decode().strip()
        CodingSession.objects.update(local_snapshot=True, base_commit=sha)
        (root / "README.md").write_text("untracked replacement")
        url = reverse("session_code", args=[self.row.pk])
        data = self.client.get(url, {"file": "README.md"}).json()
        self.assertEqual(data["files"], ["README.md", "index.html"])
        self.assertEqual(data["text"], "base")
        self.assertFalse(data["live"])
        for path in (
            ".env",
            "../index.html",
            "large.txt",
            "credentials.json",
            ".git/config",
            "index.html:other",
        ):
            self.assertEqual(self.client.get(url, {"file": path}).status_code, 409)

    def test_code_rechecks_owner_membership_revision_and_deadline(self):
        worker.tick()
        url = reverse("session_code", args=[self.row.pk])
        other = get_user_model().objects.create_user(username="other")
        Membership.objects.create(user=other, organization=self.project.organization, role="ADMIN")
        self.client.force_login(other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.user)
        CodingSession.objects.update(revision=uuid4())
        self.assertEqual(self.client.get(url).status_code, 404)
        CodingSession.objects.update(revision=self.project.setup_revision, deadline=timezone.now())
        self.assertEqual(self.client.get(url).status_code, 404)
        CodingSession.objects.update(deadline=timezone.now() + timedelta(minutes=5))
        self.member.delete()
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_code_is_json_only_and_no_preview_is_served(self):
        worker.tick()
        page = worker.workspace(self.row.pk) / "index.html"
        page.write_text("<script>alert(1)</script>")
        response = self.client.get(self.url)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(response.json()["text"], "<script>alert(1)</script>")
        self.assertEqual(
            self.client.get(reverse("session", args=[self.row.pk]) + "preview/").status_code, 404
        )
        page.unlink()
        self.assertEqual(self.client.get(self.url).status_code, 409)

    def test_private_even_for_team_members(self):
        worker.tick()
        other = get_user_model().objects.create_user(username="guest")
        Membership.objects.create(user=other, organization=self.project.organization, role="ADMIN")
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.user)
        self.member.delete()
        self.assertEqual(self.client.get(self.url).status_code, 404)

    @override_settings(EXTERNAL=True, ALLOW_E2B=True, E2B_API_KEY="test-only")
    @patch.object(preview.Sandbox, "connect")
    def test_cloud_code_reads_the_session_and_rechecks_access(self, connect):
        self.project.github_repo_id = 75
        self.project.save()
        CodingSession.objects.update(status="RUNNING", sandbox_id="sandbox", base_commit="a" * 40)
        url = reverse("session_code", args=[self.row.pk])
        run = connect.return_value.commands.run
        run.return_value.stdout = json.dumps(
            {
                "files": ["app.py"],
                "path": "app.py",
                "live": True,
                "text": "print(1)",
                "original": "print(0)",
                "truncated": False,
            }
        )
        response = self.client.get(url, {"file": "app.py"})
        self.assertEqual(response.json()["text"], "print(1)")
        self.assertEqual(connect.call_args.args[0], "sandbox")
        payload = json.loads(run.call_args.kwargs["envs"]["CLOUD_AGENT_TOOL"])
        self.assertEqual(payload["name"], "browse")
        self.assertEqual(payload["args"], {"base": "a" * 40, "selected": "app.py"})
        self.member.role = "MEMBER"
        self.member.save()
        self.assertEqual(self.client.get(url).status_code, 404)
        run.assert_called_once()

    def test_cloud_target_checks_role_revision_expiry_and_ownership(self):
        self.project.github_repo_id = 75
        self.project.save()
        CodingSession.objects.update(status="RUNNING", sandbox_id="demo")
        self.assertEqual(preview.target(self.user, self.row.pk)[0], "demo")
        self.assertEqual(self.client.get(self.url).status_code, 409)
        self.member.role = "MEMBER"
        self.member.save()
        self.assertIsNone(preview.target(self.user, self.row.pk))
        self.member.role = "ADMIN"
        self.member.save()
        CodingSession.objects.update(revision=uuid4())
        self.assertIsNone(preview.target(self.user, self.row.pk))
        CodingSession.objects.update(
            revision=self.project.setup_revision, deadline=timezone.now() - timedelta(seconds=1)
        )
        self.assertIsNone(preview.target(self.user, self.row.pk))


class RemotePreviewTests(SimpleTestCase):
    def test_server_controls_the_display(self):
        box = MagicMock()
        display.launch(box, 5173, 120, MagicMock())
        calls = box.commands.run.call_args_list
        commands = " ".join(call.args[0] for call in calls)
        for expected in [
            "Xvfb",
            "chromium",
            "x11vnc",
            "-localhost",
            "websockify",
            "http://127.0.0.1:5173/",
        ]:
            self.assertIn(expected, commands)
        self.assertTrue(all(call.kwargs["user"] == "viewer" for call in calls))
        with self.assertRaises(SetupError):
            display.launch(box, 6080, 120, MagicMock())

    @override_settings(E2B_API_KEY="server")
    @patch.object(preview.Sandbox, "connect")
    def test_only_private_provider_endpoint(self, connect):
        box = connect.return_value
        box.get_host.return_value = "6080-demo.e2b.app"
        deadline = timezone.now() + timedelta(minutes=1)
        box.traffic_access_token = ""
        with self.assertRaises(ValueError):
            preview.upstream("demo", deadline)
        box.traffic_access_token = "private"
        self.assertEqual(preview.upstream("demo", deadline), ("6080-demo.e2b.app", "private"))
        box.get_host.return_value = "6080-demo.e2b.app.other.invalid"
        with self.assertRaises(ValueError):
            preview.upstream("demo", deadline)

    async def test_binary_proxy_rechecks_access_and_disconnects(self):
        destination = ("box", timezone.now() + timedelta(minutes=2))
        sent = []
        frames = asyncio.Queue()
        frames.put_nowait({"type": "websocket.receive", "bytes": b"input"})
        forwarded = asyncio.Event()

        class Remote:
            async def send(self, data):
                self.received = data
                forwarded.set()

            async def __aiter__(self):
                await forwarded.wait()
                yield b"display"
                await asyncio.Future()

        remote = Remote()

        async def send(message):
            sent.append(message)

        async def authorized():
            return None if any(item.get("bytes") == b"display" for item in sent) else destination

        with (
            patch.object(preview, "upstream", return_value=("6080-box.e2b.app", "private")),
            patch.object(preview, "PrivateConnection") as link,
        ):
            link.return_value.__aenter__.return_value = remote
            await asyncio.wait_for(preview.stream(destination, authorized, frames.get, send), 3)
            self.assertEqual(
                link.call_args.kwargs["additional_headers"], {"e2b-traffic-access-token": "private"}
            )
        self.assertEqual(remote.received, b"input")
        self.assertEqual(
            [m["type"] for m in sent], ["websocket.accept", "websocket.send", "websocket.close"]
        )
        self.assertNotIn("private", str(sent))

    async def test_no_target_means_no_provider_request(self):
        send = AsyncMock()
        with patch.object(preview, "upstream") as upstream:
            await preview.stream(None, AsyncMock(), AsyncMock(), send)
            upstream.assert_not_called()
        send.assert_awaited_once_with({"type": "websocket.close", "code": 4403})
