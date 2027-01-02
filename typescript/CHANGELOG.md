# Changelog

All notable changes to the `keenable` npm package. Versions follow
[semver](https://semver.org); releases are tagged `ts-v<version>`.

## Unreleased

- **Fixed:** a 402 for an API key that reached its own spend limit (code `api_key_spend_limit_reached`) no longer says the organization is out of credits. The message is now "Keenable: API key spend limit reached (402): " and the API's own message and fix, which say to wait for the reset, raise the limit or use another key, and `toolErrorResult()` passes both on. It is still a `KeenableInsufficientCreditsError` and is still not retried. Other 402s are unchanged.
- **Added:** `spendLimit` on `KeenableAPIError` (new exported type `SpendLimitInfo`: `amountUsd`, `period`, `resetsAt`): the limit set on that key and when it starts again. The reset time is undefined for a limit on the key's total spend. `toolErrorResult()` adds it as `spend_limit`. A failed page of a fetch has it too, as `spend_limit` on `FetchError`.
- **Added:** `search({ query, ...options })`, the query and its options in one object (new exported type `SearchRequest`). It used to throw "needs a non-empty query". `search(query, options)` is unchanged.
- **Changed:** `fetch()` throws `KeenableInvalidRequestError` (`param: "urls"`) without sending anything when a call has more URLs than the API takes (20, 10 without a key). Before, the SDK checked this only when it also held a URL the SDK refuses; other long batches went to the API and came back as a 400 `invalid_parameter` API error, so code that catches that error for a long batch should catch this one.
- **Added:** `renewsAt` on `KeenableAPIError` and `KeenableAPIErrorDetails`: on an insufficient-credits 402, the ISO 8601 time when the organization's free allowance renews, as the API's `renews_at` (such as `2027-01-15T00:00:00.000Z`), so an agent can wait instead of giving up. The error's message then says "until the free allowance renews at <time> or a human with console access adds more", and `toolErrorResult()` adds `renews_at`. It is undefined on any other status, when the API sends none (no free allowance) and when the value is not a valid time with a zone. It does not change when a request is retried.
- **Fixed:** every option takes an explicit `undefined` under `exactOptionalPropertyTypes`, so `deliveries(id, { after })` type-checks when `after` is `string | undefined`. It already meant "unset" at runtime, so only the types change. A cron schedule you send has its own type, `LiveScheduleInput`; the `schedule` you read back keeps `LiveScheduleValue`.
- **Docs:** the README's OpenAI tool loop type-checks under `noUncheckedIndexedAccess`.
- **Fixed:** `fetch()` with an API key is no longer sent again after a timeout, a lost connection, a 408 or a 5xx, including `target_timeout`; only a 429 is retried. The API finishes and bills a fetch whose caller has gone, and bills each page again when the call is repeated, so one `fetch()` could be billed up to three times with the default two retries. These errors are now thrown after the first attempt; call `fetch()` again yourself if a second charge is acceptable. Search, and `fetch()` without a key, are retried as before.
- **Docs:** the README and package doc comment say what an API key does: it gives your organization its own rate limit with no hourly cap, lets one fetch read 20 URLs instead of 10, and is required for Monitors. They said it only lifts the hourly rate limit. The README also starts with a block for AI agents to copy into `AGENTS.md` or `CLAUDE.md`.
- **Docs:** the README says to save its first example as a `.mts` file, which runs with plain `node` (22.18+ on the 22 line, or 23.6+) whatever `"type"` your `package.json` has. In a `.ts` or `.js` file, `async function main()` alone did not help: `import` still failed in a `"type": "commonjs"` project.

## 0.8.0

- **Removed (breaking):** `description` on `SearchResult`. It was deprecated and always undefined; read `snippet`. Code that reads it no longer type-checks. `Page.description` stays.
- **Fixed:** `toContext()` (search results and fetched pages) also drops reference-style images (`![alt][ref]`, `![alt][]`), `<source srcset>` tags (as in `<picture>`) and `<image>` tags with a URL (as in SVG). Before, only inline images and `<img>` tags were dropped; a `<source src>` in `<audio>` or `<video>` still stays. Any `![` left outside code loses its `!`, so a shortcut image (`![alt]`) becomes `[alt]`; reference definitions (`[ref]: url`) stay, since reference links use them. Fenced code blocks and inline code are unchanged.
- **Fixed:** `KeenableAPIError.value` and `.reason` are set again for a rejected filter entry (such as `excludeDomains: ["example.com/blog"]`). The API now sends that 400 with `code: "invalid_parameter"` instead of `error: "invalid_filter"`, so both were always `undefined`; they are now read from any 400 that sends them. Code that checked `err.error === "invalid_filter"`: recognise the rejected parameter by `err.code === "invalid_parameter"` (and `err.param`), and check `err.value` and `err.reason` each for `undefined` before showing them, since either can be missing.
- **Fixed:** `keenable/package.json` is exported, so `require("keenable/package.json")` and tools that read a dependency's version no longer fail with `ERR_PACKAGE_PATH_NOT_EXPORTED`.
- **Fixed:** the README's API reference links pointed at a GitHub Pages site that was never published (404). They now point at the [TypeScript SDK guide](https://docs.keenable.ai/sdks/typescript); the README says how to build the TypeDoc reference locally.
- **Docs:** the README's first example is wrapped in `async function main()`, so it runs verbatim with `npx tsx search.ts` in a project `npm init -y` created (top-level `await` needs an ES module).
- **Added:** `order` and `before` on `monitors.deliveries()` (new exported types `LiveDeliveriesParams` and `LiveDeliveryOrder`). `order: "desc"` lists a monitor's deliveries newest first; page on with `before`, the id of the last delivery you got. `order: "asc"` (the default) is oldest first, paged with `after` as before. The API refuses `after` with `"desc"` and `before` without it (400 `invalid_request`).
- **Added:** `toolErrorResult(error)` renders an error from `runToolCall` as the tool result to send back to the model: a JSON object with `error` (a stable code), `message`, and when set `status`, `retryable`, `retry_after_seconds`, `fix` and `request_id`. The model can then tell a wait-and-retry from a bad argument or a dead page. `retryable` is whether sending the call again can succeed (after `retry_after_seconds`, however long), so a `payment_*` error or a target error other than `target_timeout` is `false` even when the API marks it retryable; a failed page's error gets its `type` from its status and code, as an HTTP error does. A 402, from the API or on a failed page, carries the SDK's own message and no `fix`, since the API's text links to billing or checkout pages.
- **Added:** `allowUrl` on `runToolCall`'s options (new exported type `ToolCallOptions`): the host's URL policy for `keenable_fetch`. A refused URL is not fetched and comes back as a failed block with code `url_not_allowed`; when every URL is refused, nothing is sent and the call throws `KeenableInvalidRequestError`. Before the policy is asked, the whole list is checked as `fetch()` would: a malformed URL (empty, a control character, surrounding space) or more URLs than the API takes (20 with a key, 10 without) throws and sends nothing, even when the policy would refuse that entry. The URL list is copied once, so changing it while the call is out has no effect, and pages keep their own numbers when the API leaves an entry out. It is also asked about a `keenable_search` query that is a single URL (with or without a scheme, and no `exclude_domains`), which Keenable fetches instead of searching: a refused one throws `KeenableInvalidRequestError` and sends nothing. Such a URL first goes through `fetch()`'s own target check, and one it refuses (a percent-encoded or backslash host, a private address) throws without asking the policy.
- **Changed:** a failed page in a `keenable_fetch` result keeps its details: `[n] <url> - failed: <message> (status: 404, code: page_not_found, retryable: false) Fix: <fix>`, with only the parts the API sent. When every page fails, the thrown error's `body` is the page's own message, its `requestId` is the fetch response's, and `toolErrorResult` leaves out `status` when the page sent none.
- **Added:** `runToolCall(client, name, args, options?)` takes the usual `RequestOptions` as a fourth argument. Pass `signal` to stop a running tool call, and any retry it has pending, when your agent loop stops; `timeoutMs`, `maxRetries` and `headers` apply to the call as well. Only those four are read (getters on a class instance included); any other field on the object is ignored, so the model's arguments alone decide the search filters and fetch options.
- **Added:** `warnings` on `Page`: what did not run in full when `prompt` was used, such as `prompt_input_truncated` or `prompt_answer_truncated`, as `SearchWarning` entries (`code`, `path`, `message`). Empty when the API sent none.
- **Added:** `status` on `Page` (`"ok"`, or `"invalid_url"`, `"no_content"`, `"failed"` on an entry with `error`) and on `FetchResponse` (`"ok"`, `"partial"`, `"failed"`), as the API sent it; undefined on servers that predate it.
- **Added:** `acquiredAt` on `Page`: when Keenable captured the copy the content comes from.
- **Changed:** in a batch `fetch()`, a URL the SDK would refuse (private or internal host, no scheme, `ftp://`) no longer fails the whole call and is never sent. It comes back in its position as a failed `Page` (`status: "invalid_url"`, `error`, no `id`), the other URLs are sent in order, and `FetchResponse.status` is recomputed over every entry (`"ok"`, `"partial"` or `"failed"`; a page fails when its `error` is an object or its `status` is not `"ok"`). The refused entry's `error` follows the API's catalog: `private_url_not_allowed` (403, `permission_error`) for an internal host or private address, else `invalid_parameter` (400, `invalid_request_error`). With a URL held back: a batch over the API's limit (20 URLs with a key, 10 without) throws before sending; a `target_error` the API raises for every URL sent becomes each sent URL's entry instead of throwing; an answer without exactly one object per URL sent throws `KeenableAPIError`. The URL list is copied when the call starts, so changing the caller's array while the request is out has no effect. A page's `id` suffix counts the URLs sent, so read `page.id` rather than building it from an index. `fetch()` still throws `KeenableInvalidRequestError` before sending for a single URL, for a batch where every URL is refused, and for a batch with an empty string, a control character or surrounding space, or a non-string among the URLs.
- **Fixed:** `SearchResult.images` is undefined when no usable image remains, as when the API sent none.
- **Added:** `variants` on `BillingPrice`: `BillingPriceVariant` entries (`snippets`, `dataPolicy`, `unitPrice`, `source`) for a search SKU whose price depends on snippets or zero data retention. Only with an API key; empty otherwise. Malformed entries are skipped.
- **Added:** `activity: true` on `monitors.list()` and `get()` (live monitors v2; not on `listAll()`, whose iterator yields monitors only). The page gets `activity` (totals, first page only) and `pageActivity` (by monitor id), and a monitor from `get()` gets `activity`. New types `LiveActivity`, `LivePageActivity` and `LiveDay` (`date`, `deliveries`, `results`, `spend`). `days` is undefined on servers that predate it.
- **Added:** `maxImages` on `SearchOptions` (0 to 25), and `image`, `favicon` and `images` (`{ url, alt }`) on `SearchResult`; blank values are undefined.
- **Changed:** the error contract follows the backend catalog's new `endpoint_moved` summary and fix: the message says what replaces a removed endpoint, or that nothing does, and a `Link` header with `rel="help"` links the docs. The SDK passes both through as sent, so nothing else changes.
- **Changed (behaviour):** `search()`, `fetch()` and the other calls no longer retry a target error other than `target_timeout` (such as the site's own `target_rate_limited`, or a `target_error` with no code), or a `payment_*` error (such as `payment_verification_unavailable`), even when the API marks it `retryable`. The API has already tried the site before answering, so each SDK retry read the site again, and a site that had just answered 429 was read once more; and this SDK can't pay, while an x402 payment may already have settled. `KeenableAPIError.retryable` still carries the API's value, so you can try again later yourself. Other errors are retried as before.
- **Changed:** the API now sends `retryable: false` for `target_unreachable` (502: none of Keenable's fetchers could get the page) and `payment_facilitator_error` (502: the x402 payment may have settled, so a retry can pay twice). The SDK honors that flag, so it doesn't retry those responses; with the change above, it doesn't retry them from a server that still sends `retryable: true` either. After `payment_facilitator_error`, sign a new payment only once you have checked on the network named in the offer that the original payment did not settle and can no longer settle. The error contract follows the backend catalog.
- **Added:** `id` on `SearchResponse`, `SearchResult`, `FetchResponse` and `Page`, as plain strings (`string | undefined`). A response id is `srh_` (search) or `fch_` (fetch) and eight lowercase words joined by hyphens, such as `srh_pawn-sip-vector-sad-agua-bower-low-kou`; a result's or page's id is the response id, a dot and its position from 1 (`srh_pawn-sip-vector-sad-agua-bower-low-kou.1`), and a failed page has one too. They are read from the body only: a different value from `requestId` and the `X-Request-Id` header, which are unchanged. Undefined on servers that predate them.
- **Added:** `feedback(target, rating, options?)`: tells Keenable whether a search, fetch, session, monitor or delivery helped, with `POST /v1/feedback` (keyed or keyless), and resolves to the `fbk_` id (`fbk_` and eight lowercase words). `target` is `{ type, id }` (`FeedbackTarget`; a search is rated by its `srh_` id and a fetch by its `fch_` id, either by a Time Machine `tmc_` id, and results by `<target id>.<n>`), `rating` is `"positive"` or `"negative"` (`FeedbackRating`), and `options.results` labels single results by their `id` (`FeedbackResultLabel`, `{ id, rating }`); `options.comment` is free text. New types `FeedbackTargetType`, `FeedbackRating`, `FeedbackTarget`, `FeedbackResultLabel` and `FeedbackOptions`; the enums accept any string, so values the API adds later work. Values are sent as given for the API to check; `null`, an empty `results` and `""` are left out. A target that is not an object, `results` that is not an array, a result that is not an object, or a number JSON cannot encode throws `KeenableInvalidRequestError` and sends nothing. Retries are safe: the API returns the first id for the same body within 24 hours.
- **Added:** `clientModel` on `SearchOptions` and `FetchOptions`: the exact, versioned ID of the model making the call, such as `claude-opus-5-5`, `gpt-5.5`, `gemini-2.5-pro` or `anthropic/claude-sonnet-4.5`. It is sent as the `X-Keenable-Client-Model` header, keyed or keyless, never in the body, and replaces a header of that name from `defaultHeaders` or `headers`. Analytics only: it does not change the results or the price. Leave it out if you don't know the exact ID. It is checked like `sessionId`: printable ASCII only (U+0020 to U+007E), anything else throws `KeenableInvalidRequestError` and sends nothing, surrounding spaces are dropped and an empty value is unset. The SDK checks nothing more: the API ignores placeholders and bare family names such as `unknown` or `claude` (and values over 100 characters or with other characters) and still answers the request. Servers that predate it ignore the header.
- **Added:** `KeenableAPIError.docsUrl`: the error's entry in the error reference, `https://docs.keenable.ai/errors#<code>` with `_` written as `-` (e.g. `#rate-limit-per-second`). It is the body's `docs_url` when that is such a link, else built from `code`; `undefined` when there is no code. Any other URL in the body's `docs_url` is not passed on. It is not added to the message. `KeenableAPIErrorDetails` gains `docsUrl`.
- **Added:** `KeenableInvalidRequestError.code` is `"invalid_request"`, as in the Go and Rust SDKs, and `KeenableInvalidRequestError.param` names the argument at fault as the API spells it (`"query"`, `"url"`, `"base_url"`, `"max_retries"`, `"timeout"`, `"headers"`, a filter's wire name, `"monitor_id"`, `"session_id"`, `"client_model"`, `"target"` and `"results"` for `feedback()`, ...), or is `undefined` when no single argument is. The constructor takes `{ param }` as a second argument.
- **Changed:** the missing-API-key messages and the key links now point to https://app.keenable.ai/console/api-keys, the page the API's own messages name, in place of https://keenable.ai/console. The missing-API-key message, raised before anything is sent, starts with "Keenable: " in place of "Keenable authentication failed (401): ", since no request got a 401.

## 0.7.0

- **Added:** `ANTHROPIC_TOOLS` and `GEMINI_TOOLS` (types `AnthropicToolDefinition`, `GeminiToolDefinition`): `keenable_search` and `keenable_fetch` in the Anthropic Messages shape (`name`, `description`, `input_schema`) and the Gemini Interactions API shape (`type: "function"`, `name`, `description`, `parameters`), built from `TOOLS` so the definitions are the same.
- **Changed:** `runToolCall`'s `args` is typed `unknown`, so an Anthropic `tool_use` block's `input` or a Gemini `function_call`'s `arguments` passes without a cast. What it accepts at run time is unchanged: a JSON object string or an object; anything else throws `KeenableInvalidRequestError`.
- **Added:** a generated API reference at https://keenableai.github.io/keenable-sdk/typescript/ (TypeDoc, rebuilt and published on pushes to `main` only, not on release tags; `npm run docs` builds it locally), linked from the README. `SearchResponse.query`, `results`, `mode`, `raw` and `length`, and `KeenableAPIError.statusCode` and `body`, now have doc comments.
- **Deprecated:** `monitorsV1` and the v1 `Monitor`, `Monitors`, `MonitorResult`, `MonitorDelivery`, `MonitorList`, `DeliveryList`, `ResultList`, `RunList` and `VersionList` types carry `@deprecated`: the v1 Monitors API is removed on 9 March 2027. Each names the v2 type to use (`LiveMonitor`, `LiveMonitors`, `LiveResult`, `LiveDelivery`, `LiveResultPage`), or says v2 has no equivalent (runs, page versions).
- **Changed:** the README says which type names are v1 and which are v2 (`LiveMonitor`, `LiveDelivery`, `LiveResult`).
- **Changed:** the README links the Keenable Discord community and X account.

## 0.6.0

- **Changed (breaking):** The primary monitors client now uses Live Monitors v2. Use `monitorsV1` for v1 topic and page monitors. V2 supports bulk operations, delivery usage and result pagination.
- **Changed (breaking):** Live Monitors v2 `schedule` is `"live"` or a `LiveSchedule` (`interval`, or `cron` with `timezone`), never `null` (`LiveScheduleValue`). Send `schedule: "live"` for live delivery; a `create()` without a schedule delivers every 10 minutes.
- **Changed:** `update()` and `updateMany()` take a partial `search`: only the search fields you send change, and the rest keep their values.
- **Added:** `snippetMaxLength` on `create()`, `update()`, `updateMany()` and `LiveMonitor`: 180 to 10,000 characters, `null` for the snippet's own length.
- **Added:** `LiveMonitor.deletedAt`; `status` can be `"deleted"`. `delete()` returns the deleted monitor with `deletedAt` and `restorableUntil`; `restore()` brings it back until then.
- **Changed (breaking):** `deleteMany()` returns a `LiveBulkDeleteResult` (`affected`, `notFound`, `data`: the deleted monitors); `updateMany()` returns a `LiveBulkUpdateResult`. `deliveryPage()` returns a `LiveResultPage`.
- **Changed:** `LiveDelivery.usage` is a `LiveUsage` with `Money` amounts. Delivery ids are strings such as `dlv_123`, and so are the `after` cursor and a delivery's result cursor (`dlv_123.50`, with its `next_url`).
- **Changed:** a v2 webhook event's `data.monitor` is the whole `LiveMonitor` (`monitor.created`, `updated`, `deleted`, `restored`, `paused`, `resumed`).
- **Added:** `VERSION`, the installed SDK version as a string, the same value the `User-Agent` header carries. Python (`__version__`), Go (`Version`) and Rust (`VERSION`) already export it.

## 0.5.0

- **Added:** `sessionId` on `SearchOptions` and `FetchOptions`: your own ID for grouping related requests, such as one agent run's searches and fetches. It is sent as the `X-Keenable-Session-Id` header, keyed or keyless, never in the body, and replaces a header of that name from `defaultHeaders` or `headers`. Printable ASCII only (U+0020 to U+007E): anything else throws `KeenableInvalidRequestError` and sends nothing. Surrounding spaces are dropped and an empty value is unset. The API keeps the first 128 characters. Put the header in `defaultHeaders` to send it on every call.
- **Changed (behaviour):** `search()` and the `keenable_search` tool no longer send `mode: "pro"` when `mode` is unset or `""`; they leave `mode` out, so the API applies your organization's default search mode. `search()` calls that set `mode` are unchanged. The `keenable_search` tool takes no mode, so its searches now always use the organization default; to pin a mode, call `search()` with `mode` set. `search()` calls that did not now follow the organization default, which is `"pro"` unless Keenable set another for your organization, so most results stay the same. `disableCards` and `moderation` work only in `"pro"` and `"realtime"`; with an unset mode the API checks them against the organization default and answers 400 if it is neither.
- **Added:** `identity(options?)` reads `GET /v1/auth/user` (read-only, free) as an `Identity`: who the API key belongs to, with `userId` and `orgId` (the organization whose balance and rate limit the key uses), and `email`, `displayName` and `orgName`, each null when the API doesn't have it. It needs an API key: without one it rejects with `KeenableAuthError` (code `missing_api_key`) and sends nothing, as Monitors calls do. Takes the usual `RequestOptions`. New exported type `Identity`.
- **Added:** `SearchResponse.usage` and an exported `Usage` type: what the search cost and, with a key, `cost` and `balance` in US dollars. Undefined on keyless calls.
- **Changed:** the `keenable_search` tool's `moderation` description: supported for a URL query when `exclude_domains` is set.
- **Added:** `Page.usage.cost` and `Page.usage.balance` (`Money`, US dollars): what the page cost and the organization's balance after it. Each carries `amountDecimal`, the exact decimal string, as in `billing()`: add costs with it rather than with `amount`.
- **Changed:** `Page.usage` is read field by field like `SearchResponse.usage`: a wrong-typed field falls back (`amount` and `credits` to 0, `sku` to `""`) instead of passing through as sent.
- **Added:** `billing(options?)` reads `GET /v1/billing` (read-only, free) as a `Billing`: `prices` (`BillingPrice` with `sku`, `unit`, `unitPrice`, and with a key `listUnitPrice` and `source`) and `account` (`BillingAccount`, null without a key: `balance.available`, `billingUrl`, `asOf`). Amounts are `Money` (`{ amount, amountDecimal, currency }`) with `amount` a `number` in US dollars (up to nine decimal places, negative for an account in debt; 0 when the API sends no finite number, such as an older server's string) and `amountDecimal` the same amount as an exact decimal string (`"0.004"`: up to nine decimal places, no trailing zeros, no exponent, `"0"` for zero) to add amounts with a decimal library (or as BigInt nano-dollars) without float error; `amount` is for display. From an older server that sends no `amount_decimal`, `amountDecimal` is `amount` written that way.. The key is optional and the path is `/v1/billing` either way (no `/public` variant). Takes the usual `RequestOptions`. New exported types `Billing`, `BillingPrice`, `BillingAccount` and `Money`.
- **Changed:** the `keenable_search` tool's `objective` description is shorter (about 330 characters): use it for multi-step or ambiguous searches, say what the query leaves out and what earlier searches found, and stay within 1,000 characters.
- **Added:** `moderation` option on `search()`: `"moderate"` or `"strict"` filters unsafe results; unset, the default, is no moderation and is not sent. The `keenable_search` tool offers it as an enum. The API supports it in `"pro"` and `"realtime"` modes and answers 400 when the query is a URL.
- **Added:** `SearchResponse.warnings`, a list of `SearchWarning` (`code`, `path`, `message`) naming what a request should change, such as a deprecated parameter. Empty when the API sends none.
- **Changed:** the `maxAgeHours` option on `fetch()` documents `-1`: read only Keenable's stored copy, of any age, never the live page; a page with no stored copy comes back with `error` set (404). It works with `prompt`, `schema`, `links` and `images`. The API accepts `-1` or `0` to `720` and answers any other negative value with a 400. The `keenable_fetch` tool's `max_age_hours` now allows `-1` (`minimum: -1`) and its description says so. The SDK sends the value as given, as before.

## 0.3.0

- **Changed (breaking):** `fetch()` takes a list of URLs (a lone string is one URL) and sends one `POST /v1/fetch`. It returns a `FetchResponse` whose `results[i]` is the `Page` for `urls[i]`, with `error` (a `FetchError`) set when that URL failed. Options: `maxChars`, `prompt`, `schema`, `links`, `images`, `maxAgeHours`, sent only when set; the API checks their values. The `live` option and `Page.requestId` are gone (`FetchResponse.requestId` replaces it), and there is no separate `fetchMany`.
- **Changed (breaks code):** the `keenable_fetch` tool matches `fetch()` and the hosted MCP tool: it takes `urls` (1 to 20), `max_chars` (per page), `prompt` and `max_age_hours` (0 reads live). `urls` is required and the old `url` argument is gone: a call that sends only `url` is an invalid request. The context budget without `max_chars` is split across the pages, so a call stays about the size one page was. `runToolCall` returns each page as its own numbered block and a URL that failed as a `[n] <url> - failed: <reason>` block; it fails only when no URL could be read.
- **Changed (breaks code):** what a search monitor finds is now called a result. `monitors.pages()` is `monitors.results()` and calls `GET /v1/monitors/{id}/results`; `PageList` is `ResultList` and `MonitorPagesParams` is `MonitorResultsParams`. The old names are gone, with no aliases.
- **Changed (breaks code):** webhook event names in `MonitorEvent`: `"monitor.hit"` is `"monitor.result.found"`, `"monitor.update"` is `"monitor.result.changed"` and `"monitor.change"` is `"monitor.page.changed"`. `event.data.result` is unchanged. A check against an old name still compiles but never matches, so search your webhook handlers for them.
- **Removed:** fields the API no longer sends: `MonitorResult.score`, `favicon` and `highlights`; `Monitor.agentRunId`, `backfill`, `memoryScope`, `estimatedCostUsd` and `costThisMonthUsd`; `MonitorRun.usage`.
- **Added:** page monitors. `monitors.create({ type: "page", page: { url, watchFor, sensitivity }, schedule })` watches one page and reports the changes worth telling; `update(id, { page: { ... } })` merges into the stored page (a new `url` starts a new baseline, `watchFor: null` clears it). `create()` rejects before sending a `type` other than `"search"` or `"page"`, a page monitor without `page.url` or with `search`, and a search monitor with `page`. New types `MonitorType`, `MonitorPageTargetParams`, `MonitorPageSensitivity`, `MonitorSearchCreateParams`, `MonitorPageCreateParams` and `MonitorCreateCommonParams` (see the union below).
- **Added:** `monitors.versions(id, { limit, cursor })` reads a page monitor's history (`GET /v1/monitors/{id}/versions`) as a `VersionList` of `MonitorVersion` (`version`, `fetchedAt`, `title`, `source`, `notified`, `summary`, `items`, `diff`). Its params type is `MonitorVersionsParams`.
- **Added:** `Monitor.type`, `Monitor.page` (`MonitorPageTarget`: `url`, `watchFor`, `sensitivity`) and `Monitor.disabledReason` (`MonitorDisabledReason`: `code` `runs_failed`, `webhook_unreachable` or `data_policy` (a page monitor whose organization turned on zero data retention), and `message`).
- **Added:** typed run fields: `MonitorRun.changes` is a `MonitorRunChanges` (`changed`, `notified`, `baseline`, `version`, `source`, `summary`, `items`, `diff` as a `MonitorDiff`), and `MonitorRunOutput` gains `fresh` and `error` (`MonitorRunOutputError`: `code` `output_failed` or `output_invalid`, and `message`).
- **Added:** `"monitor.page.changed"` in `MonitorEvent` (a page monitor's run, in `event.data.run`, with its `changes`); `WebhookEvent.type` is typed as `MonitorEvent` (any other string still type-checks).
- **Changed (may break code):** `MonitorCreateParams` is a union of `MonitorSearchCreateParams` (`search` required, `type` optional `"search"`) and `MonitorPageCreateParams` (`type: "page"` and `page` required): a create with neither, or with both `search` and `page`, no longer compiles. The SDK still checks the same at run time.
- **Changed (may break code):** `Monitor.search` is now `MonitorSearch | null`: it is null for a page monitor. Code that reads `monitor.search.query` stops compiling under `strictNullChecks`, and fails at run time on a page monitor; check `monitor.type` or use `monitor.search?.query`.
- **Changed:** the schedule docs give the API's limits: interval `10m` to `90d`, cron runs at least 10 minutes apart. The SDK does not check schedules itself.
- **Changed:** the error contract fixtures follow the backend's current catalog, which adds `run_in_progress` (409: the monitor is already running).
- **Changed:** the `objective` docs say what the API now does: the ranker scores results for it together with the query (retrieval reads only the query), at the same price. The option and its behaviour in the SDK are unchanged.

## 0.2.0

- **Added:** Keenable Monitors. `new Keenable().monitors` calls `https://api.keenable.ai/v1/monitors` (or `KEENABLE_API_URL`): `create`, `list`, `listAll` (async iterator), `get`, `update`, `delete`, `pause`, `resume`, `trigger`, `runs`, `run`, `pages`, `deliveries`, `stats` and `bulk`, with typed results (`Monitor`, `MonitorRun`, `MonitorResult`, `MonitorDelivery`, `MonitorStats`, `BulkResult`, `ListPage<T>`). Monitors need an API key: without one a call throws `KeenableAuthError` (`code: "missing_api_key"`) and sends nothing. `create()` sends an `Idempotency-Key` (`idempotencyKey`, or a new UUID per call), so it is retried safely; `update()`, `trigger()` and `bulk()` are retried only on a 429. `bulk()` needs ids or a filter with a status, a name or non-empty metadata. Monitor ids `.` and `..` are refused before sending, since they would change the request's path.
- **Added:** `verifyWebhook(payload, headers, secret, { toleranceSeconds, now })` checks a Monitors webhook (Standard Webhooks: HMAC-SHA256 through Web Crypto, `whsec_` secret, several signatures, 5-minute tolerance) and resolves to a `WebhookEvent`; a failure rejects with the new `WebhookVerificationError`, also for a timestamp of more than 12 digits, a secret with no key after `whsec_` and a `toleranceSeconds` that is not a positive, finite number.
- **Changed:** the error contract fixtures follow the backend's current catalog, including the Monitors codes `monitors_not_enabled`, `monitor_limit_reached` (403, `KeenableAuthError`), `monitor_option_not_supported`, `idempotency_conflict` (`KeenableAPIError`) and `monitors_unavailable` (503, retryable).

- **Added:** `objective` option on `search()`: what the search is for, in two or three natural sentences, up to 1,000 characters. Left out of the request when unset or empty. The API validates and logs it; it does not change results or price. The search tool offers it to a model.

- **Security fix:** `baseUrl` and `KEENABLE_API_URL` are refused when the part
  before the path has a backslash or a user name or password (`@`).
  `http://evil.example\@localhost` passed the "plain http only to localhost"
  check while `fetch()` sent the request, and the API key, to `evil.example`
  over plain http. The localhost check now also has to hold for the host
  `fetch()` connects to. `http://localhost..` is no longer accepted (one
  trailing dot still is).
- **Changed:** when a custom `fetch` follows a redirect although the SDK passed
  `redirect: "manual"`, the `KeenableRedirectError` now says that the API key
  may have been sent to the redirect's target and should be rotated. The
  `fetch` option's documentation states the requirement.
- **Behaviour change:** `fetch()` refuses a host with an empty label before
  sending: two dots in a row (`a..b`, `example.com..`) or a leading dot
  (`.example.com`). One trailing dot is still fine.

## 0.1.5

- `search()` accepts `excludeDomains`: a list of hosts to keep out of the
  results. A host also excludes its subdomains; up to 1,000 distinct hosts. Any
  iterable of strings (an array, a `Set`) is sent as an array of its entries as
  given, including `[]`; a lone string is one host, and `""` is sent as `[""]`
  so the API rejects it rather than searching unfiltered. The API cleans up
  unambiguous entries (scheme, `www.`, case, port, trailing `/` or dot, query,
  `#fragment`, whitespace; international names become punycode) and rejects
  anything else (paths, suffixes such as `.com`, wildcards, IP addresses,
  `user@host`, invalid hosts) with HTTP 400. If every result is excluded, the
  response can be empty. `site` is unchanged.
- The `keenable_search` tool offers `exclude_domains` alongside `site`.
  `runToolCall` sends the argument as given: only an absent or `null` value (or
  `""`) is unset, a lone string is wrapped, and any other value goes to the
  API, which rejects a malformed one with a 400.
- A rejected entry is a 400 whose `param`, `value` and `reason` name it, and
  whose message ends with the API's `fix`. `value` and `reason` are set only
  when the body's `error` is `invalid_filter`, `undefined` otherwise. `value`
  is usually the entry as sent; a size cap reports the list's size
  (`"2500 entries"` or `"more than 1000 distinct hosts"`) or an over-long
  entry's first 64 characters and `"..."`.
- A search argument JSON cannot encode (a `BigInt`) throws
  `KeenableInvalidRequestError` and sends nothing, in `search()` and
  `runToolCall` alike.

The SDK now matches the Python and Go SDKs case for case: all three run the
shared cases in `scripts/conformance`. Changes marked **Behaviour change** alter
what an existing call does.

- **Fixed:** `Page.publishedAt` is now set for fetched pages. The API sends a
  fetch's publish date as Unix seconds, which the SDK dropped; it is now an
  ISO 8601 UTC string to the second, such as `"2024-05-01T12:00:00Z"`, the
  form search results use. An ISO 8601 string is still kept as sent, so both
  forms work. The same applies to `SearchResult.publishedAt` and
  `acquiredAt`. A number below 1, past the year 9999 (a millisecond value
  too) or not finite is `undefined`, as before.
- **Added:** `Page.truncated` (`boolean | undefined`) and `Page.totalChars`
  (`number | undefined`): whether the API cut `content` at `max_chars`, and
  the full content's length in code points. `undefined` when the API leaves
  them out or sends another type. `content` and `toContext()` are unchanged.
- **Added:** `search()` accepts `mode: "realtime"`, the fastest response, for
  latency-sensitive agent loops. `"pro"`, deeper retrieval, stays the default.
  The API already took it; the type was `"pro"` alone.
- **Added:** `fetch()` takes `maxChars` (cap the content returned; the API
  default is 50000), `live` (`true` fetches the page from its source instead
  of the indexed copy) and `prompt` (an extraction instruction of up to 2000
  characters; `content` is then only the model's output for it). Its second
  argument is now the exported `FetchOptions`, which extends `RequestOptions`,
  so existing calls compile unchanged. An option left unset is not sent,
  `live: false` is not sent, and an empty `prompt` is unset.
- **Added:** `search()` takes `disableCards`: `true` returns ordinary web pages
  in place of Keenable's cards (results Keenable writes for prices, exchange
  rates or company facts, whose URLs expire after one day). It works in the
  `"pro"` and `"realtime"` modes. Only `true` is sent: `false`, the API
  default, is left out. A value that is not a boolean throws
  `KeenableInvalidRequestError` and sends nothing. The `keenable_search` tool
  offers `disable_cards` as a boolean; `runToolCall` sends it only as `true`,
  treats `false`, `null` and `""` as unset, and rejects any other value.

- **Behaviour change:** errors no longer expose `docsUrl`, `billingUrl`,
  `autoTopUpUrl`, `payPerRequest` or `raw`, and the message no longer ends with
  `Docs: <url>`. None of these was in a release. `body` (the API's message) is
  unchanged.
- **Behaviour change:** a 402's message is the SDK's own sentence rather than
  the API's text, which links to billing and checkout pages:
  "Keenable: insufficient credits (402). ..." or, for an x402 or `payment_*`
  response, "Keenable: payment required (402). This SDK does not pay per
  request ...". It is still a `KeenableInsufficientCreditsError`, with `code`,
  `fix`, `requestId` and `body` set, and carries no payment offer.
- **Behaviour change:** `fetch()` refuses more special-purpose addresses, the
  same list in every SDK: `100.64.0.0/10` (carrier-grade NAT, including Alibaba
  Cloud's metadata address), `192.0.0.0/24`, `192.0.2.0/24`, `198.18.0.0/15`,
  `198.51.100.0/24`, `203.0.113.0/24`, and every IPv6 address outside
  `2000::/3` or inside `2001::/23`, `2001:db8::/32`, `2002::/16` or `3fff::/20`
  (so `fc::1`, NAT64 `64:ff9b::/96`, `fec0::/10` and IPv4-compatible
  addresses). It also refuses names under `.localhost`.
- **Behaviour change:** `fetch()` refuses a URL whose host other parsers read
  differently: `https:///host`, `https:host` and `https:/host` (read as
  `https://host/` before), a backslash in the host part, a control character
  anywhere, or a leading or trailing space.
- **Behaviour change:** a `Retry-After` date must be one of the three RFC 9110
  forms with the zone `GMT`. A date with a numeric zone (`+0000`) or none at all
  is ignored and the backoff applies, as in Go.
- **Behaviour change:** an error body that is JSON but not an object (`"oops"`,
  `42`, `null`) no longer becomes the error's detail; the error maps by status
  alone.
- **Behaviour change:** a search result's `title`, `url` and `snippet`, and a
  page's `title` and `content`, are `""` when the API sends something other
  than a string (they were `"42"`, `"[object Object]"` or `"false"`). An array
  inside `results` is skipped like any other non-object.
- **Behaviour change:** a `fetch` you pass that follows a redirect although the
  SDK asks it not to (`redirect: "manual"`) now throws the same, non-retried
  redirect error instead of returning the other host's reply.
- **Behaviour change:** a header name that is not an HTTP token, or a value
  with CR, LF or NUL, in `defaultHeaders` or a call's `headers`, throws
  `KeenableInvalidRequestError` before anything is sent, rather than failing as
  a connection error that was retried.
- **Behaviour change:** `mode: ""` sends `"pro"`, and an empty string filter
  (such as `site: ""`) is not sent, as in Go.
- **Behaviour change:** `baseUrl` with a query or fragment is refused (the path
  was appended after it), surrounding whitespace is ignored, `localhost.` counts
  as localhost, and `http://127.1` is refused as in Python and Go. A blank
  `KEENABLE_API_URL` means the default instead of throwing.
- **Behaviour change:** `limit.max` is set only for an integer from 0 to
  2^53 - 1.
- Fix: a `timeoutMs` over 2147483647 (about 24.8 days) timed out at once,
  because a JavaScript timer fires immediately past that. It now waits that
  long.

- Automatic retries. Connection errors, timeouts, 408, 429 and 5xx are retried
  up to `maxRetries` times (default 2), unless the API marks the error
  `retryable: false`. The wait is the API's `Retry-After` when sent, else
  exponential backoff (0.5 s to 8 s, jittered). A `Retry-After` over 60 s, such
  as the keyless hourly cap, is thrown at once instead of waited out. Pass
  `maxRetries: 0` to turn retries off. Aborting `signal` cancels a pending
  retry.
- New `KeenableTimeoutError`, a `KeenableConnectionError` subclass, for a
  request that did not answer within `timeoutMs`.
- `search()` and `fetch()` take `timeoutMs`, `maxRetries` and `headers` for
  that call (the new `RequestOptions` type); the client takes `maxRetries` and
  `defaultHeaders`. `X-API-Key` can only come from `apiKey`.
- `SearchResponse.requestId` and `Page.requestId` (body `request_id`, else the
  `X-Request-Id` header).
- Fix: `fetch()` refused every hostname starting with `fc`, `fd` or
  `fe8`-`feb` (such as `fdic.gov` or `fcbarcelona.com`) as a "private
  address". Only IPv6 literals in those ranges are refused now, and IPv4
  multicast, reserved and broadcast addresses are refused as in Python and Go.
- Fix: redirects are no longer followed. `fetch` would have carried the
  `X-API-Key` header to whatever host a redirect named. A redirect now throws
  `KeenableConnectionError`.
- `timeoutMs` and `maxRetries` are validated: a non-positive timeout or a
  negative or fractional retry count throws `KeenableInvalidRequestError`.
- Fix: a `Retry-After` header that is not a number or an HTTP date (`1.5`,
  `-1`, `Jan 1`) was read as a date in the past, so the retry came at once. It
  is now ignored, and the backoff applies, as in Python and Go.
- Fix: a call whose `signal` is already aborted throws without calling
  `fetch`, even a custom `fetch` that ignores the signal.
- Fix: `Page.url` falls back to the URL you asked for when the API sends an
  empty one, as in Python and Go.

- Errors carry the API's agent-ready fields: `code`, `error`, `fix`,
  `retryable`, `retryAfterSeconds` (from the body, else the `Retry-After`
  header), `requestId` (body, else `X-Request-Id`), `param` and `limit` (a new
  `RateLimitInfo` type). Each is `undefined` when the API does not send it.
- New `KeenableInsufficientCreditsError` (alias `KeenableCreditsError`) for HTTP 402. It extends
  `KeenableAPIError`, so existing handlers keep working.
- A 403 whose `code` is `target_blocked` (the fetched site refused us) is now a
  plain `KeenableAPIError` labelled "Keenable API error (403)" rather than a
  `KeenableAuthError`. Without a `code`, 401/403 behave as before.
- When the API sends `fix`, the error message ends with it (". <fix>"), as in
  the Go and Python SDKs. A `Retry-After` header is capped at a year, so an
  oversized value can never break error handling. The same year cap applies to
  a far-future `Retry-After` date and to the body's `retry_after_seconds` and
  `retryAfter`; a body value too large for a double (such as `1e400`) is
  dropped and the next source of the delay is used, as in the other SDKs.
- Errors carry the API's `type` (error format v1, new `KeenableErrorType`):
  `invalid_request_error`, `authentication_error`, `permission_error`,
  `billing_error`, `rate_limit_error`, `target_error` or `api_error`. An API
  that does not send it gets one derived from the status and `code`, so `type`
  is set on every `KeenableAPIError` from a response. A 401/403 whose type is
  `target_error` is not a `KeenableAuthError` (as `target_blocked` already was).
- `error.message` ends with `(code: <code>)` and `(request_id: <id>)` when the
  API sends them, the way Stripe's SDKs print the request id. `body` is unchanged, and so is the message of a
  response without any of these fields.
  A message that already ends in a period no longer gets a second one before
  the fix.

- `toContext()` (search results and fetched pages) drops markdown images and
  `<img>` tags, and resolves relative links against the result's URL (or keeps
  just the link text when it cannot). Absolute links are unchanged, and lines
  left holding only pipes and dashes are dropped. The `maxChars` budget counts
  the cleaned text. Fenced code blocks, inline code and `name[i](x)` calls are
  left alone. `snippet` and `content` are untouched.

- `toContext()` (search results and fetched pages) flattens markdown tables:
  delimiter rows (`|---|:-:|`) are dropped, and each row becomes its non-empty
  cells joined with " · " and ended with ";" (one is not added when the last
  cell already ends in ";"), so rows stay apart once a search snippet's
  whitespace is collapsed. A line is a row when it sits under another
  row or over a delimiter row, or looks like one on its own (`| a | b |`), so
  prose such as `|x| is ...` is left alone. A pipe after an odd run of
  backslashes (`\|`) is a literal pipe. A row left with no cells,
  such as one that held only avatar images, is dropped. Tables inside fenced
  code are left alone, and a pipe inside inline code does not split a cell.

- `SearchResponse.toContext()` and `cited()` take `maxSnippetChars` (default 2000,
  new constant `DEFAULT_CONTEXT_MAX_SNIPPET_CHARS`): each result's cleaned text
  is cut at the last space at or before that many characters and ends in "…",
  so one whole-page snippet no longer takes the whole `maxChars` budget. The
  budget counts the capped text. Pass `null` for the old uncapped behaviour;
  a value below 1 also disables the cap (in Go, 0 means the default and a negative value disables it).
  `Page.toContext()` is unchanged.

## 0.1.4

- `search()` accepts `maxResults` (1 to 50) and `queryTime`.

## 0.1.3

- `SearchResult.description` and `Page.description` are deprecated: the API no
  longer fills them. Read `snippet` / `content`.

## 0.1.2

- The request deadline and the caller's `AbortSignal` now cover the response
  body, not just the headers.

## 0.1.1

- Added `SearchResponse.cited()`: the results `toContext()` actually rendered,
  in citation order.
- Added `Page.toContext()`: a fetched page renders as the same numbered,
  citable block as search results, and `keenable_fetch` returns it.
- Added `clientSource` so an integration keeps its own traffic attribution.
- `toContext()` collapses whitespace in snippets, and skips an over-budget
  result instead of stopping at it, so citation numbers stay contiguous.
- `fetch()` refuses IPv4-mapped IPv6 addresses (`[::ffff:169.254.169.254]`)
  and trailing-dot hosts before any request is sent.
- Tool-call arguments that are not a JSON object raise
  `KeenableInvalidRequestError` instead of silently becoming "no query".
- The package version is injected at build time, so the User-Agent can't go
  stale.

## 0.1.0

- Initial release: search, fetch, `toContext()`, and the `keenable_search` /
  `keenable_fetch` tools. Keyless by default.
