import os
import tempfile
from uuid import uuid4

from cryptography.fernet import Fernet

_test_directory = tempfile.TemporaryDirectory(prefix="cloud-agent-test-")
os.environ["CLOUD_AGENT_DATA_DIR"] = _test_directory.name
os.environ["CLOUD_AGENT_MODE"] = "connected"
os.environ["CLOUD_AGENT_MAX_USER_SESSIONS"] = "3"
os.environ["CLOUD_AGENT_MAX_TEAM_SESSIONS"] = "8"
os.environ["CLOUD_AGENT_MAX_TURNS"] = "50"
os.environ["CLOUD_AGENT_MAX_WRITES"] = "60"
os.environ["CLOUD_AGENT_MAX_SEARCHES"] = "90"
os.environ["CLOUD_AGENT_ALLOW_SIGNUP"] = "1"
os.environ["DJANGO_SECRET_KEY"] = uuid4().hex + uuid4().hex
for name in ("GITHUB", "GOOGLE"):
    os.environ[name + "_CLIENT_ID"] = "test-client"
    os.environ[name + "_CLIENT_SECRET"] = "test-secret"
if os.getenv("CLOUD_AGENT_TEST_POSTGRES") != "1":
    os.environ["POSTGRES_DB"] = ""

from .settings import *  # noqa: E402,F403
from .settings import DATABASES, LOGGING  # noqa: E402

LOGGING["loggers"]["cloud_agent.audit"]["level"] = "WARNING"

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # Tests only.
ACCOUNT_RATE_LIMITS = False


CLOUD_AGENT_VAULT_KEY = Fernet.generate_key()
CLOUD_AGENT_PREVIOUS_KEY = None
E2B_API_KEY = SETUP_OPENAI_MODEL = ""
GH_APP_CLIENT_ID = GH_APP_CLIENT_SECRET = GH_APP_SLUG = GH_APP_PRIVATE_KEY_PATH = ""

# Use a real file for separate worker connections, matching SQLite in development.
if DATABASES["default"]["ENGINE"].endswith("sqlite3"):
    DATABASES["default"]["TEST"] = {"NAME": os.path.join(_test_directory.name, "test.sqlite3")}
AGENT_PROVIDER = "openai"
AGENT_MODEL = AGENT_INPUT_PER_MILLION = AGENT_OUTPUT_PER_MILLION = ""
