from django.urls import include, path

from . import views
from .core import operations

urlpatterns = [
    path("static/<path:path>", operations.asset),
    path("health/live/", operations.health, name="live"),
    path("health/ready/", operations.health, {"ready": True}, name="ready"),
    path("privacy/", views.privacy, name="privacy"),
    path("", views.home, name="home"),
    path("teams/", views.teams_page, name="teams"),
    path("accounts/", include("allauth.urls")),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("auth/me", views.me),
    path("api/v1/auth/me", views.me, name="me"),
    path("api/v1/auth/logout", views.sign_out, name="logout"),
    path("", include("apps.server.core.urls")),
]
