import { useState, useRef, useEffect } from "react";
import { Icon, Countdown, engineName, page, usePage, Post, time, type Row } from "../components/ui";
import { CodeDialog, socketUrl } from "../components/Preview";
type State = {
  version: string;
  status: string;
  current: boolean;
  busy: boolean;
  approval: { ticket: string; command: string; expires: string } | null;
  draft: string;
  progress: string;
  tokens: number;
  cost: string;
  entries: { role: string; tool: boolean; engine: string; content: string }[];
};
type SessionData = {
  row: Row;
  created: string;
  deadline: string;
  detail: string;
  budget: string;
  sample: boolean;
  code_only: boolean;
  port: number;
  chat: State;
  config: { provider: string; model: string; free: boolean } | null;
};
function useChat(row: Row, initial: State) {
  const [state, update] = useState(initial);
  const [connection, setConnection] = useState("Connecting…");
  useEffect(() => {
    let socket: WebSocket,
      timer: number,
      closed = false,
      delay = 1000;
    function connect() {
      socket = new WebSocket(socketUrl("/ws" + row.url));
      socket.onopen = () => {
        setConnection("Live");
        delay = 1000;
      };
      socket.onmessage = (e) => {
        const next: State = JSON.parse(e.data);
        if (next.status !== row.status) return location.reload();
        update(next);
      };
      socket.onclose = (e) => {
        if (closed) return;
        if (e.code === 4403) return location.reload();
        setConnection("Reconnecting…");
        timer = window.setTimeout(connect, delay);
        delay = Math.min(15000, delay * 2);
      };
    }
    connect();
    return () => {
      closed = true;
      clearTimeout(timer);
      socket.close();
    };
  }, [row.url, row.status]);
  return [state, connection] as const;
}
type Entry = State["entries"][number];

function Prompt({ entry, reuse }: { entry: Entry; reuse?: (text: string) => void }) {
  const menu = useRef<HTMLDivElement>(null);
  const [feedback, setFeedback] = useState("");
  function open(x: number, y: number) {
    const el = menu.current!;
    setFeedback("");
    el.showPopover();
    el.style.left = Math.max(6, Math.min(x, innerWidth - el.offsetWidth - 8)) + "px";
    el.style.top = Math.max(6, Math.min(y, innerHeight - el.offsetHeight - 8)) + "px";
    el.querySelector("button")?.focus();
  }
  function insert() {
    menu.current?.hidePopover();
    reuse?.(entry.content);
  }
  return (
    <div
      className="line USER"
      onContextMenu={(e) => {
        if (window.getSelection()?.toString()) return;
        e.preventDefault();
        open(e.clientX, e.clientY);
      }}
    >
      <div className="prompt-heading">
        <small className="route-label">You · {engineName(entry.engine)}</small>
        <button
          className="plain"
          aria-label="Prompt actions"
          onClick={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            open(rect.left, rect.bottom + 4);
          }}
        >
          •••
        </button>
      </div>
      <div
        onDoubleClick={reuse ? insert : undefined}
        title={reuse && "Double-click to reuse this prompt"}
      >
        {entry.content}
      </div>
      <div popover="auto" className="prompt-menu" ref={menu}>
        {reuse && (
          <button className="plain" onClick={insert}>
            Reuse prompt
          </button>
        )}
        <button
          className="plain"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(entry.content);
              setFeedback("Copied");
            } catch {
              setFeedback("Select the text to copy");
            }
          }}
        >
          {feedback || "Copy prompt"}
        </button>
      </div>
    </div>
  );
}

function historyItems(entries: Entry[], reuse?: (text: string) => void) {
  const rows = [];
  for (let i = 0; i < entries.length; i++) {
    const entry = entries[i];
    if (entry.role === "USER") rows.push(<Prompt key={i} entry={entry} reuse={reuse} />);
    else if (entry.tool) {
      const start = i;
      while (entries[i + 1]?.tool) i++;
      const group = entries.slice(start, i + 1);
      rows.push(
        <details className="steps" key={start}>
          <summary>
            {group.length} {group.length === 1 ? "step" : "steps"} · {entries[i].content}
          </summary>
          {group.map((v, j) => (
            <div className="line SYSTEM" key={j}>
              {v.content}
            </div>
          ))}
        </details>,
      );
    } else
      rows.push(
        <div key={i} className={"line " + entry.role}>
          {entry.content}
        </div>,
      );
  }
  return rows;
}

function Studio({ row, chat, port, config, budget, sample, code_only, deadline }: SessionData) {
  const [state, connection] = useChat(row, chat);
  const [code, showCode] = useState(false);
  const [notice, setNotice] = useState("");
  const thread = useRef<HTMLDivElement>(null);
  const task = useRef<HTMLTextAreaElement>(null);
  const follow = useRef(true);
  const empty = !state.entries.length;
  const canSend = !state.busy && !!(config || sample);
  useEffect(() => {
    if (follow.current && thread.current) thread.current.scrollTop = thread.current.scrollHeight;
  }, [state.version, state.draft]);
  function insert(text: string) {
    const input = task.current;
    if (!input) return;
    const next = input.value.trim() ? input.value + "\n" + text : text;
    if (next.length > input.maxLength) setNotice("Shorten your draft before adding more text.");
    else {
      input.value = next;
      setNotice("");
    }
    requestAnimationFrame(() => {
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
    });
  }
  const examples = !config
    ? ["Change heading to Welcome", "Run checks"]
    : code_only
      ? [
          "Explain how this page works",
          "Create docs/usage.md with a short guide to this project",
          "Check the page heading",
        ]
      : ["Explain the project structure", "Find a bug and suggest a fix"];
  if (!state.current)
    return (
      <p>
        Session expired or setup changed. <a href={row.project.url}>Check project setup →</a>
      </p>
    );
  return (
    <>
      <div className="session-title">
        <div>
          <h1>{row.title}</h1>
          <p>
            <a href={row.project.url}>{row.project.repo}</a> · {row.target} ·{" "}
            <code title={row.base}>{row.base.slice(0, 7)}</code>
          </p>
        </div>
        <div className="session-controls">
          <Countdown deadline={deadline} />
          <button className="quiet" aria-haspopup="dialog" onClick={() => showCode(true)}>
            <Icon name="folder-git-2" />
            Code
          </button>
          {state.busy || empty ? (
            <button
              className="quiet"
              disabled
              title={empty ? "Send a task first" : "Wait for the task to finish"}
            >
              Review changes →
            </button>
          ) : (
            <a className="button" href={row.url + "review/"}>
              Review changes →
            </a>
          )}
        </div>
      </div>
      <section className={"chat" + (empty ? " new-task" : "")} aria-label="Cloud Agent">
        {empty ? (
          <div className="ask-title">
            <img src="/static/cloud-agent.svg" width="54" alt="" />
            <h2>{canSend ? "What would you like to change?" : "Your workspace is ready"}</h2>
            <p>
              {!config && sample
                ? "Try a sample command, then review the diff."
                : "Describe a task or ask a question. Nothing is published without your approval."}
            </p>
          </div>
        ) : (
          <>
            <header>
              <span>
                <img src="/static/cloud-agent.svg" width="24" alt="" />
                Cloud Agent
              </span>
              <small>{connection}</small>
            </header>
            <div
              id="thread"
              role="log"
              aria-label="Task history"
              ref={thread}
              onScroll={(e) => {
                const t = e.currentTarget;
                follow.current = t.scrollHeight - t.scrollTop - t.clientHeight < 40;
              }}
            >
              {historyItems(state.entries, canSend ? insert : undefined)}
              <div id="draft">{state.draft}</div>
            </div>
          </>
        )}
        {state.approval ? (
          <Post className="command-review" action={row.url + "chat/"} key={state.approval.ticket}>
            <input type="hidden" name="ticket" value={state.approval.ticket} />
            <div className="bar">
              <h3 role="status">Run this command in E2B?</h3>
              <small>Expires at {new Date(state.approval.expires).toLocaleTimeString()}</small>
            </div>
            <pre aria-label="Requested command">{state.approval.command}</pre>
            <p>
              Runs once as <code>worker</code> in <code>/workspace</code> for up to 90 seconds. Project
              and package scripts can change files, read test data and access the internet. Filtered
              output returns to the model.
            </p>
            <div className="bar">
              <button className="quiet" name="action" value="deny_command">
                Deny and stop
              </button>
              <button name="action" value="approve_command">
                Approve once
              </button>
            </div>
          </Post>
        ) : state.busy ? (
          <div className="runbar">
            <span id="progress" role="status">
              {state.progress || "Working…"}
            </span>
            <Post id="cancel" action={row.url + "chat/"}>
              <button name="action" value="cancel" className="quiet">
                Cancel task
              </button>
            </Post>
          </div>
        ) : !canSend ? (
          <div id="composer">
            <p>
              {page.personal
                ? "Browse the files in Code. To send a task, stop this session and connect OpenRouter first."
                : "Connect a model to send a task."}
            </p>
            <a className="button" href={page.personal ? "/settings/connections/" : "/settings/key/"}>
              {page.personal ? "Open connections" : "Configure model"}
            </a>
          </div>
        ) : (
          <Post id="composer" action={row.url + "chat/"}>
            <textarea
              ref={task}
              name="message"
              rows={empty ? 5 : 4}
              maxLength={3000}
              aria-label="Task"
              autoFocus={empty}
              placeholder={
                config
                  ? empty
                    ? "Describe the change and how to verify it…"
                    : "Ask a follow-up or describe another change…"
                  : "Enter a sample command…"
              }
              required
              onInput={() => setNotice("")}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  const form = e.currentTarget.form!;
                  form.requestSubmit(form.querySelector<HTMLButtonElement>("button[type=submit]"));
                }
              }}
            />
            {notice && <small role="alert">{notice}</small>}
            <div className="bar">
              <small>{config ? config.model : "Sample commands only"}</small>
              <span className="inline">
                <small className="shortcut">Ctrl / ⌘ + Enter</small>
                <button type="submit" name="engine" value={config?.provider ?? "local"}>
                  {config ? "Send" : "Run command"} <Icon name="arrow-right" />
                </button>
              </span>
            </div>
          </Post>
        )}
        {empty && canSend && (
          <div className="examples">
            {examples.map((text) => (
              <button className="quiet" key={text} onClick={() => insert(text)}>
                {text}
              </button>
            ))}
          </div>
        )}
        {code_only && (
          <small className="scope">
            Create a file by naming it in your prompt. Changes stay on this branch until you approve a
            push. Heading check only.
          </small>
        )}
        {config && (
          <small className="route-note">
            {engineName(config.provider)} receives recent chat, project instructions, code excerpts and
            tool results. {config.free ? "Free models only." : "Charges apply."}
          </small>
        )}
        <div className="chat-meta">
          <small>
            {empty
              ? connection
              : state.approval
                ? "Review the command before approving. GitHub publication is separate."
                : state.busy
                  ? "Open Code to follow edits."
                  : "Send a follow-up or review the diff."}
          </small>
          {!empty && (
            <small id="usage">
              {state.tokens} tokens · est. USD {state.cost}
              {!config?.free && " / " + budget}
            </small>
          )}
        </div>
      </section>
      {code && (
        <CodeDialog
          base={row.base}
          remote={row.runtime === "E2B"}
          url={row.url}
          port={port}
          version={state.version}
          busy={state.busy}
          close={() => showCode(false)}
          reference={
            canSend && config
              ? (line) => {
                  showCode(false);
                  insert(line);
                }
              : undefined
          }
        />
      )}
    </>
  );
}

export function SessionPage() {
  const [session, offline] = usePage<SessionData>(1600, (d) => d.row.status !== "RUNNING");
  const { row, detail, created, deadline } = session;
  const running = row.status === "RUNNING";
  return (
    <main className="workspace session-page">
      {!running && (
        <div className="session-title">
          <h1>{row.title}</h1>
          <h2 className="session-status">{row.label}</h2>
        </div>
      )}
      {running ? (
        <Studio {...session} />
      ) : (
        <pre className="console" aria-live="polite">
          {offline ? "Trying to reconnect…" : detail}
        </pre>
      )}
      <div className="session-info">
        <dl>
          {[
            ["Branch", row.branch],
            ["Base commit", row.base],
            ["Runtime", row.runtime],
            ["Created", time(created)],
            ["Deadline", time(deadline)],
          ].map(
            ([key, v]) =>
              v && (
                <div key={key}>
                  <dt>{key}</dt>
                  <dd title={v}>{v.length > 24 ? v.slice(0, 22) + "…" : v}</dd>
                </div>
              ),
          )}
        </dl>
        {row.status !== "STOPPING" && (
          <Post
            action={row.url + "stop/"}
            onSubmit={(e) => {
              if (
                running &&
                !window.confirm("Stop this session? Unpublished workspace edits will be discarded.")
              )
                e.preventDefault();
            }}
          >
            <button className="danger">Stop session</button>
          </Post>
        )}
      </div>
      <div className="bar">
        <a href="/dashboard/">Back to board</a>
        <a href="/history/">Session history</a>
      </div>
    </main>
  );
}
