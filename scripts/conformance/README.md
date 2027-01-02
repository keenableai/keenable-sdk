# SDK conformance cases

The Python, TypeScript, Go and Rust SDKs must behave the same. The cases in
`cases/*.json` pin that behaviour down as input and expected outcome, and
`sync.ts` copies them, in one explicit form, to each SDK's tests:

- `go/testdata/conformance.json`, run by `go/conformance_test.go`
- `python/tests/fixtures/conformance.json`, run by `python/tests/test_conformance.py`
  (on both `Keenable` and `AsyncKeenable`)
- `typescript/test/fixtures/conformance.json`, run by `typescript/test/conformance.test.ts`
- `rust/tests/fixtures/conformance.json`, run by `rust/src/tests/conformance.rs`

To change a behaviour, edit a case file, run `node scripts/conformance/sync.ts`
(Node 22.18+), and make all four SDKs pass. CI runs
`node scripts/conformance/sync.ts --check`, which fails when a copy is out of
date. A case an SDK cannot express (a `NaN` for Go's `time.Duration`) names that
SDK in `skip`, with the reason.

The rules the cases encode:

## The invalid-request error

An argument the SDK refuses before sending raises the invalid-request error
(`KeenableInvalidRequestError`, `InvalidRequestError`, `Error::InvalidRequest`).
Its code is always `invalid_request`. Its `param` names the argument at fault,
spelled as the API spells its parameters, in every SDK: `url` for a refused
fetch() URL, `base_url`, `query`, `max_retries`, `timeout`, `headers` (client
or call), `disable_cards`, and so on. It is null (empty in Go) when no single
argument is at fault. The `fetch_url`, `base_url` and `options` cases give the
`param` each refusal must carry.

## fetch() targets (`fetch_url`)

A refused URL raises the invalid-request error and sends nothing. In a batch of several URLs, rules 2 to 7 refuse one URL, not the call: see Batches (`fetch_batch`) below. Rule 1 still refuses the whole call. In order:

1. The URL is a string with no control character (U+0000 to U+001F, U+007F) and
   no leading or trailing space.
2. The scheme is `http` or `https` (any case), followed by exactly `://`. This
   refuses `https:host`, `https:/host` and `https:///host`, which WHATWG parsers
   read as `https://host/`.
3. The authority (up to the first `/`, `?` or `#`) has no backslash: WHATWG
   parsers read `\` as `/`, other parsers do not, so the two disagree on the host.
4. The host is read as the language's URL parser reads it, then percent-decoded,
   folded to its compatibility form (Unicode NFKC, which a WHATWG parser's
   IDNA mapping also applies: `１２７。０。０。１` and `①②⑦.0.0.1` are
   `127.0.0.1`, `ℓocalhost` is `localhost`), stripped of the characters
   IDNA mapping deletes (soft hyphen U+00AD, U+200B, U+2060, U+FEFF),
   lowercased, and stripped of IPv6 brackets and an IPv6 zone.
   A hostname with an empty label is refused: two dots in a row (`a..b`,
   `127.0.0..1`, `example.com..`) or a leading dot (`.example.com`).
   Resolvers and URL parsers disagree on what such a name means. One trailing
   dot is the root label and is dropped. An empty host is refused.
5. `localhost`, any name under `.localhost`, and `metadata.google.internal` are
   refused.
6. An IP literal, including IPv4 written as one number, in hex or octal, or with
   fewer than four parts (`2130706433`, `0x7f.1`, `0177.0.0.1`, `127.1`), is
   refused when it is in one of these ranges:
   - IPv4: `0.0.0.0/8`, `10.0.0.0/8`, `100.64.0.0/10`, `127.0.0.0/8`,
     `169.254.0.0/16`, `172.16.0.0/12`, `192.0.0.0/24`, `192.0.2.0/24`,
     `192.168.0.0/16`, `198.18.0.0/15`, `198.51.100.0/24`, `203.0.113.0/24`,
     `224.0.0.0/4`, `240.0.0.0/4`.
   - IPv6: an IPv4-mapped address (`::ffff:0:0/96`) is judged by its IPv4
     address. Any other address is allowed only inside `2000::/3`, and not in
     `2001::/23`, `2001:db8::/32`, `2002::/16` or `3fff::/20`. This refuses
     `::1`, `::`, IPv4-compatible `::a.b.c.d`, NAT64 `64:ff9b::/96` and
     `64:ff9b:1::/48`, `100::/64`, `fc00::/7`, `fe80::/10`, `fec0::/10` and
     `ff00::/8`.

   The list is explicit in each SDK rather than taken from the standard
   library, whose idea of "private" differs by language and version.
7. Any other hostname is allowed; the API's own guard is the backstop.

## Batches (`fetch_batch`)

Only URLs the rules above allow leave the process. In a `fetch()` of several
URLs:

- Rule 1 (not a string, empty, a control character, surrounding space) is a
  mistake in the call, not in one URL: it raises the invalid-request error and
  sends nothing. So does a batch where every URL is refused.
- A URL refused by rules 2 to 7 is not sent. It comes back in its own position
  as an entry with status `invalid_url`, no `id`, and an error built from the
  backend catalog, `retryable` false: `private_url_not_allowed` (403,
  `permission_error`) for rules 5 and 6, `invalid_parameter` (400,
  `invalid_request_error`) for the others. The message is the SDK's own.
- Before any rule above, the SDK checks the caller's count, refused URLs
  included, against the API's limit: 20 URLs with a key, 10 without. A batch that is too
  long raises the invalid-request error with `param` `urls` and sends nothing.
  An SDK that takes any iterable reads at most one URL past the limit.
- The rest are sent in order as one request.
- The answer must hold exactly one object per URL sent; anything else is the
  API error, since its entries can't be matched to the URLs. Entries are never
  compacted or matched by URL: a redirected page keeps its final URL.
- The API answers a whole call with one error when every URL it was sent
  failed the same way. When that error's `type` is `target_error` (a 403
  `target_blocked`, say), it belongs to the sent URLs, not to the call: each
  sent URL gets an entry with that error, status `no_content` for the codes
  the API reads as no content (`page_not_found`, `target_blocked`,
  `target_paywalled`, `target_wrong_page`, `content_not_extracted`,
  `target_http_error`, `not_stored`), else `failed`, and no `id`. Any other
  error (authentication, billing, a bad option) is raised as usual.
- The call's `status` is recomputed over every entry: a page has failed when
  its `error` is an object, or when its `status` is a string other than `ok`.
  `ok` when none failed, `failed` when all did, else `partial`.
- Server entries keep their own ids. A page id's suffix counts the URLs sent,
  not the caller's list, so read a page's `id` rather than building one from
  its index.
- `raw` (where an SDK keeps the response body) is the body the API sent,
  without the local entries.

## Base URLs (`base_url`)

Surrounding whitespace and trailing slashes are dropped. The URL must be
`https`, or `http` to `localhost`, `127.0.0.1` or `::1` (one trailing dot on the
host is ignored), with a host and no query or fragment. For `http`, only those
three spellings count, in any letter case: not `127.1`, not fullwidth letters.

The part before the path must have no backslash and no user name or password
(no `@`). The API key is sent to this host, and a WHATWG parser reads
`http://evil.example\@localhost` as the host `evil.example` where it looks
like `localhost`.

## Retry-After (`retry_after`)

The header (trimmed) is delay-seconds (`^[0-9]+$`) or an RFC 9110 HTTP-date in
one of three forms, with day and month names in any case:

- IMF-fixdate: `Sun, 06 Nov 1994 08:49:37 GMT`
- RFC 850: `Sunday, 06-Nov-94 08:49:37 GMT` (`69` to `99` are 19xx, `00` to `68`
  are 20xx)
- asctime: `Sun Nov  6 08:49:37 1994` (the day is ` 6`, `6`, `06` or `16`)

The zone must be `GMT` where the form has one. Two-digit days, hours, minutes
and seconds, a real calendar day, an hour under 24 and a second under 60 are
required; the weekday is not checked against the date. Anything else is no
value, so the next source is used (the body's `retry_after_seconds` comes
first, then this header, then the older `retryAfter`). A date gives the seconds
until it, rounded up and at least 0. Both kinds are capped at a year.

## Retries (`retry`)

Two kinds of error are never retried, even when the API marks them
`retryable`:

- an error whose type is `target_error`, other than `target_timeout`. The type
  is the error's parsed `type`: the body's when it sent one, else the type the
  SDK derives from the code and status (see `derivedType` in
  `scripts/error-contract/sync.ts`), so `page_not_found` and
  `content_not_extracted` count too. The API has already tried the site, and a
  site that is down or answered 429 gains nothing from more reads;
- a code that starts with `payment_`. These SDKs cannot pay, and an x402
  payment may already have settled.

The error keeps the API's `retryable`, so the caller can still try again later.
For any other error the API's boolean `retryable` decides when present.
Otherwise 408, 429 and 5xx are retried. A retried error waits its Retry-After
when it has one, unless that is over 60 seconds (then the error is raised at
once), else exponential backoff.
Connection errors and timeouts are retried.

`fetch()` with an API key (`call` `"fetch"`) is retried only on a 429, which
the API sends before reading a page. After a timeout, a lost connection, a 408
or a 5xx the pages may already have been read and billed, and the API bills a
call sent again as a new one. Without a key (`keyless` true) nothing is billed,
and a fetch is retried like a search.

A 3xx is never followed, whatever
the host, and becomes a connection error that is not retried: the request is
sent once, to the configured host, and the key goes nowhere else. This holds
with a caller's own `httpx` client, `http.Client` or `fetch` too.

## Errors (`errors`)

- The class follows the status: 401/403 are authentication errors unless the
  type is `target_error`, 402 is the insufficient-credits error, 429 the
  rate-limit error, anything else the API error.
- The detail (`body`) is the first of the body's `message`, `error` and `detail`
  that is a string with more than whitespace. Other types are skipped, never
  stringified. A body that is JSON but not an object gives no detail and no
  fields. A body that is not JSON gives its trimmed text.
- JSON is strict: `NaN` and `Infinity` are not JSON, nor is trailing data. A
  leading byte order mark is ignored. A number too large for a double drops that
  field only.
- `value` and `reason` are read from any 400 that sends them (the current
  API sends them on `invalid_parameter`; servers before the v1 format, on
  `"error": "invalid_filter"`). `param` names the parameter they belong to:
  the body's `param`, else, on a 400 whose `error` is `invalid_filter`, its
  `field`.
- String fields count only when they are strings with more than whitespace;
  `retryable` only when boolean; delays only when finite numbers at least 0
  (capped at a year); `limit.max` only when an integer from 0 to 2^53 - 1.
- `docs_url` (`docsUrl` in TypeScript, `DocsURL` in Go) is the error's entry
  in the error reference. It is the body's `docs_url` when that matches
  `https://docs.keenable.ai/errors#[a-z0-9-]+` exactly; otherwise, when the
  code matches `[a-z0-9_]+`, it is `https://docs.keenable.ai/errors#` followed
  by the code with each `_` written as `-` (the anchor every code in the
  backend's error catalog has); otherwise it is null. No other URL from the
  body is passed on, and `docs_url` is not in the message.
- `renews_at` (`renewsAt` in TypeScript, `RenewsAt` in Go) is read only from a
  402: when the organization's free allowance renews, so an agent can wait
  instead of giving up. It is the string sent when all of it is an ISO 8601
  time with a zone
  (`[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](\.[0-9]{1,9})?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])`)
  and the month has that day (February 29 only in a leap year), else null. The
  insufficient-credits message then says "until the free allowance renews at
  <renews_at> or a human with console access adds more" in place of "until a
  human with console access adds more". It does not
  change the retry decision, and no SDK waits for the renewal by itself. When
  a failed page of a fetch becomes a tool error result, the result has no
  `renews_at`.
- `spend_limit` (`spendLimit` in TypeScript, `SpendLimit` in Go) is read only
  from a 402, when it is an object: the limit set on the API key that made the
  call. `amount_usd` counts only when it is a number above 0 and at most
  2^53 - 1, `period` when it is a string with more than whitespace (a period no
  SDK knows is kept), `resets_at` under the rule of `renews_at`; it is absent
  for a limit on the key's total spend.
- The SDKs do not expose the billing, checkout and top-up URLs of a
  402 (`billing_url`, `auto_top_up_url`, `details.checkoutUrl`), the
  `pay_per_request` text, or an x402 offer (`accepts`, `payTo`, networks,
  assets). They are in no field and no message, and errors carry no raw body.
  A 402's message is the SDK's own sentence, not the API's text: "Keenable:
  payment required (402)" for an x402 or `payment_*` response, which this SDK
  cannot pay, else "Keenable: insufficient credits (402)".
- The exception is the code `api_key_spend_limit_reached`: the organization may
  still have credits, and only this API key is stopped. The class stays the
  insufficient-credits error, so code that catches a 402 keeps working, but the
  message is "Keenable: API key spend limit reached (402)", then the API's
  detail and `fix`, as for any other status. That text links only to the API
  keys page. It is not retried.

## Success bodies (`responses`)

A body that is not a JSON object is an API error and is not retried. Required
text fields (`title`, `url`, `snippet`) are the string sent or `""`; optional
ones are a string with more than whitespace or null. A date (`published_at`,
`acquired_at`) is such a string, kept as sent, or a number of Unix seconds: it
becomes ISO 8601 UTC to the second, `2024-05-01T12:00:00Z`, with any fraction
dropped. A number below 1, past `253402300799` (the end of the year 9999, so a
millisecond value too) or not finite is null, as is a boolean or any other
type. A search echoes the query the API sent back when it is such a string,
else the query asked. The request id is the body's, else the trimmed
`X-Request-Id` header. The search `id` (`srh_` and eight words) and each
result's `id` (`<search id>.<n>`) are the body's, read like an optional text
field; they are a different value from the request id, never read from
`X-Request-Id` and never built by the SDK.
`warnings` is the body's list, each object entry kept as `code`, `path` and
`message`, each the string sent or `""`; any other entry is skipped, and a
missing or non-list `warnings` is empty.

## Fetch ids (`fetch_ids`)

A fetch's `id` (`fch_` and eight words) and each page's `id` follow the same
rule as the search ids above: the body's, read like an optional text field,
never from `X-Request-Id`. A page id is never built by the SDK: a page without
one has none, even when the fetch has an id, and a page id is kept as sent
whatever its suffix says about its position.

## Billing (`billing`)

`billing()` sends `GET /v1/billing` with no body and no query. The path is the
same with and without a key: billing has no `/public` variant, and the key is
sent only when the client has one. The body is read like the other success
bodies (not a JSON object is an API error), with these fields:

- Required text (`sku`, `unit`, `billing_url`, `as_of`, and a Money's
  `currency`) is the string sent or `""`.
- A Money's `amount` is a number in US dollars (Python `float`, TypeScript
  `number`, Go `float64`, Rust `f64`): the JSON number sent, with its sign and
  fraction, when it is finite, else `0`. This is the rule for every required
  number: a wrong type reads as `0`, never parsed or coerced. A string (an older
  server's `"0.004"`), a boolean, null, a list or an object is `0`, and so is a
  number too large for a double (`1e999`), which drops only that amount.
- A Money's `amount_decimal` is the same amount as an exact decimal string,
  for adding amounts without float error. It is the string sent when it
  matches `^-?[0-9]+(\.[0-9]{1,9})?$` (ASCII digits, nothing before or after).
  Otherwise (an older server sends none, or a wrong type) it is `amount`
  above written in fixed point with nine decimal places, correctly rounded,
  then with trailing zeros and a bare trailing point removed, and `-0` written
  as `0`: `0.004` is `"0.004"`, `100` is `"100"`, `0.30000000000000004` is
  `"0.3"`, `0.0000000004` is `"0"`.
- A required Money (`unit_price`, `available`) that is not an object reads as
  `{}`. `list_unit_price` is a Money when an object, else null; `source` is a
  string with more than whitespace, else null.
- `account` is null unless it is an object; a `balance` that is not an object
  reads as `{}`. Fields an older server sent (`balance.purchased`, `usage`) are
  ignored.
- `prices` keeps its object entries and is empty when not a list.
- The request id follows the success-body rule above.

## Feedback (`feedback`)

`feedback()` sends `POST /v1/feedback`, keyed or keyless: feedback has no
`/public` variant, and the key is sent only when the client has one. The body
is `target` and `rating` as given, plus `results` and `comment` as given
unless they are null, an empty list or `""`, which are left out (Go cannot
tell an empty value from an unset one, so the others match it). Only a
target's `type` and `id` and a result's `id` and `rating` are sent: other keys
the caller's object holds (a monitor's webhook secret, when a monitor object is
passed as the target) never leave the SDK. The SDKs check
no values: unknown enum values, out-of-range positions and long comments go to
the API. They refuse, with the invalid-request error and nothing sent, only
what cannot be the body's shape: a target that is not an object, results that
are not a list (Python takes any sequence but a string), a result that is not an object,
or a value JSON cannot encode (`NaN`; in TypeScript also a function, symbol or
`undefined`; in Python also a lone surrogate, which UTF-8 cannot encode). Go and Rust types cannot express those and skip them. The returned
id is the body's `id` when a string with more than whitespace, kept as sent,
else `""`; a body that is not a JSON object is an API error. Errors map as in
Errors above: 403 `feedback_zdr_unsupported` is the authentication error, and
404 `feedback_target_not_found`, 400 `feedback_contains_secret` and 503
`feedback_unavailable` are the API error. A case with `catalog` takes its
reply (status, headers and body) from that code's case in the error-contract
fixture, so these replies are the backend catalog's. `sync.ts` fails when a
case's `error` is not the class the catalog maps the code to, or when a
`feedback_` code in the catalog has no case.

## Key identity (`identity`)

`identity()` sends `GET /v1/auth/user` with the key, no body and no query.
The endpoint takes only an API key, so a client without one sends nothing and
raises the authentication error with code `missing_api_key`, as the Monitors
calls do. The body is read like the other success bodies (not a JSON object
is an API error), with these fields:

- `user_id` and `org_id` are the string sent or `""`.
- `email`, `display_name` and `org_name` are a string with more than
  whitespace, kept as sent, else null. The API sends null when it doesn't
  know them.
- Other fields are ignored.
- The request id follows the success-body rule above.

A 401 (`invalid_api_key`) or 403 (`credentials_forbidden`, a revoked key) is
the authentication error, as for any other call.

## Arguments (`options`, `search_body`, `fetch_body`)

- `max_retries` is an integer of 0 or more; unset means the default (client) or
  the client's (call).
- A per-call timeout is a finite number above 0; unset keeps the client's. A
  timeout over 2,147,483.647 seconds (about 24.8 days, the longest a JavaScript
  timer can wait) is treated as that long.
- A numeric timeout is the deadline for one whole attempt, from sending the
  request to the end of the body, not for each read on its own. A server that
  keeps trickling bytes still times out. The `deadline` cases check it against
  a live server. It applies to the HTTP client each SDK creates; Python's sync
  `Keenable` cannot impose it on an `httpx.Client` the caller passes, which
  keeps httpx's per-phase timeouts (documented in the Python README), as a
  caller's TypeScript `fetch` must honour what the SDK passes it.
- Header names are HTTP tokens and values hold no CR, LF or NUL; anything else is
  the invalid-request error, not a retried connection failure. `X-API-Key` is
  ignored: the key always comes from the client.
- `fetch()` sends only the options set. A zero (`links`, `images`,
  `max_age_hours`) is a value, sent for the API to judge, not "unset".
- The query is a string with more than whitespace, sent as given. An empty
  string filter is unset. An unset (or empty) mode is not sent, so the API
  applies the organization's default search mode (`pro` unless Keenable set
  another). A mode is sent as given (`pro` or `realtime`); the SDKs do not
  check it, nor whether `disable_cards` or `moderation` suit the mode the API
  ends up using. A list filter
  (`exclude_domains`) takes any iterable and is sent as a list of the entries
  as given, an empty one as `[]`; a lone string is one entry, and `""` is
  sent as `[""]` so the API rejects it rather than searching unfiltered. A value the
  language cannot encode as JSON (`NaN`, bytes, an arbitrary object) is the
  invalid-request error and sends nothing.
- `disable_cards` is a boolean. `true` is sent as `true`; `false` is the API
  default, so it is not sent, and unset (or `""`) is not sent either. Any other
  value, such as the string `"true"` or `1`, is the invalid-request error and
  sends nothing (Go's `bool` cannot hold one).
- `moderation` is sent as given (`moderate` or `strict`); the SDKs do not
  check it, and the API rejects any other value. `""` is unset, as for any
  other string option.

## session_id (`session_id`)

`session_id` on `search()` and `fetch()` (`sessionId`, `SessionID`) is your own
ID for grouping related requests. It is always sent as the
`X-Keenable-Session-Id` header and never in the body: `POST /v1/fetch` rejects
unknown body fields, and the API reads the header on search, fetch and their
keyless `/public` variants (the header wins over a `session_id` body field or
query parameter where those exist).

- The value must be printable ASCII (U+0020 to U+007E), the one range every
  HTTP client sends the same way. A control character (tab included), DEL or a
  non-ASCII letter is the invalid-request error and sends nothing.
- Surrounding spaces are dropped, as the API drops them. An empty or all-space
  value is unset: no header is sent.
- The SDK does not cut long values; the API keeps the first 128 characters.
- It replaces a header of the same name, in any ASCII letter case, from the
  client's default headers or the call's headers. Names are compared with
  ASCII case folding, as HTTP compares them: a name that matches only under
  Unicode folding (a Kelvin sign for K) is not replaced, and as an invalid
  header name it makes the call the invalid-request error. When it is unset, such a header is
  sent as given, which is how to send one session ID on every call.

## client_model (`client_model`)

`client_model` on `search()` and `fetch()` (`clientModel`, `ClientModel`) is
the exact, versioned ID of the model making the call, such as
`claude-opus-5-5` or `gpt-5.5`, for Keenable's analytics. It is sent as the
`X-Keenable-Client-Model` header and never in the body, and is checked exactly
like `session_id`: printable ASCII or the invalid-request error, surrounding
spaces dropped, empty or all-space unset, and it replaces a header of the same
name (ASCII case folding) from the default or the call's headers. The SDKs
check nothing more: the API's length limit, character set and handling of
placeholders (`unknown`) and bare family names (`claude`) are the API's, which
ignores such values and still answers the request, so they are sent as given,
one over 100 characters too. With `session_id` set as well, both headers are
sent, and the headers a case lists in `sent_headers` arrive once, unchanged. A
blank session id is unset, as above: it adds no session header of its own and
leaves a default or per-call session header in place.

## The whole-attempt deadline (`deadline`)

Each case runs one keyless search, with no retries and the case's timeout,
against a raw HTTP/1.1 server on 127.0.0.1 that answers every request the same
way. The server stretches out one phase of the reply:

- `headers`: one byte of a header value every `interval` seconds, `pieces`
  times, before the rest of the headers and the body.
- `body`: the headers at once, then one space of the body every `interval`
  seconds, `pieces` times, then the JSON.
- `terminator`: a chunked reply with the whole JSON in one chunk after
  `interval` seconds, and the terminating chunk after `interval` seconds more.
  Every gap is shorter than the timeout, so a timeout on each read alone never
  fires: only a deadline on the whole attempt does.
- `none`: the whole reply at once.

A `timeout` outcome is the SDK's timeout error, raised no earlier than 0.05 s
before the timeout and no later than `slack` seconds after it. A `success`
outcome is a result with no results, returned before the timeout. Each SDK runs
its own server (Go `net.Listen`, Node `net.createServer`, Python `socket`), so
the reply bytes are the same everywhere.

## Tool calls (`tool_call`)

A `keenable_search` call's arguments, as JSON text, give the body sent or the
invalid-request error. A list filter (`exclude_domains`) is sent as the model
gave it for the API to judge: a lone string is wrapped, not split; `""` and
null are unset; anything else, an empty list or a blank entry included, is
sent unchanged. `disable_cards` is sent only as `true`; `false`, `""` and null
are unset, and any other value is the invalid-request error. `moderation` is
sent as the model gave it for the API to judge; `""` and null are unset.
Arguments JSON
cannot encode (`NaN`, `Infinity`) are the invalid-request error and send
nothing.

## Tool results (`tool_fetch`, `tool_error`, `tool_search`)

What a model gets back when a tool call fails, so it can decide whether to retry,
change its arguments or try another source.

A page of a `keenable_fetch` call that failed while others were read is the block
`[n] <url> - failed: <message>`, where `<message>` is the page error's `message`,
else its `error`, else `the page could not be read`. Then, when any is set,
` (status: <status>, code: <code>, retryable: <true|false>)` with only the parts
that are set, in that order. Then ` Fix: <fix>` when the error has a `fix`.

A URL that was sent but has no entry in the API's `results` is the block
`[n] <url> - failed: the Keenable API returned no result for the URL`. Entries
are matched to URLs by their position in the API's `results` list: an entry
that is not an object (`null`, say) leaves its URL without a page, and never
moves a later page into its slot.

The runner works on a copy of the model's URL list, taken once, for the policy,
the request and the numbering, so a caller changing its list while the call is
out changes nothing.

`allowUrl` / `allow_url` / `AllowURL` (the host's URL policy) is asked about each
URL before sending. A refused URL is not sent and keeps its number:
`[n] <url> - failed: the host's URL policy does not allow this URL (code: url_not_allowed, retryable: false)`.
When every URL is refused, nothing is sent and the call raises the invalid-request
error, like a call with no URLs. Before asking the policy, the runner checks the
whole list as `fetch()` would (`fetch_batch`): any URL that breaks rule 1 (not a
string, empty, a control character, surrounding space), or more URLs than the
API takes (20 with a key, 10 without), raises the invalid-request error with
nothing sent and the policy not asked. Otherwise a refused entry could hide a
mistake in the call, and only the allowed URLs would reach the API's count.

A `keenable_search` call can reach a site too: when its query is a single URL and
`exclude_domains` is empty, the API fetches that page instead of searching
(`extractUrlFromQuery` in keenable-backend-ts `src/services/search.service.ts`).
So with a URL policy set (`tool_search`), the tool runner asks it about such a
query before sending, and a refused one raises the invalid-request error with
nothing sent. The query counts as a URL when, after trimming whitespace:

1. it has no whitespace and contains a `.`;
2. without a leading `site:` (any case), it starts with `http://` or `https://`
   (any case), or the part before the first `?` or `#` contains `/` or `\`;
3. its host (the text after the scheme up to the first `/`, `\`, `?` or `#`)
   may have a dot: a `.`, a `%` (any percent-encoding, which the API decodes,
   such as `%2e` or `%E3%80%82`), or any non-ASCII character, since the API
   maps Unicode dots such as `。` to `.`; and
4. the `exclude_domains` the tool sends is unset or an empty list (`""` and null
   are unset; a lone string is a one-entry list). The decision uses the same
   list the request carries, converted once, so an iterable passed in decoded
   arguments cannot read as empty to one and not to the other.

Whitespace is exactly what JavaScript's `\s` matches, as the API's check uses
it: tab, line feed, vertical tab, form feed, carriage return, space, U+00A0,
U+1680, U+2000 to U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF.
Nothing else (not U+001C to U+001F, not U+0085), or a query the API fetches
could pass as a phrase.

That URL is the query without `site:`, with `https://` in front when it has no
scheme. It first goes through the `fetch()` target check (`fetch_url`): a URL
whose host has a `%` (percent-encoding, which URL parsers decode differently),
or that check refuses (a backslash in the host, which URL parsers read as
different hosts, a private address, a control character), raises the
invalid-request error
`keenable_search: this URL query is not one the SDK would fetch; search with words instead`,
with nothing sent and the policy not asked. Only a URL it allows goes to the
policy, so the policy and the API read the same host. These rules are wider than the API's own check, which parses
the URL: the SDK does not parse it, so a query the API would fetch is never
missed, at the cost of asking about some that it would search. Without a policy
nothing changes.

The tool error result (`toolErrorResult` / `tool_error_result` / `ToolErrorResult`)
renders an error raised by a tool call as a JSON object with these keys, in this
order, leaving out the ones that are unset:

- `error`: for an API error its `code`, else its `type`; `invalid_request` for the
  invalid-request error; `timeout` for a timeout and `connection` for another
  connection error, a refused redirect included; `tool_error` for anything else.
- `message`: for a 402 the SDK's own 402 message (the API's text links to
  billing or checkout pages, which the SDK does not pass on): for an HTTP 402
  the one the client chose; for a failed page with status 402, the payment
  text when its `code` starts with `payment_`, else the insufficient-credits
  text; for another API
  error, a 402 with the code `api_key_spend_limit_reached` included, its `body` (the API's own message), else its `error` title, else the
  error's message; otherwise the error's own message
  (in Go and Rust, without the ` (<code>)` suffix their error text adds).
- `status`: an API error's HTTP status; left out for a failed page whose error
  has no status (never `0`).
- `retryable`: whether sending the request again can succeed, after waiting
  `retry_after_seconds` when it is set (however long: the client's 60-second
  cap on waiting is about blocking the caller, not about whether a retry
  helps). Never for a `payment_*` code or a target error other than
  `target_timeout` (the client's never-retried rule, whatever the API's
  `retryable`); a failed page's error gets its `type` from its status and code
  as an HTTP error does, so a page's `target_unreachable` without a `type` is a
  target error too. Else an API error's
  `retryable`, else 408, 429 and 5xx are retryable; a connection error is
  retryable unless it is a refused redirect; the invalid-request error is not.
- `retry_after_seconds`, then `renews_at` (a 402's, checked again here, since a
  caller can build the error), then `spend_limit` (of an
  `api_key_spend_limit_reached` 402, with `amount_usd`, `period` and
  `resets_at` when set), then `fix`, then `request_id`: an API error's, when set; a failed
  page's error, raised when every URL failed, takes the request id of the
  fetch response it came in. `fix`: an API error's, when set, except on a 402
  with any other code.

## Webhook verification (`webhook`)

`verify_webhook` (`verifyWebhook`, `VerifyWebhook`) checks a Keenable Monitors
delivery as a Standard Webhook:

- The `webhook-id`, `webhook-timestamp` and `webhook-signature` headers are
  read in any letter case; a missing one fails.
- The timestamp is Unix seconds, digits only and at most 12 of them (more is
  not a Unix time, whatever its value), and fails when it is more than
  the tolerance (default 300 seconds, inclusive) from now, in either direction.
- The key is the secret after an optional `whsec_` prefix, base64-decoded
  (standard alphabet, padded); a secret that is not valid base64 is used as
  its own bytes. A secret that leaves no key bytes (`whsec_` alone) fails.
- The signature is HMAC-SHA256 over `<id>.<timestamp>.<body>` with the body's
  exact bytes, base64-encoded. `webhook-signature` holds space-separated
  `v1,<signature>` entries; any `v1` entry that matches, compared in constant
  time, passes. Other versions are ignored.
- A matching signature over a body that is not a JSON object fails too.
- A failure is the SDK's webhook verification error; a pass returns the parsed
  event, whose `type` the case names.
- An event whose `data.monitor` is an object with `max_results` carries a v2
  monitor (`LiveMonitor`); any other `data.monitor` object is a v1 `Monitor`.
  A case's `monitor` names the version it must decode as and the fields read
  from it (v2: `id`, `status`, `schedule`, `max_results`, `min_importance`,
  `snippet_max_length`, `deleted_at`, `restorable_until`; v1: `id`, `status`,
  `type`, `schedule`); a valid case without `monitor` decodes neither. The
  key set must match exactly: `WEBHOOK_MONITOR_KEYS` in `sync.ts` is the
  authoritative list.
- A delivery's `usage.items` keeps only its object entries.
