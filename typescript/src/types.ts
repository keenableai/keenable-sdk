/** Types returned by, and accepted by, the Keenable API. */

/** A single web page returned by `search()`. */
export interface SearchResult {
  title: string;
  url: string;
  /**
   * Page text extracted for this query. This is the field to put in a prompt:
   * it carries the actual content, unlike `description`.
   */
  snippet: string;
  /**
   * @deprecated Always empty: the API no longer fills it. Read `snippet`.
   * Kept for compatibility; see https://docs.keenable.ai/versioning.
   */
  description?: string;
  /**
   * ISO-8601 timestamp of publication, when the page exposes one. A date the
   * API sends as Unix seconds is given as ISO 8601 UTC, such as
   * "2024-05-01T12:00:00Z".
   */
  publishedAt?: string;
  /** ISO-8601 timestamp of when Keenable indexed the page, in the same form as `publishedAt`. */
  acquiredAt?: string;
  /** The unmodified JSON object, so new API fields stay reachable. */
  raw: Record<string, unknown>;
}

/** One SKU and unit price a call was billed for. */
export interface UsageItem {
  /** The usage SKU, such as "search.pro" or "fetch.time_machine". */
  sku: string;
  /** How many units of this SKU the call used. */
  quantity: number;
  /** The price of one unit. `quantity` times `price` is this item's share of `total`. */
  price: Money;
}

/**
 * What a call was billed, in one shape for every paid call: one item per SKU
 * and unit price, the total, and the organization's balance after the call.
 * Amounts are exact decimal strings in US dollars: add them with a decimal
 * library or as BigInt nano-dollars to check a bill.
 *
 * The API sends the standard fields (`items`, `total`, `balance`) next to the
 * older ones (`sku`, `amount`, `credits`, `paid`, `credits_remaining`, `cost`);
 * `items` and `total` come from the standard fields when present. From a
 * usage with only the older `{sku, amount, cost, ...}` the one item's price is
 * `cost / amount` and `total` is `cost`; with no `cost` (a call within the
 * free allowance) both are `"0"` in usd.
 */
export interface Usage {
  /** One entry per SKU and unit price, in the order first billed. */
  items: UsageItem[];
  /** The cost of the whole call. */
  total: Money;
  /** The organization's balance after the call. Undefined when the API did not say. */
  balance?: Money;
  /** @deprecated Read `items[].sku`. As the API sent it; `""` when not sent. */
  sku: string;
  /** @deprecated Read `items[].quantity`. As the API sent it; 0 when not sent. */
  amount: number;
  /** @deprecated Read `total`. As the API sent it; 0 when not sent. */
  credits: number;
  /** @deprecated Read `total`. As the API sent it; false when not sent. */
  paid: boolean;
  /** @deprecated Read `balance`. As the API sent it; undefined when not sent. */
  credits_remaining?: number;
}

/** Something in a search request to change, such as a deprecated parameter. The request was still served. */
export interface SearchWarning {
  /** What kind of warning, such as `"deprecated_parameter"`. */
  code: string;
  /** JSON pointer to the request parameter, such as `"/safety_mode"`. */
  path: string;
  /** What to change and by when. */
  message: string;
}

/**
 * Per-call transport settings, accepted by `search()` and `fetch()`. Each one
 * overrides the client's setting for this call only.
 */
export interface RequestOptions {
  /** Abort the request from your own controller. Aborting also stops a pending retry. */
  signal?: AbortSignal;
  /** Deadline in milliseconds for each attempt, headers and body. */
  timeoutMs?: number;
  /** How many times to retry a failed attempt. `0` turns retries off. */
  maxRetries?: number;
  /** Extra headers for this call, sent over the client's `defaultHeaders`. */
  headers?: Record<string, string>;
}

/**
 * Optional filters for `search()`.
 *
 * The filter names here pair with the wire names in `filters.ts`; add a filter
 * in both places and every consumer picks it up.
 */
export interface SearchOptions extends RequestOptions {
  /**
   * Search mode. `"pro"` (the default) does deeper retrieval. `"realtime"`
   * gives the fastest response, for latency-sensitive agent loops.
   */
  mode?: "pro" | "realtime";
  /** Restrict results to one domain, e.g. `"arxiv.org"`. */
  site?: string;
  /** Never return results from these hosts and their subdomains. Any iterable; a lone string is one host. */
  excludeDomains?: Iterable<string>;
  /** Only pages published on or after this date (`YYYY-MM-DD`). */
  publishedAfter?: string;
  /** Only pages published on or before this date (`YYYY-MM-DD`). */
  publishedBefore?: string;
  /** Only pages Keenable indexed on or after this date (`YYYY-MM-DD`). */
  acquiredAfter?: string;
  /** Only pages Keenable indexed on or before this date (`YYYY-MM-DD`). */
  acquiredBefore?: string;
  /** Cap the characters of page text returned per result. */
  snippetMaxLength?: number;
  /** How many results to return, 1 to 50. The API default is 10. */
  maxResults?: number;
  /**
   * Search the index as it stood at this moment; pages newer than it are
   * excluded. It sets no lower bound, so it is not a recency filter: use
   * `publishedAfter` for that. Accepts an ISO 8601 datetime, `YYYY-MM-DD`, or
   * an offset back from now such as `"7d"` (as of 7 days ago).
   */
  queryTime?: string;
  /**
   * What the search is for, in two or three natural sentences: the facts a
   * useful page must contain, the task context the query leaves out, the
   * sources to prefer or exclude, and what is already known. Up to 1,000
   * characters. The ranker scores results for it together with the query;
   * retrieval reads only the query, so keep the key words there. It does not
   * change the price.
   */
  objective?: string;
  /**
   * `true` returns ordinary web pages in place of Keenable's cards, results
   * Keenable writes for queries such as prices, exchange rates or company facts
   * (their URLs expire after one day). Default `false`. Works in `"pro"` and
   * `"realtime"` modes.
   */
  disableCards?: boolean;
  /**
   * Filter unsafe results: `"moderate"` or `"strict"` removes results a safety
   * model judges unsafe at that level, so a search can return fewer results or
   * none. Leave it unset for no moderation. Works in `"pro"` and `"realtime"`
   * modes, and not when the query is a URL or with `queryTime`; the API
   * rejects it there.
   */
  moderation?: "moderate" | "strict";
}

/** Optional arguments for `fetch()`. The API checks their values. */
export interface FetchOptions extends RequestOptions {
  /** The most characters of content per page. */
  maxChars?: number;
  /** Up to 2,000 characters; each page's `content` is then only an LLM's answer to it. */
  prompt?: string;
  /** A JSON Schema; each page's answer is in `Page.structured`. */
  schema?: Record<string, unknown>;
  /** The most links per page to return. */
  links?: number;
  /** The most images per page to return. */
  images?: number;
  /**
   * Use a stored copy only if younger than this many hours (0 to 720); 0 reads
   * every page live. -1 reads only the stored copy, of any age, never the live
   * page: a page with no stored copy comes back with `error` set (404). Other
   * negative values are refused with a 400. Unset uses a stored copy of any
   * age, or reads live when there is none.
   */
  maxAgeHours?: number;
}

/** Options for rendering results into a prompt block. */
export interface ToContextOptions {
  /** Approximate character budget for the whole block. Default 12000. */
  maxChars?: number;
  /** Keep at most this many results before the budget is applied. */
  maxResults?: number;
  /** Append the publication date to each header. Default true. */
  includeDates?: boolean;
  /**
   * Cap each result's text at about this many characters (plus the "…"), so
   * one whole-page snippet cannot take the whole budget. Cut at a word
   * boundary. Default 2000; `null` means no cap, and a value below 1 also
   * disables the cap (in Go, 0 means the default and a negative value
   * disables it).
   */
  maxSnippetChars?: number | null;
}

/** Configuration for a `Keenable` client. */
export interface KeenableOptions {
  /**
   * API key. Falls back to `KEENABLE_API_KEY`. Optional: without one the
   * client uses the keyless public endpoints, which are rate limited.
   */
  apiKey?: string;
  /** API base URL. Falls back to `KEENABLE_API_URL`. */
  baseUrl?: string;
  /**
   * Name this client reports as its traffic source. Leave it alone unless you
   * are building an integration on top of this SDK and want your own
   * attribution.
   */
  clientSource?: string;
  /**
   * Deadline in milliseconds for each attempt, headers and body. Default 30000.
   * A timed-out attempt throws `KeenableTimeoutError` once retries run out.
   */
  timeoutMs?: number;
  /**
   * How many times to retry a failed request. Default 2; `0` turns retries off.
   *
   * Connection errors, timeouts, 408, 429 and 5xx are retried, unless the API
   * says the error is not retryable (its `retryable` field decides when sent).
   * The wait is the API's `Retry-After` when it sent one, else exponential
   * backoff from 0.5 s up to 8 s with jitter. A `Retry-After` longer than 60 s
   * (such as the keyless hourly cap) is not waited out: the error is thrown
   * at once so you can decide.
   */
  maxRetries?: number;
  /** Headers sent with every request, e.g. for a proxy or gateway. */
  defaultHeaders?: Record<string, string>;
  /**
   * Custom fetch implementation (for tests or a proxy).
   *
   * It must honour `redirect: "manual"`, which the SDK passes on every
   * request: a fetch that follows a redirect anyway can carry the API key to
   * the redirect's target. The SDK can only notice afterwards, and then
   * throws a `KeenableRedirectError` telling you to rotate the key.
   */
  fetch?: typeof globalThis.fetch;
}

/** An amount of money. */
export interface Money {
  /**
   * Amount in US dollars as an exact decimal string, such as "0.004": up to
   * nine decimal places, no trailing zeros, no exponent, "-" when negative
   * (an account in debt), "0" for zero. A string so that sums are exact:
   * add amounts with a decimal library or as BigInt nano-dollars, never as
   * floats. The API sends a number with `amount_decimal`; this is that exact amount.
   */
  amount: string;
  /** Lowercase ISO 4217 code, such as "usd". */
  currency: string;
}

/** The price of one SKU, from `billing()`. */
export interface BillingPrice {
  /** What is billed, such as "search.pro" or "fetch.live". */
  sku: string;
  /** What one unit is: "search", "result" or "page". */
  unit: string;
  /** The price of one unit. */
  unitPrice: Money;
  /** The public list price of one unit. Only with an API key. */
  listUnitPrice?: Money;
  /**
   * "list" when `unitPrice` is the list price, "contract" when the
   * organization has its own. Only with an API key.
   */
  source?: string;
}

/** The organization's balance, from `billing()`. */
export interface BillingAccount {
  balance: {
    /** The unused free allowance for this month plus the purchased balance. */
    available: Money;
  };
  /** Console page where a person can add funds. */
  billingUrl: string;
  /** When this was read (ISO 8601). */
  asOf: string;
}

/** What `billing()` returns: prices, and the account with an API key. */
export interface Billing {
  /**
   * Without an API key, the public list prices. With one, your
   * organization's prices; a SKU without a price on your plan is left out.
   */
  prices: BillingPrice[];
  /** Balance. Null without an API key. */
  account: BillingAccount | null;
  /** The API's id for this request. Quote it when reporting a problem. */
  requestId?: string;
  raw: Record<string, unknown>;
}
