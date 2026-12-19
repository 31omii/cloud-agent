from django.conf import settings
from e2b import Sandbox, Template

from . import checkout, display, vault
from .inspection import SetupError
from .models import PersonalConnection

SERVICES = {
    "postgres": ("postgresql", "service postgresql start && pg_isready"),
    "redis": ("redis-server", "service redis-server start && redis-cli ping"),
    "mysql": ("mariadb-server", "service mariadb start && mariadb-admin ping"),
}


def runtime(services):
    packages = " ".join(SERVICES[s][0] for s in services)
    # Inputs to the image builder are fixed, independent of repository commands and secrets.
    command = (
        "apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y "
        "git curl python3 python3-venv xvfb x11-utils x11vnc websockify chromium chromium-sandbox fonts-liberation "
        + packages
        + " && python3 -m venv /opt/venv && npm install --global bun pnpm yarn --force"
        " && (id worker >/dev/null 2>&1 || useradd -m -s /bin/bash worker)"
        " && (id viewer >/dev/null 2>&1 || useradd -m -s /bin/bash viewer)"
        " && mkdir -p /workspace && chown -R worker /workspace /opt/venv"
    )
    return Template().from_image("node:22-bookworm").run_cmd(command, user="root")


def verify(item, log):
    if not settings.ALLOW_E2B:
        raise SetupError("Metered E2B execution is disabled.")
    if not PersonalConnection.has_sandbox():
        raise SetupError("E2B_API_KEY is missing. Configure it in .env and restart the server.")
    if not item.startup_commands:
        raise SetupError("Add a final startup command that serves HTTP.")
    log("Retrieving the inspected commit with repository-scoped read access.")
    sha = item.setup_report["sha"]
    pack = checkout.fetch_pack(item, sha)
    log("Building the E2B runtime template with the selected services.")
    alias = f"cloud-agent-{item.pk.hex[:12]}-{item.setup_revision.hex[:10]}"
    build = Template.build(
        runtime(item.required_services), name=alias, api_key=PersonalConnection.e2b_key()
    )
    log("Runtime built. Starting a fresh E2B sandbox with a 15-minute timeout.")
    sandbox = Sandbox.create(
        template=build.template_id,
        timeout=900,
        secure=True,
        network={"allow_public_traffic": False},
        api_key=PersonalConnection.e2b_key(),
    )
    try:
        boot(item, log, sandbox, pack, sha=sha, branch=f"cloud-agent/{item.setup_revision.hex}")
    finally:
        sandbox.kill()
    log("Disposable sandbox closed.")
    return build.template_id


def boot(item, log, sandbox, pack, *, sha, branch, lifetime=600):
    log("Checking out the selected commit on a separate branch.")
    sandbox.files.write("/tmp/source.pack", pack, user="worker")
    sandbox.commands.run(
        checkout.restore_command(sha, branch),
        cwd="/workspace",
        user="worker",
        timeout=60,
        retain_output=False,
    )
    for service in item.required_services:
        log(f"Starting and checking {service}.")
        sandbox.commands.run(SERVICES[service][1], user="root", timeout=45, retain_output=False)
    env = {"PORT": str(item.dev_server_port)}
    if item.encrypted_env:
        env.update(line.split("=", 1) for line in vault.unseal(item.encrypted_env).splitlines())
    steps = [
        ("Install", item.install_commands),
        ("Migration", item.migration_commands),
        ("Startup", item.startup_commands),
    ]
    for stage, commands in steps:
        for i, command in enumerate(commands, start=1):
            log(f"{stage} command {i} of {len(commands)}.")
            background = stage == "Startup" and i == len(commands)
            sandbox.commands.run(
                "export PATH=/opt/venv/bin:$PATH; " + command,
                cwd="/workspace",
                envs=env,
                user="worker",
                background=background,
                timeout=lifetime if background else 180,
                retain_output=False,
            )
    port = int(item.dev_server_port)
    log(f"Checking HTTP on port {port} inside the sandbox.")
    sandbox.commands.run(
        f"for i in $(seq 1 20); do curl -fsS --max-time 2 http://127.0.0.1:{port}/ "
        ">/dev/null && exit 0; sleep 1; done; exit 1",
        user="worker",
        timeout=70,
        retain_output=False,
    )
    log("HTTP smoke check passed.")
    display.launch(sandbox, port, lifetime, log)
