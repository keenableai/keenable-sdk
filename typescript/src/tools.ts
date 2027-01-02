/**
 * Ready-made tool definitions for tool calling, in three formats.
 *
 * `TOOLS` is the OpenAI-compatible Chat Completions shape that most inference
 * APIs (Cerebras, OpenAI, Mistral, Ollama, vLLM and anything speaking the same
 * schema) take, so it can be passed straight into a
 * `chat.completions.create({ tools })` call. `ANTHROPIC_TOOLS` is the same two
 * tools in the Anthropic Messages shape and `GEMINI_TOOLS` in the Gemini
 * Interactions API shape. `runToolCall` takes a call from any of them.
 */

import {
  asList,
  checkFetchString,
  DEFAULT_CONTEXT_MAX_CHARS,
  FETCH_KEYLESS_MAX_URLS,
  FETCH_MAX_URLS,
  errorDetails,
  isoTime,
  type FetchError,
  type FetchResponse,
  isRetryable,
  KEY_SPEND_LIMIT,
  KEY_SPEND_LIMIT_LABEL,
  dollars,
  spendLimitInfo,
  type Keenable,
  neverRetried,
  paymentMessage,
  type Page,
  rejectPrivateFetchTarget,
} from "./client.js";
import {
  KeenableAPIError,
  KeenableConnectionError,
  KeenableInvalidRequestError,
  KeenableTimeoutError,
} from "./errors.js";
import { type Filter, TOOL_FILTERS, toolProperties } from "./filters.js";
import { nonEmpty } from "./internal.js";
import type { FetchOptions, RequestOptions, SearchOptions } from "./types.js";

/** An OpenAI-compatible function tool definition. */
export interface ToolDefinition {
  type: "function";
  function: {
    name: string;
    description: string;
    parameters: Record<string, unknown>;
  };
}

/**
 * The JSON Schema of a tool's arguments: always an object. Typed this precisely
 * so `ANTHROPIC_TOOLS` and `GEMINI_TOOLS` fit the provider SDKs' tool types
 * without a cast.
 */
export interface ToolInputSchema {
  type: "object";
  properties: Record<string, unknown>;
  required: string[];
  [key: string]: unknown;
}

/** One tool, before it is put in a provider's shape. */
interface ToolSpec {
  name: string;
  description: string;
  parameters: ToolInputSchema;
}

// Builders, not constants: each format gets its own schema objects.
const searchSpec = (): ToolSpec => ({
  name: "keenable_search",
  description:
    "Search the web for current information. Returns ranked pages with their " +
    "title, URL and extracted page text. Use this whenever the answer depends " +
    "on recent events or facts you are unsure about.",
  parameters: {
    type: "object",
    properties: {
      query: {
        type: "string",
        description:
          "What to look for, described in natural language rather than keywords.",
      },
      // Only the filters marked tool-exposed; see filters.ts.
      ...toolProperties(),
    },
    required: ["query"],
  },
});

const fetchSpec = (): ToolSpec => ({
  name: "keenable_fetch",
  description:
    "Fetch up to 20 web pages and return each one's main content as markdown. " +
    "Use after keenable_search when a search snippet is not enough. Add a prompt " +
    "to get back only the part you need from long pages.",
  parameters: {
    type: "object",
    properties: {
      urls: {
        type: "array",
        items: { type: "string" },
        minItems: 1,
        maxItems: 20,
        description: "The URLs of the pages to read, 1 to 20.",
      },
      max_chars: {
        type: "integer",
        minimum: 1,
        description: "The most characters of content to return for each page.",
      },
      prompt: {
        type: "string",
        description:
          "An instruction applied to every page; each page's content is then only " +
          "the answer to it. Use it to get one detail from long pages.",
      },
      max_age_hours: {
        type: "number",
        minimum: -1,
        maximum: 720,
        description:
          "How old Keenable's stored copy may be, in hours; an older copy is read " +
          "again from the source. 0 reads every page live. -1 reads only the stored " +
          "copy, never the live page; other negative values are refused.",
      },
    },
    required: ["urls"],
  },
});

const specs = (): ToolSpec[] => [searchSpec(), fetchSpec()];

export const SEARCH_TOOL: ToolDefinition = { type: "function", function: searchSpec() };

export const FETCH_TOOL: ToolDefinition = { type: "function", function: fetchSpec() };

export const TOOLS: ToolDefinition[] = [SEARCH_TOOL, FETCH_TOOL];

/** A tool in the Anthropic Messages API shape: the schema goes under `input_schema`. */
export interface AnthropicToolDefinition {
  name: string;
  description: string;
  input_schema: ToolInputSchema;
}

/** A function tool in the Gemini Interactions API shape: flat, with `type: "function"`. */
export interface GeminiToolDefinition {
  type: "function";
  name: string;
  description: string;
  parameters: ToolInputSchema;
}

/**
 * `TOOLS` in the Anthropic Messages API shape, for `messages.create({ tools })`.
 * Pass each `tool_use` block's `name` and `input` to `runToolCall`.
 * Each of `TOOLS`, `ANTHROPIC_TOOLS` and `GEMINI_TOOLS` has its own copy of
 * the schemas, so changing one in place leaves the others as they are.
 */
export const ANTHROPIC_TOOLS: AnthropicToolDefinition[] = specs().map((spec) => ({
  name: spec.name,
  description: spec.description,
  input_schema: spec.parameters,
}));

/**
 * `TOOLS` in the Gemini Interactions API shape, for `interactions.create({ tools })`.
 * Pass each `function_call` step's `name` and `arguments` to `runToolCall`.
 * For `generateContent`, make a function declaration of each entry's `name`,
 * `description` and `parameters`, the last as `parametersJsonSchema`.
 */
export const GEMINI_TOOLS: GeminiToolDefinition[] = specs().map((spec) => ({
  type: "function",
  name: spec.name,
  description: spec.description,
  parameters: spec.parameters,
}));

function parseArguments(args: unknown): Record<string, unknown> {
  // An array is `typeof "object"` but carries no named arguments, so let it
  // fall through to the same rejection a JSON array gets below.
  if (typeof args === "object" && args !== null && !Array.isArray(args)) {
    return args as Record<string, unknown>;
  }
  if (typeof args !== "string") {
    throw new KeenableInvalidRequestError(
      `tool call arguments must be a JSON string or an object, got ${typeof args}`,
    );
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(args || "{}");
  } catch {
    throw new KeenableInvalidRequestError(
      `tool call arguments are not valid JSON: ${JSON.stringify(args)}`,
    );
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new KeenableInvalidRequestError(
      `tool call arguments must be a JSON object, got ${JSON.stringify(parsed)}`,
    );
  }
  return parsed as Record<string, unknown>;
}

function requireString(value: unknown, message: string, param: string): string {
  const text = nonEmpty(value);
  if (text === undefined) throw new KeenableInvalidRequestError(message, { param });
  return text;
}

// A model's null and "" are unset; search() would send a list filter's "" as [""].
function toolValue(filter: Filter, value: unknown): unknown {
  // false is the default. search() rejects anything but a boolean.
  if (filter.jsonType === "boolean") {
    return value === false || value === "" || value === null ? undefined : value;
  }
  if (filter.enum && value !== null && value !== undefined && typeof value !== "string") {
    const choices = filter.enum.map((v) => `"${v}"`).join(" or ");
    throw new KeenableInvalidRequestError(`${filter.wire} must be ${choices}. Pass a JSON string, or leave it out.`, { param: filter.wire });
  }
  if (filter.jsonType !== "array") return nonEmpty(value);
  return value === "" || value === null ? undefined : value;
}

/** Keep only the filters the tool schema actually offers the model. */
function toolFilterOptions(args: Record<string, unknown>): SearchOptions {
  const options: Record<string, unknown> = {};
  for (const filter of TOOL_FILTERS) {
    const value = toolValue(filter, args[filter.wire]);
    if (value !== undefined) options[filter.option] = value;
  }
  return options as SearchOptions;
}

const FETCH_TOOL_OPTIONS = [
  ["max_chars", "maxChars"],
  ["prompt", "prompt"],
  ["max_age_hours", "maxAgeHours"],
] as const;

/** The `urls` a model sent: 1 to 20 non-blank strings. */
function fetchUrls(args: Record<string, unknown>): string[] {
  const raw = args.urls;
  const urls: unknown = typeof raw === "string" ? [raw] : raw;
  if (
    !Array.isArray(urls) ||
    urls.length === 0 ||
    !urls.every((url) => nonEmpty(url) !== undefined)
  ) {
    throw new KeenableInvalidRequestError("keenable_fetch needs 'urls': a list of 1 to 20 URLs", { param: "urls" });
  }
  // A copy, taken once: the policy, the request and the numbering all read
  // it, so a caller changing its list while the call is out changes nothing.
  return [...(urls as string[])];
}

/**
 * A possible dot in a host as the API reads it: `.`, any `%` (the API decodes
 * the host, and `%2e` or `%E3%80%82` become dots), or a non-ASCII character it
 * may map to one.
 */
const HOST_DOT = /[.%]|[^\x00-\x7f]/;

/**
 * The URL the API would fetch for a search `query` instead of searching, or
 * undefined when it searches. Wider than the API's own check, which parses the
 * URL, so a query it would fetch is never missed. `\s` and `trim` match the
 * whitespace the API's check uses.
 */
function urlQueryTarget(query: string, excludeDomains: unknown): string | undefined {
  if (Array.isArray(excludeDomains) && excludeDomains.length > 0) return undefined;
  let candidate = query.trim();
  if (/\s/.test(candidate) || !candidate.includes(".")) return undefined;
  if (/^site:/i.test(candidate)) candidate = candidate.slice("site:".length);
  const scheme = /^https?:\/\//i.exec(candidate)?.[0];
  const rest = scheme ? candidate.slice(scheme.length) : candidate;
  if (!scheme && !/[/\\]/.test(rest.split(/[?#]/, 1)[0]!)) return undefined;
  const host = rest.split(/[/\\?#]/, 1)[0]!;
  if (!HOST_DOT.test(host)) return undefined;
  return scheme ? candidate : `https://${candidate}`;
}

/** Errors made from a failed page's entry rather than from an HTTP answer. */
const PAGE_ERRORS = new WeakSet<KeenableAPIError>();

/**
 * A failed page's error, its fields read by type as an HTTP error body's are
 * (a code that is not a string is dropped), with `type` derived from the
 * status and code when the page did not send one.
 */
function pageError(e: FetchError, requestId: string | undefined): KeenableAPIError {
  const record = e as unknown as Record<string, unknown>;
  const status = typeof record.status === "number" ? record.status : 0;
  const details = errorDetails(status, record, undefined);
  // The page came in a fetch response: its request id is the one to report.
  details.requestId ??= requestId;
  if (status === 402) details.spendLimit = spendLimitInfo(record.spend_limit);
  const message = nonEmpty(record.message);
  const keyLimit = status === 402 && details.code === KEY_SPEND_LIMIT;
  const error = new KeenableAPIError(
    message ?? details.error ?? (keyLimit ? KEY_SPEND_LIMIT_LABEL : `Keenable API error (${status})`),
    status,
    message,
    details,
  );
  PAGE_ERRORS.add(error);
  return error;
}

interface FailedBlock {
  message: string;
  status?: number;
  code?: string;
  retryable?: boolean;
  fix?: string;
}

/** `[n] <url> - failed: <message> (status, code, retryable) Fix: <fix>`. */
function failedBlock(n: number, url: string, failure: FailedBlock): string {
  const parts: string[] = [];
  if (failure.status !== undefined) parts.push(`status: ${failure.status}`);
  if (failure.code) parts.push(`code: ${failure.code}`);
  if (failure.retryable !== undefined) parts.push(`retryable: ${failure.retryable}`);
  let block = `[${n}] ${url} - failed: ${failure.message}`;
  if (parts.length > 0) block += ` (${parts.join(", ")})`;
  if (failure.fix) block += ` Fix: ${failure.fix}`;
  return block;
}

/** Marks a URL the host's URL policy refused. */
const REFUSED_URL = Symbol("refused");

const REFUSED: FailedBlock = {
  message: "the host's URL policy does not allow this URL",
  code: "url_not_allowed",
  retryable: false,
};

/**
 * Each page as a numbered, citable block and a failed or refused URL as an
 * error block; thrown only when no URL could be read.
 */
function pagesContext(
  urls: string[],
  pages: (Page | typeof REFUSED_URL | undefined)[],
  maxChars: unknown,
  requestId: string | undefined,
): string {
  const fetched = pages.filter((page): page is Page => page !== undefined && page !== REFUSED_URL);
  if (fetched.length === 0) {
    throw new KeenableAPIError("the Keenable API returned no result for the URL", 200);
  }
  const failed = fetched.filter((page) => page.error);
  if (failed.length === fetched.length && failed[0]?.error) throw pageError(failed[0].error, requestId);
  // The API already cut each page to max_chars; leave room for its header.
  // Without max_chars, the default budget is split across the pages.
  const budget =
    typeof maxChars === "number" && Number.isInteger(maxChars)
      ? maxChars + 1_000
      : Math.max(Math.floor(DEFAULT_CONTEXT_MAX_CHARS / urls.length), 1_000);
  return urls
    .map((url, i) => {
      const page = pages[i];
      if (page === REFUSED_URL) return failedBlock(i + 1, url, REFUSED);
      if (!page) return failedBlock(i + 1, url, { message: "the Keenable API returned no result for the URL" });
      if (!page.error) {
        return `[${i + 1}]${page.toContext({ maxChars: budget }).slice("[1]".length)}`;
      }
      const e = page.error;
      return failedBlock(i + 1, page.url, {
        message: e.message ?? e.error ?? "the page could not be read",
        status: e.status,
        code: e.code,
        retryable: e.retryable,
        fix: e.fix,
      });
    })
    .join("\n\n");
}

/**
 * One slot per URL sent, by its position in the API's `results` list.
 * `fetch()` leaves out entries that are not objects, so when the raw list
 * holds one, pages are matched back through it: a `null` entry leaves
 * its URL without a page instead of moving a later page into its slot.
 */
function sentSlots(response: FetchResponse, sent: number): (Page | undefined)[] {
  const entries = response.raw?.results;
  const isObject = (entry: unknown) => entry !== null && typeof entry === "object" && !Array.isArray(entry);
  // Only the API's own list can hold an entry that is not an object, so the
  // page count alone can't tell: an extra entry would hide a missing one.
  if (!Array.isArray(entries) || entries.every(isObject)) return response.results;
  let next = 0;
  return entries
    .slice(0, sent)
    .map((entry) => (isObject(entry) ? response.results[next++] : undefined));
}

/** Run `fn`; a refused target is in the tool's `urls`, not fetch()'s `url`. */
function urlsParam<T>(fn: () => T): T {
  const rename = (error: unknown): never => {
    if (error instanceof KeenableInvalidRequestError && error.param === "url") {
      throw new KeenableInvalidRequestError(error.message, { param: "urls" });
    }
    throw error;
  };
  try {
    const result = fn();
    return (result instanceof Promise ? result.catch(rename) : result) as T;
  } catch (error) {
    return rename(error);
  }
}

/** Options for `runToolCall`: transport settings, and the host's URL policy. */
export interface ToolCallOptions extends RequestOptions {
  /**
   * Asked about each URL a `keenable_fetch` call names, before anything is
   * sent. Return `false` to refuse it: a refused URL is not fetched and comes
   * back to the model as a failed block with code `url_not_allowed`. Use it to
   * keep a model that has private data in context from sending it out in a URL.
   * Before it is asked, the whole list is checked as `fetch()` would: a
   * malformed URL or more URLs than the API takes throws and sends nothing.
   *
   * Also asked about a `keenable_search` query that is a single URL (with or
   * without `https://`, and no `exclude_domains`), since Keenable fetches that
   * page instead of searching. A refused one throws
   * `KeenableInvalidRequestError` and sends nothing. The URL first goes
   * through `fetch()`'s target check; one it refuses (a percent-encoded or backslash host,
   * a private address) throws without asking the policy. Only `true` allows.
   */
  allowUrl?: ((url: string) => boolean) | undefined;
}

/**
 * Execute one tool call and return the string to send back as the result.
 *
 * Pass the tool name and arguments straight from the model's response: the
 * JSON string of an OpenAI-compatible `function.arguments`, or the decoded
 * object of an Anthropic `tool_use` block's `input` or a Gemini
 * `function_call`'s `arguments`. `args` is `unknown` so those pass without a
 * cast; anything but a JSON object string or an object throws
 * `KeenableInvalidRequestError`. The return value is ready to send back as the
 * tool result (a `role: "tool"` message, a `tool_result` block, a
 * `function_result`), rendered as the same numbered, citable block for both tools. A URL that failed while others
 * were read becomes an error block; if none was read, its error is thrown.
 * Hand a thrown error back to the model with `toolErrorResult`.
 *
 * `options` carries your transport settings, such as `signal`: abort it to stop
 * the call and any pending retry when your agent loop stops. `allowUrl` is the
 * host's URL policy for `keenable_fetch`, and for a `keenable_search` query
 * that is a URL.
 */
export async function runToolCall(
  client: Keenable,
  name: string,
  args: unknown,
  options: ToolCallOptions = {},
): Promise<string> {
  const allowUrl = options.allowUrl;
  // Read the transport settings rather than spreading options: a spread drops
  // inherited properties such as a getter on a class, and would pass on any
  // other field (a `prompt`, a filter) as if the model had asked for it.
  const requestOptions: RequestOptions = {
    signal: options.signal,
    timeoutMs: options.timeoutMs,
    maxRetries: options.maxRetries,
    headers: options.headers,
  };
  const parsed = parseArguments(args);

  if (name === "keenable_search") {
    const query = requireString(parsed.query, "keenable_search needs a 'query'", "query");
    const filters = toolFilterOptions(parsed);
    // Converted once, so the policy decision and the request see the same list.
    if (filters.excludeDomains !== undefined) {
      filters.excludeDomains = asList(filters.excludeDomains) as SearchOptions["excludeDomains"];
    }
    if (allowUrl) {
      const target = urlQueryTarget(query, filters.excludeDomains);
      if (target !== undefined) {
        try {
          // A percent-encoded host is decoded differently by URL parsers, so
          // the policy and the API could read different hosts: refuse it.
          if (/^https?:\/\/([^/\\?#]*)/i.exec(target)?.[1]?.includes("%")) throw new Error();
          rejectPrivateFetchTarget(target);
        } catch {
          throw new KeenableInvalidRequestError(
            "keenable_search: this URL query is not one the SDK would fetch; search with words instead",
            { param: "query" },
          );
        }
      }
      if (target !== undefined && allowUrl(target) !== true) {
        throw new KeenableInvalidRequestError(
          "keenable_search: the host's URL policy does not allow this URL; search with words instead",
          { param: "query" },
        );
      }
    }
    const response = await client.search(query, {
      ...requestOptions,
      ...filters,
    });
    return response.toContext();
  }

  if (name === "keenable_fetch") {
    const fetchOptions: Record<string, unknown> = {};
    for (const [wire, option] of FETCH_TOOL_OPTIONS) {
      const value = parsed[wire];
      if (value !== undefined && value !== null && value !== "") fetchOptions[option] = value;
    }
    const urls = fetchUrls(parsed);
    if (allowUrl) {
      // Check the whole list as fetch() would before the policy: a refused
      // entry must not hide a malformed URL, and the API only counts the URLs
      // it is sent.
      const limit = client.keyless ? FETCH_KEYLESS_MAX_URLS : FETCH_MAX_URLS;
      if (urls.length > limit) {
        throw new KeenableInvalidRequestError(
          `fetch() takes at most ${limit} URLs ${client.keyless ? "without" : "with"} an API key, got ${urls.length}`,
          { param: "urls" },
        );
      }
      urls.forEach((url) => urlsParam(() => checkFetchString(url)));
    }
    const allowed = urls.map((url) => !allowUrl || allowUrl(url) === true);
    const send = urls.filter((_, i) => allowed[i]);
    if (send.length === 0) {
      throw new KeenableInvalidRequestError(
        "keenable_fetch: the host's URL policy does not allow any of these URLs",
        { param: "urls" },
      );
    }
    const response = await urlsParam(() =>
      client.fetch(send, {
        ...requestOptions,
        ...fetchOptions,
      } as FetchOptions),
    );
    const served = sentSlots(response, send.length);
    let next = 0;
    const pages = urls.map((_, i) => (allowed[i] ? served[next++] : REFUSED_URL));
    return pagesContext(urls, pages, fetchOptions.maxChars, response.requestId);
  }

  throw new KeenableInvalidRequestError(`unknown Keenable tool: ${JSON.stringify(name)}`);
}

/** The error's own message, without the `(code: …)` and `(request_id: …)` tail. */
function withoutTail(error: KeenableAPIError): string {
  let message = error.message;
  for (const tail of [` (request_id: ${error.requestId})`, ` (code: ${error.code})`]) {
    if (message.endsWith(tail)) message = message.slice(0, -tail.length);
  }
  return message;
}

/**
 * Render an error from `runToolCall` as the tool result to send back to the
 * model: a JSON object with `error` (a stable code), `message`, and, when set,
 * `status`, `retryable`, `retry_after_seconds`, `fix` and `request_id`. The
 * model can then retry, change its arguments or try another source.
 * `retryable` is whether sending the request again can succeed, after waiting
 * `retry_after_seconds` when it is set, however long: the client's 60-second
 * cap on waiting is about not blocking the caller, not about whether a retry
 * helps. It is never true for a `payment_*` code or a target error other than
 * `target_timeout`; a failed page's error gets its `type` from its status and
 * code, as an HTTP error does. A 402, from the API or on a failed page, keeps
 * the SDK's own message and no `fix`, as the API's text links to billing or
 * checkout pages; `renews_at` says when the free allowance renews, if the API
 * sent it. A 402 for the API key's own spend limit
 * (`api_key_spend_limit_reached`) has the API's message and `fix`, and
 * `spend_limit`, if the API sent it.
 *
 * ```ts
 * try {
 *   content = await runToolCall(keenable, call.function.name, call.function.arguments);
 * } catch (error) {
 *   content = toolErrorResult(error);
 * }
 * ```
 */
export function toolErrorResult(error: unknown): string {
  const result: Record<string, unknown> = {};
  if (error instanceof KeenableAPIError) {
    result.error = error.code ?? error.type ?? "api_error";
    const payment = error.statusCode === 402;
    const keyLimit = payment && error.code === KEY_SPEND_LIMIT;
    // The API's own text is passed on, except on a 402 that is not about the key's limit.
    const apiText = !payment || keyLimit;
    if (!apiText && PAGE_ERRORS.has(error)) {
      result.message = paymentMessage(error.code?.startsWith("payment_") ? error.code : undefined, undefined);
    } else {
      result.message = apiText ? error.body?.trim() || error.error || error.message : withoutTail(error);
    }
    // A failed page without a status has none: 0 only marks it missing.
    if (!(PAGE_ERRORS.has(error) && error.statusCode === 0)) result.status = error.statusCode;
    result.retryable = isRetryable(error) && !neverRetried(error);
    if (error.retryAfterSeconds !== undefined) result.retry_after_seconds = error.retryAfterSeconds;
    // A caller can build an error, so check the time here too.
    const renewsAt = payment ? isoTime(error.renewsAt) : undefined;
    if (renewsAt) result.renews_at = renewsAt;
    if (keyLimit && error.spendLimit) {
      const { amountUsd, period, resetsAt } = error.spendLimit;
      result.spend_limit = { amount_usd: dollars(amountUsd), period, resets_at: isoTime(resetsAt) };
    }
    if (error.fix && apiText) result.fix = error.fix;
    if (error.requestId) result.request_id = error.requestId;
  } else if (error instanceof KeenableInvalidRequestError) {
    result.error = "invalid_request";
    result.message = error.message;
    result.retryable = false;
  } else if (error instanceof KeenableConnectionError) {
    result.error = error instanceof KeenableTimeoutError ? "timeout" : "connection";
    result.message = error.message;
    result.retryable = isRetryable(error);
  } else {
    result.error = "tool_error";
    result.message = error instanceof Error ? error.message : String(error);
  }
  return JSON.stringify(result);
}
