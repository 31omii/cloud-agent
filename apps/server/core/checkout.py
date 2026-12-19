import base64
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings

from . import github
from .agent.tools import LIMIT, safe, source_path
from .models import ChatMessage


def git(folder, *args, auth=None, **options):
    # Keep user Git configuration, external helpers and application secrets out of Git.
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"SYSTEMROOT", "PATH", "TMP", "TEMP", "WINDIR", "COMSPEC"}
    }
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    env["GIT_ALLOW_PROTOCOL"] = "file:https" if settings.EXTERNAL and auth is not None else "file"
    if auth:
        encoded = base64.b64encode(f"x-access-token:{auth}".encode()).decode()
        env.update(
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
            GIT_CONFIG_VALUE_0=f"Authorization: Basic {encoded}",
        )
    return subprocess.run(
        ["git", *args], check=True, cwd=folder, env=env, timeout=90, stderr=subprocess.PIPE, **options
    )


def practice(folder, row):
    folder.mkdir(parents=True, exist_ok=False)
    fixture = "shop.html" if row.project.repository == "practice/shop" else "docs.html"
    page = Path(__file__).with_name("fixtures") / fixture
    (folder / "index.html").write_bytes(page.read_bytes())
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", "index.html")
    git(
        folder,
        "-c",
        "user.name=Cloud Agent",
        "-c",
        "user.email=local@cloud-agent.invalid",
        "commit",
        "-qm",
        "Practice base",
    )
    git(folder, "switch", "-q", "-c", row.branch_name)
    return git(folder, "rev-parse", "HEAD", stdout=subprocess.PIPE).stdout.decode().strip()


def session_source(item):
    """Resolve the live default branch once. Never fall back to an old setup commit."""
    token = github.installation_token(item.organization, item.github_repo_id)
    repo = github.inspect_repository(item.repository, token)
    if repo["id"] != item.github_repo_id or repo["default_branch"] != item.default_branch:
        raise github.GitHubError(
            "Repository identity or default branch changed. Check project settings."
        )
    sha = repo["head_sha"]
    return sha, fetch_pack(item, sha, token=token)


def fetch_pack(item, sha, *, token=None):
    """Fetch objects without a working tree. Only Git data crosses into the sandbox."""
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or not re.fullmatch(
        r"[\w-]+/[\w.-]+", item.repository, re.ASCII
    ):
        raise ValueError("Invalid repository or commit")
    if token is None:
        token = github.installation_token(item.organization, item.github_repo_id)
    with TemporaryDirectory() as folder:
        git(folder, "init", "--bare", "-q")
        git(
            folder,
            "-c",
            "http.followRedirects=false",
            "-c",
            "fetch.fsckObjects=true",
            "fetch",
            "--depth=1",
            "--no-tags",
            "--no-recurse-submodules",
            f"https://github.com/{item.repository}.git",
            sha,
            auth=token,
        )
        path = Path(folder) / "source.pack"
        with path.open("wb") as stream:
            git(
                folder, "pack-objects", "--stdout", "--revs", input=(sha + "\n").encode(), stdout=stream
            )
        if path.stat().st_size > 50 * 1024 * 1024:
            raise ValueError("Git pack exceeds 50 MiB")
        return path.read_bytes()


def additions(row):
    """Only successful tool calls can register an untracked file for review."""
    return list(
        row.messages.filter(metadata__tool="create_file", metadata__path__isnull=False).values_list(
            "metadata__path", flat=True
        )
    )


def editable_paths(row):
    """Keep existing file permissions intact. Reopen files merged under this setup."""
    patterns = row.project.allowed_file_patterns or ["index.html"]
    if not row.local_snapshot:
        return patterns
    merged = (
        ChatMessage.objects.filter(
            session__project_id=row.project_id,
            session__user_id=row.user_id,
            session__revision=row.revision,
            session__local_snapshot=True,
            session__review__merged_at__lte=row.created_at,
            metadata__tool="create_file",
            metadata__path__isnull=False,
        )
        .order_by("-created_at")
        .values_list("metadata__path", flat=True)[:400]
    )
    return list(dict.fromkeys(name for name in [*patterns, *merged] if source_path(name)))


def local_page(folder, row, sha, pack):
    """Read a regular blob as data. Never check out the tree or run repository commands."""
    folder.mkdir(parents=True, exist_ok=False)
    git(folder, "init", "-q", "-b", row.branch_name)
    git(folder, "index-pack", "--stdin", input=pack, stdout=subprocess.PIPE)
    (folder / ".git" / "shallow").write_bytes((sha + "\n").encode("ascii"))
    git(folder, "update-ref", "HEAD", sha)
    for name in editable_paths(row):
        entry = git(folder, "ls-tree", sha, "--", name, stdout=subprocess.PIPE).stdout
        if not entry and name != "index.html":
            continue
        if not re.fullmatch(
            rb"100(644|755) blob [a-f0-9]{40}\t" + re.escape(name.encode()) + rb"\n", entry
        ):
            raise ValueError("Missing regular file")
        spec = sha + ":" + name
        size = int(git(folder, "cat-file", "-s", spec, stdout=subprocess.PIPE).stdout)
        if size > LIMIT:
            raise ValueError("File exceeds size limit")
        data = git(folder, "cat-file", "blob", spec, stdout=subprocess.PIPE).stdout
        if "\0" in data.decode("utf-8"):
            raise ValueError("Binary file")
        path = safe(folder.resolve(), name)
        path.parent.mkdir(exist_ok=True, parents=True)
        with path.open("xb") as file:
            file.write(data)
    return sha


def restore_command(sha, branch):
    """Run only in a fresh E2B workspace. Keep the selected parent as the shallow boundary."""
    if not re.fullmatch(r"[a-f0-9]{40}", sha) or not re.fullmatch(r"cloud-agent/[a-f0-9]{32}", branch):
        raise ValueError("Invalid checkout")
    return (
        "git init -q -b main && git index-pack --stdin < /tmp/source.pack "
        f"&& echo {sha} > .git/shallow "
        f'&& git switch -c {branch} {sha} && git branch main {sha} && test "$(git rev-parse HEAD)" = {sha}'
    )
