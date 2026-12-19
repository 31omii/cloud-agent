import { useEffect, useRef, useState } from "react";
import { Source } from "./Source";
export const socketUrl = (path: string) =>
  (location.protocol === "https:" ? "wss://" : "ws://") + location.host + path;
type Client = EventTarget & {
  scaleViewport: boolean;
  resizeSession: boolean;
  disconnect: () => void;
  sendKey: (code: number, key: string) => void;
};
type Props = {
  base: string;
  remote: boolean;
  url: string;
  port: number;
  version: string;
  busy: boolean;
  close: () => void;
  reference?: (line: string) => void;
};
export function CodeDialog({ base, remote, url, port, version, busy, close, reference }: Props) {
  const [code, showCode] = useState(true);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  const surface = useRef<HTMLDivElement>(null);
  const client = useRef<Client | null>(null);
  const [message, setMessage] = useState("Opening preview…");
  const [attempt, reconnect] = useState(0);
  const previous = useRef(version);
  useEffect(() => {
    if (busy || version === previous.current || code) return;
    previous.current = version;
    client.current?.sendKey(0xffc2, "F5");
  }, [version, busy, remote, code]);
  useEffect(() => {
    if (code || !remote) return;
    const abort = new AbortController();
    const display = surface.current!;
    let timer: number;
    const source = url + "preview/";
    async function connect() {
      setMessage("Connecting to the sandbox browser…");
      try {
        const module = "/static/vendor/novnc.js";
        const { default: RFB } = await import(/* @vite-ignore */ module);
        if (abort.signal.aborted) return;
        const rfb: Client = new RFB(display, socketUrl("/ws" + source));
        client.current = rfb;
        rfb.scaleViewport = true;
        rfb.resizeSession = false;
        rfb.addEventListener(
          "connect",
          () => {
            clearTimeout(timer);
            setMessage("");
          },
          { signal: abort.signal },
        );
        rfb.addEventListener(
          "disconnect",
          () => {
            clearTimeout(timer);
            client.current = null;
            display.replaceChildren();
            setMessage("Display disconnected. Refresh to reconnect.");
          },
          { signal: abort.signal },
        );
        timer = window.setTimeout(() => rfb.disconnect(), 18000);
      } catch {
        setMessage("Could not open the display. Refresh to retry.");
      }
    }
    void connect();
    return () => {
      abort.abort();
      clearTimeout(timer);
      client.current?.disconnect();
      client.current = null;
      display.replaceChildren();
    };
  }, [attempt, remote, url, code]);
  return (
    <dialog className="preview" ref={dialog} aria-label="Session files" onCancel={close}>
      <header>
        <strong>Code</strong>
        {remote && (
          <button className="quiet" onClick={() => showCode(!code)}>
            {code ? "Open browser" : "Back to code"}
          </button>
        )}
        <span className="preview-address">{code ? "Read only" : "localhost:" + port}</span>
        <button
          className="plain"
          aria-label={code ? "Refresh code" : "Refresh browser"}
          onClick={() => {
            if (client.current && !message) client.current.sendKey(0xffc2, "F5");
            else reconnect((n) => n + 1);
          }}
        >
          <svg viewBox="0 0 24 24">
            <path d="M20 6v5h-5M4 18v-5h5M20 11a8 8 0 0 0-14-5M4 13a8 8 0 0 0 14 5" />
          </svg>
        </button>
        <button className="plain" aria-label="Close code" onClick={close}>
          <svg viewBox="0 0 24 24">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </header>
      {code ? (
        <Source {...{ url, base, version, busy, remote, reference }} refresh={attempt} />
      ) : (
        <>
          <div className="preview-surface">
            <div id="display" ref={surface} />
            {message && (
              <div className="preview-note" role="status">
                {message}
              </div>
            )}
          </div>
          <footer>
            <span>
              <b className="dot" />
              Interactive browser
            </span>
            <small>{message ? "Waiting" : "Connected"}</small>
          </footer>
        </>
      )}
    </dialog>
  );
}
