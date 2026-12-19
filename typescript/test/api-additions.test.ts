import { afterEach, describe, expect, it, vi } from "vitest";

import { Keenable, KeenableInvalidRequestError, KeenableRateLimitError } from "../src/index.js";

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });

function scripted(reply: () => Response) {
  const seen: { url: string; init: RequestInit }[] = [];
  const client = new Keenable({
    apiKey: "k",
    fetch: (async (input: RequestInfo | URL, init: RequestInit = {}) => {
      seen.push({ url: String(input), init });
      return reply();
    }) as unknown as typeof globalThis.fetch,
  });
  return { client, seen };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("fetch page fields", () => {
  it("reads warnings, status and acquiredAt", async () => {
    const { client } = scripted(() =>
      json({
        status: "partial",
        results: [
          {
            url: "https://a.com",
            title: "A",
            content: "x",
            status: "ok",
            acquired_at: "2026-12-01T00:00:00Z",
            warnings: [
              { code: "prompt_input_truncated", path: "/content/prompt", message: "cut" },
              "bad",
            ],
          },
          { url: "https://b.com", status: "invalid_url", error: { code: "invalid_url", message: "no" } },
        ],
      }),
    );
    const response = await client.fetch(["https://a.com", "https://b.com"]);
    expect(response.status).toBe("partial");
    const [a, b] = response.results;
    expect(a?.status).toBe("ok");
    expect(a?.acquiredAt).toBe("2026-12-01T00:00:00Z");
    expect(a?.warnings).toEqual([
      { code: "prompt_input_truncated", path: "/content/prompt", message: "cut" },
    ]);
    expect(b?.status).toBe("invalid_url");
    expect(b?.warnings).toEqual([]);
    expect(b?.acquiredAt).toBeUndefined();
  });

  it("leaves them empty or undefined on an older server", async () => {
    const { client } = scripted(() => json({ results: [{ url: "https://a.com", content: "x" }] }));
    const response = await client.fetch("https://a.com");
    expect(response.status).toBeUndefined();
    expect(response.results[0]?.status).toBeUndefined();
    expect(response.results[0]?.warnings).toEqual([]);
  });
});

describe("a batch fetch with refused URLs", () => {
  it("sends refused URLs and lets the API answer per entry", async () => {
    const { client, seen } = scripted(() =>
      json({
        status: "partial",
        results: [
          { url: "https://a.com", content: "x", status: "ok" },
          { url: "http://127.0.0.1/", status: "invalid_url", error: { code: "invalid_url" } },
          { url: "example.com", status: "invalid_url", error: { code: "invalid_url" } },
          { url: "ftp://example.com/f", status: "invalid_url", error: { code: "invalid_url" } },
        ],
      }),
    );
    const urls = ["https://a.com", "http://127.0.0.1/", "example.com", "ftp://example.com/f"];
    const response = await client.fetch(urls);
    expect(seen).toHaveLength(1);
    expect(JSON.parse(String(seen[0]?.init.body)).urls).toEqual(urls);
    expect(response.results.map((p) => p.status)).toEqual(["ok", "invalid_url", "invalid_url", "invalid_url"]);
  });

  it("still raises when every URL is refused", async () => {
    const { client, seen } = scripted(() => json({ results: [] }));
    await expect(client.fetch(["http://10.0.0.1/", "example.com"])).rejects.toBeInstanceOf(
      KeenableInvalidRequestError,
    );
    expect(seen).toHaveLength(0);
  });

  it("still raises for a single refused URL", async () => {
    const { client, seen } = scripted(() => json({ results: [] }));
    await expect(client.fetch(["http://localhost/"])).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    await expect(client.fetch("ftp://example.com")).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    expect(seen).toHaveLength(0);
  });
});

describe("billing variants", () => {
  const money = (amount: string) => ({ amount: Number(amount), amount_decimal: amount, currency: "usd" });
  it("parses variants and skips malformed entries", async () => {
    const { client } = scripted(() =>
      json({
        prices: [
          {
            sku: "search.pro",
            unit: "search",
            unit_price: money("0.0004"),
            variants: [
              { snippets: false, data_policy: "standard", unit_price: money("0.0004"), source: "contract" },
              { snippets: true, data_policy: "zdr", unit_price: money("0.0021"), source: "list" },
              { snippets: "yes", data_policy: "zdr", unit_price: money("1"), source: "list" },
              { snippets: true, unit_price: money("1"), source: "list" },
              { snippets: true, data_policy: "zdr", source: "list" },
              "junk",
            ],
          },
          { sku: "fetch.live", unit: "page", unit_price: money("0.001") },
        ],
        account: null,
      }),
    );
    const billing = await client.billing();
    expect(billing.prices[0]?.variants).toEqual([
      { snippets: false, dataPolicy: "standard", unitPrice: expect.objectContaining({ amountDecimal: "0.0004", currency: "usd" }), source: "contract" },
      { snippets: true, dataPolicy: "zdr", unitPrice: expect.objectContaining({ amountDecimal: "0.0021" }), source: "list" },
    ]);
    expect(billing.prices[1]?.variants).toEqual([]);
  });
});

describe("search images", () => {
  it("sends maxImages and reads image, favicon and images", async () => {
    const { client, seen } = scripted(() =>
      json({
        query: "q",
        results: [
          {
            title: "t",
            url: "https://e.com",
            snippet: "s",
            image: "https://e.com/i.png",
            favicon: "https://e.com/f.ico",
            images: [{ url: "https://e.com/1.png", alt: "one" }, { url: "https://e.com/2.png", alt: "" }, 3],
          },
          { title: "u", url: "https://f.com", snippet: "s", image: "", favicon: null },
        ],
      }),
    );
    const response = await client.search("q", { maxImages: 3 });
    expect(JSON.parse(String(seen[0]?.init.body))).toEqual({ query: "q", max_images: 3 });
    expect(response.results[0]?.image).toBe("https://e.com/i.png");
    expect(response.results[0]?.favicon).toBe("https://e.com/f.ico");
    expect(response.results[0]?.images).toEqual([
      { url: "https://e.com/1.png", alt: "one" },
      { url: "https://e.com/2.png", alt: null },
    ]);
    expect(response.results[1]?.image).toBeUndefined();
    expect(response.results[1]?.favicon).toBeUndefined();
    expect(response.results[1]?.images).toBeUndefined();
  });

  it("sends maxImages 0", async () => {
    const { client, seen } = scripted(() => json({ query: "q", results: [] }));
    await client.search("q", { maxImages: 0 });
    expect(JSON.parse(String(seen[0]?.init.body))).toEqual({ query: "q", max_images: 0 });
  });
});

describe("keyless_monthly_budget_exhausted", () => {
  it("is raised at once, without sleeping, and tolerates a missing limit", async () => {
    const { client, seen } = scripted(() =>
      json(
        {
          type: "rate_limit_error",
          code: "keyless_monthly_budget_exhausted",
          message: "over budget",
          retry_after_seconds: 345600,
        },
        429,
        { "Retry-After": "345600" },
      ),
    );
    const deadlineMs = 123_456;
    const waits: number[] = [];
    const real = globalThis.setTimeout;
    vi.spyOn(globalThis, "setTimeout").mockImplementation(((fn: () => void, ms?: number) => {
      if (ms === deadlineMs) return real(fn, ms);
      waits.push(ms ?? 0);
      return real(fn, 0);
    }) as typeof setTimeout);
    const error = await client.search("q", { timeoutMs: deadlineMs }).catch((e: unknown) => e);
    expect(waits).toEqual([]);
    expect(seen).toHaveLength(1);
    expect(error).toBeInstanceOf(KeenableRateLimitError);
    const rate = error as KeenableRateLimitError;
    expect(rate.code).toBe("keyless_monthly_budget_exhausted");
    expect(rate.statusCode).toBe(429);
    expect(rate.retryAfterSeconds).toBe(345600);
    expect(rate.limit).toBeUndefined();
  });
});
