import { afterEach, describe, expect, it, vi } from "vitest";

import { Keenable, KeenableInvalidRequestError } from "../src/index.js";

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
  it("does not send refused URLs and returns them in place as invalid_url", async () => {
    const { client, seen } = scripted(() =>
      json({
        id: "fch_x",
        status: "ok",
        results: [{ url: "https://a.com", content: "x", status: "ok", id: "fch_x.1" }],
      }),
    );
    const urls = ["http://127.0.0.1/", "https://a.com", "example.com", "ftp://example.com/f"];
    const response = await client.fetch(urls);
    expect(seen).toHaveLength(1);
    expect(JSON.parse(String(seen[0]?.init.body)).urls).toEqual(["https://a.com"]);
    expect(response.results.map((p) => [p.url, p.status])).toEqual([
      ["http://127.0.0.1/", "invalid_url"],
      ["https://a.com", "ok"],
      ["example.com", "invalid_url"],
      ["ftp://example.com/f", "invalid_url"],
    ]);
    expect(response.results[1]?.id).toBe("fch_x.1");
    expect(response.results[0]?.id).toBeUndefined();
    expect(response.results[0]?.error).toMatchObject({
      status: 403,
      code: "private_url_not_allowed",
      type: "permission_error",
      retryable: false,
    });
    expect(response.results[2]?.error).toMatchObject({
      status: 400,
      code: "invalid_parameter",
      type: "invalid_request_error",
      retryable: false,
    });
    expect(response.status).toBe("partial");
  });

  it("merges against the URLs as they were when the call started", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const seen: string[] = [];
    const client = new Keenable({
      apiKey: "k",
      fetch: (async (_input: RequestInfo | URL, init: RequestInit = {}) => {
        seen.push(String(init.body));
        await gate;
        return json({
          id: "fch_x",
          status: "ok",
          results: [{ url: "https://a.com", content: "x", status: "ok", id: "fch_x.1" }],
        });
      }) as unknown as typeof globalThis.fetch,
    });
    const urls = ["https://a.com", "ftp://example.com/f"];
    const pending = client.fetch(urls);
    urls.length = 0;
    urls.push("https://other.example/");
    release();
    const response = await pending;
    expect(JSON.parse(seen[0]!).urls).toEqual(["https://a.com"]);
    expect(response.results.map((p) => [p.url, p.status])).toEqual([
      ["https://a.com", "ok"],
      ["ftp://example.com/f", "invalid_url"],
    ]);
    expect(response.status).toBe("partial");
  });

  it("keeps the API's body in raw, without the local entries", async () => {
    const body = { id: "fch_x", status: "ok", results: [{ url: "https://a.com", status: "ok" }] };
    const { client } = scripted(() => json(body));
    const response = await client.fetch(["https://a.com", "http://10.0.0.1/?sig=secret"]);
    expect(response.raw).toEqual(body);
    expect(JSON.stringify(response.raw)).not.toContain("10.0.0.1");
    expect(response.status).toBe("partial");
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
