from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def cipher():
    key = settings.CLOUD_AGENT_VAULT_KEY
    if not key:
        path = settings.DATA_DIR / ".vault-key"
        if not path.exists():
            from .models import PersonalConnection, PersonalKey, Project

            if (
                PersonalKey.objects.exists()
                or Project.objects.exclude(encrypted_env=b"").exists()
                or PersonalConnection.objects.exclude(github_token=b"", sandbox_key=b"").exists()
            ):
                raise ImproperlyConfigured("Restore the original .vault-key before saving secrets.")
            try:
                with path.open("xb") as stream:
                    stream.write(Fernet.generate_key())
                path.chmod(0o600)
            except FileExistsError:
                pass
        key = path.read_bytes().strip()
    primary = Fernet(key)
    if settings.CLOUD_AGENT_PREVIOUS_KEY:
        return MultiFernet([primary, Fernet(settings.CLOUD_AGENT_PREVIOUS_KEY)])
    return primary


def seal(text):
    return cipher().encrypt(text.encode("utf-8"))


def unseal(blob):
    # Reserved for trusted server-side operations. Never return this in a view.
    return cipher().decrypt(bytes(blob)).decode("utf-8")
