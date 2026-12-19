import { useEffect, useState, type ComponentProps, type ReactNode } from "react";
export type Project = { id: string; name: string; repo: string; url: string; status: string };
export type Session = { id: string; title: string; url: string; status: string };
export type Row = Session & {
  project: Project;
  branch: string;
  base: string;
  head: string;
  target: string;
  pr: string;
  runtime: string;
  outcome: string;
  label: string;
};
type Page = {
  screen: string;
  title: string;
  csrf: string;
  personal: boolean;
  sampleOnly: boolean;
  data: unknown;
  nav: null | { username: string; projects: Project[]; recent: Session[] };
  org: null | { url: string; name: string };
  notices: { level: string; text: string }[];
};
export const page: Page = JSON.parse(document.getElementById("cloud-page")!.textContent!);
export const data = <T,>() => page.data as T;
export function usePage<T>(interval: number, active?: (value: T) => boolean) {
  const [value, setValue] = useState(data<T>);
  const delay = active && !active(value) ? 0 : interval;
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    if (!delay) return;
    const abort = new AbortController();
    let timer: number;
    async function refresh() {
      try {
        if (document.hidden) return;
        const res = await fetch(location.href, {
          cache: "no-store",
          headers: { "X-Cloud-Page": "1" },
          signal: abort.signal,
        });
        if (res.redirected || [401, 403, 404].includes(res.status)) return location.reload();
        if (!res.ok) throw Error();
        const result = await res.json();
        if (result.screen !== page.screen) return location.reload();
        setValue(result.data);
        setOffline(false);
      } catch {
        if (!abort.signal.aborted) setOffline(true);
      } finally {
        if (!abort.signal.aborted) timer = window.setTimeout(refresh, delay);
      }
    }
    timer = window.setTimeout(refresh, delay);
    return () => {
      abort.abort();
      clearTimeout(timer);
    };
  }, [delay]);
  return [value, offline] as const;
}
export function Icon({ name }: { name: string }) {
  return (
    <svg aria-hidden="true">
      <use href={`/static/icons.svg#${name}`} />
    </svg>
  );
}
export function Post({ children, ...attrs }: ComponentProps<"form">) {
  return (
    <form method="post" {...attrs}>
      <input type="hidden" name="csrfmiddlewaretoken" value={page.csrf} />
      {children}
    </form>
  );
}
export function Workspace({ subtitle, children }: { subtitle?: ReactNode; children: ReactNode }) {
  return (
    <main className="workspace">
      <div className="heading">
        <h1>{page.title}</h1>
        {subtitle && <p>{subtitle}</p>}
      </div>
      {children}
    </main>
  );
}
export type Field = {
  name: string;
  label: string;
  type: string;
  value: string | string[] | boolean | null;
  required: boolean;
  options: [string, string][];
  errors: string[];
  attrs: {
    rows?: number;
    min?: number;
    max?: number;
    step?: number;
    placeholder?: string;
    maxlength?: number;
    autocomplete?: string;
    "aria-label"?: string;
  };
};
export type Form = { items: Field[]; errors: string[] };
export function Input({ field: f }: { field: Field }) {
  const { maxlength, autocomplete, ...attrs } = f.attrs;
  const common = { ...attrs, id: `id_${f.name}`, name: f.name, required: f.required };
  const initial = String(f.value ?? "");
  switch (f.type) {
    case "checkbox_select":
      return (
        <div>
          {f.options.map(([key, label]) => (
            <label key={key}>
              <input
                name={f.name}
                type="checkbox"
                defaultChecked={Array.isArray(f.value) && f.value.includes(key)}
                value={key}
              />
              {label}
            </label>
          ))}
        </div>
      );
    case "select":
      return (
        <select {...common} defaultValue={initial}>
          {f.options.map(([key, label]) => (
            <option value={key} key={key}>
              {label}
            </option>
          ))}
        </select>
      );
    case "textarea":
      return <textarea {...common} defaultValue={initial} maxLength={maxlength} />;
    case "checkbox":
      return <input {...common} type="checkbox" defaultChecked={!!f.value} />;
    default:
      return (
        <input
          {...common}
          type={f.type}
          maxLength={maxlength}
          autoComplete={autocomplete}
          defaultValue={initial}
        />
      );
  }
}
export function Fields({ form }: { form: Form }) {
  return (
    <>
      {form.errors.map((e) => (
        <p className="error" role="alert" key={e}>
          {e}
        </p>
      ))}
      {form.items.map((f) => (
        <div key={f.name}>
          {f.type === "checkbox" ? (
            <label>
              <Input field={f} />
              {f.label}
            </label>
          ) : (
            <>
              <label htmlFor={"id_" + f.name}>{f.label}</label>
              <Input field={f} />
            </>
          )}
          {f.errors.map((e) => (
            <p role="alert" className="error" key={e}>
              {e}
            </p>
          ))}
        </div>
      ))}
    </>
  );
}
export function time(value: string) {
  return value
    ? new Date(value).toLocaleString("en-GB", {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        year: "numeric",
        timeZone: "UTC",
      }) + " UTC"
    : "—";
}
export const outcomes: Record<string, string> = {
  COMMITTED_TO_MAIN: "Merged",
  PR_CREATED: "Pull request",
  DISCARDED: "Discarded",
};
export function NextStep({
  title,
  children,
  action,
}: {
  title: string;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="next-step">
      <div>
        <strong>{title}</strong>
        <p>{children}</p>
      </div>
      {action}
    </div>
  );
}
export function Launch({ id }: { id: string }) {
  return (
    <a className="button" href={"/sessions/new/?project=" + id}>
      New session <Icon name="arrow-right" />
    </a>
  );
}

export function engineName(engine: string) {
  return (
    (
      {
        local: "Built-in command",
        openrouter: "OpenRouter",
        openai: "OpenAI",
        vercel: "Vercel",
      } as Record<string, string>
    )[engine] || engine
  );
}

export function Countdown({ deadline }: { deadline: string }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const left = Math.max(0, Math.ceil((Date.parse(deadline) - now) / 1000));
  const minutes = Math.floor(left / 60);
  const seconds = String(left % 60).padStart(2, "0");
  return (
    <div
      className={left <= 300 ? "countdown urgent" : "countdown"}
      title={"Workspace ends " + time(deadline)}
    >
      <span role="timer">{left ? `${minutes}:${seconds} left` : "Time limit reached"}</span>
      {left <= 300 && <span role="status">Workspace files are removed at expiry.</span>}
    </div>
  );
}
