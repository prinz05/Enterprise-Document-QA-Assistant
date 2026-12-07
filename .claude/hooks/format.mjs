// PostToolUse hook: format (and lint-fix) the file Claude just edited.
//   backend/**/*.py  -> ruff check --fix, ruff format (backend's pyproject.toml settings)
//   frontend/**      -> prettier --write (frontend's .prettierrc / .prettierignore; src/vendor is skipped)
// Lint errors ruff cannot fix are reported back to Claude (exit 2); formatting never blocks.
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const input = JSON.parse(readFileSync(0, "utf8") || "{}");
const file = input.tool_input?.file_path;
if (!file || !existsSync(file)) process.exit(0);

const rel = path.relative(root, path.resolve(file)).replaceAll("\\", "/");

function firstExisting(...candidates) {
  return candidates.find((p) => existsSync(p));
}

if (rel.startsWith("backend/") && rel.endsWith(".py") && !rel.includes("/.venv/")) {
  const backend = path.join(root, "backend");
  const ruff =
    firstExisting(path.join(backend, ".venv", "Scripts", "ruff.exe"), path.join(backend, ".venv", "bin", "ruff")) ??
    "ruff";
  const abs = path.resolve(file);
  const check = spawnSync(ruff, ["check", "--fix", "--quiet", abs], { cwd: backend, encoding: "utf8" });
  spawnSync(ruff, ["format", "--quiet", abs], { cwd: backend, encoding: "utf8" });
  if (check.error) process.exit(0); // ruff not installed: nothing to do
  if (check.status !== 0) {
    process.stderr.write(`ruff found problems it could not fix in ${rel}:\n${check.stdout}${check.stderr}`);
    process.exit(2);
  }
  process.exit(0);
}

const prettierExts = /\.(jsx?|mjs|cjs|tsx?|css|json|md|html|ya?ml)$/;
if (
  rel.startsWith("frontend/") &&
  prettierExts.test(rel) &&
  !/^frontend\/(src\/vendor|node_modules|dist)\//.test(rel)
) {
  const frontend = path.join(root, "frontend");
  const prettier = path.join(frontend, "node_modules", "prettier", "bin", "prettier.cjs");
  if (!existsSync(prettier)) process.exit(0); // npm ci not run yet
  spawnSync(process.execPath, [prettier, "--write", "--ignore-unknown", "--log-level", "warn", path.resolve(file)], {
    cwd: frontend,
    encoding: "utf8",
  });
}
process.exit(0);
