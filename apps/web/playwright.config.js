import { defineConfig } from "@playwright/test";
if (!process.env.TEST_ORIGIN) throw Error("Run npm test to start the disposable server.");
export default defineConfig({
  testDir: "tests",
  workers: 1,
  timeout: 120000,
  expect: { timeout: 15000 },
  use: {
    baseURL: process.env.TEST_ORIGIN,
    channel: process.platform === "win32" ? "msedge" : undefined,
    actionTimeout: 15000,
  },
});
