import { afterEach, describe, expect, expectTypeOf, it, vi } from "vitest";

import { Keenable, KeenableAuthError, KeenableInvalidRequestError } from "../src/index.js";
import type { FeedbackResultLabel, FeedbackTarget, KeenableOptions } from "../src/index.js";

const SEARCH_ID = "srh_pawn-sip-vector-sad-agua-bower-low-kou";
const FB_ID = "fbk_lake-mint-oval-rose-tide-pulp-fern-dusk";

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
    const notJson: unknown[] = [() => "late", Symbol("s")];
    for (const comment of notJson) {
      await expect(
        client.feedback(target, "negative", { comment: comment as string }),
      ).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    }
    await expect(
      client.feedback({ type: "search", id: undefined as unknown as string }, "negative"),
    ).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    const throwing = {
      type: "search",
      get id(): string {
        throw new Error("no id yet");
      },
    };
    await expect(client.feedback(throwing, "negative")).rejects.toBeInstanceOf(
      KeenableInvalidRequestError,
    );
    await expect(
      client.feedback(target, "negative", { results: [throwing as unknown as FeedbackResultLabel] }),
    ).rejects.toBeInstanceOf(KeenableInvalidRequestError);
    expect(seen).toHaveLength(0);
  });

  it("names the argument a refusal is about", async () => {
    const { client, seen } = mockClient(accepted, { apiKey: "k" });
    const target: FeedbackTarget = { type: "search", id: SEARCH_ID };
    const cases: [() => Promise<string>, string][] = [
      [() => client.feedback("search" as unknown as FeedbackTarget, "negative"), "target"],
      [() => client.feedback(target, "negative", { results: "1:-" as unknown as FeedbackResultLabel[] }), "results"],
      [() => client.feedback(target, "negative", { results: ["1:-" as unknown as FeedbackResultLabel] }), "results"],
    ];
    for (const [call, param] of cases) {
      const err = await call().catch((e: unknown) => e);
      expect(err).toBeInstanceOf(KeenableInvalidRequestError);
      expect((err as KeenableInvalidRequestError).code).toBe("invalid_request");
      expect((err as KeenableInvalidRequestError).param).toBe(param);
    }
    expect(seen).toHaveLength(0);
  });

  it("reads each result once, so the label checked is the label sent", async () => {
    const { client, seen } = mockClient(accepted, { apiKey: "k" });
    let reads = 0;
    const shifting: unknown[] = [];
    Object.defineProperty(shifting, 0, {
      enumerable: true,
      get: () => (reads++ === 0 ? { id: "x.1", rating: "negative" } : ["not", "a", "label"]),
    });
    Object.defineProperty(shifting, "length", { value: 1 });
    await client.feedback({ type: "search", id: "x" }, "negative", {
      results: shifting as FeedbackResultLabel[],
    });
    expect(reads).toBe(1);
    expect(sentBody(seen[0]?.init)).toEqual({
      target: { type: "search", id: "x" },
      rating: "negative",
      results: [{ id: "x.1", rating: "negative" }],
    });
  });

  it("sends only the wire fields of a target and its results", async () => {
    const { client, seen } = mockClient(accepted, { apiKey: "k" });
    const monitor = { type: "monitor", id: "mon_1", webhook: { secret: "whsec_never_sent" } };
    const label = { id: "mon_1.1", rating: "negative", title: "T" };
    await client.feedback(monitor, "negative", { results: [label] });
    expect(sentBody(seen[0]?.init)).toEqual({
      target: { type: "monitor", id: "mon_1" },
      rating: "negative",
      results: [{ id: "mon_1.1", rating: "negative" }],
    });
    expect(String(seen[0]?.init.body)).not.toContain("whsec_never_sent");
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
