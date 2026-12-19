from datetime import timedelta
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from allauth.account.models import EmailAddress
from cryptography.fernet import Fernet, InvalidToken
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .. import github, teams, vault
from ..models import Invite, Membership, Organization, PersonalKey, Project

PROJECT = {
    "name": "Storefront",
    "repository": "practice/shop",
    "dev_server_port": "3000",
    "budget_usd": "5",
    "max_minutes": "60",
    "startup_commands": "npm ci\nnpm test",
}


def url(view, *args):
    return reverse(view, args=args)


@override_settings(CLOUD_AGENT_VAULT_KEY=Fernet.generate_key())
class TeamTests(TestCase):
    def setUp(self):
        self.owner, self.mira, self.lee = [
            get_user_model().objects.create_user(username=name) for name in ("dev", "mira", "lee")
        ]
        self.client.force_login(self.owner)
        self.client.post(url("team_new"), {"name": "Shop", "slug": "shop"})
        self.org = Organization.objects.get()
        self.team = url("team", self.org.id)
        self.new = url("project_new", self.org.id)

    def test_shared_settings_reject_saved_and_recognizable_credentials_before_echo(self):
        canary = "canary-for-shared-settings"
        self.client.post(url("personal_key"), {"key": canary})
        for field in (
            "name",
            "instructions",
            "install_commands",
            "migration_commands",
            "startup_commands",
            "allowed_file_patterns",
        ):
            with self.subTest(field=field):
                response = self.client.post(self.new, {**PROJECT, field: canary}, follow=True)
                self.assertNotContains(response, canary)
                self.assertFalse(Project.objects.exists())
        key = "e2b_" + "a" * 24
        response = self.client.post(
            url("team_edit", self.org.pk), {"name": key, "slug": "invalid slug"}, follow=True
        )
        self.assertNotContains(response, key)
        self.org.refresh_from_db()
        self.assertEqual(self.org.name, "Shop")

    def test_create_rename_delete(self):
        self.assertEqual(Membership.objects.get().role, "ADMIN")
        self.assertIn("invites", self.client.get(self.team).context["page"]["data"])
        self.client.post(url("team_edit", self.org.id), {"name": "Market", "slug": "market"})
        self.org.refresh_from_db()
        self.assertEqual(self.org.name, "Market")
        self.client.post(url("team_delete", self.org.id), {"confirm": "shop"})
        self.assertTrue(Organization.objects.exists())
        self.client.post(url("team_delete", self.org.id), {"confirm": "market"})
        self.assertFalse(Organization.objects.exists())

    def test_last_admin_guard_and_promotion(self):
        admin = url("member", self.org.pk, Membership.objects.get().pk)
        for role in ("MEMBER", "REMOVE"):
            self.client.post(admin, {"role": role})
            self.assertEqual(Membership.objects.get().role, "ADMIN")
        m = Membership.objects.create(organization=self.org, user=self.mira)
        self.client.post(url("member", self.org.pk, m.pk), {"role": "ADMIN"})
        self.client.post(admin, {"role": "REMOVE"})
        self.assertEqual(Membership.objects.get().user, self.mira)
        self.assertEqual(self.client.get(self.team).status_code, 404)

    def test_invitation_once(self):
        response = self.client.post(url("invite", self.org.pk), {"role": "MEMBER"})
        code = response.context["page"]["data"]["code"]
        self.assertNotEqual(Invite.objects.get().token_digest, code)
        self.assertNotContains(self.client.get(self.team), code)
        self.client.force_login(self.mira)
        self.assertRedirects(self.client.post(url("join"), {"code": code}), self.team)
        self.client.force_login(self.lee)
        self.client.post(url("join"), {"code": code})
        self.assertEqual(self.client.get(self.team).status_code, 404)

    def test_expired_and_revoked_codes(self):
        expired = teams.issue_invite(self.org, "MEMBER", "")
        Invite.objects.update(expires_at=timezone.now() - timedelta(hours=1))
        revoked = teams.issue_invite(self.org, "MEMBER", "")
        row = Invite.objects.get(token_digest=teams.digest(revoked))
        self.client.post(url("revoke", self.org.pk, row.pk))
        self.client.force_login(self.mira)
        for code in (expired, revoked, "bad-code"):
            self.client.post(url("join"), {"code": code})
            self.assertEqual(self.client.get(self.team).status_code, 404)

    def test_verified_email(self):
        code = teams.issue_invite(self.org, "MEMBER", "mira@example.org")
        email = EmailAddress.objects.create(user=self.mira, email="mira@example.org", verified=False)
        self.client.force_login(self.mira)
        self.client.post(url("join"), {"code": code})
        self.assertEqual(self.client.get(self.team).status_code, 404)
        email.verified = True
        email.save()
        self.assertRedirects(self.client.post(url("join"), {"code": code}), self.team)

    def test_project_crud_and_validation(self):
        self.assertTrue(self.client.get(url("repos", self.org.pk)).json()["practice"])
        for bad in ({"repository": "private/other"}, {"dev_server_port": "66000"}, {"budget_usd": "0"}):
            self.client.post(self.new, PROJECT | bad)
            self.assertFalse(Project.objects.exists())
        self.client.post(self.new, PROJECT)
        p = Project.objects.get()
        self.assertEqual(p.startup_commands, ["npm ci", "npm test"])
        self.assertContains(self.client.post(self.new, PROJECT), "already has a project")
        self.assertEqual(Project.objects.count(), 1)
        edit = url("project_edit", self.org.pk, p.pk)
        self.assertContains(self.client.get(edit), "npm ci")
        self.client.post(edit, PROJECT | {"name": "Updated", "repository": "practice/docs"})
        p.refresh_from_db()
        self.assertEqual((p.name, p.repository), ("Updated", "practice/shop"))
        self.client.post(url("project_delete", self.org.pk, p.pk), {"confirm": "Updated"})
        self.assertFalse(Project.objects.exists())

    def test_member_and_outsider_boundaries(self):
        self.client.post(self.new, PROJECT)
        p = Project.objects.get()
        page = url("project", self.org.pk, p.pk)
        Membership.objects.create(organization=self.org, user=self.mira)
        self.client.force_login(self.mira)
        self.assertContains(self.client.get(page), "Storefront")
        self.assertNotIn("invites", self.client.get(self.team).context["page"]["data"])
        for route in (
            self.new,
            url("team_delete", self.org.pk),
            url("invite", self.org.pk),
            url("project_edit", self.org.pk, p.pk),
            url("environment", self.org.pk, p.pk),
            url("connect", self.org.pk),
            url("project_delete", self.org.pk, p.pk),
        ):
            self.assertEqual(self.client.post(route, PROJECT).status_code, 403, route)
        self.assertEqual(self.client.get(url("repos", self.org.pk)).status_code, 403)
        self.client.force_login(self.lee)
        for route in (page, self.team, url("projects", self.org.pk)):
            self.assertEqual(self.client.get(route).status_code, 404)
        self.assertEqual(self.client.get(url("my_teams")).json(), {"teams": []})
        self.client.post(url("team_new"), {"name": "Other", "slug": "other"})
        other = Organization.objects.get(slug="other")
        self.assertEqual(self.client.get(url("project", other.pk, p.pk)).status_code, 404)

    def test_personal_key_private_and_replaced(self):
        page = url("personal_key")
        self.client.post(page, {"key": "practice-only-123"})
        self.client.post(page, {"key": "new-practice-only"})
        key = PersonalKey.objects.get()
        self.assertNotIn(b"practice", key.ciphertext)
        self.assertEqual(vault.unseal(key.ciphertext), "new-practice-only")
        with self.assertRaises(InvalidToken):
            vault.unseal(bytes(key.ciphertext)[:-5])
        self.assertNotContains(self.client.get(page), "new-practice-only")
        self.assertEqual(self.client.get(url("key_status")).json(), {"configured": True})
        self.client.force_login(self.mira)
        self.assertEqual(self.client.get(url("key_status")).json(), {"configured": False})
        self.client.post(page, {"action": "clear"})
        self.assertTrue(PersonalKey.objects.exists())
        self.client.force_login(self.owner)
        self.client.post(page, {"action": "clear"})
        self.assertFalse(PersonalKey.objects.exists())

    def test_environment_has_no_read_endpoint(self):
        self.client.post(self.new, PROJECT)
        p = Project.objects.get()
        route = url("environment", self.org.pk, p.pk)
        self.client.post(route, {"env": "MODE=private-test"})
        self.client.post(route, {"env": "BAD NAME=invalid"})
        p.refresh_from_db()
        self.assertNotIn(b"private-test", p.encrypted_env)
        self.assertEqual(vault.unseal(p.encrypted_env), "MODE=private-test")
        self.assertNotContains(self.client.get(url("project", self.org.pk, p.pk)), "private-test")
        self.assertNotContains(self.client.get(url("projects", self.org.pk)), "encrypted_env")
        self.client.post(route, {"action": "clear"})
        p.refresh_from_db()
        self.assertFalse(p.encrypted_env)

    def test_unauthenticated_and_csrf(self):
        browser = Client(enforce_csrf_checks=True)
        self.assertEqual(browser.get(url("my_teams")).status_code, 401)
        browser.force_login(self.owner)
        self.assertEqual(browser.post(self.new, PROJECT).status_code, 403)
        self.assertEqual(browser.get(url("invite", self.org.pk)).status_code, 405)


@override_settings(
    GH_APP_SLUG="practice",
    GH_APP_CLIENT_ID="client",
    GH_APP_CLIENT_SECRET="test",
    GH_APP_PRIVATE_KEY_PATH="test-only",
)
class GitHubTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user(username="owner"))
        self.client.post(url("team_new"), {"name": "Shop", "slug": "shop"})
        self.org = Organization.objects.get()
        self.connect = url("connect", self.org.pk)

    def begin(self):
        response = self.client.post(self.connect, {"action": "authorize"})
        query = parse_qs(urlsplit(response.url).query)
        self.assertEqual(query["code_challenge_method"], ["S256"])
        return query["state"][0]

    @patch("apps.server.core.github._request")
    def test_wrong_state_does_not_exchange(self, outbound):
        self.begin()
        self.client.get(url("github_callback"), {"state": "wrong", "code": "invalid"})
        outbound.assert_not_called()

    @patch("apps.server.core.github._request")
    def test_owner_binding_and_tampered_selection(self, outbound):
        state = self.begin()
        outbound.side_effect = [
            {"access_token": "fixture"},
            {"id": 3},
            {
                "installations": [
                    {
                        "id": 88,
                        "app_slug": "practice",
                        "account": {"type": "User", "id": 3, "login": "dev"},
                    },
                    {
                        "id": 99,
                        "app_slug": "practice",
                        "account": {"type": "Organization", "login": "other"},
                    },
                ]
            },
            {"role": "member", "state": "active"},
        ]
        self.client.get(url("github_callback"), {"state": state, "code": "fixture"})
        self.client.post(self.connect, {"installation": "99"})
        self.org.refresh_from_db()
        self.assertIsNone(self.org.github_installation_id)
        self.client.post(self.connect, {"installation": "88"})
        self.org.refresh_from_db()
        self.assertEqual(self.org.github_account, "dev")
        self.assertNotIn("installation_choices", self.client.session)

    @patch("apps.server.core.github.Path.read_bytes", return_value=b"fixture")
    @patch("apps.server.core.github.jwt.encode", return_value="assertion")
    @patch("apps.server.core.github.requests.request")
    def test_repository_pagination_and_access_revoked(self, outbound, encode, read):
        self.org.github_installation_id = 88
        self.org.save()
        rows = [{"id": i, "full_name": f"dev/repo{i}", "default_branch": "trunk"} for i in range(101)]
        outbound.side_effect = [
            Mock(status_code=200, **{"json.return_value": body})
            for body in [
                {"token": "temporary"},
                {"repositories": rows[:100]},
                {"repositories": rows[100:]},
            ]
        ] + [Mock(status_code=403)]
        result = github.repositories(self.org)
        self.assertEqual(result[-1]["name"], "dev/repo100")
        self.assertEqual(outbound.call_args.kwargs["params"]["page"], 2)
        self.assertEqual(self.client.get(url("repos", self.org.pk)).status_code, 502)

    @patch("apps.server.core.github.repositories")
    def test_recheck_on_submission(self, catalog):
        self.org.github_installation_id = 88
        self.org.save()
        entry = {"id": 2, "name": "dev/live", "branch": "trunk"}
        catalog.side_effect = [[entry], [], [entry]]
        new = url("project_new", self.org.pk)
        self.assertContains(self.client.get(new), "dev/live")
        self.client.post(new, PROJECT | {"repository": "dev/live"})
        self.assertFalse(Project.objects.exists())
        self.client.post(new, PROJECT | {"repository": "dev/live"})
        self.assertEqual(Project.objects.get().github_repo_id, 2)
        self.client.post(self.connect, {"action": "disconnect"})
        self.org.refresh_from_db()
        self.assertEqual(self.org.github_installation_id, 88)
