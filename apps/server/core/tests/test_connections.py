import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .. import (
    changes,
    checkout,
    cloud,
    connections,
    github,
    inspection,
    review,
    sessions,
    vault,
    worker,
)
from ..agent import provider, runner
from ..models import CodingSession, PersonalConnection, PersonalKey, Project, Review


@override_settings(MODE="personal", PERSONAL=True, EXTERNAL=True, ALLOW_E2B=False, OPEN_SIGNUP=False)
class PersonalTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="owner")
        self.client.force_login(self.user)
        self.url = reverse("connections")
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(SESSION_WORKSPACES=self.temp / "work"))

    def test_ready_html_still_offers_code_mode_with_billing_locked(self):
        project = self.link()
        project.setup_report = {"sha": "b" * 40, "files": ["index.html"]}
        project.template_id = "cloud-template"
        project.template_status = "READY"
        project.save()
        url = reverse("session_new")
        choice = self.client.get(url).context["page"]["data"]["choices"][0]
        self.assertTrue(choice["offers"])
        self.assertFalse(choice["cloud"])
        data = {"project": project.pk, "request_id": uuid4()}
        for extra in ({}, {"runtime": "cloud"}):
            self.assertEqual(self.client.post(url, {**data, **extra, "cloud": "on"}).status_code, 403)
        self.assertFalse(CodingSession.objects.exists())
        self.client.post(url, {**data, "runtime": "snapshot"})
        self.assertTrue(CodingSession.objects.get().local_snapshot)
        project.refresh_from_db()
        self.assertEqual(project.template_id, "cloud-template")

    def link(self, key=""):
        with patch.object(
            github,
            "_request",
            side_effect=[
                {"id": 99, "full_name": "demo/site", "default_branch": "main"},
                {"object": {"sha": "a" * 40}},
            ],
        ):
            self.client.post(
                self.url,
                {"service": "github", "repository": "https://github.com/demo/site", "key": key},
            )
        self.client.post(self.url, {"action": "project"})
        return Project.objects.get()

    def test_single_account_only_and_csrf(self):
        self.assertEqual(Client().get(self.url).status_code, 302)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        self.assertEqual(csrf.post(self.url, {"service": "github"}).status_code, 403)
        self.assertEqual(self.client.get(self.url, REMOTE_ADDR="192.0.2.1").status_code, 403)
        self.assertFalse(self.client.get(self.url).context["page"]["data"]["metered"])
        get_user_model().objects.create_user(username="another")
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertIsNone(PersonalConnection.current())

    def test_foreign_target_and_wrong_provider_are_rejected(self):
        with patch("requests.sessions.Session.request") as send:
            for data in (
                {"service": "github", "repository": "https://example.org/owner/site"},
                {"service": "github", "repository": "demo/site", "key": "sk-or-fake"},
                {"service": "openrouter", "key": "github_pat_example"},
                {"service": "e2b", "key": "sk-or-fake"},
            ):
                self.client.post(self.url, data)
            send.assert_not_called()
        self.assertFalse(PersonalConnection.objects.exists())

    @patch.object(connections.requests, "get")
    def test_failed_verification_preserves_key_and_omits_errors(self, get):
        get.return_value.status_code = 200
        get.return_value.json.return_value = {"data": {}}
        secret = "sk-or-one-secret"
        self.client.post(self.url, {"service": "openrouter", "key": secret})
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        get.side_effect = ValueError(secret)
        result = self.client.post(
            self.url, {"service": "openrouter", "key": "sk-or-other"}, follow=True
        )
        self.assertNotContains(result, secret)
        self.assertNotContains(result, "sk-or-other")
        self.assertEqual(vault.unseal(PersonalKey.objects.get().ciphertext), secret)
        self.client.post(self.url, {"service": "openrouter", "action": "clear"})
        self.assertIsNone(provider.configuration())

    @patch.object(provider.requests, "post")
    def test_free_only_model_and_zero_price_caps(self, post):
        PersonalKey.objects.create(user=self.user, provider="openrouter", ciphertext=vault.seal("test"))
        cfg = provider.configuration()
        body = provider.payload(cfg, [])
        self.assertEqual(body["model"], "openrouter/free")
        self.assertEqual(set(body["provider"]["max_price"].values()), {0})
        for override in ({"model": "paid"}, {"provider": {}}):
            with self.assertRaises(provider.AgentError):
                provider.complete(cfg, "test", {**body, **override}, lambda _: None)
        post.assert_not_called()
        stream = post.return_value.__enter__.return_value
        stream.status_code = 200
        stream.iter_lines.return_value = [
            b'data: {"choices":[{"delta":{"content":"Done"},"finish_reason":"stop"}]}',
            b'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":1,"cost":0}}',
            b"data: [DONE]",
        ]
        self.assertEqual(provider.complete(cfg, "test", body, lambda _: None)[1:], (7, 1))
        self.assertEqual(provider.price(cfg, 7, 1), 0)
        self.assertEqual(post.call_count, 1)

    def running_model_session(self):
        p = self.link()
        p.template_id = "local:index.html"
        p.template_status = "READY"
        p.setup_report = {"sha": "c" * 40, "files": ["index.html"]}
        p.save()
        PersonalKey.objects.create(
            user=self.user, ciphertext=vault.seal("test-only"), provider="openrouter"
        )
        self.client.post(reverse("session_new"), {"project": p.pk, "request_id": uuid4()})
        row = CodingSession.objects.get()
        row.status = "RUNNING"
        row.save()
        return row

    @patch.object(provider.requests, "post")
    def test_truncated_free_reply_retries_once_without_running_partial_tools(self, post):
        row = self.running_model_session()
        stream = post.return_value.__enter__.return_value
        stream.status_code = 200
        stream.iter_lines.return_value = [
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"edit_file","arguments":"{"}}]},"finish_reason":"length"}]}',
            b'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":1,"cost":0}}',
            b"data: [DONE]",
        ]
        self.client.post(
            reverse("chat", args=[row.pk]), {"message": "Add a task", "engine": "openrouter"}
        )
        with patch.object(runner.Turn, "batch") as batch:
            runner.tick()
            batch.assert_not_called()
        row.refresh_from_db()
        self.assertEqual(post.call_count, 2)
        self.assertEqual(row.tokens_in + row.tokens_out, 16)
        self.assertIn("stopped before", row.messages.last().content)
        self.assertNotIn("Reserved", row.messages.last().content)
        self.assertIsNone(row.agent_run_id)

    @patch.object(cloud.Template, "build")
    @patch.object(cloud.Sandbox, "create")
    @patch.object(cloud.Sandbox, "list")
    def test_e2b_check_does_not_unlock_billing(self, listing, create, build):
        p = self.link()
        self.client.post(self.url, {"service": "e2b", "key": "e2b_testonly"})
        listing.return_value.next_items.assert_called_once()
        self.assertNotIn(b"e2b_testonly", bytes(PersonalConnection.current().sandbox_key))
        p.setup_report = {"sha": "a" * 40}
        p.template_status = "READY"
        p.template_id = "remote"
        p.save()
        self.assertFalse(sessions.allowed(p, self.user))
        with self.assertRaises(inspection.SetupError):
            cloud.verify(p, lambda message: None)
        with patch("apps.server.core.builds.start") as start:
            self.client.post(
                reverse("setup", args=[p.organization_id, p.pk]),
                {"revision": p.setup_revision, "action": "build", "confirm": "yes"},
            )
            start.assert_not_called()
        create.assert_not_called()
        build.assert_not_called()

    @patch.object(github.requests, "get")
    @patch.object(github, "inspect_repository")
    def test_push_preflight_fails_closed_and_preserves_the_existing_link(self, inspect, get):
        inspect.return_value = {"id": 99, "full_name": "demo/site", "default_branch": "main"}
        data = {"service": "github", "repository": "demo/site"}
        self.client.post(self.url, data)
        self.client.post(self.url, {**data, "publish": "yes"})
        get.assert_not_called()
        data.update(publish="yes", key="github_pat_fixture")
        response = get.return_value.__enter__.return_value
        response.status_code = 403
        result = self.client.post(self.url, data, follow=True)
        self.assertContains(result, "GitHub denied Git write access")
        self.assertNotContains(result, data["key"])
        self.assertFalse(PersonalConnection.current().github_token)
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertEqual(get.call_args.kwargs["params"], {"service": "git-receive-pack"})
        response.status_code = 200
        response.headers = {"Content-Type": "text/html"}
        self.client.post(self.url, data)
        self.assertFalse(PersonalConnection.current().allow_publish)
        response.headers = {"Content-Type": "application/x-git-receive-pack-advertisement"}
        self.client.post(self.url, data)
        self.assertTrue(PersonalConnection.current().allow_publish)

    def test_repository_and_publication_boundaries(self):
        p = self.link("github_pat_example")
        self.assertNotIn(b"github_pat", bytes(PersonalConnection.current().github_token))
        self.assertEqual(github.installation_token(p.organization, 99), "github_pat_example")
        self.assertFalse(github.can_publish(p))
        with self.assertRaises(github.GitHubError):
            github.installation_token(p.organization, 99, publish=True)
        with self.assertRaises(github.GitHubError):
            github.installation_token(p.organization, 100)
        self.client.post(self.url, {"action": "project"})
        self.assertEqual(Project.objects.count(), 1)

    def fixture(self):
        folder = self.temp / "fixture"
        folder.mkdir()
        checkout.git(folder, "init", "-q", "-b", "main")
        (folder / "index.html").write_bytes(
            b"<style>hidden</style>\r\n<h1>Tasks<span>.</span></h1>\r\n<script>unsafe()</script>"
        )
        (folder / "other.txt").write_text("must not be extracted")
        checkout.git(folder, "add", ".")
        checkout.git(
            folder,
            "-c",
            "user.name=Demo",
            "-c",
            "user.email=demo@example.invalid",
            "commit",
            "-qm",
            "Start",
        )
        return folder, changes.git(folder, "rev-parse", "HEAD").strip()

    @patch.object(provider, "complete")
    def test_personal_model_needs_a_separate_choice_on_each_turn(self, complete):
        row = self.running_model_session()
        url = reverse("chat", args=[row.pk])
        question = {"message": "Add a task that I can check and uncheck"}
        for fields in ({}, {"engine": "local"}, {"engine": "openai"}):
            self.client.post(url, {**question, **fields})
            self.assertFalse(runner.tick())
        self.assertFalse(row.messages.exists())
        complete.assert_not_called()
        complete.return_value = ({"role": "assistant", "content": "Model reply"}, 100, 10)
        self.client.post(url, {**question, "engine": "openrouter"})
        runner.tick()
        complete.assert_called_once()
        self.assertEqual(complete.call_args.args[0]["model"], "openrouter/free")
        self.assertTrue(complete.call_args.args[0]["free"])
        self.client.post(url, question)
        runner.tick()
        complete.assert_called_once()
        self.assertEqual([m.engine for m in row.messages.filter(role="USER")], ["openrouter"])
        row.refresh_from_db()
        self.assertEqual(row.tokens_in + row.tokens_out, 110)
        self.assertEqual(row.cost_usd, 0)

    def edit_heading(self, row):
        path = worker.workspace(row.pk) / "index.html"
        path.write_bytes(path.read_bytes().replace(b"Tasks", b"Today"))

    @patch.object(provider, "complete")
    def test_model_creates_edits_and_reviews_new_files_without_changing_permissions(self, complete):
        project = self.link()
        folder, sha = self.fixture()
        project.template_id = "local:index.html"
        project.template_status = "READY"
        project.setup_report = {"sha": sha, "files": ["index.html"]}
        project.save()
        PersonalKey.objects.create(
            user=self.user, ciphertext=vault.seal("test-only"), provider="openrouter"
        )
        url = reverse("session_new")
        args = {"project": project.pk, "request_id": uuid4()}
        self.client.post(url, args)
        project.refresh_from_db()
        self.assertEqual(project.allowed_file_patterns, ["index.html"])

        def pack(root, commit):
            return checkout.git(
                root,
                "pack-objects",
                "--stdout",
                "--revs",
                input=(commit + "\n").encode(),
                stdout=subprocess.PIPE,
            ).stdout

        with patch.object(checkout, "session_source", return_value=(sha, pack(folder, sha))):
            worker.tick()
        row = CodingSession.objects.get()
        root = worker.workspace(row.pk)

        def create(path):
            return runner.tools.execute(
                root,
                "create_file",
                {"path": path, "content": "x"},
                project.allowed_file_patterns,
                base=sha,
                local_git=checkout.git,
            )

        for path in (
            "../test.md",
            ".env",
            "bin/aux.txt",
            "c:/file.md",
            "a/.git/config",
            "a/b/credentials.json",
            "docs/../bad.py",
            "a//b.js",
            "lib/test.exe",
            "docs/.hidden.txt",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                create(path)
        for path in ("index.html", "other.txt", "OTHER.txt", "other.txt/extra.md"):
            with self.subTest(path=path), self.assertRaises(FileExistsError):
                create(path)

        def call(name, **kw):
            fn = {"name": name, "arguments": json.dumps(kw)}
            return (
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"id": name, "type": "function", "function": fn}],
                },
                8,
                3,
            )

        path = "docs/Quick Start.md"
        complete.side_effect = [
            call("create_file", path=path, content="First draft"),
            call("run_check", suite="npm"),
            call("run_check", suite="heading"),
            ({"role": "assistant", "content": "Guide created"}, 6, 2),
            call("edit_file", path=path, before="First draft", after="Revised guide"),
            call("create_file", path="src/lib/theme.ts", content="export const color = 'blue'"),
            ({"role": "assistant", "content": "Guide revised"}, 6, 2),
        ]
        chat_url = reverse("chat", args=[row.pk])
        self.client.post(chat_url, {"message": "Create docs/Quick Start.md", "engine": "openrouter"})
        runner.tick()
        self.assertEqual(row.messages.last().content, "Guide created")
        schema = {
            t["function"]["name"]: t["function"]["parameters"]["properties"]
            for t in complete.call_args.args[2]["tools"]
        }
        self.assertEqual(schema["run_check"]["suite"]["enum"], ["heading"])
        self.assertNotIn("enum", schema["create_file"]["path"])
        self.assertEqual(row.messages.filter(metadata__tool="run_check").count(), 1)
        with self.assertRaises(FileExistsError):
            create(path)
        self.assertEqual((root / path).read_text(), "First draft")
        self.client.post(
            chat_url, {"message": "Revise the guide and add src/lib/theme.ts", "engine": "openrouter"}
        )
        runner.tick()
        self.assertEqual(row.messages.last().content, "Guide revised")
        data = self.client.get(reverse("session_code", args=[row.pk]), {"file": path}).json()
        self.assertTrue(data["added"])
        self.assertIn("src/lib/theme.ts", data["files"])
        self.assertEqual(data["text"], "Revised guide")
        self.client.post(reverse("review", args=[row.pk]), {"action": "check"})
        review.tick()
        result = Review.objects.get()
        self.assertTrue(result.passed, result.error)
        self.assertEqual(result.patch.count("new file mode 100644"), 2)
        self.assertNotIn("index.html", result.patch)
        self.assertNotIn("First draft", result.patch)
        self.assertIn("Revised guide", result.patch)
        self.assertEqual(checkout.editable_paths(row), ["index.html"])
        with TemporaryDirectory() as bare:
            changes.prepare_base(bare, row)
            workspace = changes.Workspace(row)
            tree, patch_text = changes.build(bare, workspace, workspace.capture())
            self.assertEqual((tree, patch_text), (result.tree, result.patch))
            commit = changes.commit(bare, result)
            self.assertEqual(changes.git(bare, "show", commit + ":" + path), "Revised guide")
            self.assertEqual(changes.git(bare, "show", commit + ":other.txt"), "must not be extracted")
            Review.objects.filter(pk=result.pk).update(
                merged_at=review.timezone.now(), merge_sha=commit
            )
            next_row = CodingSession.objects.create(
                project=project,
                user=self.user,
                revision=row.revision,
                request_id=uuid4(),
                branch_name="cloud-agent/new-checkout",
                local_snapshot=True,
            )
            dest = self.temp / "next"
            checkout.local_page(dest, next_row, commit, pack(bare, commit))
            self.assertEqual((dest / path).read_text(), "Revised guide")
            self.assertFalse((dest / "other.txt").exists())
            self.assertIn(path, checkout.editable_paths(next_row))

            runner.tools.execute(
                dest,
                "edit_file",
                {"path": path, "before": "Revised", "after": "Updated"},
                checkout.editable_paths(next_row),
            )
            self.assertEqual((dest / path).read_text(), "Updated guide")

    def test_new_file_review_refuses_unrecorded_overwrite_and_unsafe_content(self):
        row = self.running_model_session()
        folder, sha = self.fixture()
        row.base_commit = sha
        row.save()
        pack = checkout.git(
            folder,
            "pack-objects",
            "--stdout",
            "--revs",
            input=(sha + "\n").encode(),
            stdout=subprocess.PIPE,
        ).stdout
        root = worker.workspace(row.pk)
        checkout.local_page(root, row, sha, pack)
        workspace = changes.Workspace(row)
        with TemporaryDirectory() as bare:
            changes.prepare_base(bare, row)
            with self.assertRaises(changes.ReviewError):
                changes.build(bare, workspace, {"random.md": "not registered"})
            workspace.added = ["other.txt"]
            with self.assertRaises(changes.ReviewError):
                changes.build(bare, workspace, {"other.txt": "overwrite"})
            workspace.added = ["notes.md"]
            with self.assertRaisesRegex(changes.ReviewError, "Sensitive"):
                changes.build(bare, workspace, {"notes.md": "password=do-not-display"})

    def test_pinned_snapshot_edit_review_cleanup(self):
        p = self.link()
        folder, sha = self.fixture()
        pack = checkout.git(
            folder,
            "pack-objects",
            "--stdout",
            "--revs",
            input=(sha + "\n").encode(),
            stdout=subprocess.PIPE,
        ).stdout
        p.setup_report = {"sha": sha, "files": ["index.html"]}
        p.save()
        self.client.post(
            reverse("setup", args=[p.organization_id, p.pk]),
            {"action": "local_page", "revision": p.setup_revision},
        )
        self.client.post(
            reverse("session_new"), {"title": "Heading", "project": p.pk, "request_id": uuid4()}
        )
        with (
            patch.object(checkout, "session_source", return_value=(sha, pack)),
            patch.object(cloud.Sandbox, "create") as create,
        ):
            worker.tick()
            create.assert_not_called()
        row = CodingSession.objects.get()
        self.assertEqual(row.status, "RUNNING")
        self.assertFalse((worker.workspace(row.pk) / "other.txt").exists())
        self.assertEqual(
            self.client.get(reverse("session", args=[row.pk]) + "preview/").status_code, 404
        )
        self.edit_heading(row)
        url = reverse("review", args=[row.pk])
        self.assertFalse(self.client.get(url).context["page"]["data"]["project_tests"])
        self.client.post(url, {"action": "check"})
        review.tick()
        check = Review.objects.get()
        self.assertTrue(check.passed, check.error)
        self.assertIn("Today", check.patch)
        self.assertEqual(changes.sections(check.patch)[0]["added"], 1)
        self.client.post(url, {"action": "publish", "ticket": check.ticket, "approve": "yes"})
        check.refresh_from_db()
        self.assertFalse(check.job)
        self.client.post(reverse("session_stop", args=[row.pk]))
        worker.tick()
        self.assertFalse(worker.workspace(row.pk).exists())
        report = self.client.get(reverse("session", args=[row.pk]))
        self.assertContains(report, "Code only")
        self.assertEqual(report.context["page"]["data"]["row"]["runtime"], "Code only")

    @override_settings(ALLOW_E2B=True)
    @patch.object(cloud.Sandbox, "create")
    def test_snapshot_on_ready_cloud_project_pushes_only_approved_branch(self, create):
        project = self.link("github_pat_example")
        folder, sha = self.fixture()
        project.setup_report = {"sha": "b" * 40, "files": ["index.html"]}
        project.template_id = "cloud-template"
        project.template_status = "READY"
        project.save()
        PersonalConnection.objects.update(sandbox_key=vault.seal("test-only"), allow_publish=True)
        url = reverse("session_new")
        self.assertTrue(self.client.get(url).context["page"]["data"]["choices"][0]["offers"])
        data = {"project": project.pk, "title": "Local run", "request_id": uuid4()}
        self.client.post(url, {**data, "runtime": "cloud"})
        self.client.post(url, {**data, "runtime": "snapshot", "cloud": "on"})
        self.assertFalse(CodingSession.objects.exists())
        self.client.post(url, {**data, "runtime": "snapshot"})
        row = CodingSession.objects.get()
        self.assertTrue(row.local_snapshot)
        git = checkout.git

        def transport(cwd, *args, **kwargs):
            url = "https://github.com/demo/site.git"
            if url in args:
                self.assertEqual(kwargs["auth"], "github_pat_example")
            return git(cwd, *(folder.as_uri() if arg == url else arg for arg in args), **kwargs)

        repo = {"id": 99, "full_name": "demo/site", "default_branch": "main"}

        def api(method, url, token, **kwargs):
            self.assertEqual(token, "github_pat_example")
            if url.endswith("/repos/demo/site"):
                return repo
            if url.endswith("/git/ref/heads/main"):
                return {"object": {"sha": sha}}
            self.assertEqual(url, "https://api.github.com/repos/demo/site/pulls")
            if method == "GET":
                return []
            self.assertEqual(method, "POST")
            head = changes.git(folder, "rev-parse", row.branch_name).strip()
            self.assertEqual(kwargs["json"]["head"], row.branch_name)
            self.assertIn(head, kwargs["json"]["body"])
            self.assertNotIn(token, str(kwargs))
            return {
                "head": {"sha": head, "ref": row.branch_name, "repo": repo},
                "base": {"sha": sha, "ref": "main", "repo": repo},
                "number": 1,
                "state": "open",
            }

        with (
            patch.object(checkout, "git", side_effect=transport),
            patch.object(github, "_request", side_effect=api),
        ):
            worker.tick()
            code_url = reverse("session_code", args=[row.pk])
            file = self.client.get(code_url, {"file": "other.txt"}).json()
            self.assertFalse(file["live"])
            self.assertEqual(file["text"], "must not be extracted")
            self.assertFalse((worker.workspace(row.pk) / "other.txt").exists())
            PersonalKey.objects.create(
                user=self.user, ciphertext=vault.seal("test-only"), provider="openrouter"
            )
            fn = {
                "name": "create_file",
                "arguments": json.dumps({"path": "docs/usage.md", "content": "Track habits"}),
            }
            replies = [
                (
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"id": "a", "type": "function", "function": fn}],
                    },
                    5,
                    2,
                ),
                ({"role": "assistant", "content": "Added a guide"}, 3, 1),
            ]
            with patch.object(provider, "complete", side_effect=replies):
                self.client.post(
                    reverse("chat", args=[row.pk]),
                    {"message": "Create a usage guide", "engine": "openrouter"},
                )
                runner.tick()
            self.assertEqual(checkout.additions(row), ["docs/usage.md"])
            self.edit_heading(row)
            self.assertIn("Tasks", self.client.get(code_url).json()["original"])
            review_url = reverse("review", args=[row.pk])
            self.client.post(review_url, {"action": "check"})
            review.tick()
            check = Review.objects.get()
            self.assertTrue(check.passed, check.error)
            self.assertIn("docs/usage.md", check.patch)
            self.client.post(review_url, {"action": "publish", "ticket": check.ticket})
            self.assertFalse(review.tick())
            self.assertFalse(changes.git(folder, "branch", "--list", row.branch_name))
            data = {"action": "publish", "ticket": check.ticket, "approve": "yes"}
            self.client.post(review_url, data)
            review.tick()
            worker.tick()
        row.refresh_from_db()
        project.refresh_from_db()
        create.assert_not_called()
        self.assertEqual(
            changes.git(folder, "show", row.branch_name + ":docs/usage.md"), "Track habits"
        )
        self.assertEqual(row.pr_url, "https://github.com/demo/site/pull/1")
        self.assertEqual(row.status, "COMPLETED")
        self.assertEqual(project.template_id, "cloud-template")
        self.assertEqual(project.setup_report["sha"], "b" * 40)
        self.assertEqual(row.base_commit, sha)
        self.assertAlmostEqual((row.deadline - row.created_at).total_seconds(), 3600, delta=2)
        self.assertEqual(changes.git(folder, "rev-parse", "main").strip(), sha)
        self.assertEqual(changes.git(folder, "rev-parse", row.branch_name).strip(), row.commit_sha)
        self.assertFalse(worker.workspace(row.pk).exists())
        PersonalConnection.objects.update(allow_publish=False)
        self.assertFalse(self.client.get(review_url).context["page"]["data"]["can_merge"])
        self.client.post(review_url, {**data, "action": "merge", "ticket": Review.objects.get().ticket})
        self.assertFalse(review.tick())
