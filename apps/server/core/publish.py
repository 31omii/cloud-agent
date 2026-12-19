import re

from . import github, worker
from .changes import ReviewError, git


class Remote:
    def __init__(self, review):
        self.review = review
        self.row = row = review.session
        project = row.project
        self.ref = "refs/heads/" + row.branch_name
        self.base = project.default_branch
        self.token = None
        if row.branch_name != f"cloud-agent/{row.pk.hex}" or self.base == row.branch_name:
            raise ReviewError("The session branch is invalid.")
        if project.github_repo_id:
            self.token = github.installation_token(
                project.organization, project.github_repo_id, publish=True
            )
            self.api = github.API + "/repos/" + project.repository
            repo = github._request("GET", self.api, self.token)
            if (
                repo["id"] != project.github_repo_id
                or repo["full_name"] != project.repository
                or repo["default_branch"] != self.base
            ):
                raise ReviewError("The repository or default branch changed. Check project setup.")
            self.url = f"https://github.com/{project.repository}.git"
        else:
            self.local = worker.workspace(row.pk).parent / "published" / (row.pk.hex + ".git")
            if self.local.resolve() != self.local or self.base != "main":
                raise ReviewError("Invalid practice destination.")
            self.url = str(self.local)

    def push(self, folder, authorize):
        sha = self.review.candidate
        if not self.token and not self.local.exists():
            self.local.mkdir(parents=True)
            git(self.local, "init", "-q", "--bare", "-b", "main")
            git(folder, "push", "-q", self.url, self.row.base_commit + ":refs/heads/main")
        options = ("-c", "http.followRedirects=false")
        current = git(folder, *options, "ls-remote", self.url, self.ref, auth=self.token)
        if current and current.strip() != f"{sha}\t{self.ref}":
            raise ReviewError("Another commit owns this branch. No branch was overwritten.")
        target = "refs/heads/" + self.base
        base = git(folder, *options, "ls-remote", self.url, target, auth=self.token)
        if base.strip() != f"{self.row.base_commit}\t{target}":
            raise ReviewError(
                "The target branch moved. Start a new session to review against the latest commit."
            )
        if current:
            return
        authorize()
        # An explicitly empty expected value means create only, even in a race.
        git(
            folder,
            *options,
            "push",
            "-q",
            "--force-with-lease=" + self.ref + ":",
            self.url,
            f"{sha}:{self.ref}",
            auth=self.token,
        )

    def verify_pr(self, pr):
        project = self.row.project
        if (
            pr["head"]["sha"] != self.review.candidate
            or pr["head"]["ref"] != self.row.branch_name
            or pr["head"]["repo"]["id"] != project.github_repo_id
            or pr["base"]["repo"]["id"] != project.github_repo_id
            or pr["base"]["ref"] != self.base
        ):
            raise ReviewError("The pull request no longer matches this review.")

    def open_pr(self, authorize):
        if not self.token:
            return 1, ""
        project = self.row.project
        url = self.api + "/pulls"
        head = self.row.branch_name
        params = {
            "state": "all",
            "head": project.repository.split("/")[0] + ":" + head,
            "base": self.base,
        }
        matches = github._request("GET", url, self.token, listing=True, params=params)
        if len(matches) > 1:
            raise ReviewError("Multiple pull requests match. Check GitHub before continuing.")
        if matches:
            pr = matches[0]
        else:
            authorize()
            pr = github._request(
                "POST",
                url,
                self.token,
                json={
                    "title": f"Reviewed changes · {self.row.pk.hex[:12]}",
                    "body": (
                        f"Reviewed against `{self.row.base_commit}`.\n\n"
                        f"Checked commit: `{self.review.candidate}`\n\n"
                        f"Passing check: `{self.review.suite}`"
                    ),
                    "head": head,
                    "base": self.base,
                },
            )
        self.verify_pr(pr)
        if pr["state"] != "open":
            raise ReviewError("This pull request is already closed. Check its status on GitHub.")
        number = int(pr["number"])
        return number, f"https://github.com/{project.repository}/pull/{number}"

    def merge(self, authorize):
        row = self.row
        if not self.token:
            if git(self.local, "rev-parse", self.ref).strip() != row.commit_sha:
                raise ReviewError("The practice branch changed.")
            if git(self.local, "rev-parse", "refs/heads/main").strip() != row.commit_sha:
                authorize()
                git(self.local, "update-ref", "refs/heads/main", row.commit_sha, row.base_commit)
            return row.commit_sha
        url = f"{self.api}/pulls/{self.review.pr_number}"
        pr = github._request("GET", url, self.token)
        self.verify_pr(pr)
        if pr["merged"]:
            # A previous merge may have succeeded before the worker saved its response.
            sha = pr.get("merge_commit_sha")
        else:
            if pr["state"] != "open" or pr["base"]["sha"] != row.base_commit:
                raise ReviewError("The PR closed or the base moved. Review it on GitHub.")
            authorize()
            result = github._request("PUT", url + "/merge", self.token, json={"sha": row.commit_sha})
            sha = result.get("sha") if result.get("merged") is True else None
        if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha):
            raise ReviewError("Missing merge confirmation. Check the pull request on GitHub.")
        return sha
