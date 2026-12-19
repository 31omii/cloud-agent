import { useState } from "react";
import { NextStep, Icon, outcomes, page, usePage, time, type Session } from "../components/ui";

type Card = Session & {
  label: string;
  branch: string;
  project: string;
  outcome: string;
  created: string;
};
export function Board() {
  const [{ board, has_team }, offline] = usePage<{
    board: { name: string; cards: Card[] }[];
    has_team: boolean;
  }>(6000);
  const cards = board.flatMap((l) => l.cards).sort((a, b) => b.created.localeCompare(a.created));
  const [list, setList] = useState(() => !board.slice(0, 3).some((l) => l.cards.length));
  const projects = page.nav!.projects;
  const open = cards.find((c) => c.status === "RUNNING" || c.status === "STARTING");
  const latest = cards[0];
  const ready = projects.find((p) => p.status === "READY");
  return (
    <main className="desk history">
      <div className="bar">
        <h1>Sessions</h1>
        <div className="tabs">
          {["Board", "List"].map((mode, i) => (
            <button
              key={mode}
              className={"plain " + (list === !!i ? "selected" : "")}
              aria-pressed={list === !!i}
              onClick={() => setList(!!i)}
            >
              <Icon name={i ? "list" : "columns-3"} />
              {mode}
            </button>
          ))}
        </div>
      </div>
      {offline && <p role="status">Updates paused. Retrying…</p>}
      {open ? (
        <NextStep
          title={open.title}
          action={
            <a className="button" href={open.url}>
              Resume session →
            </a>
          }
        >
          {open.status === "RUNNING"
            ? "Your workspace is running. Continue the task or review changes."
            : "Preparing the branch. Follow startup in the session."}
        </NextStep>
      ) : latest?.outcome === "PR_CREATED" ? (
        <NextStep
          title="Pull request opened"
          action={
            <a className="button" href={latest.url + "review/"}>
              View review →
            </a>
          }
        >
          Check the published changes and merge status for {latest.title}.
        </NextStep>
      ) : null}
      {!cards.length ? (
        <div className="onboard">
          <img src="/static/cloud-agent.svg" width="42" alt="" />
          <h2>Hi, {page.nav!.username}</h2>
          {page.personal && !projects.length ? (
            <>
              <p>Connect your GitHub repository to start your first session.</p>
              <a className="button" href="/settings/connections/">
                Connect GitHub
              </a>
            </>
          ) : !has_team ? (
            <>
              <p>Create a team to hold your projects. You can work alone and skip invitations.</p>
              <div>
                <a className="button" href="/teams/new/">
                  Create team
                </a>{" "}
                <a className="button quiet" href="/teams/">
                  Join a team
                </a>
              </div>
            </>
          ) : !projects.length ? (
            <>
              <p>Choose a team to add your first project.</p>
              <a className="button" href="/teams/">
                Choose a team
              </a>
            </>
          ) : (
            <>
              <p>
                {ready
                  ? "Start a session to open the code and describe your first change."
                  : "Open your project and finish setup to unlock your first session."}
              </p>
              <a
                className="button"
                href={ready ? "/sessions/new/?project=" + ready.id : projects[0].url}
              >
                {ready ? "Start a session" : "Open project"}
              </a>
            </>
          )}
        </div>
      ) : list ? (
        <div className="ledger">
          <div className="ledger-row labels">
            <span>Session</span>
            <span>Project</span>
            <span>Status</span>
            <span>Outcome</span>
            <span>Created</span>
          </div>
          {cards.map((r) => (
            <a key={r.id} className="ledger-row" href={r.url}>
              <span className="subject">
                <strong>{r.title}</strong>
                <small>{r.branch}</small>
              </span>
              <span className="author">{r.project}</span>
              <span className="state">
                <b className={"dot " + r.status} />
                {r.label}
              </span>
              <span className={"outcome " + r.outcome}>{outcomes[r.outcome] || "—"}</span>
              <time>{time(r.created)}</time>
            </a>
          ))}
        </div>
      ) : (
        <div className="board">
          {board.map((l) => (
            <section className="lane" key={l.name}>
              <h3>
                <b className="dot" />
                {l.name}
                <small>{l.cards.length}</small>
              </h3>
              {l.cards.map((r) => (
                <a className="tile" href={r.url} key={r.id}>
                  <strong>
                    <Icon name="box" />
                    {r.title}
                  </strong>
                  <small>
                    <Icon name="git-branch" />
                    {r.branch.slice(0, 22)}…
                  </small>
                  <div>
                    <span>{outcomes[r.outcome] || r.label}</span>
                    <small>{r.project}</small>
                  </div>
                </a>
              ))}
              {!l.cards.length && <div className="vacant">No sessions</div>}
            </section>
          ))}
        </div>
      )}
    </main>
  );
}
