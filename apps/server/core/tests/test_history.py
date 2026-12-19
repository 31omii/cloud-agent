from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from ..models import (
    ChatMessage,
    CodingSession,
    Membership,
    Organization,
    Project,
    Review,
)


class HistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner, cls.peer, cls.other = [
            get_user_model().objects.create_user(username=name) for name in ("mira", "ravi", "visitor")
        ]
        cls.org = Organization.objects.create(name="Fieldwork", slug="field")
        cls.another = Organization.objects.create(name="Elsewhere", slug="else")
        Membership.objects.create(user=cls.owner, organization=cls.org, role="ADMIN")
        cls.member = Membership.objects.create(user=cls.peer, organization=cls.org)
        Membership.objects.create(user=cls.other, organization=cls.another, role="ADMIN")
        cls.project = Project.objects.create(
            organization=cls.org, name="Store", repository="practice/shop"
        )
        external = Project.objects.create(
            organization=cls.another, name="Secret project", repository="other/docs"
        )
        cls.done = cls.job(cls.project, cls.owner, "Empty basket", "COMMITTED_TO_MAIN")
        cls.done.messages.create(role="USER", content="private task")
        cls.done.messages.create(
            role="SYSTEM",
            content="Running a check · passed",
            metadata={"tool": "run_check", "suite": "heading", "unused": "private argument"},
        )
        cls.review = Review.objects.create(
            session=cls.done,
            pr_number=17,
            suite="heading",
            passed=True,
            checked_at=timezone.now(),
            patch="private patch",
            merged_at=timezone.now(),
            merge_sha="d" * 40,
        )
        cls.discard = cls.job(cls.project, cls.peer, "Change logo", "DISCARDED")
        cls.outside = cls.job(external, cls.other, "Confidential", "PR_CREATED")
        cls.team = reverse("team_history", args=[cls.org.pk])
        cls.activity = reverse("activity_detail", args=[cls.org.pk, cls.done.pk])
        cls.api = reverse("team_records", args=[cls.org.pk])
        cls.personal = reverse("session_records")
        cls.search = reverse("workspace_search")
        cls.session = reverse("session", args=[cls.done.pk])
        cls.delete = reverse("session_delete", args=[cls.done.pk])

    @staticmethod
    def job(project, user, title, outcome):
        return CodingSession.objects.create(
            user=user,
            project=project,
            title=title,
            status="COMPLETED",
            branch_name="cloud-agent/" + uuid4().hex,
            outcome=outcome,
            ended_at=timezone.now(),
            base_commit="a" * 40,
            commit_sha="b" * 40 if outcome == "COMMITTED_TO_MAIN" else "",
            detail="private detail",
            cost_usd="1.234567",
            tokens_in=34,
            agent_draft="private draft",
        )

    def setUp(self):
        self.client.force_login(self.owner)

    def test_search_by_merge_commit_preserves_published_commit(self):
        result = self.client.get(self.personal, {"q": "dddddddd"}).json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["sessions"][0]["commit"], "b" * 40)
        self.assertEqual(result["sessions"][0]["merge_commit"], "d" * 40)
        self.assertContains(self.client.get(self.session), "d" * 40)

    def test_personal_team_and_api_isolation(self):
        personal = self.client.get(reverse("history"))
        self.assertContains(personal, "Empty basket")
        self.assertNotContains(personal, "Change logo")
        self.assertContains(self.client.get(self.team), "Change logo")
        self.assertEqual(self.client.get(self.personal).json()["total"], 1)
        team = self.client.get(self.api)
        self.assertEqual(team.json()["total"], 2)
        self.assertNotContains(team, "Confidential")
        summary = next(s for s in team.json()["sessions"] if s["pr_number"] == 17)
        self.assertTrue(summary["check"]["passed"])
        self.assertIn("no-store", team.headers["Cache-Control"])
        self.assertEqual(
            self.client.get(reverse("activity_detail", args=[self.org.pk, self.outside.pk])).status_code,
            404,
        )

    def test_member_summary_never_contains_owner_data(self):
        self.client.force_login(self.peer)
        for url in (self.api, self.team, self.activity):
            result = self.client.get(url)
            self.assertContains(result, "Empty basket")
            for secret in ("private ", "1.234567", "View review", "Delete record", "Stop session"):
                self.assertNotContains(result, secret)
        shared = self.client.get(self.activity, headers={"X-Cloud-Page": "1"}).json()["data"]
        self.assertEqual(shared["row"]["outcome"], "COMMITTED_TO_MAIN")
        self.assertTrue(
            {"entries", "detail", "cost", "tokens_in", "tokens_out", "attempted"}.isdisjoint(shared)
        )
        for url in (self.session, reverse("review", args=[self.done.pk])):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(self.delete, {"confirm": "DELETE"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("session_stop", args=[self.done.pk])).status_code, 404)
        self.assertFalse(self.client.get(self.search, {"q": "Empty basket"}).json()["matches"])

    def test_revocation_and_outsider(self):
        self.member.delete()
        for user in (self.peer, self.other):
            self.client.force_login(user)
            for url in (self.team, self.api, self.activity):
                self.assertEqual(self.client.get(url).status_code, 404)
            self.assertFalse(self.client.get(self.search, {"q": "Fieldwork"}).json()["matches"])
        self.client.force_login(self.peer)
        self.assertEqual(self.client.get(self.personal).json()["total"], 0)
        self.assertEqual(self.client.get(reverse("session", args=[self.discard.pk])).status_code, 404)

    def test_login_and_methods(self):
        anonymous = Client()
        for url in (self.personal, self.api, self.search):
            self.assertEqual(anonymous.get(url).status_code, 401)
            self.assertEqual(self.client.post(url).status_code, 405)
        self.assertEqual(anonymous.get(self.team).status_code, 302)
        self.assertEqual(self.client.get(self.delete).status_code, 405)

    def test_search_matches_only_approved_fields(self):
        for term in (
            "EMPTY",
            "Fieldwork",
            "store",
            "practice/shop",
            self.done.branch_name,
            "bbbbbb",
            "#17",
            "mira",
            str(self.done.pk),
        ):
            matches = self.client.get(self.search, {"q": term}).json()["matches"]
            self.assertEqual(matches[0]["url"], self.session, term)
        for term in ("private", "Confidential", "Secret project", "other/docs"):
            self.assertEqual(self.client.get(self.search, {"q": term}).json()["matches"], [])
        self.assertEqual(self.client.get(self.api, {"q": "ravi"}).json()["total"], 1)

    def test_combined_filters_and_unknown_values(self):
        params = {
            "member": self.peer.pk,
            "status": "COMPLETED",
            "project": self.project.pk,
            "outcome": "DISCARDED",
            "days": "7",
            "q": "logo",
        }
        self.assertEqual(self.client.get(self.api, params).json()["total"], 1)
        self.assertEqual(self.client.get(self.api, {**params, "outcome": "none"}).json()["total"], 0)
        for key in ("project", "status", "outcome", "days", "member"):
            result = self.client.get(self.api, {key: "invalid"}).json()
            self.assertEqual(result["total"], 0)
            self.assertIn(key, result["errors"])
        items = self.client.get(self.team, {"project": self.outside.project_id}).context["page"]["data"][
            "form"
        ]["items"]
        self.assertTrue(next(f["errors"] for f in items if f["name"] == "project"))

    def test_activity_and_blank_outcomes(self):
        then = timezone.now() - timedelta(days=60)
        CodingSession.objects.filter(pk=self.discard.pk).update(
            created_at=then, ended_at=then, status="TIMED_OUT", outcome=""
        )
        self.assertEqual(self.client.get(self.api, {"days": "30"}).json()["total"], 1)
        self.discard.messages.create(role="SYSTEM", content="A late entry")
        self.assertEqual(self.client.get(self.api, {"days": "1", "outcome": "none"}).json()["total"], 1)
        self.assertEqual(self.client.get(self.api).json()["sessions"][0]["title"], "Change logo")
        self.assertContains(
            self.client.get(reverse("activity_detail", args=[self.org.pk, self.discard.pk])),
            "TIMED_OUT",
        )

    def test_pagination_beyond_board_and_constant_query_count(self):
        with CaptureQueriesContext(connection) as first:
            self.client.get(reverse("history"))
        batch = [
            CodingSession(
                project=self.project, user=self.owner, branch_name=f"branch/{i}", title=f"Extra job {i}"
            )
            for i in range(105)
        ]
        CodingSession.objects.bulk_create(batch)
        self.assertEqual(self.client.get(self.personal, {"page": "999"}).json()["page"], 6)
        with CaptureQueriesContext(connection) as many:
            response = self.client.get(reverse("history"), {"q": "Extra job", "page": 2})
        self.assertLessEqual(len(many), len(first) + 2)
        data = response.context["page"]["data"]
        self.assertEqual((data["rows"]["page"], data["rows"]["pages"]), (2, 6))
        self.assertEqual(
            next(f["value"] for f in data["form"]["items"] if f["name"] == "q"), "Extra job"
        )
        self.assertContains(self.client.get(self.search, {"q": "Empty basket"}), "Empty basket")

    def test_report_and_tool_filter(self):
        report = self.client.get(self.session)
        for value in (
            "private task",
            "COMMITTED_TO_MAIN",
            "1.234567",
            "Page heading",
            '"pr_number": 17',
            "private detail",
        ):
            self.assertContains(report, value)
        self.assertNotContains(report, "private patch")
        self.assertNotContains(report, "private argument")
        self.assertEqual(report.context["page"]["screen"], "report")
        tools = self.client.get(self.session, {"tools": 1})
        self.assertContains(tools, "run_check")
        self.assertNotContains(tools, "private task")
        self.assertEqual(tools.context["page"]["data"]["entries"][0]["position"], 2)

    def test_all_older_events_and_escaped_content(self):
        for i in range(105):
            self.done.messages.create(role="ASSISTANT", content=f"<em>note {i}</em>")
        self.assertContains(self.client.get(self.session), "private task")
        self.assertContains(
            self.client.get(self.session, {"page": 3}), r"\u003Cem\u003Enote 104\u003C/em\u003E"
        )

    def test_delete_requires_owner_confirmation_and_csrf(self):
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.owner)
        self.assertEqual(browser.post(self.delete, {"confirm": "DELETE"}).status_code, 403)
        self.client.post(self.delete, {"confirm": "wrong"})
        self.assertTrue(Review.objects.filter(session=self.done).exists())
        self.assertRedirects(self.client.post(self.delete, {"confirm": "DELETE"}), reverse("history"))
        self.assertFalse(Review.objects.filter(session=self.done).exists())
        self.assertFalse(ChatMessage.objects.filter(session=self.done).exists())
        self.assertEqual(self.client.get(self.activity).status_code, 404)
        self.assertEqual(self.client.get(self.api).json()["total"], 1)

    def test_delete_blocked_for_active_cleanup_and_review(self):
        for state in ("STARTING", "RUNNING", "STOPPING"):
            CodingSession.objects.filter(pk=self.done.pk).update(status=state)
            self.client.post(self.delete, {"confirm": "DELETE"})
            self.assertTrue(CodingSession.objects.filter(pk=self.done.pk).exists())
        CodingSession.objects.filter(pk=self.done.pk).update(
            status="COMPLETED", sandbox_id="not-cleaned"
        )
        self.client.post(self.delete, {"confirm": "DELETE"})
        CodingSession.objects.filter(pk=self.done.pk).update(sandbox_id="")
        Review.objects.filter(session=self.done).update(job="merge")
        self.client.post(self.delete, {"confirm": "DELETE"})
        self.assertTrue(CodingSession.objects.filter(pk=self.done.pk).exists())
