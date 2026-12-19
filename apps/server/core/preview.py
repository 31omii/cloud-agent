import asyncio
import json
import re

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import F
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from e2b import Sandbox
from websockets.asyncio.client import connect

from . import checkout, worker
from .agent.tools import browse
from .privacy import redact, saved_values
from .sandbox import run_tool
from .models import PersonalConnection
from .sessions import visible


def available(user, pk):
    return (
        visible(user)
        .filter(
            worker.authorized(),
            pk=pk,
            status="RUNNING",
            deadline__gt=timezone.now(),
            revision=F("project__setup_revision"),
        )
        .first()
    )


@never_cache
@login_required
@require_GET
def code(request, pk):
    row = available(request.user, pk)
    if not row:
        raise Http404
    args = {"base": row.base_commit, "selected": request.GET.get("file", "")}
    added = checkout.additions(row)
    if added:
        args["added"] = added
    try:
        if row.uses_cloud:
            seconds = int((row.deadline - timezone.now()).total_seconds())
            if (
                not settings.EXTERNAL
                or not row.sandbox_id
                or seconds < 1
                or not PersonalConnection.has_sandbox()
            ):
                raise ValueError
            box = Sandbox.connect(row.sandbox_id, timeout=seconds, api_key=PersonalConnection.e2b_key())
            result = json.loads(run_tool(box, "browse", args, []))
        else:
            result = browse(
                worker.workspace(pk),
                **args,
                static=row.local_snapshot,
                local_git=checkout.git,
                editable=checkout.editable_paths(row),
            )
        secrets = list(saved_values(request.user, row.project, include_short=True))
        names = [n for n in result["files"] if redact(n, secrets) == n]
        if result["path"] not in names:
            raise ValueError
        data = {
            "files": names,
            "path": result["path"],
            "live": bool(result["live"]),
            "added": bool(result.get("added")),
            "text": redact(result["text"], secrets),
            "original": redact(result["original"], secrets) if result["original"] is not None else None,
            "truncated": bool(result["truncated"]),
        }
    except Exception:
        return JsonResponse({"error": "Source unavailable. Choose a supported text file."}, status=409)
    if not available(request.user, pk):
        raise Http404
    return JsonResponse(data)


def target(user, pk):
    row = available(user, pk)
    if row and row.project.github_repo_id and row.sandbox_id:
        return row.sandbox_id, row.deadline
    return None


class PrivateConnection(connect):
    def process_redirect(self, exc):
        # A redirect must never forward the sandbox access header.
        return exc


def upstream(sandbox_id, deadline):
    seconds = int((deadline - timezone.now()).total_seconds())
    if not settings.EXTERNAL or seconds < 1 or not PersonalConnection.has_sandbox():
        raise ValueError
    box = Sandbox.connect(sandbox_id, timeout=seconds, api_key=PersonalConnection.e2b_key())
    host = box.get_host(6080)
    if (
        not re.fullmatch(r"6080-[a-z0-9-]+(?:\.[a-z0-9-]+)*\.e2b\.(?:app|dev|pro)", host)
        or not box.traffic_access_token
    ):
        raise ValueError
    return host, box.traffic_access_token


async def bridge(remote, receive, send, permitted):
    async def browser():
        while True:
            frame = await receive()
            if frame["type"] == "websocket.disconnect":
                return
            data = frame.get("bytes")
            if not data or len(data) > 65536:
                return
            await remote.send(data)

    async def display():
        async for data in remote:
            if not isinstance(data, bytes):
                return
            await send({"type": "websocket.send", "bytes": data})

    async def monitor():
        while await permitted():
            await asyncio.sleep(1)

    tasks = [asyncio.create_task(fn()) for fn in (browser, display, monitor)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def stream(destination, authorize, receive, send):
    async def permitted():
        return await authorize() == destination

    code = 4403
    if destination:
        try:
            host, token = await asyncio.to_thread(upstream, *destination)
            async with PrivateConnection(
                f"wss://{host}/",
                additional_headers={"e2b-traffic-access-token": token},
                proxy=None,
                compression=None,
                subprotocols=["binary"],
                open_timeout=10,
                close_timeout=2,
                max_size=8 * 1024 * 1024,
            ) as remote:
                if await permitted():
                    await send({"type": "websocket.accept"})
                    await bridge(remote, receive, send, permitted)
                    code = 1000
        except Exception:
            # Do not forward transport details or request headers to the client.
            code = 1011
    try:
        await send({"type": "websocket.close", "code": code})
    except OSError:
        pass
