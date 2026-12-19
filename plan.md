# Cloud Agent engineering plan

## Context and goals

Build a Python service that turns a request about an existing repository into a tested, reviewable change. A user should be able to start a session, describe the task and see what changed without handling Git credentials in chat. Publication and merging require human approval.

Start with the [product specification](spec.md) for the user journey. Use this plan to identify the component responsible for each step and the [code walkthrough](docs/04-code-walkthrough.md) to follow the implementation.

## Technology stack

| Layer | Choice | Reason |
| --- | --- | --- |
| Browser | React, TypeScript and Vite | Share session types and controls across live and historical views. Build a single same-origin client. |
| Server | Python, Django, ASGI, allauth | Reuse authenticated sessions, CSRF checks, migrations and ORM access controls across HTTP and sockets. |
| Storage | SQLite for a single owner, PostgreSQL for hosted concurrency | Store work requests, leases and evidence durably. Test both database paths. |
| Execution | Python worker, Git and optional E2B | Keep model calls and publication authority outside repository code. |
| Verification | Django tests, browser tests and controlled live checks | Split reproducible regression coverage from provider availability and account costs. |

## 1. Repository structure

```text
apps/server/
  settings.py, urls.py, asgi.py       Runtime policy, routes and socket authentication
  core/
    models.py, migrations/            Ownership, durable jobs and review evidence
    views.py, teams.py, connections.py   Accounts, organizations and provider setup
    inspection.py, setup_views.py, builds.py, cloud.py   Detection and template verification
    sessions.py, worker.py, checkout.py  Launch, quotas, branch identity and cleanup
    agent/                            Chat submission, provider stream, tools and execution
    preview.py, display.py, sandbox.py  Authorized source reads and private E2B display
    changes.py, review.py, publish.py  Tree reconstruction, checks, push, PR and merge
    history.py, operations.py         Search, activity, health and metrics
    tests/                            Server and isolation tests
apps/web/
  src/pages/, src/components/         React screens and reusable controls
  templates/, static/                 Document shell, auth adapters and browser assets
  tests/                              Disposable two-account browser walkthrough
packages/shared/                      Public response contracts
.github/workflows/, deploy/           CI and optional deployment
```

## 2. Data model

```mermaid
erDiagram
    USER ||--o{ MEMBERSHIP : holds
    ORGANIZATION ||--o{ MEMBERSHIP : grants
    ORGANIZATION ||--o{ INVITE : issues
    ORGANIZATION ||--o{ PROJECT : owns
    USER ||--o{ CODING_SESSION : starts
    PROJECT ||--o{ CODING_SESSION : scopes
    CODING_SESSION ||--o{ CHAT_MESSAGE : records
    CODING_SESSION ||--o| REVIEW : checks
    USER ||--o| PERSONAL_CONNECTION : configures
    USER ||--o| PERSONAL_KEY : provides
```

| Record | Important fields and constraints |
| --- | --- |
| Membership and invite | Unique user and organization pair, administrator or member, hashed invitation token, expiry and acceptance time |
| Project | Repository identity, default branch, setup revision, inspected SHA, template status, allowed files, instructions, encrypted environment, limits. One repository per organization. |
| CodingSession | Owner, project, unique request ID, branch, immutable launch base, runtime choice, deadline, lease, pending turn, cost counters and outcome |
| ChatMessage | Ordered user, assistant and system events. Routing metadata identifies how a turn ran. Secrets stay out of page data. |
| Review | One current review per session. Stores patch, tree, suite, result, approval ticket, candidate, PR and merge evidence. |
| RateWindow and WorkerPulse | Request counters and heartbeat. A stale heartbeat makes the service unready. |

[Models](apps/server/core/models.py) define persistence. The [migration guide](docs/02-implementation.md) explains upgrades. Back up the database and protect its decryption material separately.

## 3. HTTP contracts

Django routes split read APIs from browser forms. Browser writes carry a CSRF token and return a redirect or field errors. A refresh GET with `X-Cloud-Page: 1` requests scoped page data. A GET never starts a workspace.

| Method | Path | Effect |
| --- | --- | --- |
| GET, POST | `/accounts/login/`, `/accounts/signup/` | Account entry through allauth |
| GET | `/auth/me`, `/api/v1/auth/me` | Current user or 401 |
| POST | `/api/v1/auth/logout` | Revoke the login session |
| GET | `/api/v1/orgs`, `/api/v1/orgs/{org}/projects`, `/api/v1/orgs/{org}/repos` | Authorized organization and repository views |
| GET, POST | `/settings/connections/`, `/settings/key/` | Manage scoped provider credentials |
| GET, POST | `/teams/{org}/projects/{project}/setup/` | Inspect, apply, enable code-only editing or verify a build |
| GET, POST | `/sessions/new/` | List eligible projects or enqueue an idempotent launch |
| POST | `/sessions/{id}/chat/` | Submit a task to the displayed engine or cancel the current turn |
| GET | `/sessions/{id}/code/?file=…` | Owner-only source list and selected file. Includes original text when edited. |
| GET, POST | `/sessions/{id}/review/` | Read evidence or request a check, publication or merge |
| POST | `/sessions/{id}/stop/`, `/sessions/{id}/delete/` | Request cleanup or delete eligible history |
| GET | `/api/v1/sessions`, `/api/v1/orgs/{org}/sessions`, `/api/v1/search` | Private history, limited team summaries and scoped search |

See [server routes](apps/server/urls.py) and [workspace routes](apps/server/core/urls.py) for the full list.

## 4. Frontend routes and empty states

| Screen | Entry point | Behavior |
| --- | --- | --- |
| Board | `/dashboard/` | Board or list, status, recent sessions and the next setup action. A solo owner can connect GitHub directly. |
| Team and project | `/teams/`, `/teams/{org}/projects/{project}/` | Membership, setup, instructions, edit scope and limits |
| Launch | `/sessions/new/` | Preselect one project. Show the branch, remaining choices and time limit. Keep title optional. |
| Session | `/sessions/{id}/` | Chat, source, optional preview, progress and clock while running. A report replaces the workspace after cleanup. |
| Review | `/sessions/{id}/review/` | File changes, evidence, current base and separate approvals |
| History | `/history/`, `/teams/{org}/sessions/` | Owner logs or shared metadata. Revocation removes access. |

## 5. Setup and E2B

The administrator inspects the repository and checks the suggested services and commands. A setup revision prevents a stale build from overriding newer settings. Template verification starts a clean environment and checks the project. Setup readiness is distinct from the code revision.

At launch, resolve the current GitHub default branch. For interactive preview, allocate an isolated sandbox from the ready template, restore the exact Git objects, create a unique branch, supply the test environment and start the project. The browser stays inside E2B. Cleanup uses the sandbox identity and session tag. Code-only editing takes a smaller path through [checkout.py](apps/server/core/checkout.py) and [preview.py](apps/server/core/preview.py).

## 6. Agent architecture

```mermaid
sequenceDiagram
    actor User
    participant UI as React
    participant API as Django
    participant DB as Session records
    participant W as Worker
    participant M as Model
    participant T as Workspace tools
    User->>UI: Describe a change and press Send
    UI->>API: POST chat with selected provider
    API->>DB: Save prompt and claim turn
    W->>DB: Verify access, revision and time
    loop At most ten requests
        W->>M: Redacted context and allowed tools
        M-->>W: Complete answer or tool calls
        W->>DB: Record usage and progress
        opt Tool call
            opt Proposed E2B command or project test
                W->>DB: Save command and release worker
                API-->>UI: Show exact command and expiry
                User->>UI: Approve once or deny
                UI->>API: Submit decision and ticket
                API->>DB: Verify owner and consume pending decision
                break Denied or expired
                    API-->>UI: End task and keep earlier edits
                end
                W->>DB: Recheck access, turn, revision and sandbox
            end
            W->>T: Validate scope and execute
            T-->>W: Bounded result
        end
    end
    W->>DB: Save reply or error and release turn
    API-->>UI: Stream current state
```

The Python worker offers `list_files`, `search`, `read_file`, `edit_file` and `run_check`. It adds `create_file` where permitted and `run_command` only in E2B. An agent request to install dependencies, run a project script or execute repository tests pauses the turn for a separate decision. The worker resumes with the stored command after approval and sends a filtered result to the model. A replacement must match a unique existing string in an allowed file. Setup commands and the checks started manually in Review retain their separate controls. The worker limits output, redacts secrets and never exposes an arbitrary shell or publication tool to the model. For personal use [OpenRouter’s free router](https://openrouter.ai/docs/guides/routing/routers/free-router) can select different compatible models. A route name does not identify the underlying model. Only supported checks appear in the model schema. Malformed batches and truncated free responses share one retry per turn. The worker discards the rejected batch while keeping prior edits.

A code-only user can request a new text or source file directly. The worker validates the relative path against the full Git tree, creates missing parent folders and writes exclusively. Record the successful path in the session’s tool history. The Code dialog, subsequent turns and the review worker share this record. For E2B, enforce project edit patterns for new files too. Reject unrelated untracked sandbox files.

At review, check the proposed names against the pinned commit again. Rebuild new blobs as regular `100644` files on the full base tree. Reject sensitive content and stale evidence. Bind publication to the reviewed tree, then verify the PR and require separate merge approval. Same-owner sessions under the same project revision reopen files from earlier confirmed merges.

The conversation is centered. Open **Code** beside **Review changes** to inspect session files. Closing the dialog preserves the draft. A line reference, double-clicked prompt, menu action or suggestion never submits text. The browser tests exercise draft retention, keyboard submission, touch alternatives, source comparison and the simulated approval flow.

## 7. WebSocket and preview flow

`/ws/sessions/{id}/` is a read-only stream. The ASGI handler checks origin, host, login and access. Snapshots include state, current revision validity, progress, draft, token counts, estimated cost and up to 100 recent messages. The client reconnects with backoff. Reopening history loads older messages independently.

`/ws/sessions/{id}/preview/` bridges the private E2B display. Code opens a dialog that fetches escaped text through the session code endpoint. The HTTP preview route was removed. The dashboard and review poll authorized page data. No socket can authorize publication.

## 8. GitHub integration and review

1. Confirm repository ID and default branch. Refuse unexpected identity changes. Fetch the resolved SHA and create `cloud-agent/{session-id}`.
2. Collect permitted changes. Reconstruct a tree from the original Git objects in a separate working area. Reject unsupported paths, unsafe content and oversized diffs.
3. Save check results against that exact tree. A new task invalidates evidence. A retry rechecks the ticket, access, base, target and tree.
4. A user-approved push creates a branch and PR. Reconcile partial progress before retrying. Cleanup preserves the report. A separate approval can merge the verified PR.
5. Verify the next session uses the latest default branch. Never rewrite a running session’s base during review.

## 9. Guardrails and recovery

| Risk | Control | Verification |
| --- | --- | --- |
| Another user opens a session URL | Owner and membership checks on pages, tools, preview and sockets | Attempt cross-account access and revoke membership mid-session |
| Duplicate launch or parallel work | Request identity, transactional quotas, separate branches and conflict acknowledgement | Submit one launch twice, then submit a distinct second request |
| Misleading agent result | Reject built-in commands on GitHub, log provider and tool events, require a checked diff | Submit a missing engine and a truncated tool call. Neither may change a file. |
| Unexpected spend | Zero price caps in personal mode, explicit E2B approval, deadline and turn limits | Reject paid routing and unapproved allocation |
| Worker interruption | Time-bounded claims, stale turn recovery, retryable cleanup and readiness probe | Stop a disposable worker, observe readiness, restart and verify cleanup |
| Stale approval | Tree, candidate and ticket validation | Change the file after a check and attempt to publish an old review |

## 10. Implementation order

| Phase | What we build | Demonstration that ends the phase |
| --- | --- | --- |
| 1 • Identity | Python monorepo, relational schema and migrations, local login, GitHub and Google sign-in configuration, routed web shell, current-user API | Anonymous request fails, login survives refresh, logout revokes access. Run provider tests with simulated responses. |
| 2 • Teams | Organizations and roles, invitations and expiry, GitHub App install and repository listing, project create/edit/delete, encrypted key and environment management | An invited member sees only permitted projects. A different team cannot read them or change settings. |
| 3 • Setup | Guided setup chat, repository inspection, service selection, migrations, startup checks, template build log, ready/failed states and reconfigure | A failed setup blocks launch. A corrected build passes a clean boot and smoke test. |
| 4 • Execution | Durable jobs, worker leases, per-session branch and E2B sandbox, conflict warning, start/stop, timeout and cleanup | Two runs on one project cannot overwrite each other. A crashed launch is recovered or cleaned up. |
| 5 • Agent | Chat persistence, model adapters for OpenAI, OpenRouter and Vercel AI Gateway, tool loop, parallel independent reads, costs, progress sync, WebSockets, recovery | Observe a failed check, an edit and a passing check. Confirm refusal above budget. |
| 6 • Source and browser | On-demand code dialog, line references, original comparison and optional private E2B browser | Verify draft retention, access revocation, escaped source and disabled static rendering. |
| 7 • Review | Diff and test evidence, approved push and PR, optional authorized merge, discard, cleanup and retry safety | A retried submission creates one PR. Discard leaves the target branch untouched. |
| 8 • History | User and team history, session detail, tool result drill-down, stop/delete, friendly errors | Reopen a finished session after sandbox deletion and identify its branch, tests, cost and outcome. |
| 9 • Operations | PostgreSQL concurrency tests, quotas, audit logs, secret rotation, isolation checks, Docker, CI and Kubernetes deployment | Recover after a worker restart, deny cross-team access and check configured quotas. Hosted release remains a separate exercise. |
| 10 • Personal use | One local owner, repository link, local snapshot, OpenRouter free route, optional E2B browser | Verify cloud preview and GitHub publication as separate exercises. Verify the merge tree and cleanup. |

## 11. Key packages and checks

Install the versions pinned in [requirements.txt](requirements.txt) and [package-lock.json](apps/web/package-lock.json). Django and allauth handle requests and accounts. Uvicorn hosts ASGI. The E2B SDK controls sandboxes. Git preserves revision identity, requests streams model data, and React renders the screens. Playwright covers the browser workflow.

## 12. Verification plan

Run the [test suite](docs/02-implementation.md#12-verification-and-known-limits) with disposable data. The browser test exercises two accounts in an offline installation. Live provider evidence comes from separate, explicitly approved sessions. A test double verifies the app's handling of a response without exercising the external service.

| Workflow | Acceptance criteria | Evidence and limits |
| --- | --- | --- |
| Sign in | A session cookie identifies the current user. Logout makes the same identity endpoint return 401. | Browser and Django tests. Simulated OAuth callbacks cover state and PKCE. Live Google and GitHub sign-in remain open. |
| Teams | An administrator can invite a user once. Membership grants only the intended role. | Two-account browser flow. A member receives 403 on project creation and 404 on another owner's private session. |
| Project setup | Inspect, review configuration and verify the selected runtime. Changed settings invalidate readiness. | Practice builds and an earlier static project on E2B reached READY. Every new service stack needs its own startup check. |
| Session start | Recheck the default branch, pin one commit and create a distinct branch. Open the code reader and enable chat after startup. Check the optional preview. | Independent sample branches and a post-merge GitHub checkout passed. The React noVNC client still needs a live E2B run. |
| Chat | Accept one turn, filter output, apply a scoped edit and refresh open source files. | Browser tests exercise sample edits. An OpenRouter run edited a real HTML file. Regression tests cover malformed tool batches, redaction and cancellation. |
| Review and publication | Require a passing check, bind approval to the tested tree and open a PR. Clean up the session. Require another approval to merge. | Local Git, simulated PR responses and live static-session [PR #1](https://github.com/31sarthak/test-cloud-agent/pull/1) and [PR #3](https://github.com/31sarthak/test-cloud-agent/pull/3). A single E2B-through-publication run remains open. |
| Usage | Retain cumulative input, output and estimated model cost after navigation. | Three simulated turns of 1,000 input and 250 output tokens at USD 1 and 2 per million total 3,750 tokens and USD 0.004500. Sandbox billing is separate. |
| Concurrent work | Warn before a second launch on the same project. Recheck on submission. Keep branches independent. | A second account confirmed the warning and stopped its own session without interrupting the first. |
| History | Search completed work by project, title, branch or Git ID. Limit team summaries to shared metadata. | Database and browser coverage includes pagination, revocation and private reports. |

### Session invariants

- **Source.** Each GitHub launch verifies the repository ID and resolves the configured default branch. A changed default branch requires a settings review. Existing work keeps its original base.
- **Runtime.** A compatible personal project can use code-only editing even when E2B is locked. An interactive launch requires current access and explicit approval. GitHub tasks require a connected model.
- **Deadline.** Personal code-only sessions last 60 minutes. Other sessions use the project limit. Startup and idle time count. The last five minutes trigger a warning. The worker removes temporary resources when time expires.

## Live checklist test · 17 December 2026

The session started from [455a76d](https://github.com/31sarthak/test-cloud-agent/commit/455a76da77644b7cf9499d6ea8bb4d6917f98249). An initial OpenRouter reply ended early after a file read. A resubmission completed a real edit and a heading check. The session recorded 12,279 input and 4,210 output tokens at an estimated USD 0. Incomplete streams may omit usage.

Review saved a one-file patch. Reapplying it to the base produced tree `916ac652056ba793a1b6c7b08f4a05b897ee9e46`. A separate loopback browser test of the reviewed HTML verified a fresh list, existing saved items, check and uncheck across reloads, counts, no duplicates and deletion. Cloud Agent then published and merged the reviewed change.

| Verification | Observed result |
| --- | --- |
| Publish | The worker pushed [28cff5c](https://github.com/31sarthak/test-cloud-agent/commit/28cff5c6a35f498ea1ece1fe5d9eefa8088ce1e4) to `cloud-agent/313fac77b1be46fcbf36edb8fbec56aa` and opened [PR #3](https://github.com/31sarthak/test-cloud-agent/pull/3) against `main`. Only `index.html` changed, with 13 additions and no deletions. |
| Cleanup | The first session reached `COMPLETED` with outcome `PR_CREATED`. Its working directory was removed. |
| Merge | A separate approval in the saved review merged the PR at 00:25:06 IST on 17 December 2026 (18:55:06 UTC on 16 December). GitHub and Cloud Agent both recorded [81f36ad](https://github.com/31sarthak/test-cloud-agent/commit/81f36ad487f5462ae669df157774bee85257440e). The outcome became `COMMITTED_TO_MAIN`. |
| Git integrity | The merge parents were `455a76d` and `28cff5c`. The merge tree matched the approved tree above. |
| New session | **Verify checklist after PR #3** created a different branch from `81f36ad`. Its checked-out HTML matched the reviewed file byte for byte. Setup still recorded `3e75d55`. |
| Agent | A read-only `openrouter/free` turn searched the source, identified the exact task and initial unchecked state, and ran a passing heading check. It recorded 2,540 input and 417 output tokens at estimated USD 0. No edits followed. |
| Browser | The merged checkout served on an isolated loopback origin retained both checkbox states across reloads. The remaining count went from 1 to 0 to 1. Reloads created no duplicates and deletion persisted. |

The browser ran the verified HTML separately because the code-only workspace never runs scripts. No E2B launch, paid model fallback or deployment was involved.

## Release checklist

Run migrations, verify startup and test the release artifact with fresh data. Exercise a failed launch, cancellation, worker restart, lost membership, expired session, moved base branch and interrupted publication. Verify that a retry preserves the approved commit and never silently publishes new work.

The [CI workflow](.github/workflows/ci.yml) checks pull requests and pushes to `main`. Production rollout requires manual dispatch with deployment enabled on `main` and configured infrastructure. Review [hosting assumptions](docs/03-decisions.md#hosting-cloud-agent) before changing where the processes run.

Before public rollout, test real OAuth accounts, private repository access, GitHub App publication, a complete E2B-to-PR session, the container build, hosted CI, recovery from backup and an isolated deployment. Record startup latency, time to first response, time to passing check and per-task cost under representative load. The local results establish functional behavior only.

For hands-on review, use the [test instructions](docs/02-implementation.md#12-verification-and-known-limits) and [exercises](docs/02-implementation.md#13-practice-exercises-for-the-final-review).
