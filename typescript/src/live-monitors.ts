import type { Money, RequestOptions } from "./types.js";
import { KeenableAPIError } from "./errors.js";
import { objects, toMoney } from "./internal.js";
import { newKey, segment, type MonitorCall, type PartialFields, type Send } from "./monitors.js";

export type LiveImportance = "regular" | "notable" | "major";

/** The order of `deliveries()`: `"asc"` oldest first, `"desc"` newest first. */
export type LiveDeliveryOrder = "asc" | "desc";

/** The query of `deliveries()`. */
export interface LiveDeliveriesParams {
  /** With `order: "asc"` (the default): the id of the last delivery you got, such as `dlv_42`. */
  after?: string | undefined;
  /** With `order: "desc"`: the id of the last delivery you got; the page lists older ones. */
  before?: string | undefined;
  /** `"asc"` (the default) lists oldest first, `"desc"` newest first. */
  order?: LiveDeliveryOrder | undefined;
  limit?: number | undefined;
}
export type LiveEvent =
  | "monitor.delivered"
  | "monitor.created"
  | "monitor.updated"
  | "monitor.deleted"
  | "monitor.restored"
  | "monitor.paused"
  | "monitor.resumed";
export interface LiveSearch {
  query: string;
  objective?: string | null | undefined;
  excludeDomains?: string[] | null | undefined;
  moderation?: "moderate" | "strict" | "" | null | undefined;
}
/**
 * A delivery every `interval` ("6h", "90m"; from 5m), or at the times of
 * `cron` in `timezone` (UTC when not sent).
 */
export type LiveSchedule =
  | { interval: string; cron?: never; timezone?: never }
  | { cron: string; timezone?: string; interval?: never };
/**
 * `"live"` delivers each result as soon as it is found. Leave `schedule` out
 * on create for a delivery every 10 minutes; it is never null.
 */
export type LiveScheduleValue = LiveSchedule | "live";
/** A schedule as you send it: `timezone: undefined` means not sent. */
export type LiveScheduleInput =
  | LiveScheduleValue
  | { cron: string; timezone?: string | undefined; interval?: never };
export interface LiveWebhookInput {
  url: string;
  events?: LiveEvent[] | undefined;
  headers?: Record<string, string> | null | undefined;
}
export interface LiveWebhook {
  url: string;
  events: LiveEvent[];
  secret?: string;
}
export interface LiveFields {
  name?: string | undefined;
  search?: LiveSearch | undefined;
  schedule?: LiveScheduleInput | undefined;
  webhook?: LiveWebhookInput | null | undefined;
  deduplicate?: boolean | undefined;
  maxResults?: number | null | undefined;
  /** Most characters of a result's snippet, 180 to 10,000; null keeps the snippet's own length. */
  snippetMaxLength?: number | null | undefined;
  minImportance?: LiveImportance | undefined;
  metadata?: Record<string, string> | undefined;
}
/** One UTC day of a monitor's deliveries. */
export interface LiveDay {
  /** The day, in UTC, as `YYYY-MM-DD`. */
  date: string;
  /** Deliveries made that day, including those with no results. */
  deliveries: number;
  /** Results delivered that day. */
  results: number;
  /** What that day's deliveries cost. */
  spend: Money;
}
/** Counts over the past seven days, with `activity: true`. */
export interface LiveActivity {
  /** Active monitors in scope: the organization's on the list, 1 or 0 on one monitor. */
  active: number;
  /** Deliveries with no results. */
  empty: number;
  withMatches: number;
  /** Results delivered by importance; an importance with none is left out. */
  byImportance: Record<string, number>;
  /** A monitor's last 14 UTC days. Only on `get()`; undefined on a server that predates it. */
  days?: LiveDay[];
}
/** One monitor's counts on a list page, with `activity: true`. */
export interface LivePageActivity {
  deliveries7d: number;
  /** Results in the latest delivery; null before the first. */
  lastMatches: number | null;
  /** The last 14 UTC days. Undefined on a server that predates it. */
  days?: LiveDay[];
}
export interface LiveMonitor {
  id: string;
  name: string;
  search: {
    query: string;
    objective: string | null;
    excludeDomains: string[] | null;
    moderation: "moderate" | "strict";
  };
  status: "active" | "paused" | "deleted";
  pausedReason?: "client" | "internal_error" | "insufficient_credits";
  schedule: LiveScheduleValue;
  webhook?: LiveWebhook;
  deduplicate?: boolean;
  maxResults: number | null;
  snippetMaxLength: number | null;
  minImportance: LiveImportance;
  metadata?: Record<string, string> | null;
  lastDeliveryAt: string | null;
  nextDeliveryAt: string | null;
  createdAt: string;
  updatedAt: string;
  /** On a deleted monitor: when it was deleted. */
  deletedAt?: string;
  /** On a deleted monitor: until when `restore()` brings it back. */
  restorableUntil?: string;
  /** Only with `activity: true` on `get()`. */
  activity?: LiveActivity;
  requestId?: string;
}
export interface LiveResult {
  sourceUrl?: string | null;
  duplicates?: number;
  duplicateOf?: string | null;
  id: string;
  url: string;
  title: string;
  snippet: string;
  publishedAt?: string;
  acquiredAt?: string;
  matchedAt: string;
  importance: LiveImportance;
}
/** What a delivery was billed: one item per SKU, and the total. */
export interface LiveUsage {
  items: { sku: string; quantity: number; price: Money }[];
  total: Money;
}
export interface LiveDelivery {
  usage?: LiveUsage;
  /** `dlv_` and a number, growing; pass the last one you got as `after` (oldest first) or, with `order: "desc"`, as `before`. */
  id: string;
  deliveredAt: string;
  results: LiveResult[];
  truncated: boolean;
  nextCursor: string | null;
  nextUrl: string | null;
  reason: "insufficient_credits" | null;
  webhookStatus: "pending" | "sent" | "failed" | null;
  webhookStatusCode: number | null;
}
/**
 * Which monitors a bulk call changes: `ids`, or a `filter`, never both.
 * @inline
 */
type Selector =
  | { ids: string[]; filter?: never }
  | {
      filter: {
        status?: string | undefined;
        name?: string | undefined;
        metadata?: Record<string, string> | undefined;
      };
      ids?: never;
    };
export interface LiveBulkUpdateResult {
  affected: string[];
  notFound: string[];
  secrets?: { id: string; webhook: { secret: string } }[];
}
export interface LiveBulkDeleteResult {
  affected: string[];
  notFound: string[];
  /** The deleted monitors. */
  data: LiveMonitor[];
}
export type LiveResultPage = Pick<LiveDelivery, "results" | "nextCursor" | "nextUrl">;
export interface LivePage<T> {
  data: T[];
  hasMore: boolean;
  nextCursor?: string | null;
  /** Only with `activity: true` on `list()`, on the first page: totals over all the organization's monitors. */
  activity?: LiveActivity;
  /** Only with `activity: true` on `list()`: counts for each monitor on the page, keyed by its `id`. */
  pageActivity?: Record<string, LivePageActivity>;
  requestId?: string;
}
/**
 * Only the fields sent change; inside `search`, the fields left out keep their values.
 * @inline
 */
type Patch = Omit<LiveFields, "search"> & {
  search?: PartialFields<LiveSearch> | undefined;
  status?: "active" | "paused" | undefined;
};
/** @inline */
type ListOptions = RequestOptions & {
  status?: "active" | "paused" | "deleted" | undefined;
  name?: string | undefined;
  metadata?: Record<string, string> | undefined;
  limit?: number | undefined;
  cursor?: string | undefined;
  /** Add `activity` and `pageActivity` (delivery and result counts) to the page. */
  activity?: boolean | undefined;
};

function convert(value: unknown, toWire: boolean): unknown {
  if (toWire && typeof value === "number" && !Number.isFinite(value)) {
    throw new TypeError("Monitor numeric fields must be finite");
  }
  if (Array.isArray(value)) return value.map((v) => convert(v, toWire));
  if (value === null || typeof value !== "object") return value;
  const result: Record<string, unknown> = {};
  for (const [key, val] of Object.entries(value)) {
    if (val === undefined) continue;
    const name = toWire
      ? key.replace(/[A-Z]/g, (c) => "_" + c.toLowerCase())
      : key.replace(/_([a-z])/g, (_, c: string) => c.toUpperCase());
    result[name] =
      key === "metadata" || key === "headers" ? val : convert(val, toWire);
  }
  return result;
}
/** @internal Decode the same delivery shape returned by REST and signed webhooks. */
export function decodeLiveMonitor(raw: Record<string, unknown>): LiveMonitor {
  const monitor = convert(raw, false) as LiveMonitor;
  if (isObject(raw.activity)) monitor.activity = decodeActivity(raw.activity);
  else delete monitor.activity;
  return monitor;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function decodeDays(value: unknown): LiveDay[] | undefined {
  if (!Array.isArray(value)) return undefined;
  return objects(value).map((day) => ({
    date: typeof day.date === "string" ? day.date : "",
    deliveries: typeof day.deliveries === "number" ? day.deliveries : 0,
    results: typeof day.results === "number" ? day.results : 0,
    spend: toMoney(day.spend),
  }));
}

function decodeActivity(raw: Record<string, unknown>): LiveActivity {
  const byImportance: Record<string, number> = {};
  if (isObject(raw.by_importance)) {
    for (const [key, count] of Object.entries(raw.by_importance)) {
      if (typeof count === "number") byImportance[key] = count;
    }
  }
  const num = (value: unknown) => (typeof value === "number" ? value : 0);
  const days = decodeDays(raw.days);
  return {
    active: num(raw.active),
    empty: num(raw.empty),
    withMatches: num(raw.with_matches),
    byImportance,
    ...(days && { days }),
  };
}

function decodePageActivity(raw: Record<string, unknown>): Record<string, LivePageActivity> {
  const out: Record<string, LivePageActivity> = {};
  for (const [id, entry] of Object.entries(raw)) {
    if (!isObject(entry)) continue;
    const days = decodeDays(entry.days);
    out[id] = {
      deliveries7d: typeof entry.deliveries_7d === "number" ? entry.deliveries_7d : 0,
      lastMatches: typeof entry.last_matches === "number" ? entry.last_matches : null,
      ...(days && { days }),
    };
  }
  return out;
}

export function decodeLiveDelivery(raw: Record<string, unknown>): LiveDelivery {
  const delivery = convert(raw, false) as LiveDelivery;
  const usage = raw.usage;
  if (usage !== null && typeof usage === "object" && !Array.isArray(usage)) {
    const wire = usage as Record<string, unknown>;
    delivery.usage = {
      items: objects(wire.items).map((entry) => {
        return {
          sku: typeof entry.sku === "string" ? entry.sku : "",
          quantity: typeof entry.quantity === "number" ? entry.quantity : 0,
          price: toMoney(entry.price),
        };
      }),
      total: toMoney(wire.total),
    };
  }
  return delivery;
}

function livePage<T>(
  reply: { data: Record<string, unknown>; requestId?: string; status?: number },
  decode: (row: Record<string, unknown>) => T,
): LivePage<T> {
  const { data: rows, activity, page_activity: pageActivity, ...meta } = reply.data;
  const requestId = reply.requestId;
  const malformed = (what: string) =>
    new KeenableAPIError(
      `Unexpected response from the Keenable API: ${what}. Retry the request. If it keeps failing, confirm KEENABLE_API_URL.`,
      reply.status ?? 200,
      undefined,
      { requestId },
    );
  if (!Array.isArray(rows)) throw malformed("data must be a list");
  const records = objects(rows);
  if (records.length !== rows.length) throw malformed("each entry of data must be an object");
  const page = convert(meta, false) as Omit<LivePage<T>, "data">;
  return {
    ...page,
    data: records.map(decode),
    ...(isObject(activity) && { activity: decodeActivity(activity) }),
    ...(isObject(pageActivity) && { pageActivity: decodePageActivity(pageActivity) }),
    ...(requestId && { requestId }),
  };
}

const path = (id: string, suffix = "") =>
  "monitors/" + segment("monitor id", id) + suffix;
export class LiveMonitors {
  /** @internal */
  constructor(private readonly send: Send) {}
  private async call<T>(
    method: MonitorCall["method"],
    path: string,
    options: RequestOptions,
    body?: object,
    query?: Record<string, string>,
    key?: string,
  ): Promise<T> {
    const { data, requestId } = await this.wire(method, path, options, body, query, key);
    return { ...(convert(data, false) as object), ...(requestId && { requestId }) } as T;
  }
  private async wire(
    method: MonitorCall["method"],
    path: string,
    options: RequestOptions,
    body?: object,
    query?: Record<string, string>,
    key?: string,
  ) {
    return this.send(
      {
        method,
        path,
        version: "v2",
        safe: method === "GET" || !!key,
        body: convert(body, true) as Record<string, unknown> | undefined,
        query,
        headers: key ? { "Idempotency-Key": key } : undefined,
      },
      options,
    );
  }
  async create(
    params: LiveFields & {
      search: LiveSearch;
      idempotencyKey?: string | undefined;
    } & RequestOptions,
  ): Promise<LiveMonitor> {
    const { signal, timeoutMs, maxRetries, headers, idempotencyKey, ...body } =
      params;
    return this.call(
      "POST",
      "monitors",
      { signal, timeoutMs, maxRetries, headers },
      body,
      undefined,
      idempotencyKey || newKey(),
    );
  }
  async deliveryPage(
    id: string,
    deliveryId: string,
    cursor: string,
    options: RequestOptions = {},
  ): Promise<LiveResultPage> {
    return this.call(
      "GET",
      path(id, "/deliveries/" + segment("delivery id", deliveryId)),
      options,
      undefined,
      { cursor },
    );
  }
  async createMany(
    monitors: (LiveFields & { search: LiveSearch })[],
    options: RequestOptions & { idempotencyKey?: string | undefined } = {},
  ): Promise<{ data: LiveMonitor[] }> {
    const { idempotencyKey, ...opts } = options;
    return this.call(
      "POST",
      "monitors",
      opts,
      { monitors },
      undefined,
      idempotencyKey || newKey(),
    );
  }
  async updateMany(
    selector: Selector,
    changes: Patch,
    options: RequestOptions = {},
  ): Promise<LiveBulkUpdateResult> {
    return this.call("PATCH", "monitors", options, {
      ...selector,
      set: changes,
    });
  }
  async deleteMany(
    selector: Selector,
    options: RequestOptions = {},
  ): Promise<LiveBulkDeleteResult> {
    return this.call("DELETE", "monitors", options, selector);
  }
  async list(params: ListOptions = {}): Promise<LivePage<LiveMonitor>> {
    const { status, name, limit, cursor, metadata, activity, ...opts } = params;
    const q: Record<string, string> = {};
    for (const [k, v] of Object.entries({ status, name, limit, cursor }))
      if (v !== undefined) q[k] = String(v);
    if (activity) q.activity = "true";
    for (const [k, v] of Object.entries(metadata ?? {}))
      q["metadata[" + k + "]"] = v;
    return livePage(await this.wire("GET", "monitors", opts, undefined, q), decodeLiveMonitor);
  }
  async *listAll(params: Omit<ListOptions, "activity"> = {}): AsyncGenerator<LiveMonitor> {
    const { activity: _activity, ...rest } = params as ListOptions;
    let cursor = rest.cursor;
    do {
      const page = await this.list({ ...rest, cursor });
      yield* page.data;
      cursor = page.hasMore ? (page.nextCursor ?? undefined) : undefined;
    } while (cursor);
  }
  async get(
    id: string,
    options: RequestOptions & { activity?: boolean | undefined } = {},
  ): Promise<LiveMonitor> {
    const { activity, ...opts } = options;
    if (!activity) return this.call("GET", path(id), opts);
    const { data, requestId } = await this.wire("GET", path(id), opts, undefined, {
      activity: "true",
    });
    return { ...decodeLiveMonitor(data), ...(requestId && { requestId }) };
  }
  async update(id: string, params: Patch & RequestOptions): Promise<LiveMonitor> {
    const { signal, timeoutMs, maxRetries, headers, ...body } = params;
    return this.call(
      "PATCH",
      path(id),
      { signal, timeoutMs, maxRetries, headers },
      body,
    );
  }
  async pause(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.update(id, { ...options, status: "paused" });
  }
  async resume(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.update(id, { ...options, status: "active" });
  }
  async trigger(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.call("POST", path(id, "/trigger"), options);
  }
  async restore(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.call("POST", path(id, "/restore"), options);
  }
  async delete(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.call("DELETE", path(id), options);
  }
  /**
   * A monitor's deliveries of the last 10 days. By default (`order: "asc"`)
   * oldest first: page with `after`, the id of the last delivery you got.
   * With `order: "desc"` newest first: page with `before`. The API refuses
   * `after` with `"desc"` and `before` without it (`400 invalid_request`).
   */
  async deliveries(
    id: string,
    params: RequestOptions & LiveDeliveriesParams = {},
  ): Promise<LivePage<LiveDelivery>> {
    const { after, before, order, limit, ...options } = params;
    const q: Record<string, string> = {};
    if (after !== undefined) q.after = after;
    if (before !== undefined) q.before = before;
    if (order !== undefined) q.order = order;
    if (limit !== undefined) q.limit = String(limit);
    return livePage(
      await this.wire("GET", path(id, "/deliveries"), options, undefined, q),
      decodeLiveDelivery,
    );
  }
}
