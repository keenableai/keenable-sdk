import type { RequestOptions } from "./types.js";
import { newKey, segment, type MonitorCall, type Send } from "./monitors.js";

export type LiveImportance = "regular" | "notable" | "major";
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
  objective?: string | null;
  excludeDomains?: string[] | null;
  moderation?: "moderate" | "strict" | "" | null;
}
export type LiveSchedule =
  | "live"
  | { interval: string; cron?: never; timezone?: never }
  | { cron: string; timezone?: string; interval?: never };
export interface LiveWebhookInput {
  url: string;
  events?: LiveEvent[];
  headers?: Record<string, string> | null;
}
export interface LiveWebhook {
  url: string;
  events: LiveEvent[];
  secret?: string;
}
export interface LiveFields {
  name?: string;
  search?: LiveSearch;
  schedule?: LiveSchedule;
  webhook?: LiveWebhookInput | null;
  deduplicate?: boolean;
  maxResults?: number | null;
  minImportance?: LiveImportance;
  metadata?: Record<string, string>;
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
  schedule: LiveSchedule | null;
  webhook?: LiveWebhook;
  deduplicate?: boolean;
  maxResults: number | null;
  minImportance: LiveImportance;
  metadata?: Record<string, string> | null;
  lastDeliveryAt: string | null;
  nextDeliveryAt: string | null;
  createdAt: string;
  updatedAt: string;
  deletedAt?: string;
  restorableUntil?: string;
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
export interface LiveDelivery {
  usage?: {
    items: { sku: string; quantity: number; price: LiveMoney }[];
    total: LiveMoney;
  };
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
interface LiveMoney {
  amount: number;
  amountDecimal: string;
  currency: string;
}
type Selector =
  | { ids: string[]; filter?: never }
  | {
      filter: {
        status?: string;
        name?: string;
        metadata?: Record<string, string>;
      };
      ids?: never;
    };
interface MutationResult {
  affected: string[];
  notFound: string[];
  secrets?: { id: string; webhook: { secret: string } }[];
}
export interface LivePage<T> {
  data: T[];
  hasMore: boolean;
  nextCursor?: string | null;
  requestId?: string;
}
type Patch = Omit<LiveFields, "search"> & {
  search?: Partial<LiveSearch>;
  status?: "active" | "paused";
};
type ListOptions = RequestOptions & {
  status?: "active" | "paused" | "deleted";
  name?: string;
  metadata?: Record<string, string>;
  limit?: number;
  cursor?: string;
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
  return convert(raw, false) as LiveMonitor;
}

export function decodeLiveDelivery(raw: Record<string, unknown>): LiveDelivery {
  return convert(raw, false) as LiveDelivery;
}

const path = (id: string, suffix = "") =>
  "monitors/" + segment("monitor id", id) + suffix;
export class LiveMonitors {
  constructor(private readonly send: Send) {}
  private async call<T>(
    method: MonitorCall["method"],
    path: string,
    options: RequestOptions,
    body?: object,
    query?: Record<string, string>,
    key?: string,
  ): Promise<T> {
    const { data, requestId } = await this.send(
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
    return { ...(convert(data, false) as object), ...(requestId && { requestId }) } as T;
  }
  async create(
    params: LiveFields & {
      search: LiveSearch;
      idempotencyKey?: string;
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
  ): Promise<Pick<LiveDelivery, "results" | "nextCursor" | "nextUrl">> {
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
    options: RequestOptions & { idempotencyKey?: string } = {},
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
  ): Promise<MutationResult> {
    return this.call("PATCH", "monitors", options, {
      ...selector,
      set: changes,
    });
  }
  async deleteMany(
    selector: Selector,
    options: RequestOptions = {},
  ): Promise<MutationResult & { data?: LiveMonitor[] }> {
    return this.call("DELETE", "monitors", options, selector);
  }
  async list(params: ListOptions = {}): Promise<LivePage<LiveMonitor>> {
    const { status, name, limit, cursor, metadata, ...opts } = params;
    const q: Record<string, string> = {};
    for (const [k, v] of Object.entries({ status, name, limit, cursor }))
      if (v !== undefined) q[k] = String(v);
    for (const [k, v] of Object.entries(metadata ?? {}))
      q["metadata[" + k + "]"] = v;
    return this.call("GET", "monitors", opts, undefined, q);
  }
  async *listAll(params: ListOptions = {}): AsyncGenerator<LiveMonitor> {
    let cursor = params.cursor;
    do {
      const page = await this.list({ ...params, cursor });
      yield* page.data;
      cursor = page.hasMore ? (page.nextCursor ?? undefined) : undefined;
    } while (cursor);
  }
  async get(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.call("GET", path(id), options);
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
  async deliveries(
    id: string,
    params: RequestOptions & { after?: string; limit?: number } = {},
  ): Promise<LivePage<LiveDelivery>> {
    const { after, limit, ...options } = params;
    const q: Record<string, string> = {};
    if (after !== undefined) q.after = after;
    if (limit !== undefined) q.limit = String(limit);
    return this.call("GET", path(id, "/deliveries"), options, undefined, q);
  }
}
