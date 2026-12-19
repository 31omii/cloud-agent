import { NextStep, data, page, Launch, Post, Workspace, usePage, type Project } from "../components/ui";
import { Delete } from "./Teams";
type Recipe = {
  install: string[];
  start: string[];
  migrate: string[];
  services: string[];
  port: number;
};
type Config = Pick<Recipe, "install" | "start" | "migrate"> & {
  instructions: string;
  paths: string[];
  env: boolean;
};
type Details = {
  item: Project;
  branch: string;
  port: number;
  minutes: number;
  snapshot_minutes: number | null;
  budget: string;
  services: string[];
  launchable: boolean;
  config: Config | null;
};

export function ProjectDetails() {
  const { item, config, launchable, branch, port, minutes, snapshot_minutes, budget, services } =
    data<Details>();
  const env = item.url + "environment/";
  return (
    <Workspace subtitle={item.repo + " / " + branch}>
      <div className="inline">
        {launchable && <Launch id={item.id} />}
        <a className="button quiet" href={page.org!.url + "sessions/?project=" + item.id}>
          Project activity
        </a>
      </div>
      {config && !launchable && (
        <NextStep
          title="Finish setup to start a session"
          action={
            <a className="button" href={item.url + "setup/"}>
              Open setup →
            </a>
          }
        >
          Inspect the repository and choose how to run it. Environment variables are optional.
        </NextStep>
      )}
      <div className="columns">
        <div>
          <div className="bar">
            <h2>Configuration</h2>
            {config && <a href={item.url + "edit/"}>Edit project</a>}
          </div>
          <dl>
            <dt>Setup</dt>
            <dd>{item.status}</dd>
            <dt>Preview port</dt>
            <dd>{port}</dd>
            {snapshot_minutes && (
              <>
                <dt>Code-only limit</dt>
                <dd>{snapshot_minutes} min</dd>
              </>
            )}
            <dt>{snapshot_minutes ? "E2B limit" : "Duration limit"}</dt>
            <dd>{minutes} min</dd>
            <dt>Model budget</dt>
            <dd>USD {budget}</dd>
            <dt>Services</dt>
            <dd>{services.join(", ") || "None"}</dd>
          </dl>
          {config && (
            <>
              <h3>Instructions</h3>
              <p>{config.instructions || "No instructions yet."}</p>
              {(["install", "migrate", "start", "paths"] as const).map((k, i) => (
                <div key={k}>
                  <h3>
                    {["Install commands", "Migration commands", "Startup commands", "Allowed paths"][i]}
                  </h3>
                  <pre>{config[k].join("\n") || "None"}</pre>
                </div>
              ))}
              <Delete name="project" confirm={item.name} url={item.url + "delete/"} />
            </>
          )}
        </div>
        <aside>
          {config ? (
            <>
              {launchable && (
                <>
                  <a href={item.url + "setup/"}>View setup →</a>
                  <hr />
                </>
              )}
              <h3>Environment</h3>
              <span className="tag">{config.env ? "Values saved" : "No values saved"}</span>
              <p>One NAME=value per line. Use test values. Saving replaces the encrypted set.</p>
              <Post action={env}>
                <label>
                  New values
                  <textarea
                    name="env"
                    rows={4}
                    autoComplete="off"
                    spellCheck={false}
                    required
                    placeholder="APP_MODE=test"
                  />
                </label>
                <button>Save environment</button>
              </Post>
              {config.env && (
                <Post action={env}>
                  <button className="danger" name="action" value="clear">
                    Clear environment
                  </button>
                </Post>
              )}
            </>
          ) : (
            <p>An administrator manages this setup.</p>
          )}
          <hr />
          <a href={page.org!.url}>Back to team →</a>
        </aside>
      </div>
    </Workspace>
  );
}

type SetupData = {
  item: Project;
  branch: string;
  github: boolean;
  revision: string;
  chat: { question: string; reply: string }[];
  log: string;
  template: string;
  saved: Recipe;
  report: Recipe & { kind: string; sha: string; files: string[] };
  launchable: boolean;
  cloud_enabled: boolean;
  allow_e2b: boolean;
  ai_enabled: boolean;
};
function display(v: string[] | number) {
  return typeof v === "number" ? v : v?.join(" · ") || "None";
}
export function Setup() {
  const [d, offline] = usePage<SetupData>(1800, (d) => d.item.status === "BUILDING");
  const { item, report, github, chat, saved } = d;
  const building = item.status === "BUILDING";
  const staticReady = github && page.personal && report.files?.includes("index.html");
  const matches =
    report.kind &&
    (["install", "start", "migrate", "services", "port"] as const).every(
      (k) => display(report[k]) === display(saved[k]),
    );
  const revision = <input type="hidden" name="revision" value={d.revision} />;
  return (
    <Workspace subtitle={item.repo + " / " + d.branch}>
      {d.launchable ? (
        <NextStep title="Setup complete" action={<Launch id={item.id} />}>
          Start a session and describe your first task. Open Code to inspect the files.
        </NextStep>
      ) : building ? (
        <NextStep title="Verifying setup">
          This page updates automatically. You can follow the build log below.
        </NextStep>
      ) : !report.kind ? (
        <NextStep title="First, inspect the repository">
          Check the project files to get suggested settings. This step runs no project commands.
        </NextStep>
      ) : staticReady ? (
        <NextStep
          title="Start with the HTML file"
          action={
            <Post>
              {revision}
              <button name="action" value="local_page">
                Use code only
              </button>
            </Post>
          }
        >
          Create files and edit project code without running the app or using E2B.
        </NextStep>
      ) : (
        <NextStep
          title={matches ? "Verify the saved settings" : "Review the suggested settings"}
          action={
            <a href={matches ? "#verify" : "#settings"}>
              {matches ? "Go to verification ↓" : "Compare settings ↓"}
            </a>
          }
        >
          {matches
            ? "Once verification passes, you can start a session."
            : "Apply the suggestions or keep your own settings, then verify the project."}
        </NextStep>
      )}
      <div className="columns">
        <div>
          <div className="bar">
            <h2>01 · Inspect</h2>
            <a href={item.url}>Project details</a>
          </div>
          <p>
            {github
              ? "Check the repository for setup instructions. Inspecting again resets the build. Sessions always start from the latest branch commit."
              : "Sample projects use built-in settings and ignore saved commands and credentials."}
          </p>
          {!building && (
            <Post>
              {revision}
              <button name="action" value="inspect" className="quiet">
                {report.kind ? "Reinspect and reset build" : "Inspect repository"}
              </button>
            </Post>
          )}
          {report.kind && (
            <>
              <p className="tag">
                {report.kind} · {report.sha?.slice(0, 10)}
              </p>
              <p>Detected files · {report.files.join(", ") || "No recognized manifests"}</p>
              <details id="guide" open={location.search.includes("guide=open")}>
                <summary>Setup assistant · {chat.length} exchanges</summary>
                <p>Team administrators can read this history. Keep credentials out of chat.</p>
                {chat.map((t, i) => (
                  <div key={i}>
                    <strong>{t.question}</strong>
                    <p>{t.reply}</p>
                  </div>
                ))}
                {!building && (
                  <Post>
                    {revision}
                    <label>
                      Ask the guide
                      <input
                        name="question"
                        maxLength={500}
                        required
                        placeholder="Which port should I use?"
                      />
                    </label>
                    {d.ai_enabled && (
                      <label>
                        <input type="checkbox" name="ai" value="yes" />
                        Send this question and stack to OpenAI. Charges may apply.
                      </label>
                    )}
                    <button name="action" value="ask">
                      Ask
                    </button>
                  </Post>
                )}
              </details>
              <hr />
              <h2 id="settings">02 · Review settings</h2>
              <p>Applying these suggestions replaces the saved settings below.</p>
              <table className="recipe">
                <thead>
                  <tr>
                    <th>Step</th>
                    <th>Suggested</th>
                    <th>Saved</th>
                  </tr>
                </thead>
                <tbody>
                  {(["install", "migrate", "start", "services", "port"] as const).map((k) => (
                    <tr key={k}>
                      <th>{k}</th>
                      <td>{display(report[k])}</td>
                      <td>{display(saved[k])}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!building && (
                <Post>
                  {revision}
                  <div className="bar">
                    <button name="action" value="apply">
                      Apply suggestions
                    </button>
                    <a href={item.url + "edit/"}>Edit manually</a>
                  </div>
                </Post>
              )}
            </>
          )}
        </div>
        <aside>
          <div className="tag" id="verify">
            03 · Verify setup
          </div>
          <h3>{item.status}</h3>
          {offline && <p>Updates paused. Retrying…</p>}
          {!report.kind ? (
            <p>Inspect the repository to unlock setup.</p>
          ) : building ? (
            <p role="status">Checking the saved settings…</p>
          ) : (
            <>
              <Post>
                {revision}
                {github ? (
                  <>
                    {d.launchable && staticReady && d.cloud_enabled && (
                      <>
                        <p>Edit site files without running project commands or using E2B.</p>
                        <button name="action" value="local_page" formNoValidate>
                          Use code only
                        </button>
                      </>
                    )}
                    {d.cloud_enabled && d.allow_e2b ? (
                      <>
                        <label>
                          <input type="checkbox" name="confirm" value="yes" required />I approve a paid
                          E2B build and execution of the saved commands with this project’s test
                          environment and internet access.
                        </label>
                        <button name="action" value="build">
                          Build and verify
                        </button>
                      </>
                    ) : (
                      <p>
                        {d.allow_e2b ? "Connect E2B to enable builds." : "Metered execution locked."}
                      </p>
                    )}
                  </>
                ) : (
                  !d.launchable && (
                    <button name="action" value="build">
                      Verify sample project
                    </button>
                  )
                )}
              </Post>
            </>
          )}
          <h3>Build log</h3>
          <pre className="console" aria-live="polite">
            {d.log || "Waiting for a build."}
          </pre>
          {d.template && (
            <p>
              Template <code>{d.template}</code>
            </p>
          )}
        </aside>
      </div>
    </Workspace>
  );
}
