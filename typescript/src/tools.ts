/**
 * Ready-made tool definitions for OpenAI-compatible tool calling.
 *
 * Every major inference API (Cerebras, OpenAI, and anything speaking the same
 * schema) takes tools in this shape, so these can be passed straight into a
 * `chat.completions.create({ tools })` call.
 */

import {
  DEFAULT_CONTEXT_MAX_CHARS,
  type FetchError,
  isRetryable,
  type Keenable,
  type Page,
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

export const SEARCH_TOOL: ToolDefinition = {
  type: "function",
  function: {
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
  },
};

export const FETCH_TOOL: ToolDefinition = {
  type: "function",
  function: {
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
  },
};

export const TOOLS: ToolDefinition[] = [SEARCH_TOOL, FETCH_TOOL];

function parseArguments(args: string | Record<string, unknown>): Record<string, unknown> {
  // An array is `typeof "object"` but carries no named arguments, so let it
  // fall through to the same rejection a JSON array gets below.
  if (typeof args === "object" && args !== null && !Array.isArray(args)) return args;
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

function requireString(value: unknown, message: string): string {
  const text = nonEmpty(value);
  if (text === undefined) throw new KeenableInvalidRequestError(message);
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
    throw new KeenableInvalidRequestError(`${filter.wire} must be ${choices}. Pass a JSON string, or leave it out.`);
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
    throw new KeenableInvalidRequestError("keenable_fetch needs 'urls': a list of 1 to 20 URLs");
  }
  return urls as string[];
}

function pageError(e: FetchError): KeenableAPIError {
  const { message, error, status, ...details } = e;
  return new KeenableAPIError(message ?? error, status, message, { error, ...details });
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
): string {
  const fetched = pages.filter((page): page is Page => page !== undefined && page !== REFUSED_URL);
  if (fetched.length === 0) {
    throw new KeenableAPIError("the Keenable API returned no result for the URL", 200);
  }
  const failed = fetched.filter((page) => page.error);
  if (failed.length === fetched.length && failed[0]?.error) throw pageError(failed[0].error);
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

/** Options for `runToolCall`: transport settings, and the host's URL policy. */
export interface ToolCallOptions extends RequestOptions {
  /**
   * Asked about each URL a `keenable_fetch` call names, before anything is
   * sent. Return `false` to refuse it: a refused URL is not fetched and comes
   * back to the model as a failed block with code `url_not_allowed`. Use it to
   * keep a model that has private data in context from sending it out in a URL.
   */
  allowUrl?: (url: string) => boolean;
}

/**
 * Execute one tool call and return the string to send back as the result.
 *
 * Pass the tool name and raw arguments straight from the model's response; the
 * return value is ready to attach to a `role: "tool"` message, rendered as the
 * same numbered, citable block for both tools. A URL that failed while others
 * were read becomes an error block; if none was read, its error is thrown.
 * Hand a thrown error back to the model with `toolErrorResult`.
 *
 * `options` carries your transport settings, such as `signal`: abort it to stop
 * the call and any pending retry when your agent loop stops. `allowUrl` is the
 * host's URL policy for `keenable_fetch`.
 */
export async function runToolCall(
  client: Keenable,
  name: string,
  args: string | Record<string, unknown>,
  options: ToolCallOptions = {},
): Promise<string> {
  const { allowUrl, ...requestOptions } = options;
  const parsed = parseArguments(args);

  if (name === "keenable_search") {
    const query = requireString(parsed.query, "keenable_search needs a 'query'");
    const response = await client.search(query, {
      ...requestOptions,
      ...toolFilterOptions(parsed),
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
    const allowed = urls.map((url) => !allowUrl || allowUrl(url) === true);
    const send = urls.filter((_, i) => allowed[i]);
    if (send.length === 0) {
      throw new KeenableInvalidRequestError(
        "keenable_fetch: the host's URL policy does not allow any of these URLs",
      );
    }
    const response = await client.fetch(send, {
      ...requestOptions,
      ...fetchOptions,
    } as FetchOptions);
    let next = 0;
    const pages = urls.map((_, i) => (allowed[i] ? response.results[next++] : REFUSED_URL));
    return pagesContext(urls, pages, fetchOptions.maxChars);
  }

  throw new KeenableInvalidRequestError(`unknown Keenable tool: ${JSON.stringify(name)}`);
}

/**
 * Render an error from `runToolCall` as the tool result to send back to the
 * model: a JSON object with `error` (a stable code), `message`, and, when set,
 * `status`, `retryable`, `retry_after_seconds`, `fix` and `request_id`. The
 * model can then retry, change its arguments or try another source.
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
    result.message = error.body?.trim() || error.error || error.message;
    result.status = error.statusCode;
    result.retryable = isRetryable(error);
    if (error.retryAfterSeconds !== undefined) result.retry_after_seconds = error.retryAfterSeconds;
    if (error.fix) result.fix = error.fix;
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
