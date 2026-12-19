# Cloud Agent

Cloud Agent is a Python and React application for working on GitHub repositories. Give a task its own branch, send instructions to a coding agent and inspect the tested diff before approving a pull request.

Read the [product specification](spec.md) for the workflow, the [engineering plan](plan.md) for the architecture.

## Start here

Use Python 3.12, Node.js 24 with npm and Git. Run the commands from the directory containing `manage.py`. Only a fresh checkout needs a virtual environment and dependency installation.

```powershell
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements.txt
npm ci --prefix apps/web --ignore-scripts
npm run build --prefix apps/web
./.venv/Scripts/python.exe manage.py migrate
```

Run these commands in separate terminals from the project root. If the processes are already running, open [Cloud Agent](http://127.0.0.1:8000/) directly.

```powershell
./.venv/Scripts/python.exe -m uvicorn apps.server.asgi:application --host 127.0.0.1 --port 8000 --lifespan off --no-access-log --no-server-header --no-proxy-headers --ws-max-size 65536
```

```powershell
./.venv/Scripts/python.exe manage.py run_sessions
```

A fresh checkout defaults to an isolated demonstration with sample projects. Register the first account, create a team, choose a sample repository, inspect it, apply suggestions and select **Verify sample project**. The sample-only **Run command** action exercises the workflow without using provider credentials. To work with GitHub and OpenRouter

## Structure

```text
apps/
  server/          Django settings, routing and account views
    core/          Teams, projects, setup, Git and session lifecycle
      agent/       Chat, tool execution, model providers and budget checks
      changes.py   Review tree and Git diff construction
      review.py    Check and approval workflow
      publish.py   Branch, pull request and merge operations
      history.py   Personal history, team activity, reports and search
      fixtures/    Practice pages and their trusted stylesheet
      connections.py  Personal provider checks and project setup
      operations.py  Request policy, quotas, probes and metrics
      privacy.py     Credential checks and redaction
      management/  Worker, status and key rotation commands
      migrations/  Ordered database upgrades
      tests/       Auth, teams, setup, Git, sessions, concurrency, agent, preview, review and history tests
  web/
    src/           React screens, reusable components and TypeScript page contracts
    tests/         Playwright browser workflow and temporary server harness
    templates/     Django document shell and three allauth entry points
    static/        CSS, JavaScript, cloud icon, noVNC client, font and licenses
packages/shared/   Public response types
plan.md            Learning order and verification matrix
spec.md            Architecture, access rules and session contracts
Dockerfile         Unprivileged runtime
.github/workflows/ Verification and manual release
deploy/            Kubernetes deployment and network policy
```