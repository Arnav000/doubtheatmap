// Runs CI's lint, type and test checks for both services side by side.
//   node scripts/check.mjs          everything
//   node scripts/check.mjs web      only apps/web (or: ai)
// Prints one line per check, and the output of the ones that failed.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

const dir = (path) => fileURLToPath(new URL(`../${path}`, import.meta.url));
const venv = [".venv/Scripts/python.exe", ".venv/bin/python"]
  .map((path) => dir(`services/ai/${path}`))
  .find(existsSync);
const python = venv ? `"${venv}"` : "python";

const CHECKS = [
  { service: "web", name: "lint", command: "npm run lint" },
  { service: "web", name: "typecheck", command: "npm run typecheck" },
  { service: "web", name: "test", command: "npm test", usesDatabase: true },
  { service: "ai", name: "ruff", command: `${python} -m ruff check .` },
  { service: "ai", name: "format", command: `${python} -m ruff format --check .` },
  { service: "ai", name: "mypy", command: `${python} -m mypy app eval tests` },
  { service: "ai", name: "pytest", command: `${python} -m pytest -q`, usesDatabase: true },
];
const CWD = { web: dir("apps/web"), ai: dir("services/ai") };

function run({ service, name, command }) {
  const started = performance.now();
  return new Promise((resolve) => {
    const child = spawn(command, { cwd: CWD[service], shell: true, stdio: ["ignore", "pipe", "pipe"] });
    let output = "";
    child.stdout.on("data", (chunk) => (output += chunk));
    child.stderr.on("data", (chunk) => (output += chunk));
    child.on("close", (code) => {
      const seconds = ((performance.now() - started) / 1000).toFixed(1);
      console.log(`${code === 0 ? "ok  " : "FAIL"} ${service} ${name} ${seconds}s`);
      if (code !== 0) console.log(output.trimEnd());
      resolve(code === 0);
    });
  });
}

const only = process.argv[2];
if (only && !(only in CWD)) {
  console.error(`Unknown service "${only}". Use web or ai.`);
  process.exit(2);
}
const checks = CHECKS.filter((check) => !only || check.service === only);

// Both test suites empty the same database, so with one set they take turns.
const sharesDatabase = (check) => check.usesDatabase && Boolean(process.env.TEST_DATABASE_URL);
let turn = Promise.resolve();
const results = checks.map((check) => (sharesDatabase(check) ? (turn = turn.then(() => run(check))) : run(check)));

if (!process.env.TEST_DATABASE_URL) console.log("TEST_DATABASE_URL isn't set, so the database tests are skipped.");
process.exitCode = (await Promise.all(results)).every(Boolean) ? 0 : 1;
