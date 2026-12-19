import asyncio
import json
import os
import re
from http.cookies import SimpleCookie
from uuid import UUID

from asgiref.sync import sync_to_async
from django.core.asgi import get_asgi_application
from django.http.request import split_domain_port, validate_host

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "apps.server.settings")
http_app = get_asgi_application()


@sync_to_async
def state(cookie, pk, display=False):
    from django.contrib.auth import get_user
    from django.contrib.sessions.backends.db import SessionStore
    from django.db import close_old_connections
    from django.http import HttpRequest

    from .core.agent.chat import snapshot
    from .core.preview import target

    close_old_connections()
    try:
        request = HttpRequest()
        request.session = SessionStore(session_key=cookie)
        user = get_user(request)
        if not user.is_authenticated:
            return None
        return target(user, pk) if display else snapshot(user, pk)
    finally:
        close_old_connections()


async def application(scope, receive, send):
    if scope["type"] != "websocket":
        return await http_app(scope, receive, send)
    from django.conf import settings

    headers = dict(scope["headers"])
    host = headers.get(b"host", b"").decode("latin1")
    origin = headers.get(b"origin", b"").decode("latin1")
    scheme = "https" if scope["scheme"] == "wss" else "http"
    match = re.fullmatch(
        r"/ws/sessions/([a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})/(preview/)?",
        scope["path"],
    )
    cookie = SimpleCookie(headers.get(b"cookie", b"").decode("latin1")).get(
        settings.SESSION_COOKIE_NAME
    )
    await receive()
    if not (
        match
        and cookie
        and validate_host(split_domain_port(host)[0], settings.ALLOWED_HOSTS)
        and (not settings.PRODUCTION or scheme == "https")
        and origin == f"{scheme}://{host}"
    ):
        return await send({"type": "websocket.close", "code": 4403})
    pk = UUID(match[1])
    if match[2]:
        from .core.preview import stream

        async def authorize():
            return await state(cookie.value, pk, display=True)

        return await stream(await authorize(), authorize, receive, send)
    previous = None
    while True:
        data = await state(cookie.value, pk)
        if not data:
            return await send({"type": "websocket.close", "code": 4403})
        if previous is None:
            await send({"type": "websocket.accept"})
        if data != previous:
            await send({"type": "websocket.send", "text": json.dumps(data)})
            previous = data
        try:
            event = await asyncio.wait_for(
                receive(), timeout=0.45 if data["busy"] else 1.5
            )
            if event["type"] == "websocket.disconnect":
                return
            return await send({"type": "websocket.close", "code": 4400})
        except asyncio.TimeoutError:
            continue
