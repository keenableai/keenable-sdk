# Changelog

All notable changes to the `keenable` Python package. Versions follow
[semver](https://semver.org); releases are tagged `python-v<version>`.

## Unreleased

- **Fixed:** a 402 for an API key that reached its own spend limit (code `api_key_spend_limit_reached`) no longer says the organization is out of credits. The message is now "Keenable: API key spend limit reached (402): " and the API's own message and fix, which say to wait for the reset, raise the limit or use another key, and `tool_error_result()` passes both on. It is still a `KeenableInsufficientCreditsError` and is still not retried. Other 402s are unchanged.
- **Added:** `spend_limit` on `KeenableAPIError` (new `SpendLimitInfo`: `amount_usd`, `period`, `resets_at`): the limit set on that key and when it starts again. The reset time is `None` for a limit on the key's total spend. `tool_error_result()` adds it as `spend_limit`. A failed page of a fetch has it too, as `spend_limit` on `FetchError`.
- **Changed:** `fetch()` raises `KeenableInvalidRequestError` (`param` `"urls"`) without sending anything when a call has more URLs than the API takes (20, 10 without a key). Before, the SDK checked this only when it also held a URL the SDK refuses; other long batches went to the API and came back as a 400 `invalid_parameter` API error, so code that catches that error for a long batch should catch this one.
- **Added:** `renews_at` on `KeenableAPIError`: on an insufficient-credits 402, the ISO 8601 time when the organization's free allowance renews, as the API's `renews_at` (such as `2027-01-15T00:00:00.000Z`), so an agent can wait instead of giving up. The error's message then says "until the free allowance renews at <time> or a human with console access adds more", and `tool_error_result()` adds `renews_at`. It is `None` on any other status, when the API sends none (no free allowance) and when the value is not a valid time with a zone. It does not change when a request is retried.
- **Fixed:** `TOOLS`, `ANTHROPIC_TOOLS`, `GEMINI_TOOLS`, `SEARCH_TOOL` and `FETCH_TOOL` pass into the provider SDKs' `tools=` under `mypy --strict` and pyright without a `cast`. The lists are now typed `list[Any]` and the two single tools `Any`, because a provider's tool type has extra optional keys that no TypedDict of ours can match. Existing casts and `list[ToolDefinition]` annotations still type-check. A type checker no longer catches passing one provider's list to another; to have an entry's keys checked, annotate it with `ToolDefinition`, `AnthropicToolDefinition` or `GeminiToolDefinition`. A value read from these exports is now `Any` too, so under `mypy --strict` a function that returns one as `str` fails with `no-any-return`: replace `return SEARCH_TOOL["function"]["name"]` with `tool: ToolDefinition = SEARCH_TOOL`, then `return tool["function"]["name"]`. Nothing changes at runtime.
- **Docs:** the README's OpenAI tool loop skips custom tool calls, and its monitor and webhook examples check the optional fields they read, so they pass `mypy --strict`.
- **Fixed:** `fetch()` with an API key is no longer sent again after a timeout, a lost connection, a 408 or a 5xx, including `target_timeout`; only a 429 is retried. The API finishes and bills a fetch whose caller has gone, and bills each page again when the call is repeated, so one `fetch()` could be billed up to three times with the default two retries. These errors are now raised after the first attempt; call `fetch()` again yourself if a second charge is acceptable. Search, and `fetch()` without a key, are retried as before.
- **Docs:** the README and package docstring say what an API key does: it gives your organization its own rate limit with no hourly cap, lets one fetch read 20 URLs instead of 10, and is required for Monitors. They said it only lifts the hourly rate limit. The README also starts with a block for AI agents to copy into `AGENTS.md` or `CLAUDE.md`.

## 0.8.0

- **Removed (breaking):** `description` on `SearchResult`. It was deprecated and always `None`; read `snippet`. Reading it now raises `AttributeError`. If you build `SearchResult` with positional arguments, pass `published_at` and the fields after it by name: each moved up one place, so an old positional call can raise no error and put the date in `acquired_at`. `Page.description` stays.
- **Fixed:** `to_context()` (search results and fetched pages) also drops reference-style images (`![alt][ref]`, `![alt][]`), `<source srcset>` tags (as in `<picture>`) and `<image>` tags with a URL (as in SVG). Before, only inline images and `<img>` tags were dropped; a `<source src>` in `<audio>` or `<video>` still stays. Any `![` left outside code loses its `!`, so a shortcut image (`![alt]`) becomes `[alt]`; reference definitions (`[ref]: url`) stay, since reference links use them. Fenced code blocks and inline code are unchanged.
- **Fixed:** `KeenableAPIError.value` and `.reason` are set again for a rejected filter entry (such as `exclude_domains=["example.com/blog"]`). The API now sends that 400 with `code: "invalid_parameter"` instead of `error: "invalid_filter"`, so both were always `None`; they are now read from any 400 that sends them. Code that checked `err.error == "invalid_filter"`: recognise the rejected parameter by `err.code == "invalid_parameter"` (and `err.param`), and check `err.value` and `err.reason` each for `None` before showing them, since either can be missing.
- **Fixed:** the README's API reference links and the package's `Documentation` URL pointed at a GitHub Pages site that was never published (404). They now point at the [Python SDK guide](https://docs.keenable.ai/sdks/python); the README says how to build the pdoc reference locally.
- **Added:** `order` and `before`, keyword-only arguments of `monitors.deliveries()` (sync and async). `order="desc"` lists a monitor's deliveries newest first; page on with `before`, the id of the last delivery you got. `order="asc"` (the default) is oldest first, paged with `after` as before. The API refuses `after` with `"desc"` and `before` without it (400 `invalid_request`).
- **Added:** `timeout`, `max_retries` and `extra_headers`, keyword-only arguments of `run_tool_call` and `arun_tool_call`: your transport settings for that one tool call, passed to the `search()` or `fetch()` it runs, as those methods take them. The model's arguments never set them.
- **Fixed:** tool calls (`run_tool_call`, `arun_tool_call`) with `allow_url`: the `urls` list is checked as `fetch()` checks a batch before the policy is asked, so a malformed URL or more URLs than the API takes (20, 10 without a key) raises `KeenableInvalidRequestError` with nothing sent, even when the policy would refuse it. The runner reads its own copy of the model's `urls`, so changing that list while the call is out changes nothing. A `null` entry in the API's `results` no longer moves a later page into its URL's slot. When every page failed, the raised error carries the fetch response's `request_id`, and `tool_error_result` leaves out `status` for a page error that had none (it was `0`).
- **Added:** `allow_url`, a keyword-only argument of `run_tool_call` and `arun_tool_call`: the host's URL policy, asked about each URL of a `keenable_fetch` call before anything is sent. Only a return value of `True` allows a URL. A refused URL is not sent, keeps its number and comes back as `[n] <url> - failed: the host's URL policy does not allow this URL (code: url_not_allowed, retryable: false)`; when every URL is refused, nothing is sent and `KeenableInvalidRequestError` is raised. It also covers `keenable_search`: a query that is a single URL (with `exclude_domains` unset or empty) makes the API fetch that page, so the policy is asked about it first, and a refused one raises `KeenableInvalidRequestError` ("keenable_search: the host's URL policy does not allow this URL; search with words instead") with nothing sent. A URL query that `fetch()` would refuse (a backslash in the host, a private address) raises `KeenableInvalidRequestError` ("keenable_search: this URL query is not one the SDK would fetch; search with words instead") before the policy is asked. Use it to keep a model with private data in context from sending that data out in a URL.
- **Added:** `tool_error_result(error)` renders an error raised by a tool call as the tool result for the model: compact JSON with `error` (the API's `code`, else its `type`; `invalid_request`, `timeout`, `connection` or `tool_error` otherwise), `message`, and when set `status`, `retryable`, `retry_after_seconds`, `fix` and `request_id`. An API error without `retryable` counts 408, 429 and 5xx as retryable; a `payment_*` code or a target error other than `target_timeout` is never retryable, as the client never retries it. A 402 gets the SDK's own message and no `fix`, so the API's billing and checkout links are not passed to the model.
- **Changed:** a failed page in a `keenable_fetch` tool result now carries what the API said about it: `[n] <url> - failed: <message> (status: S, code: C, retryable: true|false) Fix: F`, with only the parts that are set. When every page failed, the raised `KeenableAPIError` has the page's `message` as its `body`. The context budget without `max_chars` is split across every URL of the call, refused ones included.
- **Added:** `warnings` on `Page` (a list of `SearchWarning`, empty when the API sends none): why `prompt` did not run in full, such as `prompt_input_truncated` or `prompt_answer_truncated`.
- **Added:** `variants` on `BillingPrice` (a list of the new `BillingPriceVariant`: `snippets`, `data_policy`, `unit_price`, `source`), the price of a search SKU for each combination of snippets and zero data retention. Empty when absent; malformed entries are skipped.
- **Added:** an `activity` option on `monitors.list()` and `get()` (Live Monitors v2; `list_all()` has none, since it yields monitors only and cannot return the counts), sent as `activity=true`. `list()` returns a `LiveMonitorList` (a `ListPage`) with `activity` and `page_activity`, and `LiveMonitor.activity` is set by `get()`. New models: `LiveActivity` (with `days`), `LivePageActivity` and `LiveDay` (`date`, `deliveries`, `results`, `spend` as `Money`). `days` is empty when a server predates it.
- **Added:** `acquired_at` on `Page` (ISO 8601 string): when Keenable captured the copy the content comes from.
- **Added:** `status` on `Page` (`ok`, `invalid_url`, `no_content` or `failed`) and on `FetchResponse` (`ok`, `partial` or `failed`), as sent; `None` on servers that predate them.
- **Changed:** in a fetch batch, a URL the SDK refuses (a private address, no `http(s)://` scheme, `ftp://`) is no longer sent. It comes back in its position as an entry with `status` `"invalid_url"`, no `id`, and `error` set as the API would set it: code `private_url_not_allowed` (403, `permission_error`) for a private address or internal host, else `invalid_parameter` (400, `invalid_request_error`). The rest are sent in order and the server's entries keep their ids, whose suffix counts the URLs sent. `FetchResponse.status` is recomputed over all entries (`ok`, `partial` or `failed`; a page fails when its `error` is an object or its `status` is not `ok`). When every sent page fails the same way and the API answers the whole call with that `target_error` (such as a 403 `target_blocked`), each sent URL gets that error as its entry instead of the call raising. An answer that does not hold one object per URL sent raises `KeenableAPIError`. `fetch()` still raises `KeenableInvalidRequestError` and sends nothing when every URL is refused (which includes a single URL), when any string is empty, has a control character or surrounding space, or is not a string, and, when a URL was held back, when the batch is longer than the API allows (20 URLs, 10 without a key).
- **Changed:** `SearchResult.images` is `None` when no usable image remains, not `[]`.
- **Removed:** `activity` on `monitors.list_all()` (sync and async): the iterator yields monitors only, so it cannot return the counts, and `list_all(activity=...)` raises `TypeError` before any request. Use it on `list()` and `get()`.
- **Added:** `max_images` (0 to 25) on `search()`, and `image`, `favicon` and `images` (`{"url", "alt"}` entries) on `SearchResult`; blank values are `None`.
- **Changed:** a test pins that a `keyless_monthly_budget_exhausted` 429, with a `Retry-After` far above the 60-second cap and no `limit` object, raises at once without sleeping.
- **Changed:** the error contract follows the backend catalog's new `endpoint_moved` summary and fix: the message says what replaces a removed endpoint, or that nothing does, and a `Link` header with `rel="help"` links the docs. The SDK passes both through as sent, so nothing else changes.
- **Changed (behaviour):** `search()`, `fetch()` and the other calls (sync and async) no longer retry a target error other than `target_timeout` (such as the site's own `target_rate_limited`, or a `target_error` with no code), or a `payment_*` error (such as `payment_verification_unavailable`), even when the API marks it `retryable`. The API has already tried the site before answering, so each SDK retry read the site again, and a site that had just answered 429 was read once more; and this SDK can't pay, while an x402 payment may already have settled. `KeenableAPIError.retryable` still carries the API's value, so you can try again later yourself. Other errors are retried as before.
- **Changed:** the API now sends `retryable: false` for `target_unreachable` (502: none of Keenable's fetchers could get the page) and `payment_facilitator_error` (502: the x402 payment may have settled, so a retry can pay twice). The SDK honors that flag, so it doesn't retry those responses; with the change above, it doesn't retry them from a server that still sends `retryable: true` either. After `payment_facilitator_error`, sign a new payment only once you have checked on the network named in the offer that the original payment did not settle and can no longer settle. The error contract follows the backend catalog.
- **Added:** `id` on `SearchResponse`, `SearchResult`, `FetchResponse` and `Page`, as plain strings (`str | None`). A response id is `srh_` (search) or `fch_` (fetch) and eight lowercase words joined by hyphens, such as `srh_pawn-sip-vector-sad-agua-bower-low-kou`; a result's or page's id is the response id, a dot and its position from 1 (`srh_pawn-sip-vector-sad-agua-bower-low-kou.1`), and a failed page has one too. They are read from the body only: a different value from `request_id` and the `X-Request-Id` header, which are unchanged. None on servers that predate them.
- **Added:** `feedback(target, rating, results=None, comment=None)` on `Keenable` and `AsyncKeenable`: tells Keenable whether a search, fetch, session, monitor or delivery helped, with `POST /v1/feedback` (keyed or keyless), and returns the `fbk_` id (`fbk_` and eight lowercase words). `target` is `{"type", "id"}` (`FeedbackTarget`; a search is rated by its `srh_` id and a fetch by its `fch_` id, either by a Time Machine `tmc_` id, and results by `<target id>.<n>`), `rating` is `"positive"` or `"negative"` (`FeedbackRating`), and `results` labels single results by their `id` (`FeedbackResultLabel`, `{"id", "rating"}`). The enums are typed as `Literal`s but any string is sent, so values the API adds later work. Values are sent as given for the API to check; `None`, an empty `results` and `""` are left out. A target that is not a mapping, `results` that is not a list, a result that is not a mapping, or a value JSON cannot encode raises `KeenableInvalidRequestError` and sends nothing. Retries are safe: the API returns the first id for the same body within 24 hours.
- **Added:** `client_model` on `search()` and `fetch()` (`Keenable` and `AsyncKeenable`): the exact, versioned ID of the model making the call, such as `claude-opus-5-5`, `gpt-5.5`, `gemini-2.5-pro` or `anthropic/claude-sonnet-4.5`. It is sent as the `X-Keenable-Client-Model` header, keyed or keyless, never in the body, and replaces a header of that name from `default_headers` or `extra_headers`. Analytics only: it does not change the results or the price. Leave it out if you don't know the exact ID. It is checked like `session_id`: printable ASCII only (U+0020 to U+007E), anything else raises `KeenableInvalidRequestError` and sends nothing, surrounding spaces are dropped and an empty value is unset. The SDK checks nothing more: the API ignores placeholders and bare family names such as `unknown` or `claude` (and values over 100 characters or with other characters) and still answers the request. Servers that predate it ignore the header.
- **Added:** `KeenableAPIError.docs_url`: the error's entry in the error reference, `https://docs.keenable.ai/errors#<code>` with `_` written as `-` (e.g. `#rate-limit-per-second`). It is the body's `docs_url` when that is such a link, else built from `code`; `None` when there is no code. Any other URL in the body's `docs_url` is not passed on. It is not added to the message.
- **Added:** `KeenableInvalidRequestError.code` is `"invalid_request"`, as in the Go and Rust SDKs, and `KeenableInvalidRequestError.param` names the argument at fault as the API spells it (`"query"`, `"url"`, `"base_url"`, `"max_retries"`, `"timeout"`, `"headers"`, a filter's name, `"monitor_id"`, `"session_id"`, `"client_model"`, `"target"` and `"results"` for `feedback()`, ...), or is `None` when no single argument is. The constructor takes `param` as a keyword argument.
- **Changed:** the missing-API-key messages and the key links now point to https://app.keenable.ai/console/api-keys, the page the API's own messages name, in place of https://keenable.ai/console. The missing-API-key message, raised before anything is sent, starts with "Keenable: " in place of "Keenable authentication failed (401): ", since no request got a 401.

## 0.7.0

- **Added:** `ANTHROPIC_TOOLS` and `GEMINI_TOOLS`: `keenable_search` and `keenable_fetch` in the Anthropic Messages shape (`name`, `description`, `input_schema`) and the Gemini Interactions API shape (`type: "function"`, `name`, `description`, `parameters`), built from `TOOLS` so the definitions are the same. `run_tool_call` and `arun_tool_call` already take an Anthropic `tool_use` block's `input` and a Gemini `function_call`'s `arguments` as they come; their docstrings now say so.
- **Changed:** The tool exports are typed with TypedDicts instead of `dict[str, Any]`: `TOOLS`, `SEARCH_TOOL` and `FETCH_TOOL` are `ToolDefinition`, `ANTHROPIC_TOOLS` is `list[AnthropicToolDefinition]`, `GEMINI_TOOLS` is `list[GeminiToolDefinition]`, all with a `ToolInputSchema`. `JSONValue` is exported for the schema values. At runtime they are the same dicts. A type checker now catches passing one provider's format to another, but the provider SDKs' own tool param types have extra optional keys, so mypy and pyright need a `cast` to pass these to them.
- **Added:** a generated API reference at https://keenableai.github.io/keenable-sdk/python/ (pdoc, rebuilt and published on pushes to `main` only, not on release tags), linked from the README and as the package's `Documentation` URL. `SearchResponse.query`, `results`, `mode` and `raw` now have docstrings.
- **Deprecated:** `monitors_v1` emits a `DeprecationWarning` on its first use on each client. The v1 Monitors API is removed on 9 March 2027; use `monitors`. The docstrings of the v1 `Monitor`, `Monitors`, `AsyncMonitors`, `MonitorResult` and `MonitorDelivery` say so and name the v2 type to use (`LiveMonitor`, `LiveMonitors`, `AsyncLiveMonitors`, `LiveResult`, `LiveDelivery`).
- **Changed:** the README names the v2 types as `keenable` exports them: `LiveMonitor`, `LiveDelivery`, `LiveResult` (it said `Delivery` and `Result`, which do not import from `keenable`; `from keenable import Monitor` is the v1 monitor).
- **Changed:** public types are now precise instead of `Any`. JSON from the API (`raw`, `usage`, `Page.structured`, `MonitorRunOutput.structured` and `grounding`, ...) is typed as the new `keenable.JSONValue` and `keenable.JSONObject`, mappings you pass in (`schema`, `output_schema`, Live Monitors `search`, `webhook` and selectors) as `Mapping[str, object]`, and `create_many()` takes any sequence of them. Nothing changes at runtime; type checkers now ask you to narrow a `raw` value (`isinstance(...)`) before you use it.
- **Changed:** the README links the Keenable Discord community and X account.

## 0.6.0

- **Changed (breaking):** The primary monitors client now uses Live Monitors v2. Use `monitors_v1` for v1 topic and page monitors. V2 supports bulk operations, delivery usage and result pagination.
- **Changed (breaking):** Live Monitors v2 `schedule` is `"live"` or a `LiveSchedule` (`interval`, or `cron` with `timezone`), never `None`. `create()` and `update()` send `schedule="live"` for live delivery; a `create()` without a schedule delivers every 10 minutes. `LiveMonitor.schedule` reads `"live"` back as the string `"live"` (it was an empty `LiveSchedule`). `LiveScheduleValue` is the union.
- **Added:** `snippet_max_length` on `LiveMonitor`, and typed on `create()`, `update()` and `update_many()` (`LiveMonitorFields`, `LiveMonitorChanges`): 180 to 10,000 characters, `None` for the snippet's own length. Also typed: `min_importance` (`regular`, `notable`, `major`) and `status` (`active`, `paused`).
- **Added:** `LiveMonitor.deleted_at`; `status` can be `deleted`. `delete()` returns the deleted monitor with `deleted_at` and `restorable_until`; `restore()` brings it back until then.
- **Changed (breaking):** `delete_many()` returns a `LiveBulkDeleteResult` (`affected`, `not_found`, `data`: the deleted monitors), `update_many()` a `LiveBulkUpdateResult` (`affected`, `not_found`, `secrets`) and `delivery_page()` a `LiveResultPage` (`results`, `next_cursor`, `next_url`), in place of dicts.
- **Changed:** `LiveDelivery.usage` is a `LiveUsage` (`items` of `sku`, `quantity`, `price`, and `total`, as `Money`). Delivery ids are strings such as `dlv_123`, and so are the `after` cursor and a delivery's result cursor (`dlv_123.50`, with its `next_url`).
- **Changed:** a v2 webhook event's `data.monitor` is the whole `LiveMonitor` (`monitor.created`, `updated`, `deleted`, `restored`, `paused`, `resumed`), with `schedule`, `snippet_max_length` and `deleted_at`.
- **Changed:** on Python 3.9 and 3.10 the package depends on `typing_extensions` (4.7 or later) for the `Unpack[...]` keyword annotations of `create()` and `update()`. On Python 3.10 and later those annotations resolve at runtime, for example with `typing.get_type_hints()`; on 3.9 they don't, because the signatures use `X | None`.
- **Fixed:** `repr()` of a v1 `MonitorWebhook` no longer shows `secret`, so printing the `Monitor` that `create()` returns no longer shows the signing secret. The v2 `LiveWebhook` leaves `secret` and `headers` out of `repr()` too.

## 0.5.0

- **Added:** `session_id` on `search()` and `fetch()` (`Keenable` and `AsyncKeenable`): your own ID for grouping related requests, such as one agent run's searches and fetches. It is sent as the `X-Keenable-Session-Id` header, keyed or keyless, never in the body, and replaces a header of that name from `default_headers` or `extra_headers`. Printable ASCII only (U+0020 to U+007E): anything else raises `KeenableInvalidRequestError` and sends nothing. Surrounding spaces are dropped and an empty value is unset. The API keeps the first 128 characters. Put the header in `default_headers` to send it on every call.
- **Changed (behaviour):** `search()` (sync and async) and the `keenable_search` tool no longer send `mode: "pro"` when `mode` is `None` or `""`; they leave `mode` out, so the API applies your organization's default search mode. `search()` calls that set `mode` are unchanged. The `keenable_search` tool takes no mode, so its searches now always use the organization default; to pin a mode, call `search()` with `mode` set. `search()` calls that did not now follow the organization default, which is `"pro"` unless Keenable set another for your organization, so most results stay the same. `disable_cards` and `moderation` work only in `"pro"` and `"realtime"`; with an unset mode the API checks them against the organization default and answers 400 if it is neither.
- **Added:** `identity()` on `Keenable` and `AsyncKeenable` reads `GET /v1/auth/user` (read-only, free) as an `Identity`: who the API key belongs to, with `user_id` and `org_id` (the organization whose balance and rate limit the key uses), and `email`, `display_name` and `org_name`, each None when the API doesn't have it. It needs an API key: without one it raises `KeenableAuthError` (code `missing_api_key`) and sends nothing, as Monitors calls do. Takes `timeout`, `max_retries` and `extra_headers` like the other calls.
- **Added:** `SearchResponse.usage`, the dict the API sent: what the search cost and, with a key, `cost` and `balance` in US dollars (read as below). None on keyless calls.
- **Changed:** the `keenable_search` tool's `moderation` description: supported for a URL query when `exclude_domains` is set.
- **Added:** `Page.usage` documents `cost` and `balance` (`{"amount": <US dollars>, "amount_decimal": "<the same amount, exact>", "currency": "usd"}`): what the page cost and the organization's balance after it. `usage` stays the dict the API sent, except that `cost` and `balance` are read like `Money` and given as its dict, so `amount_decimal` is filled in from `amount` for an older server, and a `cost` or `balance` that is not an object is left out. Add costs with `Decimal(usage["cost"]["amount_decimal"])` rather than with the float `amount`.
- **Added:** `billing()` on `Keenable` and `AsyncKeenable` reads `GET /v1/billing` (read-only, free) as a `Billing`: `prices` (`BillingPrice` with `sku`, `unit`, `unit_price`, and with a key `list_unit_price` and `source`) and `account` (`BillingAccount`, None without a key: `balance.available`, `billing_url`, `as_of`). Amounts are `Money(amount, amount_decimal, currency)` with `amount` a `float` in US dollars (up to nine decimal places, negative for an account in debt; 0 when the API sends no finite number, such as an older server's string) and `amount_decimal` the same amount as an exact decimal string (`"0.004"`: up to nine decimal places, no trailing zeros, no exponent, `"0"` for zero) to add amounts with `decimal.Decimal` without float error; `amount` is for display. From an older server that sends no `amount_decimal`, `amount_decimal` is `amount` written that way.. The key is optional and the path is `/v1/billing` either way (no `/public` variant). Takes `timeout`, `max_retries` and `extra_headers` like the other calls.
- **Changed:** the `keenable_search` tool's `objective` description is shorter (about 330 characters): use it for multi-step or ambiguous searches, say what the query leaves out and what earlier searches found, and stay within 1,000 characters.
- **Added:** `moderation` on `search()` (sync and async): `"moderate"` or `"strict"` filters unsafe results; `None`, the default, is no moderation and is not sent. The `keenable_search` tool offers it as an enum. The API supports it in `"pro"` and `"realtime"` modes and answers 400 when the query is a URL.
- **Added:** `SearchResponse.warnings`, a list of `SearchWarning` (`code`, `path`, `message`) naming what a request should change, such as a deprecated parameter. Empty when the API sends none.
- **Changed:** `max_age_hours` on `fetch()` (sync and async) documents `-1`: read only Keenable's stored copy, of any age, never the live page; a page with no stored copy comes back with `error` set (404). It works with `prompt`, `schema`, `links` and `images`. The API accepts `-1` or `0` to `720` and answers any other negative value with a 400. The `keenable_fetch` tool's `max_age_hours` now allows `-1` (`minimum: -1`) and its description says so. The SDK sends the value as given, as before.

## 0.3.0

- **Changed (breaking):** `fetch()` takes a list of URLs (a lone string is one URL) and sends one `POST /v1/fetch`. It returns a `FetchResponse` whose `results[i]` is the `Page` for `urls[i]`, with `error` (a `FetchError`) set when that URL failed. Options: `max_chars`, `prompt`, `schema`, `links`, `images`, `max_age_hours`, sent only when set; the API checks their values. The `live` option and `Page.request_id` are gone (`FetchResponse.request_id` replaces it), and there is no separate `fetch_many`.
- **Changed (breaks code):** the `keenable_fetch` tool matches `fetch()` and the hosted MCP tool: it takes `urls` (1 to 20), `max_chars` (per page), `prompt` and `max_age_hours` (0 reads live). `urls` is required and the old `url` argument is gone: a call that sends only `url` is an invalid request. The context budget without `max_chars` is split across the pages, so a call stays about the size one page was. `run_tool_call` returns each page as its own numbered block and a URL that failed as a `[n] <url> - failed: <reason>` block; it fails only when no URL could be read.
- **Changed (breaks code):** what a search monitor finds is now called a result. `monitors.pages()` is `monitors.results()` and calls `GET /v1/monitors/{id}/results`; `PageList` is `ResultList`. Both `Monitors` and `AsyncMonitors`. The old names are gone, with no aliases.
- **Changed (breaks code):** webhook event names. `monitor.hit` is `monitor.result.found`, `monitor.update` is `monitor.result.changed` and `monitor.change` is `monitor.page.changed`. `event.data.result` is unchanged. A check against an old name still compiles but never matches, so search your webhook handlers for them.
- **Removed:** fields the API no longer sends: `MonitorResult.score`, `favicon` and `highlights`; `Monitor.agent_run_id`, `backfill`, `memory_scope`, `estimated_cost_usd` and `cost_this_month_usd`; `MonitorRun.usage`.
- **Added:** page monitors. `monitors.create(type="page", page={"url": ..., "watch_for": ..., "sensitivity": "meaningful" | "any"}, schedule=...)` watches one page and reports the changes worth telling; `update(..., page={...})` merges into the stored page (a new `url` starts a new baseline, `watch_for=None` clears it). `create()` refuses before sending a `type` other than `"search"` or `"page"`, a page monitor without `page["url"]` or with `search`, and a search monitor with `page`. `search` is no longer a required argument of `create()`: it is required unless `type="page"`. Both `Monitors` and `AsyncMonitors`.
- **Added:** `monitors.versions(monitor_id, limit=..., cursor=...)` reads a page monitor's history (`GET /v1/monitors/{id}/versions`) as a `VersionList` of `MonitorVersion` (`version`, `fetched_at`, `title`, `source`, `notified`, `summary`, `items`, `diff`).
- **Added:** `Monitor.type` (`"search"` or `"page"`), `Monitor.page` (`MonitorPageTarget`: `url`, `watch_for`, `sensitivity`) and `Monitor.disabled_reason` (`MonitorDisabledReason`: `code` `runs_failed`, `webhook_unreachable` or `data_policy` (a page monitor whose organization turned on zero data retention), and `message`).
- **Added:** typed run fields: `MonitorRun.changes` is a `MonitorRunChanges` (`changed`, `notified`, `baseline`, `version`, `source`, `summary`, `items`, `diff` as a `MonitorDiff`), and `MonitorRunOutput` gains `fresh` and `error` (`MonitorRunOutputError`: `code` `output_failed` or `output_invalid`, and `message`).
- **Added:** the `monitor.page.changed` webhook event (a page monitor's run, in `event.data.run`, with its `changes`) is documented on `verify_webhook` and `WebhookEventData.run`.
- **Changed (may break code):** `Monitor.search` is now `MonitorSearch | None`: it is None for a page monitor. Code that reads `monitor.search.query` unchecked fails on a page monitor; check `monitor.type` or `monitor.search is not None` first.
- **Changed:** the schedule docstrings give the API's limits: interval `10m` to `90d`, cron runs at least 10 minutes apart. The SDK does not check schedules itself.
- **Changed:** the error contract fixtures follow the backend's current catalog, which adds `run_in_progress` (409: the monitor is already running).
- **Changed:** the `objective` docs say what the API now does: the ranker scores results for it together with the query (retrieval reads only the query), at the same price. The parameter and its behaviour in the SDK are unchanged.

## 0.2.0

- **Added:** Keenable Monitors. `Keenable().monitors` (and `AsyncKeenable().monitors`, awaitable) calls `https://api.keenable.ai/v1/monitors` (or `KEENABLE_API_URL`): `create`, `list`, `list_all`, `get`, `update`, `delete`, `pause`, `resume`, `trigger`, `runs`, `run`, `pages`, `deliveries`, `stats` and `bulk`, with typed results (`Monitor`, `MonitorRun`, `MonitorResult`, `MonitorDelivery`, `MonitorStats`, `BulkResult`, and `MonitorList` / `RunList` / `PageList` / `DeliveryList` pages). Monitors need an API key: without one a call raises `KeenableAuthError` (`code="missing_api_key"`) and sends nothing. `create()` sends an `Idempotency-Key` (`idempotency_key=`, or a new UUID per call), so it is retried safely; `update()`, `trigger()` and `bulk()` are retried only on a 429. `bulk()` needs ids or a filter with a status, a name or non-empty metadata. Monitor ids `.` and `..` are refused before sending, since they would change the request's path.
- **Added:** `verify_webhook(payload, headers, secret, *, tolerance=300, now=None)` checks a Monitors webhook (Standard Webhooks: HMAC-SHA256, `whsec_` secret, several signatures, 5-minute tolerance) and returns a `WebhookEvent`; a failure raises the new `WebhookVerificationError`, also for a timestamp of more than 12 digits, a secret with no key after `whsec_` and a `tolerance` that is not a positive, finite number.
- **Changed:** the error contract fixtures follow the backend's current catalog, including the Monitors codes `monitors_not_enabled`, `monitor_limit_reached` (403, `KeenableAuthError`), `monitor_option_not_supported`, `idempotency_conflict` (`KeenableAPIError`) and `monitors_unavailable` (503, retryable).

- **Added:** `objective` on `search()` (sync and async): what the search is for, in two or three natural sentences, up to 1,000 characters. Left out of the request when unset or empty. The API validates and logs it; it does not change results or price. The search tool offers it to a model.

- **Changed:** a numeric `timeout` is now the deadline for the whole attempt,
  as in the TypeScript and Go SDKs, not only for each httpx phase. Before, a
  server that kept sending a few bytes inside every read timeout could hold a
  request open indefinitely. The deadline covers connecting, the response
  headers, the body and its end, and ends the attempt on time in both
  `Keenable` and `AsyncKeenable`; a timed-out attempt's connection is closed,
  so repeated timeouts do not tie up the connection pool. In `Keenable` the
  deadline applies to the HTTP client the SDK creates: with a passed
  `httpx.Client` a numeric timeout keeps httpx's per-phase meaning, since the
  SDK cannot reach into it. The request still goes through the client's own
  `request()`, so a passed client that overrides it is still used. An
  `httpx.Timeout`, `timeout=None` and a passed client's own timeout keep
  httpx's per-phase meaning.
- **Changed:** `base_url` and `KEENABLE_API_URL` are refused when the part
  before the path has a backslash or a user name or password (`@`). The API key
  goes to this host, and URL parsers disagree on the host of a URL such as
  `http://evil.example\@localhost`. Plain `http` is accepted only for
  `localhost`, `127.0.0.1` and `::1` spelled exactly so (one trailing dot is
  ignored); fullwidth letters and `localhost..` no longer count.
- **Changed:** `fetch()` refuses a host with an empty label before sending: two
  dots in a row (`a..b`, `127.0.0..1`, `example.com..`) or a leading dot
  (`.example.com`). One trailing dot is still fine.

## 0.1.5

## 0.1.4

- `search()` (sync and async) accepts `exclude_domains`: a list of hosts to
  keep out of the results. A host also excludes its subdomains; up to 1,000
  distinct hosts. Any iterable of strings is sent as a list of its entries as
  given, including `[]`; a lone string is one host, and `""` is sent as `[""]`
  so the API rejects it rather than searching unfiltered. The API cleans up
  unambiguous entries (scheme, `www.`, case, port, trailing `/` or dot, query,
  `#fragment`, whitespace; international names become punycode) and rejects
  anything else (paths, suffixes such as `.com`, wildcards, IP addresses,
  `user@host`, invalid hosts) with HTTP 400. If every result is excluded, the
  response can be empty. `site` is unchanged.
- The `keenable_search` tool offers `exclude_domains` alongside `site`.
  `run_tool_call` sends the argument as given: only an absent or `null` value
  (or `""`) is unset, a lone string is wrapped, and any other value goes to the
  API, which rejects a malformed one with a 400.
- A rejected entry is a 400 whose `param`, `value` and `reason` name it, and
  whose message ends with the API's `fix`. `value` and `reason` are set only
  when the body's `error` is `invalid_filter`, `None` otherwise. `value` is
  usually the entry as sent; a size cap reports the list's size
  (`"2500 entries"` or `"more than 1000 distinct hosts"`) or an over-long
  entry's first 64 characters and `"..."`.
- A search argument JSON cannot encode (`NaN`, bytes, an arbitrary object)
  raises `KeenableInvalidRequestError` and sends nothing, in `search()` and
  `run_tool_call` alike.

The Python, TypeScript and Go SDKs now run one shared set of conformance cases
(`scripts/conformance/`), and these changes make them behave the same.
Behaviour changes are marked **Changed**.

- **Fixed:** `Page.published_at` is now set for fetched pages. The API sends a
  fetch's publish date as Unix seconds, which the SDK dropped; it is now an
  ISO 8601 UTC string to the second, such as `"2024-05-01T12:00:00Z"`, the
  form search results use. An ISO 8601 string is still kept as sent, so both
  forms work. The same applies to `SearchResult.published_at` and
  `acquired_at`. A number below 1, past the year 9999 (a millisecond value
  too), not finite, or a boolean is `None`, as before.
- **Added:** `Page.truncated` (`bool | None`) and `Page.total_chars`
  (`int | None`): whether the API cut `content` at `max_chars`, and the full
  content's length in code points. `None` when the API leaves them out or
  sends another type. `content` and `to_context()` are unchanged.
- **Added:** `search()` accepts `mode="realtime"`, the fastest response, for
  latency-sensitive agent loops. `"pro"`, deeper retrieval, stays the default.
  The API already took it; the type was `Literal["pro"]`.
- **Added:** `fetch()` takes `max_chars` (cap the content returned; the API
  default is 50000), `live` (`True` fetches the page from its source instead
  of the indexed copy) and `prompt` (an extraction instruction of up to 2000
  characters; `content` is then only the model's output for it), on `Keenable`
  and `AsyncKeenable`. An option left unset is not sent, `live=False` is not
  sent, and an empty `prompt` is unset.
- **Added:** `search()` (sync and async) takes `disable_cards`: `True` returns
  ordinary web pages in place of Keenable's cards (results Keenable writes for
  prices, exchange rates or company facts, whose URLs expire after one day).
  It works in the `"pro"` and `"realtime"` modes. Only `True` is sent:
  `False`, the API default, is left out. Any value that is not a `bool` raises
  `KeenableInvalidRequestError` and sends nothing. The `keenable_search` tool
  offers `disable_cards` as a boolean; `run_tool_call` sends it only as
  `true`, treats `false`, `null` and `""` as unset, and rejects any other value.

- **Changed:** errors no longer have `docs_url`, `billing_url`,
  `auto_top_up_url`, `pay_per_request` or `raw` (none was in a release), and
  `str(err)` no longer ends with `Docs: <url>`. The SDK does not expose docs
  links, billing or checkout URLs, or x402 payment offers.
- **Changed:** a 402's message is the SDK's own sentence, without the API's
  text or `fix`: "Keenable: payment required (402). This SDK does not pay per
  request: ..." for a pay-per-request (x402) or `payment_*` response, else
  "Keenable: insufficient credits (402). ...". It is still a
  `KeenableInsufficientCreditsError`, and `body`, `fix`, `code` and
  `request_id` are still set.
- **Changed:** `fetch()` refuses more targets before sending: `100.64.0.0/10`
  (carrier-grade NAT, including Alibaba Cloud's metadata address),
  `192.0.0.0/24`, `fec0::/10`, `2002::/16`, `3fff::/20`, any IPv6 address
  outside `2000::/3`, names under `.localhost`, percent-encoded hosts
  (`127.0.0.%31`), hosts with a soft hyphen or zero-width character, URLs with
  a control character or surrounding space, a backslash in the host part, or
  anything other than exactly `http://` or `https://` before the host. The
  ranges are now a fixed list shared with the other SDKs rather than Python's
  `ipaddress` flags, which differ between Python versions; an IPv4-mapped
  public address (`::ffff:8.8.8.8`) is now allowed on every version.
- **Changed:** a `Retry-After` date must be an RFC 9110 HTTP date
  (IMF-fixdate, RFC 850 or asctime, in GMT). A date with a numeric zone or no
  zone is ignored, so the next source of the delay (else backoff) is used.
- **Changed:** an error body field of the wrong type is ignored: a numeric or
  object `message` no longer becomes the detail (`str()` of it was shown), and
  an error body that is JSON but not an object (`"oops"`, `42`, `null`) gives
  no detail. `NaN` and `Infinity` in a body are not JSON, a leading byte order
  mark is ignored, and invalid UTF-8 no longer makes a JSON body unreadable.
- **Changed:** in results and pages, a `title`, `url`, `snippet` or `content`
  that is not a string is `""` instead of its `str()`; a page `url` that is
  blank or not a string falls back to the URL you fetched.
- **Changed:** `limit.max` is set only for a whole number from 0 to 2^53 - 1.
- **Changed:** an invalid header name, or a header value with CR, LF or NUL, in
  `default_headers` or `extra_headers` raises `KeenableInvalidRequestError`
  before anything is sent, instead of a connection error that was retried.
- **Changed:** a non-string `search()` query or `fetch()` URL raises
  `KeenableInvalidRequestError` (was `AttributeError` or `TypeError`), and an
  empty-string search filter is not sent, as in Go.
- **Changed:** `base_url` may not have a query or fragment, surrounding
  whitespace is dropped, `http://localhost.` counts as localhost, and a blank
  `KEENABLE_API_URL` means the default.
- **Changed:** a timeout over 2,147,483.647 s (about 24.8 days) is treated as
  that long; a larger one raised `OverflowError` from the socket layer.

- Automatic retries. Connection errors, timeouts, 408, 429 and 5xx are retried
  up to `max_retries` times (default 2), unless the API marks the error
  `retryable: false`. The wait is the API's `Retry-After` when sent, else
  exponential backoff (0.5 s to 8 s, jittered). A `Retry-After` over 60 s, such
  as the keyless hourly cap, is raised at once instead of waited out. Pass
  `max_retries=0` to turn retries off.
- New `KeenableTimeoutError`, a `KeenableConnectionError` subclass, for a
  request that did not answer within `timeout`.
- `search()` and `fetch()` take `timeout`, `max_retries` and `extra_headers`
  for that call; the clients take `max_retries` and `default_headers`.
  `X-API-Key` can only come from `api_key`.
- `SearchResponse.request_id` and `Page.request_id` (body `request_id`, else
  the `X-Request-Id` header).
- Redirects are never followed, even by an `httpx.Client` you pass with
  `follow_redirects=True`, so the API key cannot reach another host. A
  redirect raises `KeenableConnectionError`.
- With your own `client`, its timeout now applies unless you pass `timeout`;
  before, the SDK's 30 s default was ignored silently either way.
  On the client, `timeout=None` still means no deadline. A per-call `timeout`
  overrides the client's for that call, and a per-call `None` (the default)
  keeps the client's. An `httpx.Timeout` is accepted in both places.
- `timeout` and `max_retries` are validated: a non-positive timeout or a
  negative retry count raises `KeenableInvalidRequestError`.
- Fix: a retry budget over 1024 raised `OverflowError` in the backoff.
- Fix: `fetch()` now refuses a loopback or private host spelled as a number
  (`2130706433`, `0x7f.0.0.1`, `0177.0.0.1`, `127.1`) or in fullwidth digits,
  as the TypeScript SDK does.
- Fix: a whitespace-only `message` in an error body no longer becomes the
  error's detail, and a blank `query` in a response keeps the query you sent.

- Errors carry the API's agent-ready fields: `code`, `error`, `fix`,
  `retryable`, `retry_after_seconds` (from the body, else the `Retry-After`
  header), `request_id` (body, else `X-Request-Id`), `param` and `limit` (a
  new `RateLimitInfo`). Each is `None` when the API does not send it.
- New `KeenableInsufficientCreditsError` (alias `KeenableCreditsError`) for HTTP 402. It subclasses
  `KeenableAPIError`, so existing handlers keep working.
- A 403 whose `code` is `target_blocked` (the fetched site refused us) is now a
  plain `KeenableAPIError` labelled "Keenable API error (403)" rather than a
  `KeenableAuthError`. Without a `code`, 401/403 behave as before.
- When the API sends `fix`, the error message ends with it (". <fix>"), as in
  the Go and TypeScript SDKs. A `Retry-After` header is capped at a year, so an
  oversized value can never break error handling. The same year cap applies to
  a far-future `Retry-After` date and to the body's `retry_after_seconds` and
  `retryAfter`; a body value too large for a double (such as `1e400`) is
  dropped and the next source of the delay is used, as in the other SDKs.
- Errors carry the API's `type` (error format v1): `invalid_request_error`,
  `authentication_error`, `permission_error`, `billing_error`,
  `rate_limit_error`, `target_error` or `api_error`. An API that does not send
  it gets one derived from the status and `code`, so `type` is set on every
  `KeenableAPIError` from a response. A 401/403 whose type is `target_error`
  is not a `KeenableAuthError` (as `target_blocked` already was).
- `str(err)` ends with `(code: <code>)` and `(request_id: <id>)` when the API
  sends them, the way Stripe's SDKs print the request id. `body` is unchanged,
  and so is the message of a response without either field.
  A message that already ends in a period no longer gets a second one before
  the fix.

- `to_context()` (search results and fetched pages) drops markdown images and
  `<img>` tags, and resolves relative links against the result's URL (or keeps
  just the link text when it cannot). Absolute links are unchanged, and lines
  left holding only pipes and dashes are dropped. The `max_chars` budget counts
  the cleaned text. Fenced code blocks, inline code and `name[i](x)` calls are
  left alone. `snippet` and `content` are untouched.

- `to_context()` (search results and fetched pages) flattens markdown tables:
  delimiter rows (`|---|:-:|`) are dropped, and each row becomes its non-empty
  cells joined with " · " and ended with ";" (one is not added when the last
  cell already ends in ";"), so rows stay apart once a search snippet's
  whitespace is collapsed. A line is a row when it sits under another
  row or over a delimiter row, or looks like one on its own (`| a | b |`), so
  prose such as `|x| is ...` is left alone. A pipe after an odd run of
  backslashes (`\|`) is a literal pipe. A row left with no cells,
  such as one that held only avatar images, is dropped. Tables inside fenced
  code are left alone, and a pipe inside inline code does not split a cell.

- `SearchResponse.to_context()` and `cited()` take `max_snippet_chars` (default 2000,
  new constant `DEFAULT_CONTEXT_MAX_SNIPPET_CHARS`): each result's cleaned text
  is cut at the last space at or before that many characters and ends in "…",
  so one whole-page snippet no longer takes the whole `max_chars` budget. The
  budget counts the capped text. Pass `None` for the old uncapped behaviour;
  a value below 1 also disables the cap (in Go, 0 means the default and a negative value disables it).
  `Page.to_context()` is unchanged.

- The wheel now ships a `py.typed` marker, so mypy and pyright read the SDK's
  type hints instead of treating `keenable` as untyped. If you run a strict
  type checker, you may see new (correct) errors where your code passed values
  the SDK never accepted.

## 0.1.3

- `search()` accepts `max_results` (1 to 50) and `query_time`.

## 0.1.2

- `SearchResult.description` and `Page.description` are deprecated: the API no
  longer fills them. Read `snippet` / `content`.

## 0.1.1

- Added `SearchResponse.cited()`: the results `to_context()` actually rendered,
  in citation order.
- Added `Page.to_context()`: a fetched page renders as the same numbered,
  citable block as search results, and `keenable_fetch` returns it.
- Added `client_source=` so an integration keeps its own traffic attribution,
  and exported `arun_tool_call` from the package.
- `to_context()` collapses whitespace in snippets, so sources stay separated.
- `fetch()` refuses a host with a trailing dot (`localhost.`) like the bare
  host, before any request is sent.
- Tool-call arguments that are not a string or dict raise
  `KeenableInvalidRequestError` instead of escaping the SDK's error types.

## 0.1.0

- Initial release: search, fetch, `to_context()`, and the `keenable_search` /
  `keenable_fetch` tools. Keyless by default.
