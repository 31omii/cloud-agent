from datetime import timedelta

from django.utils import timezone

from ..models import CodingSession, PersonalConnection, Role
from . import tools
from .provider import AgentError

WAITING = "Awaiting command approval"
APPROVED = "Command approved"
LIFETIME = timedelta(minutes=4)
TEST_COMMANDS = {"npm": "npm test", "pytest": "python -m pytest -q"}


def requested(name, args):
    if name == "run_check":
        return TEST_COMMANDS.get(args.get("suite"))
    if name == "run_command":
        tools.command_args(args["command"])
        return args["command"]
    return None


def expires(row, event):
    return min(event.created_at + LIFETIME, row.deadline)


def valid(row, event):
    if not event or not row.uses_cloud or not row.sandbox_id or not row.agent_run_id:
        return False
    data = event.metadata
    return (
        event.role == "SYSTEM"
        and data.get("tool") == "command_request"
        and data.get("turn") == str(row.agent_run_id)
        and data.get("sandbox") == row.sandbox_id
        and data.get("revision") == str(row.revision)
        and row.revision == row.project.setup_revision
        and row.status == "RUNNING"
        and not row.agent_cancel
        and row.deadline
        and expires(row, event) > timezone.now()
    )


def pending(row, recent):
    if row.agent_status != WAITING or not recent or not valid(row, recent[0]):
        return None
    event = recent[0]
    return {
        "ticket": str(event.pk),
        "command": event.metadata["command"],
        "expires": expires(row, event).isoformat(),
    }


def decide(row, ticket, approve):
    """The caller holds the owner’s session lock. The client supplies no executable text."""
    if row.agent_status != WAITING:
        return False
    event = row.messages.last()
    if not valid(row, event) or str(event.pk) != ticket:
        return False
    if not row.project.organization.membership_set.filter(
        user=row.user_id, role=Role.ADMIN
    ).exists():
        return False
    if approve and not PersonalConnection.has_sandbox():
        return False
    changed = CodingSession.objects.filter(
        pk=row.pk,
        agent_run_id=row.agent_run_id,
        agent_status=WAITING,
        agent_cancel=False,
    ).update(
        agent_status=APPROVED + ":" + ticket if approve else "",
        agent_run_started_at=None,
        agent_run_id=row.agent_run_id if approve else None,
    )
    if changed and not approve:
        row.messages.create(
            role="SYSTEM",
            content="Command denied. Task stopped. Earlier edits are still available.",
        )
    return bool(changed)


def resume(row):
    event = row.messages.last()
    if not valid(row, event) or row.agent_status != APPROVED + ":" + str(event.pk):
        raise AgentError(
            "Command approval expired or the workspace changed. Send the task again."
        )
    data = event.metadata
    tools.command_args(data["command"])
    return data
