import { NextStep, data, page, Post, Workspace } from "../components/ui";
function Disconnect({ service }: { service: string }) {
  return (
    <Post>
      <input type="hidden" name="service" value={service} />
      <button name="action" value="clear" className="quiet">
        Disconnect {service}
      </button>
    </Post>
  );
}
function Secret({
  label,
  optional = false,
}: {
  label: string;
  optional?: boolean;
}) {
  return (
    <label>
      {label}
      <input
        type="password"
        autoComplete="off"
        name="key"
        required={!optional}
      />
    </label>
  );
}
export function Connections() {
  const { repository, branch, publish, starter, router, sandbox, metered } =
    data<{
      repository: string;
      branch: string;
      publish: boolean;
      starter: string;
      router: boolean;
      sandbox: boolean;
      metered: boolean;
    }>();
  const active = page.nav?.recent.find((r) => r.status === "RUNNING");
  return (
    <Workspace subtitle="Manage repository access, models and sandbox access. Credentials are encrypted on this computer.">
      <NextStep
        title={
          !repository
            ? "1 · Link your repository"
            : !router
              ? "2 · Connect OpenRouter"
              : "3 · Open your workspace"
        }
        action={
          !repository ? (
            <a href="#repo">Go to GitHub settings ↓</a>
          ) : !router ? (
            <a href="#openrouter">Add model key ↓</a>
          ) : (
            <Post>
              <button name="action" value="project">
                Open project setup →
              </button>
            </Post>
          )
        }
      >
        {!repository
          ? "Enter owner/repository below. A public repository needs no token for viewing."
          : !router
            ? "A model key lets you send coding tasks. You can still inspect the repository without one."
            : "Inspect the repository, choose a runtime and start a session. E2B is optional for HTML projects."}
      </NextStep>
      {active && (
        <p>
          Finish running sessions before changing connections.{" "}
          <a href={active.url}>Return to {active.title} →</a>
        </p>
      )}
      <div className="columns">
        <div>
          <div className="bar">
            <h2 id="repo">GitHub</h2>
            <span className="tag">
              {publish
                ? "Approval required"
                : repository
                  ? "Read only"
                  : "Not linked"}
            </span>
          </div>
          {repository && (
            <>
              <p>
                {repository} · {branch}
              </p>
              {!router && (
                <Post>
                  <button className="quiet" name="action" value="project">
                    Open project setup →
                  </button>
                </Post>
              )}
            </>
          )}
          <Post>
            <input type="hidden" name="service" value="github" />
            <label>
              Repository
              <input
                name="repository"
                defaultValue={repository || starter}
                placeholder="owner/repository"
                maxLength={200}
                required
              />
            </label>
            <details>
              <summary>Private access or publication</summary>
              <p>
                Limit a fine-grained token to this repository. Private reads
                need Contents read. Publication requires Contents and Pull
                requests read and write. Linking checks Git push access without
                creating a branch.
              </p>
              <Secret label="GitHub token" optional />
              <label>
                <input name="publish" type="checkbox" value="yes" />
                Allow publication after a separate diff approval.
              </label>
            </details>
            <button>Check and link repository</button>
          </Post>
          {repository && <Disconnect service="github" />}
          <hr />
          <a href="/teams/">Open teams →</a>
        </div>
        <aside>
          {(["OpenRouter", "E2B"] as const).map((title, i) => {
            const saved = i ? sandbox : router;
            const service = title.toLowerCase();
            return (
              <section key={title} id={service}>
                <div className="bar">
                  <h2>{title}</h2>
                  <span className="tag">
                    {saved ? "Key saved" : i ? "Optional" : "Needed for chat"}
                  </span>
                </div>
                <p>
                  {i
                    ? metered
                      ? "Metered builds and sessions require separate approval."
                      : "Metered execution locked. Verification only reads the sandbox list."
                    : "Chat uses openrouter/free. Sending a message shares chat and source excerpts. Paid models are disabled."}
                </p>
                <Post>
                  <input type="hidden" name="service" value={service} />
                  <Secret label={title + " API key"} />
                  <button>Verify and save key</button>
                </Post>
                {saved && <Disconnect service={service} />}
                <hr />
              </section>
            );
          })}
          <small>
            Verification contacts the provider. Disconnecting here leaves the
            key active at the provider.
          </small>
        </aside>
      </div>
    </Workspace>
  );
}
export function ModelKey() {
  const { configured } = data<{ configured: string }>();
  return (
    <Workspace>
      <div className="narrow">
        <p>
          {configured ? `Saved for ${configured}` : "No key connected."} Keys
          are encrypted at rest. Cloud requests can incur charges.
        </p>
        <Post>
          <label>
            Provider
            <select name="provider" defaultValue={configured || "openai"}>
              <option value="openai">OpenAI</option>
              <option value="openrouter">OpenRouter</option>
              <option value="vercel">Vercel</option>
            </select>
          </label>
          <Secret label="Personal API key" />
          <button>Save key</button>
        </Post>
        {configured && (
          <Post>
            <button name="action" value="clear" className="danger">
              Remove key
            </button>
          </Post>
        )}
      </div>
    </Workspace>
  );
}
export function Privacy() {
  const d = data<{
    database: string;
    mode: string;
    custom_data_dir: boolean;
    external: boolean;
    signup: boolean;
    active_count: number;
    max_active: number;
    max_team: number;
    max_turns: number;
  }>();
  return (
    <Workspace
      subtitle={`${d.mode} mode · External integrations ${d.external ? "enabled" : "off"}`}
    >
      <div className="columns">
        <div>
          <h2>Where your data lives</h2>
          <p>
            {d.database} stores accounts, project settings, chat, diffs and
            reviews.{" "}
            {d.database === "SQLite" &&
              `The database is in ${d.custom_data_dir ? "the configured data directory" : "the project folder"}.`}{" "}
            Credentials are encrypted separately. Anyone with both the database
            and vault key can recover them.
          </p>
          <h3>Who can see it</h3>
          <p>
            Team members see titles, branches, activity and outcomes.
            Conversations, diffs and token counts stay in the owner view. Keep
            secrets out of instructions, session names and chat.
          </p>
          <h3>What leaves this computer</h3>
          <p>
            Connecting a repository contacts GitHub. Cloud builds send the
            repository and configured test environment to E2B. Approved model
            turns can share prompts, file excerpts and tool output. Pushes and
            pull requests publish code to GitHub.
          </p>
          <h3>Retention</h3>
          <p>
            Closing removes the workspace. Delete a completed session from its
            report to remove its history. Remote commits, provider logs and
            backups have separate lifetimes.
          </p>
        </div>
        <aside>
          <h2>Limits</h2>
          <dl>
            <dt>Active sessions</dt>
            <dd>
              {d.active_count} / {d.max_active}
            </dd>
            <dt>Sessions per team</dt>
            <dd>{d.max_team}</dd>
            <dt>Turns per session</dt>
            <dd>{d.max_turns}</dd>
            <dt>Open registration</dt>
            <dd>{d.signup ? "Enabled" : "Disabled"}</dd>
          </dl>
          <p>Model estimates exclude E2B usage.</p>
        </aside>
      </div>
    </Workspace>
  );
}
