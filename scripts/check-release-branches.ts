/**
 * Fails if anything could delete a release/* branch.
 *
 *   node scripts/check-release-branches.ts          # no script or workflow deletes branches
 *   node scripts/check-release-branches.ts --live   # also: GitHub blocks deleting release/*
 *
 * `--live` needs `gh` (GH_TOKEN in CI). An admin applies the ruleset once with:
 *   gh api -X POST repos/keenableai/keenable-sdk/rulesets --input .github/rulesets/keep-release-branches.json
 * Needs Node 22.18+ (it runs this file as TypeScript).
 */
import { execFileSync } from "node:child_process";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../", import.meta.url));
const SCANNED = ["scripts", ".github"];
const SELF = "scripts/check-release-branches.ts";

// --delete-branch on a merge; git push --delete, -d or an empty source (":ref");
// a DELETE on a refs API path.
const DELETIONS = [
  /--delete-branch/,
  /git push\b[^#\n]*\s(--delete|-d)(\s|$)/,
  /git push\b[^#\n]*\s["']?:[\w./$-]/,
  /DELETE\b[^#\n]*\brefs\b/,
];

export function findBranchDeletions(text: string): number[] {
  return text
    .split("\n")
    .flatMap((line, i) => (DELETIONS.some((re) => re.test(line)) ? [i + 1] : []));
}

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

/** `path:line` for every line under scripts/ and .github/ that deletes a branch. */
export function scanRepo(root = ROOT): string[] {
  return SCANNED.flatMap((dir) => files(join(root, dir)))
    .map((path) => relative(root, path))
    .filter((path) => path !== SELF && !path.endsWith(".json"))
    .flatMap((path) => findBranchDeletions(readFileSync(join(root, path), "utf8")).map((n) => `${path}:${n}`));
}

function main(): void {
  const repo = process.env.GITHUB_REPOSITORY ?? "keenableai/keenable-sdk";
  let ok = true;
  const hits = scanRepo();
  if (hits.length > 0) {
    console.error(`error: these lines delete branches; release branches must be kept:\n  ${hits.join("\n  ")}`);
    ok = false;
  }
  if (process.argv.includes("--live")) {
    // Rules from every active ruleset (repo and org) that apply to a release branch name.
    const out = execFileSync("gh", ["api", `repos/${repo}/rules/branches/release/all-v0.0.0`, "--jq", "[.[].type]"], {
      encoding: "utf8",
    });
    const rules = JSON.parse(out) as string[];
    if (!rules.includes("deletion")) {
      console.error(
        `error: GitHub does not block deleting release/* in ${repo} (rules: ${rules.join(",") || "none"}). Ask an admin to run:\n` +
          `  gh api -X POST repos/${repo}/rulesets --input .github/rulesets/keep-release-branches.json`,
      );
      ok = false;
    }
  }
  if (!ok) process.exit(1);
  console.log("release branches are kept");
}

if (process.argv[1] && import.meta.url === new URL(`file://${process.argv[1]}`).href) main();
