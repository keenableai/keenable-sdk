import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { build } from "tsup";
import { afterAll, describe, expect, it } from "vitest";

import { VERSION } from "../src/index.js";

const root = resolve(__dirname, "..");
const { version } = JSON.parse(readFileSync(join(root, "package.json"), "utf8")) as {
  version: string;
};

describe("VERSION", () => {
  const out = mkdtempSync(join(tmpdir(), "keenable-build-"));
  afterAll(() => rmSync(out, { recursive: true, force: true }));

  it("is exported from the source entry point", () => {
    expect(typeof VERSION).toBe("string");
  });

  // The source falls back to "0.0.0-dev" when the build's `__VERSION__` define
  // is missing, so only the built package shows the version consumers receive.
  it("in the built package equals the version in package.json", async () => {
    await build({
      config: join(root, "tsup.config.ts"),
      entry: [join(root, "src/index.ts")],
      format: ["esm"],
      outDir: out,
      dts: false,
      sourcemap: false,
      silent: true,
    });
    const built = (await import(pathToFileURL(join(out, "index.js")).href)) as {
      VERSION: string;
    };
    expect(built.VERSION).toBe(version);
    expect(built.VERSION).not.toBe("0.0.0-dev");
  }, 60_000);
});
