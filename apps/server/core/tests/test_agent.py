import json
from datetime import timedelta
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .. import vault, worker
from ..agent import chat, provider, runner, tools
from ..models import CodingSession, Membership, Organization, PersonalKey, Project


@override_settings(
    AGENT_MODEL="demo",
    AGENT_PROVIDER="openai",
    AGENT_INPUT_PER_MILLION="1",
    AGENT_OUTPUT_PER_MILLION="2",
)
class AgentTests(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(SESSION_WORKSPACES=tmp))
        self.user = get_user_model().objects.create_user(username="pilot")
        self.client.force_login(self.user)
        team = Organization.objects.create(name="Shop", slug="shop")
        self.member = Membership.objects.create(user=self.user, organization=team, role="ADMIN")
        self.item = Project.objects.create(
            organization=team,
            name="Web",
            repository="practice/shop",
            template_status="READY",
            template_id="practice/shop:v1",
        )
        self.client.post(
            reverse("session_new"), {"project": self.item.pk, "request_id": uuid4(), "title": "Cart"}
        )
        worker.tick()
        self.row = CodingSession.objects.get()
        self.url = reverse("chat", args=[self.row.pk])
        self.folder = worker.workspace(self.row.pk)
        self.page = self.folder / "index.html"
        PersonalKey.objects.create(user=self.user, ciphertext=vault.seal("private-test-credential"))

    def ask(self, text="Fix empty cart", **fields):
        return self.client.post(self.url, {"message": text, **fields})

    def state(self):
        return chat.snapshot(self.user, self.row.pk)

    @patch.object(provider.requests, "post")
    def test_practice_red_green_and_followup(self, post):
        self.ask()
        self.assertTrue(self.state()["busy"])
        self.ask()
        self.assertEqual(self.row.messages.count(), 1)
        runner.tick()
        self.assertIn("Your cart is empty", self.page.read_text())
        logs = [e["content"] for e in self.state()["entries"]]
        self.assertIn("Heading check · failed", logs)
        self.assertIn("Heading check · passed", logs)
        self.assertFalse(self.state()["busy"])
        self.ask("Change heading to Hello <guest>")
        runner.tick()
        self.assertIn("Hello &lt;guest&gt;", self.page.read_text())
        self.assertEqual(self.row.messages.filter(role="ASSISTANT").count(), 2)
        self.client.post(reverse("session_stop", args=[self.row.pk]))
        worker.tick()
        self.assertFalse(self.folder.exists())
        self.assertContains(
            self.client.get(reverse("session", args=[self.row.pk])), "Your cart is empty"
        )
        self.ask()
        self.assertFalse(runner.tick())
        post.assert_not_called()

    @patch.object(provider, "complete")
    def test_check_and_uncheck_is_not_a_heading_command(self, complete):
        before = self.page.read_bytes()
        self.ask("Add a task that I can check and uncheck")
        runner.tick()
        entries = self.state()["entries"]
        self.assertEqual(entries[0]["engine"], "local")
        self.assertEqual([e["role"] for e in entries], ["USER", "ASSISTANT"])
        self.assertIn("No edit made", entries[-1]["content"])
        self.assertEqual(before, self.page.read_bytes())
        complete.assert_not_called()

    def test_same_time_events_preserve_insertion_order(self):
        fixed = timezone.now()
        with patch("django.utils.timezone.now", return_value=fixed):
            for n in range(6):
                self.row.messages.create(role="SYSTEM", content=str(n))
        state = self.state()
        self.assertEqual([m["content"] for m in state["entries"]], list("012345"))
        self.assertEqual(state["version"], "5")

    def test_access_and_secret_filter(self):
        self.ask("api_key=private")
        self.assertFalse(self.row.messages.exists())
        other = get_user_model().objects.create_user(username="guest")
        self.client.force_login(other)
        self.assertEqual(self.ask().status_code, 404)
        self.assertIsNone(chat.snapshot(other, self.row.pk))
        self.assertEqual(Client(enforce_csrf_checks=True).post(self.url, {}).status_code, 403)
        self.member.delete()
        self.assertIsNone(self.state())

    def test_cancel_and_stale_recovery(self):
        original = self.page.read_bytes()
        self.ask()
        self.client.post(self.url, {"action": "cancel"})
        runner.tick()
        self.assertEqual(self.page.read_bytes(), original)
        self.assertFalse(self.state()["busy"])
        self.ask()
        CodingSession.objects.update(agent_run_started_at=timezone.now() - timedelta(minutes=5))
        runner.tick()
        self.assertIn("stopped responding", self.state()["entries"][-1]["content"])
        self.assertFalse(self.state()["busy"])
        self.assertEqual(self.page.read_bytes(), original)

    def test_static_cloud_review_uses_a_heading_check(self):
        self.item.github_repo_id = 501
        self.item.setup_report = {"kind": "Static site"}
        self.item.save()
        self.row.refresh_from_db()
        self.assertTrue(self.row.uses_cloud)
        self.assertFalse(self.row.project_tests)
        response = self.client.get(reverse("review", args=[self.row.pk]))
        self.assertFalse(response.context["page"]["data"]["project_tests"])
        with patch.object(tools.subprocess, "run") as run:
            for markup, expected in [("<h1>Title<span>.</span></h1>", "PASS"), ("<h1></h1>", "FAIL")]:
                self.page.write_text(markup)
                result = tools.execute(self.folder, "run_check", {"suite": "heading"}, [], sandbox=True)
                self.assertTrue(result.startswith(expected))
            run.assert_not_called()

    def test_path_and_scope_rules(self):
        for name in [
            "../other",
            ".env",
            "a/.git/HEAD",
            "C:\\outside",
            "secrets/key",
            "/etc/hosts",
            "x.pem",
            "var/users.sqlite",
            "id_ed25519",
            "data.db",
            "private.pfx",
            "source.bak",
        ]:
            with self.assertRaises(ValueError):
                tools.safe(self.folder, name)
        with self.assertRaises(ValueError):
            tools.execute(
                self.folder,
                "edit_file",
                {"path": "index.html", "before": "Cloud Agent", "after": "A"},
                ["*.py"],
            )
        with patch.object(tools.subprocess, "run") as run:
            tools.execute(self.folder, "run_check", {"suite": "npm"}, [])
            run.assert_not_called()

    def test_sandbox_creation_needs_scope_and_recorded_path(self):
        path = "guides/workflow.md"
        base = self.row.base_commit
        args = {"path": path, "content": "First version"}
        with self.assertRaises(ValueError):
            tools.execute(self.folder, "create_file", args, ["src/*.py"], sandbox=True, base=base)
        patterns = ["guides/*.md"]
        tools.execute(self.folder, "create_file", args, patterns, sandbox=True, base=base)
        tools.execute(
            self.folder,
            "edit_file",
            {"path": path, "before": "First", "after": "Next"},
            patterns,
            sandbox=True,
        )
        with self.assertRaises(ValueError):
            tools.snapshot(self.folder, base, patterns)
        self.assertEqual(
            tools.snapshot(self.folder, base, patterns, added=[path]), {path: "Next version"}
        )
        view = tools.browse(self.folder, base, selected=path, added=[path])
        self.assertTrue(view["added"])
        self.assertEqual(view["text"], "Next version")
        (self.folder / "unexpected.md").write_text("unrelated")
        with self.assertRaises(ValueError):
            tools.snapshot(self.folder, base, patterns, added=[path])

    @patch.object(provider, "complete")
    def test_budget_prevents_call(self, complete):
        self.item.budget_usd = Decimal("0.01")
        self.item.save()
        with override_settings(AGENT_INPUT_PER_MILLION="100"):
            self.ask(engine="openai")
            runner.tick()
        complete.assert_not_called()
        self.assertIn("budget", self.state()["entries"][-1]["content"])

    @patch.object(provider, "complete")
    def test_mismatched_key_and_revised_config(self, complete):
        with override_settings(AGENT_PROVIDER="vercel"):
            self.assertIsNone(chat.connected_model(self.user))
            self.ask(engine="openai")
        self.assertFalse(self.row.messages.exists())
        self.ask(engine="openai")
        with override_settings(AGENT_MODEL="other"):
            runner.tick()
        complete.assert_not_called()
        self.assertFalse(self.state()["busy"])

    @patch.object(runner.Turn, "batch")
    @patch.object(provider, "complete")
    def test_model_rejects_whole_batch_before_any_tool_runs(self, complete, batch):
        for name, raw in [
            ("search", r'{"query":"private\u002dtest-credential"}'),
            ("search", '{"query":{"nested":1}}'),
            ("read_file", '{"path":"index.html","extra":true}'),
            ("run_check", '{"suite":"npm"}'),
            ("unknown", "{}"),
            ("list_files", "{"),
        ]:
            with self.subTest(name=name, raw=raw):
                calls = [
                    {
                        "id": "a",
                        "type": "function",
                        "function": {"name": "list_files", "arguments": "{}"},
                    },
                    {"id": "b", "type": "function", "function": {"name": name, "arguments": raw}},
                ]
                complete.return_value = (
                    {"role": "assistant", "content": "", "tool_calls": calls},
                    10,
                    2,
                )
                self.ask(engine="openai")
                runner.tick()
                batch.assert_not_called()
                self.assertNotIn("private-test-credential", str(self.state()))
                self.assertFalse(self.state()["busy"])
        self.assertEqual(complete.call_count, 6)

    @patch.object(provider, "complete")
    def test_model_loop_and_usage(self, complete):
        calls = [
            {
                "id": str(i),
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            for i, (name, args) in enumerate(
                [("list_files", {}), ("read_file", {"path": "index.html"})]
            )
        ]
        complete.side_effect = [
            ({"role": "assistant", "content": "", "tool_calls": calls}, 110, 30),
            ({"role": "assistant", "content": "OK private-test-credential"}, 200, 10),
        ]
        self.ask(engine="openai")
        runner.tick()
        state = self.state()
        self.assertEqual(state["tokens"], 350)
        self.assertEqual(Decimal(state["cost"]), Decimal("0.000390"))
        self.assertIn("OK [redacted]", state["entries"][-1]["content"])
        self.assertNotIn("private-test-credential", str(state))
        self.assertNotIn("<h1>", str(state))
        self.assertEqual(complete.call_count, 2)

    @patch.object(provider, "complete")
    def test_cost_accumulates_across_turns_and_page_refreshes(self, complete):
        complete.return_value = ({"role": "assistant", "content": "Done"}, 1000, 250)
        url = reverse("session", args=[self.row.pk])
        for turn in range(1, 4):
            self.ask(f"Summarize the page {turn}", engine="openai")
            runner.tick()
            result = self.client.get(url, headers={"X-Cloud-Page": "1"})
            self.assertNotContains(result, "private-test-credential")
            self.assertNotContains(result, "rates")
            state = result.json()["data"]["chat"]
            self.assertEqual(state, self.state())
            self.assertEqual(state["tokens"], 1250 * turn)
            self.assertEqual(Decimal(state["cost"]), Decimal("0.001500") * turn)
        self.assertEqual(complete.call_count, 3)

    @patch.object(provider.requests, "post")
    def test_three_provider_streams(self, post):
        reply = MagicMock(status_code=200)
        post.return_value.__enter__.return_value = reply
        reply.iter_lines.return_value = [
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"x","function":{"name":"list_files","arguments":"{"}}]}}]}',
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"}"}}]},"finish_reason":"tool_calls"}]}',
            b'data: {"choices":[],"usage":{"prompt_tokens":2,"completion_tokens":4}}',
            b"data: [DONE]",
        ]
        for name, endpoint in provider.ENDPOINTS.items():
            with override_settings(AGENT_PROVIDER=name):
                config = provider.configuration()
                result, inc, out = provider.complete(
                    config, "fake", provider.payload(config, []), lambda _: None
                )
                self.assertEqual(result["tool_calls"][0]["function"]["arguments"], "{}")
                self.assertEqual((inc, out), (2, 4))
                self.assertEqual(post.call_args.args[0], endpoint)
                self.assertFalse(post.call_args.kwargs["allow_redirects"])

    @patch.object(provider, "complete", side_effect=ValueError("private details"))
    def test_failed_request_keeps_reservation(self, complete):
        self.ask(engine="openai")
        runner.tick()
        self.assertGreater(Decimal(self.state()["cost"]), 0)
        self.assertNotIn("private details", str(self.state()))
        self.assertFalse(self.state()["busy"])

    @override_settings(E2B_API_KEY="test")
    @patch.object(runner.Sandbox, "connect")
    @patch.object(provider, "complete")
    def test_cloud_tool_runs_in_sandbox_without_provider_key(self, complete, connect):
        self.item.github_repo_id = 44
        self.item.allowed_file_patterns = ["*.py"]
        self.item.save()
        CodingSession.objects.update(sandbox_id="remote")
        self.ask()
        self.assertFalse(self.row.messages.exists())
        self.ask(engine="openai")
        call = {
            "id": "x",
            "type": "function",
            "function": {"name": "run_check", "arguments": '{"suite":"pytest"}'},
        }
        complete.side_effect = [
            ({"role": "assistant", "content": "", "tool_calls": [call]}, 10, 2),
            ({"role": "assistant", "content": "Checks passed."}, 12, 3),
        ]
        sandbox = connect.return_value
        sandbox.commands.run.return_value.stdout = "PASS private-test-credential"
        runner.tick()
        approval = self.state()["approval"]
        self.assertEqual(approval["command"], "python -m pytest -q")
        sandbox.commands.run.assert_not_called()
        self.assertFalse(runner.tick())
        self.client.post(self.url, {"action": "approve_command", "ticket": approval["ticket"]})
        self.assertTrue(runner.tick())
        self.assertEqual(sandbox.commands.run.call_count, 1)
        self.assertEqual(connect.call_args.args[0], "remote")
        self.assertEqual(sandbox.commands.run.call_args.kwargs["cwd"], "/workspace")
        self.assertNotIn("private-test-credential", str(sandbox.commands.run.call_args))
        self.assertIn("PASS [redacted]", str(complete.call_args.args[2]))
        self.assertEqual(self.state()["entries"][-1]["content"], "Checks passed.")

    def propose(self, command="npm install", *, extra=None):
        self.enterContext(override_settings(E2B_API_KEY="sandbox-only"))
        connect = self.enterContext(patch.object(runner.Sandbox, "connect"))
        complete = self.enterContext(patch.object(provider, "complete"))
        self.item.github_repo_id = 44
        self.item.allowed_file_patterns = ["*.py"]
        self.item.save()
        CodingSession.objects.update(sandbox_id="remote")
        self.ask("Install dependencies", engine="openai")
        call = {
            "id": "c",
            "type": "function",
            "function": {"name": "run_command", "arguments": json.dumps({"command": command})},
        }
        complete.side_effect = [
            ({"role": "assistant", "content": "", "tool_calls": [call] + (extra or [])}, 12, 3),
            ({"role": "assistant", "content": "Done"}, 8, 2),
        ]
        runner.tick()
        run = connect.return_value.commands.run
        run.assert_not_called()
        return run, complete

    def test_command_needs_exact_owner_ticket_and_runs_unchanged_once(self):
        run, complete = self.propose()
        approval = self.state()["approval"]
        self.assertEqual(approval["command"], "npm install")
        self.assertNotIn("remote", str(approval))
        self.assertTrue(self.state()["busy"])
        self.assertFalse(runner.tick())
        data = {
            "action": "approve_command",
            "ticket": approval["ticket"],
            "command": "npm run something-else",
        }
        self.client.post(self.url, {**data, "ticket": str(uuid4())})
        self.assertFalse(runner.tick())
        guest = get_user_model().objects.create_user(username="guest")
        Membership.objects.create(user=guest, organization=self.item.organization, role="ADMIN")
        self.client.force_login(guest)
        self.assertEqual(self.client.post(self.url, data).status_code, 404)
        self.client.force_login(self.user)
        self.assertEqual(self.state()["approval"], approval)
        self.client.post(self.url, data)
        self.client.post(self.url, data)
        self.assertIsNone(self.state()["approval"])
        run.return_value.stdout = "PASS private-test-credential"
        runner.tick()
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs["user"], "worker")
        payload = json.loads(run.call_args.kwargs["envs"]["CLOUD_AGENT_TOOL"])
        self.assertEqual(payload["args"], {"command": "npm install"})
        self.assertNotIn("private-test-credential", str(run.call_args))
        self.assertIn("PASS [redacted]", str(complete.call_args))
        self.assertFalse(self.state()["busy"])
        self.client.post(self.url, data)
        self.assertFalse(runner.tick())
        run.assert_called_once()

    def test_deny_releases_turn_without_launching_or_resending(self):
        run, complete = self.propose()
        decision = {"ticket": self.state()["approval"]["ticket"], "action": "deny_command"}
        self.client.post(self.url, decision)
        self.client.post(self.url, {**decision, "action": "approve_command"})
        self.assertFalse(runner.tick())
        self.assertFalse(self.state()["busy"])
        self.assertIn("denied", self.state()["entries"][-1]["content"])
        run.assert_not_called()
        complete.assert_called_once()

    def test_expired_approval_does_not_run(self):
        run, _ = self.propose()
        ticket = self.state()["approval"]["ticket"]
        old = timezone.now() - timedelta(minutes=5)
        self.row.messages.filter(pk=ticket).update(created_at=old)
        CodingSession.objects.update(agent_run_started_at=old)
        self.client.post(self.url, {"ticket": ticket, "action": "approve_command"})
        runner.tick()
        self.assertFalse(self.state()["busy"])
        self.assertIn("expired", self.state()["entries"][-1]["content"])
        run.assert_not_called()

    def test_changed_sandbox_invalidates_queued_decision(self):
        run, _ = self.propose()
        self.client.post(
            self.url, {"ticket": self.state()["approval"]["ticket"], "action": "approve_command"}
        )
        CodingSession.objects.update(sandbox_id="replacement")
        runner.tick()
        run.assert_not_called()
        self.assertFalse(self.state()["busy"])

    def test_approval_cannot_be_batched_with_an_edit(self):
        edit = {
            "id": "other",
            "type": "function",
            "function": {
                "name": "edit_file",
                "arguments": json.dumps({"path": "app.py", "before": "a", "after": "b"}),
            },
        }
        run, _ = self.propose(extra=[edit])
        self.assertIsNone(self.state()["approval"])
        self.assertFalse(self.state()["busy"])
        run.assert_not_called()

    def test_no_command_tool_on_host_or_shell_expansion(self):
        self.assertNotIn(
            "run_command",
            [tool["function"]["name"] for tool in provider.tool_schema(["heading"], False)],
        )
        with patch.object(tools.subprocess, "run") as run:
            with self.assertRaises(ValueError):
                tools.execute(self.folder, "run_command", {"command": "npm install"}, [])
            run.assert_not_called()
        for text in (
            "sudo npm install",
            "bash -c run",
            "git push",
            "npm install; echo hi",
            "npm test\nwhoami",
            "npm run",
            "npm install $KEY",
            "npm run build | cat",
            "python -c x",
            "npm install ../outside",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                tools.command_args(text)
        for text in (
            "npm ci",
            "npm install lodash",
            "npm run build",
            "python -m pip install -r requirements.txt",
            "python manage.py test",
        ):
            self.assertEqual(tools.command_args(text), text.split())

    @patch.object(tools.subprocess, "run")
    def test_sandbox_command_uses_bounded_direct_process(self, run):
        def process(argv, **kwargs):
            kwargs["stdout"].write(b"x" * 4000)
            return MagicMock(returncode=0)

        run.side_effect = process
        result = tools.execute(self.folder, "run_command", {"command": "npm ci"}, [], sandbox=True)
        self.assertEqual(result, "PASS " + "x" * 3000)
        self.assertEqual(run.call_args.args, (["npm", "ci"],))
        options = run.call_args.kwargs
        self.assertFalse(options.get("shell"))
        self.assertEqual(options["timeout"], 90)
        self.assertEqual(set(options["env"]), {"CI", "HOME", "PATH"})

    def test_approval_rechecks_admin_access(self):
        run, _ = self.propose()
        ticket = self.state()["approval"]["ticket"]
        self.member.role = "MEMBER"
        self.member.save()
        self.client.post(self.url, {"ticket": ticket, "action": "approve_command"})
        self.assertFalse(runner.tick())
        run.assert_not_called()

    # The ASGI bridge shares the TestCase transaction in this test.
    @patch("django.db.close_old_connections")
    def test_socket_origin_and_cookie(self, close_connections):
        from asgiref.sync import async_to_sync
        from asgiref.testing import ApplicationCommunicator

        from apps.server.asgi import application

        async def connect(origin, cookie, scheme="ws"):
            scope = {
                "type": "websocket",
                "scheme": scheme,
                "path": f"/ws/sessions/{self.row.pk}/",
                "headers": [(b"host", b"localhost"), (b"origin", origin), (b"cookie", cookie)],
            }
            client = ApplicationCommunicator(application, scope)
            await client.send_input({"type": "websocket.connect"})
            result = await client.receive_output()
            if result["type"] == "websocket.accept":
                data = await client.receive_output()
                self.assertEqual(json.loads(data["text"])["status"], "RUNNING")
                await client.send_input({"type": "websocket.disconnect"})
            await client.wait()
            return result["type"]

        cookie = self.client.cookies.output(header="", sep=";").strip().encode()
        check = async_to_sync(connect)
        self.assertEqual(check(b"https://other.invalid", cookie), "websocket.close")
        self.assertEqual(check(b"http://localhost", b""), "websocket.close")
        self.assertEqual(check(b"http://localhost", cookie), "websocket.accept")
        with override_settings(PRODUCTION=True):
            self.assertEqual(check(b"http://localhost", cookie), "websocket.close")
            self.assertEqual(check(b"https://localhost", cookie, "wss"), "websocket.accept")
        self.member.delete()
        self.assertEqual(check(b"http://localhost", cookie), "websocket.close")
