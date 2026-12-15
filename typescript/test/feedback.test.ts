import { afterEach, describe, expect, expectTypeOf, it, vi } from "vitest";

import { Keenable, KeenableAuthError, KeenableInvalidRequestError } from "../src/index.js";
import type { FeedbackResultLabel, FeedbackTarget, KeenableOptions } from "../src/index.js";

const SEARCH_ID = "0193d0aa-5b21-7c3e-9f10-aa11bb22cc33";
const FB_ID = "fb_0123456789abcdef0123456789abcdef";

function mockClient(handler: (url: string) => Response, options: KeenableOptions = {}) {
  const seen: Array<{ url: string; init: RequestInit }> = [];
  const fetch: typeof globalThis.fetch = async (input, init = {}) => {
    const url = String(input);
    seen.push({ url, init });
    return handler(url);
  };
  return { client: new Keenable({ maxRetries: 0, ...options, fetch }), seen };
}

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });

const accepted = () => json({ id: FB_ID }, 202);

function sentBody(init: RequestInit | undefined): unknown {
  return JSON.parse(String(init?.body));
}

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("feedback", () => {
  it("posts the body and resolves to the id", async () => {
    const { client, seen } = mockClient(accepted, { apiKey: "sk-test" });
    const id = await client.feedback({ type: "search", id: SEARCH_ID }, "negative", {
      results: [
        { id: `${SEARCH_ID}.1`, rating: "negative" },
        { id: `${SEARCH_ID}.3`, rating: "positive" },
      ],
      comment: "#1 is from 2025.",
    });
    expect(id).toBe(FB_ID);
    expect(seen).toHaveLength(1);
    expect(new URL(seen[0]!.url).pathname).toBe("/v1/feedback");
    expect(seen[0]!.init.method).toBe("POST");
    const headers = new Headers(seen[0]!.init.headers);
    expect(headers.get("X-API-Key")).toBe("sk-test");
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(sentBody(seen[0]!.init)).toEqual({
      target: { type: "search", id: SEARCH_ID },
      rating: "negative",
      results: [
        { id: `${SEARCH_ID}.1`, rating: "negative" },
        { id: `${SEARCH_ID}.3`, rating: "positive" },
      ],
      comment: "#1 is from 2025.",
    });
  });

  it("leaves unset, null and empty fields out, keyless on the same path", async () => {
    vi.stubEnv("KEENABLE_API_KEY", "");
    const { client, seen } = mockClient(accepted);
    await client.feedback({ type: "session", id: "run-42" }, "positive");
    await client.feedback({ type: "session", id: "run-42" }, "positive", { results: [], comment: "" });
    await client.feedback({ type: "session", id: "run-42" }, "positive", { results: null, comment: null });
    for (const { url, init } of seen) {
      expect(new URL(url).pathname).toBe("/v1/feedback");
      expect(new Headers(init.headers).get("X-API-Key")).toBeNull();
      expect(sentBody(init)).toEqual({ target: { type: "session", id: "run-42" }, rating: "positive" });
    }
  });

  it("sends enum values it does not know", async () => {
    const { client, seen } = mockClient(accepted, { apiKey: "k" });
    await client.feedback({ type: "bookmark", id: "bk_1" }, "mixed", {
      results: [{ id: "bk_1.2", rating: "neutral" }],
    });
    expect(sentBody(seen[0]!.init)).toEqual({
      target: { type: "bookmark", id: "bk_1" },
      rating: "mixed",
      results: [{ id: "bk_1.2", rating: "neutral" }],
    });
  });

  it("resolves to an empty string when the body has no id", async () => {
    const { client } = mockClient(() => json({ id: 7 }, 202), { apiKey: "k" });
    await expect(client.feedback({ type: "monitor", id: "mon_1" }, "positive")).resolves.toBe("");
  });

  it("refuses arguments it cannot send, before sending", async () => {
    const { client, seen } = mockClient(accepted, { apiKey: "k" });
    const bad: unknown[] = ["search", null];
    for (const target of bad) {
      await expect(client.feedback(target as FeedbackTarget, "negative")).rejects.toBeInstanceOf(
        KeenableInvalidRequestError,
      );
    }
    const target: FeedbackTarget = { type: "search", id: SEARCH_ID };
    await expect(
      client.feedback(target, "negative", { results: "1:-" as unknown as FeedbackResultLabel[] }),
    ).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    await expect(
      client.feedback(target, "negative", { results: [{ id: Number.NaN as unknown as string, rating: "negative" }] }),
    ).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    expect(seen).toHaveLength(0);
  });

  it("retries a retryable 503 and raises the ZDR refusal", async () => {
    let n = 0;
    const { client, seen } = mockClient(
      () =>
        n++ === 0
          ? json({ code: "feedback_unavailable", retryable: true, retry_after_seconds: 0 }, 503)
          : accepted(),
      { apiKey: "k" },
    );
    await expect(
      client.feedback({ type: "fetch", id: SEARCH_ID }, "positive", { maxRetries: 1 }),
    ).resolves.toBe(FB_ID);
    expect(seen).toHaveLength(2);

    const zdr = mockClient(
      () =>
        json(
          {
            error: "This organization does not store content.",
            code: "feedback_zdr_unsupported",
            type: "permission_error",
          },
          403,
        ),
      { apiKey: "k" },
    ).client;
    const error = await zdr.feedback({ type: "search", id: SEARCH_ID }, "negative").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(KeenableAuthError);
    expect((error as KeenableAuthError).code).toBe("feedback_zdr_unsupported");
  });

  it("types the enums but accepts any string", () => {
    expectTypeOf<FeedbackTarget["type"]>().toMatchTypeOf<string>();
    expectTypeOf<"search">().toMatchTypeOf<FeedbackTarget["type"]>();
    expectTypeOf<"bookmark">().toMatchTypeOf<FeedbackTarget["type"]>();
    expectTypeOf<Keenable["feedback"]>().returns.resolves.toEqualTypeOf<string>();
  });
});

describe("ids to rate", () => {
  it("search and fetch carry id from the body or the header", async () => {
    const { client } = mockClient(
      (url) =>
        url.includes("/v1/search")
          ? json({ query: "q", results: [], id: SEARCH_ID })
          : json({ results: [] }, 200, { "X-Request-Id": "fetch-id" }),
      { apiKey: "k" },
    );
    expect((await client.search("q")).id).toBe(SEARCH_ID);
    expect((await client.fetch("https://example.com/")).id).toBe("fetch-id");
  });

  it("each search result and fetched page has an id", async () => {
    const { client } = mockClient(
      (url) =>
        url.includes("/v1/search")
          ? json({
              id: SEARCH_ID,
              results: [{ id: `${SEARCH_ID}.1`, title: "a" }, "skipped", { title: "c" }, { id: " ", title: "d" }],
            })
          : json({ results: [{ content: "a" }, { id: "own", content: "b" }] }, 200, { "X-Request-Id": "fetch-id" }),
      { apiKey: "k" },
    );
    expect((await client.search("q")).results.map((r) => r.id)).toEqual([
      `${SEARCH_ID}.1`,
      `${SEARCH_ID}.3`,
      `${SEARCH_ID}.4`,
    ]);
    const pages = (await client.fetch(["https://a.example/", "https://b.example/"])).results;
    expect(pages.map((p) => p.id)).toEqual(["fetch-id.1", "own"]);
  });

  it("results have no id when the response has none", async () => {
    const { client } = mockClient(() => json({ results: [{ title: "a", content: "c" }] }), { apiKey: "k" });
    expect((await client.search("q")).results[0]?.id).toBeUndefined();
    expect((await client.fetch("https://a.example/")).results[0]?.id).toBeUndefined();
  });
});
