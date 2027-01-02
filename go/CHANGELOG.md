# Changelog

## Unreleased

- **Fixed:** a 402 for an API key that reached its own spend limit (code `api_key_spend_limit_reached`) no longer says the organization is out of credits. The message is now "Keenable: API key spend limit reached (402): " and the API's own message and fix, which say to wait for the reset, raise the limit or use another key, and `ToolErrorResult` passes both on. It is still an `*InsufficientCreditsError` and is still not retried. Other 402s are unchanged.
- **Added:** `SpendLimit` on `APIError` (new `SpendLimitInfo`: `AmountUSD`, `Period`, `ResetsAt`): the limit set on that key and when it starts again. The reset time is empty for a limit on the key's total spend. `ToolErrorResult` adds it as `spend_limit`. A failed page of a fetch has it too, as `SpendLimit` on `FetchError`.
- **Changed:** `Fetch` and `FetchWithOptions` return an `*InvalidRequestError` (`Param` `urls`) without sending anything when a call has more URLs than the API takes (20, 10 without a key). Before, the SDK checked this only when it also held a URL the SDK refuses; other long batches went to the API and came back as a 400 `invalid_parameter` API error, so code that catches that error for a long batch should catch this one.
- **Added:** `RenewsAt` on `APIError`: on an insufficient-credits 402, the ISO 8601 time when the organization's free allowance renews, as the API's `renews_at` (such as `2027-01-15T00:00:00.000Z`), so an agent can wait instead of giving up. The error's message then says "until the free allowance renews at <time> or a human with console access adds more", and `ToolErrorResult` adds `renews_at`. It is empty on any other status, when the API sends none (no free allowance) and when the value is not a valid time with a zone. It does not change when a request is retried.
- **Changed (breaking):** `FetchOptions.Links` is `*int`, like `Images`; it was `int`. Nil is unset, and a pointer to zero is now sent, as the other SDKs do, so the API can refuse it (it takes 1 to 1,000). To migrate, replace `Links: 50` with `links := 50` and `Links: &links`.
- **Fixed:** `Fetch` with an API key is no longer sent again after a timeout, a lost connection, a 408 or a 5xx, including `target_timeout`; only a 429 is retried. The API finishes and bills a fetch whose caller has gone, and bills each page again when the call is repeated, so one `Fetch` could be billed up to three times with the default two retries. These errors are now returned after the first attempt; call `Fetch` again yourself if a second charge is acceptable. Search, and `Fetch` without a key, are retried as before.
- **Fixed:** `net/http` no longer sends a keyed `Fetch`, or a Monitors change that has a body, a second time on its own when the connection fails with no answer. It could do so with an `Idempotency-Key` header set, or over HTTP/2 with Go before 1.27.
- **Docs:** the README and package doc say what an API key does: it gives your organization its own rate limit with no hourly cap, lets one fetch read 20 URLs instead of 10, and is required for Monitors. They said it only lifts the hourly rate limit. The README also starts with a block for AI agents to copy into `AGENTS.md` or `CLAUDE.md`.

## 0.8.0

- **Removed (breaking):** `Description` on `SearchResult`. It was deprecated and always nil; read `Snippet`. Code that reads or sets it no longer compiles. `Page.Description` stays.
- **Fixed:** `ToContext` (on `SearchResponse` and `Page`) also drops reference-style images (`![alt][ref]`, `![alt][]`), `<source srcset>` tags (as in `<picture>`) and `<image>` tags with a URL (as in SVG). Before, only inline images and `<img>` tags were dropped; a `<source src>` in `<audio>` or `<video>` still stays. Any `![` left outside code loses its `!`, so a shortcut image (`![alt]`) becomes `[alt]`; reference definitions (`[ref]: url`) stay, since reference links use them. Fenced code blocks and inline code are unchanged.
- **Fixed:** `APIError.Value` and `.Reason` are set again for a rejected filter entry (such as `ExcludeDomains: []string{"example.com/blog"}`). The API now sends that 400 with `code: "invalid_parameter"` instead of `error: "invalid_filter"`, so both were always empty; they are now read from any 400 that sends them. Code that checked `api.Title == "invalid_filter"`: recognise the rejected parameter by `api.APICode == "invalid_parameter"` (and `api.Param`), and check `api.Value` and `api.Reason` each for `""` before showing them, since either can be missing.
- **Added:** `Order` and `Before` on `LiveDeliveryParams`. `Order: "desc"` lists a monitor's deliveries newest first; page on with `Before`, the ID of the last delivery you got. `"asc"` (the default when empty) is oldest first, paged with `After` as before. The API refuses `After` with `"desc"` and `Before` without it (400 `invalid_request`). Keyed literals such as `keenable.LiveDeliveryParams{After: "dlv_7", Limit: 5}` are unaffected; an unkeyed one (`{keenable.RequestOptions{}, "dlv_7", 5}`) no longer compiles, so name the fields.
- **Added:** `RunToolCallWith(ctx, client, name, arguments, keenable.ToolCallOptions{AllowURL: ...})`. `AllowURL` is the host's URL policy: it is asked about each URL of a `keenable_fetch` call before anything is sent. A refused URL is not sent, keeps its number and comes back as `[n] <url> - failed: the host's URL policy does not allow this URL (code: url_not_allowed, retryable: false)`; when every URL is refused, the call returns an `*InvalidRequestError` and sends nothing. `RunToolCall` is unchanged and allows every URL. Before asking `AllowURL`, the whole URL list is checked as `Fetch` checks it: an empty URL, a control character, surrounding spaces, or more URLs than the API takes (20 with a key, 10 without) returns an `*InvalidRequestError` and sends nothing, so a refused entry can't hide a mistake in the call.
- **Added:** `ToolCallOptions` embeds `RequestOptions` (`Timeout`, `MaxRetries`, `Headers`), sent with the search or fetch a tool call makes, as on `SearchOptions` and `FetchOptions`.
- **Fixed:** a `keenable_fetch` result the API sent as something other than an object (`null`, say) no longer moves the later pages into the wrong URL's slot: that URL alone says the API returned no result for it. When every page failed, the returned `*APIError` carries the fetch response's `RequestID`.
- **Added:** `ToolErrorResult(err)` renders an error from `RunToolCall` as the JSON tool result to send back to the model: `error` (the API's code, else its type; `invalid_request`, `timeout`, `connection` or `tool_error`), `message`, and when set `status`, `retryable`, `retry_after_seconds`, `fix` and `request_id`. Wrapped errors work.
- **Added:** `AllowURL` is also asked about a `keenable_search` query that the API would fetch rather than search (a single URL, with or without a scheme or a `site:` prefix, and no `exclude_domains`); a refused one returns an `*InvalidRequestError` and sends nothing. That URL first goes through the same target check as `Fetch`, so a host that URL parsers read differently (a `%` or a backslash in it) or a private address is refused without asking the policy. Without it, a model could reach a refused host through a search.
- **Changed:** `ToolErrorResult`'s `retryable` is `false` for a `payment_*` error or a target error other than `target_timeout`, which the client never retries, even when the API marks them retryable. A 402, an HTTP one or a failed page's, gets the SDK's own message and no `fix`, since the API's text links to billing or checkout pages. A failed page's error without a `type` gets one from its status and code, so a page's `target_unreachable` is not retryable either. `retryable` stays `true` for a `Retry-After` over a minute: it says whether sending again can succeed, not whether the client waits that long.
- **Changed:** a page of a `keenable_fetch` call that failed while others were read is now `[n] <url> - failed: <message> (status: S, code: C, retryable: true|false) Fix: F`, with only the parts the API sent. When every page failed, the returned `*APIError`'s `Body` is the page's message.
- **Added:** `Warnings` on `Page` (`[]SearchWarning`, as on `SearchResponse`): `prompt_input_truncated` (the page was too long and the model read only its start) or `prompt_answer_truncated` (the answer stops early), with `Path` `/content/prompt`. Nil when the API sends none.
- **Added:** `Variants` on `BillingPrice` (`[]BillingPriceVariant`: `Snippets`, `DataPolicy` `"standard"` or `"zdr"`, `UnitPrice`, `Source` `"list"` or `"contract"`): the price of a search SKU that depends on snippets or zero data retention. Only with an API key; nil otherwise, and a malformed entry is skipped.
- **Added:** `MonitorListParams.Activity` for `LiveMonitorsService.List` (activity is on list and get only: `ListAll` ignores it), and `LiveMonitorsService.GetWithOptions` with `LiveGetParams.Activity`, send `activity=true`. New models `LiveActivity` (`Active`, `Empty`, `WithMatches`, `ByImportance`, `Days`), `LivePageActivity` (`Deliveries7d`, `LastMatches`, `Days`) and `LiveActivityDay` (`Date`, `Deliveries`, `Results`, `Spend`) fill `List.Activity`, `List.PageActivity` and `LiveMonitor.Activity`. `Days` is nil on a server that predates it. A day's `Spend` gets a missing `AmountDecimal` from `Amount`, as `Money` is read elsewhere in the SDK. `Money` and `LiveActivityDay` stay plain structs with no JSON decoder of their own, so they embed in your own types.
- **Added:** `AcquiredAt` on `Page`: when Keenable captured the copy the content comes from, as ISO 8601 UTC. Nil when absent.
- **Added:** `Status` on `Page` (`ok`, or `invalid_url`, `no_content`, `failed` on an entry with `Error`) and on `FetchResponse` (`ok`, `partial`, `failed`).
- **Changed:** `Fetch` with several URLs no longer sends a URL the SDK refuses (private, scheme-less, `ftp://`). That URL comes back in its position as a failed `Page` with `Status` `invalid_url`, no `ID`, and an `Error` from the error catalog: `Code` `private_url_not_allowed` (403, `permission_error`) for an internal host or private address, else `invalid_parameter` (400, `invalid_request_error`), `Retryable` false. The rest are sent in order as one request; the server's entries keep their own ids, whose suffix counts the URLs sent, and `FetchResponse.Status` is recomputed over every entry (`ok`, `partial` or `failed`; an entry fails when it has an error object or a status other than `ok`). `FetchResponse.Raw` stays the body the API sent. When a URL is held back, the count passed is checked against the API's limit first (20 with a key, 10 without); an answer that is not one object per URL sent is an `APIError`; and a target error the API returns for the whole call (such as a 403 `target_blocked`) becomes each sent URL's `Page`, while other errors are still returned. It still returns an `InvalidRequestError` and sends nothing for a single refused URL or when every URL is refused, and now also when any URL is empty, has a control character or has a leading or trailing space. `RunToolCall` for `keenable_fetch` follows the same rule.
- **Added:** `MaxImages` on `SearchOptions` (0 to 25, sent as `max_images`; nil is unset), and `Image`, `Favicon` and `Images` (`[]PageImage`) on `SearchResult`. Blank values are nil.
- **Changed:** the error contract follows the backend catalog's new `endpoint_moved` summary and fix: the message says what replaces a removed endpoint, or that nothing does, and a `Link` header with `rel="help"` links the docs. The SDK passes both through as sent, so nothing else changes.
- **Changed (behaviour):** `Search`, `Fetch` and the other calls no longer retry a target error other than `target_timeout` (such as the site's own `target_rate_limited`, or a `target_error` with no code), or a `payment_*` error (such as `payment_verification_unavailable`), even when the API marks it `Retryable`. The API has already tried the site before answering, so each SDK retry read the site again, and a site that had just answered 429 was read once more; and this SDK can't pay, while an x402 payment may already have settled. `APIError.Retryable` still carries the API's value, so you can try again later yourself. Other errors are retried as before.
- **Changed:** the API now sends `retryable: false` for `target_unreachable` (502: none of Keenable's fetchers could get the page) and `payment_facilitator_error` (502: the x402 payment may have settled, so a retry can pay twice). The SDK honors that flag, so it doesn't retry those responses; with the change above, it doesn't retry them from a server that still sends `retryable: true` either. After `payment_facilitator_error`, sign a new payment only once you have checked on the network named in the offer that the original payment did not settle and can no longer settle. The error contract follows the backend catalog.
- **Added:** `ID` on `SearchResponse`, `SearchResult`, `FetchResponse` and `Page`, as plain strings (json tag `id`). A response id is `srh_` (search) or `fch_` (fetch) and eight lowercase words joined by hyphens, such as `srh_pawn-sip-vector-sad-agua-bower-low-kou`; a result's or page's id is the response id, a dot and its position from 1 (`srh_pawn-sip-vector-sad-agua-bower-low-kou.1`), and a failed page has one too. They are read from the body only: a different value from `RequestID` and the `X-Request-Id` header, which are unchanged. Empty on servers that predate them.
- **Added:** `Client.Feedback(ctx, target, rating, opts)`: tells Keenable whether a search, fetch, session, monitor or delivery helped, with `POST /v1/feedback` (keyed or keyless), and returns the `fbk_` id (`fbk_` and eight lowercase words). New types `FeedbackTarget` (`Type`, `ID`; a search is rated by its `srh_` id and a fetch by its `fch_` id, either by a Time Machine `tmc_` id, and results by `<target id>.<n>`), `FeedbackTargetType` and `FeedbackRating` (string types with constants for today's values, so values the API adds later work), `FeedbackResultLabel` (`ID`, a result's id, and `Rating`) and `FeedbackOptions` (`Results`, `Comment`, and the embedded `RequestOptions`). Empty `Results` and `Comment` are left out. Retries are safe: the API returns the first id for the same body within 24 hours.
- **Added:** `ClientModel` on `SearchOptions` and `FetchOptions`: the exact, versioned ID of the model making the call, such as `claude-opus-5-5`, `gpt-5.5`, `gemini-2.5-pro` or `anthropic/claude-sonnet-4.5`. It is sent as the `X-Keenable-Client-Model` header, keyed or keyless, never in the body, and replaces a header of that name from `Options.Headers` or `RequestOptions.Headers`. Analytics only: it does not change the results or the price. Leave it out if you don't know the exact ID. It is checked like `SessionID`: printable ASCII only (U+0020 to U+007E), anything else is an `InvalidRequestError` and sends nothing, surrounding spaces are dropped and empty is unset. The SDK checks nothing more: the API ignores placeholders and bare family names such as `unknown` or `claude` (and values over 100 characters or with other characters) and still answers the request. Servers that predate it ignore the header.
- **Added:** `APIError.DocsURL`: the error's entry in the error reference, `https://docs.keenable.ai/errors#<code>` with `_` written as `-` (e.g. `#rate-limit-per-second`). It is the body's `docs_url` when that is such a link, else built from `APICode`; empty when there is no code. Any other URL in the body's `docs_url` is not passed on. It is not added to `Error()`.
- **Added:** `InvalidRequestError.Param` names the argument at fault as the API spells it (`query`, `url`, `base_url`, `max_retries`, `timeout`, `headers`, a filter's wire name, `monitor_id`, `session_id`, `client_model`, ...), the same value as in the other SDKs; empty when no single argument is. `SDKCode()` stays `invalid_request`.
- **Changed:** the missing-API-key messages and the key links now point to https://app.keenable.ai/console/api-keys, the page the API's own messages name, in place of https://keenable.ai/console. The missing-API-key message, raised before anything is sent, starts with "Keenable: " in place of "Keenable authentication failed (401): ", since no request got a 401.

## 0.7.0

- **Added:** `AnthropicTools` (`[]AnthropicToolDefinition`) and `GeminiTools` (`[]GeminiToolDefinition`): `keenable_search` and `keenable_fetch` in the Anthropic Messages shape (`name`, `description`, `input_schema`) and the Gemini Interactions API shape (`type: "function"`, `name`, `description`, `parameters`), built from `Tools` so the definitions are the same. `RunToolCall` already takes an Anthropic `tool_use` block's `Input` (`json.RawMessage`) and a Gemini Interactions `FunctionCallStep`'s `Arguments` (`map[string]any`) as they come.
- **Deprecated:** `Client.MonitorsV1` and the v1 `MonitorsService`, `Monitor`, `MonitorResult` and `MonitorDelivery` have `Deprecated:` notes: the v1 Monitors API is removed on 9 March 2027. Each names the v2 type to use (`LiveMonitorsService`, `LiveMonitor`, `LiveResult`, `LiveDelivery`).
- **Changed:** the README says which type names are v1 and which are v2 (`LiveMonitor`, `LiveDelivery`, `LiveResult`).
- **Added:** `SDKCode()` on every error (and on the `keenable.Error` interface): the SDK's category, one of the `Code*` constants (`invalid_request`, `connection`, `api_error`, `auth`, `rate_limit`, `webhook_verification`), as Rust's `Error::sdk_code`. To branch on the API's own reason, such as `invalid_parameter`, read `APIError.APICode`: that is the value the Python, TypeScript and Rust SDKs call the error's `code`.
- **Deprecated:** `Code()` on every error. It returns the same value as `SDKCode()`, as before, and will be removed in a later release. Replace `Code()` with `SDKCode()` to keep every existing match. A comparison of `err.Code()` with an API-only code such as `"invalid_parameter"` never matched; to branch on the server's reason, compare `APIError.APICode`. `"invalid_request"` is both an SDK category (local validation, as for an empty query) and an API code, so keep it on `SDKCode()` unless you mean only the server's rejection. `Error()` is unchanged and still ends with `(<SDKCode()>)`.
- **Changed:** the README links the Keenable Discord community and X account.

## 0.6.0

- **Changed (breaking):** The primary monitors client now uses Live Monitors v2. Use `MonitorsV1` for v1 topic and page monitors. V2 supports bulk operations, delivery usage and result pagination.
- **Changed (breaking):** Live Monitors v2 schedules read and write `"live"`: `ScheduleLive()` makes one and `LiveSchedule.IsLive()` tells it apart; decoding a monitor with `"schedule":"live"` no longer fails. A nil `LiveCreateParams.Schedule` is left out and delivers every 10 minutes; nothing sends a null schedule.
- **Added:** `LiveCreateParams.SnippetMaxLength` and `LiveMonitor.SnippetMaxLength` (180 to 10,000 characters; nil for the snippet's own length), and `snippet_max_length` in `Update` and `UpdateMany`.
- **Added:** `LiveMonitor.DeletedAt`; `Status` can be `deleted`. `Delete` returns the deleted monitor with `DeletedAt` and `RestorableUntil`; `Restore` brings it back until then.
- **Changed (breaking):** `DeleteMany` returns a `LiveBulkDeleteResult` with `Data`, the deleted monitors; `UpdateMany` returns a `LiveBulkUpdateResult` (it was `LiveBulkResult`).
- **Changed (breaking):** `LiveDelivery.Usage` is a `*LiveUsage` (`Items` of `SKU`, `Quantity`, `Price`, and `Total`, as `Money`), not raw JSON. Delivery ids are strings such as `dlv_123`, and so are the `after` cursor and a delivery's result cursor (`dlv_123.50`, with its `next_url`).
- **Changed (breaking):** a v2 webhook event's monitor is `WebhookEventData.LiveMonitor`, the whole v2 monitor; `Monitor` is set only for v1 monitors. The v2 fields added to `Monitor`, `MonitorSearch` and `MonitorSchedule` for signed events are gone.
- **Fixed:** formatting a v1 `Monitor` or a `List` with `fmt` (`%v`, `%+v`, `%#v`) no longer prints `Raw`, which holds the webhook secret in the response to `Create`. The v2 `LiveWebhook` formats without `Secret` and `Headers`.

## 0.5.0

- **Added:** `SessionID` on `SearchOptions` and `FetchOptions`: your own ID for grouping related requests, such as one agent run's searches and fetches. It is sent as the `X-Keenable-Session-Id` header, keyed or keyless, never in the body, and replaces a header of that name from `Options.Headers` or `RequestOptions.Headers`. Printable ASCII only (U+0020 to U+007E): anything else is an `InvalidRequestError` and sends nothing. Surrounding spaces are dropped and empty means unset. The API keeps the first 128 characters. Put the header in `Options.Headers` to send it on every call.
- **Changed (behaviour):** `Client.Search` and the `keenable_search` tool no longer send `mode: "pro"` when `SearchOptions.Mode` is empty (or `opts` is nil); they leave `mode` out, so the API applies your organization's default search mode. `Client.Search` calls that set `Mode` are unchanged. The `keenable_search` tool takes no mode, so its searches now always use the organization default; to pin a mode, call `Client.Search` with `Mode` set. `Client.Search` calls that did not now follow the organization default, which is `"pro"` unless Keenable set another for your organization, so most results stay the same. `DisableCards` and `Moderation` work only in `"pro"` and `"realtime"`; with an empty `Mode` the API checks them against the organization default and answers 400 if it is neither.
- **Added:** `client.Identity(ctx, opts)` reads `GET /v1/auth/user` (read-only, free) as an `*Identity`: who the API key belongs to, with `UserID` and `OrgID` (the organization whose balance and rate limit the key uses), and `Email`, `DisplayName` and `OrgName` (`*string`), each nil when the API doesn't have it. It needs an API key: without one it returns an `*AuthError` with `APICode` `"missing_api_key"` and sends nothing, as Monitors calls do. `opts` (`*RequestOptions`) may be nil.
- **Added:** `SearchResponse.Usage` (`*Usage`): what the search cost and, with a key, `Cost` and `Balance` in US dollars. Nil on keyless calls.
- **Changed:** `Usage` is read field by field, so a malformed `cost` or `balance` no longer loses the other fields.
- **Changed:** the `keenable_search` tool's `moderation` description: supported for a URL query when `exclude_domains` is set.
- **Added:** `Usage.Cost` and `Usage.Balance` (`*Money`, US dollars) on a fetched page: what the page cost and the organization's balance after it. Nil when the API does not send them. Each carries `AmountDecimal`, the exact decimal string, as in `Billing`: add costs with it rather than with `Amount`.
- **Added:** `client.Billing(ctx, opts)` reads `GET /v1/billing` (read-only, free) as a `*Billing`: `Prices` (`[]BillingPrice` with `SKU`, `Unit`, `UnitPrice`, and with a key `ListUnitPrice` and `Source`) and `Account` (`*BillingAccount`, nil without a key: `Balance.Available`, `BillingURL`, `AsOf`). Amounts are `Money{Amount, AmountDecimal, Currency}` with `Amount` a `float64` in US dollars (up to nine decimal places, negative for an account in debt; 0 when the API sends no finite number, such as an older server's string) and `AmountDecimal` the same amount as an exact decimal string (`"0.004"`: up to nine decimal places, no trailing zeros, no exponent, `"0"` for zero) to add amounts with `big.Rat` without float error; `Amount` is for display. From an older server that sends no `amount_decimal`, `AmountDecimal` is `Amount` written that way.. The key is optional and the path is `/v1/billing` either way (no `/public` variant). `opts` (`*RequestOptions`) may be nil.
- **Changed:** the `keenable_search` tool's `objective` description is shorter (about 330 characters): use it for multi-step or ambiguous searches, say what the query leaves out and what earlier searches found, and stay within 1,000 characters.
- **Added:** `SearchOptions.Moderation`: `"moderate"` or `"strict"` filters unsafe results; empty, the default, is no moderation and is not sent. The `keenable_search` tool offers it as an enum. The API supports it in `"pro"` and `"realtime"` modes and answers 400 when the query is a URL.
- **Added:** `SearchResponse.Warnings`, a slice of `SearchWarning` (`Code`, `Path`, `Message`) naming what a request should change, such as a deprecated parameter. Nil when the API sends none.
- **Changed:** `FetchOptions.MaxAgeHours` documents `-1`: read only Keenable's stored copy, of any age, never the live page; a page with no stored copy comes back with `Error` set (404). It works with `Prompt`, `Schema`, `Links` and `Images`. The API accepts `-1` or `0` to `720` and answers any other negative value with a 400. The `keenable_fetch` tool's `max_age_hours` now allows `-1` (`minimum: -1`) and its description says so. The SDK sends the value as given, as before.

## 0.3.0

- **Changed (breaking):** `Fetch` and `FetchWithOptions` take `[]string` URLs and send one `POST /v1/fetch`. They return a `*FetchResponse` whose `Results[i]` is the `Page` for `urls[i]`, with `Error` (a `*FetchError`) set when that URL failed. `FetchOptions` has `MaxChars`, `Prompt`, `Schema`, `Links`, `Images` and `MaxAgeHours`, sent only when set; the API checks their values. `Live` and `Page.RequestID` are gone (`FetchResponse.RequestID` replaces it), and there is no separate `FetchMany`.
- **Changed (breaking):** the `keenable_fetch` tool matches `Fetch` and the hosted MCP tool: it takes `urls` (1 to 20), `max_chars` (per page), `prompt` and `max_age_hours` (0 reads live). `urls` is required and the old `url` argument is gone: a call that sends only `url` is an invalid request. The context budget without `max_chars` is split across the pages, so a call stays about the size one page was. `RunToolCall` returns each page as its own numbered block and a URL that failed as a `[n] <url> - failed: <reason>` block; it fails only when no URL could be read.
- **Changed (breaking):** what a search monitor finds is now called a result. `client.Monitors.Pages` is `client.Monitors.Results` and calls `GET /v1/monitors/{id}/results`; `PageList` is `ResultList` and `MonitorPagesParams` is `MonitorResultsParams`. The old names are gone, with no aliases.
- **Changed (breaking):** webhook event names: `monitor.hit` is `monitor.result.found`, `monitor.update` is `monitor.result.changed` and `monitor.change` is `monitor.page.changed`. `WebhookEventData.Result` is unchanged. A check against an old name still compiles but never matches, so search your webhook handlers for them.
- **Removed:** fields the API no longer sends: `MonitorResult.Score`, `Favicon` and `Highlights`; `Monitor.AgentRunID`, `Backfill`, `MemoryScope`, `EstimatedCostUSD` and `CostThisMonthUSD`; `MonitorRun.Usage`.
- **Added:** page monitors. `client.Monitors.Create(ctx, &keenable.MonitorCreateParams{Type: "page", Page: &keenable.MonitorPageTarget{URL: ..., WatchFor: ..., Sensitivity: ...}})` watches one page and reports the changes worth telling. `MonitorUpdateParams.Page` merges into the stored page (a new `URL` starts a new baseline) and `RemovePageWatchFor` clears `watch_for`. `Create` refuses before sending a `Type` other than `"search"` or `"page"`, a page monitor without `Page.URL` or with `Search`, and a search monitor with `Page`.
- **Added:** `client.Monitors.Versions(ctx, id, &keenable.MonitorVersionsParams{Limit: ..., Cursor: ...})` reads a page monitor's history (`GET /v1/monitors/{id}/versions`) as a `*VersionList` of `MonitorVersion`.
- **Added:** `Monitor.Type`, `Monitor.Page` (`*MonitorPageTarget`) and `Monitor.DisabledReason` (`*MonitorDisabledReason`: `Code` `runs_failed`, `webhook_unreachable` or `data_policy` (a page monitor whose organization turned on zero data retention), and `Message`). `Monitor.Type` is "search" when a response leaves it out, as in the other SDKs.
- **Added:** typed run fields: `MonitorRun.Changes` is a `*MonitorRunChanges` (with `Diff *MonitorDiff`), and `MonitorRunOutput` gains `Fresh` and `Error` (`*MonitorRunOutputError`: `Code` `output_failed` or `output_invalid`, and `Message`).
- **Added:** the `monitor.page.changed` webhook event (a page monitor's run, in `WebhookEventData.Run`, with its `Changes`) is documented on `WebhookEventData.Run`.
- **Changed (breaking):** `Monitor.Search` is now `*MonitorSearch`, nil for a page monitor; `MonitorRun.Changes` changes from `any` to a typed pointer. Code that passes `m.Search` as a `MonitorSearch` no longer compiles, and `m.Search.Query` panics on a page monitor; check `m.Type` or `m.Search != nil` first.
- **Changed:** the schedule docs give the API's limits: interval `10m` to `90d`, cron runs at least 10 minutes apart. The SDK does not check schedules itself.
- **Changed:** the error contract fixtures follow the backend's current catalog, which adds `run_in_progress` (409: the monitor is already running).
- **Changed:** the `Objective` docs say what the API now does: the ranker scores results for it together with the query (retrieval reads only the query), at the same price. The option and its behaviour in the SDK are unchanged.

## 0.2.0

- **Added:** Keenable Monitors. `client.Monitors` calls `https://api.keenable.ai/v1/monitors` (or `KEENABLE_API_URL`): `Create`, `List`, `ListAll` (a `*MonitorIterator`), `Get`, `Update`, `Delete`, `Pause`, `Resume`, `Trigger`, `Runs`, `Run`, `Pages`, `Deliveries`, `Stats` and `Bulk`, with typed results (`Monitor`, `MonitorRun`, `MonitorResult`, `MonitorDelivery`, `MonitorStats`, `BulkResult`, `List[T]`). Monitors need an API key: without one a call returns an `*AuthError` (`APICode` `missing_api_key`) and sends nothing. `Create` sends an `Idempotency-Key` (`IdempotencyKey`, or a new UUID per call), so it is retried safely; `Update`, `Trigger` and `Bulk` are retried only on a 429. In `MonitorUpdateParams`, `RemoveName`, `RemoveSchedule`, `RemoveOutputSchema`, `RemoveWebhook` and `RemoveMetadata` send null and win over the value. Monitor ids `.` and `..` are refused before sending, since they would change the request's path.
- **Added:** `VerifyWebhook(payload, headers, secret, *WebhookOptions)` checks a Monitors webhook (Standard Webhooks: HMAC-SHA256, `whsec_` secret, several signatures, 5-minute tolerance) and returns a `*WebhookEvent`; a failure is the new `*WebhookVerificationError` (`Code()` `webhook_verification`), also for a timestamp of more than 12 digits and a secret with no key after `whsec_`.
- **Changed:** the error contract fixtures follow the backend's current catalog, including the Monitors codes `monitors_not_enabled`, `monitor_limit_reached` (403, `*AuthError`), `monitor_option_not_supported`, `idempotency_conflict` (`*APIError`) and `monitors_unavailable` (503, retryable).

- **Added:** `SearchOptions.Objective`: what the search is for, in two or three natural sentences, up to 1,000 characters. Not sent when empty. The API validates and logs it; it does not change results or price. The search tool offers it to a model.

- **Security fix:** `Fetch` refuses loopback and private hosts spelled with
  Unicode compatibility characters, which a browser or Node folds to plain
  ones: `①②⑦.0.0.1`, `𝟏𝟐𝟕.0.0.1`, `ℓocalhost`. Hosts are now NFKC-normalized
  before the check, as in the Python and TypeScript SDKs. This adds the
  module's first dependency, `golang.org/x/text`.
- **Changed:** `Fetch` refuses a host with an empty label before sending: two
  dots in a row (`a..b`, `127.0.0..1`, `example.com..`) or a leading dot
  (`.example.com`). One trailing dot is still fine.
- **Changed:** `BaseURL` and `KEENABLE_API_URL` are refused when they have a
  user name or password, or a backslash before the path. Plain `http` is
  accepted only for `localhost`, `127.0.0.1` and `::1` spelled exactly so (one
  trailing dot is ignored); fullwidth letters and `localhost..` no longer
  count.

## 0.1.5

## 0.1.2

`SearchOptions` gains `ExcludeDomains`: a list of hosts to keep out of the
results. A host also excludes its subdomains; up to 1,000 distinct hosts. The
API cleans up unambiguous entries (scheme, `www.`, case, port, trailing `/` or
dot, query, `#fragment`, whitespace; international names become punycode) and
rejects anything else (paths, suffixes such as `.com`, wildcards, IP addresses,
`user@host`, invalid hosts) with 400. A nil slice is unset; a non-nil empty
slice is sent as `[]`. If every result is excluded, the response can be empty.
`Site` is unchanged. The `keenable_search` tool offers `exclude_domains`
alongside `site`.

A rejected entry is a 400 whose `APIError.Param`, `Value` and `Reason` name it,
and whose message ends with the API's `Fix`. `Value` and `Reason` are set only
when the body's `error` is `invalid_filter`. `Value` is usually the entry as
sent; a size cap reports the list's size (`"2500 entries"` or
`"more than 1000 distinct hosts"`) or an over-long entry's first 64 characters
and `"..."`.

`RunToolCall` sends an `exclude_domains` argument to the API as given: `[]` is
sent as `[]`, `null` and `""` are unset, a lone string is wrapped, and a
malformed value goes to the API, which returns the 400. A value in an
arguments map that cannot be encoded as JSON is an `InvalidRequestError`. No
migration.

The Python, TypeScript and Go SDKs now behave the same, and a shared suite of
cases (`scripts/conformance`, run by `conformance_test.go`) keeps them so.
Behaviour changes:

- **`Page.PublishedAt` is now set for fetched pages.** The API sends a fetch's
  publish date as Unix seconds, which the SDK dropped; it is now an ISO 8601
  UTC string to the second, such as `"2024-05-01T12:00:00Z"`, the form search
  results use. An ISO 8601 string is still kept as sent, so both forms work.
  The same applies to `SearchResult.PublishedAt` and `AcquiredAt`. A number
  below 1, past the year 9999 (a millisecond value too) or not finite is nil,
  as before.
- **New `Page.Truncated` (`*bool`) and `Page.TotalChars` (`*int`):** whether
  the API cut `Content` at `max_chars`, and the full content's length in code
  points. Nil when the API leaves them out or sends another type. `Content`
  and `ToContext` are unchanged.
- **New `FetchOptions.MaxChars`, `Live` and `Prompt`,** for
  `FetchWithOptions`: cap the content returned (the API default is 50000),
  fetch the page from its source instead of the indexed copy, and pass an
  extraction instruction of up to 2000 characters (`Content` is then only the
  model's output for it). The zero value of each means unset and is not sent.
- **`SearchOptions.Mode` documents `"realtime"`,** the fastest response, for
  latency-sensitive agent loops. `Mode` already took any string; `"pro"`
  stays the default.
- **New `SearchOptions.DisableCards`:** `true` returns ordinary web pages in
  place of Keenable's cards (results Keenable writes for prices, exchange
  rates or company facts, whose URLs expire after one day). It works in the
  `"pro"` and `"realtime"` modes. False, the API default, is not sent. The
  `keenable_search` tool offers `disable_cards` as a boolean; `RunToolCall`
  sends it only as `true`, treats `false`, `null` and `""` as unset, and
  returns an `InvalidRequestError` for any other value.

- **Redirects are never followed, the same host included.** Every 3xx is a
  `ConnectionError` that is not retried, with the owned client and with your
  `HTTPClient` alike; your `CheckRedirect` is no longer consulted. Before, a
  same-host redirect was followed with the API key.
- **`RequestOptions.Timeout` is now a `*time.Duration`.** Nil keeps the
  client's timeout; a pointer to zero or less is an `InvalidRequestError`
  (zero used to mean "the client's"). `Options.Timeout` is unchanged: zero
  still means `DefaultTimeout`. A timeout over about 24.8 days
  (2,147,483.647 s) is treated as that long, as in TypeScript.
- **`Fetch` refuses more targets:** 100.64.0.0/10 (carrier-grade NAT, where
  some clouds put their metadata service), 192.0.0.0/24, 192.0.2.0/24,
  198.18.0.0/15, 198.51.100.0/24 and 203.0.113.0/24; any IPv6 address outside
  2000::/3 (NAT64 `64:ff9b::/96`, `100::/64`, IPv4-compatible `::a.b.c.d`,
  `fec0::/10` and the like) and, inside it, 2001::/23, 2001:db8::/32,
  2002::/16 and 3fff::/20; names under `.localhost`; and URLs with a control
  character, a leading or trailing space, anything but `scheme://` after the
  scheme, or a backslash in the host part. A soft hyphen or zero-width
  character in the host is ignored, as a browser ignores it. The ranges are an
  explicit list, the same in every SDK.
- **`Retry-After` dates are read strictly:** only the three RFC 9110 forms
  (IMF-fixdate, RFC 850 and asctime) in GMT, with two-digit fields and a real
  calendar date. Any other zone, a one-digit hour and similar fall back to the
  next source of the delay, as in Python and TypeScript.
- **Error details:** a non-string `message`, `error` or `detail` is skipped,
  not formatted into the message. A body that is JSON but not an object
  (`"oops"`, `null`, `42`, `1e400`) gives no detail; it used to keep `1e400`
  as text. A leading byte order mark no longer makes a body unreadable, and a
  number too large for a float64 in a success body no longer fails the call.
- **Removed `APIError.DocsURL`, `BillingURL`, `AutoTopUpURL`,
  `PayPerRequest` and `Raw`**, all added since v0.1.1, and the "Docs: ..."
  sentence in messages. The SDK no longer exposes the API's docs link, a
  402's billing, checkout or top-up links, or a pay-per-request (x402) offer.
  `Body`, `Fix`, `Title`, `APICode`, `Type`, `Retryable`, `RetryAfter` and
  `RequestID` stay. A 402's message is now the SDK's own sentence: "Keenable:
  payment required (402)" for an x402 or `payment_*` response, which this SDK
  cannot pay, else "Keenable: insufficient credits (402)"; it no longer
  includes the API's text or "Add credits at https://keenable.ai/console".
- **Header validation:** a header name that is not an HTTP token, or a value
  with CR, LF or NUL, in `Options.Headers` or `RequestOptions.Headers` is an
  `InvalidRequestError` before anything is sent, instead of a connection
  error that was retried.
- `RateLimitInfo.Max` is set only for an integer from 0 to 2^53 - 1.
- A blank `url` in a fetch response falls back to the URL asked for, as an
  empty one did.

Fixes: `Fetch` refuses 240.0.0.0/4 (reserved) and a loopback or private host
spelled as a number (`2130706433`, `0x7f.0.0.1`, `127.1`) or in fullwidth
digits, as Python and TypeScript do. A 3xx the client does not follow (your
`CheckRedirect` returned `http.ErrUseLastResponse`, or a 300/304) is now a
`ConnectionError` and is not retried, instead of an `APIError` that said to
retry. A 4xx the API sent no fix for no longer ends "Retry the request", since
the SDK does not retry it.

Automatic retries. Connection errors, timeouts, 408, 429 and 5xx are retried
up to `Options.MaxRetries` times (nil means `DefaultMaxRetries`, 2), unless the
API marks the error `Retryable` false. The wait is the API's `Retry-After` when
sent, else exponential backoff (0.5s to 8s, jittered). A `Retry-After` over
60s, such as the keyless hourly cap, is returned at once instead of waited out.
Canceling ctx stops a pending wait. `Options.Timeout` now applies to each
attempt.

New `RequestOptions` (`Timeout`, `MaxRetries`, `Headers`) for one call,
embedded in `SearchOptions` and in the new `FetchOptions`, which the new
`FetchWithOptions` takes. `Fetch` keeps its signature, so interfaces that mock
it still compile. The `http.Client` this SDK creates no longer sets its own
`Timeout`: the per-attempt context deadline covers headers and body, so a
longer `RequestOptions.Timeout` is not cut short. `SearchOptions` gains the
embedded `RequestOptions` field, so an unkeyed (positional) `SearchOptions{...}`
literal no longer compiles; use field names, as `go vet` recommends. When the
caller's ctx deadline would end before a retry's wait, the error that caused
the retry is returned at once instead of `ctx.Err()`. `Options.Headers` adds headers to every request;
`X-API-Key` always comes from `APIKey`. `ConnectionError.Timeout()` reports a
deadline. `SearchResponse.RequestID` and `Page.RequestID` carry the request id
(body `request_id`, else `X-Request-Id`). A negative `MaxRetries` or `Timeout`
is an `InvalidRequestError`.

`APIError` carries the API's agent-ready fields: `APICode`, `Title`, `Fix`,
`DocsURL`, `Retryable`, `RetryAfter` (from the body's `retry_after_seconds`,
else the `Retry-After` header), `Param`, `RateLimit` (a new `RateLimitInfo`),
`BillingURL`, `AutoTopUpURL`, `PayPerRequest` and `Raw`. `RequestID` now
prefers the body's `request_id` over the header. Each is its zero value when
the API does not send it. New `InsufficientCreditsError` (alias `CreditsError`) for HTTP 402 unwraps
to `APIError` and keeps `Code()` `api_error` and the old message. When the API
sends `Fix`, the message ends with it instead of the SDK's generic advice, for
every status (as in the Python and TypeScript SDKs); a 429 for a limit that is
not the caller's (`search_rate_limited`, `fetch_rate_limited`,
`target_rate_limited`) never gets the API-key advice, and a 429 with `RetryAfter` but no
`X-RateLimit-Reset` says "Retry after <duration>". A 403 with code
`target_blocked` is a plain `APIError`, not an `AuthError`. Responses without
the new fields produce the same errors and messages as before. A digit-only
`Retry-After` too large for a uint64 is capped at a year like other large values, and so is a `Retry-After` date more than a year ahead (a date centuries ahead no longer gives a negative `RetryAfter`). An error body whose `retry_after_seconds` is too large for a float64 (such as `1e400`) keeps its code and type; that value is dropped and the next source of the delay is used, as in the other SDKs. No migration.

`APIError.Type` carries the API's error type (error format v1), with constants
`TypeInvalidRequestError`, `TypeAuthenticationError`, `TypePermissionError`,
`TypeBillingError`, `TypeRateLimitError`, `TypeTargetError` and `TypeAPIError`.
An API that does not send it gets one derived from the status and `APICode`, so
`Type` is set on every error response. A 401/403 whose type is `target_error`
is not an `AuthError` (as `target_blocked` already was). When the API sends
`DocsURL`, `Error()` adds "Docs: <DocsURL>" before the `(request_id: ...)` it
already printed, the way Stripe's SDKs print the doc link, and when it sends a
`code` it adds `(code: <APICode>)` just before the request id. The
`(request_id: ...)` text, `Code()` and the final parentheses are unchanged. A message that already ends in a period no
longer gets a second one before `Fix`. No migration.

`ToContext` (on `SearchResponse` and `Page`) drops markdown images and `<img>`
tags, and resolves relative links against the result's URL (or keeps just the
link text when it cannot). Absolute links are unchanged, and lines left holding
only pipes and dashes are dropped. Fenced code blocks, inline code and
`name[i](x)` calls are left alone. `MaxChars` counts the cleaned text.
`Snippet` and `Content` are untouched. No migration.

`ToContext` (on `SearchResponse` and `Page`) flattens markdown tables:
delimiter rows (`|---|:-:|`) are dropped, and each row becomes its non-empty
cells joined with " · " and ended with ";" (one is not added when the last cell
already ends in ";"), so rows stay apart once a search snippet's whitespace is
collapsed. A line is a row when it sits under another row or over a delimiter
row, or looks like one on its own (`| a | b |`), so prose such as `|x| is ...`
is left alone. A pipe after an odd run of backslashes (`\|`) is a literal pipe. A row left with no cells,
such as one that held only avatar images, is dropped. Tables inside fenced code
are left alone, and a pipe inside inline code does not split a cell. No
migration.

New `ContextOptions.MaxSnippetChars` for `SearchResponse.ToContext` and
`Cited` (zero means the new `DefaultContextMaxSnippetChars`, 2000): each
result's cleaned text is cut at the last space at or before that many
characters and ends in "…", so one whole-page snippet no longer takes the whole
`MaxChars` budget. The budget counts the capped text. Zero means the default and a negative
value disables the cap, for the old uncapped behaviour (in Python and
TypeScript, a value below 1 disables it). `Page.ToContext` is unchanged.

## 0.1.1

`SearchOptions` gains `MaxResults` and `QueryTime`. Both are client-only: the
`keenable_search` tool schema is unchanged. No migration.

## 0.1.0

Initial release.

Search, fetch, `ToContext`, and the `keenable_search` / `keenable_fetch` tools.
Keyless by default. No migration.
