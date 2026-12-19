## Building Cloud Agent
Cloud Agent is a web app that lets you pick a GitHub repo, describe a small change in chat, inspect the exact diff, and approve a PR before anything gets pushed.
A developer sets up the repo once. After that, you can spin up isolated sessions without touching Git credentials in chat.
It is different from a black-box coding tool in the sense that every edit stays reviewable, every E2B command needs approval, and publishing and merging are always two separate human clicks.

## Tech stack
 - Python 3.12 + Django 5.2 (with `django-allauth` and Uvicorn ASGI) for the backend
 - React 19 + TypeScript + Vite for the frontend
 - SQLite for local/personal use, PostgreSQL (`psycopg`) for shared hosting
 - Custom CSS + local fonts/icons (`apps/web/static/`) for styling
 - Python worker + Git + optional E2B (`e2b`) for execution and browser preview
 - WebSockets (`websockets`) for live session updates and noVNC display bridging

## Architecture
### Account and team setup
 - Cloud Agent supports both a **Personal installation** (single owner, automatic Personal workspace, one linked GitHub repo) and a **Shared installation** (organizations with roles, invites, and GitHub App installation).
 - In shared mode, a developer signs up, creates a team, links the GitHub App (selecting which repos to grant access to), and invites teammates by link/email as Admin or Member.
 - Sharing a team never shares a session owner's chat, browser display, model key, or private patch.
 - Every user brings their own model key (BYOK), stored encrypted with a separate vault key. In personal mode, this uses an OpenRouter key locked to `openrouter/free`. In shared mode, it uses the configured provider (`openai`, `openrouter`, or `vercel`) and model.

### Project setup
 - Every project needs a one-time setup before anyone can start a session:
  - Inspect the repo to detect stack, files, and setup revision (`setup_report` + inspected commit SHA).
  - Configure allowed file patterns, instructions, startup/install/migration commands, required services (`postgres`, `redis`, `mysql`), preview port, encrypted `.env`, time limit, and budget cap.
 - For an eligible personal HTML project (`index.html`), you can skip the cloud build and mark it ready for **code-only** editing with zero E2B cost.
 - For interactive cloud projects, setup builds an E2B template from `node:22-bookworm` with the selected services plus Chromium/noVNC, boots it fresh, and checks that the app comes up cleanly.
 - Changing settings bumps `setup_revision` and invalidates readiness, so stale builds can never override newer settings.

### Starting a session
 - Click **New session → Start session** on a ready project. A title is optional.
 - The worker verifies the linked GitHub repo ID and default branch, grabs the latest commit SHA, and creates a dedicated branch (`cloud-agent/<session-id>`). New commits on GitHub never silently change a running session.
 - Running two sessions on the same project shows a conflict warning you have to acknowledge first, since separate branches can still conflict.
 - There are three session modes:
  - **Code only** — temporary local Git workspace, creates/edits permitted text and source files, runs static heading checks. No project execution, no E2B cost, 60-minute limit in personal mode.
  - **E2B browser** — spins up the project's E2B template, restores the exact Git objects, starts the app, and shows Chromium inside E2B over a private noVNC WebSocket bridge.
  - **Sample project** — bundled practice pages (`shop.html`, `docs.html`) so the full workflow and tests run offline without provider keys or GitHub publishing.
 - Inside a session, the chat is centered and **Code** opens as a dialog next to **Review changes** so you can browse source files, compare originals (`Show original`), spot new files (`New in session`), and click line numbers to drop references into your draft without losing it.

### While chatting
 - You describe what you want and press **Send** (or `Ctrl+Enter` / `Cmd+Enter`; `Enter` adds a newline). Double-clicking an earlier message or using its menu copies/reuses it without sending.
 - The Python worker runs up to 10 model requests per turn. It only exposes safe, scoped tools: `list_files`, `search`, `read_file`, `edit_file`, `create_file`, `run_check`, and (in E2B only) `run_command`.
 - In code-only mode, the agent can create new relative text/source paths directly (including missing subfolders, up to 10 new files), while existing files stay locked to the project's allowed patterns. Hidden files, credential paths, symlinks, and collisions with the base tree are blocked.
 - In E2B mode, any agent-requested `run_command` or repo test (`npm`, `pytest`) pauses the turn and asks the owner (with current Admin access) to click **Approve once** or **Deny and stop**. Approvals expire in 4 minutes or at the session deadline. Commands run as `worker` in `/workspace` with a 90-second timeout.
 - Every tool batch is validated before the first tool runs. Incomplete/truncated responses and malformed batches on the free route share one retry per turn without running partial tools. No paid fallback exists.
 - The session clock starts at creation (including setup and idle time) and warns in the final 5 minutes. Closing the tab doesn't stop the worker.

### After the changes are done
 - Open **Review changes → Run check and show diff** to run the check and build the exact bounded patch and Git tree from the pinned base commit.
 - Any new chat turn invalidates the previous review evidence.
 - From Review you have three clear choices:
  - **Push and open PR** — verifies the passing check, ticket, unchanged tree, and access, pushes the session branch, opens a PR, and cleans up the workspace/sandbox.
  - **Merge** — a separate explicit admin click after verifying the repo, PR, target branch, and commit. Records the merge SHA and sets outcome to `COMMITTED_TO_MAIN`.
  - **Discard / Stop** — removes temporary files or kills the sandbox. Existing remote commits stay untouched.
 - After a merge through Cloud Agent, the next new session automatically starts from the updated default branch (the recorded merge commit if nothing newer landed).
 - **History** lets you search finished sessions by project, title, branch, outcome, or Git ref even after cleanup. Team activity only shows limited metadata.

## List of frontend pages
 - Home / Auth pages (`/`, `/accounts/login/`, `/accounts/signup/`) — landing page and allauth sign-in/sign-up (served through the same React shell).
 - Dashboard (`/dashboard/`) — board/list of projects, statuses, recent sessions, and next setup step.
 - Teams & team pages (`/teams/`, `/teams/new/`, `/teams/join/`, `/teams/{org}/`) — create/edit teams, invite members, manage roles, and link GitHub.
 - Project & setup pages (`/teams/{org}/projects/{project}/`, `.../setup/`) — inspect repo, configure services/commands/edit scope/limits/env, enable code-only mode, or build & verify E2B template.
 - Settings pages (`/settings/connections/`, `/settings/key/`, `/privacy/`) — manage personal GitHub/E2B connections and encrypted model API key.
 - New session page (`/sessions/new/`) — pick a ready project (preselected when there's only one), optional title, branch check, conflict warning, and start.
 - Session page (`/sessions/{id}/`) — chat, progress/cost/timer, **Code** dialog, optional E2B noVNC browser preview, and command approval prompt.
 - Review page (`/sessions/{id}/review/`) — run check, inspect exact diff and tree, approve **Push and open PR**, separately approve **Merge**, or discard.
 - History & report pages (`/history/`, `/teams/{org}/sessions/`, `/sessions/{id}/`) — searchable owner logs, limited team summaries, and post-cleanup reports.
