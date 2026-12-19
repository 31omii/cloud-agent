import { useRef, useState } from "react";
import { data, Fields, page, Post, Icon, type Form } from "../components/ui";
import { Brand } from "../components/Layout";
import { Terrain } from "../components/Terrain";

const examples = [
  [
    "Starting",
    "Waiting for a workspace.",
    "Check invoice rounding",
    "Set up the docs preview",
  ],
  [
    "Running",
    "A private workspace is active.",
    "Refine the checkout form",
    "Update mobile navigation",
    "Fix order confirmation",
  ],
  [
    "Needs attention",
    "The launch check failed. Inspect the build log.",
    "Restore search filters",
    "Rebuild product gallery",
  ],
  [
    "Closed",
    "The workspace has been removed. The review is in History.",
    "Add shipping details",
    "Simplify account settings",
  ],
];
export function Home() {
  const start = data<{ signup: boolean }>().signup
    ? "/accounts/signup/"
    : "/accounts/login/";
  const dialog = useRef<HTMLDialogElement>(null);
  const [sample, select] = useState(["", ""]);
  return (
    <>
      <Terrain />
      <main className="landing">
        <section className="pitch">
          <div className="overline">
            <Icon name="git-branch" />
            GitHub <em>+</em>
            <Icon name="box" /> E2B <em>+</em> OpenRouter
          </div>
          <h1>
            One workspace.
            <br />
            Parallel coding sessions.
          </h1>
          <p>
            Set up a repository once. Give each task its own branch, inspect the
            code and review every change before it ships.
          </p>
          <div className="actions">
            <a className="button" href={start}>
              Get started <Icon name="arrow-right" />
            </a>
            <a className="button quiet" href="#preview">
              <Icon name="play" />
              Explore demo
            </a>
          </div>
        </section>
        <div className="demo" id="preview">
          <div className="demo-top">
            <div className="lights">
              <b />
              <b />
              <b />
            </div>
            <Brand />
            <span>Session board</span>
            <small>Interactive example</small>
            <a href={start} className="button">
              New session
            </a>
          </div>
          <div className="demo-body">
            <div className="demo-side">
              <div className="navitem current">
                <Icon name="columns-3" />
                Board
              </div>
              <div className="rail-title">Projects</div>
              {["Storefront", "Docs"].map((p) => (
                <div className="navitem" key={p}>
                  <Icon name="folder-git-2" />
                  {p}
                </div>
              ))}
            </div>
            <div className="board">
              {examples.map(([name, note, ...cards]) => (
                <section className="lane" key={name}>
                  <h3>
                    <b className="dot" />
                    {name}
                    <small>{cards.length}</small>
                  </h3>
                  {cards.map((c, i) => (
                    <button
                      key={c}
                      className="tile"
                      onClick={() => {
                        select([c, note]);
                        dialog.current?.showModal();
                      }}
                    >
                      <strong>
                        <Icon name="box" />
                        {c}
                      </strong>
                      <small>
                        <Icon name="git-branch" />
                        task/{c.split(" ").slice(-2).join("-")}
                      </small>
                      <div>
                        <span>{name}</span>
                        <small>{i * 3 + 2}m ago</small>
                      </div>
                    </button>
                  ))}
                </section>
              ))}
            </div>
          </div>
        </div>
        <dialog id="sample" ref={dialog}>
          <div className="bar">
            <div className="tag">Example session</div>
            <button
              className="plain"
              onClick={() => dialog.current?.close()}
              aria-label="Close"
            >
              <Icon name="x" />
            </button>
          </div>
          <h2>{sample[0]}</h2>
          <p>{sample[1]}</p>
          <a className="button" href={start}>
            Create your own workspace
          </a>
        </dialog>
        <section id="workflow">
          <h2>From repository to review</h2>
          <div>
            {[
              [
                "folder-git-2",
                "Connect a project",
                "Link a GitHub repository to your workspace.",
              ],
              [
                "box",
                "Start a session",
                "Describe a change and follow the agent’s progress.",
              ],
              [
                "git-branch",
                "Review your changes",
                "Check the diff and tests before approving a push.",
              ],
            ].map(([icon, title, body]) => (
              <article key={title}>
                <Icon name={icon} />
                <h3>{title}</h3>
                <p>{body}</p>
              </article>
            ))}
          </div>
        </section>
      </main>
    </>
  );
}
export function Account() {
  const { form, signup, next, providers } = data<{
    form: Form | null;
    signup: boolean;
    next: string;
    providers: { name: string; url: string }[];
  }>();
  const login = page.screen === "login";
  return (
    <>
      <Terrain account />
      <main className="auth">
        <section>
          <h1>{page.title}</h1>
          {providers.map((p) => (
            <Post action={p.url} key={p.name}>
              <button className="quiet">
                Continue with {p.name === "github" ? "GitHub" : "Google"}
              </button>
            </Post>
          ))}
          {form ? (
            <Post>
              {next && <input type="hidden" name="next" value={next} />}
              <Fields form={form} />
              <button>{page.title}</button>
            </Post>
          ) : (
            <p>Registration is disabled on this installation.</p>
          )}
          {login ? (
            signup && (
              <p>
                <a href="/accounts/signup/">Create account</a>
              </p>
            )
          ) : (
            <p>
              <a href="/accounts/login/">Sign in</a>
            </p>
          )}
        </section>
      </main>
    </>
  );
}
