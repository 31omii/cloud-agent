from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import Client, TransactionTestCase
from django.urls import reverse

from .. import review, worker
from ..models import CodingSession, Membership, Organization, Project, Review


def race(operation):
    """Use independent database connections and start both requests together."""
    ready = Barrier(2)

    def run():
        try:
            ready.wait(timeout=10)
            return operation()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(run) for _ in range(2)]
        return [task.result(timeout=30) for task in tasks]


class ConcurrentSessions(TransactionTestCase):
    def test_only_one_unconfirmed_launch_and_one_claim(self):
        user = get_user_model().objects.create_user(username="demo")
        team = Organization.objects.create(name="Cart", slug="cart")
        Membership.objects.create(user=user, organization=team)
        item = Project.objects.create(
            name="Web",
            repository="practice/shop",
            organization=team,
            template_id="practice/shop:v1",
            template_status="READY",
        )
        client = Client()
        client.force_login(user)

        def submit():
            tab = Client()
            tab.cookies.update(client.cookies)
            return tab.post(
                reverse("session_new"),
                {"project": item.pk, "request_id": uuid4(), "title": "Check cart"},
            ).status_code

        self.assertCountEqual(race(submit), [302, 200])
        self.assertEqual(CodingSession.objects.count(), 1)
        self.assertCountEqual(race(lambda: bool(worker.claim(False))), [True, False])
        self.assertIsNotNone(CodingSession.objects.get().lease)

    def test_two_review_workers_claim_only_once(self):
        from unittest.mock import patch

        user = get_user_model().objects.create_user(username="owner")
        team = Organization.objects.create(name="Shop", slug="shop")
        item = Project.objects.create(name="Shop", repository="practice/shop", organization=team)
        session = CodingSession.objects.create(project=item, user=user, branch_name="practice")
        Review.objects.create(session=session, job="publish")
        with patch.object(review, "execute") as execute:
            self.assertCountEqual(race(review.tick), [True, False])
            execute.assert_called_once()
