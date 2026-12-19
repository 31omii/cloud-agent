import { NextStep, Countdown, Post, time, usePage, type Row } from "../components/ui";
type Evidence = {
  error?: string;
  checked_at?: string;
  passed?: boolean;
  tree?: string;
  suite?: string;
  pr_number?: number;
  merged_at?: string;
  merge_sha?: string;
  ticket?: string;
  candidate?: string;
};
type FileChange = { name: string; added: number; removed: number; lines: [string, string][] };
type ReviewData = {
  deadline: string;
  row: Row;
  review: Evidence;
  project_tests: boolean;
  github: boolean;
  files: FileChange[];
  added: number;
  removed: number;
  suite: string;
  live: boolean;
  can_publish: boolean;
  can_merge: boolean;
  progress: string | null;
};
function Approval({
  ticket,
  merge,
  label,
  text,
}: {
  ticket: string;
  merge?: boolean;
  label: string;
  text: string;
}) {
  return (
    <Post key={ticket}>
      <input type="hidden" name="ticket" value={ticket} />
      <label>
        <input type="checkbox" name="approve" value="yes" required />
        {text}
      </label>
      <button name="action" value={merge ? "merge" : "publish"}>
        {label}
      </button>
    </Post>
  );
}
function Publication({ row, review: r, github, can_merge, can_publish, live, progress }: ReviewData) {
  if (r.pr_number)
    return (
      <>
        {row.pr ? (
          <a href={row.pr} rel="noreferrer">
            View pull request #{r.pr_number} ↗
          </a>
        ) : (
          <p>Simulated pull request #{r.pr_number}</p>
        )}
        {r.merged_at ? (
          <>
            <p className="success">
              Merged into {row.target} · {time(r.merged_at)}
            </p>
            {r.merge_sha && row.pr && (
              <a href={`https://github.com/${row.project.repo}/commit/${r.merge_sha}`} rel="noreferrer">
                Merge commit {r.merge_sha.slice(0, 12)} ↗
              </a>
            )}
          </>
        ) : (
          can_merge &&
          !progress &&
          r.ticket && (
            <Approval
              ticket={r.ticket}
              merge
              text={`I approve merging this commit into ${row.target}.`}
              label="Merge pull request"
            />
          )
        )}
      </>
    );
  if (!can_publish)
    return <p>Read-only connection. Review your diff here and stop the session when ready.</p>;
  if (live && r.passed && !progress && r.ticket)
    return (
      <>
        <p>
          {github
            ? `Push this branch to GitHub and open a PR against ${row.target}. This ends the session.`
            : "Simulate a pull request and close this sample session. Nothing goes to GitHub."}
        </p>
        <Approval
          ticket={r.ticket}
          text="I approve this diff and branch push."
          label={r.candidate ? "Retry push and PR" : "Push and open PR"}
        />
      </>
    );
  return (
    <p>
      {r.candidate
        ? "Check the repository for a partial push."
        : live
          ? "Run a check before approving the changes."
          : row.outcome === "DISCARDED"
            ? "Changes discarded."
            : "No pull request recorded."}
    </p>
  );
}
function pending(d: ReviewData) {
  return !!d.progress || d.row.status === "STOPPING";
}
export function Review() {
  const [d, offline] = usePage<ReviewData>(1500, pending);
  const { row, review: r, files, added, removed, progress, live } = d;
  return (
    <main className="workspace review">
      <a href={row.url}>← {live ? "Back to chat" : row.title}</a>
      <div className="session-title">
        <div>
          <h1>Review changes</h1>
          <p>
            {row.project.repo} · {row.target} ← {row.branch}
          </p>
        </div>
        <div className="inline">
          {row.status === "RUNNING" && <Countdown deadline={d.deadline} />}
          <span className="tag">{row.runtime}</span>
        </div>
      </div>
      {r.error && (
        <p role="alert" className="notice error">
          {r.error}
        </p>
      )}
      {r.merged_at ? (
        <NextStep
          title="Merge complete"
          action={
            <a className="button" href={"/sessions/new/?project=" + row.project.id}>
              Start another session →
            </a>
          }
        >
          {d.github
            ? "Start from the latest " + row.target + " to check the merged version."
            : "This was a local simulation. A new sample session starts from the original fixture."}{" "}
          <a href={row.url}>View session report</a>
        </NextStep>
      ) : r.pr_number && d.can_merge ? (
        <NextStep title="Pull request ready" action={<a href="#publication">Review merge ↓</a>}>
          Check the pull request. Merging needs a separate approval.
        </NextStep>
      ) : live && !progress && !r.checked_at ? (
        <NextStep title="Check your changes" action={<a href="#evidence">Go to checks ↓</a>}>
          Run a check to see the diff. Nothing is published during this step.
        </NextStep>
      ) : live && r.passed && d.can_publish && !progress ? (
        <NextStep title="Check passed" action={<a href="#publication">Go to approval ↓</a>}>
          Read the diff first. Approve only when you’re ready to close this workspace.
        </NextStep>
      ) : null}
      <div className="review-grid">
        <section>
          <div className="bar">
            <h2>
              Files changed <small>{files.length}</small>
            </h2>
            <span className="totals">
              <b>+{added}</b> −{removed}
            </span>
          </div>
          {files.map((f) => (
            <details key={f.name} className="file-diff" open>
              <summary>
                <span className="totals">
                  <b>+{f.added}</b> −{f.removed}
                </span>
                {f.name}
              </summary>
              <pre tabIndex={0} aria-label={"Diff for " + f.name}>
                {f.lines.map(([kind, line], i) => (
                  <span key={i} className={kind}>
                    {line}
                  </span>
                ))}
              </pre>
            </details>
          ))}
          {files.length ? (
            <p className="muted">Check every proposed line for sensitive values before approving.</p>
          ) : (
            <div className="blank-diff">
              {progress ||
                (live
                  ? "Your diff will appear here after the check."
                  : "No saved diff. New checks need an idle, running session.")}
            </div>
          )}
        </section>
        <aside>
          <h2 id="evidence">Test evidence</h2>
          {r.checked_at && (
            <>
              <div className="bar evidence">
                <span>{d.suite}</span>
                <strong className={r.passed ? "" : "failed"}>{r.passed ? "Passed" : "Failed"}</strong>
              </div>
              <small>
                {time(r.checked_at)} · Tree {r.tree?.slice(0, 10)}
              </small>
            </>
          )}
          {pending(d) ? (
            <p role="status">{offline ? "Reconnecting" : progress || "Cleaning up"}…</p>
          ) : (
            live &&
            !r.candidate && (
              <Post>
                {d.project_tests ? (
                  <label>
                    Run in the session sandbox
                    <select name="suite" defaultValue={r.suite || "pytest"}>
                      <option value="pytest">python -m pytest -q</option>
                      <option value="npm">npm test</option>
                    </select>
                  </label>
                ) : (
                  <p>Check that index.html has a heading. This does not test styling or JavaScript.</p>
                )}
                <button className={r.checked_at ? "quiet" : ""} name="action" value="check">
                  {r.checked_at ? "Run again" : "Run check and show diff"}
                </button>
              </Post>
            )
          )}
          <hr />
          <h2 id="publication">Publication</h2>
          <p>
            Base <code>{row.base.slice(0, 12)}</code>
          </p>
          {row.head && (
            <p>
              Commit <code>{row.head.slice(0, 12)}</code>
            </p>
          )}
          <Publication {...d} />
          {live && !progress && (
            <details>
              <summary>Discard session</summary>
              <Post action={row.url + "stop/"}>
                <p>This removes working files. Review evidence and any remote branch remain.</p>
                <button name="acknowledge" value="yes" className="danger">
                  Discard and close
                </button>
              </Post>
            </details>
          )}
        </aside>
      </div>
    </main>
  );
}
