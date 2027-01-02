import {
  KeenableAPIError,
  KeenableAuthError,
  KeenableConnectionError,
  KeenableInsufficientCreditsError,
  KeenableInvalidRequestError,
  KeenableRateLimitError,
  KeenableTimeoutError,
} from "./errors.js";
import type { KeenableAPIErrorDetails, KeenableErrorType, RateLimitInfo, SpendLimitInfo } from "./errors.js";
import { SEARCH_FILTERS } from "./filters.js";
import { LiveMonitors } from "./live-monitors.js";
import { Monitors } from "./monitors.js";
import type { MonitorCall } from "./monitors.js";
import {
  bool,
  capSnippet,
  cleanContextText,
  collapse,
  count,
  nonEmpty,
  normalizeHost,
  num,
  objects,
  readEnv,
  timestamp,
  toMoney,
} from "./internal.js";
import type {
  Billing,
  BillingAccount,
  BillingPrice,
  FeedbackOptions,
  FeedbackRating,
  FeedbackTarget,
  Identity,
  Money,
  KeenableOptions,
  FetchOptions,
  RequestOptions,
  SearchOptions,
  SearchRequest,
  SearchResult,
  SearchWarning,
  Usage,
  ToContextOptions,
} from "./types.js";

// Replaced at build time with the version from package.json, so a release
// cannot ship a User-Agent that disagrees with the published package.
declare const __VERSION__: string;
/** The installed SDK version, the same string the `User-Agent` header carries. */
export const VERSION = typeof __VERSION__ === "string" ? __VERSION__ : "0.0.0-dev";

export const DEFAULT_BASE_URL = "https://api.keenable.ai";
export const DEFAULT_CONTEXT_MAX_CHARS = 12_000;
/**
 * Default per-result cap for `SearchResponse.toContext()`. Search snippets are
 * often whole pages (4,000 to 13,000 characters); without a cap the first one
 * or two results eat the budget and crowd out every other source.
 */
export const DEFAULT_CONTEXT_MAX_SNIPPET_CHARS = 2_000;
const DEFAULT_TIMEOUT_MS = 30_000;
export const DEFAULT_MAX_RETRIES = 2;

// Retry timing, the same in the Python and Go SDKs.
const INITIAL_RETRY_DELAY_MS = 500;
const MAX_RETRY_DELAY_MS = 8_000;
/** A server-requested wait longer than this is not waited out. */
const MAX_RETRY_AFTER_WAIT_SECONDS = 60;

// Endpoints are named once; the keyless variant of each is the same path with a
// `/public` suffix, so a new endpoint is one name rather than two constants.
// Billing has a single path for both: the key is optional. The key's identity
// (auth/user) takes only a key, so keyless it is never sent.
// Every endpoint states here whether it has a /public variant, so url() cannot
// build a keyless path that does not exist.
type Endpoint = "search" | "fetch" | "billing" | "feedback" | "auth/user";
const HAS_PUBLIC_VARIANT: Readonly<Record<Endpoint, boolean>> = {
  search: true,
  fetch: true,
  billing: false,
  feedback: false,
  "auth/user": false,
};

/** Hosts that must never be fetched, whatever the backend would do. */
const BLOCKED_HOSTS = new Set(["localhost", "metadata.google.internal"]);
const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "::1"]);

const STATUS_LABELS: Record<number, string> = {
  401: "Keenable authentication failed (401)",
  403: "Keenable authentication failed (403)",
  402: "Keenable: insufficient credits (402)",
  429: "Keenable rate limit exceeded (429)",
};

/** The text between "scheme://" and the path, query or fragment, as written. */
function writtenAuthority(raw: string): string {
  return /^[a-z][a-z0-9+.-]*:\/\/([^/?#]*)/i.exec(raw)?.[1] ?? "";
}

/**
 * The host as written in a URL, before a WHATWG parser rewrites it, without
 * the port, IPv6 brackets or one trailing dot.
 */
function writtenHost(raw: string): string {
  const host = writtenAuthority(raw);
  const port = host.startsWith("[") ? host.indexOf("]") + 1 : host.lastIndexOf(":");
  const bare = (port > 0 ? host.slice(0, port) : host)
    .toLowerCase()
    .replace(/^\[|\]$/g, "");
  return bare.endsWith(".") ? bare.slice(0, -1) : bare;
}

/** `text` without any trailing `char`s, in linear time (a /x+$/ regex is polynomial). */
function trimTrailing(text: string, char: string): string {
  let end = text.length;
  while (end > 0 && text[end - 1] === char) end--;
  return text.slice(0, end);
}

function resolveBaseUrl(baseUrl: string | undefined): string {
  // A blank KEENABLE_API_URL is unset, as in Python and Go.
  const env = nonEmpty(readEnv("KEENABLE_API_URL"));
  const raw = trimTrailing((baseUrl ?? env ?? DEFAULT_BASE_URL).trim(), "/");
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    throw new KeenableInvalidRequestError(
      `baseUrl must be an absolute https:// URL, got ${JSON.stringify(raw)}`, { param: "base_url" },
    );
  }
  // The endpoint path is appended to the base URL, so a query or fragment
  // would swallow it.
  if (raw.includes("?") || raw.includes("#")) {
    throw new KeenableInvalidRequestError(
      `baseUrl must be an https:// URL with a host and no query or fragment, got ${JSON.stringify(raw)}`, { param: "base_url" },
    );
  }
  // The API key is sent to this host. The parser reads a backslash as a
  // slash, so http://evil.example\@localhost is evil.example to fetch() while
  // it looks like localhost; a user name or password has no use here.
  const authority = writtenAuthority(raw);
  if (authority.includes("\\") || authority.includes("@") || parsed.username || parsed.password) {
    throw new KeenableInvalidRequestError(
      "baseUrl must not contain a backslash, user name or password before its path; " +
        "pass an https:// URL with only a host, an optional port and an optional path", { param: "base_url" },
    );
  }
  // The host as written: the URL parser would read 127.1 as 127.0.0.1, which
  // Python and Go do not accept for plain http. The parsed host must agree,
  // so the check is on the host fetch() connects to.
  const isLocal =
    LOCAL_HOSTS.has(writtenHost(raw)) && LOCAL_HOSTS.has(normalizeHost(parsed));
  if (parsed.protocol === "https:" || (parsed.protocol === "http:" && isLocal)) {
    return raw;
  }
  throw new KeenableInvalidRequestError(
    `baseUrl must use https, got ${JSON.stringify(raw)}`, { param: "base_url" },
  );
}

/**
 * Refuse obviously internal fetch targets before a request leaves the process.
 *
 * The backend enforces this too; stopping here keeps an internal hostname out
 * of an outbound request in the first place. The rules are the same in the
 * Python and Go SDKs: see scripts/conformance/README.md.
 */
export function checkFetchString(url: unknown): asserts url is string {
  if (typeof url !== "string") {
    throw new KeenableInvalidRequestError(
      `fetch() needs a URL string, got ${typeof url}`, { param: "url" },
    );
  }
  // WHATWG parsers delete tabs and newlines and trim spaces, which other
  // parsers do not, so the two would read different hosts.
  if (url === "" || /[\x00-\x1f\x7f]/.test(url) || url.startsWith(" ") || url.endsWith(" ")) {
    throw new KeenableInvalidRequestError(
      `fetch() URL is empty or has a control character or surrounding space: ${JSON.stringify(url)}`, { param: "url" },
    );
  }
}

/** The API's limits on URLs per fetch() call, with and without a key. */
export const FETCH_MAX_URLS = 20;
export const FETCH_KEYLESS_MAX_URLS = 10;

/** Codes the API reads as a page with no content rather than a failure. */
const NO_CONTENT_CODES: ReadonlySet<string> = new Set([
  "page_not_found",
  "target_blocked",
  "target_paywalled",
  "target_wrong_page",
  "content_not_extracted",
  "target_http_error",
  "not_stored",
]);

/** A refusal for an internal host or private address (rules 5 and 6). */
class PrivateTargetError extends KeenableInvalidRequestError {}

export function rejectPrivateFetchTarget(url: unknown): void {
  checkFetchString(url);
  // Exactly "scheme://": WHATWG reads https:host, https:/host and
  // https:///host as https://host/, other parsers see no host.
  const scheme = /^(https?):\/\/([^/?#]*)/i.exec(url);
  if (!scheme) {
    throw new KeenableInvalidRequestError(
      `fetch() needs an http(s) URL, got ${JSON.stringify(url)}`, { param: "url" },
    );
  }
  // WHATWG reads a backslash as a slash and RFC 3986 parsers do not, so
  // https://127.0.0.1\@example.com has two different hosts.
  if (scheme[2]?.includes("\\")) {
    throw new KeenableInvalidRequestError(
      `fetch() URL has a backslash in its host: ${JSON.stringify(url)}`, { param: "url" },
    );
  }
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    throw new KeenableInvalidRequestError(
      `fetch() needs an absolute URL, got ${JSON.stringify(url)}`, { param: "url" },
    );
  }

  const host = normalizeHost(parsed);
  if (!scheme[2] || !host) {
    throw new KeenableInvalidRequestError(`fetch() URL has no host: ${JSON.stringify(url)}`, { param: "url" });
  }
  // One trailing dot is the root label. Any other empty label (a..b, .a,
  // a..) is read differently by resolvers and URL parsers, so it is refused.
  const name = parsed.hostname.endsWith(".") ? parsed.hostname.slice(0, -1) : parsed.hostname;
  if (!name.includes(":") && name.split(".").includes("")) {
    throw new KeenableInvalidRequestError(
      `fetch() URL has an empty label in its host (two dots in a row, or a leading dot): ${JSON.stringify(url)}`, { param: "url" },
    );
  }
  if (BLOCKED_HOSTS.has(host) || host.endsWith(".localhost")) {
    throw new PrivateTargetError(
      `refusing to fetch internal host ${JSON.stringify(host)}`, { param: "url" },
    );
  }
  if (isPrivateAddress(host)) {
    throw new PrivateTargetError(
      `refusing to fetch private address ${JSON.stringify(host)}`, { param: "url" },
    );
  }
}

/** IPv4 ranges fetch() refuses, as [first address, prefix length]. */
const BLOCKED_IPV4: [number, number][] = (
  [
    ["0.0.0.0", 8],
    ["10.0.0.0", 8],
    ["100.64.0.0", 10],
    ["127.0.0.0", 8],
    ["169.254.0.0", 16],
    ["172.16.0.0", 12],
    ["192.0.0.0", 24],
    ["192.0.2.0", 24],
    ["192.168.0.0", 16],
    ["198.18.0.0", 15],
    ["198.51.100.0", 24],
    ["203.0.113.0", 24],
    ["224.0.0.0", 4],
    ["240.0.0.0", 4],
  ] as const
).map(([address, bits]) => [ipv4Number(address) ?? 0, bits]);

/** A dotted-decimal IPv4 address as an unsigned 32-bit number. */
function ipv4Number(host: string): number | undefined {
  const parts = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (!parts) return undefined;
  let value = 0;
  for (const part of parts.slice(1)) {
    const n = Number(part);
    if (n > 255) return undefined;
    value = value * 256 + n;
  }
  return value;
}

function isBlockedIPv4(value: number): boolean {
  return BLOCKED_IPV4.some(([first, bits]) => {
    const size = 2 ** (32 - bits);
    return value >= first && value < first + size;
  });
}

/**
 * An IPv6 literal as eight 16-bit groups, or undefined if it is not one. The
 * host comes from `new URL()`, which has already validated it and rewritten a
 * dotted IPv4 tail (`::ffff:1.2.3.4`) as two hex groups (`::ffff:102:304`).
 */
function parseIPv6(host: string): number[] | undefined {
  const halves = host.split("::");
  if (halves.length > 2) return undefined;
  const groups = (part: string | undefined): number[] | undefined => {
    if (!part) return [];
    const out: number[] = [];
    for (const group of part.split(":")) {
      if (!/^[0-9a-f]{1,4}$/i.test(group)) return undefined;
      out.push(parseInt(group, 16));
    }
    return out;
  };
  const head = groups(halves[0]);
  const tail = groups(halves[1]);
  if (!head || !tail) return undefined;
  const known = head.length + tail.length;
  if (halves.length === 1) return known === 8 ? head : undefined;
  if (known > 7) return undefined;
  return [...head, ...new Array<number>(8 - known).fill(0), ...tail];
}

/**
 * Whether an IPv6 address is outside what fetch() may reach: an IPv4-mapped
 * address is judged by its IPv4 address; anything else must be global unicast
 * (2000::/3) outside the special blocks inside it.
 */
function isBlockedIPv6(g: number[]): boolean {
  const [g0 = 0, g1 = 0, , , , g5 = 0, g6 = 0, g7 = 0] = g;
  if (g.slice(0, 5).every((n) => n === 0) && g5 === 0xffff) {
    return isBlockedIPv4(g6 * 65536 + g7);
  }
  if ((g0 & 0xe000) !== 0x2000) return true; // outside 2000::/3
  if (g0 === 0x2001 && (g1 & 0xfe00) === 0) return true; // 2001::/23
  if (g0 === 0x2001 && g1 === 0x0db8) return true; // 2001:db8::/32
  if (g0 === 0x2002) return true; // 6to4, 2002::/16
  if (g0 === 0x3fff && (g1 & 0xf000) === 0) return true; // 3fff::/20
  return false;
}

function isPrivateAddress(host: string): boolean {
  const v4 = ipv4Number(host);
  if (v4 !== undefined) return isBlockedIPv4(v4);
  // Only an IPv6 literal from here on: a hostname such as fdic.gov or
  // fcbarcelona.com starts with the same letters as fc00::/7 and must not match.
  if (!host.includes(":")) return false;
  const groups = parseIPv6(host);
  // A host with a colon that is not an address does not survive URL parsing.
  return groups === undefined || isBlockedIPv6(groups);
}

function sourceHeader(index: number, title: string, url: string, date?: string): string {
  const header = `[${index}] ${title} (${url})`;
  return date ? `${header} - published ${date}` : header;
}

/** The text rendered under a search result's header, as budgeted. */
function resultBody(result: SearchResult, maxSnippetChars: number | null): string {
  return capSnippet(
    collapse(cleanContextText(result.snippet, result.url)),
    maxSnippetChars,
  );
}

/** The per-result cap `toContext()` applies: `null` means none. */
function snippetCap(options: ToContextOptions): number | null {
  return options.maxSnippetChars === undefined
    ? DEFAULT_CONTEXT_MAX_SNIPPET_CHARS
    : options.maxSnippetChars;
}

/** One rendered source: its header line, then its text. */
function contextBlock(header: string, body: string): string {
  return body ? `${header}\n${body}` : header;
}

/** The result set for one `search()` call. */
export class SearchResponse {
  /** The query as the API ran it. */
  readonly query: string;
  /** The search mode the API used, when it said. */
  readonly mode?: string;
  /** The ranked results, best first. Iterating the response yields these. */
  readonly results: SearchResult[];
  /** The API's id for this request. Quote it when reporting a problem. */
  readonly requestId?: string;
  /**
   * This search's id: "srh_" and eight lowercase words joined by hyphens,
   * such as "srh_pawn-sip-vector-sad-agua-bower-low-kou". Not the same value
   * as `requestId`. Undefined when the API sent none.
   */
  readonly id?: string;
  /** What the request should change, such as a deprecated parameter it used. Empty when the API sent none. */
  readonly warnings: SearchWarning[];
  /** What the search cost and, with a key, the balance left after it. Undefined on keyless calls. */
  readonly usage?: Usage;
  /** The response body as the API sent it, for fields the SDK does not model. */
  readonly raw: Record<string, unknown>;

  constructor(init: {
    query: string;
    mode?: string;
    results: SearchResult[];
    requestId?: string;
    id?: string;
    warnings?: SearchWarning[];
    usage?: Usage;
    raw: Record<string, unknown>;
  }) {
    this.query = init.query;
    this.mode = init.mode;
    this.results = init.results;
    this.requestId = init.requestId;
    this.id = init.id;
    this.warnings = init.warnings ?? [];
    this.usage = init.usage;
    this.raw = init.raw;
  }

  [Symbol.iterator](): Iterator<SearchResult> {
    return this.results[Symbol.iterator]();
  }

  /** The number of results. */
  get length(): number {
    return this.results.length;
  }

  /**
   * The results `toContext()` would render, in citation order.
   *
   * Use this to print a source list that matches the citations in a model's
   * answer: index 0 here is the source the model cites as `[1]`. Without it, a
   * caller listing every result would number sources the model never saw once
   * the budget trimmed them. Takes the same options as `toContext()`.
   */
  cited(options: ToContextOptions = {}): SearchResult[] {
    const maxChars = options.maxChars ?? DEFAULT_CONTEXT_MAX_CHARS;
    const includeDates = options.includeDates ?? true;
    const maxSnippetChars = snippetCap(options);
    const selected =
      options.maxResults === undefined
        ? this.results
        : this.results.slice(0, options.maxResults);

    const kept: SearchResult[] = [];
    let used = 0;

    for (const [index, result] of selected.entries()) {
      const header = sourceHeader(
        index + 1,
        result.title,
        result.url,
        includeDates ? result.publishedAt : undefined,
      );
      const body = resultBody(result, maxSnippetChars);
      // Measure before building: past the budget the block is discarded, and
      // each discarded snippet would be kilobytes of throwaway string.
      const blockLength = header.length + (body ? body.length + 1 : 0);
      const cost = blockLength + (kept.length > 0 ? 2 : 0); // +2 for the blank line
      if (kept.length > 0 && used + cost > maxChars) break;
      kept.push(result);
      used += cost;
    }

    return kept;
  }

  /**
   * Render the results as a numbered, citable block for a prompt.
   *
   * Each result becomes a `[n] title (url)` header followed by its page text,
   * which lets the model cite sources by number. Snippets are cleaned first
   * (images dropped, relative links resolved, tables flattened), then each is
   * cut to `maxSnippetChars` at a word boundary and ends in "…". Results are
   * then added whole until `maxChars` is reached, and the budget counts the
   * cleaned, capped text; `snippet` itself is left untouched. The first result
   * is always kept, even if it alone exceeds `maxChars`.
   */
  toContext(options: ToContextOptions = {}): string {
    const includeDates = options.includeDates ?? true;
    const maxSnippetChars = snippetCap(options);
    return this.cited(options)
      .map((result, index) =>
        contextBlock(
          sourceHeader(
            index + 1,
            result.title,
            result.url,
            includeDates ? result.publishedAt : undefined,
          ),
          resultBody(result, maxSnippetChars),
        ),
      )
      .join("\n\n");
  }
}

/** Why one URL of a `fetch()` call failed, as the API sent it. */
export interface FetchError {
  status: number;
  error: string;
  code?: string;
  type?: string;
  message?: string;
  fix?: string;
  retryable?: boolean;
  /** The API key's spend limit, with the code `api_key_spend_limit_reached`. */
  spend_limit?: { amount_usd?: number; period?: string; resets_at?: string };
}

/** What `fetch()` returns: `results[i]` is for `urls[i]`. */
export interface FetchResponse {
  results: Page[];
  /** The API's id for this request. Quote it when reporting a problem. */
  requestId?: string;
  /**
   * This fetch's id: "fch_" and eight lowercase words joined by hyphens, such
   * as "fch_pawn-sip-vector-sad-agua-bower-low-kou". Not the same value as
   * `requestId`. Undefined when the API sent none.
   */
  id?: string;
  /**
   * `"ok"` when every URL was read, `"partial"` when some were, `"failed"`
   * when none was (still HTTP 200). The API may add values. Undefined on
   * servers that predate it.
   */
  status?: "ok" | "partial" | "failed" | (string & {});
  raw: Record<string, unknown>;
}

/** One result of `fetch()`: a page as markdown, or `error` when that URL failed. */
export class Page {
  readonly url!: string;
  readonly title!: string;
  /** The page's main content as markdown, with boilerplate stripped. */
  readonly content!: string;
  /**
   * @deprecated Always empty: the API no longer fills it. Read `content`.
   * Kept for compatibility; see https://docs.keenable.ai/versioning.
   */
  readonly description?: string;
  readonly author?: string;
  /**
   * When the page was published, as ISO 8601. The API sends Unix seconds for
   * a fetch; they are given in UTC to the second, such as
   * "2024-05-01T12:00:00Z", the form search results use. Undefined when
   * unknown.
   */
  readonly publishedAt?: string;
  /** When Keenable captured the copy the content comes from, as ISO 8601 UTC. Undefined when the API sent none. */
  readonly acquiredAt?: string;
  /**
   * True when the page was longer than the API's `max_chars` and `content`
   * was cut (cut content ends with `...`). Undefined when the API did not say.
   */
  readonly truncated?: boolean;
  /**
   * Length of the full extracted content in Unicode code points, before any
   * cut. Undefined when the API did not say.
   */
  readonly totalChars?: number;
  readonly image?: string;
  readonly favicon?: string;
  /** The page's links, when `links` was asked for. */
  readonly links?: { url: string; text: string | null }[];
  readonly images?: { url: string; alt: string | null }[];
  /** The answer for `schema`. */
  readonly structured?: Record<string, unknown>;
  /** Why the answer for `schema` could not be made. */
  readonly answerError?: { code: string; message: string };
  readonly stale?: boolean;
  /** What this page cost and, with a key, the balance after it, as the API sent it. */
  readonly usage?: Usage;
  /** Set when this URL failed; the other fields are then empty. */
  readonly error?: FetchError;
  /**
   * This page's id: the fetch's `id`, a dot and the place of its URL among
   * the URLs sent from 1, such as "fch_pawn-sip-vector-sad-agua-bower-low-kou.2".
   * A page the API failed has one too. A URL refused locally in a batch is
   * not sent and has none, so the suffix can differ from the page's index in
   * `results`: read this field rather than building an id from the index.
   * Undefined when the API sent none.
   */
  readonly id?: string;
  /**
   * `"ok"` on a page; `"invalid_url"`, `"no_content"` or `"failed"` on an
   * entry with `error`. The API may add values. Undefined on servers that
   * predate it.
   */
  readonly status?: "ok" | "invalid_url" | "no_content" | "failed" | (string & {});
  /**
   * What did not run in full, such as `prompt_input_truncated` (the model
   * read only the start of a long page) or `prompt_answer_truncated`. Empty
   * when the API sent none.
   */
  readonly warnings!: SearchWarning[];
  readonly raw!: Record<string, unknown>;

  constructor(init: Omit<Page, "toContext" | "warnings"> & { warnings?: SearchWarning[] }) {
    Object.assign(this, init);
    this.warnings = init.warnings ?? [];
  }

  /**
   * Render the page as a citable block for a prompt.
   *
   * Same shape as `SearchResponse.toContext()`, so a model can cite a fetched
   * page the way it cites a search result instead of receiving anonymous
   * markdown. Unlike search results the content is one document, so an
   * oversized page is cut at the budget rather than dropped. The content is
   * cleaned the same way before the cut; `content` itself is left untouched.
   */
  toContext(options: { maxChars?: number | undefined } = {}): string {
    const maxChars = options.maxChars ?? DEFAULT_CONTEXT_MAX_CHARS;
    const header = sourceHeader(1, this.title, this.url, this.publishedAt);
    const budget = maxChars - header.length - 1;
    if (budget <= 0) return header;
    const content = cleanContextText(this.content, this.url);
    return contextBlock(header, content.slice(0, budget).trimEnd());
  }
}

/** A required text field: the string sent, or "" for anything else. */
function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function toSearchResult(data: Record<string, unknown>): SearchResult {
  return {
    title: text(data.title),
    url: text(data.url),
    snippet: text(data.snippet),
    publishedAt: timestamp(data.published_at),
    acquiredAt: timestamp(data.acquired_at),
    id: nonEmpty(data.id),
    image: nonEmpty(data.image),
    favicon: nonEmpty(data.favicon),
    images: searchImages(data.images),
    raw: data,
  };
}

function searchImages(value: unknown): { url: string; alt: string | null }[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const kept = value.filter(isRecord).flatMap((entry) => {
    const url = nonEmpty(entry.url);
    return url ? [{ url, alt: nonEmpty(entry.alt) ?? null }] : [];
  });
  return kept.length > 0 ? kept : undefined;
}

function toSearchWarning(data: Record<string, unknown>): SearchWarning {
  return { code: text(data.code), path: text(data.path), message: text(data.message) };
}

function toPage(data: Record<string, unknown>, url: string): Page {
  const record = (value: unknown) => (isRecord(value) ? (value as never) : undefined);
  const list = (value: unknown) => (Array.isArray(value) ? (value.filter(isRecord) as never) : undefined);
  return new Page({
    // An empty url falls back to the one asked for, as in Python and Go.
    url: nonEmpty(data.url) ?? url,
    title: text(data.title),
    content: text(data.content),
    description: nonEmpty(data.description),
    author: nonEmpty(data.author),
    publishedAt: timestamp(data.published_at),
    acquiredAt: timestamp(data.acquired_at),
    truncated: bool(data.truncated),
    totalChars: count(data.total_chars),
    image: nonEmpty(data.image),
    favicon: nonEmpty(data.favicon),
    links: list(data.links),
    images: list(data.images),
    structured: record(data.structured),
    answerError: record(data.answer_error),
    stale: bool(data.stale),
    usage: toUsage(data.usage),
    error: fetchError(data.error),
    id: nonEmpty(data.id),
    status: nonEmpty(data.status),
    warnings: Array.isArray(data.warnings)
      ? data.warnings.filter(isRecord).map(toSearchWarning)
      : [],
    raw: data,
  });
}

/** A failed page's error, its spend limit read field by field and only on a 402. */
function fetchError(value: unknown): FetchError | undefined {
  if (!isRecord(value)) return undefined;
  const { spend_limit, ...rest } = value;
  const limit = value.status === 402 ? spendLimitInfo(spend_limit) : undefined;
  return {
    ...rest,
    ...(limit && {
      spend_limit: {
        ...(limit.amountUsd !== undefined && { amount_usd: limit.amountUsd }),
        ...(limit.period !== undefined && { period: limit.period }),
        ...(limit.resetsAt !== undefined && { resets_at: limit.resetsAt }),
      },
    }),
  } as FetchError;
}

/** Reads a usage object field by field, so one malformed field does not lose the others. */
function toUsage(value: unknown): Usage | undefined {
  if (!isRecord(value)) return undefined;
  const remaining = value.credits_remaining;
  return {
    sku: text(value.sku),
    amount: count(value.amount) ?? 0,
    credits: num(value.credits) ?? 0,
    paid: value.paid === true,
    ...(typeof remaining === "number" && Number.isFinite(remaining) && { credits_remaining: remaining }),
    cost: optionalMoney(value.cost),
    balance: optionalMoney(value.balance),
  };
}

/** A Money when the value is an object, else undefined. */
function optionalMoney(value: unknown): Money | undefined {
  return isRecord(value) ? toMoney(value) : undefined;
}

function toBillingPrice(data: Record<string, unknown>): BillingPrice {
  return {
    sku: text(data.sku),
    unit: text(data.unit),
    unitPrice: toMoney(data.unit_price),
    listUnitPrice: optionalMoney(data.list_unit_price),
    source: nonEmpty(data.source),
    variants: objects(data.variants).flatMap((entry) => {
      const policy = nonEmpty(entry.data_policy);
      const source = nonEmpty(entry.source);
      if (
        typeof entry.snippets !== "boolean" ||
        !policy ||
        !source ||
        !isRecord(entry.unit_price)
      ) {
        return [];
      }
      return [
        {
          snippets: entry.snippets,
          dataPolicy: policy,
          unitPrice: toMoney(entry.unit_price),
          source,
        },
      ];
    }),
  };
}

function toBillingAccount(data: Record<string, unknown>): BillingAccount {
  const balance = isRecord(data.balance) ? data.balance : {};
  return {
    balance: { available: toMoney(balance.available) },
    billingUrl: text(data.billing_url),
    asOf: text(data.as_of),
  };
}

/**
 * The error a call that takes only a key raises without one, before anything
 * is sent. `what` names the call: "Monitors need", "identity() needs".
 */
function missingKey(what: string): KeenableAuthError {
  return new KeenableAuthError(
    `Keenable: ${what} an API key. Pass apiKey or set KEENABLE_API_KEY; create one at https://app.keenable.ai/console/api-keys. (code: missing_api_key)`,
    401,
    undefined,
    { code: "missing_api_key", type: "authentication_error", retryable: false },
  );
}

/** Wait `ms`, or reject with the signal's reason as soon as it aborts. */
function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason);
      return;
    }
    const onAbort = () => {
      clearTimeout(timer);
      reject(signal?.reason);
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

/**
 * The exponential backoff before retry number `retry` (0 for the first):
 * 0.5 s doubling up to 8 s, shortened by up to 25% of jitter so clients that
 * failed together do not retry together. Kept in step with Python and Go.
 */
export function backoffMs(retry: number, random: number = Math.random()): number {
  const base = Math.min(INITIAL_RETRY_DELAY_MS * 2 ** retry, MAX_RETRY_DELAY_MS);
  return base * (1 - 0.25 * random);
}

/** A redirect this SDK refused to follow; retrying would refuse it again. */
class KeenableRedirectError extends KeenableConnectionError {}

/**
 * An error the SDK does not retry, even when the API marks it retryable. A
 * target error other than `target_timeout`: the API has already tried the
 * site, and a site that is down or answered 429 gains nothing from more reads.
 * A `payment_*` error: this SDK cannot pay, and an x402 payment may already
 * have settled. The error keeps the API's `retryable`.
 */
export function neverRetried(error: KeenableAPIError): boolean {
  const code = typeof error.code === "string" ? error.code : "";
  if (code.startsWith("payment_")) return true;
  return error.type === "target_error" && code !== "target_timeout";
}

/**
 * How long to wait before retrying after `error`, or undefined when it should
 * not be retried. A target error other than `target_timeout` and a `payment_*`
 * error never are (`neverRetried`). Otherwise the API's `retryable` decides
 * when it sent one; else 408, 429 and 5xx are retried, and so are network
 * failures and timeouts. A `Retry-After` over a minute is not waited out.
 */
export function retryDelayMs(error: unknown, retry: number): number | undefined {
  if (!isRetryable(error)) return undefined;
  if (error instanceof KeenableAPIError) {
    if (neverRetried(error)) return undefined;
    if (error.retryAfterSeconds !== undefined) {
      return error.retryAfterSeconds <= MAX_RETRY_AFTER_WAIT_SECONDS
        ? error.retryAfterSeconds * 1000
        : undefined;
    }
    return backoffMs(retry);
  }
  return backoffMs(retry);
}

/**
 * Whether sending the same request again can succeed. The API's `retryable`
 * decides when it sent one; otherwise 408, 429 and 5xx are retryable, and so
 * are network failures and timeouts, but not a refused redirect.
 */
export function isRetryable(error: unknown): boolean {
  if (error instanceof KeenableAPIError) {
    const status = error.statusCode;
    return error.retryable ?? (status === 408 || status === 429 || status >= 500);
  }
  return error instanceof KeenableConnectionError && !(error instanceof KeenableRedirectError);
}

/** A 429: the API refused the request before acting on it. */
function isRateLimited(error: unknown): boolean {
  return error instanceof KeenableAPIError && error.statusCode === 429;
}

function nonNegativeInteger(name: string, value: number): number {
  if (!Number.isInteger(value) || value < 0) {
    throw new KeenableInvalidRequestError(
      `${name} must be a non-negative integer, got ${JSON.stringify(value)}`, { param: "max_retries" },
    );
  }
  return value;
}

/** An HTTP token: the characters a header name may hold (RFC 9110). */
const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/;

/**
 * Refuse a header no HTTP stack would send. Left to the transport, it fails
 * as a connection error and is retried, though it can never succeed.
 */
function checkHeaders(name: string, headers: Record<string, string>): Record<string, string> {
  for (const [key, value] of Object.entries(headers)) {
    if (!HEADER_NAME.test(key)) {
      throw new KeenableInvalidRequestError(
        `${name} has an invalid header name ${JSON.stringify(key)}`, { param: "headers" },
      );
    }
    if (/[\r\n\0]/.test(String(value))) {
      throw new KeenableInvalidRequestError(
        `${name} value for ${JSON.stringify(key)} holds CR, LF or NUL`, { param: "headers" },
      );
    }
  }
  return headers;
}

const SESSION_HEADER = "X-Keenable-Session-Id";
const CLIENT_MODEL_HEADER = "X-Keenable-Client-Model";

/**
 * The call's options with `sessionId` as the `X-Keenable-Session-Id` header
 * and `clientModel` as the `X-Keenable-Client-Model` header, each replacing
 * one of the same name.
 */
function withSessionId(
  options: RequestOptions & { sessionId?: unknown; clientModel?: unknown },
): RequestOptions {
  const withSession = withHeaderOption(options, "sessionId", "session_id", SESSION_HEADER, options.sessionId);
  return withHeaderOption(withSession, "clientModel", "client_model", CLIENT_MODEL_HEADER, options.clientModel);
}

/**
 * The call's options with `given` as the `header` header, replacing one of
 * the same name. The value must be printable ASCII (U+0020 to U+007E), the
 * one range every HTTP client sends the same way; surrounding spaces are
 * dropped, as the API drops them, and an empty value is unset. A refused
 * value throws with `param`, the API's name for the option.
 */
function withHeaderOption(
  options: RequestOptions,
  option: string,
  param: string,
  header: string,
  given: unknown,
): RequestOptions {
  if (given === undefined || given === null) return options;
  if (typeof given !== "string" || !/^[\x20-\x7e]*$/.test(given)) {
    // The rejected value is not quoted: a BigInt or a circular object cannot
    // be serialized, and the error must be the SDK's own.
    const kind = typeof given === "string" ? "a string with other characters" : `a ${typeof given}`;
    throw new KeenableInvalidRequestError(
      `${option} must be a string of printable ASCII characters (U+0020 to U+007E), got ${kind}`,
      { param },
    );
  }
  // Only spaces can surround a printable ASCII value, so trim() drops just
  // those, in linear time.
  const value = given.trim();
  if (value === "") return options;
  // No prototype: an own "__proto__" header must stay a key, for
  // checkHeaders to see, not hit Object.prototype's setter.
  const headers: Record<string, string> = Object.create(null) as Record<string, string>;
  for (const [name, sent] of Object.entries(options.headers ?? {})) {
    // ASCII case folding only, as HTTP compares names: a name that matches
    // only under Unicode folding (a Kelvin sign for K) stays, for
    // checkHeaders to refuse.
    if (!isHeaderNamed(name, header)) headers[name] = sent;
  }
  headers[header] = value;
  // Read the transport settings rather than spreading options: a spread drops
  // inherited and non-enumerable properties, such as a getter on a class.
  return {
    signal: options.signal,
    timeoutMs: options.timeoutMs,
    maxRetries: options.maxRetries,
    headers,
  };
}

function isHeaderNamed(name: string, header: string): boolean {
  return /^[\x00-\x7f]*$/.test(name) && name.toLowerCase() === header.toLowerCase();
}

/** The longest delay a JavaScript timer can wait; a longer one fires at once. */
const MAX_TIMER_MS = 2_147_483_647;

function positiveTimeout(name: string, value: number): number {
  if (!Number.isFinite(value) || value <= 0) {
    throw new KeenableInvalidRequestError(
      `${name} must be a positive number of milliseconds, got ${JSON.stringify(value)}`, { param: "timeout" },
    );
  }
  return value;
}

/**
 * Client for the Keenable web search API.
 *
 * Keyless by default: with no API key it calls the public endpoints, which are
 * rate limited per hour. Pass `apiKey` (or set `KEENABLE_API_KEY`) to lift that
 * limit. Create a key at https://app.keenable.ai/console/api-keys.
 *
 * ```ts
 * const keenable = new Keenable();
 * const results = await keenable.search("cerebras inference benchmarks");
 * console.log(results.toContext());
 * ```
 */
export class Keenable {
  private readonly apiKey?: string;
  private readonly baseUrl: string;
  private readonly clientSource: string;
  private readonly timeoutMs: number;
  private readonly maxRetries: number;
  private readonly defaultHeaders: Record<string, string>;
  private readonly fetchImpl: typeof globalThis.fetch;
  /** Keenable Monitors: standing searches that report new results. Needs an API key. */
  readonly monitors: LiveMonitors;
  /**
   * The v1 Monitors API (`/v1/monitors`).
   * @deprecated Monitors v1, removed on 9 March 2027. Use `monitors` (Live Monitors v2), which returns `LiveMonitor`.
   */
  readonly monitorsV1: Monitors;

  constructor(options: KeenableOptions = {}) {
    this.apiKey = nonEmpty(options.apiKey ?? readEnv("KEENABLE_API_KEY"))?.trim();
    this.baseUrl = resolveBaseUrl(options.baseUrl);
    this.clientSource = options.clientSource ?? "Keenable SDK";
    this.timeoutMs = positiveTimeout("timeoutMs", options.timeoutMs ?? DEFAULT_TIMEOUT_MS);
    this.maxRetries = nonNegativeInteger("maxRetries", options.maxRetries ?? DEFAULT_MAX_RETRIES);
    this.defaultHeaders = checkHeaders("defaultHeaders", { ...options.defaultHeaders });
    const fetchImpl = options.fetch ?? globalThis.fetch;
    if (typeof fetchImpl !== "function") {
      throw new KeenableInvalidRequestError(
        "no global fetch available; pass one via the `fetch` option (Node 18+ has it built in)",
        { param: "fetch" },
      );
    }
    this.fetchImpl = fetchImpl;
    this.monitors = new LiveMonitors((call, options) => this.monitorsRequest(call, options));
    this.monitorsV1 = new Monitors((call, options) => this.monitorsRequest(call, options));
  }

  /** One Monitors call. Monitors need a key: keyless, nothing is sent. */
  private async monitorsRequest(
    call: MonitorCall,
    options: RequestOptions,
  ): Promise<{ data: Record<string, unknown>; requestId?: string; status: number }> {
    if (this.keyless) throw missingKey("Monitors need");
    const target = new URL(`${this.baseUrl}/${call.version ?? "v1"}/${call.path}`);
    for (const [key, value] of Object.entries(call.query ?? {})) {
      target.searchParams.set(key, value);
    }
    return this.request(
      "search",
      { method: call.method, body: call.body === undefined ? undefined : JSON.stringify(call.body) },
      options,
      target.toString(),
      call.headers ?? {},
      call.safe,
    );
  }

  /** True when no API key is configured and the public tier is in use. */
  get keyless(): boolean {
    return this.apiKey === undefined;
  }

  /**
   * The headers for one request: the SDK's own, then `defaultHeaders`, then
   * the call's `headers`. The API key is always the configured one, so a
   * stray header cannot send a different key or turn a keyless call keyed.
   */
  private headers(
    extra: Record<string, string> | undefined,
    json: boolean,
  ): Record<string, string> {
    const headers: Record<string, string> = {
      Accept: "application/json",
      "User-Agent": `keenable-typescript/${VERSION}`,
      // The public tier rejects requests without this header.
      "X-Keenable-Title": this.clientSource,
    };
    // Header names are case-insensitive: a caller's "user-agent" replaces ours.
    const set = (name: string, value: string) => {
      for (const existing of Object.keys(headers)) {
        if (existing.toLowerCase() === name.toLowerCase()) delete headers[existing];
      }
      headers[name] = value;
    };
    for (const source of [this.defaultHeaders, extra ?? {}]) {
      for (const [name, value] of Object.entries(source)) {
        if (name.toLowerCase() !== "x-api-key") set(name, value);
      }
    }
    if (this.apiKey !== undefined) set("X-API-Key", this.apiKey);
    if (json) set("Content-Type", "application/json");
    return headers;
  }

  /**
   * The endpoint URL: its /public variant when keyless and it has one, else
   * the keyed path.
   */
  private url(endpoint: Endpoint): string {
    const suffix = this.keyless && HAS_PUBLIC_VARIANT[endpoint] ? "/public" : "";
    return `${this.baseUrl}/v1/${endpoint}${suffix}`;
  }

  /**
   * Search the web and return ranked results with page text.
   *
   * Describe the ideal page in natural language ("blog post comparing React
   * and Vue performance") rather than typing keywords; the index is semantic.
   *
   * Pass the query and its options as one object, `search({ query, maxResults: 5 })`,
   * or as two arguments, `search(query, { maxResults: 5 })`.
   */
  async search(request: SearchRequest): Promise<SearchResponse>;
  // Last, so Parameters<Keenable["search"]> stays [query, options?].
  async search(query: string, options?: SearchOptions): Promise<SearchResponse>;
  async search(
    request: string | SearchRequest,
    separateOptions?: SearchOptions,
  ): Promise<SearchResponse> {
    const asObject = isRecord(request) ? (request as SearchRequest) : undefined;
    if (asObject && separateOptions !== undefined) {
      throw new KeenableInvalidRequestError(
        "search() takes its options in the same object as the query: search({ query, maxResults: 5 })",
      );
    }
    const query: unknown = asObject ? asObject.query : request;
    const options: SearchOptions = asObject ?? separateOptions ?? {};
    if (typeof query !== "string" || query.trim() === "") {
      throw new KeenableInvalidRequestError(
        'search() needs a non-empty query: search("...") or search({ query: "..." })',
        { param: "query" },
      );
    }
    const callOptions = withSessionId(options);

    // An empty string is unset, as Go cannot tell the two apart. A list
    // filter's "" is sent as [""] so the API rejects it (fail closed). An
    // unset mode is left out so the organization's default search mode applies.
    const payload: Record<string, unknown> = { query };
    if (options.mode) payload.mode = options.mode;
    for (const filter of SEARCH_FILTERS) {
      const value: unknown = (options as Record<string, unknown>)[filter.option];
      if (value === undefined || value === null) continue;
      if (value === "" && filter.jsonType !== "array") continue;
      if (filter.jsonType === "boolean") {
        if (typeof value !== "boolean") {
          throw new KeenableInvalidRequestError(
            `${filter.option} must be true or false, got a ${typeof value}`, { param: filter.wire },
          );
        }
        // Sent only as true: false is the API default.
        if (!value) continue;
      }
      payload[filter.wire] = filter.jsonType === "array" ? asList(value) : value;
    }
    for (const [name, value] of Object.entries(payload)) rejectLossyJson(value, name, name);
    let body: string;
    try {
      body = JSON.stringify(payload);
    } catch (error) {
      throw new KeenableInvalidRequestError(
        `could not encode the search request: ${(error as Error).message}. Pass JSON-encodable arguments.`,
      );
    }

    const { data, requestId } = await this.request("search", { method: "POST", body }, callOptions);

    const rawResults = Array.isArray(data.results) ? data.results : [];
    return new SearchResponse({
      query: nonEmpty(data.query) ?? query,
      mode: nonEmpty(data.mode),
      results: rawResults
        .filter(isRecord)
        .map(toSearchResult),
      requestId,
      id: nonEmpty(data.id),
      warnings: Array.isArray(data.warnings)
        ? data.warnings.filter(isRecord).map(toSearchWarning)
        : [],
      usage: toUsage(data.usage),
      raw: data,
    });
  }

  /**
   * Read pages as markdown with `POST /v1/fetch`.
   *
   * `results[i]` is for `urls[i]`: a `Page`, with `error` set when that URL
   * failed. Only the options set are sent, and the API checks their values.
   * A single URL for an internal host or private address is refused before
   * sending. In a batch, a refused URL is not sent: it comes back in its
   * position with `status: "invalid_url"`, no `id`, and an `error` with code
   * `private_url_not_allowed` (403) for an internal host or private address,
   * else `invalid_parameter` (400). The rest are sent in order, and the
   * call's `status` covers every entry. When a URL was held back, a
   * `target_error` the API raises for every URL sent comes back as each sent
   * URL's entry instead of throwing. A batch over the API's limit (20 URLs
   * with a key, 10 without) throws before sending. A URL that is empty,
   * has a control character or surrounding space, or is not a string throws
   * for the whole call and sends nothing, as does a batch where every URL is
   * refused.
   */
  async fetch(urls: string | string[], options: FetchOptions = {}): Promise<FetchResponse> {
    const limit = this.keyless ? FETCH_KEYLESS_MAX_URLS : FETCH_MAX_URLS;
    // Before the copy, so an oversized array is never copied.
    if (Array.isArray(urls) && urls.length > limit) {
      throw new KeenableInvalidRequestError(
        `fetch() takes at most ${limit} URLs ${this.keyless ? "without" : "with"} an API key, got ${urls.length}`,
        { param: "urls" },
      );
    }
    // A copy: the caller may change their array while the request is out.
    const targets: unknown[] = Array.isArray(urls) ? [...urls] : [urls];
    if (targets.length > 1) targets.forEach((url) => checkFetchString(url));
    const refusals = targets.map((url) => {
      try {
        rejectPrivateFetchTarget(url);
        return undefined;
      } catch (error) {
        return error;
      }
    });
    const refused = refusals.filter((error) => error !== undefined);
    if (refused.length > 0 && (targets.length === 1 || refused.length === targets.length)) {
      throw refused[0];
    }
    const sendable = targets.filter((_, i) => refusals[i] === undefined) as string[];
    const callOptions = withSessionId(options);
    const content = {
      max_chars: options.maxChars,
      prompt: options.prompt === "" ? undefined : options.prompt,
      schema: options.schema,
      links: options.links,
      images: options.images,
    };
    const payload: Record<string, unknown> = { urls: sendable };
    if (Object.values(content).some((value) => value !== undefined)) payload.content = content;
    if (options.maxAgeHours !== undefined) payload.retrieval = { max_age_hours: options.maxAgeHours };
    let body: string;
    try {
      body = JSON.stringify(payload);
    } catch (err) {
      throw new KeenableInvalidRequestError(
        `could not encode the fetch request: ${err instanceof Error ? err.message : String(err)}. Pass JSON-encodable options.`,
      );
    }
    if (refused.length === 0) {
      const { data, requestId } = await this.fetchRequest(body, callOptions);
      const entries: unknown[] = Array.isArray(data.results) ? data.results : [];
      const results = entries.flatMap((entry, i) =>
        isRecord(entry) ? [toPage(entry, String(sendable[i] ?? ""))] : [],
      );
      return { results, requestId, id: nonEmpty(data.id), status: nonEmpty(data.status), raw: data };
    }
    let served: Page[];
    let data: Record<string, unknown> = {};
    let requestId: string | undefined;
    try {
      ({ data, requestId } = await this.fetchRequest(body, callOptions));
      const entries = data.results;
      if (!Array.isArray(entries) || entries.length !== sendable.length || !entries.every(isRecord)) {
        throw new KeenableAPIError(
          `unexpected response from the Keenable API: ${sendable.length} URLs sent, results ${JSON.stringify(entries)?.slice(0, 200)}`,
          200,
          undefined,
          { requestId },
        );
      }
      served = entries.map((entry, i) => toPage(entry as Record<string, unknown>, sendable[i]!));
    } catch (error) {
      // The API raises a target error for the whole call when every URL it
      // was sent failed with it: it belongs to those URLs, not the call.
      if (!(error instanceof KeenableAPIError) || error.type !== "target_error") throw error;
      const pageError: Record<string, unknown> = { status: error.statusCode };
      for (const [key, value] of Object.entries({
        error: error.error,
        message: error.body,
        type: error.type,
        code: error.code,
        fix: error.fix,
        retryable: error.retryable,
      })) {
        if (value !== undefined) pageError[key] = value;
      }
      const status = NO_CONTENT_CODES.has(error.code ?? "") ? "no_content" : "failed";
      served = sendable.map((url) => toPage({ url, status, error: pageError }, url));
      requestId = error.requestId;
    }
    let next = 0;
    const results = targets.map((url, i) => {
      const refusal = refusals[i];
      if (refusal === undefined) return served[next++]!;
      const message = refusal instanceof Error ? refusal.message : String(refusal);
      const error =
        refusal instanceof PrivateTargetError
          ? { status: 403, error: "Forbidden", type: "permission_error", code: "private_url_not_allowed" }
          : { status: 400, error: "Invalid parameter", type: "invalid_request_error", code: "invalid_parameter" };
      return toPage(
        { url, status: "invalid_url", error: { ...error, message, retryable: false } },
        String(url),
      );
    });
    const failed = results.filter(
      (page) => isRecord(page.raw.error) || (typeof page.raw.status === "string" && page.raw.status !== "ok"),
    ).length;
    const status = failed === 0 ? "ok" : failed === results.length ? "failed" : "partial";
    return { results, requestId, id: nonEmpty(data.id), status, raw: data };
  }

  /**
   * Prices, and with an API key the balance, from `GET /v1/billing`.
   *
   * Read-only and free. Without a key, `prices` are the public list prices and
   * `account` is null. Amounts are numbers in US dollars.
   */
  async billing(options: RequestOptions = {}): Promise<Billing> {
    // The same path with and without a key: billing has no /public variant.
    const { data, requestId } = await this.request("billing", { method: "GET" }, options);
    return {
      prices: objects(data.prices).map(toBillingPrice),
      account: isRecord(data.account) ? toBillingAccount(data.account) : null,
      requestId,
      raw: data,
    };
  }

  /**
   * Tell Keenable whether a search, fetch, session, monitor or delivery
   * helped, with `POST /v1/feedback`. Resolves to the feedback's `fbk_` id.
   *
   * ```ts
   * const response = await keenable.search("rust async runtimes");
   * const first = response.results[0]?.id;
   * await keenable.feedback({ type: "search", id: response.id! }, "negative", {
   *   results: first ? [{ id: first, rating: "negative" }] : [],
   *   comment: response.results.length > 0 ? "#1 is from 2019; I asked for this year." : "No results.",
   * });
   * ```
   *
   * `rating` is the verdict on the target as a whole; for a session, whether
   * the task was finished with Keenable's help (send it once, at the end).
   * The same body sent again within 24 hours returns the first id, so a retry
   * never stores it twice. The API checks every value; this SDK sends them as
   * given. Organizations with zero data retention cannot send feedback: the
   * API answers 403 `feedback_zdr_unsupported`.
   */
  async feedback(
    target: FeedbackTarget,
    rating: FeedbackRating | (string & {}),
    options: FeedbackOptions = {},
  ): Promise<string> {
    if (!isRecord(target)) {
      throw new KeenableInvalidRequestError(
        'feedback() needs a target such as { type: "search", id: response.id }',
        { param: "target" },
      );
    }
    let body: string;
    try {
      const payload: Record<string, unknown> = { target: wireFields(target, ["type", "id"]), rating };
      const results: unknown = options.results;
      if (results !== undefined && results !== null) {
        if (!Array.isArray(results)) {
          throw new KeenableInvalidRequestError("results must be an array of { id, rating }", { param: "results" });
        }
        const labels = (results as unknown[]).map((label) => {
          if (!isRecord(label)) {
            throw new KeenableInvalidRequestError("each result must be an object { id, rating }", {
              param: "results",
            });
          }
          return wireFields(label, ["id", "rating"]);
        });
        if (labels.length > 0) payload.results = labels;
      }
      if (options.comment !== undefined && options.comment !== null && options.comment !== "") {
        payload.comment = options.comment;
      }
      body = JSON.stringify(payload, (_key, value: unknown) => {
        if (typeof value === "number" && !Number.isFinite(value)) {
          throw new Error(`${value} is not a JSON number`);
        }
        if (value === undefined || typeof value === "function" || typeof value === "symbol") {
          throw new Error(`a ${typeof value} is not a JSON value`);
        }
        return value;
      });
    } catch (error) {
      if (error instanceof KeenableInvalidRequestError) throw error;
      throw new KeenableInvalidRequestError(
        `could not encode the feedback request: ${(error as Error).message}. Pass JSON-encodable arguments.`,
      );
    }
    const { data } = await this.request("feedback", { method: "POST", body }, options);
    return nonEmpty(data.id) ?? "";
  }

  /**
   * Who the API key belongs to, from `GET /v1/auth/user`: the organization
   * the key bills to and the user who created it.
   *
   * Read-only and free. Needs an API key: without one, nothing is sent and it
   * rejects with `KeenableAuthError` (code `missing_api_key`). A key the API
   * does not accept (`invalid_api_key`) or a revoked one
   * (`credentials_forbidden`) rejects with it too.
   */
  async identity(options: RequestOptions = {}): Promise<Identity> {
    if (this.keyless) throw missingKey("identity() needs");
    const { data, requestId } = await this.request("auth/user", { method: "GET" }, options);
    return {
      userId: text(data.user_id),
      email: nonEmpty(data.email) ?? null,
      displayName: nonEmpty(data.display_name) ?? null,
      orgId: text(data.org_id),
      orgName: nonEmpty(data.org_name) ?? null,
      requestId,
      raw: data,
    };
  }

  /**
   * The fetch call. With a key, only a 429 is retried: after any other failure
   * a page may already have been read and billed.
   */
  private fetchRequest(body: string, options: RequestOptions) {
    return this.request("fetch", { method: "POST", body }, options, undefined, undefined, this.keyless);
  }

  /**
   * Send a request, retrying what can be retried, and return the decoded body
   * with the request id.
   *
   * Every transport concern lives here: headers, timeout, abort wiring,
   * retries, error translation and decoding.
   */
  private async request(
    endpoint: Endpoint,
    init: { method: "GET" | "POST" | "PATCH" | "DELETE"; body?: string },
    options: RequestOptions,
    url: string = this.url(endpoint),
    extraHeaders: Record<string, string> = {},
    safe = true,
  ): Promise<{ data: Record<string, unknown>; requestId?: string; status: number }> {
    const timeoutMs =
      options.timeoutMs === undefined
        ? this.timeoutMs
        : positiveTimeout("timeoutMs", options.timeoutMs);
    const maxRetries =
      options.maxRetries === undefined
        ? this.maxRetries
        : nonNegativeInteger("maxRetries", options.maxRetries);
    const headers = this.headers(
      { ...extraHeaders, ...checkHeaders("headers", options.headers ?? {}) },
      init.body !== undefined,
    );

    for (let retry = 0; ; retry += 1) {
      try {
        return await this.attempt(url, { ...init, headers }, timeoutMs, options.signal);
      } catch (error) {
        const delay =
          retry < maxRetries && (safe || isRateLimited(error))
            ? retryDelayMs(error, retry)
            : undefined;
        if (delay === undefined) throw error;
        await sleep(delay, options.signal);
      }
    }
  }

  /** One attempt: send, read the body under the deadline, decode. */
  private async attempt(
    url: string,
    init: RequestInit,
    timeoutMs: number,
    callerSignal: AbortSignal | undefined,
  ): Promise<{ data: Record<string, unknown>; requestId?: string; status: number }> {
    // An already-aborted call sends nothing, whatever the fetch implementation
    // does with the signal; Go's canceled ctx sends nothing either.
    if (callerSignal?.aborted) throw callerSignal.reason;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), Math.min(timeoutMs, MAX_TIMER_MS));
    const onAbort = () => controller.abort();
    callerSignal?.addEventListener("abort", onAbort);
    if (callerSignal?.aborted) controller.abort();

    let response: Response;
    let text: string;
    try {
      // Redirects are not followed: fetch would carry X-API-Key to whatever
      // host the redirect names.
      response = await this.fetchImpl(url, {
        ...init,
        redirect: "manual",
        signal: controller.signal,
      });
      // fetch() resolves on headers. The body can still take arbitrarily long,
      // so the deadline and the caller's signal must stay armed until it is read.
      text = await response.text();
    } catch (cause) {
      if (callerSignal?.aborted) throw callerSignal.reason ?? cause;
      if (controller.signal.aborted) {
        throw new KeenableTimeoutError(
          `the Keenable API did not respond within ${timeoutMs} ms`,
        );
      }
      throw new KeenableConnectionError(
        `could not reach the Keenable API: ${String(cause)}`,
      );
    } finally {
      clearTimeout(timer);
      callerSignal?.removeEventListener("abort", onAbort);
    }

    if (response.redirected) {
      // A custom fetch followed the redirect although the SDK passed
      // redirect: "manual"; the reply came from wherever it led, and that
      // fetch may have carried X-API-Key there.
      const sentKey = this.apiKey
        ? " Your API key may have been sent to that address: rotate it at https://app.keenable.ai/console/api-keys."
        : "";
      throw new KeenableRedirectError(
        `the Keenable API redirected to ${response.url || "another URL"}, and the fetch function you passed followed it although the SDK asked it not to (redirect: "manual").${sentKey} The response was discarded. Check KEENABLE_API_URL, and make the fetch option honour redirect: "manual".`,
      );
    }
    if (response.type === "opaqueredirect" || (response.status >= 300 && response.status < 400)) {
      const location = response.headers.get("Location");
      throw new KeenableRedirectError(
        `the Keenable API redirected${location ? ` to ${location}` : ""}. The redirect was not followed, so the API key was not sent. Check KEENABLE_API_URL.`,
      );
    }
    if (!response.ok) throw toApiError(response.status, text, response.headers);

    const requestId = nonEmpty(response.headers.get("X-Request-Id")?.trim());
    const parsed = parseJson(text);
    if (!parsed) {
      throw new KeenableAPIError(
        `Keenable API returned a non-JSON response: ${JSON.stringify(text.slice(0, 200))}`,
        response.status,
        undefined,
        { requestId },
      );
    }
    const data = parsed.value;
    if (!isRecord(data)) {
      throw new KeenableAPIError(
        `unexpected response from the Keenable API: ${JSON.stringify(data)}`,
        response.status,
        undefined,
        { requestId },
      );
    }
    return { data, requestId: nonEmpty(data.request_id) ?? requestId, status: response.status };
  }
}

// Codes about the page being fetched rather than about Keenable or the caller,
// besides every `target_*` code. Servers before error format v1 send no `type`,
// so it is derived from these and the status.
const TARGET_CODES = new Set(["page_not_found", "content_not_extracted"]);

/**
 * The error `type` for a response that did not send one. Matches the API's
 * catalog for every code it had when `type` was added.
 */
function deriveType(status: number, code: string | undefined): KeenableErrorType {
  if (code && (code.startsWith("target_") || TARGET_CODES.has(code))) return "target_error";
  if (status === 401) return "authentication_error";
  if (status === 403) return "permission_error";
  if (status === 402 || status === 451) return "billing_error";
  if (status === 429) return "rate_limit_error";
  if (status >= 400 && status < 500) return "invalid_request_error";
  return "api_error";
}

/** Append `more` as a new sentence, without doubling a final period. */
function sentence(message: string, more: string): string {
  return `${message}${message.endsWith(".") ? " " : ". "}${more}`;
}

/**
 * A response body decoded as strict JSON: `undefined` when it is not JSON.
 * A leading byte order mark is ignored, as Python and Go ignore it.
 */
function parseJson(text: string): { value: unknown } | undefined {
  const body = text.replace(/^﻿/, "");
  if (nestedTooDeeply(body)) return undefined;
  try {
    return { value: JSON.parse(body) };
  } catch {
    return undefined;
  }
}

/** Nesting deeper than this is "not JSON" in all three SDKs (scripts/conformance). */
const MAX_JSON_DEPTH = 512;

/**
 * Whether a JSON-looking body nests arrays/objects deeper than MAX_JSON_DEPTH.
 * Only a body that starts like JSON is walked, and the walk stops at the first
 * level past the limit.
 */
function nestedTooDeeply(text: string): boolean {
  const first = text.trimStart()[0];
  if (first !== "[" && first !== "{") return false;
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (const ch of text) {
    if (inString) {
      if (escaped) escaped = false;
      else if (ch === "\\") escaped = true;
      else if (ch === '"') inString = false;
    } else if (ch === '"') {
      inString = true;
    } else if (ch === "[" || ch === "{") {
      depth++;
      if (depth > MAX_JSON_DEPTH) return true;
    } else if (ch === "]" || ch === "}") {
      depth--;
    }
  }
  return false;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Only the named fields of a feedback target or label, so other properties
 * the caller's object carries (a monitor's webhook secret) are never sent.
 */
function wireFields(source: object, keys: readonly string[]): Record<string, unknown> {
  const fields: Record<string, unknown> = {};
  for (const key of keys) {
    if (key in source) fields[key] = (source as Record<string, unknown>)[key];
  }
  return fields;
}

/**
 * The code of a 402 for the API key's own spend limit; the organization may
 * have credits. Unlike other 402s, the API's text for it is passed on: it names
 * the limit and links to no billing or checkout page.
 */
export const KEY_SPEND_LIMIT = "api_key_spend_limit_reached";
export const KEY_SPEND_LIMIT_LABEL = "Keenable: API key spend limit reached (402)";

/**
 * Any other 402's message. The API's own text links to billing and checkout pages, or
 * carries an x402 payment offer, none of which this SDK exposes; so the
 * message is the SDK's own, the same in the Python and Go SDKs.
 */
export function paymentMessage(
  code: string | undefined,
  body: Record<string, unknown> | undefined,
  renewsAt?: string,
): string {
  const payment =
    code?.startsWith("payment_") === true ||
    (body !== undefined && ("accepts" in body || "x402Version" in body));
  return payment
    ? "Keenable: payment required (402). This SDK does not pay per request: set KEENABLE_API_KEY to call the API with a key instead."
    : `Keenable: insufficient credits (402). The organization is out of credits; retrying fails the same way until ${renewsAt ? `the free allowance renews at ${renewsAt} or ` : ""}a human with console access adds more.`;
}

function toApiError(status: number, text: string, headers?: Headers): KeenableAPIError {
  let detail = text.trim();
  let record: Record<string, unknown> | undefined;
  const parsed = parseJson(text);
  if (parsed) {
    // JSON that is not an object (a string, number, null or array) carries no
    // detail: its text is not shown, and the error maps by status.
    detail = "";
    if (isRecord(parsed.value)) {
      record = parsed.value;
      detail =
        nonEmpty(record.message) ??
        nonEmpty(record.error) ??
        nonEmpty(record.detail) ??
        "";
    }
  }

  const details = errorDetails(status, record, headers);
  // Read here, not in errorDetails: a failed page's error has no renewal time.
  if (status === 402) {
    details.renewsAt = isoTime(record?.renews_at);
    details.spendLimit = spendLimitInfo(record?.spend_limit);
  }
  // A 401/403 about the page being fetched is not an authentication failure.
  const auth = (status === 401 || status === 403) && details.type !== "target_error";
  let message: string;
  if (status === 402 && details.code !== KEY_SPEND_LIMIT) {
    message = paymentMessage(details.code, record, details.renewsAt);
  } else {
    const label =
      status === 402
        ? KEY_SPEND_LIMIT_LABEL
        : (status === 401 || status === 403) && !auth
          ? `Keenable API error (${status})`
          : (STATUS_LABELS[status] ?? `Keenable API error (${status})`);
    message = detail ? `${label}: ${detail}` : label;
    // The API's next step, appended the same way in the Go and Python SDKs.
    if (details.fix) message = sentence(message, details.fix);
  }
  // What to quote, the same tail as the Go and Python SDKs. The code goes in
  // its own parentheses so the "(request_id: ...)" Go has shipped reads the
  // same everywhere.
  if (details.code) message = `${message} (code: ${details.code})`;
  if (details.requestId) message = `${message} (request_id: ${details.requestId})`;

  if (auth) {
    return new KeenableAuthError(message, status, detail || undefined, details);
  }
  if (status === 402) {
    return new KeenableInsufficientCreditsError(message, status, detail || undefined, details);
  }
  if (status === 429) {
    return new KeenableRateLimitError(message, status, detail || undefined, details);
  }
  return new KeenableAPIError(message, status, detail || undefined, details);
}

/** The longest Retry-After delay reported, in seconds (a year). */
const MAX_RETRY_AFTER = 365 * 24 * 60 * 60;

/**
 * A non-negative, finite number of seconds capped at a year, or undefined for
 * anything else. JSON too large for a double (1e400) parses as Infinity and is
 * dropped, as the Go and Python SDKs drop it.
 */
function seconds(value: unknown): number | undefined {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) return undefined;
  return Math.min(value, MAX_RETRY_AFTER);
}

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const LONG_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];

// The three HTTP-date forms of RFC 9110 section 5.6.7. Day and month names may
// be in any case, as Go's http.ParseTime reads them; the zone must be GMT.
const IMF_FIXDATE =
  /^([A-Za-z]{3}), (\d{2}) ([A-Za-z]{3}) (\d{4}) (\d{2}):(\d{2}):(\d{2}) GMT$/;
const RFC_850 =
  /^([A-Za-z]{6,9}), (\d{2})-([A-Za-z]{3})-(\d{2}) (\d{2}):(\d{2}):(\d{2}) GMT$/;
const ASCTIME =
  /^([A-Za-z]{3}) ([A-Za-z]{3}) ( \d|\d{1,2}) (\d{2}):(\d{2}):(\d{2}) (\d{4})$/;

/** An HTTP date in milliseconds since the epoch, or undefined. */
function httpDate(text: string): number | undefined {
  let parts: (string | undefined)[];
  let weekdays = DAYS;
  let m = IMF_FIXDATE.exec(text);
  if (m) {
    parts = [m[1], m[2], m[3], m[4], m[5], m[6], m[7]];
  } else if ((m = RFC_850.exec(text))) {
    // RFC 850's two-digit year: 69 to 99 are 19xx, as Go and Python read it.
    const yy = Number(m[4]);
    parts = [m[1], m[2], m[3], String(yy >= 69 ? 1900 + yy : 2000 + yy), m[5], m[6], m[7]];
    weekdays = LONG_DAYS;
  } else if ((m = ASCTIME.exec(text))) {
    parts = [m[1], m[3], m[2], m[7], m[4], m[5], m[6]];
  } else {
    return undefined;
  }
  const [weekday = "", day = "", month = "", year = "", hour = "", minute = "", second = ""] =
    parts.map((p) => p ?? "");
  const monthIndex = MONTHS.indexOf(month.toLowerCase());
  if (!weekdays.includes(weekday.toLowerCase()) || monthIndex < 0) return undefined;
  // asctime pads a one-digit day with a space.
  const [d, y, h, mi, s] = [day.trim(), year, hour, minute, second].map(Number) as [
    number,
    number,
    number,
    number,
    number,
  ];
  // The weekday is not checked against the date, as Go and Python do not.
  const date = new Date(0);
  date.setUTCFullYear(y, monthIndex + 1, 0);
  if (d < 1 || d > date.getUTCDate() || h > 23 || mi > 59 || s > 59) return undefined;
  date.setUTCFullYear(y, monthIndex, d);
  date.setUTCHours(h, mi, s, 0);
  return date.getTime();
}

/**
 * Parse a Retry-After header: delay-seconds, or an HTTP date in one of the
 * three RFC 9110 forms, as seconds from `now` (milliseconds since the epoch),
 * rounded up, at least 0 and capped at a year. Anything else is undefined, so
 * the next source of the delay is used. The same rules as Python and Go: see
 * scripts/conformance/README.md.
 */
export function retryAfterHeader(
  value: string | null | undefined,
  now: number = Date.now(),
): number | undefined {
  const text = value?.trim();
  if (!text) return undefined;
  if (/^[0-9]+$/.test(text)) {
    // Cap at a year, as the Go SDK does, so a huge value never becomes
    // Infinity.
    return Math.min(Number(text), MAX_RETRY_AFTER);
  }
  const when = httpDate(text);
  if (when === undefined) return undefined;
  return Math.min(Math.max(0, Math.ceil((when - now) / 1000)), MAX_RETRY_AFTER);
}

const ISO_TIME =
  /^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](\.[0-9]{1,9})?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])$/;

/** The string when it is an ISO 8601 time with a zone that exists, safe to put in a message. */
export function isoTime(value: unknown): string | undefined {
  if (typeof value !== "string" || !ISO_TIME.test(value)) return undefined;
  // The pattern lets through a day its month does not have, such as February
  // 30, which Date moves to the next month.
  const day = value.slice(0, 10);
  return new Date(`${day}T00:00:00Z`).toISOString().slice(0, 10) === day ? value : undefined;
}

function rateLimitInfo(value: unknown): RateLimitInfo | undefined {
  if (!isRecord(value)) return undefined;
  const max = value.max;
  return {
    scope: nonEmpty(value.scope),
    window: nonEmpty(value.window),
    max: Number.isSafeInteger(max) && (max as number) >= 0 ? (max as number) : undefined,
    resetsAt: nonEmpty(value.resets_at),
  };
}

/** An amount a limit can have: above zero and exact as a number, so never NaN or infinity. */
export function dollars(value: unknown): number | undefined {
  return typeof value === "number" && value > 0 && value <= Number.MAX_SAFE_INTEGER ? value : undefined;
}

export function spendLimitInfo(value: unknown): SpendLimitInfo | undefined {
  if (!isRecord(value)) return undefined;
  return {
    amountUsd: dollars(value.amount_usd),
    period: nonEmpty(value.period),
    resetsAt: isoTime(value.resets_at),
  };
}

/**
 * The agent-ready fields of an error body, undefined where the API left one
 * out. `retryAfterSeconds` prefers the body, then the `Retry-After` header,
 * then the older `retryAfter` body field; `requestId` prefers the body, then
 * the `X-Request-Id` header; `type` is derived from the status and code when
 * the API did not send it.
 */
/** A lone string wrapped, any other iterable as an array, else as given for the API to judge. */
export function asList(value: unknown): unknown {
  if (typeof value === "string") return [value];
  if (Array.isArray(value)) return value;
  if (typeof value === "object" && value !== null && Symbol.iterator in value) {
    return Array.from(value as Iterable<unknown>);
  }
  return value;
}

/**
 * Throws on values JSON.stringify would silently change rather than refuse:
 * non-finite numbers and undefined, function or symbol array entries become
 * null. Anything else encodable goes to the API as is.
 */
/** `param` is the top-level wire name `path` starts at. */
function rejectLossyJson(
  value: unknown,
  path: string,
  param: string,
  seen = new WeakSet<object>(),
): void {
  const refuse = (at: string, what: string): never => {
    throw new KeenableInvalidRequestError(
      `could not encode the search request: ${at} is ${what}, which JSON would send as null. Pass JSON-encodable arguments.`,
      { param },
    );
  };
  if (typeof value === "number") {
    if (!Number.isFinite(value)) refuse(path, String(value));
    return;
  }
  if (typeof value !== "object" || value === null) return;
  // Cycles are left for JSON.stringify to refuse.
  if (seen.has(value) || typeof (value as { toJSON?: unknown }).toJSON === "function") return;
  seen.add(value);
  if (Array.isArray(value)) {
    for (let i = 0; i < value.length; i++) {
      const item: unknown = value[i];
      const at = `${path}[${i}]`;
      if (item === undefined || typeof item === "function" || typeof item === "symbol") {
        refuse(at, item === undefined ? "undefined" : `a ${typeof item}`);
      }
      rejectLossyJson(item, at, param, seen);
    }
    return;
  }
  for (const [key, item] of Object.entries(value)) {
    rejectLossyJson(item, `${path}.${key}`, param, seen);
  }
}

export function errorDetails(
  status: number,
  body: Record<string, unknown> | undefined,
  headers: Headers | undefined,
): KeenableAPIErrorDetails {
  const b = body ?? {};
  const code = nonEmpty(b.code);
  const invalidFilter = status === 400 && b.error === "invalid_filter";
  return {
    code,
    type: nonEmpty(b.type) ?? deriveType(status, code),
    error: nonEmpty(b.error),
    fix: nonEmpty(b.fix),
    retryable: typeof b.retryable === "boolean" ? b.retryable : undefined,
    retryAfterSeconds:
      seconds(b.retry_after_seconds) ??
      retryAfterHeader(headers?.get("Retry-After")) ??
      seconds(b.retryAfter),
    requestId: nonEmpty(b.request_id) ?? nonEmpty(headers?.get("X-Request-Id")?.trim()),
    param: nonEmpty(b.param) ?? (invalidFilter ? nonEmpty(b.field) : undefined),
    limit: rateLimitInfo(b.limit),
    value: status === 400 ? nonEmpty(b.value) : undefined,
    reason: status === 400 ? nonEmpty(b.reason) : undefined,
    docsUrl: nonEmpty(b.docs_url),
  };
}
