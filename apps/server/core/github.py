import base64
import hashlib
import re
import secrets
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import jwt
import requests
from django.conf import settings
from django.urls import reverse

from .models import PersonalConnection
from .vault import unseal

API = "https://api.github.com"
OAUTH = "https://github.com/login/oauth"
PRACTICE = [
    {"name": "practice/shop", "branch": "main", "id": None},
    {"name": "practice/docs", "branch": "main", "id": None},
]


class GitHubError(Exception):
    """Use fixed messages here. Provider bodies can contain credentials."""


def configured():
    return settings.EXTERNAL and all(
        (
            settings.GH_APP_CLIENT_ID,
            settings.GH_APP_CLIENT_SECRET,
            settings.GH_APP_PRIVATE_KEY_PATH,
            settings.GH_APP_SLUG,
        )
    )


def _request(method, url, token=None, *, listing=False, **kwargs):
    if not settings.EXTERNAL:
        raise GitHubError("External connections are disabled.")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = requests.request(
            method, url, headers=headers, timeout=(4, 12), allow_redirects=False, **kwargs
        )
        if response.status_code == 429 or (
            response.status_code == 403 and response.headers.get("X-RateLimit-Remaining") == "0"
        ):
            raise GitHubError("GitHub request limit reached. Wait and retry.")
        if response.status_code == 403 and method == "POST" and url.endswith("/pulls"):
            raise GitHubError(
                "GitHub denied PR creation. Check Pull requests read and write permission and "
                "repository rules. The session branch may already exist."
            )
        if method == "PUT" and url.endswith("/merge"):
            if response.status_code == 409:
                raise GitHubError("The pull request head changed. Review the new commit on GitHub.")
            if response.status_code in {403, 405}:
                raise GitHubError(
                    "Merge denied. Check repository permissions, rules and required checks."
                )
        if response.status_code == 409:
            raise GitHubError(
                "Repository has no usable commit yet. Add index.html on the default branch and retry."
            )
        if response.status_code == 404:
            raise GitHubError("Repository or branch not found. Check access and the first commit.")
        if not 200 <= response.status_code < 300:
            raise GitHubError("GitHub denied the request. Check the installation and permissions.")
        data = response.json()
        if listing and isinstance(data, list):
            return data
        if not isinstance(data, dict) or "error" in data:
            raise GitHubError("GitHub authorization failed. Start the connection again.")
        return data
    except (requests.RequestException, ValueError):
        raise GitHubError("GitHub is unavailable. Retry the connection later.") from None


def _pages(path, field, token):
    for page in range(1, 101):
        data = _request("GET", API + path, token, params={"per_page": 100, "page": page})
        items = data.get(field)
        if not isinstance(items, list):
            raise GitHubError("Invalid list returned by GitHub.")
        yield from items
        if len(items) < 100:
            return
    raise GitHubError("Too many results. Select a smaller set of repositories.")


def authorize(request, org):
    if not configured():
        raise GitHubError("Configure the GitHub App in .env first.")
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    flow = {
        "state": secrets.token_urlsafe(32),
        "verifier": verifier,
        "time": time.time(),
        "org": str(org.pk),
        "user": request.user.pk,
        "redirect": request.build_absolute_uri(reverse("github_callback")),
    }
    request.session["github_flow"] = flow
    return (
        OAUTH
        + "/authorize?"
        + urlencode(
            {
                "client_id": settings.GH_APP_CLIENT_ID,
                "redirect_uri": flow["redirect"],
                "state": flow["state"],
                "code_challenge": challenge.decode().rstrip("="),
                "code_challenge_method": "S256",
            }
        )
    )


def validate_callback(request):
    flow = request.session.pop("github_flow", None)
    state = request.GET.get("state", "")
    if (
        not flow
        or not state.isascii()
        or not request.GET.get("code")
        or request.user.pk != flow["user"]
        or time.time() - flow["time"] > 600
        or not secrets.compare_digest(state, flow["state"])
    ):
        raise GitHubError("Expired or mismatched authorization. Start again.")
    return flow


def owned_installations(flow, code):
    # Verify the human's rights. Never trust an installation ID supplied by a browser.
    data = _request(
        "POST",
        OAUTH + "/access_token",
        data={
            "client_id": settings.GH_APP_CLIENT_ID,
            "client_secret": settings.GH_APP_CLIENT_SECRET,
            "code": code,
            "code_verifier": flow["verifier"],
            "redirect_uri": flow["redirect"],
        },
    )
    token = data.get("access_token")
    if not token:
        raise GitHubError("GitHub did not authorize access.")
    me = _request("GET", API + "/user", token)
    choices = {}
    for item in _pages("/user/installations", "installations", token):
        account = item["account"]
        owner = account["login"]
        if item.get("suspended_at") or item.get("app_slug") != settings.GH_APP_SLUG:
            continue
        if account["type"] == "User":
            if account["id"] != me["id"]:
                continue
        elif account["type"] == "Organization":
            try:
                membership = _request("GET", API + "/user/memberships/orgs/" + owner, token)
            except GitHubError:
                continue
            if membership.get("role") != "admin" or membership.get("state") != "active":
                continue
        else:
            continue
        choices[str(item["id"])] = owner
    return choices


def inspect_repository(name, token):
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", name) or name.split("/")[1] in {".", ".."}:
        raise GitHubError("Enter a GitHub repository as owner/repository.")
    repo = _request("GET", API + "/repos/" + name, token)
    branch = repo.get("default_branch")
    if (
        repo.get("full_name", "").lower() != name.lower()
        or type(repo.get("id")) is not int
        or repo.get("archived")
        or repo.get("disabled")
        or not branch
        or len(branch) > 255
    ):
        raise GitHubError("Choose an active repository with a default branch.")
    sha = branch_sha(API + "/repos/" + name, branch, token)
    return {**repo, "head_sha": sha}


def branch_sha(base, branch, token):
    data = _request("GET", base + "/git/ref/heads/" + quote(branch, safe="/"), token)
    sha = data.get("object", {}).get("sha", "")
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise GitHubError("Could not read the branch. Check its first commit.")
    return sha


def check_push_access(repository, token):
    """Request the Git push advertisement without sending a pack or updating any ref."""
    if not settings.PERSONAL or not settings.EXTERNAL or not token:
        raise GitHubError("Publishing requires a fine-grained token for this repository.")
    try:
        with requests.get(
            f"https://github.com/{repository}.git/info/refs",
            params={"service": "git-receive-pack"},
            auth=("x-access-token", token),
            timeout=(4, 12),
            allow_redirects=False,
            stream=True,
        ) as response:
            if response.status_code in {401, 403, 404}:
                raise GitHubError(
                    "GitHub denied Git write access. Check the token owner, selected repository "
                    "and Contents read and write permission."
                )
            if response.status_code == 200 and response.headers.get("Content-Type", "").startswith(
                "application/x-git-receive-pack-advertisement"
            ):
                return
    except requests.RequestException:
        pass
    raise GitHubError("Could not verify Git push access. No changes saved.")


def can_publish(project):
    if not settings.PERSONAL or not project.github_repo_id:
        return True
    link = PersonalConnection.current()
    return bool(
        link
        and link.repository_id == project.github_repo_id
        and link.allow_publish
        and link.github_token
    )


def installation_token(org, repo_id=None, *, publish=False):
    if settings.PERSONAL:
        link = PersonalConnection.current()
        if (
            not link
            or not repo_id
            or link.repository_id != repo_id
            or not org.membership_set.filter(user_id=link.pk, role="ADMIN").exists()
        ):
            raise GitHubError("Reconnect this repository in Connections.")
        if publish and not (link.allow_publish and link.github_token):
            raise GitHubError("This repository is read-only.")
        return unseal(link.github_token) if link.github_token else ""
    if not configured() or not org.github_installation_id:
        raise GitHubError("This team needs its GitHub App configuration restored.")
    now = int(time.time())
    try:
        pem = Path(settings.GH_APP_PRIVATE_KEY_PATH).read_bytes()
        assertion = jwt.encode(
            {"iss": settings.GH_APP_CLIENT_ID, "iat": now - 60, "exp": now + 480},
            pem,
            algorithm="RS256",
        )
    except (OSError, ValueError, TypeError, jwt.PyJWTError):
        raise GitHubError("Cannot use the GitHub App signing key.") from None
    path = f"/app/installations/{org.github_installation_id}/access_tokens"
    grant = {"permissions": {"metadata": "read"}}
    if repo_id:
        grant = {"repository_ids": [repo_id], "permissions": {"contents": "read"}}
        if publish:
            grant["permissions"] = {"contents": "write", "pull_requests": "write"}
    result = _request("POST", API + path, assertion, json=grant)
    if not result.get("token"):
        raise GitHubError("Missing GitHub installation token.")
    return result["token"]


def repositories(org):
    if settings.PERSONAL:
        link = PersonalConnection.current()
        if (
            link
            and link.repository_id
            and org.membership_set.filter(user_id=link.pk, role="ADMIN").exists()
        ):
            return [
                *PRACTICE,
                {"id": link.repository_id, "name": link.repository, "branch": link.branch},
            ]
        return PRACTICE
    if not org.github_installation_id:
        return PRACTICE
    token = installation_token(org)
    return [
        {"id": item["id"], "name": item["full_name"], "branch": item["default_branch"]}
        for item in _pages("/installation/repositories", "repositories", token)
        if not item.get("archived") and not item.get("disabled")
    ]
