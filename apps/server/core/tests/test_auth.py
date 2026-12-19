from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from allauth.socialaccount.models import SocialAccount, SocialToken
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db import IntegrityError, transaction
from django.test import Client, TestCase

from ..models import ChatMessage, CodingSession, Membership, Organization, Project

ME = "/api/v1/auth/me"
LOGOUT = "/api/v1/auth/logout"


class LoginTests(TestCase):
    def test_anonymous(self):
        self.assertRedirects(self.client.get("/dashboard/"), "/accounts/login/?next=/dashboard/")
        self.assertEqual(self.client.get(ME).status_code, 401)

    def test_local_account_login_refresh_and_logout(self):
        browser = Client(enforce_csrf_checks=True)
        password = "River#Canoe82"

        def submit(path, **fields):
            browser.get(path)
            csrf = browser.cookies[settings.CSRF_COOKIE_NAME].value
            return browser.post(path, {**fields, "csrfmiddlewaretoken": csrf})

        signup = submit("/accounts/signup/", username="mira", password1=password, password2=password)
        self.assertRedirects(signup, "/dashboard/")
        self.assertEqual(browser.get("/dashboard/").context["page"]["nav"]["username"], "mira")
        self.assertEqual(browser.get("/auth/me").json(), browser.get(ME).json())
        self.assertTrue(browser.cookies[settings.SESSION_COOKIE_NAME]["httponly"])
        self.assertEqual(
            browser.get(ME).json(),
            {"id": get_user_model().objects.get().pk, "username": "mira", "providers": []},
        )
        self.assertEqual(Client().get(ME).status_code, 401)
        self.assertFalse(CodingSession.objects.exists())
        self.assertEqual(browser.get(LOGOUT).status_code, 405)
        self.assertEqual(browser.post(LOGOUT).status_code, 403)
        old_id = browser.session.session_key
        self.assertRedirects(submit(LOGOUT), "/accounts/login/")
        self.assertFalse(Session.objects.filter(pk=old_id).exists())
        self.assertEqual(browser.get(ME).status_code, 401)
        self.assertNotContains(
            submit("/accounts/login/", login="mira", password="wrong-secret"), "wrong-secret"
        )
        self.assertEqual(browser.get(ME).status_code, 401)
        submit("/accounts/login/", login="mira", password=password)
        self.assertEqual(browser.get(ME).status_code, 200)

    def test_empty_board_uses_current_membership(self):
        user = get_user_model().objects.create_user(username="mira")
        self.client.force_login(user)
        self.assertFalse(self.client.get("/dashboard/").context["page"]["data"]["has_team"])
        team = Organization.objects.create(name="Cart", slug="cart")
        Membership.objects.create(user=user, organization=team)
        self.assertTrue(self.client.get("/dashboard/").context["page"]["data"]["has_team"])


class SchemaTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="mira")
        self.team = Organization.objects.create(name="Shop", slug="shop")
        self.project = Project.objects.create(organization=self.team, name="Web", repository="shop/web")

    def test_membership_and_repository_uniqueness(self):
        Membership.objects.create(organization=self.team, user=self.user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Membership.objects.create(organization=self.team, user=self.user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Project.objects.create(organization=self.team, name="Again", repository="shop/web")
        other = Organization.objects.create(name="Pilot", slug="pilot")
        Project.objects.create(organization=other, name="Pilot", repository="shop/web")
        self.assertEqual(Project.objects.count(), 2)

    def test_work_survives_sign_out(self):
        self.client.force_login(self.user)
        job = CodingSession.objects.create(user=self.user, project=self.project, branch_name="lab/cart")
        ChatMessage.objects.create(session=job, role="USER", content="Fix the cart")
        self.client.post(LOGOUT)
        self.assertEqual(job.messages.get().content, "Fix the cart")
        self.assertEqual(self.client.get(ME).status_code, 401)


class OAuthTests(TestCase):
    def start(self, provider):
        if provider not in settings.SOCIALACCOUNT_PROVIDERS:
            self.skipTest("Run with --settings=apps.server.test_settings for simulated OAuth.")
        response = self.client.post(f"/accounts/{provider}/login/")
        self.assertEqual(response.status_code, 302)
        query = parse_qs(urlsplit(response.url).query)
        self.assertNotIn("repo", query["scope"][0].split())
        self.assertEqual(query["code_challenge_method"], ["S256"])
        return query["state"][0]

    def check_provider(self, provider, profile):
        state = self.start(provider)
        token = {"access_token": "mock-access", "token_type": "Bearer"}
        responses = [
            Mock(status_code=200, ok=True, **{"json.return_value": value})
            for value in [token, profile, []]
        ]
        responses[0].headers = {"content-type": "application/json"}
        with patch("requests.sessions.Session.request", side_effect=responses):
            response = self.client.get(
                f"/accounts/{provider}/login/callback/", {"code": "mock-code", "state": state}
            )
        self.assertRedirects(response, "/dashboard/")
        self.assertTrue(self.client.cookies[settings.SESSION_COOKIE_NAME]["httponly"])
        self.assertEqual(self.client.get("/auth/me").json(), self.client.get(ME).json())
        self.assertEqual(self.client.get(ME).json()["providers"], [provider])
        self.assertEqual(SocialAccount.objects.get().provider, provider)
        self.assertFalse(SocialToken.objects.exists())

    def test_github(self):
        self.check_provider("github", {"id": 42, "login": "mira", "email": "mira@example.org"})

    def test_google(self):
        self.check_provider("google", {"sub": "42", "email": "mira@example.org", "email_verified": True})

    def test_wrong_state_cannot_sign_in(self):
        self.start("github")
        with patch("requests.sessions.Session.request") as outbound:
            self.client.get("/accounts/github/login/callback/", {"code": "fake", "state": "wrong"})
            outbound.assert_not_called()
        self.assertEqual(self.client.get(ME).status_code, 401)
