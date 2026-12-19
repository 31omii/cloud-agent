import fnmatch
import json
import re
from pathlib import Path
from subprocess import PIPE

from django.conf import settings
from django.utils import timezone
from e2b import Sandbox

from . import checkout, worker
from .agent import tools
from .models import PersonalConnection
from .privacy import redact, saved_values
from .sandbox import run_tool


class ReviewError(Exception):
    """Only fixed, non-sensitive messages may appear on the review page."""


def git(folder, *args, **kwargs):
    return checkout.git(folder, *args, stdout=PIPE, **kwargs).stdout.decode()


def prepare_base(folder, row):
    if row.branch_name != f"cloud-agent/{row.pk.hex}" or not re.fullmatch(
        "[0-9a-f]{40}", row.base_commit
    ):
        raise ReviewError("Invalid session branch or base commit.")
    if row.uses_cloud:
        git(folder, "init", "--bare", "-q")
        git(folder, "index-pack", "--stdin", input=checkout.fetch_pack(row.project, row.base_commit))
        Path(folder, "shallow").write_text(row.base_commit + "\n", encoding="ascii")
    else:
        git(folder, "clone", "--bare", "--no-hardlinks", "-q", str(worker.workspace(row.pk)), ".")
    git(folder, "read-tree", row.base_commit)


class Workspace:
    def __init__(self, row):
        self.row = row
        self.box = None
        self.added = checkout.additions(row)
        self.patterns = row.project.allowed_file_patterns
        if row.uses_cloud:
            if not settings.EXTERNAL or (settings.PERSONAL and not PersonalConnection.has_sandbox()):
                raise ReviewError("External connections are disabled.")
            self.box = Sandbox.connect(
                row.sandbox_id,
                timeout=max(1, int((row.deadline - timezone.now()).total_seconds())),
                api_key=PersonalConnection.e2b_key(),
            )
        else:
            self.patterns = checkout.editable_paths(row)

    def capture(self):
        try:
            base = self.row.base_commit
            if self.box:
                return json.loads(
                    run_tool(self.box, "snapshot", {"base": base, "added": self.added}, self.patterns)
                )
            if self.row.local_snapshot:
                root = worker.workspace(self.row.pk)
                result = {}
                for name in [*self.patterns, *self.added]:
                    path = tools.safe(root, name)
                    if name in self.added:
                        result[name] = tools.read(path)
                    elif path.exists() or name == "index.html":
                        text = tools.read(path)
                        if git(root, "cat-file", "blob", base + ":" + name) != text:
                            result[name] = text
                return result
            return tools.snapshot(
                worker.workspace(self.row.pk), base, self.patterns, local_git=checkout.git
            )
        except Exception:
            raise ReviewError(
                "Cannot collect changes. Check the workspace, file permissions and allowed patterns. "
                "Check for unsupported or untracked files."
            ) from None

    def check(self, suite):
        if self.box:
            result = run_tool(self.box, "run_check", {"suite": suite}, self.patterns)
        else:
            result = tools.execute(worker.workspace(self.row.pk), "run_check", {}, self.patterns)
        return result.startswith("PASS ")


def build(folder, workspace, files):
    """Never trust sandbox Git config, objects, paths, hooks or patch headers."""
    row = workspace.row
    if not isinstance(files, dict) or len(files) > 10:
        raise ReviewError("Review up to ten files at a time.")
    if not files:
        raise ReviewError("No changes to review. Send a task and try again.")
    if set(workspace.added) - files.keys():
        raise ReviewError("A new file is missing. Review the workspace before continuing.")
    for name, text in files.items():
        new = name in workspace.added
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[a-zA-Z0-9_@+./ -]{1,240}", name)
            or not isinstance(text, str)
            or len(text.encode()) > tools.LIMIT
            or "\0" in text
        ):
            raise ReviewError("A changed file is outside the supported text file scope.")
        tools.safe(Path(folder).resolve(), name)
        if not (new and row.local_snapshot) and not any(
            fnmatch.fnmatchcase(name, pattern) for pattern in workspace.patterns
        ):
            raise ReviewError("The project does not allow this file.")
        if new:
            try:
                tools.check_addition(tools.git_reader(folder, checkout.git), row.base_commit, name)
            except (OSError, ValueError):
                raise ReviewError("A new file conflicts with the starting commit.") from None
            mode = "100644"
        else:
            entry = git(folder, "ls-tree", "-z", row.base_commit, "--", name)
            mode = entry.split(" ")[0]
            if mode not in {"100644", "100755"} or not entry.endswith("\t" + name + "\0"):
                raise ReviewError("Only regular base files or recorded additions can be published.")
        blob = git(folder, "hash-object", "-w", "--stdin", input=text.encode()).strip()
        git(folder, "update-index", "--add", "--cacheinfo", mode, blob, name)
    tree = git(folder, "write-tree").strip()
    patch = git(
        folder,
        "diff",
        "--cached",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "--text",
        row.base_commit,
        "--",
    )
    if not patch or len(patch.encode()) > 96_000:
        raise ReviewError("The diff is empty or exceeds 96 KB. Review a smaller change.")
    secrets = saved_values(row.user_id, row.project)
    if redact(patch, secrets) != patch or re.search(
        r"[\x00-\x08\x0b\x0c\x0e-\x1f\u202a-\u202e\u2066-\u2069]|-----BEGIN .*PRIVATE KEY", patch
    ):
        raise ReviewError("Sensitive or hidden content detected. Remove it before reviewing.")
    return tree, patch


def commit(folder, review):
    row = review.session
    # A retry reconstructs the same immutable commit, including its timestamp.
    signer = f"Cloud Agent <local@cloud-agent.invalid> {int(review.checked_at.timestamp())} +0000"
    body = (
        f"tree {review.tree}\nparent {row.base_commit}\nauthor {signer}\ncommitter {signer}\n\n"
        f"Apply reviewed changes for session {row.pk.hex[:12]}\n"
    )
    return git(folder, "hash-object", "-t", "commit", "-w", "--stdin", input=body.encode()).strip()


def sections(patch):
    """Keep the entire escaped diff visible, including file headers and hunk ranges."""
    result = []
    for line in patch.split("\n"):
        if line.startswith("diff --git "):
            result.append({"name": line.split(" b/", 1)[1], "lines": [], "added": 0, "removed": 0})
        if not result or not line:
            continue
        item = result[-1]
        if len(item["lines"]) < 4 or line.startswith("@@"):
            kind = "meta"
        elif line.startswith(("+", "-")):
            kind = "added" if line.startswith("+") else "removed"
            item[kind] += 1
        else:
            kind = ""
        item["lines"].append((kind, line))
    return result
