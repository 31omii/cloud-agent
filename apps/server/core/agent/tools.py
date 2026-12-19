import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

READS = {"list_files", "search", "read_file"}
CHECKS = {"pytest": [sys.executable, "-m", "pytest", "-q"], "npm": ["npm", "test"]}
SKIP = {
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    "venv",
    "secrets",
    "credentials",
}
LIMIT = 120_000
SOURCE_TYPES = frozenset(
    ".css .html .htm .js .jsx .ts .tsx .mjs .cjs .py .md .txt .json .yaml .yml "
    ".toml .rs .go .java .vue .svelte .rb .php .sql .sh .c .cpp .h "
    ".scss .sass .less .mdx .csv .tsv .xml .svg .ini .rst .tex .graphql .kt .swift .cs .dart "
    ".lua .pl .r .ex .scala .hpp .conf .log .jsonl .webmanifest .properties .gradle .mts .cts".split()
)


def safe(root, name):
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        raise ValueError
    path = root
    for part in name.split("/"):
        if not part or part.startswith(".") or part.lower() in SKIP:
            raise ValueError
        path = path / part
        if path.is_symlink() or path.resolve() != path:
            raise ValueError
    if not path.is_relative_to(root) or path.suffix.lower() in {
        ".pem",
        ".key",
        ".p8",
        ".p12",
        ".pfx",
        ".jks",
        ".kdbx",
        ".bak",
        ".dump",
        ".db",
        ".sqlite",
        ".env",
        ".sqlite3",
    }:
        raise ValueError
    if re.search(
        r"(^|[._-])(secret[s]?|credentials?|id_(?:rsa|ed25519|ecdsa|dsa)|env)([._-]|$)",
        path.name,
        re.I,
    ):
        raise ValueError
    return path


def source_path(name):
    """Portable regular text paths only, including files in new subdirectories."""
    if not isinstance(name, str) or not re.fullmatch(
        r"[a-zA-Z0-9_@+./ -]{1,200}", name
    ):
        return False
    for part in name.split("/"):
        if (
            not part
            or part[0] in ". -"
            or part.endswith((" ", "."))
            or part.lower() in SKIP
            or re.fullmatch(
                r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", part, re.I
            )
        ):
            return False
    return Path(name).suffix.lower() in SOURCE_TYPES or "." not in Path(name).name


def check_addition(git, base, name):
    """A sparse checkout can hide an existing file, symlink or submodule."""
    if not source_path(name) or not re.fullmatch("[0-9a-f]{40}", base):
        raise ValueError
    parts = name.split("/")
    parents = {"/".join(parts[:i]).lower() for i in range(1, len(parts))}
    key = name.lower()
    for raw in git("ls-tree", "-r", "--name-only", "-z", base).split(b"\0"):
        path = raw.decode("utf-8", "replace")
        other = path.lower()
        if other == key or other.startswith(key + "/") or other in parents:
            raise FileExistsError
        for parent in parents:
            if other.startswith(parent + "/") and not name.startswith(
                path[: len(parent)] + "/"
            ):
                raise ValueError


def files(root):
    count = 0
    for parent, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith(".")
            and d.lower() not in SKIP
            and (Path(parent) / d).resolve() == Path(parent) / d
        )
        for name in sorted(names):
            rel = (Path(parent) / name).relative_to(root).as_posix()
            try:
                if safe(root, rel).is_file():
                    yield rel
                    count += 1
                    if count >= 400:
                        return
            except (OSError, ValueError):
                continue


def read(path):
    if not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > LIMIT:
        raise ValueError
    return path.read_bytes().decode("utf-8")


def command_args(text):
    """Parse the exact command shown to the user. Never expand shell syntax."""
    if not isinstance(text, str) or not re.fullmatch(
        r"[A-Za-z0-9_@./+=, -]{1,320}", text
    ):
        raise ValueError
    args = text.split(" ")
    if any(not part or ".." in part or part.startswith("/") for part in args):
        raise ValueError
    if args[:2] == ["npm", "ci"] or (
        args[0] in {"npm", "pnpm", "yarn"}
        and args[1:2] in (["install"], ["add"], ["test"], ["run"])
    ):
        if args[1] == "run" and (len(args) < 3 or args[2].startswith("-")):
            raise ValueError
        return args
    if args[0] in {"python", "python3"} and (
        args[1:4] == ["-m", "pip", "install"]
        or args[1:3] == ["-m", "pytest"]
        or args[1:3]
        in (["manage.py", "check"], ["manage.py", "test"], ["manage.py", "migrate"])
    ):
        return args
    raise ValueError


def execute(
    root, name, args, patterns, *, sandbox=False, expected="", base="", local_git=None
):
    root = root.resolve()
    if name == "list_files":
        return "\n".join(files(root))[:4000]
    if name == "search":
        query = args["query"]
        if not query or len(query) > 150:
            raise ValueError
        matches = []
        for rel in files(root):
            try:
                data = read(safe(root, rel))
            except (OSError, ValueError):
                continue
            for number, line in enumerate(data.splitlines(), 1):
                if query in line:
                    matches.append(f"{rel}:{number} {line[:160]}")
                    if len(matches) >= 15:
                        return "\n".join(matches)
        return "\n".join(matches) or "No matches"
    if name in ("run_check", "run_command"):
        if name == "run_command" and not sandbox:
            raise ValueError
        if name == "run_check" and (not sandbox or args.get("suite") == "heading"):
            page = read(safe(root, "index.html"))
            ok = (
                f"<h1>{expected}</h1>" in page
                if expected
                else bool(re.search(r"<h1>[^<]+.*?</h1>", page, re.S))
            )
            return "PASS heading check" if ok else "FAIL heading check"
        command = (
            command_args(args["command"])
            if name == "run_command"
            else CHECKS[args["suite"]]
        )
        if command[0] in ("python", "python3"):
            command[0] = sys.executable
        with tempfile.TemporaryFile() as output:
            result = subprocess.run(
                command,
                cwd=root,
                stdout=output,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                timeout=90 if name == "run_command" else 45,
                env={
                    "CI": "true",
                    "HOME": "/home/worker",
                    "PATH": "/opt/venv/bin:/usr/local/bin:/usr/bin:/bin",
                },
            )
            output.seek(0)
            return ("PASS " if result.returncode == 0 else "FAIL ") + output.read(
                3000
            ).decode(errors="replace")
    rel = args["path"]
    path = safe(root, rel)
    if name == "read_file":
        return read(path)[:12000]
    permitted = any(fnmatch.fnmatchcase(rel, pattern) for pattern in patterns)
    if name == "create_file":
        if not base or (sandbox and not permitted) or (not sandbox and not local_git):
            raise ValueError
        check_addition(git_reader(root, local_git), base, rel)
        data = args["content"].encode()
        if len(data) > 12000 or b"\0" in data:
            raise ValueError
        path.parent.mkdir(parents=True, exist_ok=True)
        with safe(root, rel).open("xb") as file:
            file.write(data)
        return "Created " + rel
    if name != "edit_file" or not permitted:
        raise ValueError
    before, after = args["before"], args["after"]
    if not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > LIMIT:
        raise ValueError
    original = path.read_bytes().decode()
    if "\r\n" in original and "\n" not in original.replace("\r\n", ""):
        before = before.replace("\r\n", "\n").replace("\n", "\r\n")
        after = after.replace("\r\n", "\n").replace("\n", "\r\n")
    if (
        (not before and original)
        or original.count(before) != 1
        or len(after) > 12000
        or "\0" in after
    ):
        raise ValueError
    changed = original.replace(before, after, 1)
    if len(changed.encode()) > LIMIT:
        raise ValueError
    path.write_bytes(changed.encode())
    return "Edited " + rel


def git_reader(root, local_git):
    def git(*args):
        if local_git:
            return local_git(root, *args, stdout=subprocess.PIPE).stdout
        return subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, timeout=10
        ).stdout

    return git


def browse(
    root, base, selected="", static=False, *, local_git=None, editable=(), added=()
):
    """Display bounded base blobs and explicitly permitted session files."""
    if not re.fullmatch("[0-9a-f]{40}", base):
        raise ValueError
    git = git_reader(root, local_git)
    entries = {}
    truncated = False
    for record in git("ls-tree", "-r", "-l", "-z", base).split(b"\0"):
        if not record:
            continue
        header, _, raw = record.partition(b"\t")
        mode, kind, oid, size = header.split()
        if kind != b"blob" or mode not in (b"100644", b"100755") or int(size) > LIMIT:
            continue
        try:
            path = raw.decode()
            if len(path) > 240 or not path.isprintable():
                continue
            file = safe(root, path)
        except (ValueError, OSError):
            continue
        if (
            file.suffix.lower() not in SOURCE_TYPES
            and path != "Dockerfile"
            and path not in editable
        ):
            continue
        if len(entries) >= 400:
            truncated = True
            if path != "index.html" and path not in editable:
                continue
            entries.popitem()
        entries[path] = oid.decode("ascii")
    for name in added:
        if source_path(name) and name not in entries and safe(root, name).is_file():
            entries[name] = None
    if not entries:
        raise ValueError
    if not selected:
        selected = "index.html" if "index.html" in entries else next(iter(entries))
    if selected not in entries:
        raise ValueError
    # No requested filename is interpreted by Git or joined to a path unchecked.
    oid = entries[selected]
    original = git("cat-file", "blob", oid).decode() if oid else ""
    live = not static or selected in editable or selected in added
    text = read(safe(root, selected)) if live else original
    if "\0" in text or "\0" in original:
        raise ValueError
    return {
        "files": list(entries),
        "path": selected,
        "text": text,
        "live": live,
        "original": original if text != original else None,
        "added": oid is None,
        "truncated": truncated,
    }


def snapshot(root, base, patterns, *, local_git=None, added=()):
    """Only a review worker can request a snapshot. This is outside the model tool set."""
    git = git_reader(root, local_git)
    if (
        not re.fullmatch("[0-9a-f]{40}", base)
        or git("rev-parse", "HEAD").strip() != base.encode()
    ):
        raise ValueError
    untracked = git("ls-files", "--others", "--exclude-standard", "-z")
    if {entry.decode() for entry in untracked.split(b"\0") if entry} != set(added):
        raise ValueError
    options = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames")
    if git(*options, "--summary", base, "--"):
        raise ValueError  # No mode changes, adds, deletions or renames.
    changed = git(*options, "--name-only", "-z", base, "--")
    result = {}
    for entry in (changed + untracked).split(b"\0"):
        if not entry:
            continue
        rel = entry.decode()
        if len(result) >= 10 or not any(fnmatch.fnmatchcase(rel, p) for p in patterns):
            raise ValueError
        path = safe(root, rel)
        if (
            not path.is_file()
            or path.stat().st_nlink != 1
            or path.stat().st_size > LIMIT
        ):
            raise ValueError
        result[rel] = path.read_bytes().decode()
    return result


if __name__ == "__main__":
    data = json.loads(os.environ.pop("CLOUD_AGENT_TOOL"))
    if data["name"] == "browse":
        print(json.dumps(browse(Path("/workspace"), **data["args"])))
    elif data["name"] == "snapshot":
        print(
            json.dumps(
                snapshot(Path("/workspace"), patterns=data["patterns"], **data["args"])
            )
        )
    else:
        base = data["args"].pop("base", "")
        print(execute(Path("/workspace"), **data, sandbox=True, base=base))
