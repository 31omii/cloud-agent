import { useState, useEffect, useRef, type ReactNode } from "react";
import { page, data, Post, Icon } from "./ui";
export function Brand() {
  return (
    <a className="brand" href="/">
      <img src="/static/cloud-agent.svg" alt="" />
      Cloud Agent
    </a>
  );
}
type Match = { name: string; url: string; note: string };
function Search({ dismiss }: { dismiss: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [term, setTerm] = useState("");
  const [results, setResults] = useState<Match[]>([]);
  const [index, setIndex] = useState(0);
  const [note, setNote] = useState("");
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  useEffect(() => {
    const abort = new AbortController();
    setResults([]);
    setIndex(0);
    setNote("");
    if (!term.trim()) return;
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(
          "/api/v1/search?q=" + encodeURIComponent(term),
          {
            signal: abort.signal,
            cache: "no-store",
          },
        );
        const { matches } = await res.json();
        if (!res.ok) throw Error();
        setResults(matches);
        if (!matches.length) setNote("No results");
      } catch {
        if (!abort.signal.aborted) setNote("Could not search. Please retry.");
      }
    }, 180);
    return () => {
      abort.abort();
      clearTimeout(timer);
    };
  }, [term]);
  return (
    <dialog id="search" ref={dialog} onClose={dismiss}>
      <div className="bar">
        <input
          autoFocus
          type="search"
          aria-label="Search workspace"
          placeholder="Find a project, team or session…"
          value={term}
          onChange={(e) => setTerm(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && results[index])
              location.assign(results[index].url);
            if (["ArrowUp", "ArrowDown"].includes(e.key) && results.length) {
              e.preventDefault();
              setIndex(
                (index + results.length + (e.key === "ArrowDown" ? 1 : -1)) %
                  results.length,
              );
            }
          }}
        />
        <button className="plain" aria-label="Close" onClick={dismiss}>
          <Icon name="x" />
        </button>
      </div>
      <div id="matches" aria-live="polite">
        {results.map((m, i) => (
          <a className={index === i ? "selected" : ""} key={m.url} href={m.url}>
            {m.name}
            <small>{m.note}</small>
          </a>
        ))}
        {note}
        <a href={"/history/?q=" + encodeURIComponent(term)}>Search history →</a>
      </div>
    </dialog>
  );
}
export function Layout({ children }: { children: ReactNode }) {
  const { nav, personal, org, notices } = page;
  const [search, open] = useState(false);
  const [menu, toggle] = useState(false);
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (nav && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        open(true);
      }
      if (e.key === "Escape") toggle(false);
    }
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [nav]);
  const content = (
    <>
      {notices.map((m, i) => (
        <div key={i} role="status" className={"notice " + m.level}>
          {m.text}
        </div>
      ))}
      {children}
    </>
  );
  if (!nav)
    return (
      <>
        <header className="publicnav">
          <Brand />
          {page.screen === "home" ? (
            <nav>
              <a href="/#preview">Demo</a>
              <a href="/#workflow">Workflow</a>
              <a href="/accounts/login/">Sign in</a>
              <a
                className="button"
                href={
                  data<{ signup: boolean }>().signup
                    ? "/accounts/signup/"
                    : "/accounts/login/"
                }
              >
                Get started <Icon name="arrow-up-right" />
              </a>
            </nav>
          ) : (
            <a className="muted" href="/">
              ← Back to home
            </a>
          )}
        </header>
        {content}
      </>
    );
  const links = [
    ["/dashboard/", "columns-3", "Board"],
    ["/history/", "history", "History"],
    ["/teams/", "users", "Teams"],
    personal
      ? ["/settings/connections/", "key-round", "Connections"]
      : ["/settings/key/", "key-round", "My key"],
    ["/privacy/", "shield", "Data & privacy"],
  ];
  return (
    <div className={menu ? "toggle" : ""}>
      <div className="shell">
        <div className="veil" onClick={() => toggle(false)} />
        <nav className="rail" aria-label="Workspace">
          <Brand />
          <button className="navitem plain" onClick={() => open(true)}>
            <Icon name="search" />
            Search<kbd>Ctrl K</kbd>
          </button>
          {links
            .filter(([url]) => !page.sampleOnly || url !== "/settings/key/")
            .map(([url, icon, name]) => (
              <a
                key={url}
                href={url}
                className={
                  "navitem " +
                  (location.pathname.startsWith(url) ? "current" : "")
                }
              >
                <Icon name={icon} />
                {name}
              </a>
            ))}
          <div className="rail-title">
            Projects
            <a
              href={personal ? "/settings/connections/" : "/teams/"}
              aria-label="Manage projects"
            >
              <Icon name="plus" />
            </a>
          </div>
          {nav.projects.map((p) => (
            <a
              key={p.id}
              className={
                "navitem " +
                (location.pathname.startsWith(p.url) ? "current" : "")
              }
              href={p.url}
            >
              <Icon name="folder-git-2" />
              <span>{p.name}</span>
              <b title={p.status} className={"dot " + p.status} />
            </a>
          ))}
          {!nav.projects.length && (
            <a
              className="muted"
              href={personal ? "/settings/connections/" : "/teams/"}
            >
              {personal ? "Connect GitHub" : "Add a project via Teams"}
            </a>
          )}
          <div className="rail-title">
            Recent sessions
            <a href="/sessions/new/" aria-label="New session form">
              <Icon name="plus" />
            </a>
          </div>
          {nav.recent.map((r) => (
            <a
              className={
                "navitem " +
                (location.pathname.startsWith(r.url) ? "current" : "")
              }
              href={r.url}
              key={r.id}
            >
              <b className={"dot " + r.status} />
              <span>{r.title}</span>
            </a>
          ))}
          <div className="account">
            <span className="avatar">{nav.username[0].toUpperCase()}</span>
            <span>{nav.username}</span>
            <Post action="/api/v1/auth/logout">
              <button className="plain" aria-label="Sign out">
                <Icon name="log-out" />
              </button>
            </Post>
          </div>
        </nav>
        <div className="window">
          <header className="toolbar">
            <button
              className="plain"
              aria-label="Toggle sidebar"
              onClick={() => toggle(!menu)}
            >
              <Icon name="panel-left" />
            </button>
            <a href="/dashboard/">Workspace</a>
            {org && (
              <>
                <Icon name="chevron-right" />
                <a href={org.url}>{org.name}</a>
              </>
            )}
            {!["new", "setup", "project", "connections"].includes(
              page.screen,
            ) &&
              nav.projects.some((p) => p.status === "READY") && (
                <a className="button" href="/sessions/new/">
                  <Icon name="plus" />
                  New session
                </a>
              )}
          </header>
          {content}
        </div>
        {search && <Search dismiss={() => open(false)} />}
      </div>
    </div>
  );
}
