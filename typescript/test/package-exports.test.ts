import { createRequire } from "node:module";
import { join, resolve } from "node:path";

import { describe, expect, it } from "vitest";

const root = resolve(__dirname, "..");

describe("package exports", () => {
  // Node resolves a package's own name through its `exports` map, so this
  // fails with ERR_PACKAGE_PATH_NOT_EXPORTED if "./package.json" is dropped.
  it("lets consumers read keenable/package.json", () => {
    const require = createRequire(join(root, "package.json"));
    expect(require.resolve("keenable/package.json")).toBe(
      join(root, "package.json"),
    );
    expect((require("keenable/package.json") as { name: string }).name).toBe(
      "keenable",
    );
  });
});
