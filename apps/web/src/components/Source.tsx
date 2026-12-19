import { useEffect, useMemo, useRef, useState } from "react";

type FileView = {
  files: string[];
  path: string;
  live: boolean;
  text: string;
  original: string | null;
  truncated: boolean;
  added: boolean;
};

type Props = {
  url: string;
  base: string;
  version: string;
  busy: boolean;
  remote: boolean;
  refresh: number;
  reference?: (line: string) => void;
};

// Match short tokens only. Repository text always stays in React text nodes.
function highlight(line: string) {
  if (line.length > 800) return line;
  return line
    .split(
      /(<!--.*?-->|\/\/.*$|"[^"]*"|'[^']*'|<\/?[\w-]+|\b(?:function|return|if|else|class|const|let|import|from|def|true|false|null)\b)/g,
    )
    .map((word, i) =>
      i % 2 ? (
        <span
          key={i}
          className={
            word.startsWith("<!--") || word.startsWith("//")
              ? "remark"
              : word.startsWith("<")
                ? "tag-name"
                : /^["']/.test(word)
                  ? "literal"
                  : "keyword"
          }
        >
          {word}
        </span>
      ) : (
        word
      ),
    );
}

function Listing({
  text,
  compare,
  reference,
}: {
  text: string;
  compare: string | null;
  reference?: (number: number) => void;
}) {
  const region = useRef<HTMLPreElement>(null);
  const lines = useMemo(() => {
    const now = text.split(/\r?\n/);
    if (now.length > 3000) return text;
    const before = compare?.split(/\r?\n/);
    let first = 0,
      end = now.length;
    if (before) {
      while (first < now.length && before[first] === now[first]) first++;
      while (
        end > first &&
        before.length - now.length + end > first &&
        now[end - 1] === before[before.length - now.length + end - 1]
      )
        end--;
    }
    return now.map((line, i) => (
      <span key={i} className={before && i >= first && i < end ? "source-line edited" : "source-line"}>
        {reference ? (
          <button
            type="button"
            className="plain line-ref"
            aria-label={"Add line " + (i + 1) + " to prompt"}
            title="Add a line reference to your prompt"
            onClick={() => reference(i + 1)}
          >
            {i + 1}
          </button>
        ) : (
          <i aria-hidden="true">{i + 1}</i>
        )}
        {now.length > 800 ? line : highlight(line)}
        {"\n"}
      </span>
    ));
  }, [text, compare, reference]);
  useEffect(() => {
    const pre = region.current;
    const edit = pre?.querySelector<HTMLElement>(".edited");
    if (pre && edit) pre.scrollTop = Math.max(0, edit.offsetTop - 80);
  }, [text, compare]);
  return (
    <pre className="source-body" ref={region} tabIndex={0} aria-label="File contents">
      <code>{lines}</code>
    </pre>
  );
}

export function Source({ url, base, version, busy, remote, refresh, reference }: Props) {
  const [file, choose] = useState("");
  const [view, show] = useState<FileView>();
  const [error, fail] = useState("");
  const [original, compare] = useState(false);
  const [retry, reload] = useState(0);
  // Local reads follow tool events. Avoid repeated remote commands while a turn runs.
  const revision = remote && busy ? "working" : version;
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const res = await fetch(url + "code/?" + new URLSearchParams({ file }), {
          cache: "no-store",
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (res.redirected || [401, 403, 404].includes(res.status)) {
          show(undefined);
          fail("This session is no longer available.");
          return;
        }
        if (!res.ok) throw Error();
        const data: FileView = await res.json();
        if (controller.signal.aborted) return;
        show(data);
        fail("");
      } catch {
        if (!controller.signal.aborted) {
          fail("Couldn’t read this file. Choose another file or retry.");
        }
      }
    }
    void load();
    return () => controller.abort();
  }, [file, revision, busy, refresh, retry, url]);
  const changed = view?.original != null;
  const old = original && changed;
  return (
    <>
      {view && (
        <div className="file-bar">
          <select
            aria-label="Repository file"
            value={file || view.path}
            onChange={(e) => {
              choose(e.target.value);
              compare(false);
              fail("");
            }}
          >
            {view.files.map((path) => (
              <option key={path}>{path}</option>
            ))}
          </select>
          {changed && !view.added && (
            <button className="plain" onClick={() => compare(!old)}>
              {old ? "Show edits" : "Show original"}
            </button>
          )}
        </div>
      )}
      <div className="source-pane">
        {error ? (
          <div className="source-message" role="status">
            {error}
            <button className="quiet" onClick={() => reload((n) => n + 1)}>
              Retry
            </button>
          </div>
        ) : view && (!file || file === view.path) ? (
          <Listing
            reference={
              reference && !old && view.live ? (n) => reference(view.path + ":" + n) : undefined
            }
            key={view.path}
            text={old ? view.original! : view.text}
            compare={old ? null : view.original}
          />
        ) : (
          <div className="source-message" role="status">
            Reading session files…
          </div>
        )}
      </div>
      <footer>
        <span role="status">
          {error
            ? "Unavailable"
            : !view
              ? "Loading"
              : old || !view.live
                ? "Base · " + base.slice(0, 7)
                : view.added
                  ? "New in session"
                  : changed
                    ? "Edited in session"
                    : "Session · " + base.slice(0, 7)}
        </span>
        <small>
          {reference && !old && view?.live && "Click a line number to reference it · "}
          {view &&
            (view.truncated
              ? "Limited list"
              : view.files.length + " source file" + (view.files.length === 1 ? "" : "s"))}
        </small>
      </footer>
    </>
  );
}
