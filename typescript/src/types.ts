/** Types returned by, and accepted by, the Keenable API. */

/** A single web page returned by `search()`. */
export interface SearchResult {
  title: string;
  url: string;
  /**
   * Page text extracted for this query. This is the field to put in a prompt.
   */
  snippet: string;
  /**
   * ISO-8601 timestamp of publication, when the page exposes one. A date the
   * API sends as Unix seconds is given as ISO 8601 UTC, such as
   * "2024-05-01T12:00:00Z".
   */
  publishedAt?: string;
  /** ISO-8601 timestamp of when Keenable indexed the page, in the same form as `publishedAt`. */
  acquiredAt?: string;
  /**
   * This result's id: the search's `id`, a dot and the result's rank from 1,
   * such as "srh_pawn-sip-vector-sad-agua-bower-low-kou.1". Undefined when
   * the API sent none.
   */
  id?: string;
  /** The page's `og:image`, when it has one. */
  image?: string;
  /** The page's favicon URL, when it has one. */
  favicon?: string;
  /** Up to `maxImages` images from the page, when `maxImages` was asked for. */
  images?: { url: string; alt: string | null }[];
  /** The unmodified JSON object, so new API fields stay reachable. */
  raw: Record<string, unknown>;
}

/** What a call cost and, with a key, the balance left after it. */
export interface Usage {
  sku: string;
  amount: number;
  credits: number;
  paid: boolean;
  credits_remaining?: number;
  /** What the call cost, in US dollars. */
  cost?: Money;
  /** The organization's balance after the call, in US dollars. */
  balance?: Money;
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
  signal?: AbortSignal | undefined;
  /** Deadline in milliseconds for each attempt, headers and body. */
  timeoutMs?: number | undefined;
  /**
   * How many times to retry a failed attempt. `0` turns retries off. With a
   * key, `fetch()` is retried only on a 429.
   */
  maxRetries?: number | undefined;
  /** Extra headers for this call, sent over the client's `defaultHeaders`. */
  headers?: Record<string, string> | undefined;
}

/**
 * Optional filters for `search()`.
 *
 * The filter names here pair with the wire names in `filters.ts`; add a filter
 * in both places and every consumer picks it up.
 */
export interface SearchOptions extends RequestOptions {
  /**
   * Search mode. `"pro"` does deeper retrieval. `"realtime"` gives the
   * fastest response, for latency-sensitive agent loops. Unset (the default)
   * sends no mode, so your organization's default search mode applies:
   * `"pro"` unless Keenable set another for your organization.
   */
  mode?: "pro" | "realtime" | undefined;
  /** Restrict results to one domain, e.g. `"arxiv.org"`. */
  site?: string | undefined;
  /** Never return results from these hosts and their subdomains. Any iterable; a lone string is one host. */
  excludeDomains?: Iterable<string> | undefined;
  /** Only pages published on or after this date (`YYYY-MM-DD`). */
  publishedAfter?: string | undefined;
  /** Only pages published on or before this date (`YYYY-MM-DD`). */
  publishedBefore?: string | undefined;
  /** Only pages Keenable indexed on or after this date (`YYYY-MM-DD`). */
  acquiredAfter?: string | undefined;
  /** Only pages Keenable indexed on or before this date (`YYYY-MM-DD`). */
  acquiredBefore?: string | undefined;
  /** Cap the characters of page text returned per result. */
  snippetMaxLength?: number | undefined;
  /** How many images to return per result, 0 to 25; each result's `images` then holds up to that many. */
  maxImages?: number | undefined;
  /** How many results to return, 1 to 50. The API default is 10. */
  maxResults?: number | undefined;
  /**
   * Search the index as it stood at this moment; pages newer than it are
   * excluded. It sets no lower bound, so it is not a recency filter: use
   * `publishedAfter` for that. Accepts an ISO 8601 datetime, `YYYY-MM-DD`, or
   * an offset back from now such as `"7d"` (as of 7 days ago).
   */
  queryTime?: string | undefined;
  /**
   * What the search is for, in two or three natural sentences: the facts a
   * useful page must contain, the task context the query leaves out, the
   * sources to prefer or exclude, and what is already known. Up to 1,000
   * characters. The ranker scores results for it together with the query;
   * retrieval reads only the query, so keep the key words there. It does not
   * change the price.
   */
  objective?: string | undefined;
  /**
   * `true` returns ordinary web pages in place of Keenable's cards, results
   * Keenable writes for queries such as prices, exchange rates or company facts
   * (their URLs expire after one day). Default `false`. Works in `"pro"` and
   * `"realtime"` modes. With `mode` unset, the organization's default mode must
   * be `"pro"` or `"realtime"`; set `mode` explicitly to be sure.
   */
  disableCards?: boolean | undefined;
  /**
   * Filter unsafe results: `"moderate"` or `"strict"` removes results a safety
   * model judges unsafe at that level, so a search can return fewer results or
   * none. Leave it unset for no moderation. Works in `"pro"` and `"realtime"`
   * modes, and not when the query is a URL or with `queryTime`; the API
   * rejects it there. With `mode` unset, the organization's default mode must
   * be `"pro"` or `"realtime"`; set `mode` explicitly to be sure.
   */
  moderation?: "moderate" | "strict" | undefined;
  /**
   * Your own ID for grouping related requests, such as one agent run's
   * searches and fetches. Sent as the `X-Keenable-Session-Id` header.
   * Printable ASCII; surrounding spaces are dropped and an empty value is
   * unset. The API keeps the first 128 characters. To send it on every call,
   * put the header in the client's `defaultHeaders`.
   */
  sessionId?: string | undefined;
  /**
   * The exact, versioned ID of the model making the call, such as
   * `"claude-opus-5-5"`, `"gpt-5.5"`, `"gemini-2.5-pro"` or
   * `"anthropic/claude-sonnet-4.5"`. Sent as the `X-Keenable-Client-Model`
   * header, for Keenable's analytics only: it does not change the results or
   * the price. Printable ASCII; surrounding spaces are dropped and an empty
   * value is unset. Leave it out if you don't know the exact ID: the API
   * ignores placeholders and bare family names such as `"unknown"` or
   * `"claude"`, and still answers.
   */
  clientModel?: string | undefined;
}

/** `search()`'s one-object form: the query and any of the options. */
export interface SearchRequest extends SearchOptions {
  /** What to search for, in natural language. */
  query: string;
}

/** Optional arguments for `fetch()`. The API checks their values. */
export interface FetchOptions extends RequestOptions {
  /** The most characters of content per page. */
  maxChars?: number | undefined;
  /** Up to 2,000 characters; each page's `content` is then only an LLM's answer to it. */
  prompt?: string | undefined;
  /** A JSON Schema; each page's answer is in `Page.structured`. */
  schema?: Record<string, unknown> | undefined;
  /** The most links per page to return. */
  links?: number | undefined;
  /** The most images per page to return. */
  images?: number | undefined;
  /**
   * Use a stored copy only if younger than this many hours (0 to 720); 0 reads
   * every page live. -1 reads only the stored copy, of any age, never the live
   * page: a page with no stored copy comes back with `error` set (404). Other
   * negative values are refused with a 400. Unset uses a stored copy of any
   * age, or reads live when there is none.
   */
  maxAgeHours?: number | undefined;
  /**
   * Your own ID for grouping related requests, such as one agent run's
   * searches and fetches. Sent as the `X-Keenable-Session-Id` header.
   * Printable ASCII; surrounding spaces are dropped and an empty value is
   * unset. The API keeps the first 128 characters. To send it on every call,
   * put the header in the client's `defaultHeaders`.
   */
  sessionId?: string | undefined;
  /**
   * The exact, versioned ID of the model making the call, such as
   * `"claude-opus-5-5"`, `"gpt-5.5"`, `"gemini-2.5-pro"` or
   * `"anthropic/claude-sonnet-4.5"`. Sent as the `X-Keenable-Client-Model`
   * header, for Keenable's analytics only: it does not change the results or
   * the price. Printable ASCII; surrounding spaces are dropped and an empty
   * value is unset. Leave it out if you don't know the exact ID: the API
   * ignores placeholders and bare family names such as `"unknown"` or
   * `"claude"`, and still answers.
   */
  clientModel?: string | undefined;
}

/** Options for rendering results into a prompt block. */
export interface ToContextOptions {
  /** Approximate character budget for the whole block. Default 12000. */
  maxChars?: number | undefined;
  /** Keep at most this many results before the budget is applied. */
  maxResults?: number | undefined;
  /** Append the publication date to each header. Default true. */
  includeDates?: boolean | undefined;
  /**
   * Cap each result's text at about this many characters (plus the "…"), so
   * one whole-page snippet cannot take the whole budget. Cut at a word
   * boundary. Default 2000; `null` means no cap, and a value below 1 also
   * disables the cap (in Go, 0 means the default and a negative value
   * disables it).
   */
  maxSnippetChars?: number | null | undefined;
}

/** Configuration for a `Keenable` client. */
export interface KeenableOptions {
  /**
   * API key. Falls back to `KEENABLE_API_KEY`. Optional: without one the
   * client uses the keyless public endpoints, which are rate limited.
   */
  apiKey?: string | undefined;
  /** API base URL. Falls back to `KEENABLE_API_URL`. */
  baseUrl?: string | undefined;
  /**
   * Name this client reports as its traffic source. Leave it alone unless you
   * are building an integration on top of this SDK and want your own
   * attribution.
   */
  clientSource?: string | undefined;
  /**
   * Deadline in milliseconds for each attempt, headers and body. Default 30000.
   * A timed-out attempt throws `KeenableTimeoutError` once retries run out.
   */
  timeoutMs?: number | undefined;
  /**
   * How many times to retry a failed request. Default 2; `0` turns retries off.
   *
   * Connection errors, timeouts, 408, 429 and 5xx are retried, unless the API
   * says the error is not retryable (its `retryable` field decides when sent).
   * A target error other than `target_timeout` and a `payment_*` error are
   * never retried, even when the API marks them retryable; the error keeps the
   * API's `retryable`, so you can still try again later yourself.
   * The wait is the API's `Retry-After` when it sent one, else exponential
   * backoff from 0.5 s up to 8 s with jitter. A `Retry-After` longer than 60 s
   * (such as the keyless hourly cap) is not waited out: the error is thrown
   * at once so you can decide.
   *
   * With a key, `fetch()` is retried only on a 429: after any other failure a
   * page may already have been read and billed, and sending the call again
   * would bill it again.
   */
  maxRetries?: number | undefined;
  /** Headers sent with every request, e.g. for a proxy or gateway. */
  defaultHeaders?: Record<string, string> | undefined;
  /**
   * Custom fetch implementation (for tests or a proxy).
   *
   * It must honour `redirect: "manual"`, which the SDK passes on every
   * request: a fetch that follows a redirect anyway can carry the API key to
   * the redirect's target. The SDK can only notice afterwards, and then
   * throws a `KeenableRedirectError` telling you to rotate the key.
   */
  fetch?: typeof globalThis.fetch | undefined;
}

/** An amount of money, as the API sent it. */
export interface Money {
  /**
   * Amount in the currency's major unit (US dollars), such as 0.004, with up
   * to nine decimal places. Negative for an account in debt. 0 when the API
   * sent no finite number. For display: add amounts with `amountDecimal`.
   */
  amount: number;
  /**
   * The same amount as an exact decimal string (the API's `amount_decimal`),
   * such as "0.004": up to nine decimal places, no trailing zeros, no
   * exponent, "-" when negative, "0" for zero. Add amounts exactly with a
   * decimal library (or as BigInt nano-dollars), never by summing `amount`.
   * From an older server that sends none, `amount` written this way.
   */
  amountDecimal: string;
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
  /**
   * Prices of a search SKU by snippets and data policy. Only with an API key,
   * and only on a SKU whose price depends on them; empty otherwise. Malformed
   * entries are skipped.
   */
  variants: BillingPriceVariant[];
}

/** The price of one search for one combination of snippets and data policy. */
export interface BillingPriceVariant {
  /** Whether the search returns snippets. */
  snippets: boolean;
  /** `"zdr"` when zero data retention applies to the search, else `"standard"`. */
  dataPolicy: "standard" | "zdr" | (string & {});
  /** The price of one search in this combination. */
  unitPrice: Money;
  /** `"list"` when `unitPrice` is the public list price, `"contract"` otherwise. */
  source: "list" | "contract" | (string & {});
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

/** What `identity()` returns: who an API key belongs to. */
export interface Identity {
  /** The ID of the user who created the key. */
  userId: string;
  /** That user's email address, or null when it isn't available. */
  email: string | null;
  /** That user's first and last name, or null when neither is set. */
  displayName: string | null;
  /**
   * The organization the key belongs to. Calls made with the key draw on this
   * organization's balance and rate limit.
   */
  orgId: string;
  /** The organization's name, or null when it isn't available. */
  orgName: string | null;
  /** The API's id for this request. Quote it when reporting a problem. */
  requestId?: string;
  raw: Record<string, unknown>;
}

/** What `feedback()` rates. The API may add types: any string is sent. */
export type FeedbackTargetType = "search" | "fetch" | "session" | "monitor" | "delivery";

/** A verdict. The API may add values: any string is sent. */
export type FeedbackRating = "positive" | "negative";

/**
 * The search, fetch, session, monitor or delivery being rated. `id` is a
 * search's `srh_` id or a fetch's `fch_` id (a Time Machine `tmc_` id for
 * either), your `sessionId`, a monitor's `mon_` id or
 * a delivery's `dlv_` id.
 */
export interface FeedbackTarget {
  type: FeedbackTargetType | (string & {});
  id: string;
}

/**
 * A verdict on one result, named by its `id`: a search result's or fetched
 * page's `id` (`<target id>.<n>`) or a delivery result's `id`. It judges the
 * result as shown: was the page relevant at that rank, and were the title and
 * snippet right. A result left out is not judged.
 */
export interface FeedbackResultLabel {
  id: string;
  rating: FeedbackRating | (string & {});
}

/** Optional arguments to `feedback()`. */
export interface FeedbackOptions extends RequestOptions {
  /**
   * Up to 100 verdicts on single results, for search, fetch and delivery
   * targets. Each id at most once. Empty is unset.
   */
  results?: FeedbackResultLabel[] | null | undefined;
  /**
   * Up to 2,000 characters on what went wrong or right. Never put keys or
   * other secrets in it: the API refuses them (`feedback_contains_secret`).
   * `""` is unset.
   */
  comment?: string | null | undefined;
}
