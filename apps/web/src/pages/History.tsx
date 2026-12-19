import {
  engineName,
  data,
  page,
  time,
  outcomes,
  Post,
  Icon,
  Input,
  type Row,
  type Form,
} from "../components/ui";
type Pager = { page: number; pages: number; total: number };
type RecordRow = {
  id: string;
  url: string;
  title: string;
  project: string;
  repository: string;
  owner: string;
  team: string;
  label: string;
  status: string;
  outcome: string;
  pr_number: number | null;
  activity: string;
};
const params = new URLSearchParams(location.search);
function link(key: string, value: string) {
  const query = new URLSearchParams(params);
  query.delete("page");
  if (value) query.set(key, value);
  else query.delete(key);
  return "?" + query;
}
function Pagination({ pager: p }: { pager: Pager }) {
  return (
    p.pages > 1 && (
      <nav className="inline" aria-label="Pagination">
        {p.page > 1 && (
          <a className="button quiet" href={link("page", String(p.page - 1))}>
            Previous
          </a>
        )}
        <small>
          Page {p.page} of {p.pages}
        </small>
        {p.page < p.pages && (
          <a className="button quiet" href={link("page", String(p.page + 1))}>
            Next
          </a>
        )}
      </nav>
    )
  );
}
export function History() {
  const { form, tabs, rows, teams } = data<{
    form: Form;
    tabs: [string, string, number][];
    rows: Pager & { sessions: RecordRow[] };
    teams: { id: string; name: string }[];
  }>();
  const outcome = params.get("outcome") || "";
  return (
    <main className="workspace history">
      <div className="bar history-heading">
        <div>
          <h1>{page.title}</h1>
          <p>
            {page.org ? "Shared summaries · Conversations stay private" : "Your sessions across teams"}
          </p>
        </div>
        <details className="scope">
          <summary>{page.org?.name || "My sessions"}</summary>
          <div>
            <a href="/history/">My sessions</a>
            {teams.map((t) => (
              <a key={t.id} href={`/teams/${t.id}/sessions/`}>
                {t.name}
              </a>
            ))}
          </div>
        </details>
      </div>
      <nav className="outcomes" aria-label="Outcome">
        {tabs.map(([key, title, n]) => (
          <a key={key} aria-current={key === outcome ? "page" : undefined} href={link("outcome", key)}>
            {title}
            <span>{n}</span>
          </a>
        ))}
      </nav>
      <form method="get" className={"history-filters" + (page.org ? " with-member" : "")}>
        {form.items.map((f) =>
          f.name === "outcome" ? (
            <input type="hidden" name="outcome" key={f.name} value={outcome} />
          ) : f.name === "q" ? (
            <div key={f.name}>
              <Icon name="search" />
              <Input field={f} />
            </div>
          ) : (
            <Input key={f.name} field={f} />
          ),
        )}
        <button className="quiet">Apply</button>
      </form>
      {form.items.some((f) => f.errors.length) ? (
        <p className="notice error">
          One or more filters are invalid. <a href={location.pathname}>Reset filters</a>
        </p>
      ) : rows.total ? (
        <>
          <div className="ledger">
            <div className="ledger-row labels">
              <span>Session</span>
              <span>{page.org ? "Member" : "Team"}</span>
              <span>Status</span>
              <span>Outcome</span>
              <span>Activity</span>
            </div>
            {rows.sessions.map((r) => (
              <a className="ledger-row" key={r.id} href={r.url}>
                <span className="subject">
                  <strong>{r.title}</strong>
                  <small>
                    {r.project} · {r.repository}
                  </small>
                </span>
                <span className="author">{page.org ? r.owner : r.team}</span>
                <span className="state">
                  <b className={"dot " + r.status} />
                  {r.label}
                </span>
                <span className={"outcome " + r.outcome}>
                  {outcomes[r.outcome] || "—"}
                  {r.pr_number && " #" + r.pr_number}
                </span>
                <time>{time(r.activity)}</time>
              </a>
            ))}
          </div>
          <div className="bar history-foot">
            <small>{rows.total} sessions</small>
            <Pagination pager={rows} />
          </div>
        </>
      ) : (
        <div className="blank-diff">
          No matching sessions. <a href={location.pathname}>Clear filters</a>
        </div>
      )}
    </main>
  );
}
type Entry = {
  position: number;
  time: string;
  tool: string;
  suite: string;
  content: string;
  role: string;
  engine: string;
};
type Summary = {
  row: Row;
  shared: boolean;
  mine: boolean;
  owner: string;
  reviewed: boolean;
  duration: string;
  merge: string;
  pr_number: number;
  events: [string, string][];
  entries: Entry[];
  tokens_in: number;
  tokens_out: number;
  cost: string;
  detail: string;
  attempted: boolean;
  pager: Pager;
};
function Transcript({ entries, pager }: Summary) {
  const tools = params.get("tools") === "1";
  return (
    <>
      <div className="bar log-heading">
        <h2>Session log</h2>
        <div className="inline">
          <a aria-current={!tools ? "page" : undefined} href={location.pathname}>
            All events
          </a>
          <a aria-current={tools ? "page" : undefined} href="?tools=1">
            Tools only
          </a>
        </div>
      </div>
      {entries.map((e) => (
        <article key={e.position} className="event">
          <header>
            <strong>
              {e.role === "USER"
                ? e.engine
                  ? "You · " + engineName(e.engine)
                  : "You"
                : e.role === "ASSISTANT"
                  ? "Agent"
                  : e.tool
                    ? "Tool"
                    : "System"}
            </strong>
            <time>{time(e.time)}</time>
          </header>
          {e.tool ? (
            <details>
              <summary>{e.content}</summary>
              <code>{e.tool}</code> {e.suite}
              <small>Event {e.position}</small>
            </details>
          ) : (
            <p>{e.content}</p>
          )}
        </article>
      ))}
      {!entries.length && <p>No events recorded for this view.</p>}
      <Pagination pager={pager} />
    </>
  );
}
export function Report() {
  const d = data<Summary>();
  const { row: r, shared, pr_number } = d;
  const result =
    r.outcome === "COMMITTED_TO_MAIN"
      ? "Merged into " + r.target
      : r.outcome === "PR_CREATED"
        ? "Pull request opened"
        : r.outcome === "DISCARDED"
          ? "Changes discarded"
          : r.status === "TIMED_OUT"
            ? "Session timed out"
            : r.status === "ERRORED"
              ? "Launch failed"
              : r.status === "COMPLETED"
                ? "No recorded outcome"
                : "In progress";
  return (
    <main className="workspace report">
      {shared ? (
        <a href={page.org!.url + "sessions/"}>← Team activity</a>
      ) : (
        <a href="/history/">← Session history</a>
      )}
      <div className="session-title">
        <div>
          <h1>{r.title}</h1>
          <p>
            {d.owner} · <a href={r.project.url}>{r.project.name}</a> · {r.project.repo}
          </p>
        </div>
        <div className="inline">
          <h2 className="session-status">
            <b className={"dot " + r.status} />
            {r.label}
          </h2>
          {shared
            ? d.mine && (
                <a className="button" href={r.url}>
                  My session
                </a>
              )
            : d.reviewed && (
                <a className="button" href={r.url + "review/"}>
                  View review →
                </a>
              )}
        </div>
      </div>
      <div className="report-grid">
        <section>
          <div className="verdict">
            <div className="bar">
              <h2 className={"outcome " + r.outcome}>{result}</h2>
              {r.pr ? (
                <a href={r.pr} rel="noreferrer">
                  Open PR #{pr_number} ↗
                </a>
              ) : (
                pr_number && <small>Simulated pull request #{pr_number}</small>
              )}
            </div>
            {!shared && (
              <>
                <p>{d.detail}</p>
                {r.status === "TIMED_OUT" && (
                  <p>
                    <a href={"/sessions/new/?project=" + r.project.id}>Start a fresh session →</a> The
                    log remains here. Unpublished edits expired with the workspace.
                  </p>
                )}
                {r.status === "COMPLETED" && r.outcome !== "PR_CREATED" && (
                  <p>
                    <a href={"/sessions/new/?project=" + r.project.id}>
                      Start another session on {r.project.name} →
                    </a>
                  </p>
                )}
                {d.attempted && !pr_number && (
                  <p>Check the destination for a partial push before retrying.</p>
                )}
              </>
            )}
            <ol>
              {d.events.map(([date, event]) => (
                <li key={event}>
                  <time>{time(date)}</time>
                  <span>{event}</span>
                </li>
              ))}
            </ol>
          </div>
          {shared ? (
            <p className="shared-note">
              This team summary is read-only. Only the owner can access the conversation and review.
            </p>
          ) : (
            <Transcript {...d} />
          )}
        </section>
        <aside>
          <h2>Session details</h2>
          <dl>
            {[
              ["Runtime and duration", r.runtime + " · " + d.duration],
              ["Branch", r.branch],
              ["Base commit", r.base],
              ["Published commit", r.head],
              ["Commit on " + r.target + " at merge", d.merge],
            ].map(
              ([k, v]) =>
                v && (
                  <div key={k}>
                    <dt>{k}</dt>
                    <dd>
                      <code>{v}</code>
                    </dd>
                  </div>
                ),
            )}
            {!shared && (
              <>
                <dt>Tokens</dt>
                <dd>
                  {d.tokens_in} in · {d.tokens_out} out
                </dd>
                <dt>Estimated model cost</dt>
                <dd>USD {d.cost}</dd>
              </>
            )}
          </dl>
          {!shared && (
            <details>
              <summary>Delete session history</summary>
              <Post action={r.url + "delete/"}>
                <p>
                  Deletes the conversation, review and history for everyone. Published branches and PRs
                  remain.
                </p>
                <label>
                  Type DELETE to confirm
                  <input name="confirm" autoComplete="off" pattern="DELETE" required />
                </label>
                <button className="danger">Delete record</button>
              </Post>
            </details>
          )}
        </aside>
      </div>
    </main>
  );
}
