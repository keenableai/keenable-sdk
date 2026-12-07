import type { RequestOptions } from "./types.js";
import { newKey, segment, type MonitorCall, type Send } from "./monitors.js";

export interface LiveSchedule {
  every?: string;
  dailyAt?: string;
  cron?: string;
  timezone?: string;
}
export interface LiveWebhook {
  url?: string;
  events?: string[];
  authorization?: string;
}
export interface LiveFields {
  name?: string | null;
  query?: string;
  maxMatches?: number;
  importance?: "all" | "notable" | "major";
  moderation?: "moderate" | "strict";
  snippetMaxLength?: number | null;
  excludeDomains?: string[] | null;
  schedule?: LiveSchedule | null;
  webhook?: LiveWebhook | null;
  metadata?: Record<string, string> | null;
}
export interface LiveMonitor extends Omit<LiveFields, "query" | "webhook"> {
  id: string;
  query: string;
  status: "active" | "paused";
  webhook?: { url: string; events: string[]; secret?: string } | null;
  lastDeliveryAt: string | null;
  nextDeliveryAt: string | null;
  createdAt: string;
  updatedAt: string;
  restorableUntil?: string;
  pausedReason?: string;
  requestId?: string;
}
export interface LiveMatch {
  id: string;
  url: string;
  title: string | null;
  importance: string;
  publishedAt: string | null;
  publishedAtSource: string | null;
  acquiredAt: string | null;
  matchedAt: string;
  type: string;
  kind: string | null;
  snippet: string;
}
export interface LiveDelivery {
  id: string;
  deliveredAt: string;
  source?: "live" | "schedule" | "trigger" | null;
  matches: LiveMatch[];
  truncated: boolean;
  webhookStatus: string | null;
  webhookStatusCode: number | null;
}
export interface LivePage<T> {
  data: T[];
  hasMore: boolean;
  nextCursor?: string | null;
  requestId?: string;
}
export interface LiveFilter {
  status?: "active" | "paused";
  name?: string;
  metadata?: Record<string, string>;
}
type Selector =
  | { ids: string[]; filter?: never }
  | { filter: LiveFilter; ids?: never };
type Patch = LiveFields & { status?: "active" | "paused" };
type Bulk = {
  affected: string[];
  notFound: string[];
  secrets?: Record<string, string>;
  requestId?: string;
};
type ListOptions = RequestOptions & {
  status?: "active" | "paused" | "deleted";
  name?: string;
  metadata?: Record<string, string>;
  limit?: number;
  cursor?: string;
};

function convert(value: unknown, toWire: boolean): unknown {
  if (Array.isArray(value)) return value.map((v) => convert(v, toWire));
  if (value === null || typeof value !== "object") return value;
  const result: Record<string, unknown> = {};
  for (const [key, val] of Object.entries(value)) {
    if (val === undefined) continue;
    const name = toWire
      ? key.replace(/[A-Z]/g, (c) => "_" + c.toLowerCase())
      : key.replace(/_([a-z])/g, (_, c: string) => c.toUpperCase());
    result[name] =
      key === "metadata" || key === "secrets" ? val : convert(val, toWire);
  }
  return result;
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
    return { ...(convert(data, false) as object), requestId } as T;
  }
  create(
    params: LiveFields & {
      query: string;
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
  list(params: ListOptions = {}): Promise<LivePage<LiveMonitor>> {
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
  get(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.call("GET", path(id), options);
  }
  update(id: string, params: Patch & RequestOptions): Promise<LiveMonitor> {
    const { signal, timeoutMs, maxRetries, headers, ...body } = params;
    return this.call(
      "PATCH",
      path(id),
      { signal, timeoutMs, maxRetries, headers },
      body,
    );
  }
  pause(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.update(id, { ...options, status: "paused" });
  }
  resume(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.update(id, { ...options, status: "active" });
  }
  trigger(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.call("POST", path(id, "/trigger"), options);
  }
  restore(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.call("POST", path(id, "/restore"), options);
  }
  delete(id: string, options: RequestOptions = {}): Promise<LiveMonitor> {
    return this.call("DELETE", path(id), options);
  }
  deliveries(
    id: string,
    params: RequestOptions & { after?: string; limit?: number } = {},
  ): Promise<LivePage<LiveDelivery>> {
    const { after, limit, ...options } = params;
    const q: Record<string, string> = {};
    if (after !== undefined) q.after = after;
    if (limit !== undefined) q.limit = String(limit);
    return this.call("GET", path(id, "/deliveries"), options, undefined, q);
  }
  updateMany(
    params: Selector & { set: Patch },
    options: RequestOptions = {},
  ): Promise<Bulk> {
    return this.call("PATCH", "monitors", options, params);
  }
  deleteMany(params: Selector, options: RequestOptions = {}): Promise<Bulk> {
    return this.call("DELETE", "monitors", options, params);
  }
}
