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
  await client.monitors.update("m", { schedule: null });
  expect(bodies).toEqual([
    { schedule: { interval: "90m" }, webhook: null },
    { schedule: null },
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
