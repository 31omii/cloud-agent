import json
import shlex
from pathlib import Path

from .agent import tools


def run_tool(box, name, args, patterns):
    script = Path(tools.__file__).read_text(encoding="utf-8")
    data = json.dumps({"name": name, "args": args, "patterns": patterns})
    return box.commands.run(
        "/opt/venv/bin/python -I -c " + shlex.quote(script),
        user="worker",
        cwd="/workspace",
        timeout=100 if name == "run_command" else 55,
        envs={"CLOUD_AGENT_TOOL": data},
    ).stdout
