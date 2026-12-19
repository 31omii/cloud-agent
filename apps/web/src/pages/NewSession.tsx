import { useState } from "react";
import { NextStep, data, page, Post, Icon, type Project } from "../components/ui";

type Choice = Project & {
  team: string;
  minutes: number;
  offers: boolean;
  cloud: boolean;
  snapshot: boolean;
  active: boolean;
  branch: string;
  snapshot_minutes: number;
};

export function NewSession() {
  const { selected, choices, request_id, task, model_ready } = data<{
    choices: Choice[];
    selected: string;
    request_id: string;
    task: string;
    model_ready: boolean;
  }>();
  const [id, select] = useState(selected);
  const [browser, useBrowser] = useState(false);
  const p = choices.find((c) => c.id === id) ?? choices[0];
  if (!p) {
    const existing = page.nav?.projects.find((p) => p.id === selected) ?? page.nav?.projects[0];
    const target = existing?.url || (page.personal ? "/settings/connections/" : "/teams/");
    return (
      <main className="workspace launcher">
        <h1>New session</h1>
        <p>
          {existing
            ? "Finish project setup to start a session. GitHub projects need administrator access."
            : page.personal
              ? "Link your GitHub repository in Connections. Your personal workspace is created automatically."
              : "Connect a GitHub repository or choose a sample project."}
        </p>
        <a className="button" href={target}>
          {existing ? "Open " + existing.name : page.personal ? "Open connections" : "Choose a team"}
        </a>
      </main>
    );
  }
  const cloud = p.cloud && (!p.offers || browser);
  const snapshot = p.snapshot || p.offers;
  return (
    <main className="workspace launcher">
      <h1>New session</h1>
      <p>Start a branch, then describe your task. Open Code at any time to inspect the files.</p>
      {(cloud || snapshot) && !model_ready && (
        <NextStep
          title="Connect a model before you start"
          action={
            <a href={page.personal ? "/settings/connections/#openrouter" : "/settings/key/"}>
              {page.personal ? "Connect OpenRouter →" : "Configure model →"}
            </a>
          }
        >
          You can browse code without a model. To send tasks, set up a key first
          {page.personal ? " while no session is running" : ""}.
        </NextStep>
      )}
      <Post>
        <input type="hidden" name="request_id" value={request_id} />
        {choices.length > 1 ? (
          <label>
            Project
            <select
              name="project"
              value={p.id}
              onChange={(e) => {
                select(e.target.value);
                useBrowser(false);
              }}
            >
              {choices.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.team} / {c.name}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <input type="hidden" name="project" value={p.id} />
        )}
        <div className="launch-project">
          <div className="bar">
            <strong>
              <Icon name="folder-git-2" /> {p.repo}
            </strong>
            <span>
              <b className="dot READY" />
              Ready
            </span>
          </div>
          <div className="bar">
            <small>
              <Icon name="git-branch" /> {cloud || snapshot ? "Latest " + p.branch : p.branch} ·{" "}
              {snapshot && !cloud ? p.snapshot_minutes : p.minutes} min limit
            </small>
            <a href={p.url}>Settings</a>
          </div>
        </div>
        <label>
          Session title <small>Optional</small>
          <input
            name="title"
            maxLength={160}
            defaultValue={task}
            placeholder="e.g. Update the task list"
          />
        </label>
        {!page.personal && <small>Team members can see the title, branch and outcome.</small>}
        <div key={p.id} className="launch-options">
          {p.offers && <input type="hidden" name="runtime" value={cloud ? "cloud" : "snapshot"} />}
          <div className="bar">
            <strong>{cloud ? "E2B browser" : snapshot ? "Code only" : "Sample project"}</strong>
            {p.offers && p.cloud && (
              <button type="button" className="plain" onClick={() => useBrowser(!browser)}>
                {browser ? "Use code only" : "Use E2B browser"}
              </button>
            )}
          </div>
          <small>
            {cloud
              ? "Run the project in an isolated E2B browser with scripts and styles enabled."
              : snapshot
                ? "Ask the agent to create files or edit your code. Review the diff before pushing to GitHub. No E2B credits are used."
                : "Try built-in commands and practice a pull request without sending anything to GitHub."}
          </small>
          {cloud && (
            <label>
              <input type="checkbox" name="cloud" required />I approve running the latest {p.branch} code
              in a metered E2B session with the configured test environment and internet access.
            </label>
          )}
          {p.active && (
            <label className="notice">
              <input type="checkbox" name="parallel" required />
              Another session is active. I understand that work on separate branches can conflict.
            </label>
          )}
        </div>
        <div className="bar">
          <a href="/dashboard/">Cancel</a>
          <button>
            Start session
            <Icon name="arrow-right" />
          </button>
        </div>
      </Post>
    </main>
  );
}
