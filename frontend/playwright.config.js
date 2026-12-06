// End-to-end tests: a real browser against a real backend (offline model, in-memory vector store, throwaway
// SQLite database) and the Vite dev server. Run with `npm run e2e`; see docs/architecture.md ("Testing").
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "@playwright/test";

const here = path.dirname(fileURLToPath(import.meta.url));
const backendDir = path.resolve(here, "../backend");

const BACKEND_PORT = 8110;
const FRONTEND_PORT = 5180;
const FRONTEND_URL = `http://127.0.0.1:${FRONTEND_PORT}`;

// A fresh database per run. The id is set in the main process, so test workers see the same file.
process.env.E2E_RUN_ID ||= String(Date.now());
const dbFile = path.join(os.tmpdir(), `docqa-e2e-${process.env.E2E_RUN_ID}.db`).replaceAll("\\", "/");

// The Python that has the backend's dependencies. In CI it is the one on PATH.
const python = process.env.E2E_PYTHON || "python";

export const ADMIN = { email: "boss@example.com", password: "admin-password-1" };

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1, // the tests share one backend, so they run one after another
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: FRONTEND_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    viewport: { width: 1400, height: 860 },
  },
  webServer: [
    {
      command: `"${python}" -m uvicorn app.main:app --host 127.0.0.1 --port ${BACKEND_PORT}`,
      cwd: backendDir,
      url: `http://127.0.0.1:${BACKEND_PORT}/api/health`,
      reuseExistingServer: false,
      timeout: 90_000,
      env: {
        ENVIRONMENT: "development",
        LLM_PROVIDER: "fake",
        QDRANT_URL: ":memory:",
        EMBEDDING_DIM: "64",
        DATABASE_URL: `sqlite+aiosqlite:///${dbFile}`,
        JWT_SECRET: "e2e-secret-that-is-at-least-32-bytes-long",
        ADMIN_EMAIL: ADMIN.email,
        ADMIN_PASSWORD: ADMIN.password,
        APP_BASE_URL: FRONTEND_URL, // invitation links point at the page under test
        MAIL_PROVIDER: "console",
        AUTH_RATE_LIMIT_PER_MINUTE: "0", // many sign-ups from one address in one minute
        CHAT_RATE_LIMIT_PER_MINUTE: "0",
        LANGFUSE_PUBLIC_KEY: "",
        LANGFUSE_SECRET_KEY: "",
      },
    },
    {
      command: `node ./node_modules/vite/bin/vite.js --host 127.0.0.1 --port ${FRONTEND_PORT} --strictPort`,
      cwd: here,
      url: FRONTEND_URL,
      reuseExistingServer: false,
      timeout: 60_000,
      env: { VITE_API_PROXY: `http://127.0.0.1:${BACKEND_PORT}` },
    },
  ],
});
