import base64
import json
import re
from urllib.parse import quote

import requests
from django.conf import settings

from . import github, vault
from .models import PersonalKey


class SetupError(Exception):
    """Only safe, fixed messages should reach the setup log."""


def inspect_project(project):
    if not project.github_repo_id:
        if project.repository not in {r["name"] for r in github.PRACTICE}:
            raise SetupError("Unknown practice fixture. Create a new practice project.")
        shop = project.repository == "practice/shop"
        return {
            "kind": "Practice shop" if shop else "Practice docs",
            "sha": "fixture-v1",
            "files": ["index.html", "cart.sql"] if shop else ["index.html"],
            "install": [],
            "migrate": ["practice migrate"] if shop else [],
            "start": ["practice serve"],
            "services": [],
            "port": 3000,
        }

    token = github.installation_token(project.organization, project.github_repo_id)
    base = github.API + "/repos/" + project.repository
    metadata = github._request("GET", base, token)
    if (
        metadata.get("id") != project.github_repo_id
        or metadata.get("archived")
        or metadata.get("disabled")
    ):
        raise SetupError("The selected repository is no longer available.")
    branch = quote(project.default_branch, safe="")
    sha = (
        github.branch_sha(base, project.default_branch, token)
        if settings.PERSONAL
        else github._request("GET", base + "/commits/" + branch, token).get("sha", "")
    )
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise SetupError("Could not verify a commit on the configured branch.")
    tree = github._request("GET", base + "/git/trees/" + sha, token)
    paths = {row["path"] for row in tree["tree"] if row["type"] == "blob"}
    filenames = {
        "manage.py",
        "requirements.txt",
        "pyproject.toml",
        "index.html",
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "bun.lock",
        "bun.lockb",
        "compose.yaml",
        "docker-compose.yml",
        ".env.example",
    }
    report = {
        "kind": "Custom",
        "files": sorted(filenames & paths),
        "sha": sha,
        "install": [],
        "migrate": [],
        "start": [],
        "services": [],
        "port": 3000,
    }
    if "manage.py" in paths:
        report.update(
            kind="Django",
            port=8000,
            migrate=["python manage.py migrate"],
            start=["python manage.py runserver 0.0.0.0:8000 --noreload"],
        )
    elif "package.json" in paths:
        data = github._request("GET", base + "/contents/package.json", token, params={"ref": sha})
        try:
            manifest = json.loads(base64.b64decode(data["content"]))
            scripts = manifest.get("scripts", {})
            if not isinstance(scripts, dict):
                raise ValueError
            deps = set(manifest.get("dependencies", {})) | set(manifest.get("devDependencies", {}))
        except (KeyError, ValueError, TypeError, AttributeError):
            raise SetupError("Invalid package.json. Check the manifest and retry.") from None
        manager = "npm"
        if "pnpm-lock.yaml" in paths:
            manager = "pnpm"
        elif "yarn.lock" in paths:
            manager = "yarn"
        elif {"bun.lock", "bun.lockb"} & paths:
            manager = "bun"
        command = "dev" if "dev" in scripts else "start" if "start" in scripts else None
        install = (
            "npm ci" if manager == "npm" and "package-lock.json" in paths else manager + " install"
        )
        report.update(
            kind="Node.js",
            install=[install],
            port=5173 if "vite" in deps else 3000,
            start=[f"{manager} run {command}"] if command else [],
        )
        for service, libraries in {
            "postgres": {"pg", "postgres"},
            "redis": {"ioredis", "redis"},
            "mysql": {"mysql", "mysql2"},
        }.items():
            if deps & libraries:
                report["services"].append(service)
    elif "index.html" in paths:
        report.update(kind="Static site", start=["python -m http.server 3000"])
    if "requirements.txt" in paths:
        report["install"].append("python -m pip install -r requirements.txt")
    return report


def answer(item, question, user, use_ai=False):
    report = item.setup_report
    if use_ai:
        key = PersonalKey.objects.filter(user=user, provider="openai").first()
        if not settings.EXTERNAL or not settings.SETUP_OPENAI_MODEL or not key:
            raise SetupError("Configure the model and save your personal OpenAI key first.")
        # Only allowlisted detection results and this question leave Cloud Agent.
        summary = {k: report[k] for k in ("kind", "files", "port", "services")}
        try:
            result = requests.post(
                "https://api.openai.com/v1/responses",
                timeout=(5, 35),
                headers={"Authorization": "Bearer " + vault.unseal(key.ciphertext)},
                json={
                    "model": settings.SETUP_OPENAI_MODEL,
                    "store": False,
                    "max_output_tokens": 450,
                    "instructions": "Explain web project setup in plain language. Give advice only. "
                    "Never request credentials or claim execution.",
                    "input": json.dumps({"detection": summary, "question": question}),
                },
                allow_redirects=False,
            )
            result.raise_for_status()
            parts = [
                p["text"]
                for msg in result.json()["output"]
                for p in msg.get("content", [])
                if p["type"] == "output_text"
            ]
            if parts:
                return " ".join(parts)[:2400]
        except (requests.RequestException, KeyError, ValueError, TypeError):
            pass
        raise SetupError("The model did not return advice. Try the local guide instead.")
    text = question.lower()
    if "port" in text or "preview" in text:
        return (
            f"Detected port {report['port']}. The saved port is {item.dev_server_port}. "
            "The last startup command must serve HTTP on the saved port."
        )
    if "env" in text or "secret" in text or "key" in text:
        return (
            "Save disposable test values on the project page. Never paste secrets into chat. "
            "Only cloud setup passes these values to project processes."
        )
    if "database" in text or "service" in text or "redis" in text:
        services = ", ".join(report["services"]) or "no external services"
        return (
            f"I detected {services}. Review required services in Edit project. "
            "Starting a service does not create application-specific databases or users."
        )
    if "fail" in text or "error" in text:
        return (
            "Check the last stage in the build log. Verify commands, services and port. "
            "Edit the project, then retry. Raw command output is withheld to protect credentials."
        )
    if "migrat" in text or "install" in text or "start" in text:
        return (
            "Install dependencies first, run migrations second and start the web server last. "
            "Use one command per line. Only the final startup command runs in the background."
        )
    return (
        f"I detected {report['kind']}. Review the proposed settings, then apply or edit them. "
        "I can explain ports, environment variables, services, migrations and failed builds."
    )
