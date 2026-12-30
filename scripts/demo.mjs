#!/usr/bin/env node
/**
 * One-command local demo.
 *
 *   pnpm demo
 *
 * Seeds `demo.db` with a tenant-scoped demo account, then starts the API and
 * the web app against it. Everything is local: SQLite, no Redis, no provider
 * keys, no network calls. The seed is idempotent, so re-running refreshes the
 * sample data instead of duplicating it.
 *
 * Flags:
 *   --api-only     start only the API
 *   --web-only     start only the web app (assumes the API is already up)
 *   --reset        delete demo.db before seeding
 *   --no-seed      skip seeding (start against the existing demo.db)
 *   --doctor       run preflight checks only, then exit
 */

import { spawn, spawnSync } from "node:child_process";
import { existsSync, readdirSync, rmSync } from "node:fs";
import { createConnection } from "node:net";
import path from "node:path";
import process from "node:process";

const ROOT = path.resolve(import.meta.dirname, "..");
const DEMO_DB = path.join(ROOT, "demo.db");
const API_PORT = Number(process.env.DEMO_API_PORT ?? 8000);
const WEB_PORT = Number(process.env.DEMO_WEB_PORT ?? 3000);

// Same rule as scripts/seed.py, e2e/api-launcher.py and e2e/helpers.ts: use
// the default only when the variable is unset; fail fast if it is set but
// blank, so a blank CI secret cannot seed or advertise an empty credential.
function envRequiredNonblank(name, fallback) {
  const raw = process.env[name];
  if (raw === undefined) return fallback;
  if (!raw.trim()) {
    throw new Error(`${name} is set but blank; unset it or provide a value.`);
  }
  return raw;
}

const DEMO_EMAIL = envRequiredNonblank("DEMO_EMAIL", "demo@vaeloom.app").trim().toLowerCase();
const DEMO_PASSWORD = envRequiredNonblank("DEMO_PASSWORD", "demo1234");

const args = new Set(process.argv.slice(2));
const apiOnly = args.has("--api-only");
const webOnly = args.has("--web-only");
const reset = args.has("--reset");
const noSeed = args.has("--no-seed");
const doctorOnly = args.has("--doctor");

/**
 * Preflight: name the missing tool and the exact fix, instead of letting
 * spawn() fail with a bare ENOENT. Each check prints one line; any failure
 * exits non-zero before seeding or starting anything.
 */
function commandOnPath(name) {
  // Probe the bare name: `where` resolves PATHEXT (.cmd shims like pnpm do
  // not have a .exe), while the child_process spawns below already select
  // the platform-correct shim/executable.
  const where = spawnSync(
    process.platform === "win32" ? "where" : "which",
    [name],
    { encoding: "utf8" },
  );
  return where.status === 0;
}

/**
 * Playwright's Chromium is only needed for PDF resume compilation; the rest
 * of the demo works without it, so its absence is a warning with the fix,
 * never a preflight failure. Browsers live in PLAYWRIGHT_BROWSERS_PATH or
 * the per-OS cache dir (`playwright install` defaults).
 */
function playwrightChromiumPresent() {
  const candidates = [];
  if (process.env.PLAYWRIGHT_BROWSERS_PATH) {
    candidates.push(process.env.PLAYWRIGHT_BROWSERS_PATH);
  } else if (process.platform === "win32") {
    if (process.env.LOCALAPPDATA) {
      candidates.push(path.join(process.env.LOCALAPPDATA, "ms-playwright"));
    }
  } else if (process.platform === "darwin") {
    candidates.push(path.join(process.env.HOME ?? "", "Library", "Caches", "ms-playwright"));
  } else {
    candidates.push(path.join(process.env.HOME ?? "", ".cache", "ms-playwright"));
  }
  return candidates.some((dir) => {
    try {
      return readdirSync(dir).some((entry) => entry.startsWith("chromium"));
    } catch {
      return false;
    }
  });
}

function doctor(startApi, startWeb) {
  const problems = [];
  const warnings = [];
  const [nodeMajor, nodeMinor] = process.versions.node
    .split(".")
    .map(Number);
  const nodeTooOld =
    nodeMajor < 22 ||
    (nodeMajor === 22 && nodeMinor < 24);
  if (nodeTooOld) {
    problems.push(
      `Node ${process.versions.node} is too old — install Node 22.24.0+ (https://nodejs.org) and retry.`,
    );
  }
  // uv only gates API-backed modes: --web-only against an existing API must
  // not fail here. pnpm gates web startup unconditionally (start() spawns it
  // by name) -- installed node_modules do not substitute for the binary.
  if (startApi && !commandOnPath("uv")) {
    problems.push(
      "uv not found — install it: https://docs.astral.sh/uv/getting-started/installation/ (Windows: `powershell -c \"irm https://astral.sh/uv/install.ps1 | iex\"`).",
    );
  }
  if (startWeb && !commandOnPath("pnpm")) {
    problems.push(
      "pnpm not found — install it (`corepack enable`) then run `pnpm install`.",
    );
  }
  if (startWeb && !existsSync(path.join(ROOT, "node_modules", ".pnpm"))) {
    problems.push(
      "node_modules looks incomplete — run `pnpm install` from the repo root.",
    );
  }
  if (startApi && !playwrightChromiumPresent()) {
    warnings.push(
      "Playwright Chromium not found — PDF resume export will fail with 503 until you run `uv run --project apps/api playwright install chromium` (everything else works without it).",
    );
  }
  for (const w of warnings) console.warn(`  ! ${w}`);
  if (problems.length > 0) {
    console.error("\nDemo preflight failed:");
    for (const p of problems) console.error(`  - ${p}`);
    console.error("");
    process.exit(1);
  }
  console.log(
    `Preflight OK: Node ${process.versions.node}, uv and pnpm on PATH, dependencies installed.`,
  );
}

if (apiOnly && webOnly) {
  console.error("Pick one of --api-only or --web-only.");
  process.exit(1);
}

/**
 * The API loads `apps/api/.env` with override=False. Every variable that points
 * at a shared or paid service is overridden here so the demo can never write to
 * a remote database, cache, or provider account.
 */
const demoDatabaseUrl = `sqlite+aiosqlite:///${DEMO_DB.replaceAll("\\", "/")}`;
const demoEnv = {
  ...process.env,
  DATABASE__URL: demoDatabaseUrl,
  DATABASE_URL: demoDatabaseUrl,
  DATABASE_MIGRATION__URL: demoDatabaseUrl,
  // The local .env may carry an explicit migration target. Without this
  // override the API would try to run Alembic against it even though
  // DATABASE__URL points at demo.db; the remote-DDL guard then refuses to boot.
  VAELOOM_TARGET_URL: demoDatabaseUrl,
  JWT_SECRET: "demo-jwt-secret-not-for-production-32-chars",
  ENCRYPTION_KEY: "demo-encryption-key-not-for-prod-32b=",
  LLM_PROVIDER: "groq",
  LLM_API_KEY: "",
  GEMINI_API_KEY: "",
  GROQ_API_KEY: "",
  OPENAI_API_KEY: "",
  ANTHROPIC_API_KEY: "",
  OLLAMA_API_KEY: "",
  JEV_API_KEY: "",
  SSO_PROVIDERS: "{}",
  REDIS__URL: "",
  REDIS_URL: "",
  RATE_LIMIT_REDIS_URL: "",
  SENTRY_DSN: "",
  SENTRY_TRACES_SAMPLE_RATE: "0.0",
  NEXT_PUBLIC_SENTRY_DSN: "",
  OTEL_SDK_DISABLED: "true",
  ENVIRONMENT: "development",
  ALLOW_LOCAL_API: "true",
  // The ORM echoes every statement in `local`; the demo would spend its first
  // screen printing CREATE TABLE statements otherwise.
  DATABASE__ECHO: "false",
};

function isPortFree(port) {
  return new Promise((resolve) => {
    const socket = createConnection({ host: "127.0.0.1", port });
    socket.setTimeout(400);
    socket.once("connect", () => {
      socket.destroy();
      resolve(false);
    });
    socket.once("timeout", () => {
      socket.destroy();
      resolve(true);
    });
    socket.once("error", () => resolve(true));
  });
}

function platformCommand(name, commandArgs) {
  if (process.platform !== "win32") return [name, commandArgs];
  // pnpm and uv resolve to shims on Windows. `uv.exe` is directly executable;
  // pnpm's `.cmd` shim needs a command interpreter. Passing the arguments as an
  // array to cmd.exe keeps Node from concatenating them into one unescaped
  // string, which is what `shell: true` would do.
  if (name === "pnpm") {
    return ["cmd.exe", ["/d", "/c", "pnpm.cmd", ...commandArgs]];
  }
  return [`${name}.exe`, commandArgs];
}

function runSeed() {
  console.log("\nSeeding demo.db (idempotent)...\n");
  const [file, seedArgs] = platformCommand("uv", [
    "run",
    "--project",
    "apps/api",
    "python",
    "apps/api/scripts/seed.py",
  ]);
  const result = spawnSync(file, seedArgs, {
    cwd: ROOT,
    env: demoEnv,
    stdio: "inherit",
  });
  if (result.status !== 0) {
    console.error("\nSeed failed. Run `pnpm install` and retry.");
    process.exit(result.status ?? 1);
  }
}

const children = [];

function start(name, command, commandArgs, extraEnv = {}) {
  const [file, fileArgs] = platformCommand(command, commandArgs);
  const child = spawn(file, fileArgs, {
    cwd: ROOT,
    env: { ...demoEnv, ...extraEnv },
    stdio: ["ignore", "pipe", "pipe"],
  });
  children.push(child);
  const prefix = `[${name}] `;
  const forward = (stream) => {
    let buffered = "";
    stream.setEncoding("utf8");
    stream.on("data", (chunk) => {
      buffered += chunk;
      const lines = buffered.split(/\r?\n/);
      buffered = lines.pop() ?? "";
      for (const line of lines) console.log(prefix + line);
    });
  };
  forward(child.stdout);
  forward(child.stderr);
  child.on("exit", (code) => {
    if (code !== 0 && code !== null) {
      console.error(`${prefix}exited with code ${code}`);
      shutdown(code);
    }
  });
  return child;
}

function stop(child) {
  if (child.exitCode !== null || child.killed) return;
  if (process.platform === "win32") {
    spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], {
      stdio: "ignore",
    });
  } else {
    child.kill("SIGTERM");
  }
}

let shuttingDown = false;
function shutdown(code = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  for (const child of children) stop(child);
  process.exit(code);
}

async function waitFor(url, label, timeoutMs = 90_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(2000) });
      if (response.ok) return true;
    } catch {
      // not up yet
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  console.error(`${label} did not become ready at ${url} within ${timeoutMs / 1000}s.`);
  return false;
}

async function main() {
  const startApi = !webOnly;
  const startWeb = !apiOnly;
  doctor(startApi, startWeb);
  if (doctorOnly) return;

  if (reset && existsSync(DEMO_DB)) {
    rmSync(DEMO_DB, { force: true });
    console.log("Removed demo.db");
  }

  if (!noSeed && !webOnly) runSeed();

  if (startApi && !(await isPortFree(API_PORT))) {
    console.error(
      `Port ${API_PORT} is already in use. Stop the process on it (or run \`pnpm demo --web-only\`).`,
    );
    process.exit(1);
  }
  if (startWeb && !(await isPortFree(WEB_PORT))) {
    console.error(
      `Port ${WEB_PORT} is already in use. Stop the process on it (or run \`pnpm demo --api-only\`).`,
    );
    process.exit(1);
  }

  if (startApi) {
    start("api", "uv", [
      "run",
      "--project",
      "apps/api",
      "python",
      "-m",
      "uvicorn",
      "api.main:app",
      "--host",
      "127.0.0.1",
      "--port",
      String(API_PORT),
      "--no-server-header",
    ]);
    if (!(await waitFor(`http://127.0.0.1:${API_PORT}/health`, "API"))) shutdown(1);
  }

  if (startWeb) {
    // NEXT_PUBLIC_DEMO_* exists only because this launcher already prints
    // the same credentials to the terminal; it lets the login page show the
    // demo account and hide SSO buttons that can only fail here
    // (SSO_PROVIDERS="{}" above). Never set these in a real deployment.
    const webEnv = {
      NEXT_PUBLIC_DEMO_MODE: "true",
      NEXT_PUBLIC_DEMO_EMAIL: DEMO_EMAIL,
      NEXT_PUBLIC_DEMO_PASSWORD: DEMO_PASSWORD,
      ...(API_PORT === 8000
        ? {}
        : { NEXT_PUBLIC_API_URL: `http://127.0.0.1:${API_PORT}` }),
    };
    start(
      "web",
      "pnpm",
      ["--filter", "@vaeloom/web", "exec", "next", "dev", "-p", String(WEB_PORT)],
      webEnv,
    );
    if (!(await waitFor(`http://localhost:${WEB_PORT}/login`, "Web"))) shutdown(1);
  }

  console.log("\n" + "=".repeat(64));
  if (startWeb) console.log(`  Open     http://127.0.0.1:${WEB_PORT}/login`);
  if (startApi) {
    console.log(`  API      http://127.0.0.1:${API_PORT}/docs`);
    if (startWeb) {
      console.log(`  Swagger  Sign in on http://127.0.0.1:${WEB_PORT}/login first so /docs shares the session cookie (or click Authorize in Swagger).`);
    }
  }
  const pwDisplay = process.env.DEMO_PASSWORD ? "(from DEMO_PASSWORD env)" : "(local demo default)";
  console.log(`  Sign in  ${DEMO_EMAIL} ${pwDisplay}`);
  console.log(`  Data     ${DEMO_DB}`);
  if (startApi) {
    console.log(
      "  Note     Scheduled jobs are stored only -- no queue worker runs in\n" +
        "           the demo, so they will not fire. PDF export needs Chromium\n" +
        "           (see the preflight warning above if it is missing).",
    );
  }
  console.log("=".repeat(64) + "\n");
  console.log("Press Ctrl+C to stop.\n");
}

process.on("SIGINT", () => shutdown(0));
process.on("SIGTERM", () => shutdown(0));

main().catch((error) => {
  console.error(error);
  shutdown(1);
});
