import { test, expect } from "@playwright/test";
const button = (p, name) => p.getByRole("button", { name, exact: true });
const link = (p, name) => p.getByRole("link", { name, exact: true });
const input = (p, name) => p.locator('[name="' + name + '"]');
async function signup(p, username) {
  await p.goto("/accounts/signup/");
  await input(p, "username").fill(username);
  for (const name of ["password1", "password2"]) await input(p, name).fill("Local-Example!8914");
  await button(p, "Create account").click();
  await expect(p).toHaveURL(/dashboard\/$/);
  const cookie = (await p.context().cookies()).find((c) => c.name === "cloud_agent_session");
  expect(cookie.httpOnly).toBe(true);
  expect((await (await p.request.get("/auth/me")).json()).username).toBe(username);
}
test("two roles, setup, concurrent sessions, chat, approval, merge and private history", async ({
  page: p,
  browser,
}) => {
  const issues = [];
  const member = await browser.newPage({ baseURL: process.env.TEST_ORIGIN });
  for (const current of [p, member]) {
    current.on("pageerror", (err) => issues.push(err.message));
    current.on("request", (r) => {
      if (/^https?:/.test(r.url()) && new URL(r.url()).origin !== process.env.TEST_ORIGIN)
        issues.push("external request");
    });
  }
  await p.goto("/");
  await p.locator(".demo .tile").first().click();
  await button(p, "Close").click();
  await signup(p, "mira");
  await link(p, "Create team").click();
  await input(p, "name").fill("Workshop");
  await input(p, "slug").fill("workshop");
  await button(p, "Save").click();
  await button(p, "Create invitation").click();
  const code = await p.locator("main pre").innerText();
  await signup(member, "sam");
  await member.goto("/teams/");
  await input(member, "code").fill(code);
  await button(member, "Join team").click();
  await expect(member.locator("main")).toContainText("Member");
  await expect(link(member, "Add project")).toHaveCount(0);
  const team = member.url();
  expect((await member.request.get(team + "projects/new/")).status()).toBe(403);
  await p.goto(team);
  await link(p, "Add project").click();
  await input(p, "name").fill("Shop");
  await input(p, "repository").selectOption("practice/shop");
  await button(p, "Save").click();
  await input(p, "env").fill("DEMO_VALUE=practice-only-482");
  await button(p, "Save environment").click();
  await expect(p.getByText("Values saved")).toBeVisible();
  expect(await p.content()).not.toContain("practice-only-482");
  await link(p, "Open setup →").click();
  await button(p, "Inspect repository").click();
  await button(p, "Apply suggestions").click();
  await button(p, "Verify sample project").click();
  await expect(p.getByRole("heading", { name: "READY" })).toBeVisible();
  await p.locator("main a[href*='sessions/new']").click();
  await input(p, "title").fill("Check basket");
  await button(p, "Start session").click();
  await expect(p.locator("#composer")).toBeVisible();
  const session = p.url();
  await expect(p.getByText("Live", { exact: true })).toBeVisible();
  expect((await member.request.get(session)).status()).toBe(404);
  await member.goto("/sessions/new/");
  await expect(member.getByText(/Another session is active/)).toBeVisible();
  await input(member, "parallel").check();
  await expect(member.locator("select[name=project]")).toHaveCount(0);
  await button(member, "Start session").click();
  await expect(member.locator("#composer")).toBeVisible();
  await expect(member.locator("h1")).toHaveText(/^Shop · [0-9a-f]{6}$/);
  member.once("dialog", (dialog) => dialog.accept());
  await button(member, "Stop session").click();
  await expect(member.locator(".verdict")).toBeVisible();
  const source = p.getByLabel("File contents");
  const task = input(p, "message");
  await expect(source).toHaveCount(0);
  await expect(button(p, "Review changes →")).toBeDisabled();
  await expect(button(p, "Preview")).toHaveCount(0);
  await button(p, "Change heading to Welcome").click();
  await expect(task).toHaveValue("Change heading to Welcome");
  await p.setViewportSize({ width: 375, height: 812 });
  await button(p, "Code").click();
  await expect(source).toBeInViewport();
  await expect(source).toContainText("Shopping cart");
  await expect(p.getByLabel("Repository file")).toHaveValue("index.html");
  await expect(p.locator("iframe")).toHaveCount(0);
  await button(p, "Close code").click();
  await expect(task).toHaveValue("Change heading to Welcome");
  expect(await p.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await p.setViewportSize({ width: 1280, height: 800 });
  await task.fill("Fix the empty cart heading");
  await task.press("Control+Enter");
  await expect(p.locator("#thread")).toContainText("Fix the empty cart heading");
  await expect(task).toBeVisible();
  await button(p, "Code").click();
  await expect(source).toContainText("Your cart is empty");
  await button(p, "Show original").click();
  await expect(source).toContainText("Shopping cart");
  await button(p, "Show edits").click();
  await expect(source).toContainText("Your cart is empty");
  await p.keyboard.press("Escape");
  await expect(source).toHaveCount(0);
  const previous = p.getByText("Fix the empty cart heading", { exact: true });
  await previous.dblclick();
  await expect(task).toHaveValue("Fix the empty cart heading");
  await task.fill("Keep this draft");
  await previous.click({ button: "right" });
  await button(p, "Reuse prompt").click();
  await expect(task).toHaveValue("Keep this draft\nFix the empty cart heading");
  await expect(p.locator(".line.USER")).toHaveCount(1);
  await button(p, "Prompt actions").click();
  await expect(button(p, "Copy prompt")).toBeVisible();
  await p.keyboard.press("Escape");
  await task.fill("Run checks");
  await button(p, "Run command").click();
  await expect(p.locator("#thread")).toContainText("Run checks");
  await expect(task).toBeVisible();
  await expect(p.getByRole("timer")).toContainText("left");
  await expect(p.locator(".route-label").first()).toHaveText("You · Built-in command");
  await expect(p.locator("#usage")).toContainText(/0 tokens · est. USD 0/);
  await link(p, "Review changes →").click();
  await expect(link(p, "← Back to chat")).toHaveAttribute("href", new URL(session).pathname);
  await button(p, "Run check and show diff").click();
  await expect(p.locator(".file-diff")).toContainText("Your cart is empty");
  await expect(p.locator(".evidence")).toContainText("Passed");
  await input(p, "approve").check();
  await button(p, "Push and open PR").click();
  await expect(button(p, "Merge pull request")).toBeVisible();
  await expect(input(p, "approve")).not.toBeChecked();
  await input(p, "approve").check();
  await button(p, "Merge pull request").click();
  await expect(p.locator("main")).toContainText("Merged into main");
  await link(p, "History").click();
  await input(p, "q").fill("basket");
  await button(p, "Apply").click();
  await p.locator(".ledger a").click();
  await expect(p.locator(".verdict")).toContainText("Workspace removed");
  await expect(p.locator(".verdict")).toContainText("Pull request merged");
  await expect(p.locator(".event").first()).toBeVisible();
  await member.goto(team + "sessions/");
  await member.locator(".ledger a").filter({ hasText: "Check basket" }).click();
  await expect(member.locator(".shared-note")).toBeVisible();
  expect(await member.content()).not.toContain("Fix the empty cart heading");
  await p.goto("/dashboard/");
  await expect(p.locator(".desk .ledger")).toBeVisible();
  await p.keyboard.press("Control+k");
  await p.getByRole("searchbox").fill("basket");
  await expect(p.locator("#matches")).toContainText("Check basket");
  await p.keyboard.press("Escape");
  await p.setViewportSize({ width: 375, height: 812 });
  for (const path of ["/dashboard/", "/history/", session, session + "review/", "/privacy/"]) {
    await p.goto(path);
    await expect(p.locator("main")).toBeVisible();
    expect(await p.evaluate(() => document.documentElement.scrollWidth), path).toBeLessThanOrEqual(375);
  }
  await button(p, "Toggle sidebar").click();
  await button(p, "Sign out").click();
  await expect(button(p, "Sign in")).toBeVisible();
  expect((await p.request.get("/auth/me")).status()).toBe(401);
  await member.close();
  expect(issues).toEqual([]);
});

test("a model prompt keeps its draft and adds only a line reference", async ({ page: p }) => {
  // Use a synthetic session and intercept reads. Never send a prompt to a provider.
  await p.goto("/");
  await p.route("**/sessions/sample/code/**", (route) =>
    route.fulfill({
      json: {
        files: ["index.html"],
        path: "index.html",
        text: "<h1>Example</h1>",
        original: null,
        live: true,
      },
    }),
  );
  let socket;
  await p.routeWebSocket("**/ws/sessions/sample/", (ws) => {
    socket = ws;
  });
  await p.route("**/sessions/sample/", async (route) => {
    const res = await p.request.get("/");
    const markup = await res.text();
    const data = {
      row: {
        title: "Habit tracker",
        url: "/sessions/sample/",
        project: { url: "/", repo: "sample/site" },
        target: "main",
        runtime: "Code only",
        base: "abcd1234",
        status: "RUNNING",
        branch: "sample",
      },
      deadline: new Date(Date.now() + 3600000).toISOString(),
      created: new Date().toISOString(),
      chat: { current: true, busy: false, entries: [], version: "1" },
      config: { provider: "openrouter", model: "openrouter/free", free: true },
      code_only: true,
    };
    const body = markup.replace(
      /(<script id="cloud-page"[^>]*>)(.*?)(<\/script>)/s,
      (_, start, json, end) =>
        start + JSON.stringify({ ...JSON.parse(json), screen: "session", data }) + end,
    );
    await route.fulfill({ contentType: "text/html", body });
  });
  await p.goto("/sessions/sample/");
  await expect(p.getByText(/Heading check only/)).toBeVisible();
  await button(p, "Create docs/usage.md with a short guide to this project").click();
  await expect(input(p, "message")).toHaveValue(/docs\/usage.md/);
  await input(p, "message").fill("Check this line");
  await button(p, "Code").click();
  await button(p, "Add line 1 to prompt").click();
  await expect(input(p, "message")).toHaveValue("Check this line\nindex.html:1");
  await expect(input(p, "message")).toBeFocused();
  await expect(button(p, "Send")).toBeVisible();
  await expect.poll(() => !!socket).toBeTruthy();
  await p.setViewportSize({ width: 375, height: 812 });
  const approval = {
    ticket: "one-use",
    command: "npm install",
    expires: new Date(Date.now() + 240000).toISOString(),
  };
  socket.send(
    JSON.stringify({
      status: "RUNNING",
      current: true,
      busy: true,
      version: "2",
      entries: [{ role: "USER", engine: "openrouter", content: "Install dependencies" }],
      approval,
    }),
  );
  const form = p.locator(".command-review");
  await expect(form).toBeVisible();
  await expect(form.locator("pre")).toHaveText("npm install");
  await expect(button(p, "Deny and stop")).toBeVisible();
  await expect(input(p, "message")).toHaveCount(0);
  expect(await p.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await p.route("**/sessions/sample/chat/", (route) => route.fulfill({ status: 204 }));
  const pending = p.waitForRequest("**/sessions/sample/chat/");
  await button(p, "Approve once").click();
  const params = new URLSearchParams((await pending).postData());
  expect(params.get("ticket")).toBe("one-use");
  expect(params.get("action")).toBe("approve_command");
  expect(params.has("command")).toBeFalsy();
});

test("account forms stay centered over the background and remain scrollable on short screens", async ({
  page: p,
}) => {
  for (const [width, height] of [
    [1086, 625],
    [870, 500],
    [375, 812],
    [1440, 900],
  ]) {
    await p.setViewportSize({ width, height });
    await p.goto("/accounts/login/");
    await expect(p.locator(".auth h1")).toHaveText("Sign in");
    const card = await p.locator(".auth section").boundingBox();
    expect(Math.abs(card.x + card.width / 2 - width / 2)).toBeLessThan(2);
    expect(card.y).toBeGreaterThan(60);
    expect(await p.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    if (height >= 625) await expect(button(p, "Sign in")).toBeInViewport();
    const end = await p.evaluate(() => ({
      wave: document.getElementById("terrain").getBoundingClientRect().bottom,
      page: document.documentElement.scrollHeight,
    }));
    expect(Math.abs(end.wave - end.page)).toBeLessThanOrEqual(2);
  }
  await p.goto("/accounts/signup/");
  await button(p, "Create account").scrollIntoViewIfNeeded();
  await expect(button(p, "Create account")).toBeInViewport();
});
