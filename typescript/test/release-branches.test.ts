/** Release branches are kept: no script or workflow may delete a branch. */
import { describe, expect, it } from "vitest";

import { findBranchDeletions, scanRepo } from "../../scripts/check-release-branches.js";

describe("release branches are kept", () => {
  it("no script or workflow deletes a branch", () => {
    expect(scanRepo()).toEqual([]);
  });

  it.each([
    'gh(["pr", "merge", pr, "--squash", "--delete-branch"]);',
    "gh pr merge 1 --squash --delete-branch",
    "git push origin --delete release/all-v1.0.0",
    "git push origin -d release/all-v1.0.0",
    'git push origin ":$branch"',
    "git push origin :release/all-v1.0.0",
    "gh api -X DELETE repos/x/git/refs/heads/release/all-v1.0.0",
  ])("catches %s", (line) => {
    expect(findBranchDeletions(`ok\n${line}\n`)).toEqual([2]);
  });

  it.each(['git push origin "$branch"', "git push -u origin release/all-v1.0.0", "git branch -d local"])(
    "allows %s",
    (line) => {
      expect(findBranchDeletions(line)).toEqual([]);
    },
  );
});
