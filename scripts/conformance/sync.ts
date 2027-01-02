/**
 * Builds the shared conformance fixture from scripts/conformance/cases/*.json
 * and writes the same bytes to each SDK's test fixtures. Every SDK runs every
 * case, so a behaviour that differs between the SDKs fails a test.
 *
 *   node scripts/conformance/sync.ts
 *   node scripts/conformance/sync.ts --check
 *
 * The case files are written by hand for readability: `json` bodies, tuples
 * for URL and Retry-After lists, and error expectations that leave unchecked
 * fields out. This script turns them into one explicit form (every body a
 * string, every field present) so the SDK test runners stay simple.
 * `--check` writes nothing and exits 1 when a copy differs from what the cases
 * produce. Needs Node 22.18+ (it runs this file as TypeScript).
 */
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { docsUrlFor } from "../error-contract/sync.ts";

const HERE = new URL("./", import.meta.url);
const ROOT = new URL("../../", HERE);
const CASES = new URL("cases/", HERE);

/** Each SDK's copy of the fixture. They are kept byte-identical. */
export const FIXTURE_PATHS = [
  "go/testdata/conformance.json",
  "python/tests/fixtures/conformance.json",
  "typescript/test/fixtures/conformance.json",
  "rust/tests/fixtures/conformance.json",
].map((path) => fileURLToPath(new URL(path, ROOT)));

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type Obj = { [key: string]: Json };

function load(name: string): Obj {
  return JSON.parse(readFileSync(new URL(name, CASES), "utf8")) as Obj;
}

function fail(message: string): never {
  throw new Error(`scripts/conformance/cases: ${message}`);
}

/** A response's body as the text sent: `json` encoded, or `body` as is. */
function bodyText(item: Obj, where: string): string {
  const hasJson = "json" in item;
  const hasBody = "body" in item;
  if (hasJson === hasBody) fail(`${where}: give exactly one of "json" and "body"`);
  if (hasBody) {
    if (typeof item.body !== "string") fail(`${where}: "body" must be a string`);
    return item.body;
  }
  return JSON.stringify(item.json);
}

/** The response body as JSON: `json`, or a raw `body` that parses. */
function sentJson(item: Obj): Json | undefined {
  if ("json" in item) return item.json;
  try {
    return JSON.parse(item.body as string) as Json;
  } catch {
    return undefined;
  }
}

function headers(item: Obj): Record<string, string> {
  return (item.headers as Record<string, string> | undefined) ?? {};
}

function uniqueNames(section: string, cases: { name: string }[]): void {
  const seen = new Set<string>();
  for (const { name } of cases) {
    if (seen.has(name)) fail(`${section}: duplicate case name ${JSON.stringify(name)}`);
    seen.add(name);
  }
}

function fetchUrls(): Obj[] {
  const source = load("fetch-url.json");
  const pairs = (allowed: boolean) =>
    (source[allowed ? "allowed" : "refused"] as [string, string][]).map(([url, why]) => ({
      name: `${allowed ? "allowed" : "refused"}: ${why}: ${JSON.stringify(url)}`,
      url,
      allowed,
      param: allowed ? null : "url",
    }));
  return [...pairs(true), ...pairs(false)];
}

function fetchBatches(): Obj[] {
  const cases = load("fetch-batch.json").cases as Obj[];
  uniqueNames("fetch_batch", cases as { name: string }[]);
  return cases.map((item) => ({
    name: item.name as string,
    urls: item.urls as Json,
    key: (item.key as Json) ?? true,
    sent: (item.sent as Json) ?? null,
    reply_status: (item.reply_status as Json) ?? 200,
    server: (item.server as Json) ?? null,
    skip: (item.skip as Json) ?? {},
    expect: item.expect as Json,
  }));
}

function baseUrls(): Obj[] {
  const source = load("base-url.json");
  const pairs = (valid: boolean) =>
    (source[valid ? "valid" : "invalid"] as [string, string][]).map(([base_url, why]) => ({
      name: `${valid ? "valid" : "invalid"}: ${why}: ${JSON.stringify(base_url)}`,
      base_url,
      valid,
      param: valid ? null : "base_url",
    }));
  return [...pairs(true), ...pairs(false)];
}

function retryAfter(): Obj {
  const source = load("retry-after.json");
  return {
    now: source.now as string,
    cases: (source.cases as [string, number | null, string][]).map(([value, seconds, why]) => ({
      name: `${why}: ${JSON.stringify(value)}`,
      value,
      seconds,
    })),
  };
}

function retries(): Obj[] {
  return (load("retry.json").cases as Obj[]).map((item) => {
    const name = item.name as string;
    if (item.retried === false && typeof item.kind !== "string") fail(`retry ${name}: needs a kind`);
    if ("error_retryable" in item && (item.retried !== false || item.kind === "redirect")) {
      fail(`retry ${name}: error_retryable needs an API error that was not retried`);
    }
    const call = (item.call as string | undefined) ?? "search";
    if (call !== "search" && call !== "fetch") fail(`retry ${name}: call must be search or fetch`);
    return {
      name,
      call,
      keyless: item.keyless === true,
      status: item.status as number,
      headers: headers(item),
      body: bodyText(item, `retry ${name}`),
      max_retries: (item.max_retries as number | undefined) ?? 1,
      retried: item.retried as boolean,
      wait: (item.wait as Json) ?? null,
      kind: (item.kind as string | undefined) ?? null,
      error_retryable: (item.error_retryable as boolean | null | undefined) ?? null,
    };
  });
}

const ERROR_FIELDS = [
  "detail",
  "code",
  "type",
  "error",
  "fix",
  "retryable",
  "retry_after_seconds",
  "request_id",
  "param",
  "value",
  "reason",
  "limit",
  "renews_at",
  "spend_limit",
  "docs_url",
] as const;
const ERROR_LISTS = ["message_contains", "message_excludes", "absent"] as const;

/**
 * The error reference link an SDK exposes, for a case that does not state it:
 * the error contract's rule applied to the body's docs_url and the code.
 */
function docsUrl(json: Json | undefined, code: Json | undefined): Json {
  const body: Obj = json !== null && typeof json === "object" && !Array.isArray(json) ? json : {};
  return docsUrlFor(body.docs_url, code);
}

function errors(): Obj[] {
  return (load("errors.json").cases as Obj[]).map((item) => {
    const name = item.name as string;
    const given = item.expect as Obj;
    for (const key of Object.keys(given)) {
      if (key !== "kind" && !(ERROR_FIELDS as readonly string[]).includes(key) &&
          !(ERROR_LISTS as readonly string[]).includes(key)) {
        fail(`errors ${name}: unknown expect key ${key}`);
      }
    }
    if (typeof given.kind !== "string" || typeof given.type !== "string") {
      fail(`errors ${name}: expect needs kind and type`);
    }
    const expect: Obj = { kind: given.kind };
    for (const key of ERROR_FIELDS) expect[key] = given[key] ?? null;
    if (!("docs_url" in given)) expect.docs_url = docsUrl(sentJson(item), given.code);
    for (const key of ERROR_LISTS) expect[key] = (given[key] as Json[] | undefined) ?? [];
    return {
      name,
      status: item.status as number,
      headers: headers(item),
      body: bodyText(item, `errors ${name}`),
      expect,
    };
  });
}

function responses(): Obj[] {
  return (load("responses.json").cases as Obj[]).map((item) => {
    const name = item.name as string;
    if (item.endpoint !== "search") fail(`responses ${name}: endpoint must be search`);
    const given = item.expect as Obj;
    return {
      name,
      endpoint: item.endpoint,
      arg: item.arg as string,
      status: (item.status as number | undefined) ?? 200,
      headers: headers(item),
      body: bodyText(item, `responses ${name}`),
      expect:
        typeof given.error === "string"
          ? given
          : {
              error: null,
              id: null,
              warnings: [],
              usage: null,
              ...given,
              results: (given.results as Obj[]).map((result) => ({ id: null, ...result })),
            },
    };
  });
}

function fetchIds(): Obj[] {
  return (load("fetch-ids.json").cases as Obj[]).map((item) => {
    const name = item.name as string;
    const urls = item.urls as Json[];
    if (!Array.isArray(urls) || urls.some((u) => typeof u !== "string")) fail(`fetch_ids ${name}: urls must be a list of strings`);
    const given = item.expect as Obj;
    if (!Array.isArray(given.pages)) fail(`fetch_ids ${name}: expect needs pages`);
    return {
      name,
      urls,
      status: (item.status as number | undefined) ?? 200,
      headers: headers(item),
      body: bodyText(item, `fetch_ids ${name}`),
      expect: {
        id: (given.id as Json | undefined) ?? null,
        request_id: (given.request_id as Json | undefined) ?? null,
        pages: given.pages,
      },
    };
  });
}

function billing(): Obj[] {
  return (load("billing.json").cases as Obj[]).map((item) => {
    const name = item.name as string;
    if (typeof item.keyed !== "boolean") fail(`billing ${name}: keyed must be true or false`);
    const given = item.expect as Obj;
    if (typeof given.path !== "string") fail(`billing ${name}: expect needs a path`);
    if (("error" in given) === ("billing" in given)) fail(`billing ${name}: give exactly one of "error" and "billing"`);
    return {
      name,
      keyed: item.keyed,
      status: (item.status as number | undefined) ?? 200,
      headers: headers(item),
      body: bodyText(item, `billing ${name}`),
      expect: {
        path: given.path,
        error: (given.error as Json | undefined) ?? null,
        request_id: (given.request_id as Json | undefined) ?? null,
        billing: (given.billing as Json | undefined) ?? null,
      },
    };
  });
}

function identity(): Obj[] {
  return (load("identity.json").cases as Obj[]).map((item) => {
    const name = item.name as string;
    if (typeof item.keyed !== "boolean") fail(`identity ${name}: keyed must be true or false`);
    const given = item.expect as Obj;
    if (("error" in given) === ("identity" in given)) fail(`identity ${name}: give exactly one of "error" and "identity"`);
    if (item.keyed) {
      if (given.path !== "/v1/auth/user") fail(`identity ${name}: a keyed case sends GET /v1/auth/user`);
    } else {
      if (given.path !== null || given.error !== "auth") fail(`identity ${name}: a keyless case sends nothing (path null) and expects "auth"`);
      if ("json" in item || "body" in item || "status" in item || "headers" in item) fail(`identity ${name}: a keyless case has no reply`);
    }
    return {
      name,
      keyed: item.keyed,
      status: (item.status as number | undefined) ?? 200,
      headers: headers(item),
      body: item.keyed ? bodyText(item, `identity ${name}`) : null,
      expect: {
        path: given.path,
        error: (given.error as Json | undefined) ?? null,
        request_id: (given.request_id as Json | undefined) ?? null,
        identity: (given.identity as Json | undefined) ?? null,
      },
    };
  });
}

/** Catalog cases of the error-contract fixture, by code. */
function contractReplies(): Map<string, Obj> {
  const path = fileURLToPath(new URL("go/testdata/error_contract.json", ROOT));
  const cases = (JSON.parse(readFileSync(path, "utf8")) as { cases: Obj[] }).cases;
  return new Map(cases.filter((c) => c.name === (c.body as Obj).code).map((c) => [c.name as string, c]));
}

function feedback(): Obj[] {
  const contract = contractReplies();
  const cases = (load("feedback.json").cases as Obj[]).map((item) => {
    if ("catalog" in item) {
      const code = item.catalog as string;
      const reply = contract.get(code);
      if (!reply) fail(`feedback ${item.name}: ${code} is not in the error catalog`);
      if ("json" in item || "body" in item || "status" in item || "headers" in item) fail(`feedback ${item.name}: a catalog case takes its reply from the catalog`);
      const kind = (reply.expect as Obj).kind;
      if ((item.expect as Obj).error !== kind) fail(`feedback ${item.name}: the catalog maps ${code} to ${kind}`);
      const { status, headers, body } = reply;
      if (status === undefined || headers === undefined || body === undefined) fail(`feedback ${item.name}: ${code} has no reply`);
      const rest: Obj = { ...item, status, headers, json: body };
      delete rest.catalog;
      return rest;
    }
    return item;
  });
  for (const code of contract.keys()) {
    if (code.startsWith("feedback_") && !cases.some((c) => (c.json as Obj | undefined)?.code === code)) {
      fail(`feedback: no case for catalog code ${code}`);
    }
  }
  return cases.map((item) => {
    const name = item.name as string;
    if (typeof item.keyed !== "boolean") fail(`feedback ${name}: keyed must be true or false`);
    const args = item.args as Obj;
    if (!args || !("target" in args) || !("rating" in args)) fail(`feedback ${name}: args need a target and a rating`);
    for (const key of Object.keys(args)) {
      if (!["target", "rating", "results", "comment"].includes(key)) fail(`feedback ${name}: unknown arg ${key}`);
    }
    const given = item.expect as Obj;
    const invalid = given.invalid === true;
    if (invalid) {
      if ("json" in item || "body" in item || "status" in item || "headers" in item) fail(`feedback ${name}: a refused case has no reply`);
      if (Object.keys(given).length !== 1) fail(`feedback ${name}: a refused case expects only invalid`);
    } else {
      if (given.path !== "/v1/feedback") fail(`feedback ${name}: a sent case posts to /v1/feedback`);
      if (typeof given.sent !== "object" || given.sent === null) fail(`feedback ${name}: expect needs the body sent`);
      if (("error" in given) === ("id" in given)) fail(`feedback ${name}: give exactly one of "error" and "id"`);
    }
    return {
      name,
      keyed: item.keyed,
      args: {
        target: args.target as Json,
        rating: args.rating as Json,
        results: (args.results as Json | undefined) ?? null,
        comment: (args.comment as Json | undefined) ?? null,
      },
      status: invalid ? null : ((item.status as number | undefined) ?? 200),
      headers: headers(item),
      body: invalid ? null : bodyText(item, `feedback ${name}`),
      expect: {
        invalid,
        path: (given.path as Json | undefined) ?? null,
        sent: (given.sent as Json | undefined) ?? null,
        id: (given.id as Json | undefined) ?? null,
        error: (given.error as Json | undefined) ?? null,
      },
      skip: (item.skip as Obj | undefined) ?? {},
    };
  });
}

const OPTIONS = new Set(["max_retries", "timeout", "headers", "query", "url", "disable_cards"]);

function options(): Obj[] {
  return (load("options.json").cases as Obj[]).map((item) => {
    const name = item.name as string;
    if (!OPTIONS.has(item.option as string)) fail(`options ${name}: unknown option`);
    if (item.scope !== "client" && item.scope !== "call") fail(`options ${name}: unknown scope`);
    return {
      name,
      option: item.option as string,
      scope: item.scope,
      value: item.value ?? null,
      valid: item.valid as boolean,
      // An invalid value is reported against the option's name.
      param: item.valid === true ? null : (item.option as string),
      skip: (item.skip as Obj | undefined) ?? {},
    };
  });
}

function searchBodies(): Obj[] {
  return (load("search-body.json").cases as Obj[]).map((item) => ({
    name: item.name as string,
    query: (item.query as string | undefined) ?? "q",
    options: item.options as Obj,
    sent: item.sent as Obj,
    skip: (item.skip as Obj | undefined) ?? {},
  }));
}

function fetchBodies(): Obj[] {
  return (load("fetch-body.json").cases as Obj[]).map((item) => ({
    name: item.name as string,
    options: item.options as Obj,
    sent: item.sent as Obj,
    skip: (item.skip as Obj | undefined) ?? {},
  }));
}

function headerOptions(file: string, section: string): Obj[] {
  return (load(file).cases as Obj[]).map((item) => {
    const name = item.name as string;
    if (item.endpoint !== "search" && item.endpoint !== "fetch") fail(`${section} ${name}: endpoint must be search or fetch`);
    if (typeof item.keyed !== "boolean") fail(`${section} ${name}: keyed must be true or false`);
    const invalid = item.invalid === true;
    if (invalid === ("header" in item)) fail(`${section} ${name}: give exactly one of "header" and "invalid"`);
    if (invalid === ("path" in item)) fail(`${section} ${name}: a valid case names its path, an invalid one none`);
    if (("session_id" in item) !== ("session_header" in item)) fail(`${section} ${name}: give both or neither of "session_id" and "session_header"`);
    return {
      name,
      endpoint: item.endpoint as string,
      keyed: item.keyed,
      value: (item.value as Json | undefined) ?? null,
      headers: headers(item),
      default_headers: (item.default_headers as Record<string, string> | undefined) ?? {},
      invalid,
      header: (item.header as Json | undefined) ?? null,
      path: (item.path as Json | undefined) ?? null,
      session_id: (item.session_id as Json | undefined) ?? null,
      session_header: (item.session_header as Json | undefined) ?? null,
      sent_headers: (item.sent_headers as Obj | undefined) ?? {},
      skip: (item.skip as Obj | undefined) ?? {},
    };
  });
}

function toolCalls(): Obj[] {
  return (load("tool-call.json").cases as Obj[]).map((item) => {
    const name = item.name as string;
    if (("args" in item) === ("text" in item)) fail(`tool_call ${name}: give exactly one of "args" and "text"`);
    if (("sent" in item) === (item.invalid === true)) fail(`tool_call ${name}: give exactly one of "sent" and "invalid"`);
    return {
      name,
      arguments: "text" in item ? (item.text as string) : JSON.stringify(item.args),
      sent: (item.sent as Json | undefined) ?? null,
      invalid: item.invalid === true,
    };
  });
}

/** Tool results: a fetch call's failed blocks, and the tool error result. */
function toolResults(): {
  tool_fetch: Obj[];
  tool_error: Obj[];
  tool_search: Obj[];
  search_reply: string;
} {
  const source = load("tool-result.json");
  const page = source.page as Obj;
  const tool_fetch = (source.tool_fetch as Obj[]).map((item) => {
    const name = item.name as string;
    const invalid = item.invalid === true;
    if (invalid === ("blocks" in item)) fail(`tool_fetch ${name}: give exactly one of "blocks" and "invalid"`);
    if (invalid === ("sent" in item)) fail(`tool_fetch ${name}: "sent" goes with "blocks"`);
    return {
      name,
      urls: item.urls as string[],
      refuse: (item.refuse as string[] | undefined) ?? [],
      results: ((item.results as Json[] | undefined) ?? []).map((r) => (r === "page" ? page : r)),
      sent: (item.sent as string[] | undefined) ?? null,
      blocks: (item.blocks as string[] | undefined) ?? [],
      invalid,
    };
  });
  const tool_error = (source.tool_error as Obj[]).map((item) => {
    const name = item.name as string;
    const api = "status" in item;
    if (!api && !("tool" in item)) fail(`tool_error ${name}: give "status", "tool" or both`);
    return {
      name,
      status: api ? (item.status as number) : null,
      headers: (item.headers as Obj | undefined) ?? {},
      json: api ? JSON.stringify(item.json) : null,
      tool: (item.tool as string | undefined) ?? "keenable_search",
      arguments: JSON.stringify(item.args ?? { query: "q" }),
      expect: item.expect as Obj,
    };
  });
  const tool_search = (source.tool_search as Obj[]).map((item) => {
    const name = item.name as string;
    const invalid = item.invalid === true;
    const refuse = (item.refuse as string[] | undefined) ?? [];
    const asked = item.asked as string[];
    if (!Array.isArray(asked)) fail(`tool_search ${name}: "asked" is required`);
    const refused = refuse.some((url) => asked.includes(url));
    if (refused && !invalid) fail(`tool_search ${name}: a refused URL makes the call "invalid"`);
    if (invalid && asked.length > 0 && !refused) fail(`tool_search ${name}: "invalid" with "asked" needs a refused URL`);
    return {
      name,
      arguments: JSON.stringify(item.args),
      query: (item.args as Obj).query as string,
      policy: item.policy !== false,
      refuse,
      asked,
      invalid,
    };
  });
  return { tool_fetch, tool_error, tool_search, search_reply: JSON.stringify(source.search_reply) };
}

const DEADLINE_PHASES = new Set(["headers", "body", "terminator", "none"]);

function deadline(): Obj {
  const source = load("deadline.json");
  if (typeof source.slack !== "number") fail("deadline: needs a numeric slack");
  return {
    slack: source.slack,
    cases: (source.cases as Obj[]).map((item) => {
      const name = item.name as string;
      if (!DEADLINE_PHASES.has(item.phase as string)) fail(`deadline ${name}: unknown phase`);
      if (item.outcome !== "timeout" && item.outcome !== "success") fail(`deadline ${name}: unknown outcome`);
      for (const key of ["timeout", "interval", "pieces"]) {
        if (typeof item[key] !== "number") fail(`deadline ${name}: "${key}" must be a number`);
      }
      return {
        name,
        phase: item.phase as string,
        timeout: item.timeout as number,
        interval: item.interval as number,
        pieces: item.pieces as number,
        outcome: item.outcome as string,
        skip: (item.skip as Obj | undefined) ?? {},
      };
    }),
  };
}

const WEBHOOK_HEADERS = ["webhook-id", "webhook-timestamp", "webhook-signature"];
const WEBHOOK_MONITOR_KEYS: Record<string, string[]> = {
  v1: ["version", "id", "status", "type", "schedule"],
  v2: ["version", "id", "status", "schedule", "max_results", "min_importance", "snippet_max_length", "deleted_at", "restorable_until"],
};

function webhooks(): Obj[] {
  const source = load("webhook.json");
  return (source.cases as Obj[]).map((item) => {
    const name = item.name as string;
    const given = (item.headers as Record<string, string | null> | undefined) ?? {};
    for (const key of Object.keys(given)) {
      if (!WEBHOOK_HEADERS.includes(key)) fail(`webhook ${name}: unknown header ${key}`);
    }
    const values: Record<string, string | null> = {
      "webhook-id": source.id as string,
      "webhook-timestamp": source.timestamp as string,
      "webhook-signature": ((item.signature ?? source.signature) as string),
      ...given,
    };
    const upper = item.header_case === "upper";
    const sent: Record<string, string> = {};
    for (const [key, value] of Object.entries(values)) {
      if (value !== null) sent[upper ? key.toUpperCase() : key] = value;
    }
    if (item.valid === true && typeof item.type !== "string") fail(`webhook ${name}: a valid case names its type`);
    const monitor = (item.monitor as Obj | undefined) ?? null;
    if (monitor !== null) {
      if (item.valid !== true) fail(`webhook ${name}: only a valid case expects a monitor`);
      const keys = WEBHOOK_MONITOR_KEYS[monitor.version as string];
      if (!keys) fail(`webhook ${name}: monitor.version is v1 or v2`);
      const given = Object.keys(monitor).sort().join(",");
      if (given !== [...keys].sort().join(",")) fail(`webhook ${name}: a ${monitor.version} monitor names ${keys.join(", ")}`);
    }
    return {
      name,
      secret: (item.secret ?? source.secret) as string,
      headers: sent,
      body: (item.body ?? source.body) as string,
      now: (item.now ?? source.now) as number,
      tolerance: (item.tolerance as number | undefined) ?? 300,
      valid: item.valid as boolean,
      type: (item.type as string | undefined) ?? null,
      monitor,
    };
  });
}

/** The fixture's exact text for the case files on disk. */
export function buildConformance(): string {
  const fixture = {
    _comment:
      "Generated by scripts/conformance/sync.ts from scripts/conformance/cases/*.json; do not edit. Every SDK runs every case: see scripts/conformance/README.md for what each section means. Kept identical in go/testdata, python/tests/fixtures and typescript/test/fixtures.",
    fetch_url: fetchUrls(),
    fetch_batch: fetchBatches(),
    base_url: baseUrls(),
    retry_after: retryAfter(),
    retry: retries(),
    errors: errors(),
    responses: responses(),
    fetch_ids: fetchIds(),
    billing: billing(),
    identity: identity(),
    feedback: feedback(),
    options: options(),
    search_body: searchBodies(),
    fetch_body: fetchBodies(),
    session_id: headerOptions("session-id.json", "session_id"),
    client_model: headerOptions("client-model.json", "client_model"),
    tool_call: toolCalls(),
    ...toolResults(),
    deadline: deadline(),
    webhook: webhooks(),
  };
  for (const [section, cases] of Object.entries(fixture)) {
    if (Array.isArray(cases)) uniqueNames(section, cases as { name: string }[]);
  }
  uniqueNames("retry_after", fixture.retry_after.cases as { name: string }[]);
  uniqueNames("deadline", fixture.deadline.cases as { name: string }[]);
  return `${JSON.stringify(fixture, null, 2)}\n`;
}

function main(args: string[]): number {
  const check = args.includes("--check");
  const want = buildConformance();
  const stale = FIXTURE_PATHS.filter((path) => {
    try {
      return readFileSync(path, "utf8") !== want;
    } catch {
      return true;
    }
  });
  if (check) {
    for (const path of stale) console.error(`out of date: ${path}`);
    if (stale.length) console.error("Run: node scripts/conformance/sync.ts");
    return stale.length ? 1 : 0;
  }
  for (const path of FIXTURE_PATHS) writeFileSync(path, want);
  console.log(`Wrote ${FIXTURE_PATHS.length} fixtures (${stale.length} changed).`);
  return 0;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  process.exitCode = main(process.argv.slice(2));
}
