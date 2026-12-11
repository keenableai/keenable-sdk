# Changelog

## Unreleased

## 0.7.0

- **Added:** `anthropic_tools()` (`Vec<AnthropicToolDefinition>`) and `gemini_tools()` (`Vec<GeminiToolDefinition>`): `keenable_search` and `keenable_fetch` in the Anthropic Messages shape (`name`, `description`, `input_schema`) and the Gemini Interactions API shape (`type: "function"`, `name`, `description`, `parameters`), built from `tools()` so the definitions are the same. `run_tool_call` already takes an Anthropic `tool_use` block's `input` and a Gemini function call's `arguments` as a `serde_json::Value`.
- **Deprecated:** the docs of `monitors_v1()` and the v1 `Monitors`, `Monitor`, `MonitorResult` and `MonitorDelivery` say they are deprecated (the v1 Monitors API is removed on 9 March 2027) and name the v2 type to use (`LiveMonitors`, `LiveMonitor`, `LiveResult`, `LiveDelivery`). They have no `#[deprecated]` attribute, so builds with `-D warnings` keep compiling.
- **Changed:** the README says which type names are v1 and which are v2 (`LiveMonitor`, `LiveDelivery`, `LiveResult`).
- **Changed:** the README links the Keenable Discord community and X account.

## 0.6.0

- **Changed (breaking):** The primary monitors client now uses Live Monitors v2. Use `monitors_v1()` for v1 topic and page monitors. V2 supports bulk operations, delivery usage and result pagination.
- **Changed (breaking):** `LiveSchedule` is an enum: `Live` (sent and read as `"live"`), `Interval(String)` or `Cron { cron, timezone }`; decoding `"schedule":"live"` no longer fails. A `None` schedule on create is left out and delivers every 10 minutes.
- **Added:** `snippet_max_length` on `LiveCreateParams` and `LiveMonitor` (180 to 10,000 characters; `None` for the snippet's own length).
- **Added:** `LiveMonitor::deleted_at`; `status` can be `deleted`. `delete` returns the deleted monitor with `deleted_at` and `restorable_until`; `restore` brings it back until then.
- **Changed (breaking):** `delete_many` returns a `LiveBulkDeleteResult` with `data`, the deleted monitors; `update_many` returns a `LiveBulkUpdateResult` (it was `LiveBulkResult`).
- **Changed (breaking):** `LiveDelivery::usage` is a `LiveUsage` (`items` of `sku`, `quantity`, `price`, and `total`, as `Money`), not a `Value`. Delivery ids are strings such as `dlv_123`, and so are the `after` cursor and a delivery's result cursor (`dlv_123.50`, with its `next_url`).
- **Changed (breaking):** a v2 webhook event's monitor is `WebhookEventData::live_monitor`, the whole v2 monitor; `monitor` is set only for v1 monitors. The v2 fields added to `Monitor`, `MonitorSearch` and `MonitorSchedule` for signed events are gone. `LiveMonitor`, `LiveSearch` and `LiveWebhook` implement `Debug` and `PartialEq`.
- **Fixed:** `Debug` of a v1 `MonitorWebhook` no longer prints its secret, and `Debug` of `Monitor` and `List` leaves out `raw`, which holds the webhook secret in the response to `create`. The v2 `LiveWebhook` prints no secret or headers, and `LiveMonitor` leaves out `raw`.

## 0.5.0

- **Added:** `session_id: Option<String>` on `SearchOptions` and `FetchOptions`: your own ID for grouping related requests, such as one agent run's searches and fetches. It is sent as the `X-Keenable-Session-Id` header, keyed or keyless, never in the body, and replaces a header of that name from `Options::headers` or `RequestOptions::headers`. Printable ASCII only (U+0020 to U+007E): anything else is an invalid-request error and sends nothing. Surrounding spaces are dropped and `None` or `""` is unset. The API keeps the first 128 characters. Put the header in `Options::headers` to send it on every call. Code that builds these structs with a struct literal and no `..Default::default()` needs the new field.
- **Changed (behaviour):** `Client::search`, `Client::search_with` and the `keenable_search` tool no longer send `mode: "pro"` when `SearchOptions::mode` is `None` or empty; they leave `mode` out, so the API applies your organization's default search mode. `Client::search_with` calls that set `mode` are unchanged. The `keenable_search` tool takes no mode, so its searches now always use the organization default; to pin a mode, call `Client::search_with` with `mode` set. Calls that did not now follow the organization default, which is `"pro"` unless Keenable set another for your organization, so most results stay the same. `disable_cards` and `moderation` work only in `"pro"` and `"realtime"`; with an unset mode the API checks them against the organization default and answers 400 if it is neither.
- **Added:** `identity()` and `identity_with(&RequestOptions)` read `GET /v1/auth/user` (read-only, free) as an `Identity`: who the API key belongs to, with `user_id` and `org_id` (the organization whose balance and rate limit the key uses), and `email`, `display_name` and `org_name` (`Option<String>`), each `None` when the API doesn't have it. It needs an API key: without one it returns `Error::Auth` with code `missing_api_key` and sends nothing, as Monitors calls do.
- **Changed (breaking for Rust 1.80 to 1.84):** the minimum supported Rust version is now 1.85 (`rust-version` in `Cargo.toml`). The lockfile takes `quinn-proto` 0.11.19 for its security fixes, and its dependency `chacha20` 0.10 needs edition 2024 support, which Rust 1.85 added. On an older compiler, `cargo` reports the required version; run `rustup update stable`.
- **Added:** `SearchResponse::usage` (`Option<Usage>`): what the search cost and, with a key, `cost` and `balance` in US dollars. `None` on keyless calls.
- **Fixed:** a malformed `cost` or `balance` no longer drops the whole `Usage` of a page; each field is read on its own.
- **Fixed:** `Usage::amount` accepts a whole number sent in float form, such as `1.0`, as the other SDKs do; anything else is still 0.
- **Changed:** the `keenable_search` tool's `moderation` description: supported for a URL query when `exclude_domains` is set.
- **Added:** `Usage::cost` and `Usage::balance` (`Option<Money>`, US dollars) on a fetched page: what the page cost and the organization's balance after it. Each carries `amount_decimal`, the exact decimal string, as in `billing()`: add costs with it rather than with `amount`. `Money` now also implements `Deserialize`, reading JSON as the client does (a missing `amount_decimal` is filled in from `amount`).
- **Added:** `billing()` and `billing_with(&RequestOptions)` read `GET /v1/billing` (read-only, free) as a `Billing`: `prices` (`BillingPrice` with `sku`, `unit`, `unit_price`, and with a key `list_unit_price` and `source`) and `account` (`Option<BillingAccount>`, `None` without a key: `balance.available`, `billing_url`, `as_of`). Amounts are `Money { amount, amount_decimal, currency }` with `amount` an `f64` in US dollars (up to nine decimal places, negative for an account in debt; 0.0 when the API sends no finite number, such as an older server's string) and `amount_decimal` the same amount as an exact decimal string (`"0.004"`: up to nine decimal places, no trailing zeros, no exponent, `"0"` for zero) to add amounts with a decimal type (or as integer nano-dollars) without float error; `amount` is for display. From an older server that sends no `amount_decimal`, `amount_decimal` is `amount` written that way.. The billing models are `PartialEq` but not `Eq`. The key is optional and the path is `/v1/billing` either way (no `/public` variant).
- **Changed:** the `keenable_search` tool's `objective` description is shorter (about 330 characters): use it for multi-step or ambiguous searches, say what the query leaves out and what earlier searches found, and stay within 1,000 characters.
- **Added:** `SearchOptions::moderation`: `"moderate"` or `"strict"` filters unsafe results; `None`, the default, is no moderation and is not sent. The `keenable_search` tool offers it as an enum. The API supports it in `"pro"` and `"realtime"` modes and answers 400 when the query is a URL.
- **Added:** `SearchResponse::warnings`, a `Vec<SearchWarning>` (`code`, `path`, `message`) naming what a request should change, such as a deprecated parameter. Empty when the API sends none.
- **Changed:** `FetchOptions::max_age_hours` documents `Some(-1.0)`: read only Keenable's stored copy, of any age, never the live page; a page with no stored copy comes back with `error` set (404). It works with `prompt`, `schema`, `links` and `images`. The API accepts `-1` or `0` to `720` and answers any other negative value with a 400. The `keenable_fetch` tool's `max_age_hours` now allows `-1` (`minimum: -1`) and its description says so. The SDK sends the value as given, as before.

## 0.3.0

- **Changed (breaking):** `fetch` and `fetch_with` take any iterable of URLs and send one `POST /v1/fetch`. They return a `FetchResponse` whose `results[i]` is the `Page` for `urls[i]`, with `error` (a `FetchError`) set when that URL failed. `FetchOptions` has `max_chars`, `prompt`, `schema`, `links`, `images` and `max_age_hours`, sent only when set; the API checks their values. `live` and `Page::request_id` are gone (`FetchResponse::request_id` replaces it), and there is no separate `fetch_many`.
- **Changed (breaking):** the `keenable_fetch` tool matches `fetch` and the hosted MCP tool: it takes `urls` (1 to 20), `max_chars` (per page), `prompt` and `max_age_hours` (0 reads live). `urls` is required and the old `url` argument is gone: a call that sends only `url` is an invalid request. The context budget without `max_chars` is split across the pages, so a call stays about the size one page was. `run_tool_call` returns each page as its own numbered block and a URL that failed as a `[n] <url> - failed: <reason>` block; it fails only when no URL could be read.
- **Changed (breaking):** what a search monitor finds is now called a result. `monitors().pages()` is `monitors().results()` and calls `GET /v1/monitors/{id}/results`; `PageList` is `ResultList` and `MonitorPagesParams` is `MonitorResultsParams`. The old names are gone, with no aliases.
- **Changed (breaking):** webhook event names: `monitor.hit` is `monitor.result.found`, `monitor.update` is `monitor.result.changed` and `monitor.change` is `monitor.page.changed`. `WebhookEventData::result` is unchanged. A check against an old name still compiles but never matches, so search your webhook handlers for them.
- **Removed:** fields the API no longer sends: `MonitorResult::score`, `favicon` and `highlights`; `Monitor::agent_run_id`, `backfill`, `memory_scope`, `estimated_cost_usd` and `cost_this_month_usd`; `MonitorRun::usage`.
- **Added:** page monitors. `MonitorCreateParams { monitor_type: Some("page".into()), page: Some(MonitorPageTarget::new(url)), .. }` (`monitor_type` is sent as `type`) watches one page and reports the changes worth telling; `MonitorUpdateParams::page` merges into the stored page (a new `url` starts a new baseline, `watch_for: Some(String::new())` clears it). `create` refuses before sending a `monitor_type` other than "search" or "page", a page monitor without `page.url` or with `search`, and a search monitor with `page`.
- **Added:** `monitors().versions(id, &MonitorVersionsParams { limit, cursor })` reads a page monitor's history (`GET /v1/monitors/{id}/versions`) as a `VersionList` of `MonitorVersion`.
- **Added:** `Monitor::monitor_type` (`type`), `Monitor::page` (`Option<MonitorPageTarget>`) and `Monitor::disabled_reason` (`Option<MonitorDisabledReason>`: `code` `runs_failed`, `webhook_unreachable` or `data_policy` (a page monitor whose organization turned on zero data retention), and `message`).
- **Added:** typed run fields: `MonitorRun::changes` is an `Option<MonitorRunChanges>` (with `diff: Option<MonitorDiff>`), and `MonitorRunOutput` gains `fresh` and `error` (`Option<MonitorRunOutputError>`: `code` `output_failed` or `output_invalid`, and `message`).
- **Added:** the `monitor.page.changed` webhook event (a page monitor's run, in `WebhookEventData::run`, with its `changes`) is documented on `WebhookEventData::run`.
- **Changed (breaking):** `Monitor::search` is now `Option<MonitorSearch>`, `None` for a page monitor; `MonitorRun::changes` changes from `Option<Value>` to an `Option<MonitorRunChanges>`. Code that reads `monitor.search.query` no longer compiles. Before this, a page monitor's `"search": null` failed to parse.
- **Changed:** the schedule docs give the API's limits: interval `10m` to `90d`, cron runs at least 10 minutes apart. The SDK does not check schedules itself.
- **Changed:** the error contract fixtures follow the backend's current catalog, which adds `run_in_progress` (409: the monitor is already running).
- **Changed:** the `objective` docs say what the API now does: the ranker scores results for it together with the query (retrieval reads only the query), at the same price. The option and its behaviour in the SDK are unchanged.

## 0.2.0

- **Added:** Keenable Monitors. `client.monitors()` calls `https://api.keenable.ai/v1/monitors` (or `KEENABLE_API_URL`): `create`, `list`, `list_all` (a `MonitorPager`), `get`, `update`, `delete`, `pause`, `resume`, `trigger`, `runs`, `run`, `pages`, `deliveries`, `stats` and `bulk`, with typed results (`Monitor`, `MonitorRun`, `MonitorResult`, `MonitorDelivery`, `MonitorStats`, `BulkResult`, `List<T>`); `with_request` sets per-call options. Monitors need an API key: without one a call returns `Error::Auth` (code `missing_api_key`) and sends nothing. `create` sends an `Idempotency-Key` (`idempotency_key`, or a new UUID per call), so it is retried safely; `update`, `trigger` and `bulk` are retried only on a 429. In `MonitorUpdateParams`, `Some(None)` removes the name, schedule, output schema, webhook or metadata. Monitor ids `.` and `..` are refused before sending, since they would change the request's path.
- **Added:** `verify_webhook(payload, headers, secret)` and `verify_webhook_with(..., &WebhookOptions)` check a Monitors webhook (Standard Webhooks: HMAC-SHA256, `whsec_` secret, several signatures, 5-minute tolerance) and return a `WebhookEvent`; a failure is the new `Error::WebhookVerification` (`sdk_code()` `webhook_verification`), also for a timestamp of more than 12 digits and a secret with no key after `whsec_`. This adds the dependencies `hmac`, `sha2` and `base64`.
- **Changed:** the error contract fixtures follow the backend's current catalog, including the Monitors codes `monitors_not_enabled`, `monitor_limit_reached` (403, `Error::Auth`), `monitor_option_not_supported`, `idempotency_conflict` (`Error::Api`) and `monitors_unavailable` (503, retryable).

## 0.1.0

First release of the Rust SDK, with the same surface as the Python,
TypeScript and Go SDKs and the same shared conformance cases.

- `Client::search` / `search_with` and `Client::fetch` / `fetch_with`, keyless
  by default; the key comes from `KEENABLE_API_KEY` or `Options::api_key`.
- Every search filter (`mode`, `site`, `exclude_domains`, publication and
  index dates, `snippet_max_length`, `max_results`, `query_time`, `objective`,
  `disable_cards`) and every fetch option (`max_chars`, `live`, `prompt`).
- `to_context()` and `cited()` render results as a numbered, citable block.
- `tools()` and `Client::run_tool_call` for OpenAI-compatible tool calling.
- Typed errors that carry the API's error format v1 fields (`code`,
  `error_type`, `fix`, `retryable`, `retry_after`, `request_id`, `limit`).
- Retries with backoff and Retry-After, a whole-attempt timeout, no
  redirects, and fetch targets on internal hosts refused before sending.
- No deprecated fields: search results have no `description`.
