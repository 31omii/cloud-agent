import os
import socket
import subprocess
import sys
import time
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[3]


def run():
    with TemporaryDirectory(prefix="cloud-agent-ui-") as directory:
        env = dict(
            os.environ,
            CLOUD_AGENT_MODE="local",
            CLOUD_AGENT_DATA_DIR=directory,
            CLOUD_AGENT_ALLOW_SIGNUP="1",
            DJANGO_SETTINGS_MODULE="apps.server.settings",
            CLOUD_AGENT_VAULT_KEY="",
            DJANGO_SECRET_KEY="",
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        options = dict(env=env, cwd=root)
        manage = [sys.executable, "manage.py"]
        subprocess.run([*manage, "migrate", "--noinput", "--verbosity", "0"], check=True, **options)
        services = []
        try:
            services.append(subprocess.Popen([*manage, "run_sessions"], **options))
            services.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "apps.server.asgi:application",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(port),
                        "--lifespan",
                        "off",
                        "--no-access-log",
                    ],
                    **options,
                )
            )
            for _ in range(80):
                connection = HTTPConnection("127.0.0.1", port, timeout=2)
                try:
                    connection.request("GET", "/health/ready/")
                    if connection.getresponse().status == 200:
                        break
                except OSError:
                    pass
                finally:
                    connection.close()
                time.sleep(0.25)
            else:
                raise RuntimeError("Local test server or worker unavailable")
            env["TEST_ORIGIN"] = f"http://127.0.0.1:{port}"
            return subprocess.call(
                ["node", "node_modules/@playwright/test/cli.js", "test", *sys.argv[1:]],
                env=env,
                cwd=root / "apps/web",
            )
        finally:
            for process in services:
                process.terminate()
                process.wait(timeout=10)


if __name__ == "__main__":
    sys.exit(run())
