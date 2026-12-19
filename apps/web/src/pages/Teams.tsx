import { data, page, Post, Fields, Workspace, time, type Form, type Project } from "../components/ui";
type Member = { name: string; id: string; role: string };
export function Teams() {
  const { teams } = data<{ teams: Member[] }>();
  return (
    <Workspace subtitle="Manage projects and access.">
      <div className="columns">
        <div>
          <div className="bar">
            <h2>Your teams</h2>
            <a className="button" href="/teams/new/">
              Create team
            </a>
          </div>
          {teams.map((t) => (
            <a key={t.id} className="entry" href={`/teams/${t.id}/`}>
              {t.name}
              <span className="tag">{t.role} →</span>
            </a>
          ))}
          {!teams.length && <p>Create a team to connect a project.</p>}
        </div>
        <aside>
          <h3>Join a team</h3>
          <Post action="/teams/join/">
            <label>
              Invitation code
              <input type="password" autoComplete="off" name="code" required />
            </label>
            <button>Join team</button>
          </Post>
        </aside>
      </div>
    </Workspace>
  );
}
export function Edit() {
  const { form, project, project_form } = data<{ form: Form; project: string; project_form: boolean }>();
  const creating = project_form && !project;
  const primary = ["name", "repository"];
  const extra = form.items.filter((field) => !primary.includes(field.name));
  return (
    <Workspace>
      <div className="narrow">
        {project && <p>{project}</p>}
        <p>
          {creating
            ? "Name your project and choose a repository. You can review the defaults during setup."
            : project_form
              ? "Enter one command or pattern per line. The last startup command should serve HTTP. Save first for setup suggestions. Keep credentials out of these fields."
              : "Choose a name and a short slug like my-team. Next, add a project. Inviting people is optional."}
        </p>
        <Post>
          {creating ? (
            <>
              <Fields
                form={{ ...form, items: form.items.filter((field) => primary.includes(field.name)) }}
              />
              <details open={extra.some((field) => field.errors.length > 0)}>
                <summary>Advanced settings · commands, file access and limits</summary>
                <Fields form={{ errors: [], items: extra }} />
              </details>
            </>
          ) : (
            <Fields form={form} />
          )}
          <div className="bar">
            <button>Save</button>
            <a href={page.org?.url || "/teams/"}>Cancel</a>
          </div>
        </Post>
      </div>
    </Workspace>
  );
}
export function Invitation() {
  return (
    <Workspace>
      <p>Share privately. This code appears once and expires in seven days.</p>
      <pre>{data<{ code: string }>().code}</pre>
      <a href={page.org!.url}>Back to team →</a>
    </Workspace>
  );
}
export function Delete({ name, confirm, url }: { name: string; confirm: string; url: string }) {
  return (
    <details>
      <summary>Delete {name}</summary>
      <Post action={url}>
        <label>
          Type {confirm} to permanently delete this {name}
          {name === "team" ? " and its projects" : ""}
          <input name="confirm" required autoComplete="off" />
        </label>
        <button className="danger">Delete {name}</button>
      </Post>
    </details>
  );
}
type TeamData = {
  id: string;
  admin: boolean;
  slug: string;
  members: Member[];
  projects: Project[];
  form: Form;
  invites: { id: string; email: string; role: string; expires_at: string }[];
  app: string;
  account: string;
  choices: Record<string, string>;
};
function RepositoryAccess({ team }: { team: TeamData }) {
  const { account, app, choices, id } = team;
  const target = page.org!.url + "github/";
  return (
    <>
      <h3>Repository access</h3>
      {page.personal ? (
        <a href="/settings/connections/">Link GitHub in Connections →</a>
      ) : account ? (
        <>
          <p>GitHub App connected to {account}</p>
          <Post action={target}>
            <button name="action" value="disconnect">
              Disconnect team
            </button>
          </Post>
        </>
      ) : (
        <>
          <p>Sample projects are available without GitHub.</p>
          {app && (
            <>
              <a
                href={`https://github.com/apps/${app}/installations/new`}
                rel="noreferrer"
                target="_blank"
              >
                Install on GitHub ↗
              </a>
              <Post action={target}>
                <button name="action" value="authorize">
                  Verify GitHub ownership
                </button>
              </Post>
              {!!Object.keys(choices).length && (
                <Post action={target}>
                  <label>
                    Choose an installation
                    <select name="installation">
                      {Object.entries(choices).map(([key, value]) => (
                        <option key={key} value={key}>
                          {value}
                        </option>
                      ))}
                    </select>
                  </label>
                  <button>Connect installation</button>
                </Post>
              )}
            </>
          )}
        </>
      )}
      <p>
        <a href={`/api/v1/orgs/${id}/repos`}>Inspect repository list →</a>
      </p>
    </>
  );
}
export function Team() {
  const team = data<TeamData>();
  const { members, slug, admin, projects, form, invites } = team;
  const url = page.org!.url;
  return (
    <Workspace
      subtitle={`${slug} · ${admin ? "Administrator" : "Member"} · ${members.length} member(s)`}
    >
      <div className="columns">
        <div>
          <div className="bar">
            <h2>Projects</h2>
            {admin && (
              <a className="button" href={url + "projects/new/"}>
                Add project
              </a>
            )}
          </div>
          {projects.map((p) => (
            <a className="entry" key={p.id} href={p.url}>
              <span>
                {p.name}
                <small>{p.repo}</small>
              </span>
              <span className="tag">{p.status} →</span>
            </a>
          ))}
          {!projects.length && (
            <p>
              {admin
                ? "Add a project to get started. You can invite people later."
                : "Ask a team administrator to add a project."}
            </p>
          )}
          <h3>Members</h3>
          {members.map((m) => (
            <div className="entry" key={m.id}>
              <span>
                {m.name}
                {m.name === page.nav?.username && " (you)"}
                <small>{m.role}</small>
              </span>
              {admin && (
                <Post className="inline" action={url + "members/" + m.id + "/"}>
                  <select name="role" defaultValue={m.role} aria-label={"Role for " + m.name}>
                    <option value="ADMIN">Admin</option>
                    <option value="MEMBER">Member</option>
                    <option value="REMOVE">Remove</option>
                  </select>
                  <button className="quiet">Apply</button>
                </Post>
              )}
            </div>
          ))}
          {admin && (
            <>
              <p>
                <a href={url + "edit/"}>Edit team</a>
              </p>
              <Delete name="team" confirm={slug} url={url + "delete/"} />
            </>
          )}
        </div>
        <aside>
          <a className="button quiet" href={url + "sessions/"}>
            Team activity →
          </a>
          <hr />
          {admin ? (
            <>
              <h3>Invite someone</h3>
              <p>One use, valid for seven days. Leave the email blank to invite by code.</p>
              <Post action={url + "invite/"}>
                <Fields form={form} />
                <button>Create invitation</button>
              </Post>
              {invites.map((i) => (
                <div className="entry" key={i.id}>
                  <span>
                    {i.email || "Anyone with the code"}
                    <small>
                      {i.role} · Expires {time(i.expires_at)}
                    </small>
                  </span>
                  <Post action={url + "revoke/" + i.id + "/"}>
                    <button className="quiet">Revoke</button>
                  </Post>
                </div>
              ))}
              <hr />
              <RepositoryAccess team={team} />
            </>
          ) : (
            <p>An administrator manages projects, invitations and roles.</p>
          )}
        </aside>
      </div>
    </Workspace>
  );
}
