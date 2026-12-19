import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .. import checkout


class CheckoutTests(SimpleTestCase):
    @patch.object(checkout, "fetch_pack")
    @patch.object(checkout.github, "installation_token", return_value="fixture")
    @patch.object(checkout.github, "_request")
    def test_each_session_resolves_latest_and_rejects_changed_repository(self, api, token, fetch):
        item = SimpleNamespace(
            repository="demo/shop",
            default_branch="main",
            organization=None,
            github_repo_id=25,
            setup_report={"sha": "a" * 40},
        )
        repo = {"id": 25, "full_name": item.repository, "default_branch": "main"}
        for sha in ["b" * 40, "c" * 40]:
            api.side_effect = [repo, {"object": {"sha": sha}}]
            self.assertEqual(checkout.session_source(item)[0], sha)
            fetch.assert_called_with(item, sha, token="fixture")
        self.assertEqual(item.setup_report["sha"], "a" * 40)
        for change in ({"id": 26}, {"default_branch": "other"}):
            api.side_effect = [{**repo, **change}, {"object": {"sha": "d" * 40}}]
            with self.assertRaises(checkout.github.GitHubError):
                checkout.session_source(item)
        api.side_effect = checkout.github.GitHubError("offline")
        with self.assertRaises(checkout.github.GitHubError):
            checkout.session_source(item)
        self.assertEqual(fetch.call_count, 2)

    def test_invalid_checkout(self):
        with self.assertRaises(ValueError):
            checkout.restore_command("a" * 40, "unsafe branch")
        with self.assertRaises(ValueError):
            checkout.restore_command("invalid", "cloud-agent/" + "a" * 32)

    @patch.object(checkout.github, "installation_token")
    def test_invalid_origin_rejected_before_token_request(self, token):
        item = SimpleNamespace(setup_report={"sha": "a" * 40}, repository="https://other.invalid/demo")
        with self.assertRaises(ValueError):
            checkout.fetch_pack(item, item.setup_report["sha"])
        token.assert_not_called()

    @patch.object(checkout.github, "installation_token", return_value="fixture")
    def test_shallow_checkout_preserves_exact_commit(self, token):
        git = checkout.git
        shell = "sh"
        if os.name == "nt":
            shell = Path(shutil.which("git")).parents[1] / "bin/sh.exe"
            if not shell.exists():
                self.skipTest("Git for Windows shell unavailable")
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "fixture"
            source.mkdir()
            git(source, "init", "-q", "-b", "main")
            for value in ("initial", "approved", "later"):
                (source / "app.txt").write_text(value)
                git(source, "add", "app.txt")
                git(
                    source,
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "-qm",
                    value,
                )
                if value == "approved":
                    sha = (
                        git(source, "rev-parse", "HEAD", stdout=subprocess.PIPE).stdout.decode().strip()
                    )

            def use_fixture(folder, *args, **kwargs):
                if "fetch" in args:
                    self.assertEqual(args[-2], "https://github.com/demo/shop.git")
                    args = (*args[:-2], source.as_uri(), sha)
                return git(folder, *args, **kwargs)

            item = SimpleNamespace(
                setup_report={"sha": sha}, repository="demo/shop", organization=None, github_repo_id=1
            )
            with patch.object(checkout, "git", side_effect=use_fixture):
                pack = checkout.fetch_pack(item, item.setup_report["sha"])
            target = Path(tmp) / "workspace"
            target.mkdir()
            (target / "source.pack").write_bytes(pack)
            branch = "cloud-agent/" + "b" * 32
            command = checkout.restore_command(sha, branch).replace("/tmp/source.pack", "source.pack")
            subprocess.run(
                [shell, "-c", command], cwd=target, check=True, capture_output=True, timeout=15
            )
            self.assertEqual((target / "app.txt").read_text(), "approved")
            self.assertEqual((target / ".git/HEAD").read_text().strip(), "ref: refs/heads/" + branch)
            self.assertEqual((target / ".git/shallow").read_text().strip(), sha)
            self.assertEqual(git(target, "remote", stdout=subprocess.PIPE).stdout, b"")
