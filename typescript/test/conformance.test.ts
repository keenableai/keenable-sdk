/**
 * The shared conformance cases (scripts/conformance), which the Python and Go
 * SDKs run too. Every case goes through the public client with a scripted
 * `fetch`, so a behaviour that differs between the SDKs fails here.
 */
import { readFileSync } from "node:fs";
import { createServer, type AddressInfo, type Server, type Socket } from "node:net";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  Keenable,
  KeenableAPIError,
  KeenableAuthError,
  KeenableConnectionError,
  KeenableInsufficientCreditsError,
  KeenableInvalidRequestError,
  KeenableRateLimitError,
  KeenableTimeoutError,
  runToolCall,
  toolErrorResult,
  verifyWebhook,
  WebhookVerificationError,
} from "../src/index.js";
import type {
  Billing,
  FeedbackResultLabel,
  FeedbackTarget,
  Identity,
  KeenableOptions,
  FetchError,
  FetchResponse,
  Money,
  FetchOptions,
  SearchOptions,
  SearchResponse,
} from "../src/index.js";
import { backoffMs, retryAfterHeader } from "../src/client.js";
import { SEARCH_FILTERS } from "../src/filters.js";
import type { LiveMonitor } from "../src/live-monitors.js";
import type { Monitor } from "../src/monitors.js";

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

interface Reply {
  status: number;
  headers: Record<string, string>;
  body: string;
}

interface HeaderOptionCase {
  name: string;
  endpoint: "search" | "fetch";
  keyed: boolean;
  value: Json;
  headers: Record<string, string>;
  default_headers: Record<string, string>;
  invalid: boolean;
  header: string | null;
  path: string | null;
  session_id: string | null;
  session_header: string | null;
  sent_headers: Record<string, string>;
  skip: Record<string, string>;
}

interface Fixture {
  fetch_url: { name: string; url: string; allowed: boolean; param: string | null }[];
  fetch_batch: {
    name: string;
    urls: Json[];
    key: boolean;
    sent: string[] | null;
    reply_status: number;
    server: Json;
    skip?: Record<string, string>;
    expect: {
      error: string | null;
      param?: string;
      status: string | null;
      results:
        | {
            url: string;
            status: string | null;
            id: string | null;
            error: Record<string, Json> | null;
          }[]
        | null;
    };
  }[];
  base_url: { name: string; base_url: string; valid: boolean; param: string | null }[];
  retry_after: { now: string; cases: { name: string; value: string; seconds: number | null }[] };
  retry: (Reply & {
    name: string;
    call: "search" | "fetch";
    keyless: boolean;
    max_retries: number;
    retried: boolean;
    wait: number | "backoff" | null;
    kind: string | null;
    error_retryable: boolean | null;
  })[];
  errors: (Reply & { name: string; expect: Record<string, Json> })[];
  responses: (Reply & {
    name: string;
    endpoint: "search";
    arg: string;
    expect: Record<string, Json>;
  })[];
  fetch_ids: (Reply & {
    name: string;
    urls: string[];
    expect: { id: string | null; request_id: string | null; pages: (string | null)[] };
  })[];
  billing: (Reply & {
    name: string;
    keyed: boolean;
    expect: { path: string; error: string | null; request_id: string | null; billing: Json };
  })[];
  identity: (Omit<Reply, "body"> & {
    body: string | null;
    name: string;
    keyed: boolean;
    expect: { path: string | null; error: string | null; request_id: string | null; identity: Json };
  })[];
  feedback: {
    name: string;
    keyed: boolean;
    args: { target: Json; rating: Json; results: Json; comment: Json };
    status: number | null;
    headers: Record<string, string>;
    body: string | null;
    expect: { invalid: boolean; path: string | null; sent: Json; id: string | null; error: string | null };
    skip: Record<string, string>;
  }[];
  options: {
    name: string;
    option: "max_retries" | "timeout" | "headers" | "query" | "url" | "disable_cards";
    scope: "client" | "call";
    value: Json;
    valid: boolean;
    param: string | null;
    skip: Record<string, string>;
  }[];
  search_body: {
    name: string;
    query: string;
    options: Record<string, Json>;
    sent: Json;
    skip: Record<string, string>;
  }[];
  fetch_body: {
    name: string;
    options: Record<string, Json>;
    sent: Json;
    skip: Record<string, string>;
  }[];
  session_id: HeaderOptionCase[];
  client_model: HeaderOptionCase[];
  tool_call: { name: string; arguments: string; sent: Json; invalid: boolean }[];
  tool_fetch: {
    name: string;
    urls: string[];
    refuse: string[];
    results: Json[];
    sent: string[] | null;
    blocks: string[];
    invalid: boolean;
  }[];
  tool_error: {
    name: string;
    status: number | null;
    headers: Record<string, string>;
    json: string | null;
    tool: string;
    arguments: string;
    expect: Record<string, Json>;
  }[];
  tool_search: {
    name: string;
    arguments: string;
    query: string;
    policy: boolean;
    refuse: string[];
    asked: string[];
    invalid: boolean;
  }[];
  search_reply: string;
  deadline: {
    slack: number;
    cases: {
      name: string;
      phase: "headers" | "body" | "terminator" | "none";
      timeout: number;
      interval: number;
      pieces: number;
      outcome: "timeout" | "success";
      skip: Record<string, string>;
    }[];
  };
  webhook: {
    name: string;
    secret: string;
    headers: Record<string, string>;
    body: string;
    now: number;
    tolerance: number;
    valid: boolean;
    type: string | null;
    monitor: Record<string, unknown> | null;
  }[];
}

const FIXTURE: Fixture = JSON.parse(
  readFileSync(new URL("./fixtures/conformance.json", import.meta.url), "utf8"),
);

const KINDS: Record<string, abstract new (...args: never[]) => Error> = {
  api: KeenableAPIError,
  auth: KeenableAuthError,
  rate_limit: KeenableRateLimitError,
  insufficient_credits: KeenableInsufficientCreditsError,
  redirect: KeenableConnectionError,
};
const SEARCH_OK: Reply = {
  status: 200,
  headers: {},
  body: JSON.stringify({ query: "q", results: [] }),
};
const FETCH_OK: Reply = {
  status: 200,
  headers: {},
  body: JSON.stringify({ results: [{ url: "https://example.com", content: "c" }] }),
};
const PAGE_OK: Reply = { status: 200, headers: {}, body: JSON.stringify({ results: [] }) };
/** Fields the SDK reads from an error body but never exposes. */
const UNEXPOSED = ["billingUrl", "autoTopUpUrl", "payPerRequest", "raw"];

/** A Response for a scripted reply; statuses that carry no body get none. */
function response(reply: Reply): Response {
  const empty = [101, 103, 204, 205, 304].includes(reply.status);
  return new Response(empty ? null : reply.body, {
    status: reply.status,
    headers: reply.headers,
  });
}

interface Outcome {
  result?: unknown;
  error?: unknown;
  requests: { url: string; init: RequestInit }[];
}

/** Call search or fetch on a client whose fetch answers with `replies` in turn. */
async function call(
  replies: Reply[],
  options: KeenableOptions,
  invoke: (client: Keenable) => Promise<unknown>,
): Promise<Outcome> {
  const outcome: Outcome = { requests: [] };
  try {
    const client = new Keenable({
      apiKey: "k",
      ...options,
      fetch: (async (input: RequestInfo | URL, init: RequestInit = {}) => {
        outcome.requests.push({ url: String(input), init });
        const next = replies[Math.min(outcome.requests.length, replies.length) - 1];
        if (!next) throw new Error("no reply scripted");
        return response(next);
      }) as unknown as typeof globalThis.fetch,
    });
    outcome.result = await invoke(client);
  } catch (error) {
    outcome.error = error;
  }
  return outcome;
}

/** A fixture value as JavaScript: {"$float": "NaN"} is NaN, null is unset. */
function value(v: Json): unknown {
  if (v === null) return undefined;
  if (typeof v === "object" && !Array.isArray(v) && typeof v.$float === "string") {
    return Number(v.$float);
  }
  return v;
}

/** An error's own fields, in the fixture's names, with undefined as null. */
function errorFields(error: KeenableAPIError): Record<string, Json> {
  const limit = error.limit
    ? {
        scope: error.limit.scope ?? null,
        window: error.limit.window ?? null,
        max: error.limit.max ?? null,
        resets_at: error.limit.resetsAt ?? null,
      }
    : null;
  const spendLimit = error.spendLimit
    ? {
        amount_usd: error.spendLimit.amountUsd ?? null,
        period: error.spendLimit.period ?? null,
        resets_at: error.spendLimit.resetsAt ?? null,
      }
    : null;
  return {
    detail: error.body ?? null,
    code: error.code ?? null,
    type: error.type ?? null,
    error: error.error ?? null,
    fix: error.fix ?? null,
    retryable: error.retryable ?? null,
    retry_after_seconds: error.retryAfterSeconds ?? null,
    request_id: error.requestId ?? null,
    param: error.param ?? null,
    value: error.value ?? null,
    reason: error.reason ?? null,
    limit,
    renews_at: error.renewsAt ?? null,
    spend_limit: spendLimit,
    docs_url: error.docsUrl ?? null,
  };
}

describe("fetch targets", () => {
  it.each(FIXTURE.fetch_url.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const outcome = await call([PAGE_OK], {}, (client) => client.fetch(c.url));
    if (c.allowed) {
      expect(outcome.error).toBeUndefined();
      expect(outcome.requests).toHaveLength(1);
    } else {
      expectInvalid(outcome.error, c.param);
      expect(outcome.requests).toHaveLength(0);
    }
  });
});

/** The invalid-request error, with its code and the argument at fault. */
function expectInvalid(error: unknown, param: string | null): void {
  expect(error).toBeInstanceOf(KeenableInvalidRequestError);
  expect((error as KeenableInvalidRequestError).code).toBe("invalid_request");
  expect((error as KeenableInvalidRequestError).param ?? null).toBe(param);
}

describe("fetch batches", () => {
  const ERROR_KEYS: Record<string, keyof FetchError> = {
    status: "status",
    code: "code",
    type: "type",
    retryable: "retryable",
  };
  const cases = FIXTURE.fetch_batch.filter((c) => !("typescript" in (c.skip ?? {})));
  it.each(cases.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const reply: Reply = { status: c.reply_status, headers: {}, body: JSON.stringify(c.server) };
    const outcome = await call([reply], { maxRetries: 0, ...(c.key ? {} : { apiKey: "" }) }, (client) =>
      client.fetch(c.urls as unknown as string[]),
    );
    if (c.sent === null) {
      expect(outcome.requests).toHaveLength(0);
    } else {
      expect(outcome.requests).toHaveLength(1);
      const sent = outcome.requests[0]!;
      expect(sent.url.endsWith(c.key ? "/v1/fetch" : "/v1/fetch/public")).toBe(true);
      expect(JSON.parse(String(sent.init.body)).urls).toEqual(c.sent);
    }
    if (c.expect.error !== null) {
      const kind = c.expect.error === "invalid_request" ? KeenableInvalidRequestError : KINDS[c.expect.error]!;
      expect(outcome.error).toBeInstanceOf(kind);
      if (c.expect.param) expect((outcome.error as KeenableInvalidRequestError).param).toBe(c.expect.param);
      return;
    }
    expect(outcome.error).toBeUndefined();
    const r = outcome.result as FetchResponse;
    expect(r.status).toBe(c.expect.status);
    expect(r.results).toHaveLength(c.expect.results!.length);
    c.expect.results!.forEach((want, i) => {
      const page = r.results[i]!;
      expect(page.url).toBe(want.url);
      expect(page.status ?? null).toBe(want.status);
      expect(page.id ?? null).toBe(want.id);
      if (want.error === null) {
        expect(page.error).toBeUndefined();
        return;
      }
      expect(page.error).toBeDefined();
      for (const [key, value] of Object.entries(want.error)) {
        expect(page.error![ERROR_KEYS[key]!] ?? null).toEqual(value);
      }
    });
  });
});

describe("base URLs", () => {
  it.each(FIXTURE.base_url.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const build = () => new Keenable({ baseUrl: c.base_url, fetch: globalThis.fetch });
    if (c.valid) {
      expect(build).not.toThrow();
      return;
    }
    let error: unknown;
    try {
      build();
    } catch (caught) {
      error = caught;
    }
    expectInvalid(error, c.param);
  });
});

describe("Retry-After", () => {
  const now = Date.parse(FIXTURE.retry_after.now);
  it.each(FIXTURE.retry_after.cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    expect(retryAfterHeader(c.value, now) ?? null).toBe(c.seconds);
  });
});

describe("the retry decision", () => {
  /** The client's per-attempt deadline here; any other timer is a retry wait. */
  const DEADLINE_MS = 123_456;
  let waits: number[] = [];

  beforeEach(() => {
    waits = [];
    const real = globalThis.setTimeout;
    vi.spyOn(globalThis, "setTimeout").mockImplementation(((fn: () => void, ms?: number) => {
      if (ms === DEADLINE_MS) return real(fn, ms);
      waits.push(ms ?? 0);
      return real(fn, 0);
    }) as typeof setTimeout);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it.each(FIXTURE.retry.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const outcome = await call(
      [c, c.call === "fetch" ? FETCH_OK : SEARCH_OK],
      { apiKey: c.keyless ? "" : "k", maxRetries: c.max_retries, timeoutMs: DEADLINE_MS },
      (client) =>
        c.call === "fetch" ? client.fetch(["https://example.com"]) : client.search("q"),
    );
    if (c.retried) {
      expect(outcome.error).toBeUndefined();
      expect(outcome.requests).toHaveLength(2);
      expect(waits).toHaveLength(1);
      if (c.wait === "backoff") {
        const base = backoffMs(0, 0);
        expect(waits[0]).toBeGreaterThanOrEqual(base * 0.75);
        expect(waits[0]).toBeLessThanOrEqual(base);
      } else {
        expect(waits[0]).toBe((c.wait ?? 0) * 1000);
      }
    } else {
      const kind = KINDS[c.kind ?? ""];
      if (!kind) throw new Error(`unknown kind ${c.kind}`);
      expect(outcome.error).toBeInstanceOf(kind);
      if (c.kind === "redirect") {
        expect(outcome.error).not.toBeInstanceOf(KeenableAPIError);
        expect((outcome.error as Error).message).toContain("redirect");
      } else {
        expect((outcome.error as Error).constructor).toBe(kind);
        expect((outcome.error as KeenableAPIError).retryable).toBe(c.error_retryable ?? undefined);
      }
      expect(outcome.requests).toHaveLength(1);
      expect(waits).toEqual([]);
    }
  });
});

describe("errors", () => {
  it.each(FIXTURE.errors.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const outcome = await call([c], { maxRetries: 0 }, (client) => client.search("q"));
    const kind = KINDS[c.expect.kind as string];
    if (!kind) throw new Error(`unknown kind ${String(c.expect.kind)}`);
    expect(outcome.error).toBeInstanceOf(kind);
    expect((outcome.error as Error).constructor).toBe(kind);
    const error = outcome.error as KeenableAPIError;
    expect(error.statusCode).toBe(c.status);

    const fields = errorFields(error);
    const { kind: _kind, message_contains, message_excludes, absent, ...want } = c.expect;
    expect(fields).toEqual(want);
    for (const text of message_contains as string[]) expect(error.message).toContain(text);
    for (const text of message_excludes as string[]) expect(error.message).not.toContain(text);

    for (const name of UNEXPOSED) expect(name in error).toBe(false);
    const exposed = Object.entries(error)
      .filter(([key]) => key !== "body" && key !== "fix")
      .map(([, v]) => JSON.stringify(v) ?? "");
    for (const text of absent as string[]) {
      expect(error.message).not.toContain(text);
      expect(String(error)).not.toContain(text);
      for (const field of exposed) expect(field).not.toContain(text);
    }
  });
});

/** A Money spelled the way the cases do. */
const money = (m: Money) => ({
  amount: m.amount,
  amount_decimal: m.amountDecimal,
  currency: m.currency,
});

describe("fetch ids", () => {
  it.each(FIXTURE.fetch_ids.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const outcome = await call([c], { maxRetries: 0 }, (client) => client.fetch(c.urls));
    expect(outcome.error).toBeUndefined();
    expect(outcome.requests).toHaveLength(1);
    const r = outcome.result as FetchResponse;
    expect({
      id: r.id ?? null,
      request_id: r.requestId ?? null,
      pages: r.results.map((page) => page.id ?? null),
    }).toEqual(c.expect);
  });
});

describe("success bodies", () => {
  it.each(FIXTURE.responses.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const outcome = await call([c, c], { maxRetries: 0 }, (client) =>
      client.search(c.arg),
    );
    expect(outcome.requests).toHaveLength(1);
    if (c.expect.error !== null) {
      const kind = KINDS[c.expect.error as string];
      if (!kind) throw new Error(`unknown kind ${String(c.expect.error)}`);
      expect(outcome.error).toBeInstanceOf(kind);
      return;
    }
    expect(outcome.error).toBeUndefined();
    const { error: _error, ...want } = c.expect;
    const r = outcome.result as SearchResponse;
    expect({
      query: r.query,
      mode: r.mode ?? null,
      request_id: r.requestId ?? null,
      id: r.id ?? null,
      results: r.results.map((x, i) => ({
        title: x.title,
        url: x.url,
        snippet: x.snippet,
        published_at: x.publishedAt ?? null,
        acquired_at: x.acquiredAt ?? null,
        id: x.id ?? null,
        ...("images" in ((c.expect.results as Record<string, Json>[])[i] ?? {}) && { images: x.images ?? null }),
      })),
      warnings: r.warnings.map((w) => ({ code: w.code, path: w.path, message: w.message })),
      usage: r.usage
        ? {
            sku: r.usage.sku,
            amount: r.usage.amount,
            credits: r.usage.credits,
            paid: r.usage.paid,
            credits_remaining: r.usage.credits_remaining ?? null,
            cost: r.usage.cost ? money(r.usage.cost) : null,
            balance: r.usage.balance ? money(r.usage.balance) : null,
          }
        : null,
    }).toEqual(want);
  });
});

describe("billing", () => {
  it.each(FIXTURE.billing.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const outcome = await call([c], { apiKey: c.keyed ? "k" : "", maxRetries: 0 }, (client) =>
      client.billing(),
    );
    expect(outcome.requests).toHaveLength(1);
    const { url, init } = outcome.requests[0]!;
    const sent = new URL(url);
    expect(init.method).toBe("GET");
    expect(init.body).toBeUndefined();
    expect(sent.pathname).toBe(c.expect.path);
    expect(sent.search).toBe("");
    expect(new Headers(init.headers).get("X-API-Key")).toBe(c.keyed ? "k" : null);
    if (c.expect.error !== null) {
      const kind = KINDS[c.expect.error];
      if (!kind) throw new Error(`unknown kind ${c.expect.error}`);
      expect(outcome.error).toBeInstanceOf(kind);
      return;
    }
    expect(outcome.error).toBeUndefined();
    const b = outcome.result as Billing;
    expect(b.requestId ?? null).toBe(c.expect.request_id);
    expect({
      prices: b.prices.map((p) => ({
        sku: p.sku,
        unit: p.unit,
        unit_price: money(p.unitPrice),
        list_unit_price: p.listUnitPrice ? money(p.listUnitPrice) : null,
        source: p.source ?? null,
        ...(p.variants.length > 0 && {
          variants: p.variants.map((v) => ({
            snippets: v.snippets,
            data_policy: v.dataPolicy,
            unit_price: money(v.unitPrice),
            source: v.source,
          })),
        }),
      })),
      account: b.account && {
        balance: {
          available: money(b.account.balance.available),
        },
        billing_url: b.account.billingUrl,
        as_of: b.account.asOf,
      },
    }).toEqual(c.expect.billing);
  });
});

describe("feedback", () => {
  /** A fixture value at every depth, with {"$float": "NaN"} read as NaN. */
  const deep = (v: Json): unknown => {
    if (Array.isArray(v)) return v.map(deep);
    if (v !== null && typeof v === "object") {
      if (typeof v.$float === "string") return Number(v.$float);
      return Object.fromEntries(Object.entries(v).map(([k, item]) => [k, deep(item)]));
    }
    return v;
  };
  const run = FIXTURE.feedback.filter((c) => !("typescript" in c.skip));
  it.each(run.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const replies: Reply[] =
      c.body === null ? [] : [{ status: c.status ?? 200, headers: c.headers, body: c.body }];
    const outcome = await call(replies, { apiKey: c.keyed ? "k" : "", maxRetries: 0 }, (client) =>
      client.feedback(
        deep(c.args.target) as FeedbackTarget,
        deep(c.args.rating) as string,
        {
          results: deep(c.args.results) as FeedbackResultLabel[] | null,
          comment: deep(c.args.comment) as string | null,
        },
      ),
    );
    if (c.expect.invalid) {
      expect(outcome.error).toBeInstanceOf(KeenableInvalidRequestError);
      expect(outcome.requests).toHaveLength(0);
      return;
    }
    expect(outcome.requests).toHaveLength(1);
    const { url, init } = outcome.requests[0]!;
    const sent = new URL(url);
    expect(init.method).toBe("POST");
    expect(sent.pathname).toBe(c.expect.path);
    expect(sent.search).toBe("");
    expect(JSON.parse(String(init.body))).toEqual(c.expect.sent);
    expect(new Headers(init.headers).get("X-API-Key")).toBe(c.keyed ? "k" : null);
    if (c.expect.error !== null) {
      const kind = KINDS[c.expect.error];
      if (!kind) throw new Error(`unknown kind ${c.expect.error}`);
      expect(outcome.error).toBeInstanceOf(kind);
      return;
    }
    expect(outcome.error).toBeUndefined();
    expect(outcome.result).toBe(c.expect.id);
  });
});

describe("identity", () => {
  it.each(FIXTURE.identity.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const replies: Reply[] = c.body === null ? [] : [{ ...c, body: c.body }];
    const outcome = await call(replies, { apiKey: c.keyed ? "k" : "", maxRetries: 0 }, (client) =>
      client.identity(),
    );
    if (c.expect.path === null) {
      expect(outcome.requests).toHaveLength(0);
      expect(outcome.error).toBeInstanceOf(KINDS[c.expect.error ?? ""]);
      expect((outcome.error as KeenableAuthError).code).toBe("missing_api_key");
      return;
    }
    expect(outcome.requests).toHaveLength(1);
    const { url, init } = outcome.requests[0]!;
    const sent = new URL(url);
    expect(init.method).toBe("GET");
    expect(init.body).toBeUndefined();
    expect(sent.pathname).toBe(c.expect.path);
    expect(sent.search).toBe("");
    expect(new Headers(init.headers).get("X-API-Key")).toBe("k");
    if (c.expect.error !== null) {
      const kind = KINDS[c.expect.error];
      if (!kind) throw new Error(`unknown kind ${c.expect.error}`);
      expect(outcome.error).toBeInstanceOf(kind);
      return;
    }
    expect(outcome.error).toBeUndefined();
    const id = outcome.result as Identity;
    expect(id.requestId ?? null).toBe(c.expect.request_id);
    expect({
      user_id: id.userId,
      email: id.email,
      display_name: id.displayName,
      org_id: id.orgId,
      org_name: id.orgName,
    }).toEqual(c.expect.identity);
  });
});

describe("arguments", () => {
  const cases = FIXTURE.options.filter((c) => !("typescript" in c.skip));
  it.each(cases.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const v = value(c.value);
    const client: Record<string, unknown> = {};
    const options: Record<string, unknown> = {};
    const target = c.scope === "client" ? client : options;
    let invoke = (k: Keenable): Promise<unknown> => k.search("q", options as SearchOptions);
    switch (c.option) {
      case "max_retries":
        target.maxRetries = v;
        break;
      case "timeout":
        target.timeoutMs = typeof v === "number" ? v * 1000 : v;
        break;
      case "headers":
        target[c.scope === "client" ? "defaultHeaders" : "headers"] = v;
        break;
      case "query":
        invoke = (k) => k.search(v as string);
        break;
      case "url":
        invoke = (k) => k.fetch(v as string);
        break;
      case "disable_cards":
        target.disableCards = v;
        break;
    }
    const outcome = await call([SEARCH_OK], client as KeenableOptions, invoke);
    if (c.valid) {
      expect(outcome.error).toBeUndefined();
      expect(outcome.requests).toHaveLength(1);
    } else {
      expectInvalid(outcome.error, c.param);
      expect(outcome.requests).toHaveLength(0);
    }
  });
});

describe("the search body", () => {
  const byWire = new Map(SEARCH_FILTERS.map((f) => [f.wire, f.option]));
  const cases = FIXTURE.search_body.filter((c) => !("typescript" in (c.skip ?? {})));
  it.each(cases.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const options: Record<string, unknown> = {};
    for (const [wire, v] of Object.entries(c.options)) options[byWire.get(wire) ?? wire] = v;
    const outcome = await call([SEARCH_OK], {}, (client) =>
      client.search(c.query, options as SearchOptions),
    );
    expect(outcome.error).toBeUndefined();
    expect(JSON.parse(String(outcome.requests[0]?.init.body))).toEqual(c.sent);
  });
});

describe("the fetch body", () => {
  const names: Record<string, string> = { max_chars: "maxChars", max_age_hours: "maxAgeHours" };
  const cases = FIXTURE.fetch_body.filter((c) => !("typescript" in c.skip));
  it.each(cases.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const options: Record<string, unknown> = {};
    for (const [wire, v] of Object.entries(c.options)) options[names[wire] ?? wire] = v;
    const outcome = await call([PAGE_OK], {}, (client) =>
      client.fetch("https://example.com", options as FetchOptions),
    );
    expect(outcome.error).toBeUndefined();
    expect(JSON.parse(String(outcome.requests[0]?.init.body))).toEqual(c.sent);
  });

  it("a refused URL sends nothing, whatever the options", async () => {
    const outcome = await call([PAGE_OK], {}, (client) =>
      client.fetch("http://127.0.0.1/", { maxChars: 10, maxAgeHours: 0 }),
    );
    expect(outcome.error).toBeInstanceOf(KeenableInvalidRequestError);
    expect(outcome.requests).toHaveLength(0);
  });
});

const HEADER_OPTIONS = [
  { section: "session_id", option: "sessionId", header: "X-Keenable-Session-Id" },
  { section: "client_model", option: "clientModel", header: "X-Keenable-Client-Model" },
] as const;

for (const { section, option, header } of HEADER_OPTIONS) {
  describe(section, () => {
    const cases = FIXTURE[section].filter((c) => !("typescript" in c.skip));
    it.each(cases.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
      const options: Record<string, unknown> = {};
      if (c.value !== null) options[option] = c.value;
      if (c.session_id != null) options.sessionId = c.session_id;
      if (Object.keys(c.headers).length > 0) options.headers = c.headers;
      const fetch = c.endpoint === "fetch";
      const outcome = await call([fetch ? PAGE_OK : SEARCH_OK], { apiKey: c.keyed ? "k" : "", defaultHeaders: c.default_headers }, (k) =>
        fetch ? k.fetch("https://example.com/", options) : k.search("q", options as SearchOptions),
      );
      if (c.invalid) {
        expect(outcome.error).toBeInstanceOf(KeenableInvalidRequestError);
        expect(outcome.requests).toHaveLength(0);
        return;
      }
      expect(outcome.error).toBeUndefined();
      expect(outcome.requests).toHaveLength(1);
      const { url, init } = outcome.requests[0]!;
      expect(new URL(url).pathname).toBe(c.path);
      const sent = new Headers(init.headers);
      expect(sent.get(header)).toBe(c.header);
      if (c.session_id != null) expect(sent.get("X-Keenable-Session-Id")).toBe(c.session_header);
      // Headers.get joins repeated values with ", ", so equality means once.
      for (const [name, value] of Object.entries(c.sent_headers)) expect(sent.get(name)).toBe(value);
      expect(JSON.parse(String(init.body))).not.toHaveProperty(section);
    });

    it.each([
      ["a BigInt", 42n],
      ["a circular object", (() => { const o: Record<string, unknown> = {}; o.self = o; return o; })()],
    ])("%s is the SDK's invalid-request error, not a TypeError", async (_name, value) => {
      const outcome = await call([SEARCH_OK], { apiKey: "k" }, (k) =>
        k.search("q", { [option]: value } as unknown as SearchOptions),
      );
      expect(outcome.error).toBeInstanceOf(KeenableInvalidRequestError);
      expect(outcome.requests).toHaveLength(0);
    });
  });
}

describe("sessionId and clientModel together", () => {
  it("sends both headers and keeps the call's other headers", async () => {
    const outcome = await call([PAGE_OK], { apiKey: "k" }, (k) =>
      k.fetch("https://example.com/", {
        sessionId: "run-42",
        clientModel: "claude-opus-5-5",
        headers: { "X-Other": "kept" },
      }),
    );
    expect(outcome.error).toBeUndefined();
    const headers = new Headers(outcome.requests[0]!.init.headers);
    expect(headers.get("X-Keenable-Session-Id")).toBe("run-42");
    expect(headers.get("X-Keenable-Client-Model")).toBe("claude-opus-5-5");
    expect(headers.get("X-Other")).toBe("kept");
  });

  it.each(["sessionId", "clientModel"] as const)(
    "with %s set, an own __proto__ header with a newline is still refused before sending",
    async (option) => {
      const headers = JSON.parse('{"__proto__": "a\\nb"}') as Record<string, string>;
      const outcome = await call([SEARCH_OK], { apiKey: "k" }, (k) =>
        k.search("q", { [option]: "v", headers } as SearchOptions),
      );
      expect(outcome.error).toBeInstanceOf(KeenableInvalidRequestError);
      expect(outcome.requests).toHaveLength(0);
    },
  );

  it("keeps inherited transport settings with only clientModel set", async () => {
    const controller = new AbortController();
    controller.abort();
    class Options {
      clientModel = "gpt-5.5";
      get signal(): AbortSignal {
        return controller.signal;
      }
    }
    const outcome = await call([SEARCH_OK], { apiKey: "k" }, (k) =>
      k.search("q", new Options() as SearchOptions),
    );
    expect(outcome.error).toBeDefined();
    expect(outcome.requests).toHaveLength(0);
  });
});

describe("session_id", () => {
  it("keeps inherited transport settings: an already-aborted signal sends nothing", async () => {
    const controller = new AbortController();
    controller.abort();
    class Options {
      sessionId = "run-42";
      get signal(): AbortSignal {
        return controller.signal;
      }
    }
    const outcome = await call([SEARCH_OK], { apiKey: "k" }, (k) =>
      k.search("q", new Options() as SearchOptions),
    );
    expect(outcome.error).toBeDefined();
    expect(outcome.requests).toHaveLength(0);
  });

  it("trims a long internal run of spaces in linear time", async () => {
    const value = `a${" ".repeat(200_000)}b`;
    const started = Date.now();
    const outcome = await call([SEARCH_OK], { apiKey: "k" }, (k) =>
      k.search("q", { sessionId: value }),
    );
    expect(Date.now() - started).toBeLessThan(2_000);
    expect(outcome.error).toBeUndefined();
    expect(new Headers(outcome.requests[0]!.init.headers).get("X-Keenable-Session-Id")).toBe(value);
  });
});

describe("tool calls", () => {
  it.each(FIXTURE.tool_call.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const outcome = await call([SEARCH_OK], {}, (client) =>
      runToolCall(client, "keenable_search", c.arguments),
    );
    if (c.invalid) {
      expect(outcome.error).toBeInstanceOf(KeenableInvalidRequestError);
      expect(outcome.requests).toHaveLength(0);
    } else {
      expect(outcome.error).toBeUndefined();
      expect(JSON.parse(String(outcome.requests[0]?.init.body))).toEqual(c.sent);
    }
  });
});

describe("tool results", () => {
  it.each(FIXTURE.tool_fetch.map((c) => [c.name, c] as const))("fetch: %s", async (_name, c) => {
    const reply: Reply = { status: 200, headers: {}, body: JSON.stringify({ results: c.results }) };
    const outcome = await call([reply], {}, (client) =>
      runToolCall(client, "keenable_fetch", { urls: c.urls }, {
        allowUrl: (url) => !c.refuse.includes(url),
      }),
    );
    if (c.invalid) {
      expect(outcome.error).toBeInstanceOf(KeenableInvalidRequestError);
      expect(outcome.requests).toHaveLength(0);
      return;
    }
    expect(outcome.error).toBeUndefined();
    expect(JSON.parse(String(outcome.requests[0]?.init.body)).urls).toEqual(c.sent);
    const blocks = String(outcome.result).split("\n\n");
    for (const block of c.blocks) expect(blocks).toContain(block);
  });

  it.each(FIXTURE.tool_search.map((c) => [c.name, c] as const))("search: %s", async (_name, c) => {
    const reply: Reply = { status: 200, headers: {}, body: FIXTURE.search_reply };
    const asked: string[] = [];
    const allowUrl = (url: string) => {
      asked.push(url);
      return !c.refuse.includes(url);
    };
    const outcome = await call([reply], {}, (client) =>
      runToolCall(client, "keenable_search", c.arguments, c.policy ? { allowUrl } : {}),
    );
    expect(asked).toEqual(c.asked);
    if (c.invalid) {
      expect(outcome.error).toBeInstanceOf(KeenableInvalidRequestError);
      expect((outcome.error as Error).message).toBe(
        c.asked.length === 0
          ? "keenable_search: this URL query is not one the SDK would fetch; search with words instead"
          : "keenable_search: the host's URL policy does not allow this URL; search with words instead",
      );
      expect(outcome.requests).toHaveLength(0);
      return;
    }
    expect(outcome.error).toBeUndefined();
    expect(outcome.requests).toHaveLength(1);
    expect(JSON.parse(String(outcome.requests[0]?.init.body)).query).toBe(c.query);
  });

  it.each(FIXTURE.tool_error.map((c) => [c.name, c] as const))("error: %s", async (_name, c) => {
    const reply: Reply = { status: c.status ?? 200, headers: c.headers, body: c.json ?? "" };
    const outcome = await call([reply], { maxRetries: 0 }, (client) =>
      runToolCall(client, c.tool, c.arguments),
    );
    expect(outcome.error).toBeDefined();
    const result = JSON.parse(toolErrorResult(outcome.error)) as Record<string, Json>;
    if ("message" in c.expect) {
      expect(result).toEqual(c.expect);
    } else {
      const { message, ...rest } = result;
      expect(typeof message === "string" && message.trim() !== "").toBe(true);
      expect(rest).toEqual(c.expect);
    }
  });
});

describe("the whole-attempt deadline", () => {
  const DEADLINE_JSON = '{"results": []}';
  type DeadlineCase = Fixture["deadline"]["cases"][number];
  const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

  /** Answers as the case says (scripts/conformance/cases/deadline.json). */
  async function servePhase(socket: Socket, c: DeadlineCase): Promise<void> {
    const write = (text: string) => {
      if (!socket.destroyed) socket.write(text);
    };
    const trickle = async (unit: string) => {
      for (let i = 0; i < c.pieces; i++) {
        await sleep(c.interval * 1000);
        write(unit);
      }
    };
    const rest = `Content-Type: application/json\r\nContent-Length: ${DEADLINE_JSON.length}\r\n\r\n${DEADLINE_JSON}`;
    if (c.phase === "headers") {
      write("HTTP/1.1 200 OK\r\nX-Slow: ");
      await trickle("a");
      write(`\r\n${rest}`);
    } else if (c.phase === "body") {
      write(
        `HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${c.pieces + DEADLINE_JSON.length}\r\n\r\n`,
      );
      await trickle(" ");
      write(DEADLINE_JSON);
    } else if (c.phase === "terminator") {
      write("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n");
      await sleep(c.interval * 1000);
      write(`${DEADLINE_JSON.length.toString(16)}\r\n${DEADLINE_JSON}\r\n`);
      await trickle("0\r\n\r\n");
    } else {
      write(`HTTP/1.1 200 OK\r\n${rest}`);
    }
  }

  /** A raw HTTP/1.1 server on 127.0.0.1; resolves to its base URL. */
  async function deadlineServer(c: DeadlineCase): Promise<{ base: string; server: Server }> {
    const server = createServer((socket) => {
      socket.on("error", () => {});
      let seen = "";
      let answered = false;
      socket.on("data", (chunk) => {
        seen += chunk.toString("latin1");
        const end = seen.indexOf("\r\n\r\n");
        if (answered || end < 0) return;
        const length = Number(/content-length:\s*(\d+)/i.exec(seen.slice(0, end))?.[1] ?? 0);
        if (seen.length - end - 4 < length) return;
        answered = true;
        void servePhase(socket, c).then(() => setTimeout(() => socket.destroy(), 200));
      });
    });
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    const { port } = server.address() as AddressInfo;
    return { base: `http://127.0.0.1:${port}`, server };
  }

  const cases = FIXTURE.deadline.cases.filter((c) => !("typescript" in c.skip));
  it.each(cases.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const { base, server } = await deadlineServer(c);
    try {
      const keenable = new Keenable({
        apiKey: "",
        baseUrl: base,
        timeoutMs: c.timeout * 1000,
        maxRetries: 0,
      });
      const started = performance.now();
      let error: unknown;
      let result: SearchResponse | undefined;
      try {
        result = await keenable.search("q");
      } catch (caught) {
        error = caught;
      }
      const elapsed = (performance.now() - started) / 1000;
      if (c.outcome === "timeout") {
        expect(error).toBeInstanceOf(KeenableTimeoutError);
        expect(elapsed).toBeGreaterThanOrEqual(c.timeout - 0.05);
        expect(elapsed).toBeLessThanOrEqual(c.timeout + FIXTURE.deadline.slack);
      } else {
        expect(error).toBeUndefined();
        expect(result?.results).toEqual([]);
        expect(elapsed).toBeLessThan(c.timeout);
      }
    } finally {
      server.close();
    }
  });
});

function webhookMonitor(monitor: Monitor | LiveMonitor | undefined): Record<string, unknown> | null {
  if (monitor === undefined) return null;
  if ("maxResults" in monitor) {
    const schedule = monitor.schedule;
    return {
      version: "v2",
      id: monitor.id,
      status: monitor.status,
      schedule:
        schedule === "live" || schedule === undefined || schedule === null
          ? (schedule ?? null)
          : {
              interval: schedule.interval ?? null,
              cron: schedule.cron ?? null,
              timezone: schedule.timezone ?? null,
            },
      max_results: monitor.maxResults,
      min_importance: monitor.minImportance,
      snippet_max_length: monitor.snippetMaxLength,
      deleted_at: monitor.deletedAt ?? null,
      restorable_until: monitor.restorableUntil ?? null,
    };
  }
  const schedule = monitor.schedule;
  return {
    version: "v1",
    id: monitor.id,
    status: monitor.status,
    type: monitor.type,
    schedule: schedule ? { type: schedule.type, value: schedule.value, timezone: schedule.timezone } : null,
  };
}

describe("webhook", () => {
  it.each(FIXTURE.webhook.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    const verify = verifyWebhook(new TextEncoder().encode(c.body), c.headers, c.secret, {
      toleranceSeconds: c.tolerance,
      now: c.now,
    });
    if (c.valid) {
      const event = await verify;
      expect(event.type).toBe(c.type);
      if (event.type === "monitor.delivered") {
        expect(event.data.monitor).toBeUndefined();
        expect(event.data.delivery).toMatchObject({
          id: "dlv_41",
          nextCursor: "dlv_41.50",
          nextUrl: "https://api.keenable.ai/v2/monitors/mon_test01/deliveries/dlv_41?cursor=dlv_41.50",
          results: [{ duplicates: 2, sourceUrl: "https://example.com/feed" }],
          usage: {
            items: [
              { sku: "monitors.delivery", quantity: 1 },
              { sku: "monitors.extra_result", quantity: 5 },
            ],
            total: { amountDecimal: "0.007", currency: "usd" },
          },
        });
      }
      expect(webhookMonitor(event.data.monitor)).toEqual(c.monitor);
    } else {
      await expect(verify).rejects.toBeInstanceOf(WebhookVerificationError);
    }
  });
});
