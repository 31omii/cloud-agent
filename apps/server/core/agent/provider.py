import json
from decimal import ROUND_UP, Decimal, InvalidOperation
from time import monotonic

import requests
from django.conf import settings

ENDPOINTS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "vercel": "https://ai-gateway.vercel.sh/v1/chat/completions",
}
LIMIT = 1200
FIELDS = {
    "list_files": ("List source files.", []),
    "search": ("Locate a literal string.", ["query"]),
    "read_file": ("Read a text file relative to the workspace.", ["path"]),
    "edit_file": (
        "Replace one unique literal occurrence in an allowed file.",
        ["path", "before", "after"],
    ),
    "create_file": (
        "Create one new UTF-8 source or text file at a relative path, including subfolders. Never overwrite. Maximum 12000 bytes.",
        ["path", "content"],
    ),
    "run_command": (
        "Request one user-approved E2B development command per response. Use npm/pnpm/yarn install, "
        "npm ci, npm run build, npm test, python -m pip install, python -m pytest or python manage.py check/test. "
        "No shell syntax, credentials or URLs. Wait for the result.",
        ["command"],
    ),
    "run_check": (
        "Run one of the listed checks.",
        ["suite"],
    ),
}


def tool_schema(suites, create, commands=False):
    result = []
    for name, (description, fields) in FIELDS.items():
        if name == "run_command" and not commands:
            continue
        if name == "create_file" and not create:
            continue
        props = {p: {"type": "string"} for p in fields}
        if name == "run_check":
            props["suite"]["enum"] = list(suites)
        result.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": {
                        "type": "object",
                        "properties": props,
                        "required": fields,
                        "additionalProperties": False,
                    },
                },
            }
        )
    return result


class AgentError(Exception):
    """Fixed messages safe to show in chat."""


class IncompleteReply(AgentError):
    """Discard a truncated response, including any partially streamed tool calls."""

    def __init__(self, incoming=0, outgoing=0):
        super().__init__(
            "The model stopped before it finished. Review any edits and try again."
        )
        self.incoming = incoming
        self.outgoing = outgoing


def configuration():
    if not settings.EXTERNAL:
        return None
    if settings.PERSONAL:
        from django.contrib.auth import get_user_model

        from ..models import PersonalKey

        if (
            get_user_model().objects.count() == 1
            and PersonalKey.objects.filter(provider="openrouter").exists()
        ):
            return {
                "provider": "openrouter",
                "model": "openrouter/free",
                "rates": ["0", "0"],
                "free": True,
            }
        return None
    try:
        rates = [
            Decimal(str(value))
            for value in (
                settings.AGENT_INPUT_PER_MILLION,
                settings.AGENT_OUTPUT_PER_MILLION,
            )
        ]
        if (
            all(r.is_finite() and 0 < r <= 100000 for r in rates)
            and settings.AGENT_PROVIDER in ENDPOINTS
            and settings.AGENT_MODEL
        ):
            return {
                "provider": settings.AGENT_PROVIDER,
                "model": settings.AGENT_MODEL,
                "rates": [str(r) for r in rates],
            }
    except InvalidOperation:
        pass
    return None


def price(config, incoming, outgoing):
    rate_in, rate_out = map(Decimal, config["rates"])
    return ((rate_in * incoming + rate_out * outgoing) / 1_000_000).quantize(
        Decimal("0.000001"), rounding=ROUND_UP
    )


def payload(config, messages, *, suites=("heading",), create=False, commands=False):
    limit = "max_completion_tokens" if config["provider"] == "openai" else "max_tokens"
    return {
        **(
            {
                "provider": {
                    "max_price": {"prompt": 0, "completion": 0, "request": 0},
                    "require_parameters": True,
                }
            }
            if config.get("free")
            else {}
        ),
        "model": config["model"],
        "messages": messages,
        "tools": tool_schema(suites, create, commands),
        limit: 4096 if config.get("free") else LIMIT,
        "stream": True,
        "stream_options": {"include_usage": True},
    }


def complete(config, key, body, progress):
    if not settings.EXTERNAL:
        raise AgentError("External connections are disabled.")
    if settings.PERSONAL and (
        config.get("provider") != "openrouter"
        or body.get("model") != "openrouter/free"
        or body.get("provider", {}).get("max_price")
        != {"prompt": 0, "completion": 0, "request": 0}
    ):
        raise AgentError("Personal mode permits only the free OpenRouter route.")
    calls = {}
    content = ""
    usage = None
    started = monotonic()
    last = started
    finish_reason = None
    with requests.post(
        ENDPOINTS[config["provider"]],
        json=body,
        headers={"Authorization": "Bearer " + key},
        stream=True,
        allow_redirects=False,
        timeout=(5, 35),
    ) as response:
        if response.status_code == 429:
            raise AgentError(
                "The model is rate limited. Wait a few minutes before trying again."
            )
        if response.status_code != 200:
            raise AgentError(
                "The provider declined the request. Check the key, model and account limits."
            )
        for line in response.iter_lines(chunk_size=256):
            now = monotonic()
            if now - started > 100:
                raise AgentError(
                    "The model timed out. Review the workspace before retrying."
                )
            if not line.startswith(b"data:"):
                continue
            fragment = line[5:].strip()
            if fragment == b"[DONE]":
                break
            packet = json.loads(fragment)
            if packet.get("error"):
                raise AgentError(
                    "Model stream interrupted. Retry when a free route is available."
                    if settings.PERSONAL
                    else "Model stream interrupted."
                )
            if packet.get("usage"):
                usage = packet["usage"]
            if not packet.get("choices"):
                continue
            choice = packet["choices"][0]
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]
            delta = choice.get("delta", {})
            content += delta.get("content") or ""
            for call in delta.get("tool_calls", []):
                part = calls.setdefault(
                    call["index"],
                    {
                        "id": "",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    },
                )
                part["id"] = call.get("id") or part["id"]
                for field in ("name", "arguments"):
                    part["function"][field] += call.get("function", {}).get(field) or ""
            if (
                len(content) > 12000
                or len(calls) > 6
                or any(len(c["function"]["arguments"]) > 18000 for c in calls.values())
            ):
                raise AgentError("Model output exceeded the turn limit.")
            if now - last > 0.3:
                progress(content)
                last = now
    if finish_reason not in (None, "length", "stop", "tool_calls"):
        raise AgentError(
            "The model stopped this request. Review your task before trying again."
        )
    if not usage:
        raise IncompleteReply()
    if settings.PERSONAL and usage.get("cost") not in (0, None):
        raise AgentError(
            "Unexpected usage charge reported. Stop and review OpenRouter activity."
        )
    incoming, outgoing = usage["prompt_tokens"], usage["completion_tokens"]
    if not all(type(n) is int and n >= 0 for n in (incoming, outgoing)):
        raise AgentError("Invalid provider usage.")
    if finish_reason in (None, "length") or not (content or calls):
        raise IncompleteReply(incoming, outgoing)
    reply = {"role": "assistant", "content": content}
    if calls:
        reply["tool_calls"] = list(calls.values())
    return reply, incoming, outgoing
