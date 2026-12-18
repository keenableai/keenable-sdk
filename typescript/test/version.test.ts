import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { build } from "tsup";
import ts from "typescript";
import { afterAll, describe, expect, it } from "vitest";

const root = resolve(__dirname, "..");
const { version } = JSON.parse(readFileSync(join(root, "package.json"), "utf8")) as {
  version: string;
};

describe("VERSION", () => {
  const out = mkdtempSync(join(tmpdir(), "keenable-build-"));
  afterAll(() => rmSync(out, { recursive: true, force: true }));

  // The source falls back to "0.0.0-dev" when the build's `__VERSION__` define
  // is missing, so only the built package shows the version consumers receive.
  it("in the built package equals the version in package.json", async () => {
    await build({
      config: join(root, "tsup.config.ts"),
      // tsup reads entries as glob patterns, which take "/" only: a Windows
      // path's backslashes would match nothing.
      entry: [join(root, "src/index.ts").replaceAll("\\", "/")],
      format: ["esm"],
      outDir: out,
      sourcemap: false,
      silent: true,
    });
    const built = (await import(pathToFileURL(join(out, "index.js")).href)) as {
      VERSION: string;
    };
    expect(built.VERSION).toBe(version);
    expect(built.VERSION).not.toBe("0.0.0-dev");
    // A TypeScript consumer imports VERSION from the emitted declarations. The
    // build keeps tsup.config.ts's `dts` setting, so this fails if the release
    // build stops emitting typings.
    const consumer = join(out, "consumer.ts");
    writeFileSync(
      consumer,
      'import { VERSION } from "./index.js";\nexport const v: string = VERSION;\n',
    );
    const program = ts.createProgram([consumer], {
      strict: true,
      noEmit: true,
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.ESNext,
      moduleResolution: ts.ModuleResolutionKind.Bundler,
      skipLibCheck: true,
      types: [],
    });
    const errors = ts
      .getPreEmitDiagnostics(program)
      .map((d) => ts.flattenDiagnosticMessageText(d.messageText, "\n"));
    expect(errors).toEqual([]);
  }, 120_000);
});
