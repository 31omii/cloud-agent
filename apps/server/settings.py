import os
import re
from pathlib import Path

from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "apps" / "web"
if os.getenv("DJANGO_SETTINGS_MODULE") != "apps.server.test_settings":
    load_dotenv(ROOT / ".env", interpolate=False)
DATA_DIR = Path(os.getenv("CLOUD_AGENT_DATA_DIR") or ROOT).resolve()
MODE = os.getenv("CLOUD_AGENT_MODE", "local")
if MODE not in {"local", "personal", "connected", "production"}:
    raise ImproperlyConfigured("Choose local, personal, connected or production mode.")
PRODUCTION = MODE == "production"
PERSONAL = MODE == "personal"
STARTER_REPOSITORY = os.getenv("CLOUD_AGENT_STARTER_REPOSITORY", "") if PERSONAL else ""
ALLOW_E2B = not PERSONAL or os.getenv("CLOUD_AGENT_ALLOW_E2B_EXECUTION") == "1"
EXTERNAL = PERSONAL or MODE == "connected" or (PRODUCTION and os.getenv("CLOUD_AGENT_EXTERNAL") == "1")
OPEN_SIGNUP = not PERSONAL and os.getenv("CLOUD_AGENT_ALLOW_SIGNUP") == "1"
SESSION_WORKSPACES = DATA_DIR / ".workspaces"


def limit(name, default):
    value = int(os.getenv("CLOUD_AGENT_" + name, default))
    if value < 1:
        raise ImproperlyConfigured(f"{name} must be positive.")
    return value


MAX_USER_SESSIONS = limit("MAX_USER_SESSIONS", 3)
MAX_TEAM_SESSIONS = limit("MAX_TEAM_SESSIONS", 8)
MAX_TURNS = limit("MAX_TURNS", 50)
MAX_WRITES = limit("MAX_WRITES", 60)
MAX_SEARCHES = limit("MAX_SEARCHES", 90)


def integration(name):
    return os.getenv(name, "") if EXTERNAL and not PERSONAL else ""


GH_APP_SLUG = integration("GH_APP_SLUG")
GH_APP_CLIENT_ID = integration("GH_APP_CLIENT_ID")
GH_APP_CLIENT_SECRET = integration("GH_APP_CLIENT_SECRET")
GH_APP_PRIVATE_KEY_PATH = integration("GH_APP_PRIVATE_KEY_PATH")
CLOUD_AGENT_VAULT_KEY = os.getenv("CLOUD_AGENT_VAULT_KEY")
CLOUD_AGENT_PREVIOUS_KEY = os.getenv("CLOUD_AGENT_PREVIOUS_KEY")
E2B_API_KEY = integration("E2B_API_KEY")
SETUP_OPENAI_MODEL = integration("SETUP_OPENAI_MODEL")
SECURE_REFERRER_POLICY = "same-origin"


def local_secret():
    # Keep signed sessions valid across restarts, without a shared key in Git.
    path = DATA_DIR / ".local-key"
    if not path.exists():
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as key:
            key.write(get_random_secret_key())
    return path.read_text(encoding="utf-8").strip()


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")
if PRODUCTION:
    host = os.getenv("CLOUD_AGENT_HOST", "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}", host):
        raise ImproperlyConfigured("Set CLOUD_AGENT_HOST to one DNS hostname.")
    if (
        not SECRET_KEY
        or len(SECRET_KEY) < 50
        or len(set(SECRET_KEY)) < 10
        or SECRET_KEY.startswith("django-insecure-")
    ):
        raise ImproperlyConfigured("Supply a strong independent DJANGO_SECRET_KEY.")
    if not os.getenv("POSTGRES_DB") or not os.getenv("POSTGRES_PASSWORD") or not CLOUD_AGENT_VAULT_KEY:
        raise ImproperlyConfigured("Production requires PostgreSQL and a separate vault key.")
    Fernet(CLOUD_AGENT_VAULT_KEY)
    SECURE_SSL_REDIRECT = True
    SECURE_REDIRECT_EXEMPT = [r"^health/(live|ready)/$"]
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = os.getenv("CLOUD_AGENT_HSTS_SUBDOMAINS") == "1"
    SECURE_HSTS_PRELOAD = (
        SECURE_HSTS_INCLUDE_SUBDOMAINS and os.getenv("CLOUD_AGENT_HSTS_PRELOAD") == "1"
    )
else:
    SECRET_KEY = SECRET_KEY or local_secret()
DEBUG = False
ALLOWED_HOSTS = [host] if PRODUCTION else ["127.0.0.1", "localhost", "[::1]"]
ROOT_URLCONF = "apps.server.urls"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "apps.server.core",
]
MIDDLEWARE = [
    "apps.server.core.operations.Guard",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [WEB / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
STATIC_URL = "/static/"
STATICFILES_DIRS = [WEB / "static"]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "db.sqlite3",
        "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 10},
    }
}
if MODE in {"connected", "production"} and os.getenv("POSTGRES_DB"):
    DATABASES["default"] = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["POSTGRES_DB"],
        "USER": os.environ["POSTGRES_USER"],
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
        "HOST": os.getenv("POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.getenv("POSTGRES_PORT", "5432"),
        "OPTIONS": {"sslmode": "verify-full"} if PRODUCTION else {},
    }

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation." + name}
    for name in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]
LOGIN_URL = "account_login"
LOGIN_REDIRECT_URL = "dashboard"
ACCOUNT_LOGOUT_REDIRECT_URL = "account_login"
ACCOUNT_ADAPTER = "apps.server.core.operations.Accounts"
SOCIALACCOUNT_ADAPTER = "apps.server.core.operations.SocialAccounts"
ACCOUNT_LOGIN_METHODS = {"username"}
ACCOUNT_SIGNUP_FIELDS = ["username*", "password1*", "password2*"]
ACCOUNT_EMAIL_VERIFICATION = "none"  # Local accounts don't require email.
ACCOUNT_SESSION_REMEMBER = False
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_NAME = "cloud_agent_session"
CSRF_COOKIE_NAME = "cloud_agent_csrf"
SOCIALACCOUNT_LOGIN_ON_GET = False
SOCIALACCOUNT_STORE_TOKENS = False
SOCIALACCOUNT_EMAIL_AUTHENTICATION = False
SOCIALACCOUNT_PROVIDERS = {}
for provider, scopes in (("github", ["user:email"]), ("google", ["openid", "profile", "email"])):
    client_id = integration(provider.upper() + "_CLIENT_ID")
    secret = integration(provider.upper() + "_CLIENT_SECRET")
    if client_id and secret:
        INSTALLED_APPS.append("allauth.socialaccount.providers." + provider)
        SOCIALACCOUNT_PROVIDERS[provider] = {
            "APP": {"client_id": client_id, "secret": secret},
            "SCOPE": scopes,
            "OAUTH_PKCE_ENABLED": True,
        }

AGENT_PROVIDER = os.getenv("AGENT_PROVIDER", "openai")
AGENT_MODEL = integration("AGENT_MODEL")
AGENT_INPUT_PER_MILLION = os.getenv("AGENT_INPUT_PER_MILLION", "")
AGENT_OUTPUT_PER_MILLION = os.getenv("AGENT_OUTPUT_PER_MILLION", "")

DATA_UPLOAD_MAX_MEMORY_SIZE = 512_000
DATA_UPLOAD_MAX_NUMBER_FIELDS = 128
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_COOKIE_HTTPONLY = True
# Never log request targets, authorization headers, provider exceptions or tracebacks.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "audit": {"class": "logging.StreamHandler"},
        "discard": {"class": "logging.NullHandler"},
    },
    "loggers": {
        "cloud_agent.audit": {"handlers": ["audit"], "level": "INFO", "propagate": False},
        **{
            name: {"handlers": ["discard"], "propagate": False}
            for name in (
                "django",
                "django.server",
                "uvicorn.access",
                "uvicorn.error",
                "websockets",
                "e2b",
                "httpx",
                "httpcore",
            )
        },
    },
}
