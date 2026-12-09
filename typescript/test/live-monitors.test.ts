import { it, expect } from "vitest";
import { Keenable } from "../src/index.js";

const monitor = {
  id: "m",
  name: "banks",
  search: {
    query: "banks",
    objective: null,
    exclude_domains: ["x.com"],
    moderation: "moderate",
  },
  status: "active",
  schedule: { cron: "0 8 * * *", timezone: "Europe/London" },
  max_results: null,
  min_importance: "notable",
  last_delivery_at: null,
  next_delivery_at: "2026-12-07T08:00:00Z",
  created_at: "2026-12-07T02:00:00Z",
  updated_at: "2026-12-07T02:00:00Z",
};

it("sends a v2 create with a search object and maps the delivery results", async () => {
  const client = new Keenable({
    apiKey: "test",
    fetch: async (url, init) => {
      if (init?.method === "POST") {
        expect(String(url)).toMatch(/\/v2\/monitors$/);
        expect(JSON.parse(String(init.body))).toEqual({
          search: { query: "banks", exclude_domains: ["x.com"] },
          schedule: { cron: "0 8 * * *", timezone: "Europe/London" },
          webhook: {
            url: "https://example.com/hook",
            headers: { Authorization: "Bearer k" },
          },
          max_results: null,
          min_importance: "notable",
          metadata: { My_Key: "x" },
        });
        return Response.json(monitor);
      }
      expect(String(url)).toMatch(/\/v2\/monitors\/m\/deliveries\?after=1$/);
      return Response.json({
        data: [
          {
            id: "2",
            delivered_at: "2026-12-07T08:00:00Z",
            results: [
              {
                id: "r",
                url: "https://example.com",
                title: "Bank",
                snippet: "A bank",
                published_at: "today",
                matched_at: "2026-12-07T08:00:00Z",
                importance: "major",
              },
            ],
            truncated: false,
            next_cursor: null,
            next_url: null,
            reason: null,
            webhook_status: null,
            webhook_status_code: null,
          },
        ],
        has_more: false,
      });
    },
  });
  const created = await client.monitors.create({
    search: { query: "banks", excludeDomains: ["x.com"] },
    schedule: { cron: "0 8 * * *", timezone: "Europe/London" },
    webhook: {
      url: "https://example.com/hook",
      headers: { Authorization: "Bearer k" },
    },
    maxResults: null,
    minImportance: "notable",
    metadata: { My_Key: "x" },
  });
  expect(created.id).toBe("m");
  expect(created.search.excludeDomains).toEqual(["x.com"]);
  expect(created.maxResults).toBeNull();
  expect(created.minImportance).toBe("notable");
  const delivery = (await client.monitors.deliveries("m", { after: "1" }))
    .data[0];
  expect(delivery?.results[0]?.publishedAt).toBe("today");
  expect(delivery?.results[0]?.importance).toBe("major");
  expect(delivery?.nextCursor).toBeNull();
});

it("patches with nulls and sends batch mutations to the collection", async () => {
  const bodies: unknown[] = [];
  const client = new Keenable({
    apiKey: "test",
    fetch: async (url, init) => {
      expect(String(url)).toMatch(/\/v2\/monitors(\/m)?$/);
      bodies.push(JSON.parse(String(init?.body)));
      return Response.json(monitor);
    },
  });
  await client.monitors.update("m", {
    schedule: { interval: "90m" },
    webhook: null,
  });
  await client.monitors.update("m", { schedule: "live" });
  expect(bodies).toEqual([
    { schedule: { interval: "90m" }, webhook: null },
    { schedule: "live" },
  ]);
  await client.monitors.updateMany({ ids: ["m"] }, { status: "paused" });
  await client.monitors.deleteMany({ ids: ["m"] });
  expect(bodies.slice(2)).toEqual([
    { ids: ["m"], set: { status: "paused" } },
    { ids: ["m"] },
  ]);
});

it("rejects non-finite caps before sending and allows listing deleted monitors", async () => {
  const client = new Keenable({
    apiKey: "test",
    fetch: async url => {
      expect(String(url)).toContain("status=deleted");
      return Response.json({ data: [], has_more: false });
    },
  });
  await expect(client.monitors.update("m", { maxResults: NaN })).rejects.toThrow(/finite/);
  await expect(client.monitors.list({ status: "deleted" })).resolves.toMatchObject({ data: [] });
});

it("reuses the batch key across retries and resumes a single delivery", async () => {
  const keys: (string | null)[] = [];
  const client = new Keenable({
    apiKey: "test",
    fetch: async (url, init) => {
      if (init?.method === "POST") {
        keys.push(new Headers(init.headers).get("Idempotency-Key"));
        return keys.length === 1 ? new Response("", { status: 503 }) : Response.json({ data: [monitor] });
      }
      expect(String(url)).toContain("/v2/monitors/m/deliveries/42?cursor=42.50");
      return Response.json({ results: [], next_cursor: null, next_url: null });
    },
  });
  await client.monitors.createMany([{ search: { query: "launch" } }], { maxRetries: 1 });
  expect(keys[0]).toBeTruthy();
  expect(keys[0]).toBe(keys[1]);
  await expect(client.monitors.deliveryPage("m", "42", "42.50")).resolves.toMatchObject({ nextCursor: null });
});

it("patches a search objective alone and reads deleted monitor details", async () => {
  const timestamp = "2026-12-09T18:01:20Z";
  const client = new Keenable({
    apiKey: "test",
    fetch: async (_url, init) => {
      if (init?.method === "PATCH") {
        expect(JSON.parse(String(init.body))).toEqual({ search: { objective: "deals" } });
        return Response.json(monitor);
      }
      return Response.json({
        affected: ["m"], not_found: [],
        data: [{ ...monitor, status: "deleted", deleted_at: timestamp, next_delivery_at: null }],
      });
    },
  });
  await client.monitors.update("m", { search: { objective: "deals" } });
  const rows = (await client.monitors.deleteMany({ ids: ["m"] })).data;
  expect(rows?.[0]?.deletedAt).toBe(timestamp);
  expect(rows?.[0]?.status).toBe("deleted");
});
