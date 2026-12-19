import json
import logging
from datetime import timedelta
from time import monotonic, time

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.db.models import Avg, Count, F, Sum
from django.http import Http404, HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import CodingSession, RateWindow, Review, WorkerPulse

logger = logging.getLogger("cloud_agent.audit")
ASSETS = {".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml", ".woff2": "font/woff2"}
CSP = (
    "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
    "script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "frame-src 'self' about:; connect-src 'self' {socket}://{host}"
)


def signup_open():
    return settings.OPEN_SIGNUP or (
        settings.MODE in {"local", "personal"} and not get_user_model().objects.exists()
    )


class Accounts(DefaultAccountAdapter):
    def is_open_for_signup(self, request):
        return signup_open()

    @transaction.atomic
    def save_user(self, request, user, form, commit=True):
        # Local SQLite uses IMMEDIATE transactions, including for simultaneous first signups.
        if not signup_open():
            raise ImmediateHttpResponse(HttpResponse("Registration closed.", status=403))
        return super().save_user(request, user, form, commit)


class SocialAccounts(DefaultSocialAccountAdapter):
    def is_open_for_signup(self, request, sociallogin):
        return settings.EXTERNAL and settings.OPEN_SIGNUP


def digest(value):
    return salted_hmac("cloud-agent.ops", str(value), algorithm="sha256").hexdigest()


def audit(event, actor=None, **facts):
    # Callers supply constants and numeric values. Never pass request or provider payloads.
    logger.info(
        json.dumps(
            {
                "timestamp": timezone.now().isoformat(),
                "event": event,
                "actor": digest(actor)[:16] if actor else None,
                **facts,
            }
        )
    )


def admit(subject, group, limit):
    minute = int(time() // 60)
    bucket = digest(f"{group}:{subject}:{minute}")
    RateWindow.objects.get_or_create(bucket=bucket, defaults={"minute": minute})
    return RateWindow.objects.filter(pk=bucket, count__lt=limit).update(count=F("count") + 1)


class Guard:
    def __init__(self, get_response):
        self.get_response = get_response

    def process_view(self, request, view_func, view_args, view_kwargs):
        route = request.resolver_match.url_name
        subject = (
            f"user:{request.user.pk}"
            if request.user.is_authenticated
            else request.META.get("REMOTE_ADDR", "")
        )
        if request.method == "POST" and route not in {"session_stop", "account_logout", "logout"}:
            group, limit = "write", settings.MAX_WRITES
        elif route in {
            "workspace_search",
            "history",
            "team_history",
            "session_records",
            "team_records",
        }:
            group, limit = "search", settings.MAX_SEARCHES
        else:
            return None
        if not admit(subject, group, limit):
            response = HttpResponse("Request limit reached. Retry next minute.", status=429)
            response["Retry-After"] = str(60 - int(time()) % 60)
            return response

    def __call__(self, request):
        start = monotonic()
        host = request.get_host()
        response = self.get_response(request)
        response["Content-Security-Policy"] = CSP.format(
            socket="wss" if request.is_secure() else "ws", host=host
        )
        response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
        if not request.path.startswith("/static/"):
            response["Cache-Control"] = "private, no-store"
        if request.method == "POST" or response.status_code >= 400:
            match = getattr(request, "resolver_match", None)
            actor = getattr(getattr(request, "user", None), "pk", None)
            audit(
                "request",
                actor,
                route=match.url_name if match else None,
                status=response.status_code,
                elapsed_ms=int((monotonic() - start) * 1000),
            )
        return response


@require_GET
def asset(request, path):
    root = (settings.WEB / "static").resolve()
    target = (root / path).resolve()
    if (
        not target.is_relative_to(root)
        or target.suffix not in ASSETS
        or not target.is_file()
        or any(part.startswith(".") for part in target.relative_to(root).parts)
    ):
        raise Http404
    return HttpResponse(target.read_bytes(), content_type=ASSETS[target.suffix])


def pulse():
    WorkerPulse.objects.update_or_create(pk=1, defaults={"observed_at": timezone.now()})
    RateWindow.objects.filter(minute__lt=int(time() // 60) - 2).delete()


def healthy():
    return WorkerPulse.objects.filter(
        pk=1, observed_at__gt=timezone.now() - timedelta(seconds=60)
    ).exists()


@never_cache
@require_GET
def health(request, ready=False):
    try:
        ok = not ready or healthy()
    except DatabaseError:
        ok = False
    return JsonResponse({"ok": ok}, status=200 if ok else 503)


def metrics():
    rows = CodingSession.objects.all()
    totals = rows.aggregate(
        tokens_in=Sum("tokens_in"),
        tokens_out=Sum("tokens_out"),
        estimated_usd=Sum("cost_usd"),
        startup=Avg(F("ready_at") - F("created_at")),
    )
    elapsed = totals.pop("startup")
    return {
        "worker_healthy": healthy(),
        "sessions": {
            s["status"]: s["count"] for s in rows.values("status").annotate(count=Count("pk"))
        },
        "pending_reviews": Review.objects.exclude(job="").count(),
        "pending_turns": rows.exclude(agent_run_id=None).count(),
        "mean_startup_seconds": round(elapsed.total_seconds(), 3) if elapsed is not None else None,
        "tokens_in": totals["tokens_in"] or 0,
        "tokens_out": totals["tokens_out"] or 0,
        "estimated_model_usd": str(totals["estimated_usd"] or 0),
    }
