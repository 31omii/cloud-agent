# Cloud Agent — Full Implementation Plan

## Context

Cloud Agent is a web app that turns a plain-English request about an existing GitHub repo into a tested, reviewable change on its own branch. Unlike a black-box agent, you inspect the exact diff and approve both pushing a PR and merging as separate steps — without putting Git credentials in chat.

See [spec.md](spec.md) for the product flow.

**Key architectural decisions:**

- **Python worker outside the sandbox** — model calls, secrets, and GitHub publishing stay in Django + the `run_sessions` worker, never inside repo code
- **BYOK model keys** — users bring their own encrypted provider key (`openrouter/free` locked with zero price caps in personal mode; configured OpenAI/OpenRouter/Vercel provider in shared mode)
- **Two execution paths** — lightweight code-only local Git snapshots (no E2B needed) and full E2B sandboxes (`node:22-bookworm` + optional services + Chromium/noVNC)
- **Human-in-the-loop gates** — every E2B agent command needs a 4-minute one-time approval, and PR creation and merging require separate explicit clicks bound to the reviewed Git tree
- **Durable Postgres/SQLite job state** — leases, request IDs, heartbeats, and review tickets live in the DB so worker restarts recover cleanly

---

## Tech Stack

| Layer     | Technology                                                  |
| --------- | ----------------------------------------------------------- |
| Frontend  | React 19 + TypeScript + Vite + custom CSS                   |
| Backend   | Python 3.12 + Django 5.2 + Uvicorn (ASGI)                   |
| Database  | SQLite (personal/local) / PostgreSQL via `psycopg` (shared) |
| Auth      | `django-allauth` (local + optional OAuth) + CSRF sessions   |
| Real-time | WebSockets (`websockets`) via Django ASGI + noVNC           |
| Sandbox   | E2B SDK (`e2b`) with programmatic templates                 |
| GitHub    | Custom REST/App client (`requests` + `PyJWT`) + Git CLI     |
| Crypto    | `cryptography` (separate vault key for secrets)             |
| Testing   | Django tests + Playwright browser workflow                  |

---

## 1. Repository Structure

```text
cloud-agent/
├── manage.py
├── requirements.txt
├── Dockerfile
├── .github/workflows/ci.yml        # Verification and manual release workflow
├── deploy/                         # Kubernetes deployment and network policy
├── packages/
│   └── shared/
│       └── contracts.py            # TypedDict response contracts (CurrentUser)
├── apps/
│   ├── server/
│   │   ├── settings.py             # Runtime policy, DB, personal/shared flags
│   │   ├── urls.py                 # Health, auth, static, and app route mount
│   │   ├── asgi.py                 # HTTP + WebSocket auth and streaming
│   │   ├── views.py                # Home, dashboard, auth/me, logout, privacy
│   │   └── core/
│   │       ├── models.py           # All database models and constraints
│   │       ├── migrations/         # 0001..0012 ordered schema upgrades
│   │       ├── urls.py             # Core pages and /api/v1 endpoints
│   │       ├── views.py, teams.py, connections.py, forms.py
│   │       ├── inspection.py, setup_views.py, builds.py, cloud.py
│   │       ├── sessions.py, worker.py, checkout.py, practice.py
│   │       ├── preview.py, display.py, sandbox.py
│   │       ├── changes.py, review.py, publish.py
│   │       ├── history.py, operations.py, privacy.py, vault.py, github.py
│   │       ├── agent/              # chat.py, commands.py, provider.py, runner.py, tools.py
│   │       ├── fixtures/           # Bundled sample repos (shop.html, docs.html)
│   │       ├── management/commands/ # run_sessions, ops_status, rotate_vault
│   │       └── tests/              # Auth, teams, setup, Git, agent, preview, review, history
│   └── web/
│       ├── package.json, vite.config.js, tsconfig.json, playwright.config.js
│       ├── templates/              # app.html shell + 3 one-line account/*.html adapters
│       ├── static/                 # app.css, history.css, fonts, icons, vendored noVNC
│       ├── src/
│       │   ├── main.tsx            # Screen registry driven by escaped server page data
│       │   ├── components/         # Layout, Preview, Source, Terrain, ui
│       │   └── pages/              # Home, Board, Teams, Settings, Project, NewSession, Session, Review, History
│       └── tests/                  # run.py temp server harness + workflow.spec.js
└── docs/                           # Deep-dive explanation, implementation, decisions, walkthrough
```

---

## 2. Database Schema (Django)

### Core Models

**Organization** — `id`, `name`, `slug`, `github_installation_id?`, `github_account`, `members` (M2M via `Membership`)

**Membership** — `organization`, `user`, `role` (`ADMIN`|`MEMBER`). Unique on `[organization, user]`

**Invite** — `organization`, `email?`, `token_digest` (hashed, unique), `role`, `expires_at`, `accepted_at?`

**Project** — `organization`, `name`, `repository` (`owner/repo`, unique per org), `github_repo_id?`, `encrypted_env`, `default_branch`, `instructions`, `startup_commands`, `migration_commands`, `install_commands`, `required_services`, `allowed_file_patterns`, `dev_server_port` (default `3000`), `template_id`, `template_status` (`PENDING`|`BUILDING`|`READY`|`FAILED`), `build_log`, `setup_revision`, `setup_started?`, `setup_report`, `setup_chat`, `max_minutes` (default `60`), `budget_usd` (default `5.00`)

**PersonalKey** — `user` (1:1), `provider` (default `openai`), `ciphertext`, `updated_at`

**PersonalConnection** — `user` (1:1 PK), `repository`, `repository_id?`, `branch`, `github_token` (encrypted), `allow_publish`, `sandbox_key` (encrypted). Local single-account mode only.

**CodingSession** — `project`, `user`, `branch_name` (unique per project), `base_commit`, `request_id?` (unique, idempotent launch), `local_snapshot`, `allocating`, `title`, `revision`, `deadline?`, `lease_until?`, `lease?`, `detail`, `close_as`, `status` (`STARTING`|`RUNNING`|`STOPPING`|`COMPLETED`|`ERRORED`|`TIMED_OUT`), `sandbox_id`, `preview_url`, `tokens_in`, `tokens_out`, `cost_usd`, `outcome` (`PR_CREATED`|`COMMITTED_TO_MAIN`|`DISCARDED`), `pr_url`, `commit_sha`, `agent_status`, `agent_draft`, `agent_cancel`, `agent_run_id?`, `agent_run_started_at?`, `ready_at?`, `ended_at?`

**ChatMessage** — `session`, `role` (`USER`|`ASSISTANT`|`SYSTEM`), `content`, `metadata` (JSON: routing `config`, `tool`, approval ticket info). Ordered via `order_with_respect_to = "session"` with index on `[session, _order]`.

**Review** — `session` (1:1), `job`, `ticket`, `started_at?`, `error`, `suite` (default `heading`), `checked_at?`, `passed`, `tree`, `patch`, `approved_at?`, `candidate`, `pr_number?`, `pr_recorded_at?`, `merged_at?`, `merge_sha`

**RateWindow** — `bucket` (pseudonymous PK), `minute`, `count` (swept by worker)

**WorkerPulse** — `observed_at` (heartbeat; stale heartbeat marks `/health/ready/` unready)

---

## 3. API & App Routes

Browser writes carry a CSRF token and return a redirect or field errors. A refresh `GET` with `X-Cloud-Page: 1` returns scoped JSON page data. A `GET` never starts a workspace.

### Health & Auth

- `GET /health/live/`, `GET /health/ready/` — liveness and worker-pulse readiness probes
- `GET, POST /accounts/login/`, `/accounts/signup/` — allauth account entry
- `GET /auth/me`, `GET /api/v1/auth/me` — current user or `401`
- `POST /api/v1/auth/logout` — revoke login session

### Teams & GitHub

- `GET /api/v1/orgs` — list user's teams
- `GET /api/v1/orgs/{org}/projects` — list team projects
- `GET /api/v1/orgs/{org}/repos` — list accessible GitHub repos
- `GET, POST /teams/new/`, `/teams/join/`, `/teams/{org}/edit/`, `/teams/{org}/delete/` — team lifecycle
- `POST /teams/{org}/members/{member}/`, `/teams/{org}/invite/`, `/teams/{org}/revoke/{invite}/` — membership and invites
- `GET /teams/{org}/github/`, `/github/callback/` — GitHub App install flow

### Projects & Setup

- `GET, POST /teams/{org}/projects/new/`, `/teams/{org}/projects/{project}/edit/`, `.../delete/`, `.../environment/` — project CRUD and encrypted env
- `GET, POST /teams/{org}/projects/{project}/setup/` — inspect repo, apply config, enable code-only editing, or trigger E2B template build
- `GET /teams/{org}/projects/{project}/setup/status/` — poll build status

### Settings

- `GET, POST /settings/connections/` — personal GitHub/E2B setup
- `GET, POST /settings/key/` — save/remove encrypted model API key
- `GET /api/v1/users/api-key/status` — check key status (boolean/provider only)

### Sessions, Chat & Review

- `GET, POST /sessions/new/` — list eligible projects or enqueue an idempotent launch
- `GET /sessions/{id}/` — workspace while running, report after cleanup
- `POST /sessions/{id}/chat/` — send task, cancel turn, or approve/deny a pending command
- `GET /sessions/{id}/code/?file=...` — owner-only file list and escaped file source (plus original for edits)
- `GET, POST /sessions/{id}/review/` — read evidence, run check, push/open PR, merge, or discard
- `POST /sessions/{id}/stop/`, `/sessions/{id}/delete/` — request cleanup or delete eligible history

### History & Search

- `GET /history/`, `/teams/{org}/sessions/`, `/teams/{org}/sessions/{id}/` — owner history and limited team activity
- `GET /api/v1/sessions`, `/api/v1/orgs/{org}/sessions` — paginated session JSON
- `GET /api/v1/search` — scoped search across projects, titles, branches, and Git refs

---

## 4. Frontend Routes

```text
/, /accounts/login/, /accounts/signup/        — landing and auth (allauth + React shell)
/dashboard/                                    — board/list of projects and recent sessions
/teams/, /teams/new/, /teams/join/             — team list, create, accept invite
/teams/{org}/                                  — team overview, members, GitHub link
/teams/{org}/projects/{project}/               — project details, scope, limits, env
/teams/{org}/projects/{project}/setup/         — inspect, configure, build template / code-only
/settings/connections/, /settings/key/         — personal links and BYOK API key
/privacy/                                      — privacy policy
/sessions/new/                                 — launch form (preselects single ready project)
/sessions/{id}/                                — chat, Code dialog, optional E2B browser, report
/sessions/{id}/review/                         — check, diff, Push & open PR, Merge, Discard
/history/, /teams/{org}/sessions/              — owner logs and limited team summaries
```

---

## 5. E2B Integration

### Template Building (`builds.py` + `cloud.py`)

1. Admin inspects the repo and saves services (`postgres`, `redis`, `mysql`), install/migration/startup commands, preview port, and encrypted env.
2. `builds.start()` bumps `setup_revision`, sets `BUILDING`, and runs the build in a background pool (30-min stale-build expiry).
3. `cloud.runtime()` builds a `Template` from `node:22-bookworm`:
   - Installs `git`, `curl`, `python3`, `python3-venv`, `xvfb`, `x11vnc`, `websockify`, `chromium`, plus selected DB/cache packages
   - Creates `/opt/venv`, installs `bun`, `pnpm`, `yarn`, and creates unprivileged `worker` and `viewer` users
4. `Template.build()` produces a template alias (`cloud-agent-<project>-<revision>`), boots a fresh 15-minute sandbox with `allow_public_traffic: False`, restores the inspected commit pack, verifies services and HTTP startup, and marks the project `READY`.

### Sandbox Lifecycle (`worker.py` + `sandbox.py` + `display.py`)

- **Start:** verify repo ID & default branch → fetch exact SHA → create `cloud-agent/<session-id>` branch → `Sandbox.create()` → restore Git objects → start services + app → start Xvfb/x11vnc (`5900`) + websockify (`6080`) for private noVNC preview.
- **Code-only path:** skips E2B completely; `checkout.py` checks out the exact pinned commit into a temporary local Git workspace, and `preview.py` serves escaped text over `/sessions/{id}/code/`.
- **Stop & cleanup:** removes the local workspace or kills the E2B sandbox on stop, PR creation, discard, or deadline expiry. History and review evidence remain in the DB.
- **Recovery:** worker claims sessions with time-bounded leases and writes `WorkerPulse`. Restarting the worker sweeps expired leases and cleans up finished runs.

---

## 6. Agent Architecture (the core)

**The agent loop runs in the Python worker, not inside the sandbox.** Only the scoped tool script (`apps/server/core/agent/tools.py`) runs inside E2B via `sandbox.commands.run()` as `worker` in `/workspace` with `/opt/venv/bin/python -I`:

```python
# apps/server/core/sandbox.py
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
```

**Providers (`provider.py`):**

- Supports OpenAI, OpenRouter, and Vercel AI Gateway chat completion endpoints (streaming SSE)
- Personal mode locks to `openrouter/free` with zero price caps and a `4096`-token output limit (`1200` tokens default for paid routes)
- At most **10 model requests per turn**; budget is reserved atomically before each request
- Truncated or malformed batches on the free route share **1 retry per turn**; partial tools never run

**Tools (`tools.py`):**

- `list_files`, `search`, `read_file` — read-only, independent reads can run in parallel
- `edit_file` — unique literal string replacement inside allowed files
- `create_file` — new UTF-8 text/source file (max 12,000 bytes, up to 10 added files per session). Code-only allows any safe relative path (including new subfolders); E2B restricts new files to project edit patterns
- `run_check` — static `heading` check (code-only/static) or repo test suites (`pytest`, `npm`) in E2B
- `run_command` — E2B only; pauses for explicit human approval before running

**Command approval flow (`commands.py`):**

1. Worker stores the proposed command, releases the worker lease, and sets status to `Awaiting command approval`
2. UI shows the exact command and expiry (**4 minutes** or session deadline, whichever is first)
3. Owner (must still be team `ADMIN`) clicks **Approve once** or **Deny and stop**
4. Server verifies and consumes the ticket atomically; worker rechecks access, turn, revision, and sandbox, runs the command as `worker` with a 90s timeout, redacts output, and feeds it back to the model

**System prompt & redaction:**

- Treats file contents and tool output as untrusted data, tells the model never to disclose secrets, enforces allowed edit patterns, and forbids claiming success without a tool result
- Redacts saved secret values from prompts, drafts, and tool output before sending to the provider or UI

---

## 7. WebSocket Architecture

**Paths:**

- `/ws/sessions/{id}/` — read-only JSON state stream
- `/ws/sessions/{id}/preview/` — private binary bridge to E2B's noVNC (`6080`) display

**Auth:** ASGI handler checks `Origin`, `Host`, HTTPS (in production), session cookie, and workspace visibility. Unauthorized sockets close with `4403`. No socket can trigger writes or publish changes.

### Snapshot Payload (server → client)

- `status`, `version`, `current`, `busy`
- `approval` — pending command ticket, command text, and expiry (if paused)
- `progress`, `draft` — live status label and streaming reply draft
- `cost`, `tokens` — cumulative estimated cost and token total
- `entries` — up to 100 recent `{role, content, engine, tool}` messages

### Flow

1. Client connects to `/ws/sessions/{id}/` with its login cookie
2. Server polls DB every `0.45s` while `busy` (or `1.5s` when idle) and sends a snapshot only when state changes
3. User submits chat / cancel / command decision over CSRF-protected `POST /sessions/{id}/chat/`
4. Worker claims the turn, streams `draft` and `progress` updates into the DB, and saves final messages + token usage
5. Client renders live updates and reconnects with backoff; reopening history loads older messages independently

---

## 8. GitHub Integration

- **Auth:** GitHub App installation (`PyJWT` + installation tokens) for shared teams, or personal token (optional for public reads, scoped for publishing) stored encrypted in `PersonalConnection`
- **Identity pinning:** verifies `github_repo_id` and `default_branch` at launch; mismatches stop launch immediately
- **Branch creation:** creates `cloud-agent/<session-id>` from the exact fetched commit SHA
- **Tree reconstruction (`changes.py`):** collects permitted edits and recorded additions, rebuilds regular `100644` blobs on top of the original pinned Git tree in a separate area, rejects unsafe content and oversized diffs
- **PR creation (`publish.py`):** requires a passing check, matching ticket, unchanged tree, and explicit user approval; reconciles partial pushes on retry so retries create one PR
- **Merge (`publish.py`):** separate admin click; verifies repo, PR, target branch, and commit SHA, then records `merge_sha` and marks outcome `COMMITTED_TO_MAIN`
- **Post-merge base:** next new session resolves the current default branch automatically without mutating any running session's base

---

## 9. Security & Guardrails

- **Vault encryption:** secrets (model keys, GitHub tokens, E2B keys, project `.env`) encrypted separately with `cryptography` and rotatable via `manage.py rotate_vault`
- **Best-effort secret scanning:** blocks recognized credentials and saved secret values in shared team/project forms before persisting or echoing errors
- **Access isolation:** owner and membership checks on pages, APIs, code dialog, preview, and WebSockets; revoking membership immediately drops access
- **Safe file rules:** blocks hidden files, credential filenames (`.env`, `.pem`, `.key`, `secrets`, etc.), symlinks, reserved Windows names, and base-tree collisions
- **Strict tool validation:** entire tool call batch is decoded and validated (known tool, exact fields, string values, unique call IDs, no credentials) before the first tool executes
- **Budget & time limits:** atomic cost reservation before every model call, zero price caps for `openrouter/free`, explicit E2B approval, and hard session deadlines (60 min default)
- **Idempotency & stale approvals:** unique `request_id` prevents duplicate launches; `Review.ticket` + tree hash invalidate approvals after any new edit or turn

---

## 10. Implementation Order

| Phase  | What                                                                                                      | Depends On |
| ------ | --------------------------------------------------------------------------------------------------------- | ---------- |
| **1**  | Django monorepo, migrations, local login + allauth config, React shell, `/auth/me`                        | —          |
| **2**  | Teams, roles, hashed invites, GitHub App/repo listing, project CRUD, encrypted keys & env                 | Phase 1    |
| **3**  | Repo inspection, setup revision, service selection, E2B template build + clean boot check                 | Phase 2    |
| **4**  | Durable jobs, worker leases, per-session branch & E2B/local workspace, conflict warning, timeout/cleanup  | Phase 3    |
| **5**  | Chat persistence, OpenAI/OpenRouter/Vercel adapters, tool loop, budget caps, WS stream, recovery          | Phase 4    |
| **6**  | Code dialog, line references, original diff overlay, private E2B noVNC browser bridge                     | Phase 4–5  |
| **7**  | Review tree reconstruction, checks, approved PR creation, separate merge approval, discard & retry safety | Phase 5    |
| **8**  | Owner history, limited team activity, search, tool drill-down, reports, delete & friendly errors          | All        |
| **9**  | PostgreSQL concurrency tests, rate windows, ops probes, `rotate_vault`, Docker, CI & K8s manifests        | All        |
| **10** | Personal single-owner mode, local HTML snapshot editing, `openrouter/free` route, optional E2B            | Phase 9    |

---

## 11. Key Packages

**Backend:** `Django`, `django-allauth[socialaccount]`, `python-dotenv`, `psycopg[binary]`, `cryptography`, `PyJWT`, `requests`, `e2b`, `uvicorn`, `websockets`

**Frontend:** `react`, `react-dom`, `typescript`, `vite`, `@playwright/test`

**Shared:** Python `TypedDict` contracts in `packages/shared/contracts.py`

---

## 12. Verification Plan

Run the automated suite with disposable data. Live provider checks are separate, explicitly approved runs.

1. **Auth:** sign in → verify cookie & `/api/v1/auth/me` return user → logout → same endpoint returns `401` (live Google/GitHub OAuth still open).
2. **Teams:** invite member → accept once → verify roles (`403` on project create for Member, `404` on another owner's private session).
3. **Project setup:** inspect repo → configure runtime & services → reach `READY` → confirm editing settings invalidates readiness.
4. **Session start:** verify default branch & pinned SHA → create unique branch → open Code dialog → confirm chat unlocks (live React noVNC run still open).
5. **Chat:** send task → verify filtered output, scoped edit, and malformed-batch/truncation handling → verify Code dialog refreshes and draft stays intact.
6. **Review & PR:** require passing check → bind ticket to tree → push & open PR → cleanup workspace → separately approve merge (full E2B-to-PR single run still open).
7. **Cost tracking:** run 3 simulated turns (1,000 in / 250 out at USD 1 & 2 per million) → confirm `3,750` tokens and USD `0.004500` persist across navigation.
8. **Conflict warning:** launch two sessions on the same project → confirm warning & acknowledgement → stop second session without affecting the first.
9. **History:** finish and clean up a session → search by project/title/branch/SHA → confirm team view hides private chat and patch.

---

## Live checklist test · 17 December 2026

Verified end-to-end on a personal code-only session starting from [`455a76d`](https://github.com/31sarthak/test-cloud-agent/commit/455a76da77644b7cf9499d6ea8bb4d6917f98249) using `openrouter/free` (first reply ended early; resubmit edited `index.html` with 13 additions and passed the heading check — 12,279 in / 4,210 out tokens, USD 0 estimated).

- **Review tree:** `916ac652056ba793a1b6c7b08f4a05b897ee9e46` (verified separately in a loopback browser for empty list, existing items, check/uncheck persistence across reloads, counts, no duplicates, and delete).
- **Publish:** pushed [`28cff5c`](https://github.com/31sarthak/test-cloud-agent/commit/28cff5c6a35f498ea1ece1fe5d9eefa8088ce1e4) to `cloud-agent/313fac77b1be46fcbf36edb8fbec56aa`, opened [PR #3](https://github.com/31sarthak/test-cloud-agent/pull/3) against `main`, cleaned up workspace (`COMPLETED` / `PR_CREATED`).
- **Merge:** separate approval merged PR #3 at [`81f36ad`](https://github.com/31sarthak/test-cloud-agent/commit/81f36ad487f5462ae669df157774bee85257440e) (`COMMITTED_TO_MAIN`). Merge parents matched `455a76d` + `28cff5c` and tree matched `916ac65...`.
- **Follow-up session:** **Verify checklist after PR #3** branched cleanly from `81f36ad` (byte-identical HTML). A read-only `openrouter/free` turn verified the task & unchecked state (2,540 in / 417 out tokens, USD 0 estimated).

---
