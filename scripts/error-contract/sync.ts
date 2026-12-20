/**
 * Builds the shared error-contract fixture from the backend's error catalog and
 * writes the same bytes to each SDK's test fixtures.
 *
 * The catalog (`error-catalog.json` here) is a vendored copy of
 * keenableai/keenable-backend-ts `docs/error-catalog.json`, written by its
 * `npm run errors:catalog`: one entry per error code with its type, status,
 * title, summary, fix, retryable and docs_url (Keenable error format v1).
 *
 *   node scripts/error-contract/sync.ts [path/to/error-catalog.json]
 *   node scripts/error-contract/sync.ts --check
 *
 * A path refreshes the vendored catalog first. `--check` writes nothing and
 * exits 1 when a fixture differs from what the catalog produces. Needs Node
 * 22.18+ (it runs this file as TypeScript); the TypeScript tests import it on
 * any supported Node.
 */
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

/** One catalog entry, as the backend writes it. */
export interface CatalogEntry {
  code: string;
  type: string;
  status: number;
  title: string;
  summary: string;
  fix: string;
  retryable: boolean;
  docs_anchor: string;
  docs_url: string;
  since: string;
}

export interface ContractCase {
  name: string;
  source: string;
  status: number;
  headers: Record<string, string>;
  body: Record<string, unknown>;
  expect: Record<string, unknown>;
}

const HERE = new URL("./", import.meta.url);
const ROOT = new URL("../../", HERE);

export const CATALOG_PATH = fileURLToPath(new URL("error-catalog.json", HERE));
export const BEFORE_V1_PATH = fileURLToPath(new URL("before-v1.json", HERE));

/** Each SDK's copy of the fixture. They are kept byte-identical. */
export const FIXTURE_PATHS = [
  "go/testdata/error_contract.json",
  "python/tests/fixtures/error_contract.json",
  "typescript/test/fixtures/error_contract.json",
  "rust/tests/fixtures/error_contract.json",
].map((path) => fileURLToPath(new URL(path, ROOT)));

// The fields every SDK parses, in the order the spec lists them. Anything else
// a "before v1" case of the same code carries (limit, billing_url, keyless,
// ...) is a domain extra and is copied onto the catalog case after these.
const CORE_FIELDS = new Set([
  "error",
  "type",
  "code",
  "message",
  "fix",
  "param",
  "docs_url",
  "request_id",
  "retryable",
  "retry_after_seconds",
]);

/**
 * Which SDK error class a response becomes. Classes stay status-based, so old
 * handlers keep catching what they caught; a 401/403 about the fetched page
 * (type target_error) is not an authentication failure.
 */
function kindFor(status: number, type: string): string {
  if ((status === 401 || status === 403) && type !== "target_error") return "auth";
  if (status === 429) return "rate_limit";
  if (status === 402) return "insufficient_credits";
  return "api";
}

/**
 * The type an SDK derives for a body without `type`, from the status and code,
 * as servers before error format v1 sent them.
 */
function derivedType(status: number, code: string): string {
  if (code.startsWith("target_") || code === "page_not_found" || code === "content_not_extracted") {
    return "target_error";
  }
  if (status === 401) return "authentication_error";
  if (status === 403) return "permission_error";
  if (status === 402 || status === 451) return "billing_error";
  if (status === 429) return "rate_limit_error";
  if (status >= 400 && status < 500) return "invalid_request_error";
  return "api_error";
}

/**
 * Codes added after error format v1 whose catalog type is not the one derived
 * from their status. Servers always send them with `type`, so a body without
 * it gets the derived type (`expect.derived_type`). Any other mismatch stops
 * the sync: either the derivation or this list needs a decision.
 */
const TYPED_ONLY_CODES = new Set([
  "device_code_denied",
  "dns_lookup_failed",
  "search_failed_upstream",
  "slow_down",
]);

function catalogCase(entry: CatalogEntry, sameCode: ContractCase | undefined): ContractCase {
  const requestId = `req-${entry.code}`;
  const extras = Object.fromEntries(
    Object.entries(sameCode?.body ?? {}).filter(([key]) => !CORE_FIELDS.has(key)),
  );
  const param = typeof sameCode?.body.param === "string" ? sameCode.body.param : null;
  const earlierWait = sameCode?.body.retry_after_seconds;
  const retryAfter = entry.retryable ? (typeof earlierWait === "number" ? earlierWait : 1) : null;

  const headers: Record<string, string> = { "X-Request-Id": requestId };
  if (retryAfter !== null) headers["Retry-After"] = String(retryAfter);

  const body: Record<string, unknown> = {
    error: entry.title,
    type: entry.type,
    code: entry.code,
    message: entry.summary,
    fix: entry.fix,
  };
  if (param !== null) body.param = param;
  body.docs_url = entry.docs_url;
  body.request_id = requestId;
  body.retryable = entry.retryable;
  if (retryAfter !== null) body.retry_after_seconds = retryAfter;
  Object.assign(body, extras);

  const want = sameCode?.expect ?? {};
  if (docsUrlFor(null, entry.code) !== entry.docs_url) {
    throw new Error(
      `${entry.code}: catalog docs_url ${entry.docs_url} is not the link the SDKs build from the code; change the SDKs' rule or the catalog`,
    );
  }
  const derived = derivedType(entry.status, entry.code);
  if (derived !== entry.type && !TYPED_ONLY_CODES.has(entry.code)) {
    throw new Error(
      `${entry.code}: catalog type ${entry.type}, derived ${derived}; add it to TYPED_ONLY_CODES or fix derivedType`,
    );
  }
  return withPublicExpect({
    name: entry.code,
    source: `keenable-backend-ts docs/error-catalog.json#${entry.code}`,
    status: entry.status,
    headers,
    body,
    expect: {
      kind: kindFor(entry.status, entry.type),
      code: entry.code,
      type: entry.type,
      derived_type: derived,
      retryable: entry.retryable,
      retry_after_seconds: retryAfter,
      request_id: requestId,
      param,
      fix: entry.fix,
      limit: want.limit ?? null,
      message_contains: entry.summary,
    },
  });
}

/**
 * Body fields the SDKs read but never expose: the billing, top-up and
 * pay-per-request (x402) pointers of a 402. Their values go in
 * `expect.absent`: each must appear in neither the error's message nor any of
 * its fields except `body` and `fix`, the API's own text, which may quote them.
 */
const UNEXPOSED_FIELDS = ["billing_url", "auto_top_up_url", "pay_per_request"];

const DOCS_URL = /^https:\/\/docs\.keenable\.ai\/errors#[a-z0-9-]+$/;
const CODE = /^[a-z0-9_]+$/;

/**
 * The docs link an SDK exposes (scripts/conformance/README.md): the body's
 * docs_url when it points into the error reference, else one built from the
 * code, else null.
 */
export function docsUrlFor(sent: unknown, code: unknown): string | null {
  if (typeof sent === "string" && DOCS_URL.test(sent)) return sent;
  if (typeof code === "string" && CODE.test(code)) {
    return `https://docs.keenable.ai/errors#${code.split("_").join("-")}`;
  }
  return null;
}

/**
 * The expectations an SDK is held to. A 402's message is the SDK's own
 * sentence rather than the API's text, which links to billing pages, so it is
 * only expected to name the status. A body's docs_url the SDK does not pass on
 * (an older page, not an error reference anchor) is in `absent` too.
 */
function withPublicExpect(item: ContractCase): ContractCase {
  const expect = Object.fromEntries(
    Object.entries(item.expect).filter(([key]) => !UNEXPOSED_FIELDS.includes(key)),
  );
  if (item.status === 402) expect.message_contains = "(402)";
  const docsUrl = docsUrlFor(item.body.docs_url, item.expect.code);
  expect.docs_url = docsUrl;
  const sentDocs = item.body.docs_url;
  expect.absent = [
    ...UNEXPOSED_FIELDS.map((key) => item.body[key]),
    // A rejected link that the replacement starts with is checked by docs_url alone.
    typeof sentDocs === "string" && !(docsUrl ?? "").startsWith(sentDocs) ? sentDocs : null,
  ].filter((value): value is string => typeof value === "string");
  return { ...item, expect };
}

/** The fixture's exact text for this catalog and these "before v1" cases. */
export function buildContract(catalog: CatalogEntry[], beforeV1: ContractCase[]): string {
  const byCode = (code: string) =>
    beforeV1.find((c) => c.name === `${code} (before v1)`) ??
    beforeV1.find((c) => c.body.code === code);
  const cases = [
    ...[...catalog]
      .sort((a, b) => a.code.localeCompare(b.code))
      .map((entry) => catalogCase(entry, byCode(entry.code))),
    ...beforeV1.map(withPublicExpect),
  ];
  const fixture = {
    _comment:
      "Generated by scripts/error-contract/sync.ts; do not edit. One case per code in keenable-backend-ts docs/error-catalog.json (error format v1: type, code, fix, docs_url and retryable from the catalog; error and message are its title and summary, which a route may word differently, and SDKs never parse them), with the domain extras of the \"before v1\" case of the same code. The \"(before v1)\" cases are bodies older servers send, without type; expect.type is what an SDK derives from the status and code, and so is a catalog case's expect.derived_type, the type its body gets without type. expect.docs_url is the docs link an SDK exposes: the body's docs_url when it is an https://docs.keenable.ai/errors# anchor, else one built from the code. The SDKs do not expose billing_url, auto_top_up_url, pay_per_request or an older docs_url: each value in expect.absent must appear in neither the error's message nor any of its fields except body and fix, and a 402's message is the SDK's own. Kept identical in go/testdata, python/tests/fixtures, typescript/test/fixtures and rust/tests/fixtures.",
    cases,
  };
  return `${JSON.stringify(fixture, null, 2)}\n`;
}

/** The fixture text for the vendored catalog and "before v1" cases on disk. */
export function contractFromDisk(): string {
  const catalog = JSON.parse(readFileSync(CATALOG_PATH, "utf8")) as CatalogEntry[];
  const beforeV1 = (JSON.parse(readFileSync(BEFORE_V1_PATH, "utf8")) as { cases: ContractCase[] })
    .cases;
  return buildContract(catalog, beforeV1);
}

function main(args: string[]): number {
  const check = args.includes("--check");
  const source = args.find((arg) => !arg.startsWith("--"));
  if (source && !check) writeFileSync(CATALOG_PATH, readFileSync(source));

  const want = contractFromDisk();
  const stale = FIXTURE_PATHS.filter((path) => {
    try {
      return readFileSync(path, "utf8") !== want;
    } catch {
      return true;
    }
  });
  if (check) {
    for (const path of stale) console.error(`out of date: ${path}`);
    if (stale.length) console.error("Run: node scripts/error-contract/sync.ts");
    return stale.length ? 1 : 0;
  }
  for (const path of FIXTURE_PATHS) writeFileSync(path, want);
  console.log(`Wrote ${FIXTURE_PATHS.length} fixtures (${stale.length} changed).`);
  return 0;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  process.exitCode = main(process.argv.slice(2));
}
