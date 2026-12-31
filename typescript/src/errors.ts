/** Errors thrown by the Keenable SDK. */

/** Base class for every error thrown by this SDK. */
export class KeenableError extends Error {
  constructor(message: string) {
    super(message);
    this.name = new.target.name;
  }
}

/** The Keenable API could not be reached (DNS, TLS, timeout, ...). */
export class KeenableConnectionError extends KeenableError {}

/**
 * The Keenable API did not answer within the deadline (`timeoutMs`). A
 * `KeenableConnectionError`, so code that catches that keeps working.
 */
export class KeenableTimeoutError extends KeenableConnectionError {}

/**
 * The arguments passed to the SDK are invalid; no request was sent.
 *
 * `code` is always `"invalid_request"`, the same in every Keenable SDK. `param`
 * names the argument at fault, spelled as the API spells it (`"query"`,
 * `"url"`, `"max_retries"`, `"base_url"`, ...), and is `undefined` when no
 * single argument is.
 */
export class KeenableInvalidRequestError extends KeenableError {
  readonly code = "invalid_request";
  readonly param?: string;

  constructor(message: string, options: { param?: string } = {}) {
    super(message);
    this.param = options.param;
  }
}

/**
 * The limit a 429 hit, from the API's `limit` object. A field the API left out
 * is `undefined`.
 */
export interface RateLimitInfo {
  /** Who the limit counts: `"organization"`, `"ip"`, `"payer"` or `"agent"`. */
  scope?: string;
  /** The window length: `"second"` or `"hour"`. */
  window?: string;
  /** Requests allowed per window. */
  max?: number;
  /** ISO 8601 time when the window opens again. */
  resetsAt?: string;
}

/**
 * The spend limit an API key reached, from a 402's `spend_limit` object. A
 * field the API left out is `undefined`.
 */
export interface SpendLimitInfo {
  /** The limit in US dollars. */
  amountUsd?: number;
  /** What the limit covers: `"day"`, `"week"`, `"month"`, `"year"` or `"total"`. A newer API may send others. */
  period?: string;
  /** ISO 8601 time when the limit starts again; `undefined` when it does not. */
  resetsAt?: string;
}

/**
 * The category of an API error. Branch on it for coarse handling and on `code`
 * for the exact reason. A newer API may send a type not listed here, so the
 * field also accepts any string.
 */
export type KeenableErrorType =
  | "invalid_request_error"
  | "authentication_error"
  | "permission_error"
  | "billing_error"
  | "rate_limit_error"
  /** The page being fetched failed, not Keenable. */
  | "target_error"
  | "api_error";

/**
 * The agent-ready fields of an API error body. Each is `undefined` when the API
 * did not send it, which is the case for older responses.
 */
export interface KeenableAPIErrorDetails {
  /** Stable, machine-readable reason, e.g. `"rate_limit_per_second"`. Branch on this, not on the message. */
  code?: string;
  /**
   * The error's category. Derived from the status and `code` when the API did
   * not send it, so it is set on every response error.
   */
  type?: KeenableErrorType | (string & {});
  /** The API's short error title, e.g. `"Rate limit exceeded"`. */
  error?: string;
  /** One sentence on what to do next. */
  fix?: string;
  /** Whether sending the same request again can succeed. */
  retryable?: boolean;
  /** Seconds to wait before retrying: the body's `retry_after_seconds`, else the `Retry-After` header. */
  retryAfterSeconds?: number;
  /** Quote it when reporting a problem: the body's `request_id`, else the `X-Request-Id` header. */
  requestId?: string;
  /** The request parameter a 400 is about. */
  param?: string;
  /** The limit a 429 hit. */
  limit?: RateLimitInfo;
  /**
   * ISO 8601 time when the organization's free allowance renews, on a 402 when
   * the API sends it. Until then a retry returns the same 402, unless someone
   * adds credits.
   */
  renewsAt?: string;
  /**
   * The limit set on this API key, on a 402 with the code
   * `api_key_spend_limit_reached`.
   */
  spendLimit?: SpendLimitInfo;
  /**
   * What a 400 error (code `invalid_parameter`) rejected, when the API names
   * it; `param` names the parameter.
   * Usually the entry as sent, but a size cap reports the list's size
   * (`"2500 entries"` or `"more than 1000 distinct hosts"`) or the first 64
   * characters of an over-long entry followed by `"..."`.
   */
  value?: string;
  /** Why the API rejected `value`. */
  reason?: string;
  /**
   * The error's entry in the error reference,
   * `https://docs.keenable.ai/errors#<code>` with `_` written as `-`. Taken
   * from the body when it is such a link, else built from `code`; `undefined`
   * when there is no code.
   */
  docsUrl?: string;
}

const DOCS_URL = /^https:\/\/docs\.keenable\.ai\/errors#[a-z0-9-]+$/;
const CODE = /^[a-z0-9_]+$/;

/**
 * The error reference link: the body's when it is one, else built from the
 * code. Only a link into https://docs.keenable.ai/errors is passed on, so the
 * error never carries another URL from the response.
 */
function docsUrlFor(sent: unknown, code: unknown): string | undefined {
  // A per-page fetch error is not type-checked, so either may not be a string.
  if (typeof sent === "string" && DOCS_URL.test(sent)) return sent;
  if (typeof code === "string" && CODE.test(code)) {
    return `https://docs.keenable.ai/errors#${code.split("_").join("-")}`;
  }
  return undefined;
}

/**
 * The Keenable API returned a non-2xx response. The message ends with
 * `(code: <code>)` and `(request_id: <requestId>)` when the API sent them.
 */
export class KeenableAPIError extends KeenableError implements KeenableAPIErrorDetails {
  /** The HTTP status code of the response. */
  readonly statusCode: number;
  /**
   * The error detail, not the raw body: the first non-blank `message`, `error`
   * or `detail` string of a JSON object body, else the trimmed text of a
   * non-JSON body. `undefined` when neither has any.
   */
  readonly body?: string;
  readonly code?: string;
  readonly type?: KeenableErrorType | (string & {});
  readonly error?: string;
  readonly fix?: string;
  readonly retryable?: boolean;
  readonly retryAfterSeconds?: number;
  readonly requestId?: string;
  readonly param?: string;
  readonly limit?: RateLimitInfo;
  readonly renewsAt?: string;
  readonly spendLimit?: SpendLimitInfo;
  readonly value?: string;
  readonly reason?: string;
  readonly docsUrl?: string;

  constructor(
    message: string,
    statusCode: number,
    body?: string,
    details: KeenableAPIErrorDetails = {},
  ) {
    super(message);
    this.statusCode = statusCode;
    this.body = body;
    this.code = details.code;
    this.type = details.type;
    this.error = details.error;
    this.fix = details.fix;
    this.retryable = details.retryable;
    this.retryAfterSeconds = details.retryAfterSeconds;
    this.requestId = details.requestId;
    this.param = details.param;
    this.limit = details.limit;
    this.renewsAt = details.renewsAt;
    this.spendLimit = details.spendLimit;
    this.value = details.value;
    this.reason = details.reason;
    this.docsUrl = docsUrlFor(details.docsUrl, details.code);
  }
}

/** The API key was rejected (HTTP 401/403). */
export class KeenableAuthError extends KeenableAPIError {}

/**
 * The rate limit was exceeded (HTTP 429).
 *
 * Keyless requests share a lower hourly cap. Setting `KEENABLE_API_KEY` lifts
 * it. Without a key, requests to some sites fail with the code
 * `public_domain_requires_api_key`, and only a key helps. Otherwise wait `retryAfterSeconds`
 * before retrying; `limit` says which limit was hit.
 */
export class KeenableRateLimitError extends KeenableAPIError {}

/**
 * The organization has no credits left, the API key reached its own spend
 * limit, or the API asked for a payment this SDK cannot make (HTTP 402).
 *
 * Retrying returns the same error until the free allowance renews, at
 * `renewsAt` when the API sends it, or a human with console access adds
 * credits. The SDK does not expose billing, checkout or payment-offer details.
 *
 * With the code `api_key_spend_limit_reached` the organization may still have
 * credits: only this API key is stopped, until `spendLimit.resetsAt` or until
 * an admin raises its limit. The message is then the API's own.
 */
export class KeenableInsufficientCreditsError extends KeenableAPIError {}

/** Alias of {@link KeenableInsufficientCreditsError}, the name the docs use. */
export const KeenableCreditsError = KeenableInsufficientCreditsError;
/** Alias of {@link KeenableInsufficientCreditsError}, the name the docs use. */
export type KeenableCreditsError = KeenableInsufficientCreditsError;

/**
 * A webhook delivery failed `verifyWebhook`: the signature did not match, a
 * header was missing, the timestamp was too far from now, or the signed body
 * was not a JSON object. Answer such a request with a 400 and do not act on it.
 */
export class WebhookVerificationError extends KeenableError {}
