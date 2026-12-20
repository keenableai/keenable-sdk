import { it, expect } from "vitest";
import { createHmac } from "node:crypto";
import { Keenable, KeenableAPIError, verifyWebhook } from "../src/index.js";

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
  snippet_max_length: null,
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
      expect(String(url)).toMatch(/\/v2\/monitors\/m\/deliveries\?after=dlv_1$/);
      return Response.json({
        data: [
          {
            id: "dlv_2",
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
  const delivery = (await client.monitors.deliveries("m", { after: "dlv_1" }))
    .data[0];
  expect(delivery?.results[0]?.publishedAt).toBe("today");
  expect(delivery?.results[0]?.importance).toBe("major");
  expect(delivery?.nextCursor).toBeNull();
  expect(delivery?.id).toBe("dlv_2");
});

it("patches with live and nulls and sends batch mutations to the collection", async () => {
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
  await client.monitors.update("m", { schedule: "live", snippetMaxLength: null });
  expect(bodies).toEqual([
    { schedule: { interval: "90m" }, webhook: null },
    { schedule: "live", snippet_max_length: null },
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
      expect(String(url)).toContain("/v2/monitors/m/deliveries/dlv_42?cursor=dlv_42.50");
      return Response.json({
        results: [{ id: "r", url: "https://example.com", source_url: "https://example.com/feed" }],
        next_cursor: "dlv_42.100",
        next_url: "https://api.keenable.ai/v2/monitors/m/deliveries/dlv_42?cursor=dlv_42.100",
      });
    },
  });
  await client.monitors.createMany([{ search: { query: "launch" } }], { maxRetries: 1 });
  expect(keys[0]).toBeTruthy();
  expect(keys[0]).toBe(keys[1]);
  await expect(client.monitors.deliveryPage("m", "dlv_42", "dlv_42.50")).resolves.toMatchObject({
    results: [{ sourceUrl: "https://example.com/feed" }],
    nextCursor: "dlv_42.100",
    nextUrl: "https://api.keenable.ai/v2/monitors/m/deliveries/dlv_42?cursor=dlv_42.100",
  });
});

const deleted = {
  ...monitor,
  status: "deleted",
  schedule: "live",
  next_delivery_at: null,
  deleted_at: "2026-12-08T00:00:00Z",
  restorable_until: "2027-01-07T00:00:00Z",
};

it("creates live or on the default schedule and reads snippet_max_length", async () => {
  const bodies: unknown[] = [];
  const client = new Keenable({
    apiKey: "test",
    fetch: async (_url, init) => {
      bodies.push(JSON.parse(String(init?.body)));
      return Response.json({ ...monitor, schedule: "live", snippet_max_length: 500 });
    },
  });
  const live = await client.monitors.create({
    search: { query: "banks" },
    schedule: "live",
    snippetMaxLength: 500,
  });
  expect(live.schedule).toBe("live");
  expect(live.snippetMaxLength).toBe(500);
  await client.monitors.create({ search: { query: "banks" } });
  expect(bodies).toEqual([
    { search: { query: "banks" }, schedule: "live", snippet_max_length: 500 },
    { search: { query: "banks" } },
  ]);
});

it("returns the deleted monitor from delete and deleteMany", async () => {
  const client = new Keenable({
    apiKey: "test",
    fetch: async url =>
      String(url).endsWith("/v2/monitors/m")
        ? Response.json(deleted)
        : Response.json({ affected: ["m"], not_found: [], data: [deleted] }),
  });
  const one = await client.monitors.delete("m");
  expect(one).toMatchObject({
    status: "deleted",
    deletedAt: "2026-12-08T00:00:00Z",
    restorableUntil: "2027-01-07T00:00:00Z",
    nextDeliveryAt: null,
  });
  const many = await client.monitors.deleteMany({ ids: ["m"] });
  expect(many.affected).toEqual(["m"]);
  expect(many.notFound).toEqual([]);
  expect(many.data[0]?.deletedAt).toBe("2026-12-08T00:00:00Z");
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
        affected: ["m"],
        not_found: [],
        data: [{ ...monitor, status: "deleted", deleted_at: timestamp, next_delivery_at: null }],
      });
    },
  });
  await client.monitors.update("m", { search: { objective: "deals" } });
  const rows = (await client.monitors.deleteMany({ ids: ["m"] })).data;
  expect(rows[0]?.deletedAt).toBe(timestamp);
  expect(rows[0]?.status).toBe("deleted");
});

const olderUsage = {
  items: [{ sku: "monitors.delivery", quantity: 1, price: { amount: 0.002, currency: "usd" } }],
  total: { amount: 0.007, currency: "usd" },
};
const olderMoney = {
  items: [{ sku: "monitors.delivery", quantity: 1, price: { amount: 0.002, amountDecimal: "0.002", currency: "usd" } }],
  total: { amount: 0.007, amountDecimal: "0.007", currency: "usd" },
};

it("fills amountDecimal on a delivery's usage when the server sends none", async () => {
  const client = new Keenable({
    apiKey: "test",
    fetch: async () =>
      Response.json({
        data: [{ id: "dlv_2", delivered_at: "2026-12-07T08:00:00Z", results: [], truncated: false, usage: olderUsage }],
        has_more: false,
      }),
  });
  const page = await client.monitors.deliveries("m");
  expect(page.data[0]?.usage).toEqual(olderMoney);
  expect(page.data[0]?.deliveredAt).toBe("2026-12-07T08:00:00Z");

  const secret = "whsec_" + Buffer.from("live-usage-test-key").toString("base64");
  const body = JSON.stringify({
    id: "msg_1",
    type: "monitor.delivered",
    created_at: "2026-12-07T08:00:00Z",
    data: { monitor_id: "m", delivery: { id: "dlv_3", delivered_at: "2026-12-07T08:00:00Z", results: [], usage: olderUsage } },
  });
  const signature = createHmac("sha256", Buffer.from("live-usage-test-key"))
    .update(`msg_1.1765094400.${body}`)
    .digest("base64");
  const event = await verifyWebhook(
    body,
    { "webhook-id": "msg_1", "webhook-timestamp": "1765094400", "webhook-signature": "v1," + signature },
    secret,
    { now: 1765094400 },
  );
  expect(event.data.delivery?.usage).toEqual(olderMoney);
});

it("skips usage items that are not objects, in REST and webhook deliveries", async () => {
  const usage = {
    items: [null, { sku: "monitors.delivery", quantity: 1, price: { amount: 0.002, amount_decimal: "0.002", currency: "usd" } }, "x"],
    total: { amount: 0.002, amount_decimal: "0.002", currency: "usd" },
  };
  const want = [{ sku: "monitors.delivery", quantity: 1, price: { amount: 0.002, amountDecimal: "0.002", currency: "usd" } }];
  const client = new Keenable({
    apiKey: "test",
    fetch: async () =>
      Response.json({
        data: [{ id: "dlv_2", delivered_at: "2026-12-07T08:00:00Z", results: [], truncated: false, usage }],
        has_more: false,
      }),
  });
  expect((await client.monitors.deliveries("m")).data[0]?.usage?.items).toEqual(want);

  const secret = "whsec_" + Buffer.from("live-usage-test-key").toString("base64");
  const body = JSON.stringify({
    id: "msg_1",
    type: "monitor.delivered",
    created_at: "2026-12-07T08:00:00Z",
    data: { monitor_id: "m", delivery: { id: "dlv_3", delivered_at: "2026-12-07T08:00:00Z", results: [], usage } },
  });
  const signature = createHmac("sha256", Buffer.from("live-usage-test-key"))
    .update(`msg_1.1765094400.${body}`)
    .digest("base64");
  const event = await verifyWebhook(
    body,
    { "webhook-id": "msg_1", "webhook-timestamp": "1765094400", "webhook-signature": "v1," + signature },
    secret,
    { now: 1765094400 },
  );
  expect(event.data.delivery?.usage?.items).toEqual(want);
});

it("refuses a deliveries page whose data is not a list and reads an empty one", async () => {
  for (const data of [null, undefined, { id: "dlv_1" }]) {
    const client = new Keenable({
      apiKey: "test",
      fetch: async () =>
        Response.json({ data, has_more: true }, { headers: { "x-request-id": "req-1" } }),
    });
    const err = await client.monitors.deliveries("m").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(KeenableAPIError);
    expect((err as KeenableAPIError).requestId).toBe("req-1");
    expect((err as KeenableAPIError).message).toContain("data must be a list");
  }
  const client = new Keenable({
    apiKey: "test",
    fetch: async () => Response.json({ data: [], has_more: false, next_cursor: null }),
  });
  const page = await client.monitors.deliveries("m");
  expect(page.data).toEqual([]);
  expect(page.hasMore).toBe(false);
  expect(page.nextCursor).toBeNull();
});

it("refuses a monitor list page whose data is not a list and reads an empty one", async () => {
  for (const data of [null, undefined, { id: "m" }]) {
    const client = new Keenable({
      apiKey: "test",
      fetch: async () =>
        Response.json({ data, has_more: true }, { headers: { "x-request-id": "req-1" } }),
    });
    const err = await client.monitors.list().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(KeenableAPIError);
    expect((err as KeenableAPIError).requestId).toBe("req-1");
    expect((err as KeenableAPIError).message).toContain("data must be a list");
  }
  const client = new Keenable({
    apiKey: "test",
    fetch: async () => Response.json({ data: [], has_more: false, next_cursor: null }),
  });
  const page = await client.monitors.list();
  expect(page.data).toEqual([]);
  expect(page.hasMore).toBe(false);
  expect(page.nextCursor).toBeNull();
});

it("refuses a deliveries or list page with a row that is not an object", async () => {
  for (const row of [null, "dlv_1", 3, ["dlv_1"]]) {
    const client = new Keenable({
      apiKey: "test",
      fetch: async () =>
        Response.json({ data: [row], has_more: true }, { headers: { "x-request-id": "req-1" } }),
    });
    for (const read of [() => client.monitors.deliveries("m"), () => client.monitors.list()]) {
      const err = await read().catch((e: unknown) => e);
      expect(err).toBeInstanceOf(KeenableAPIError);
      expect((err as KeenableAPIError).requestId).toBe("req-1");
      expect((err as KeenableAPIError).message).toContain("each entry of data must be an object");
    }
  }
});

it("reports the response's own 2xx status and the body's request id on a malformed page", async () => {
  const client = new Keenable({
    apiKey: "test",
    fetch: async () =>
      Response.json(
        { request_id: "req-body", status: "pending" },
        { status: 202, headers: { "x-request-id": "req-header" } },
      ),
  });
  for (const read of [() => client.monitors.deliveries("m"), () => client.monitors.list()]) {
    const err = (await read().catch((e: unknown) => e)) as KeenableAPIError;
    expect(err).toBeInstanceOf(KeenableAPIError);
    expect(err.statusCode).toBe(202);
    expect(err.requestId).toBe("req-body");
  }
});

const money = (amount_decimal: string) => ({ amount: Number(amount_decimal), amount_decimal, currency: "USD" });
const row = (id: string) => ({ ...monitor, id });

function recording(reply: (url: string) => unknown) {
  const urls: string[] = [];
  const client = new Keenable({
    apiKey: "test",
    fetch: async url => {
      urls.push(String(url));
      return Response.json(reply(String(url)));
    },
  });
  return { client, urls };
}

it("list sends activity=true only when asked and reads pageActivity by monitor id", async () => {
  const body = {
    data: [row("mon_1"), row("mon_2")],
    has_more: false,
    activity: { active: 2, empty: 1, with_matches: 3, by_importance: { notable: 2 } },
    page_activity: {
      mon_1: {
        deliveries_7d: 4,
        last_matches: 2,
        days: [{ date: "2026-12-07", deliveries: 1, results: 2, spend: money("0.0300") }],
      },
      mon_2: { deliveries_7d: 0, last_matches: null },
    },
  };
  const on = recording(() => body);
  const page = await on.client.monitors.list({ activity: true });
  expect(new URL(on.urls[0]!).searchParams.get("activity")).toBe("true");
  expect(page.activity).toMatchObject({ active: 2, empty: 1, withMatches: 3, byImportance: { notable: 2 } });
  expect(page.pageActivity?.mon_1?.deliveries7d).toBe(4);
  expect(page.pageActivity?.mon_1?.lastMatches).toBe(2);
  expect(page.pageActivity?.mon_1?.days).toHaveLength(1);
  expect(page.pageActivity?.mon_1?.days?.[0]?.spend).toMatchObject({ amountDecimal: "0.0300", currency: "USD" });
  expect(page.pageActivity?.mon_2?.lastMatches).toBeNull();
  expect(page.pageActivity?.mon_2?.days).toBeUndefined();

  const off = recording(() => ({ data: [row("mon_1")], has_more: false }));
  const plain = await off.client.monitors.list();
  expect(new URL(off.urls[0]!).searchParams.has("activity")).toBe(false);
  expect(plain.activity).toBeUndefined();
  expect(plain.pageActivity).toBeUndefined();
  await off.client.monitors.list({ activity: false });
  expect(new URL(off.urls[1]!).searchParams.has("activity")).toBe(false);
});

it("get sends activity=true only when asked and decodes days; an older response has none", async () => {
  const on = recording(() => ({
    ...row("mon_1"),
    activity: {
      active: 1,
      empty: 0,
      with_matches: 2,
      by_importance: { critical: 1 },
      days: [{ date: "2026-12-07", deliveries: 2, results: 3, spend: money("1.5000") }],
    },
  }));
  const found = await on.client.monitors.get("mon_1", { activity: true });
  expect(new URL(on.urls[0]!).searchParams.get("activity")).toBe("true");
  expect(found.activity?.withMatches).toBe(2);
  expect(found.activity?.days?.[0]?.spend).toMatchObject({ amountDecimal: "1.5000", currency: "USD" });

  const older = recording(() => ({
    ...row("mon_1"),
    activity: { active: 1, empty: 0, with_matches: 0, by_importance: {} },
  }));
  const old = await older.client.monitors.get("mon_1", { activity: true });
  expect(old.activity?.days).toBeUndefined();

  const off = recording(() => row("mon_1"));
  const plain = await off.client.monitors.get("mon_1");
  expect(new URL(off.urls[0]!).searchParams.has("activity")).toBe(false);
  expect(plain.activity).toBeUndefined();
});

it("list with an older response (no days) gives no days", async () => {
  const { client } = recording(() => ({
    data: [row("mon_1")],
    has_more: false,
    page_activity: { mon_1: { deliveries_7d: 1, last_matches: 0 } },
  }));
  const page = await client.monitors.list({ activity: true });
  expect(page.pageActivity?.mon_1).toEqual({ deliveries7d: 1, lastMatches: 0 });
});

it("listAll follows the cursor and yields only monitors", async () => {
  const replies = [
    { data: [row("mon_1")], has_more: true, next_cursor: "c1" },
    { data: [row("mon_2")], has_more: false, next_cursor: null },
  ];
  let call = 0;
  const { client, urls } = recording(() => replies[call++]);
  const seen: Record<string, unknown>[] = [];
  for await (const m of client.monitors.listAll()) seen.push(m as unknown as Record<string, unknown>);
  expect(seen.map(m => m.id)).toEqual(["mon_1", "mon_2"]);
  expect(urls).toHaveLength(2);
  expect(new URL(urls[0]!).searchParams.has("cursor")).toBe(false);
  expect(new URL(urls[1]!).searchParams.get("cursor")).toBe("c1");
  for (const u of urls) expect(new URL(u).searchParams.has("activity")).toBe(false);
});

it("sends order and before on the deliveries list, and nothing when not given", async () => {
  const urls: string[] = [];
  const client = new Keenable({
    apiKey: "test",
    fetch: async (url) => {
      urls.push(String(url));
      return Response.json({ data: [], has_more: false });
    },
  });
  await client.monitors.deliveries("m", { order: "desc", before: "dlv_42", limit: 5 });
  await client.monitors.deliveries("m");
  const first = new URL(urls[0]!);
  expect(first.pathname).toBe("/v2/monitors/m/deliveries");
  expect(Object.fromEntries(first.searchParams)).toEqual({ order: "desc", before: "dlv_42", limit: "5" });
  expect(new URL(urls[1]!).search).toBe("");
  // @ts-expect-error order is "asc" or "desc"
  await client.monitors.deliveries("m", { order: "newest" });
});
