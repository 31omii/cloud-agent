from django.urls import path

from . import connections, history, preview, review, sessions, setup_views
from . import views as v
from .agent import chat

team = "teams/<uuid:org_id>/"
project = team + "projects/<uuid:project_id>/"
urlpatterns = [
    path("history/", history.index, name="history"),
    path(team + "sessions/", history.index, name="team_history"),
    path(team + "sessions/<uuid:pk>/", history.detail, name="activity_detail"),
    path("api/v1/sessions", history.records, name="session_records"),
    path("api/v1/orgs/<uuid:org_id>/sessions", history.records, name="team_records"),
    path("api/v1/search", history.search, name="workspace_search"),
    path("sessions/<uuid:pk>/delete/", history.delete, name="session_delete"),
    path("sessions/<uuid:pk>/review/", review.page, name="review"),
    path("sessions/<uuid:pk>/chat/", chat.submit, name="chat"),
    path("sessions/<uuid:pk>/code/", preview.code, name="session_code"),
    path("sessions/new/", sessions.create, name="session_new"),
    path("sessions/<uuid:pk>/", history.detail, name="session"),
    path("sessions/<uuid:pk>/stop/", sessions.stop, name="session_stop"),
    path("teams/new/", v.team_form, name="team_new"),
    path("teams/join/", v.join, name="join"),
    path(team, v.team, name="team"),
    path(team + "edit/", v.team_form, name="team_edit"),
    path(team + "delete/", v.delete_team, name="team_delete"),
    path(team + "members/<uuid:member_id>/", v.member, name="member"),
    path(team + "invite/", v.invite, name="invite"),
    path(team + "revoke/<uuid:invite_id>/", v.revoke, name="revoke"),
    path(team + "github/", v.connect, name="connect"),
    path("github/callback/", v.github_callback, name="github_callback"),
    path(team + "projects/new/", v.project_form, name="project_new"),
    path(project, v.project, name="project"),
    path(project + "setup/", setup_views.setup, name="setup"),
    path(project + "setup/status/", setup_views.status, name="setup_status"),
    path(project + "edit/", v.project_form, name="project_edit"),
    path(project + "delete/", v.delete_project, name="project_delete"),
    path(project + "environment/", v.environment, name="environment"),
    path("settings/connections/", connections.page, name="connections"),
    path("settings/key/", v.personal_key, name="personal_key"),
    path("api/v1/orgs", v.my_teams, name="my_teams"),
    path("api/v1/orgs/<uuid:org_id>/projects", v.projects, name="projects"),
    path("api/v1/orgs/<uuid:org_id>/repos", v.repos, name="repos"),
    path("api/v1/users/api-key/status", v.key_status, name="key_status"),
]
