// Type-checked against the built package in CI, never run: a caller's code
// under `strict` plus `exactOptionalPropertyTypes`, which rejects an explicit
// `undefined` unless the option's type names it.
import {
  Keenable,
  runToolCall,
  verifyWebhook,
  type FetchOptions,
  type KeenableOptions,
  type LiveDeliveriesParams,
  type LiveFields,
  type LiveMonitor,
  type SearchOptions,
  type ToolCallOptions,
} from "keenable";

type MaybeUndefined<T> = { [K in keyof T]?: T[K] | undefined };

declare const client: MaybeUndefined<KeenableOptions>;
declare const search: MaybeUndefined<SearchOptions>;
declare const fetchOptions: MaybeUndefined<FetchOptions>;
declare const deliveries: MaybeUndefined<LiveDeliveriesParams>;
declare const fields: MaybeUndefined<LiveFields>;
declare const tool: MaybeUndefined<ToolCallOptions>;
declare const secret: string;
declare const after: string | undefined;

export async function everyOptionTakesUndefined(): Promise<void> {
  const keenable = new Keenable(client);
  const results = await keenable.search("q", search);
  results.toContext({ maxChars: undefined, maxSnippetChars: undefined });
  const pages = await keenable.fetch(["https://example.com"], fetchOptions);
  pages.results[0]?.toContext({ maxChars: undefined });
  await runToolCall(keenable, "keenable_search", { query: "q" }, tool);
  await keenable.feedback({ type: "search", id: "srh_x" }, "positive", { comment: undefined });
  await keenable.monitors.create({ ...fields, search: { query: "q", objective: undefined } });
  await keenable.monitors.update("m", fields);
  await keenable.monitors.update("m", { schedule: { cron: "0 9 * * *", timezone: after } });
  await keenable.monitors.update("m", { search: { query: after, objective: "o" } });
  await keenable.monitorsV1.update("m", {
    search: { query: after },
    page: { url: after },
    webhook: { url: after },
  });
  await keenable.monitors.list({ cursor: after, activity: undefined });
  await keenable.monitors.deliveries("m", deliveries);
  await keenable.monitors.deliveries("m", { after });
  await keenable.monitorsV1.list({ cursor: after });
  await verifyWebhook("{}", {}, secret, { toleranceSeconds: undefined });
}

// A response never holds an explicit `undefined`: a timezone that is there is a string.
export function responseTimezone({ schedule }: LiveMonitor): string {
  return schedule !== "live" && "timezone" in schedule ? schedule.timezone.toUpperCase() : "UTC";
}
