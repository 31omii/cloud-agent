import re

from . import vault
from .models import PersonalConnection, PersonalKey

CREDENTIAL = re.compile(
    r"""(?ix)
    \b(?:sk-|gh[pousr]_|github_pat_|bearer\s+)[\w.-]+
    |\be2b_[a-z0-9_-]{16,}
    |(?:password|token|api[_-]?key|secret)["']?\s*[=:]\s*["']?\S+
    |-----BEGIN[^\n]*PRIVATE[ ]KEY-----[\s\S]*
    |[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@
    """
)


def saved_values(user, project, *, include_short=False):
    key = PersonalKey.objects.filter(user=user).values_list("ciphertext", flat=True).first()
    if key:
        yield vault.unseal(key)
    link = PersonalConnection.current()
    if link:
        for value in (link.github_token, link.sandbox_key):
            if value:
                yield vault.unseal(value)
    if project and project.encrypted_env:
        for line in vault.unseal(project.encrypted_env).splitlines():
            name, _, value = line.partition("=")
            if (
                include_short
                or len(value) >= 8
                or re.search("pass|key|token|secret", name, re.IGNORECASE)
            ):
                yield value


def redact(text, secrets=()):
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return CREDENTIAL.sub("[redacted]", text)


def draft(text, secrets):
    # Withhold an incomplete final word, including secret fragments split across chunks.
    prefix = text.rsplit(" ", 1)[0] if " " in text else ""
    for secret in secrets:
        if secret and any(
            prefix.endswith(secret[:n]) for n in range(1, min(len(secret), len(prefix) + 1))
        ):
            return ""
    return redact(prefix, secrets)


def sensitive(text, user, project):
    return redact(text, saved_values(user, project)) != text
