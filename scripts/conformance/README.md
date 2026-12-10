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

## fetch() targets (`fetch_url`)

A refused URL raises the invalid-request error and sends nothing. In order:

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

The API's boolean `retryable` decides when present. Otherwise 408, 429 and 5xx
are retried. A retried error waits its Retry-After when it has one, unless that
is over 60 seconds (then the error is raised at once), else exponential backoff.
Connection errors and timeouts are retried. A 3xx is never followed, whatever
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
- `value` and `reason` are read only from a 400 whose `error` is
  `invalid_filter`; `param` names the parameter they belong to, from the
  body's `param`, else its `field`.
- String fields count only when they are strings with more than whitespace;
  `retryable` only when boolean; delays only when finite numbers at least 0
  (capped at a year); `limit.max` only when an integer from 0 to 2^53 - 1.
- The SDKs do not expose `docs_url`, the billing, checkout and top-up URLs of a
  402 (`billing_url`, `auto_top_up_url`, `details.checkoutUrl`), the
  `pay_per_request` text, or an x402 offer (`accepts`, `payTo`, networks,
  assets). They are in no field and no message, and errors carry no raw body.
  A 402's message is the SDK's own sentence, not the API's text: "Keenable:
  payment required (402)" for an x402 or `payment_*` response, which this SDK
  cannot pay, else "Keenable: insufficient credits (402)".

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
`X-Request-Id` header.
`warnings` is the body's list, each object entry kept as `code`, `path` and
`message`, each the string sent or `""`; any other entry is skipped, and a
missing or non-list `warnings` is empty.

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

## Arguments (`options`, `search_body`)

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

## User-Agent (`user_agent`)

Each SDK sends `keenable-<lang>/<sdk version>`, then `<runtime>/<runtime
version>` where it can tell, then `<os>/<arch>` where it can tell, separated by
single spaces, and nothing else: no host name, user, path, key or locale.

- Python: `keenable-python/<v> python/<sys.version_info major.minor.micro>
  <os>/<arch>`. The OS is `sys.platform` without trailing digits (`win32` is
  `windows`); the architecture is `os.uname().machine`, or on Windows
  `PROCESSOR_ARCHITECTURE`, the process's own architecture (not
  `PROCESSOR_ARCHITEW6432`). Worked out on the first request, not at import,
  and without `platform`, which can query WMI on Windows.
- TypeScript: `keenable-typescript/<v>`, then `node/<v>`, `bun/<v>` or
  `deno/<v>` with `process.platform`/`process.arch` (Deno: `Deno.build`), or
  `edge-runtime` or `workerd` alone (Workers: `navigator.userAgent` is
  `Cloudflare-Workers`, or, with no `navigator`, both the `WebSocketPair` and
  `HTMLRewriter` globals); nothing more where it cannot tell.
- Go: `keenable-go/<v> go/<release in runtime.Version()> <GOOS>/<GOARCH>`.
- Rust: `keenable-rust/<v> <OS>/<ARCH>` from `std::env::consts`. No compiler
  version: it is not known without a build script.

Only the leading release number of a runtime version is sent
(`runtime_version`): `X.Y` or `X.Y.Z`, with an optional `betaN` or `rcN`
straight after it. A toolchain's build suffix, commit or host name is dropped,
and a version with no release number sends the runtime name alone. Go and
TypeScript run these cases; Python builds its version from
`sys.version_info` and Rust sends none. The OS and architecture are
lowercased. An OS not in `known_os` drops the whole part (this keeps a custom
Python `MACHDEP` out), and an architecture not in `known_arch` is dropped,
leaving the OS alone (`platform`; this keeps an AIX machine ID out).
Otherwise the architecture is the runtime's own name for it (`x86_64`, `amd64`,
`x64`), not normalised. Formatting (`format`): each part is a name and a version; each
of the two has every run of characters other than ASCII letters, digits, `.`,
`_`, `+` and `-` turned into one `-`, is cut to 64 characters, then loses
leading and trailing `-`. A part whose name is then empty is left out; one
whose version is empty is its name alone. `sdk` names each SDK's product, the
runtime its test run reports and how many parts it sends there. A caller's
`User-Agent` on the client or the call, in any letter case, is sent instead,
exactly as given, the call's over the client's (`override`).
