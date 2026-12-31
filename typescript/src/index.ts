/**
 * Keenable: web search and page fetch for AI agents.
 *
 * Keyless by default. `new Keenable()` searches and fetches with no account.
 * An API key gives your organization its own rate limit, and Monitors need one.
 *
 * ```ts
 * import { Keenable } from "keenable";
 *
 * const keenable = new Keenable();
 * const results = await keenable.search("fastest inference providers 2026");
 * console.log(results.toContext());
 * ```
 */

export {
  DEFAULT_BASE_URL,
  DEFAULT_CONTEXT_MAX_CHARS,
  DEFAULT_CONTEXT_MAX_SNIPPET_CHARS,
  Keenable,
  Page,
  SearchResponse,
  VERSION,
} from "./client.js";
export type { FetchError, FetchResponse } from "./client.js";
export {
  KeenableAPIError,
  KeenableAuthError,
  KeenableConnectionError,
  KeenableCreditsError,
  KeenableError,
  KeenableInsufficientCreditsError,
  KeenableInvalidRequestError,
  KeenableRateLimitError,
  KeenableTimeoutError,
  WebhookVerificationError,
} from "./errors.js";
export type { KeenableAPIErrorDetails, KeenableErrorType, RateLimitInfo, SpendLimitInfo } from "./errors.js";
export {
  ANTHROPIC_TOOLS,
  FETCH_TOOL,
  GEMINI_TOOLS,
  SEARCH_TOOL,
  TOOLS,
  runToolCall,
  toolErrorResult,
} from "./tools.js";
export type {
  AnthropicToolDefinition,
  GeminiToolDefinition,
  ToolCallOptions,
  ToolDefinition,
  ToolInputSchema,
} from "./tools.js";
export type {
  Billing,
  BillingAccount,
  BillingPrice,
  FeedbackOptions,
  FeedbackRating,
  FeedbackResultLabel,
  FeedbackTarget,
  FeedbackTargetType,
  BillingPriceVariant,
  Identity,
  Money,
  KeenableOptions,
  FetchOptions,
  RequestOptions,
  SearchOptions,
  SearchRequest,
  SearchResult,
  SearchWarning,
  ToContextOptions,
  Usage,
} from "./types.js";
export { Monitors } from "./monitors.js";
export type {
  BulkAction,
  BulkFilter,
  BulkResult,
  DeliveryList,
  ListPage,
  Monitor,
  MonitorBulkParams,
  MonitorCreateCommonParams,
  MonitorCreateParams,
  MonitorDelivery,
  MonitorDiff,
  MonitorDisabledReason,
  MonitorEvent,
  MonitorList,
  MonitorListParams,
  MonitorPageParams,
  MonitorPageSensitivity,
  MonitorPageTarget,
  MonitorPageCreateParams,
  MonitorPageTargetParams,
  MonitorResult,
  MonitorResultsParams,
  MonitorResultChange,
  MonitorRun,
  MonitorRunChanges,
  MonitorRunOutput,
  MonitorRunOutputError,
  MonitorRunStatus,
  MonitorSchedule,
  MonitorScheduleParams,
  MonitorSearch,
  MonitorSearchCreateParams,
  MonitorSearchParams,
  MonitorStats,
  MonitorStatus,
  MonitorType,
  MonitorUpdateParams,
  MonitorVersion,
  MonitorVersionsParams,
  MonitorWebhook,
  MonitorWebhookParams,
  ResultList,
  RunList,
  VersionList,
} from "./monitors.js";
export { DEFAULT_WEBHOOK_TOLERANCE_SECONDS, verifyWebhook } from "./webhooks.js";
export type {
  VerifyWebhookOptions,
  WebhookEvent,
  WebhookEventData,
  WebhookHeaders,
} from "./webhooks.js";

export * from "./live-monitors.js";
