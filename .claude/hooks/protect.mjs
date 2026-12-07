// PreToolUse hook: refuse edits to files that must not be changed by hand.
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const input = JSON.parse(readFileSync(0, "utf8") || "{}");
const file = input.tool_input?.file_path;
if (!file) process.exit(0);

const rel = path.relative(root, path.resolve(file)).replaceAll("\\", "/");
const name = path.basename(rel);

const rules = [
  [
    (r) => r.startsWith("frontend/src/vendor/"),
    "frontend/src/vendor/ holds third-party components under MIT + Commons Clause and must stay byte-for-byte unchanged. Wrap or restyle them from outside instead.",
  ],
  [
    () => name === ".env" || (name.startsWith(".env.") && name !== ".env.example"),
    ".env files hold real secrets and must not be edited by Claude. Change .env.example (and docs/configuration.md) instead, and tell the user what to set.",
  ],
  [
    () => name === "package-lock.json",
    "package-lock.json is generated. Change package.json and run npm install instead.",
  ],
];

for (const [matches, reason] of rules) {
  if (matches(rel)) {
    process.stderr.write(`Blocked edit to ${rel}: ${reason}\n`);
    process.exit(2);
  }
}
process.exit(0);
