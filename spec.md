# Cloud Agent product specification

## 1. Purpose and users

Cloud Agent lets a project owner describe a small change, see what happened and decide whether to publish it. A developer prepares the repository once. A reviewer can inspect the exact changed lines and the evidence behind them. A teammate can follow outcomes without access to private conversations.

This specification describes the behavior users can expect from Cloud Agent. The [engineering plan](plan.md) defines the implementation and [verification criteria](plan.md#12-verification-plan). The [code walkthrough](docs/04-code-walkthrough.md) connects those behaviors to their source files.

## 2. A complete example

A project owner wants a new checkbox on a task list. The repository already saves tasks in the browser. Overwriting that saved list would lose user data.

1. Connect the repository and verify the branch. Inspect the project once, choose a runtime and connect a model.
2. Choose **New session → Start session**. One ready project is preselected. A title is optional. The header identifies the exact starting commit.
3. Ask the agent to add “Complete cloud-agent project” once, initially unchecked, while keeping existing items. Read the disclosure beside **Send**. Sending a task authorizes the displayed provider to process that turn.
4. Watch the file reads, edits and tests. An agent answer explains what it attempted. A Git diff shows what changed. A browser interaction establishes whether a checkbox works.
5. Check the item, reload, uncheck it and reload again. The remaining count must match the list. Deleting the task must keep it gone. Test both an empty browser profile and one with existing tasks.
6. Choose **Review changes → Run check and show diff**. Verify the base, file, test scope and exact change. Leave it unpublished, approve a branch and pull request, or discard. Merging is a separate decision.
7. After merging, start a new session on the same project. Confirm that its base matches the current GitHub default branch. If no later change has landed, this is the recorded merge commit. Inspect the task before asking the agent for another edit.

**Verified example** — Cloud Agent published [PR #3](https://github.com/31sarthak/test-cloud-agent/pull/3) from `455a76d` and merged it at [81f36ad](https://github.com/31sarthak/test-cloud-agent/commit/81f36ad487f5462ae669df157774bee85257440e). The first session retained its original base. The new session opened the merged source automatically. The [live test record](plan.md#live-checklist-test--17-december-2026) includes the exact tree and browser results.

**Acceptance condition** — A passing page heading check alone cannot establish step 5. Code-only sessions never execute JavaScript. Use a separately reviewed browser test or an approved interactive sandbox for that evidence.

## 3. Setup and permissions

| Responsibility | Personal installation | Shared installation |
| --- | --- | --- |
| Identity | One account, with a Personal workspace created when opening the linked project | Django accounts with optional configured OAuth providers |
| Repository | One linked GitHub repository. Public reads can work without a token. Publishing needs scoped permissions. | Organization GitHub App installation with selected repositories |
| Project settings | The owner configures file scope, limits and runtime | An administrator manages setup, membership, test credentials and connections |
| Session | Owner chat, private source and optional browser, review and history | GitHub sessions require administrator access in this implementation. A member can use eligible sample projects and see team activity. |
| Model | The owner’s OpenRouter key, restricted to `openrouter/free` | The configured provider and model with a matching user key and configured rates |

A team is an access boundary. A solo user can proceed with the automatically created Personal workspace. Sharing a project never grants another user a session owner's chat, display, model key or private patch.

Shared team and project forms check for recognized credentials and saved secret values before displaying errors or persisting changes. A blocked submission clears the proposed values. Store secrets in Connections or the encrypted environment field. Detection is best effort. Shared titles, setup commands and instructions must be safe to show to others.

## 4. What runs where

```mermaid
flowchart LR
    U[React client] -->|HTTPS or loopback HTTP| D[Django ASGI]
    D -->|Session state and display| U
    D <--> B[(SQLite or PostgreSQL)]
    W[Python worker] <--> B
    W -->|Current branch and Git objects| G[GitHub]
    W -->|Approved turn| M[Model provider]
    W -->|Read and edit allowed files| F[Temporary Git workspace]
    W -->|Approved build or interactive session| E[E2B]
    D -->|Private display bridge| E
    W -->|Approved push, PR or merge| G
```

The server location, the session runtime and the model provider are independent choices. Running Django on your laptop keeps the session database there. GitHub still supplies source and OpenRouter still processes the submitted task. Code-only sessions use no E2B machine.

**Start in chat.** Describe the goal and acceptance criteria in the centered prompt. Enter inserts a line break. Ctrl+Enter or Cmd+Enter sends a task. Expand a group of steps to see the underlying tool results. Double-click your earlier message to append it to the draft. Right-click the message or use its three-dot button for copy and reuse. These actions never send a task.

**Code** opens beside the **Review changes** button. The dialog reads eligible source files from the pinned commit and overlays working files. Choose **Show original** for a changed file or look for **New in session**. With a connected model and idle session, click a working file’s line number to append its location to the prompt. Escape closes the dialog without losing the draft. **Review changes** opens a separate check and approval flow with a return link to chat.

| Session type | What the agent can edit | What the user sees | Time and cost |
| --- | --- | --- | --- |
| Code only | Create supported text and source files in the root or a subfolder, edit them and edit permitted existing files | Source, edits and heading checks. No project execution. | 60 minutes in personal mode. No E2B usage. |
| E2B browser | File tools follow project patterns. Approved scripts can affect other sandbox files and access the network. | Chromium inside E2B, with keyboard and pointer input relayed by the app | Explicit metered approval and project time limit. |
| Sample project | Bundled example files | A controlled example for demonstrations and automated tests | Fixed commands work without a provider. No GitHub publication. |

Code-only sessions start from a verified Git commit. Existing files stay subject to the project’s edit permissions. Ask for a new relative path directly in chat, for example `docs/usage.md`. The worker creates missing directories and records successful additions so follow-up turns can revise them. No extra permission checkbox is needed. Hidden files, credential paths, unsupported types, links and collisions with the starting tree are blocked.

Review includes only the tracked edits and recorded additions. New files are regular text blobs. Inspect the diff, approve **Push and open PR** and approve merging separately. After a merge through Cloud Agent, fresh sessions for the same owner, project and setup can edit the merged files. A new session before merge still starts from the default branch.

For an eligible personal HTML project with a ready cloud template, disabling E2B or removing the sandbox key leaves code-only editing available. The server rejects a cloud launch without access, even with a submitted confirmation. The worker checks access again before allocation. A project without a supported static file still needs a usable cloud runtime.

## 5. Project and session lifecycle

### Project preparation

Inspection identifies the stack, files and setup revision. The administrator reviews services, install and migration commands, startup instructions, preview port, test environment and edit scope. A cloud build has to boot successfully. An eligible static page can become ready without a build. Reconfiguration invalidates earlier setup.

```text
PENDING → BUILDING → READY
              ↳ FAILED → correct settings → rebuild
PENDING → READY  (eligible static page)
```

### Starting work

The launch request carries a unique ID. The server checks access, readiness, quotas, other active sessions and the selected environment. Duplicate submissions return the existing session. A second branch on the same project requires acknowledgement because independent edits can still conflict.

The worker verifies the linked repository identity and default branch, looks up its latest commit and fetches that exact SHA. A mismatched identity, renamed default branch or failed fetch stops launch. The setup SHA documents what was inspected. The session SHA records what was edited. New commits on GitHub never silently change a running session.

```text
STARTING → RUNNING → STOPPING → COMPLETED
     ↘ failure or deadline → cleanup → ERRORED or TIMED_OUT
```

Time runs from creation, including setup and idle time. A countdown warns during the final five minutes. Closing a browser tab does not stop the worker. At expiry the worker removes temporary files or the sandbox. History and saved review evidence remain. An expired session cannot resume unpublished work from its working directory.

## 6. Conversation and execution contract

- GitHub sessions have a single **Send** action. A missing model shows a connection prompt. A missing, mismatched or built-in engine cannot start a GitHub turn. The worker checks again before execution.
- A turn includes project guidance, recent conversation and tool output. A source excerpt may contain an entire small file. Avoid credentials and confidential data. A model can request tools but cannot grant itself approval.
- The worker permits listing, searching, reading, unique text replacement, scoped file creation and a static heading check. Only E2B sessions offer agent-requested development commands. Each agent-requested install, project script or repository test requires **Approve once** from the session owner with current administrator access. The decision expires after four minutes or at the session deadline, whichever comes first. **Deny and stop** ends the task and preserves earlier edits. The worker runs the stored command as `worker` in `/workspace` with a 90-second process timeout. GitHub publication requires separate approval. Independent reads can run together. Edits and tests run in order. A second task waits until the first finishes or is cancelled.
- The worker decodes and validates all tool arguments in a response before running its first tool. Unknown tools, unexpected fields, non-string values, missing or duplicate call IDs, recognized credentials and unsupported test choices block the batch. Earlier completed calls from previous steps still count.
- A turn allows ten model requests. The free route has zero price caps and a 4,096-token output limit per request. Incomplete responses cannot run partial tools. The model sees only the permitted checks. One retry per free turn can recover from truncation or malformed tool arguments within the same ten requests. Sensitive calls stop immediately. Unavailable or rate-limited models surface an error. There is no paid fallback.
- A new turn invalidates old review evidence. Cancellation may leave earlier successful edits. Inspect the diff before retrying or publishing.
- The cost display estimates model usage from reported tokens and configured rates. Missing usage can leave totals incomplete. Sandbox charges belong to a separate account.

## 7. Review, publication and history

| Decision | Required evidence | Result |
| --- | --- | --- |
| Run check | Current, idle workspace with permitted changes | A bounded patch, Git tree, check name, time and result |
| Push and open PR | Passing check, current ticket, unchanged tree and access, explicit approval | A dedicated branch and GitHub PR, followed by cleanup. A partial push can be reconciled on retry. |
| Merge | Separate administrator approval, verified repository, PR, target and commit | Recorded merge SHA and merged outcome after verification |
| Discard or timeout | Explicit stop or elapsed deadline | Working files removed. Existing remote changes remain. |

History lets the owner search by project, title, branch, outcome and Git references. Reports retain messages, tool events, recorded checks and estimates. Team views contain limited activity metadata. External changes on GitHub can make historical status stale. A new launch resolves the current branch independently.

## 8. Implementation and release boundaries

The UI is React and TypeScript. [app.html](apps/web/templates/app.html) supplies the document, escaped page data and React mount. Three one-line [account templates](apps/web/templates/account/) connect Django allauth to the same shell. The two pages in [fixtures](apps/server/core/fixtures/) supply independent example repositories. They serve different roles from the test repository’s own `index.html`.

The default development database and temporary directories belong to the installation. Encrypted credentials require a separate vault key. History and patches can contain readable source. Protect the database, keys, logs and backups. Disconnecting a key here leaves its provider-side status unchanged.

The [release checklist](plan.md#release-checklist) distinguishes verified local behavior from hosted work. [Implementation](docs/02-implementation.md) includes setup, recovery and test commands. [Decisions](docs/03-decisions.md) explains the tradeoffs.
