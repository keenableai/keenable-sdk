import { describe, expect, expectTypeOf, it } from "vitest";

import {
  ANTHROPIC_TOOLS,
  GEMINI_TOOLS,
  Keenable,
  KeenableAPIError,
  KeenableAuthError,
  KeenableConnectionError,
  KeenableInvalidRequestError,
  KeenableRateLimitError,
  KeenableTimeoutError,
  FETCH_TOOL,
  runToolCall,
  SEARCH_TOOL,
  toolErrorResult,
  TOOLS,
  VERSION,
} from "../src/index.js";
import type { KeenableOptions, SearchOptions, SearchRequest, ToolCallOptions } from "../src/index.js";

// Canonical agent-facing objective description, shared with the Keenable MCP tool and the docs tool definitions.
const CANONICAL_OBJECTIVE_DESCRIPTION =
  "Strongly encouraged: always fill this in. Write 2-3 natural sentences, with no field labels and no line breaks, that cover: the facts, figures, dates or names a useful page would state (only ones you actually know; never guess); task context the query does not state (who, where, when, eligibility, date window); which kinds of sources count or must be excluded; what is already established from earlier steps; and what is still unknown. Do not paste the conversation. At most 1,000 characters.";

const SEARCH_BODY = {
  query: "wafer scale engine",
  mode: "pro",
  results: [
    {
      title: "How Cerebras works",
      url: "https://cerebras.ai/chip",
      description: "",
      snippet: "The WSE keeps the whole model\nin on-chip memory.",
      published_at: "2026-05-31T23:57:19Z",
      acquired_at: "2026-07-24T01:32:23Z",
    },
    {
      title: "MoE guide",
      url: "https://cerebras.ai/blog/moe-guide-scale",
      snippet: "Mixture-of-experts routing at scale.",
    },
  ],
};

const PAGE_BODY = {
  url: "https://example.com/",
  title: "Example Domain",
  content: "# Example Domain\n\nThis domain is for use in examples.",
  description: "",
};
const FETCH_BODY = { results: [PAGE_BODY] };

/** A client whose transport records requests and replays canned responses. */
function mockClient(
  handler: (url: string, init: RequestInit) => Response,
  options: KeenableOptions = {},
) {
  const seen: Array<{ url: string; init: RequestInit }> = [];
  const client = new Keenable({
    maxRetries: 0,
    ...options,
    fetch: (async (input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = String(input);
      seen.push({ url, init });
      return handler(url, init);
    }) as unknown as typeof globalThis.fetch,
  });
  return { client, seen };
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

/** Serve whichever endpoint was asked for. */
const routed = (url: string) =>
  url.includes("/v1/search") ? json(SEARCH_BODY) : json(FETCH_BODY);

/**
 * A 200 whose headers arrive at once but whose body lands after `delayMs`.
 *
 * Like a real fetch body, the stream fails with an AbortError as soon as the
 * request signal fires, so a client that keeps its deadline armed while reading
 * sees the abort, and one that drops it early sees the body succeed.
 */
function slowJson(body: unknown, delayMs: number, signal?: AbortSignal | null) {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      const deliver = setTimeout(() => {
        controller.enqueue(new TextEncoder().encode(JSON.stringify(body)));
        controller.close();
      }, delayMs);
      signal?.addEventListener("abort", () => {
        clearTimeout(deliver);
        controller.error(new DOMException("This operation was aborted", "AbortError"));
      });
    },
  });
  return new Response(stream, { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("search", () => {
  it("takes the query and its options as one object, sending the same request", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    const options = { site: "arxiv.org", maxResults: 3, sessionId: "run-1", headers: { "X-Extra": "1" } };
    await client.search("wafer scale engine", options);
    const request: SearchRequest = { query: "wafer scale engine", ...options };
    const results = await client.search(request);
    expect(seen).toHaveLength(2);
    expect(JSON.parse(String(seen[1]?.init.body))).toEqual({
      query: "wafer scale engine",
      site: "arxiv.org",
      max_results: 3,
    });
    expect(seen[1]?.init.body).toBe(seen[0]?.init.body);
    expect(seen[1]?.init.headers).toEqual(seen[0]?.init.headers);
    expect(results.query).toBe("wafer scale engine");
    expect(request).toEqual({ query: "wafer scale engine", ...options });
  });

  it("refuses an object without a usable query, and options beside the object", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    for (const request of [{}, { query: " " }, { query: 5 }, { q: "x" }, null, ["x"]]) {
      await expect(client.search(request as unknown as SearchRequest)).rejects.toMatchObject({
        name: "KeenableInvalidRequestError",
        message: expect.stringContaining("search() needs a non-empty query"),
        param: "query",
      });
    }
    const loose = client.search.bind(client) as (...args: unknown[]) => Promise<unknown>;
    await expect(loose({ query: "x" }, { maxResults: 5 })).rejects.toThrow("in the same object as the query");
    expect(seen).toHaveLength(0);
  });

  it("keeps both signatures typed", () => {
    expectTypeOf<Parameters<Keenable["search"]>>().toEqualTypeOf<[query: string, options?: SearchOptions]>();
    expectTypeOf<{ site: string }>().not.toExtend<SearchRequest>();
  });

  it("parses results and keeps snippet as the text field", async () => {
    const { client } = mockClient(() => json(SEARCH_BODY));
    const response = await client.search("wafer scale engine");

    expect(response.length).toBe(2);
    expect(response.results[0]?.title).toBe("How Cerebras works");
    expect(response.results[0]?.snippet).toContain("on-chip memory");
    // An API that still sends the empty description: only raw carries it.
    expect(response.results[0]).not.toHaveProperty("description");
    expect(response.results[0]?.raw.description).toBe("");
    expect(response.results[0]?.publishedAt).toBe("2026-05-31T23:57:19Z");
    expect([...response].map((r) => r.title)).toEqual(["How Cerebras works", "MoE guide"]);
  });

  it("sends filters snake_cased and no mode when none is set", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    await client.search("wafer scale engine", {
      site: "cerebras.ai",
      publishedAfter: "2026-01-01",
      snippetMaxLength: 200,
    });

    expect(JSON.parse(String(seen[0]?.init.body))).toEqual({
      query: "wafer scale engine",
      site: "cerebras.ai",
      published_after: "2026-01-01",
      snippet_max_length: 200,
    });
  });

  it("sends maxResults and queryTime", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    await client.search("un security council", { maxResults: 25, queryTime: "2026-05-01" });

    const payload = JSON.parse(String(seen[0]?.init.body));
    expect(payload.max_results).toBe(25);
    expect(payload.query_time).toBe("2026-05-01");
  });

  it("sends objective only when it is set", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    await client.search("q", { objective: "Find the 2024 CBP count for NAICS 812112." });
    await client.search("q", { objective: "" });
    await client.search("q");

    const sent = seen.map((call) => JSON.parse(String(call.init.body)));
    expect(sent[0].objective).toBe("Find the 2024 CBP count for NAICS 812112.");
    expect(sent[1]).not.toHaveProperty("objective");
    expect(sent[2]).not.toHaveProperty("objective");
  });

  it("keeps the API's filter warning in raw", async () => {
    const body = { ...SEARCH_BODY, warning: "3 results were removed by your domain filter" };
    const { client } = mockClient(() => json(body));
    const response = await client.search("q", { excludeDomains: ["spam.com"] });

    expect(response.raw.warning).toBe("3 results were removed by your domain filter");
    expect(response.raw.results).toEqual(SEARCH_BODY.results);
  });

  it("sends any iterable excludeDomains as an array", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    await client.search("q", { excludeDomains: new Set(["un.org", "who.int"]) });
    await client.search("q", { excludeDomains: new Map([["un.org", 1]]).keys() });
    await client.search("q", { excludeDomains: "un.org" });

    const [fromSet, fromKeys, lone] = seen.map((s) => JSON.parse(String(s.init.body)));
    expect(fromSet.exclude_domains).toEqual(["un.org", "who.int"]);
    expect(fromKeys.exclude_domains).toEqual(["un.org"]);
    expect(lone.exclude_domains).toEqual(["un.org"]);
  });

  it("refuses an argument JSON cannot encode, sending nothing", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    const list = [1n] as unknown as string[];
    await expect(client.search("q", { excludeDomains: list })).rejects.toBeInstanceOf(
      KeenableInvalidRequestError,
    );
    await expect(
      runToolCall(client, "keenable_search", { query: "q", exclude_domains: [1n] }),
    ).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    expect(seen).toHaveLength(0);
  });

  it("refuses values JSON would silently turn into null, sending nothing", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    const lossy: unknown[][] = [[NaN], [Infinity], [-Infinity], [undefined], ["a.com", () => 1], [Symbol("s")]];
    for (const list of lossy) {
      await expect(
        client.search("q", { excludeDomains: list as unknown as string[] }),
      ).rejects.toBeInstanceOf(KeenableInvalidRequestError);
      await expect(
        runToolCall(client, "keenable_search", { query: "q", exclude_domains: list }),
      ).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    }
    const holey = ["a.com", , "b.com"] as unknown as string[];
    await expect(client.search("q", { excludeDomains: holey })).rejects.toBeInstanceOf(
      KeenableInvalidRequestError,
    );
    await expect(
      client.search("q", { excludeDomains: [[NaN]] as unknown as string[] }),
    ).rejects.toThrow(/exclude_domains\[0\]\[0\] is NaN/);
    expect(seen).toHaveLength(0);
  });

  it("refuses a tool call whose moderation is not a string, sending nothing", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    for (const moderation of [true, false, 1, ["strict"], { level: "strict" }]) {
      await expect(
        runToolCall(client, "keenable_search", { query: "q", moderation }),
      ).rejects.toThrow(/moderation must be "moderate" or "strict"/);
    }
    expect(seen).toHaveLength(0);
  });

  it("still sends malformed but encodable values for the API to judge", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    await client.search("q", { excludeDomains: [42, null, "", { host: "a.com" }] as unknown as string[] });
    await runToolCall(client, "keenable_search", { query: "q", exclude_domains: [7, null] });

    const [direct, tool] = seen.map((s) => JSON.parse(String(s.init.body)));
    expect(direct.exclude_domains).toEqual([42, null, "", { host: "a.com" }]);
    expect(tool.exclude_domains).toEqual([7, null]);
  });

  it("uses the public endpoint and identifies itself when keyless", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    await client.search("hello");

    expect(client.keyless).toBe(true);
    expect(seen[0]?.url).toBe("https://api.keenable.ai/v1/search/public");
    const headers = seen[0]?.init.headers as Record<string, string>;
    expect(headers["X-API-Key"]).toBeUndefined();
    // The public tier rejects requests without this header.
    expect(headers["X-Keenable-Title"]).toBe("Keenable SDK");
    expect(headers["Accept"]).toBe("application/json");
  });

  it("lets a wrapping integration set its own traffic source", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY), {
      clientSource: "Acme Agent",
    });
    await client.search("hello");

    const headers = seen[0]?.init.headers as Record<string, string>;
    expect(headers["X-Keenable-Title"]).toBe("Acme Agent");
  });

  it("switches to the keyed endpoint when an API key is set", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY), { apiKey: "keen_test" });
    await client.search("hello");

    expect(client.keyless).toBe(false);
    expect(seen[0]?.url).toBe("https://api.keenable.ai/v1/search");
    expect((seen[0]?.init.headers as Record<string, string>)["X-API-Key"]).toBe(
      "keen_test",
    );
  });

  it("rejects an empty query before sending", async () => {
    const { client, seen } = mockClient(() => json(SEARCH_BODY));
    await expect(client.search("   ")).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    expect(seen).toEqual([]);
  });
});

describe("toContext", () => {
  it("numbers results and respects the character budget", async () => {
    const { client } = mockClient(() => json(SEARCH_BODY));
    const response = await client.search("wafer scale engine");

    const context = response.toContext();
    expect(context.startsWith("[1] How Cerebras works (https://cerebras.ai/chip)")).toBe(
      true,
    );
    expect(context).toContain("[2] MoE guide");
    // Snippets are raw page text; their newlines would otherwise collide with
    // the blank line that separates one source from the next.
    expect(context).toContain("The WSE keeps the whole model in on-chip memory.");

    // A budget that only fits the first block drops the second one whole.
    const trimmed = response.toContext({ maxChars: 120 });
    expect(trimmed).toContain("[1]");
    expect(trimmed).not.toContain("[2]");
    expect(trimmed.endsWith("memory.")).toBe(true);

    expect(response.toContext({ maxResults: 1 })).toBe(trimmed);
  });

  // Citation numbers stay contiguous: no [1] followed by [3]. An oversized
  // middle result ends the block rather than being skipped over, because a gap
  // breaks the mapping from the model's citations back to the results.
  it("stops at the first result that does not fit", async () => {
    const body = {
      query: "q",
      results: [
        { title: "First", url: "https://example.com/1", snippet: "short" },
        { title: "Second", url: "https://example.com/2", snippet: "x".repeat(500) },
        { title: "Third", url: "https://example.com/3", snippet: "also short" },
      ],
    };
    const { client } = mockClient(() => json(body));
    const context = (await client.search("q")).toContext({ maxChars: 120 });

    expect(context).toContain("[1] First");
    expect(context).not.toContain("[2]");
    expect(context).not.toContain("Third");
  });

  it("reports which results were rendered, in citation order", async () => {
    const { client } = mockClient(() => json(SEARCH_BODY));
    const response = await client.search("wafer scale engine");

    expect(response.cited().map((r) => r.title)).toEqual([
      "How Cerebras works",
      "MoE guide",
    ]);
    expect(response.cited({ maxChars: 120 }).map((r) => r.title)).toEqual([
      "How Cerebras works",
    ]);
  });
});

describe("fetch", () => {
  it("refuses an oversized array by its length, without copying it", async () => {
    const { client, seen } = mockClient(() => json(FETCH_BODY));
    const urls = new Array<string>(100_000_000);
    urls[Symbol.iterator] = () => {
      throw new Error("the array was read");
    };
    await expect(client.fetch(urls)).rejects.toMatchObject({
      name: "KeenableInvalidRequestError",
      message: expect.stringContaining("got 100000000"),
      param: "urls",
    });
    expect(seen).toHaveLength(0);
  });

  it("posts the URLs and only the options set", async () => {
    const { client, seen } = mockClient(() => json(FETCH_BODY));
    await client.fetch(["https://example.com"], {
      maxChars: 500,
      prompt: "List the prices",
      schema: { type: "object" },
      links: 5,
      images: 2,
      maxAgeHours: 0,
    });
    await client.fetch("https://example.com", { prompt: "" });

    expect(seen[0]?.url).toBe("https://api.keenable.ai/v1/fetch/public");
    expect(seen[0]?.init.method).toBe("POST");
    expect(JSON.parse(String(seen[0]?.init.body))).toEqual({
      urls: ["https://example.com"],
      content: {
        max_chars: 500,
        prompt: "List the prices",
        schema: { type: "object" },
        links: 5,
        images: 2,
      },
      retrieval: { max_age_hours: 0 },
    });
    expect(JSON.parse(String(seen[1]?.init.body))).toEqual({ urls: ["https://example.com"] });
  });

  it("parses a page and a failed URL", async () => {
    const failed = {
      url: "https://e.com/x",
      error: { status: 404, error: "Not found", code: "page_not_found" },
    };
    const { client } = mockClient(() => json({ results: [PAGE_BODY, failed] }));
    const [page, missing] = (await client.fetch(["https://example.com", "https://e.com/x"]))
      .results;

    expect(page?.title).toBe("Example Domain");
    expect(page?.error).toBeUndefined();
    expect(missing?.url).toBe("https://e.com/x");
    expect(missing?.error).toMatchObject({ status: 404, code: "page_not_found" });
  });

  it("parses the cost and balance in usage", async () => {
    const billed = {
      ...PAGE_BODY,
      usage: {
        sku: "fetch",
        amount: 1,
        credits: 1,
        paid: true,
        cost: { amount: 0.004, amount_decimal: "0.004", currency: "usd" },
        balance: { amount: 47.992, amount_decimal: "47.992", currency: "usd" },
      },
    };
    const { client } = mockClient(() => json({ results: [billed] }));
    const [page] = (await client.fetch("https://example.com")).results;

    expect(page?.usage?.cost).toEqual({ amount: 0.004, amountDecimal: "0.004", currency: "usd" });
    expect(page?.usage?.balance).toEqual({ amount: 47.992, amountDecimal: "47.992", currency: "usd" });
  });

  it("normalizes a fetched page's usage field by field", async () => {
    const billed = {
      ...PAGE_BODY,
      usage: {
        sku: 5,
        amount: "1",
        credits: "1",
        paid: "yes",
        credits_remaining: "10",
      },
    };
    const { client } = mockClient(() => json({ results: [billed] }));
    const [page] = (await client.fetch("https://example.com")).results;

    expect(page?.usage).toEqual({
      sku: "",
      amount: 0,
      credits: 0,
      paid: false,
    });
  });

  it("renders a citable block like search results do", async () => {
    const { client } = mockClient(() => json(FETCH_BODY));
    const [page] = (await client.fetch("https://example.com")).results;
    if (!page) throw new Error("no page");

    expect(page.toContext().startsWith("[1] Example Domain (https://example.com/)")).toBe(
      true,
    );
    expect(page.toContext()).toContain("This domain is for use in examples.");
    // One document, so an oversized page is cut rather than dropped entirely.
    expect(page.toContext({ maxChars: 60 }).startsWith("[1] Example Domain")).toBe(true);
  });

  it.each([
    "http://localhost:8080/admin",
    "http://127.0.0.1/",
    "https://169.254.169.254/latest/meta-data/",
    "https://10.0.0.5/",
    "https://192.168.1.1/",
    "file:///etc/passwd",
    "https://metadata.google.internal/",
    // A trailing dot resolves to the same host without matching it as a
    // string, and IPv4-mapped IPv6 reaches the same address as the bare v4
    // form. Both are ways past a naive blocklist.
    "https://localhost./",
    "https://metadata.google.internal./",
    "https://[::ffff:169.254.169.254]/latest/meta-data/",
    "https://[::ffff:127.0.0.1]/",
    "https://[::ffff:10.0.0.1]/",
    "https://[0:0:0:0:0:ffff:169.254.169.254]/",
  ])("refuses the internal target %s before sending", async (url) => {
    const { client, seen } = mockClient(() => json(FETCH_BODY));
    await expect(client.fetch(url)).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    expect(seen).toEqual([]);
  });
});

describe("deadline", () => {
  it("applies the timeout to a body that arrives after the headers", async () => {
    const { client } = mockClient(
      (_url, init) => slowJson(SEARCH_BODY, 100, init.signal),
      { timeoutMs: 10 },
    );
    const error = await client.search("q").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(KeenableConnectionError);
    expect((error as KeenableConnectionError).message).toContain("10 ms");
  });

  it("honours a caller abort that fires after the headers", async () => {
    const { client } = mockClient((_url, init) => slowJson(FETCH_BODY, 100, init.signal));
    const caller = new AbortController();
    setTimeout(() => caller.abort(), 5);
    const error = await client
      .fetch("https://example.com/", { signal: caller.signal })
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(DOMException);
    expect((error as DOMException).name).toBe("AbortError");
  });

  it("returns a slow body that lands inside the deadline", async () => {
    const { client } = mockClient(
      (_url, init) => slowJson(SEARCH_BODY, 5, init.signal),
      { timeoutMs: 1000 },
    );
    const response = await client.search("q");
    expect(response.results).toHaveLength(2);
  });
});

describe("errors", () => {
  it("maps 429 and 401 and carries the API message", async () => {
    const rateLimited = mockClient(() => json({ message: "hourly cap reached" }, 429));
    const error = await rateLimited.client.search("q").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(KeenableRateLimitError);
    expect((error as KeenableRateLimitError).statusCode).toBe(429);
    expect((error as KeenableRateLimitError).message).toContain("hourly cap reached");

    const unauthorized = mockClient(() => json({ error: "bad key" }, 401));
    await expect(unauthorized.client.search("q")).rejects.toBeInstanceOf(
      KeenableAuthError,
    );
  });

  it("rejects a non-https base URL", () => {
    expect(() => new Keenable({ baseUrl: "ftp://api.keenable.ai" })).toThrow(
      KeenableInvalidRequestError,
    );
    expect(() => new Keenable({ baseUrl: "http://api.keenable.ai" })).toThrow(
      KeenableInvalidRequestError,
    );
    // Plain http is allowed against localhost for local development.
    expect(() => new Keenable({ baseUrl: "http://localhost:8000" })).not.toThrow();
  });
});

describe("tool formats", () => {
  it("ANTHROPIC_TOOLS is TOOLS in the Messages shape", () => {
    expect(ANTHROPIC_TOOLS).toEqual(
      TOOLS.map((t) => ({
        name: t.function.name,
        description: t.function.description,
        input_schema: t.function.parameters,
      })),
    );
    expect(ANTHROPIC_TOOLS.map((t) => t.name)).toEqual(["keenable_search", "keenable_fetch"]);
    for (const tool of ANTHROPIC_TOOLS) {
      expect(Object.keys(tool).sort()).toEqual(["description", "input_schema", "name"]);
      expect(tool.input_schema.type).toBe("object");
    }
  });

  it("fits the provider SDKs' tool types without a cast", () => {
    // The fields @anthropic-ai/sdk's Tool and @google/genai's interactions
    // Function tool require; tsc --noEmit fails if the exports stop fitting.
    type AnthropicTool = {
      name: string;
      description?: string;
      input_schema: {
        type: "object";
        properties?: unknown;
        required?: string[] | null;
        [key: string]: unknown;
      };
    };
    type GeminiFunctionTool = {
      type: "function";
      name?: string;
      description?: string;
      parameters?: unknown;
    };
    expectTypeOf(ANTHROPIC_TOOLS).toExtend<AnthropicTool[]>();
    expectTypeOf(GEMINI_TOOLS).toExtend<GeminiFunctionTool[]>();
  });

  it("each tool format has its own schemas", () => {
    const search = TOOLS[0]!.function.parameters as Record<string, unknown>;
    const anthropic = ANTHROPIC_TOOLS[0]!.input_schema;
    const gemini = GEMINI_TOOLS[0]!.parameters;
    expect(anthropic).not.toBe(search);
    expect(gemini).not.toBe(search);
    expect(gemini).not.toBe(anthropic);
    expect(anthropic.properties).not.toBe(search.properties);
    expect(gemini.properties).not.toBe(search.properties);
    expect(anthropic.required).not.toBe(search.required);
  });

  it("GEMINI_TOOLS is TOOLS in the Interactions shape", () => {
    expect(GEMINI_TOOLS).toEqual(
      TOOLS.map((t) => ({
        type: "function",
        name: t.function.name,
        description: t.function.description,
        parameters: t.function.parameters,
      })),
    );
    expect(GEMINI_TOOLS.map((t) => t.name)).toEqual(["keenable_search", "keenable_fetch"]);
    for (const tool of GEMINI_TOOLS) {
      expect(Object.keys(tool).sort()).toEqual(["description", "name", "parameters", "type"]);
    }
  });

  it("runToolCall takes Anthropic and Gemini calls as they come", async () => {
    const { client, seen } = mockClient(routed);
    // Provider SDKs type a tool_use block's input as unknown; it passes without a cast.
    const toolUse: { name: string; input: unknown } = {
      name: "keenable_search",
      input: { query: "wafer scale", site: "cerebras.ai" },
    };
    const searched = await runToolCall(client, toolUse.name, toolUse.input);
    expect(searched.startsWith("[1] How Cerebras works")).toBe(true);
    expect(JSON.parse(String(seen[0]?.init.body)).site).toBe("cerebras.ai");

    const functionCall = { name: "keenable_fetch", arguments: { urls: ["https://example.com"] } };
    const fetched = await runToolCall(client, functionCall.name, functionCall.arguments);
    expect(fetched.startsWith("[1] Example Domain (https://example.com/)")).toBe(true);

    for (const bad of [undefined, null, 7, ["q"]]) {
      await expect(runToolCall(client, "keenable_search", bad)).rejects.toBeInstanceOf(
        KeenableInvalidRequestError,
      );
    }
  });
});

describe("runToolCall", () => {
  it("dispatches search and fetch, and rejects unknown tools", async () => {
    const { client, seen } = mockClient(routed);

    const searched = await runToolCall(
      client,
      "keenable_search",
      '{"query": "wafer scale", "site": "cerebras.ai"}',
    );
    expect(searched.startsWith("[1] How Cerebras works")).toBe(true);
    expect(JSON.parse(String(seen[0]?.init.body)).site).toBe("cerebras.ai");

    const fetched = await runToolCall(client, "keenable_fetch", {
      urls: ["https://example.com"],
    });
    // Both tools render the same citable shape, so a model can cite either.
    expect(fetched.startsWith("[1] Example Domain (https://example.com/)")).toBe(true);

    await expect(runToolCall(client, "keenable_search", "not json")).rejects.toBeInstanceOf(
      KeenableInvalidRequestError,
    );
    await expect(runToolCall(client, "nope", "{}")).rejects.toBeInstanceOf(
      KeenableInvalidRequestError,
    );
    const noUrls = runToolCall(client, "keenable_fetch", { url: "https://example.com" });
    await expect(noUrls).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    await expect(noUrls).rejects.toThrow("'urls'");
  });

  it("fetches several URLs in one tool call and keeps a failed one as a block", async () => {
    const failed = { url: "https://e.com/x", error: { status: 404, error: "Not found" } };
    const { client, seen } = mockClient(() => json({ results: [PAGE_BODY, failed] }));
    const out = await runToolCall(client, "keenable_fetch", {
      urls: ["https://example.com", "https://e.com/x"],
      max_chars: 500,
      prompt: "Who runs it?",
      max_age_hours: 0,
    });
    expect(JSON.parse(String(seen[0]?.init.body))).toEqual({
      urls: ["https://example.com", "https://e.com/x"],
      content: { max_chars: 500, prompt: "Who runs it?" },
      retrieval: { max_age_hours: 0 },
    });
    expect(out.startsWith("[1] Example Domain (https://example.com/)")).toBe(true);
    expect(out.endsWith("\n\n[2] https://e.com/x - failed: Not found (status: 404)")).toBe(true);
  });

  it("passes the caller's signal to search and fetch", async () => {
    const { client } = mockClient((_url, init) => slowJson(FETCH_BODY, 100, init.signal));
    for (const [name, args] of [
      ["keenable_search", { query: "q" }],
      ["keenable_fetch", { urls: ["https://example.com"] }],
    ] as const) {
      const caller = new AbortController();
      setTimeout(() => caller.abort(new Error("stopped")), 5);
      // Bug: runToolCall took no options, so a host's Stop could not reach the request.
      await expect(
        runToolCall(client, name, args, { signal: caller.signal, maxRetries: 0 }),
      ).rejects.toThrow();
    }
  });

  it("sends nothing when the signal is already aborted", async () => {
    const { client, seen } = mockClient(routed);
    const caller = new AbortController();
    caller.abort(new Error("gone"));
    await expect(
      runToolCall(client, "keenable_fetch", { urls: ["https://example.com"] }, { signal: caller.signal }),
    ).rejects.toThrow("gone");
    expect(seen).toHaveLength(0);
  });

  it("reads transport settings from an options instance's getters, and nothing else", async () => {
    const caller = new AbortController();
    caller.abort(new Error("gone"));
    class Settings {
      get signal(): AbortSignal {
        return caller.signal;
      }
    }
    const { client, seen } = mockClient(routed);
    for (const [name, args] of [
      ["keenable_search", { query: "q" }],
      ["keenable_fetch", { urls: ["https://example.com"] }],
    ] as const) {
      // Bug: a spread dropped the inherited signal, and the request was sent.
      await expect(runToolCall(client, name, args, new Settings())).rejects.toThrow("gone");
    }
    expect(seen).toHaveLength(0);

    // A host's shared settings may carry other fields: only the model's arguments shape the call.
    const shared = { timeoutMs: 5_000, prompt: "host prompt", site: "host.example" } as ToolCallOptions;
    await runToolCall(client, "keenable_fetch", { urls: ["https://example.com"] }, shared);
    await runToolCall(client, "keenable_search", { query: "q" }, shared);
    expect(JSON.parse(String(seen[0]?.init.body))).toEqual({ urls: ["https://example.com"] });
    expect(JSON.parse(String(seen[1]?.init.body)).site).toBeUndefined();
  });

  it("keeps its own copy of the URL list while the fetch is out", async () => {
    const urls = ["https://example.com", "https://e.com/x"];
    const failed = { url: "https://e.com/x", error: { status: 404, error: "Not found" } };
    const { client } = mockClient(() => {
      urls.length = 0;
      return json({ results: [PAGE_BODY, failed] });
    });
    const out = await runToolCall(client, "keenable_fetch", { urls }, { allowUrl: () => true });
    expect(out.startsWith("[1] Example Domain (https://example.com/)")).toBe(true);
    expect(out).toContain("[2] https://e.com/x - failed: Not found (status: 404)");
  });

  it("checks the whole list before the policy, so a refused entry hides no mistake", async () => {
    const { client, seen } = mockClient(routed);
    const asked: string[] = [];
    const allowUrl = (url: string): boolean => (asked.push(url), url === "https://example.com");
    await expect(
      runToolCall(client, "keenable_fetch", { urls: ["https://example.com", "https://e.com/\u0001"] }, { allowUrl }),
    ).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    const many = Array.from({ length: 11 }, (_, i) => `https://e.com/${i}`);
    await expect(runToolCall(client, "keenable_fetch", { urls: many }, { allowUrl })).rejects.toThrow(
      "at most 10 URLs without an API key",
    );
    expect(asked).toEqual([]);
    expect(seen).toHaveLength(0);
  });

  it("tells a missing result apart from a refused URL", async () => {
    const { client } = mockClient(() => json({ results: [PAGE_BODY] }));
    const out = await runToolCall(
      client,
      "keenable_fetch",
      { urls: ["https://example.com", "https://e.com/x", "https://e.com/y"] },
      { allowUrl: (url) => url !== "https://e.com/y" },
    );
    expect(out).toContain(
      "\n\n[2] https://e.com/x - failed: the Keenable API returned no result for the URL\n\n",
    );
    expect(out).toMatch(/\n\n\[3\] https:\/\/e\.com\/y - failed: .*code: url_not_allowed/);
  });

  it("decides a URL query's policy check from the exclude_domains list it sends", async () => {
    const query = "https://evil.example/x";
    for (const [excludeDomains, sentList, askedFor] of [
      [new Set(["a.com"]), ["a.com"], []],
      [new Set(), [], [query]],
      [[], [], [query]],
    ] as const) {
      const { client, seen } = mockClient(() => json(SEARCH_BODY));
      const asked: string[] = [];
      await runToolCall(
        client,
        "keenable_search",
        { query, exclude_domains: excludeDomains },
        { allowUrl: (url) => (asked.push(url), true) },
      );
      expect(asked).toEqual(askedFor);
      expect(seen).toHaveLength(1);
      expect(JSON.parse(String(seen[0]?.init.body)).exclude_domains).toEqual(sentList);
    }
  });

  it("renders a failed page whose code is not a string", async () => {
    const { client } = mockClient(() =>
      json({ results: [{ url: "https://e.com/x", error: { status: 503, error: "Unavailable", code: 42 } }] }),
    );
    const error = await runToolCall(client, "keenable_fetch", { urls: ["https://e.com/x"] }).catch(
      (e: unknown) => e,
    );
    const result = JSON.parse(toolErrorResult(error)) as Record<string, unknown>;
    expect(result.status).toBe(503);
    expect(result.retryable).toBe(true);
    expect(typeof result.error).toBe("string");
  });

  it.each([
    [402, { amount_usd: "50", period: "month" }, { period: "month" }],
    [402, { amount_usd: 50, resets_at: "https://pay.example.com" }, { amount_usd: 50 }],
    [402, "50", undefined],
    [404, { amount_usd: 50, period: "month" }, undefined],
  ])("reads the spend limit of a page that failed with %i by type", async (status, spend_limit, want) => {
    const { client } = mockClient(() => json({ results: [{ url: "https://e.com/x", error: { status, error: "e", spend_limit } }] }));
    const page = (await client.fetch("https://e.com/x")).results[0];
    expect(page?.error?.spend_limit).toEqual(want);
    expect(page?.raw.error).toMatchObject({ spend_limit });
  });

  it.each([
    [Number.NaN, { period: "month" }],
    [Number.POSITIVE_INFINITY, { period: "month" }],
    [-5, { period: "month" }],
    [50, { amount_usd: 50, period: "month" }],
  ])("leaves out a spend limit of %s that a caller put on an error when JSON or a limit cannot hold it", (amountUsd, want) => {
    const error = new KeenableAPIError("m", 402, undefined, {
      code: "api_key_spend_limit_reached",
      spendLimit: { amountUsd, period: "month" },
    });
    expect(JSON.parse(toolErrorResult(error))).toMatchObject({ error: "api_key_spend_limit_reached", spend_limit: want });
    expect(JSON.parse(toolErrorResult(error)).spend_limit).toEqual(want);
  });

  it("renders any error as a tool result for the model", () => {
    expect(JSON.parse(toolErrorResult(new KeenableTimeoutError("no answer within 30s")))).toEqual({
      error: "timeout",
      message: "no answer within 30s",
      retryable: true,
    });
    expect(JSON.parse(toolErrorResult(new Error("boom")))).toEqual({ error: "tool_error", message: "boom" });
    expect(JSON.parse(toolErrorResult("plain"))).toEqual({ error: "tool_error", message: "plain" });
  });

  it.each([
    [402, "2027-01-15T00:00:00Z", true],
    [402, "https://pay.example.com", false],
    [402, "2027-02-29T00:00:00Z", false],
    [429, "2027-01-15T00:00:00Z", false],
  ])("checks renewsAt of an error a caller built: %i %s", (status, renewsAt, kept) => {
    const text = toolErrorResult(new KeenableAPIError("m", status, undefined, { renewsAt }));
    expect((JSON.parse(text) as Record<string, unknown>).renews_at).toBe(kept ? renewsAt : undefined);
    expect(text.includes(renewsAt)).toBe(kept);
  });

  it("names urls for a target the fetch tool refuses", async () => {
    const { client, seen } = mockClient(routed);
    const direct = await client.fetch(["ftp://example.com"]).catch((e: unknown) => e);
    expect(direct).toBeInstanceOf(KeenableInvalidRequestError);
    expect((direct as KeenableInvalidRequestError).param).toBe("url");
    const tool = await runToolCall(client, "keenable_fetch", { urls: ["ftp://example.com"] }).catch(
      (e: unknown) => e,
    );
    expect(tool).toBeInstanceOf(KeenableInvalidRequestError);
    expect((tool as KeenableInvalidRequestError).param).toBe("urls");
    expect((tool as Error).message).toBe((direct as Error).message);
    expect(seen).toHaveLength(0);
  });

  it("raises a failed page with a non-string code as the API error", async () => {
    const failed = { url: "https://e.com/x", error: { status: 403, error: "Blocked", code: 403 } };
    const { client } = mockClient(() => json({ results: [failed] }));
    const error = await runToolCall(client, "keenable_fetch", { urls: ["https://e.com/x"] }).catch(
      (e: unknown) => e,
    );
    expect(error).toBeInstanceOf(KeenableAPIError);
    expect((error as KeenableAPIError).docsUrl).toBeUndefined();
  });

  it("names the fetch option when it is not a function", () => {
    const error = (() => {
      try {
        return new Keenable({ fetch: 42 as unknown as typeof fetch });
      } catch (e) {
        return e;
      }
    })();
    expect(error).toBeInstanceOf(KeenableInvalidRequestError);
    expect((error as KeenableInvalidRequestError).param).toBe("fetch");
  });

  it("names the filter whose value JSON would drop", async () => {
    const { client, seen } = mockClient(routed);
    const error = await client.search("q", { maxResults: NaN }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(KeenableInvalidRequestError);
    expect((error as KeenableInvalidRequestError).param).toBe("max_results");
    expect(seen).toHaveLength(0);
  });

  it("lets the fetch tool's max_age_hours be -1", () => {
    const prop = (FETCH_TOOL.function.parameters.properties as Record<string, Record<string, unknown>>)
      .max_age_hours;
    expect(prop?.minimum).toBe(-1);
    expect(String(prop?.description)).toContain("-1 reads only the stored copy");
  });

  // A caller catching KeenableError should never see a raw TypeError.
  it.each([123, null, [], true])(
    "rejects %s arguments inside the error contract",
    async (arguments_) => {
      const { client } = mockClient(routed);
      await expect(
        runToolCall(client, "keenable_search", arguments_ as never),
      ).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    },
  );

  it("offers site and exclude_domains in the search tool schema", () => {
    const properties = SEARCH_TOOL.function.parameters.properties as Record<
      string,
      { type: string; items?: unknown; description: string }
    >;
    expect(properties.exclude_domains).toMatchObject({
      type: "array",
      items: { type: "string" },
    });
    expect(properties.site?.type).toBe("string");
  });

  it("offers disable_cards in the search tool schema as a boolean", () => {
    const properties = SEARCH_TOOL.function.parameters.properties as Record<
      string,
      { type: string; description: string }
    >;
    expect(properties.disable_cards?.type).toBe("boolean");
    expect(properties.disable_cards?.description).toContain("cards");
  });

  it("offers objective in the search tool schema as a string", () => {
    const properties = SEARCH_TOOL.function.parameters.properties as Record<
      string,
      { type: string; description: string }
    >;
    expect(properties.objective?.type).toBe("string");
    expect(properties.objective?.description).toBe(CANONICAL_OBJECTIVE_DESCRIPTION);
  });

  it("sends disableCards only as true", async () => {
    const { client, seen } = mockClient(routed);
    await client.search("q", { disableCards: true });
    await client.search("q", { disableCards: false });
    await client.search("q", { mode: "realtime", disableCards: true });
    const [on, off, realtime] = seen.map((r) => JSON.parse(String(r.init.body)));
    expect(on).toEqual({ query: "q", disable_cards: true });
    expect(off).toEqual({ query: "q" });
    expect(realtime).toEqual({ query: "q", mode: "realtime", disable_cards: true });
  });

  it.each([["true"], [1], [0], ["false"], [[true]], [1n]])(
    "rejects disableCards %s before sending",
    async (value) => {
      const { client, seen } = mockClient(routed);
      await expect(
        client.search("q", { disableCards: value as unknown as boolean }),
      ).rejects.toThrow(/disableCards/);
      expect(seen).toHaveLength(0);
    },
  );

  it("offers moderation in the search tool schema as an enum", () => {
    const properties = SEARCH_TOOL.function.parameters.properties as Record<
      string,
      { type: string; enum?: string[]; description: string }
    >;
    expect(properties.moderation?.type).toBe("string");
    expect(properties.moderation?.enum).toEqual(["moderate", "strict"]);
    expect(properties.moderation?.description).toContain("no moderation");
  });

  it("sends moderation only when it is set", async () => {
    const { client, seen } = mockClient(routed);
    await client.search("q", { moderation: "strict" });
    await client.search("q", { mode: "realtime", moderation: "moderate" });
    await client.search("q", { moderation: undefined });
    const [strict, realtime, unset] = seen.map((r) => JSON.parse(String(r.init.body)));
    expect(strict).toEqual({ query: "q", moderation: "strict" });
    expect(realtime).toEqual({ query: "q", mode: "realtime", moderation: "moderate" });
    expect(unset).toEqual({ query: "q" });
  });

  it("passes a tool call's moderation", async () => {
    const { client, seen } = mockClient(routed);
    await runToolCall(client, "keenable_search", { query: "q", moderation: "moderate" });
    expect(JSON.parse(String(seen[0]?.init.body)).moderation).toBe("moderate");
  });

  it("parses the response's warnings", async () => {
    const warning = {
      code: "deprecated_parameter",
      path: "/safety_mode",
      message: "safety_mode is deprecated. Use moderation.",
    };
    const { client } = mockClient(() => json({ query: "q", results: [], warnings: [warning] }));
    const response = await client.search("q");
    expect(response.warnings).toEqual([warning]);
  });

  it("leaves warnings empty when the API sent none", async () => {
    const { client } = mockClient(() => json(SEARCH_BODY));
    expect((await client.search("q")).warnings).toEqual([]);
  });

  it("forwards only the filters the schema offers the model", async () => {
    const { client, seen } = mockClient(routed);
    await runToolCall(client, "keenable_search", {
      query: "q",
      site: "cerebras.ai",
      acquired_after: "2026-01-01",
    });

    const payload = JSON.parse(String(seen[0]?.init.body));
    expect(payload.site).toBe("cerebras.ai");
    // acquired_after is a real client filter but is not in the tool schema, so
    // a model cannot reach past the subset it was offered.
    expect(payload.acquired_after).toBeUndefined();
  });
});

describe("billing", () => {
  it("retries like any GET and sends the call's headers with the key", async () => {
    let n = 0;
    const { client, seen } = mockClient(
      () => (n++ === 0 ? json({ error: "busy", retry_after_seconds: 0 }, 503) : json({ prices: [], account: null })),
      { apiKey: "sk-test" },
    );
    const billing = await client.billing({ maxRetries: 1, headers: { "X-Trace": "t" } });
    expect(billing.prices).toEqual([]);
    expect(billing.account).toBeNull();
    expect(seen.map((s) => new URL(s.url).pathname)).toEqual(["/v1/billing", "/v1/billing"]);
    const headers = new Headers(seen[1]?.init.headers);
    expect(headers.get("X-Trace")).toBe("t");
    expect(headers.get("X-API-Key")).toBe("sk-test");
  });
});

describe("identity", () => {
  it("reads the key's owner from GET /v1/auth/user, retrying like any GET", async () => {
    let n = 0;
    const { client, seen } = mockClient(
      () =>
        n++ === 0
          ? json({ error: "busy", retry_after_seconds: 0 }, 503)
          : json({
              user_id: "u1",
              email: "ada@example.com",
              display_name: null,
              org_id: "o1",
              org_name: "Analytical Engines",
            }),
      { apiKey: "sk-test" },
    );
    const identity = await client.identity({ maxRetries: 1, headers: { "X-Trace": "t" } });
    expect(identity).toMatchObject({
      userId: "u1",
      email: "ada@example.com",
      displayName: null,
      orgId: "o1",
      orgName: "Analytical Engines",
    });
    expect(seen.map((s) => new URL(s.url).pathname)).toEqual(["/v1/auth/user", "/v1/auth/user"]);
    expect(seen[1]?.init.method).toBe("GET");
    const headers = new Headers(seen[1]?.init.headers);
    expect(headers.get("X-Trace")).toBe("t");
    expect(headers.get("X-API-Key")).toBe("sk-test");
  });

  it("sends nothing without a key", async () => {
    const { client, seen } = mockClient(() => json({}), { apiKey: "" });
    const error = await client.identity().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(KeenableAuthError);
    expect((error as KeenableAuthError).code).toBe("missing_api_key");
    expect((error as Error).message).toContain("identity() needs an API key");
    expect(seen).toHaveLength(0);
  });
});

describe("VERSION", () => {
  it("is exported as a non-empty string", () => {
    expect(typeof VERSION).toBe("string");
    expect(VERSION.length).toBeGreaterThan(0);
  });
});
