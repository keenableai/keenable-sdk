# keenable

Official TypeScript SDK for [Keenable](https://keenable.ai), a web search API
built for AI agents: ranked results that come back with the page text already
extracted, plus a fetch endpoint that returns any URL as clean markdown.

**Keyless by default.** Search and fetch work with no account and no key,
except on a few sites that need one. Set
`KEENABLE_API_KEY` to get your organization its own rate limit with no hourly
cap, to fetch up to 20 URLs per call instead of 10, and to use Monitors, which
need a key. [Create a key](https://app.keenable.ai/console/api-keys).

## For AI agents

Coding agents: the block below is all you need to add web search and page
reading to a project. To have your agent reach for Keenable in later
sessions too, paste it into the project's `AGENTS.md` or `CLAUDE.md`:

````text
## Web search

To search the web or read a page from TypeScript code, use the `keenable` package. Search and fetch need no account or API key.

```bash
npm install keenable
```

```ts
import { Keenable } from "keenable";

async function main() {
  const keenable = new Keenable();
  console.log((await keenable.search("your query", { maxResults: 5 })).toContext());

  const { results } = await keenable.fetch(["https://example.com"]);
  for (const page of results) console.log(page.content || page.error || page.status);
}

main();
```

- Save it as `search.mts` and run `node search.mts` (Node 22.18+ on the 22 line, or 23.6+) or `npx tsx search.mts`. In a `.ts` or `.js` file, `import` fails under plain `node` when `package.json` has `"type": "commonjs"`.
- Results are ranked and carry the page text. Cite the `[n] Title (url)` sources you use.
- Without a key, limits apply per IP address, and a few sites fail with `public_domain_requires_api_key`. For production, set `KEENABLE_API_KEY` in the environment. Never ask for a key in chat: send the user to https://docs.keenable.ai/api-keys
- Docs: https://docs.keenable.ai/sdks/typescript.md. Every page: https://docs.keenable.ai/llms.txt
````

## Install

```bash
npm install keenable
```

The [TypeScript SDK guide](https://docs.keenable.ai/sdks/typescript) shows how
to use the SDK. For every class, method and type, build the API reference
locally (see [API reference](#api-reference)).

Node 18 or newer (the SDK uses the built-in `fetch`). No runtime dependencies.

Save the first [Search](#search) example as `search.mts` and run
`node search.mts` (Node 22.18+ on the 22 line, or 23.6+) or
`npx tsx search.mts` (any version). The `.mts` ending makes the file an ES
module without changing your project's module type. In a `.ts` or `.js` file,
plain `node` stops with "Cannot use import statement outside a module" when
`package.json` has `"type": "commonjs"`, as newer npm versions write it.

The later examples are fragments, not whole files: most use the `keenable`
client from the first one, and some continue the example before them.

## Search

```ts
import { Keenable } from "keenable";

async function main() {
  const keenable = new Keenable(); // or new Keenable({ apiKey: "keen_..." })

  const results = await keenable.search(
    "how wafer scale chips avoid the memory bottleneck",
  );

  for (const result of results) {
    console.log(result.title, result.url);
    console.log(result.snippet);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
```

Results carry the page text in `snippet`.

Filters are optional and combine freely:

```ts
const results = await keenable.search("post-training quantization results", {
  site: "arxiv.org",
  publishedAfter: "2026-01-01",
  snippetMaxLength: 500,
});
```

The query and its options can also go in one object (`SearchRequest`):

```ts
const results = await keenable.search({ query: "post-training quantization results", site: "arxiv.org" });
```

| Option | What it does |
|---|---|
| `site` | Restrict to one domain, e.g. `"arxiv.org"` |
| `excludeDomains` | Never return results from these hosts or their subdomains; see below |
| `publishedAfter` / `publishedBefore` | Filter by publication date (`YYYY-MM-DD`) |
| `acquiredAfter` / `acquiredBefore` | Filter by when Keenable indexed the page |
| `snippetMaxLength` | Cap the page text returned per result |
| `maxResults` | How many results to return, 1 to 50 (default 10) |
| `maxImages` | How many images to return per result, 0 to 25; each result's `images` is a list of `{ url, alt }`, and `image` and `favicon` are set when the page has them |
| `queryTime` | Search the index as it stood at that moment (`YYYY-MM-DD`, ISO 8601, or `"7d"`); not a recency filter |
| `objective` | Strongly encouraged: always fill this in. Write 2-3 natural sentences, with no field labels and no line breaks, that cover: the facts, figures, dates or names a useful page would state (only ones you actually know; never guess); task context the query does not state (who, where, when, eligibility, date window); which kinds of sources count or must be excluded; what is already established from earlier steps; and what is still unknown. Do not paste the conversation. At most 1,000 characters. Not sent when empty |
| `mode` | Search mode: `"pro"` does deeper retrieval; `"realtime"` gives the fastest response, for latency-sensitive agent loops. Unset, the default, sends no mode, so your organization's default search mode applies: `"pro"` unless Keenable set another |
| `disableCards` | `true` returns ordinary web pages in place of Keenable's cards (results Keenable writes for prices, exchange rates or company facts, whose URLs expire after one day). Default `false`, which is not sent; a non-boolean throws `KeenableInvalidRequestError`. Works in `"pro"` and `"realtime"` modes; with `mode` unset, the organization's default mode must be `"pro"` or `"realtime"`, so set `mode` explicitly to be sure. In the next release after 0.1.4 |
| `moderation` | Filter unsafe results: `"moderate"` or `"strict"`. Unset, the default, is no moderation and is not sent. Works in `"pro"` and `"realtime"` modes, and not when the query is a URL (the API answers 400). With `mode` unset, the organization's default mode must be `"pro"` or `"realtime"`; set `mode` explicitly to be sure. |
| `sessionId` | Your own ID for grouping related requests, such as one agent run's searches and fetches. Sent as the `X-Keenable-Session-Id` header, never in the body. Printable ASCII; surrounding spaces are dropped, and `""` counts as unset: it adds no header and does not remove one set in `defaultHeaders` or `headers`. The API keeps the first 128 characters. To send it on every call, put the header in `defaultHeaders` |
| `clientModel` | The exact, versioned ID of the model making the call, such as `claude-opus-5-5`, `gpt-5.5`, `gemini-2.5-pro` or `anthropic/claude-sonnet-4.5`. Sent as the `X-Keenable-Client-Model` header, never in the body, for Keenable's analytics only: it does not change the results or the price. Printable ASCII; surrounding spaces are dropped, and `""` counts as unset: it adds no header and does not remove one set in `defaultHeaders` or `headers`. Leave it out if you don't know the exact ID: the API ignores placeholders and bare family names such as `unknown` or `claude` |
| `signal` | An `AbortSignal` to cancel the request |

Always pass `objective`. Keep `query` short but keep its essential search terms: retrieval
reads only `query`, and `objective` only helps rank what it finds:

```ts
const results = await keenable.search("vercel pro seat price", {
  objective:
    "I am comparing hosting costs for a 5-person team; need the current per-seat price, not older blog posts.",
});
```

Don't put personal or confidential details in objective; it is sent to Keenable with the query.

### Excluding domains

`excludeDomains` drops results from the listed sites.

```ts
const results = await keenable.search(
  "how to repot a monstera without damaging the roots",
  { excludeDomains: ["pinterest.com", "quora.com"] },
);
```

Each entry is a host, such as `"pinterest.com"`. A host excludes itself and
every subdomain, so `"yahoo.com"` also drops `finance.yahoo.com`. Up to 1,000
distinct hosts. Hosts such as `github.io` and `blogspot.com` are accepted.

The API cleans up unambiguous input for you: surrounding whitespace, case, an
`http://` or `https://` scheme, a leading `www.`, a port, a trailing `/` or
dot, a query string or `#fragment`; international names become punycode. So
`"https://WWW.Pinterest.com/"` is read as `"pinterest.com"`. Anything else is
rejected with HTTP 400, thrown as `KeenableAPIError`: a path
(`"example.com/blog"`), a suffix or wildcard (`".com"`, `"*.example.com"`), an
IP address, a `user@host`, or an invalid host. The `param`, `value` and
`reason` properties name the rejected entry, and `fix` says what to change:

```ts
try {
  await keenable.search("q", { excludeDomains: ["example.com/blog"] });
} catch (err) {
  if (err instanceof KeenableAPIError && err.value !== undefined) {
    console.log(err.param, err.value, err.reason);
    // exclude_domains example.com/blog paths are not supported; give only the host, such as example.com
  } else if (err instanceof KeenableAPIError) {
    console.log(err.body);
  } else {
    throw err;
  }
}
```

`value` and `reason` are read from any 400 that sends them (the API does for a
rejected filter entry, with code `"invalid_parameter"`), and are `undefined`
otherwise. Other `invalid_parameter` errors, such as an out-of-range
`maxResults`, carry neither, so check `value` itself. `value` is
usually the entry as sent; a size cap reports the list's size (`"2500 entries"`
or `"more than 1000 distinct hosts"`) or an over-long entry's first 64
characters followed by `"..."`.

If every match is excluded, the response can be empty. The SDK sends the list
as given and leaves validation to the API; `runToolCall` does the same with a
model's `exclude_domains` argument. `site` still works for a single domain,
and the `keenable_search` tool offers the model `site` and `exclude_domains`.

## Ground a model in one line

`toContext()` renders the result set as a numbered, citable block you can drop
straight into a prompt:

```ts
const results = await keenable.search("cerebras inference benchmarks");
const prompt = `Answer using only these sources, citing them by number.

${results.toContext()}

Question: ...`;
```

It emits `[n] Title (url)` headers followed by the page text. Each result's
text is cleaned (images dropped, relative links resolved, markdown tables
flattened to `cell · cell;` rows) and cut at a word boundary to
`maxSnippetChars` (2000 by default, `null` for no cap; a value below 1 also
disables the cap), ending in "…". Results are then added whole until the character budget is reached (`maxChars: 12000`
by default), so a later source is dropped rather than cut off. The first result
is kept even when it alone is over the budget.

To print a source list that matches the citations in the answer, ask which
results were actually rendered rather than listing them all:

```ts
const results = await keenable.search("cerebras inference benchmarks");

results.cited().forEach((result, index) => {
  console.log(`[${index + 1}] ${result.title} - ${result.url}`);
});
```

## Read full pages

```ts
const response = await keenable.fetch(["https://cerebras.ai/chip", "https://cerebras.ai/blog"]);

for (const page of response.results) {
  if (page.error) {
    console.log(page.url, page.error.code);
    continue;
  }
  console.log(page.title);
  console.log(page.content); // markdown, boilerplate stripped
  console.log(page.toContext()); // same citable block shape as search results
}
```

`fetch()` sends one `POST /v1/fetch`. `results[i]` is for `urls[i]`; a URL
that failed has `error` set instead of throwing. In a batch, a URL the SDK
refuses locally (an internal host or private address, no `http(s)://` scheme)
is not sent: it comes back in its position with `status: "invalid_url"`, no
`id`, and `error` (code `private_url_not_allowed`, 403, for an internal host or
private address, else `invalid_parameter`, 400), and `response.status` covers
every entry. With a URL held back, a `target_error` the API raises for
every URL sent (such as a 403 `target_blocked`) comes back as each sent URL's
entry instead of throwing. A batch over the API's limit (20 URLs with a key, 10
without), an empty string, a control
character or surrounding space, or a non-string among the URLs throws
`KeenableInvalidRequestError` and sends nothing, as does a batch where every URL
is refused. `FetchOptions`, next to the
per-request ones, are sent only when set (the API checks their values):

| Option | What it does |
|---|---|
| `maxChars` | The most characters of content per page. The API default is 50000 |
| `prompt` | Up to 2,000 characters; each page's `content` is then only an LLM's answer to it |
| `schema` | A JSON Schema; each page's answer is in `page.structured` |
| `links` | The most links per page to return, in `page.links` |
| `images` | The most images per page to return, in `page.images` |
| `maxAgeHours` | Use a stored copy only if younger than this many hours; `0` reads every page live; `-1` reads only the stored copy, never the live page (no stored copy: a 404 error entry) |
| `sessionId` | Your own ID for grouping related requests, such as one agent run's searches and fetches. Sent as the `X-Keenable-Session-Id` header, never in the body. Printable ASCII; surrounding spaces are dropped, and `""` counts as unset: it adds no header and does not remove one set in `defaultHeaders` or `headers`. The API keeps the first 128 characters. To send it on every call, put the header in `defaultHeaders` |
| `clientModel` | The exact, versioned ID of the model making the call, such as `claude-opus-5-5`, `gpt-5.5`, `gemini-2.5-pro` or `anthropic/claude-sonnet-4.5`. Sent as the `X-Keenable-Client-Model` header, never in the body, for Keenable's analytics only: it does not change the results or the price. Printable ASCII; surrounding spaces are dropped, and `""` counts as unset: it adds no header and does not remove one set in `defaultHeaders` or `headers`. Leave it out if you don't know the exact ID: the API ignores placeholders and bare family names such as `unknown` or `claude` |

## Billing

```ts
const billing = await keenable.billing();
for (const price of billing.prices) {
  console.log(price.sku, price.unitPrice.amount, price.unitPrice.currency);
}
if (billing.account) {
  // null without an API key
  console.log("available:", billing.account.balance.available.amount);
}
```

`billing()` reads `GET /v1/billing`: read-only and free, with or without a key.
Without one, `prices` are the public list prices and `account` is `null`. With
one, `prices` are your organization's (with `listUnitPrice` and `source`,
`"list"` or `"contract"`), and `account` holds the available balance and
`billingUrl`, the console page for adding funds. Amounts are numbers in US
dollars (`Money.amount`, such as `0.004`, up to nine decimal places, negative
for an account in debt). `Money.amountDecimal` (the API's `amount_decimal`) is
the same amount as an exact decimal string (`"0.004"`); add amounts with it,
not with the float, when they must match a bill: with a decimal library, or as
BigInt nano-dollars:

```ts
const nanos = (d: string) => {
  const [whole, fraction = ""] = d.replace("-", "").split(".");
  const n = BigInt(whole! + fraction.padEnd(9, "0"));
  return d.startsWith("-") ? -n : n;
};
const total = billing.prices.reduce((sum, p) => sum + nanos(p.unitPrice.amountDecimal), 0n);
```

## Feedback

Tell Keenable whether a search, fetch, session, monitor or delivery helped.
Every search and fetch response carries `id`: `srh_` for a search, `fch_` for
a fetch, then eight lowercase words, such as
`srh_pawn-sip-vector-sad-agua-bower-low-kou` (a different value from
`requestId`). Pass it as the target. Each search result and each fetched page
carries its own `id` too, `<response id>.<n>` with `n` its rank (or the place
of its URL in the fetch) from 1; pass it to label that result:

```ts
const response = await keenable.search("rust async runtimes this year");
// Label the first result when there is one; an empty search is rated by its id alone.
const first = response.results[0]?.id;
const feedbackId = await keenable.feedback({ type: "search", id: response.id! }, "negative", {
  results: first ? [{ id: first, rating: "negative" }] : [],
  comment: response.results.length > 0 ? "#1 is from 2019; I asked for this year." : "No results.",
});
```

`feedback(target, rating, options?)` sends `POST /v1/feedback`, with or
without a key, and resolves to the feedback's `fbk_` id.

| Argument | What it is |
|---|---|
| `target` | `{ type, id }` (`FeedbackTarget`): `"search"` with that search's `srh_` id or `"fetch"` with that fetch's `fch_` id (a Time Machine `tmc_` id works for either), `"session"` with your `sessionId` (send it once, at the end of the task), `"monitor"` with a `mon_` id, or `"delivery"` with a `dlv_` id |
| `rating` | `"positive"` or `"negative"`: did the target, as a whole, give you what you needed (`FeedbackRating`) |
| `options.results` | Up to 100 `{ id, rating }` verdicts on single results, for search, fetch and delivery (`FeedbackResultLabel`). `id` is the result's `id`: `SearchResult.id`, `Page.id`, or a delivery result's `id`; each at most once |
| `options.comment` | Up to 2,000 characters on what went wrong or right |

`FeedbackOptions` also takes the per-call `signal`, `timeoutMs`, `maxRetries`
and `headers`. A result id names the result as shown (the page at that rank, with the title and snippet Keenable generated), not the URL, so the same page in two searches has two ids. A verdict judges it as shown: was the page relevant at that rank, and were the title and snippet right; say in the comment which part was wrong. A result left out is not judged, never negative. The same body sent again
within 24 hours returns the first id, so retrying is safe. The API checks every
value and the SDK sends them as given; enum values it doesn't know yet are sent
too. Organizations with zero data retention cannot send feedback: the API
answers 403 `feedback_zdr_unsupported`. Never put keys or other secrets in
`comment`: the API refuses them (`feedback_contains_secret`).

## Key identity

```ts
const me = await keenable.identity();
console.log(me.orgId, me.orgName, me.email);
```

`identity()` reads `GET /v1/auth/user`: who the API key belongs to. `orgId` is
the organization whose balance and rate limit the key uses, `userId` the user
who created the key; `email`, `displayName` and `orgName` are `null` when the
API doesn't have them. It is read-only and free, and it needs an API key:
without one it rejects with `KeenableAuthError` (code `missing_api_key`)
without sending anything. A key the API does not accept rejects with
`KeenableAuthError` too, so it is a cheap way to check a key.

## Tool calling

The SDK ships OpenAI-compatible tool definitions, so any inference API that
speaks that schema can call Keenable directly:

```ts
import OpenAI from "openai";
import { Keenable, TOOLS, runToolCall, toolErrorResult } from "keenable";

const openai = new OpenAI();
const keenable = new Keenable();
const messages: OpenAI.ChatCompletionMessageParam[] = [
  { role: "user", content: "What changed in the latest MCP specification?" },
];

const completion = await openai.chat.completions.create({ model: "gpt-4.1", messages, tools: TOOLS });
const message = completion.choices[0]?.message;
if (!message) throw new Error("The model returned no message");
messages.push(message);

for (const call of message.tool_calls ?? []) {
  if (call.type !== "function") continue;
  let content: string;
  try {
    content = await runToolCall(keenable, call.function.name, call.function.arguments);
  } catch (error) {
    // Hand the failure to the model, so it can retry, change its arguments or try another source.
    content = toolErrorResult(error);
  }
  messages.push({ role: "tool", tool_call_id: call.id, content });
}
```

`TOOLS` exposes `keenable_search` and `keenable_fetch`; `runToolCall` executes
whichever the model picked and returns text ready for the `tool` message. Both
tools render the same numbered, citable block, so the model can cite a fetched
page the way it cites a search result.

The same two tools come in Anthropic's and Gemini's shapes, and `runToolCall`
takes their calls as they come: the name and the decoded arguments object
(`args` is typed `unknown`, so no cast is needed).

```ts
import { ANTHROPIC_TOOLS, GEMINI_TOOLS } from "keenable";

// Anthropic Messages API: name, description, input_schema.
const message = await anthropic.messages.create({ ...params, tools: ANTHROPIC_TOOLS });
for (const block of message.content) {
  if (block.type === "tool_use") await runToolCall(keenable, block.name, block.input);
}

// Gemini Interactions API: type "function", name, description, parameters.
const interaction = await genai.interactions.create({ ...params, tools: GEMINI_TOOLS });
for (const step of interaction.steps ?? []) {
  if (step.type === "function_call") await runToolCall(keenable, step.name, step.arguments);
}
```

For Gemini's `generateContent`, make a function declaration of each
`GEMINI_TOOLS` entry's `name`, `description` and `parameters`, the last as
`parametersJsonSchema` (it is JSON Schema, not Gemini's `Schema`):
`GEMINI_TOOLS.map(({ name, description, parameters }) => ({ name, description, parametersJsonSchema: parameters }))`.

Each of `TOOLS`, `ANTHROPIC_TOOLS` and `GEMINI_TOOLS` has its own copy of the
schemas, so changing one in place leaves the others as they are.

The model may set `site`, `exclude_domains`, `published_after`, `objective`,
`disable_cards` and `moderation` on search. The other filters stay on
`search()` for you to set yourself.

On fetch the model sets `urls` (1 to 20) and may set `max_chars` (per page),
`prompt` (applied to every page) and `max_age_hours` (0 reads every page
live, -1 only the stored copy), as on the hosted MCP tool. A call without
`urls` is an invalid request. Each page comes back as its own numbered block.

### When a tool call fails

A URL that failed while others were read becomes a block with the page's
status, error code, whether a retry can help, and what to do:

```text
[2] https://example.com/gone - failed: The page returned 404. (status: 404, code: page_not_found, retryable: false) Fix: Check the URL, or search for the page.
```

`runToolCall` throws only when no URL could be read, or the call itself
failed. `toolErrorResult(error)` turns that error into the tool result for the
model, as JSON. `retryable` is whether sending the call again can succeed,
after waiting `retry_after_seconds` however long (the SDK's own 60-second cap
on waiting doesn't change it): never for a `payment_*` error or a target error
other than `target_timeout`, whatever the API says. A 402 carries the SDK's own message and no `fix`, as
the API's text links to billing or checkout pages. A 402 for the API key's own spend limit (code
`api_key_spend_limit_reached`) is the exception: it carries the API's message, its
`fix` and, when sent, `spend_limit`. For example:

```json
{"error":"rate_limit_per_second","message":"Too many requests per second.","status":429,"retryable":true,"retry_after_seconds":2,"fix":"Wait, then retry.","request_id":"req_1"}
```

### Options: stop a call, and limit which URLs it fetches

`runToolCall` takes options as a fourth argument: the usual request options,
such as `signal`, and `allowUrl`, your URL policy for the URLs a call would
make Keenable read.

A model that has private data in its context, and reads pages someone else
wrote, can be talked into fetching a URL that carries that data in its query
string. `allowUrl` is asked about every URL before anything is sent. A refused
URL is not fetched, and the model gets a failed block with code
`url_not_allowed`.

A `keenable_search` query that is a single URL, such as
`https://example.com/x` or `example.com/x` (and no `exclude_domains`), is
fetched by Keenable instead of searched, so `allowUrl` is asked about it too,
with `https://` in front when the query has none. A refused one throws
`KeenableInvalidRequestError` and sends nothing. Before the policy is asked,
the URL goes through the same checks as `fetch()`: one it refuses, such as a
percent-encoded host or a backslash in the host (which URL parsers read as
different hosts) or a
private address, throws `KeenableInvalidRequestError` without asking the
policy. The check is deliberately
wide, so the policy may be asked about text that is not a valid URL: refuse
what you cannot parse. Only `true` allows:

```ts
const stop = new AbortController();
const allowed = new Set(["docs.python.org", "developer.mozilla.org"]);

const content = await runToolCall(keenable, call.function.name, call.function.arguments, {
  signal: stop.signal, // stop.abort() also stops this call and its retries
  allowUrl: (url) => {
    try {
      return allowed.has(new URL(url).hostname);
    } catch {
      return false; // not a URL this policy can read
    }
  },
});
```

## Monitors

A Live Monitor is a standing search: it watches the web for a topic and
delivers the new results, by webhook and in a list you read when you like.
Monitors need an API key (`KEENABLE_API_KEY`); without one, every call throws
`KeenableAuthError` with `code === "missing_api_key"` and sends nothing. An
organization can have 20 active monitors.

```typescript
import { Keenable } from "keenable";

const client = new Keenable();
const funding = await client.monitors.create({
  search: { query: "Funding rounds for AI infrastructure startups" },
  minImportance: "notable",
});
const breaches = await client.monitors.create({
  search: { query: "Data breaches and zero-day exploits" },
  schedule: "live",
  webhook: { url: "https://example.com/keenable" },
});
const secret = breaches.webhook?.secret; // whsec_..., returned by create() only

let after: string | undefined; // the last delivery you handled, such as "dlv_123"
const page = await client.monitors.deliveries(funding.id, { after });
for (const delivery of page.data) {
  for (const result of delivery.results) console.log(result.importance, result.title, result.url);
  let cursor = delivery.nextCursor; // more results than maxResults
  while (cursor) {
    const rest = await client.monitors.deliveryPage(funding.id, delivery.id, cursor);
    for (const result of rest.results) console.log(result.importance, result.title, result.url);
    cursor = rest.nextCursor;
  }
  after = delivery.id;
}
```

`schedule` is when deliveries happen. Leave it out for a delivery every 10
minutes, send `"live"` to get each result as soon as it is found, or send
`{ interval: "6h" }` (5 minutes or more) or `{ cron: "0 9 * * 1-5", timezone:
"Europe/Paris" }`. It is never `null`. Deliveries are ordered by ID: save the
last one you handled and pass it as `after` to read on from there. With
`order: "desc"` the list starts at the newest delivery; pass the last ID you
got as `before` for the next page. The API
checks every field; one that breaks a rule throws `KeenableAPIError` with
status 400, `code === "invalid_request"` and a message that names the rule.

| Option | What it does |
|---|---|
| `search` | `query` (what to watch, in plain words), `objective` (what the results are for; the monitor's judge reads it), `excludeDomains`, `moderation` (`"moderate"`, the default, or `"strict"`) |
| `schedule` | Leave out for every 10 minutes; `"live"`, `{ interval }` or `{ cron, timezone }` |
| `webhook` | `url`, `events` (default `["monitor.delivered"]`) and `headers` (up to 10, never returned) |
| `maxResults` | Most results in a delivery (default 10); `null` for no limit |
| `snippetMaxLength` | Most characters of a result's snippet, 180 to 10,000; `null` (the default) keeps the snippet's own length |
| `minImportance` | `"regular"` (the default), `"notable"` or `"major"` |
| `deduplicate` | One result per news item (default `true`) |
| `name`, `metadata` | Your label and tags |

| Method | What it does |
|---|---|
| `create(params)` / `createMany(monitors, { idempotencyKey })` | Make one monitor / up to 500 at once, all or none |
| `list({ status, name, metadata })` / `listAll(...)` | One page of monitors / an async iterator over all of them; `status: "deleted"` lists the deleted ones |
| `get(id)`, `update(id, fields)` | Read; change only the fields set |
| `pause(id)`, `resume(id)`, `trigger(id)` | Stop and start deliveries; deliver now |
| `delete(id)`, `restore(id)` | Delete (the monitor comes back with `status: "deleted"`, `deletedAt` and `restorableUntil`); bring it back within 30 days |
| `updateMany(selector, changes)`, `deleteMany(selector)` | Change or delete the monitors a selector names: `{ ids }` or `{ filter: { status, name, metadata } }` |
| `deliveries(id, { after, before, order, limit })` | The deliveries of the last 10 days after `after`, oldest first; with `order: "desc"`, newest first, before `before` |
| `deliveryPage(id, deliveryId, cursor)` | The next results of one delivery |

Every call also takes `signal`, `timeoutMs`, `maxRetries` and `headers`. Reads,
and `create()` and `createMany()`, are retried like a search: the creates send
an `Idempotency-Key` (yours, or a new one per call), so their retries cannot
make a second monitor. Every other call, deletes included, is retried only when
rate limited (429).

A `LiveDelivery` has `id` (`dlv_` and a number), `deliveredAt`, `results`,
`truncated`, `nextCursor` and `nextUrl` (the rest of its results),
`webhookStatus` and `usage` (what it was billed). A `LiveResult` has `url`,
`title`, `snippet`, `publishedAt`, `matchedAt`, `importance` and `duplicates`
(other reports of the same news item).

### Legacy v1 monitors

`client.monitorsV1` is the v1 Monitors API (`/v1/monitors`, topic and page
monitors). It is deprecated and will be removed on 9 March 2027: move to
`client.monitors`. `Monitor`, `Monitors`, `MonitorResult`, `MonitorDelivery`,
`MonitorList` and `DeliveryList` are the v1 types and are marked
`@deprecated`. The v2 client returns `LiveMonitor`, `LiveDelivery` and
`LiveResult`.

### Verify webhooks

Deliveries are signed as [Standard Webhooks](https://www.standardwebhooks.com).
Verify the raw body before trusting it:

```ts
import { verifyWebhook, WebhookVerificationError } from "keenable";

try {
  const event = await verifyWebhook(rawBody, request.headers, secret);
  if (event.type === "monitor.delivered") {
    for (const result of event.data.delivery?.results ?? []) console.log(result.title, result.url);
  }
} catch (error) {
  if (error instanceof WebhookVerificationError) return new Response(null, { status: 400 });
  throw error;
}
```

The events are `monitor.delivered`, `monitor.created`, `monitor.updated`,
`monitor.deleted`, `monitor.restored`, `monitor.paused` and `monitor.resumed`;
all but `monitor.delivered` carry the whole monitor in `event.data.monitor`.
`verifyWebhook` is async (it uses Web Crypto), checks the HMAC-SHA256
signature in constant time and refuses a timestamp more than 5 minutes from
now (`{ toleranceSeconds }` changes it). Drop repeats by `event.id`, which
stays the same across retries.

## Errors

All errors extend `KeenableError`:

| Error | When |
|---|---|
| `KeenableRateLimitError` | HTTP 429. Set `KEENABLE_API_KEY` to lift the keyless cap |
| `KeenableAuthError` | HTTP 401/403, the key was rejected |
| `KeenableInsufficientCreditsError` (alias `KeenableCreditsError`) | HTTP 402, no credits left; retrying will not help until `renewsAt` or a top-up. Also the API key's own spend limit (`spendLimit`) |
| `KeenableAPIError` | Any other non-2xx response; carries `statusCode` |
| `KeenableConnectionError` | The API could not be reached |
| `KeenableTimeoutError` | A `KeenableConnectionError`: the API did not answer within `timeoutMs` |
| `KeenableInvalidRequestError` | Bad arguments; no request was sent. `code` is `"invalid_request"` and `param` names the argument at fault as the API spells it (`"query"`, `"url"`, `"max_retries"`, ...), or is `undefined` |

## Handling errors

The SDK already retries what can be retried (see
[Retries and timeouts](#retries-and-timeouts)), so an error that reaches you is
final for this call. Every `KeenableAPIError` carries what the API says about
the failure. Branch on `code`, not on the message. Each field is `undefined`
when the API did not send it.

```ts
import { Keenable, KeenableAPIError, KeenableRateLimitError } from "keenable";

const keenable = new Keenable();
try {
  const results = await keenable.search("wafer scale engine");
} catch (err) {
  if (err instanceof KeenableRateLimitError) {
    // Reaches you when the wait is over a minute (e.g. the keyless hourly
    // cap) or the retries ran out. A fetched site's own 429 (code
    // "target_rate_limited") is not your Keenable limit and is never retried.
    console.log(`rate limited, retry in ${err.retryAfterSeconds}s:`, err.fix);
  } else if (err instanceof KeenableAPIError) {
    console.log(err.code, err.fix, err.requestId);
  } else {
    throw err;
  }
}
```

| Field | Meaning |
|---|---|
| `code` | Stable reason, e.g. `rate_limit_per_second`, `insufficient_credits`, `target_blocked` |
| `type` | The category (`KeenableErrorType`): `invalid_request_error`, `authentication_error`, `permission_error`, `billing_error`, `rate_limit_error`, `target_error` (the page being fetched failed, not Keenable) or `api_error`; derived from the status when an older API leaves it out |
| `fix` | One sentence on what to do next |
| `retryable` | Whether the same request can succeed later |
| `retryAfterSeconds` | Seconds to wait (body, else the `Retry-After` header) |
| `requestId` | Quote it when reporting a problem |
| `param` | The parameter a 400 is about |
| `value`, `reason` | What a 400 rejected, when it names the value (usually the entry; for a size cap the count or a truncated entry), and why |
| `limit` | On a 429: `{ scope, window, max, resetsAt }` |
| `renewsAt` | On a 402: when your free allowance renews (ISO 8601), if the API sent it |
| `spendLimit` | On a 402 with code `api_key_spend_limit_reached`: `{ amountUsd, period, resetsAt }`, the limit set on this API key |
| `docsUrl` | The code's entry in the error reference, e.g. `https://docs.keenable.ai/errors#rate-limit-per-second`; not in the message |

When the API sends `fix`, the error message ends with it, then with
`(code: <code>)` and `(request_id: <id>)`, as in the Go and Python SDKs. A 402
is a `KeenableInsufficientCreditsError` whose message is the SDK's own: the
SDK does not expose billing or checkout links, and it cannot pay an x402
payment offer, so set `KEENABLE_API_KEY` instead. When the API says when your
free allowance renews, the message names that time and `renewsAt` holds it, so an
agent can wait instead of giving up. The SDK does not wait for the renewal itself. A 402 with the code `api_key_spend_limit_reached`
is different: only this API key is stopped, and other keys keep working. Its message is the API's own, with
the fix, and `spendLimit` holds the limit and when it resets. A 403
with type `target_error` (e.g. code `target_blocked`, the fetched site refused
us) is a plain `KeenableAPIError`, not a `KeenableAuthError`.

## Retries and timeouts

Failed requests are retried twice by default. Connection errors, timeouts, 408,
429 and 5xx are retried, unless the API marks the error `retryable: false`
(credits, bad parameters and blocked pages never are). Two kinds of error are
never retried even when marked retryable: a target error other than
`target_timeout` (the API has already tried the site; a site that is down or
answered 429 gains nothing from more reads) and a `payment_*` error. The error
keeps the API's `retryable`, so you can still try again later. The SDK waits the API's
`Retry-After` when it sent one, else backs off exponentially from 0.5 s to 8 s
with jitter. A `Retry-After` over 60 s, such as the keyless hourly cap, is not
waited out: the error is thrown at once so your code decides.

With an API key, `fetch()` is retried only on a 429 (rate limited). After a
timeout, a lost connection or a 5xx, a page may already have been read and
billed, and sending the call again would bill it again, so the error is thrown
at once. Without a key nothing is billed, and `fetch()` is retried like a
search.

`timeoutMs` (default 30000) is the deadline for each attempt. A timed-out
request throws `KeenableTimeoutError`, a subclass of `KeenableConnectionError`.
Aborting your `signal` also cancels a pending retry.

```ts
const keenable = new Keenable({
  maxRetries: 4,
  timeoutMs: 10_000,
  defaultHeaders: { "X-Team": "search" },
});
await keenable.search("wafer scale engine", { maxRetries: 0 }); // no retries for this call
await keenable.fetch(["https://example.com"], { timeoutMs: 60_000, headers: { "X-Trace": "abc" } });
```

Every call takes `signal`, `timeoutMs`, `maxRetries` and `headers`, which
override the client's settings for that call. Results carry `requestId` (quote
it when reporting a problem). A search or fetch response also has its own
`id`, such as `srh_pawn-sip-vector-sad-agua-bower-low-kou` (`fch_` for a
fetch), and each result or page has `id`, the response id, a dot and its
position from 1 among what the API was sent
(`srh_pawn-sip-vector-sad-agua-bower-low-kou.1`); it is a different value from
`requestId`. A URL refused locally in a batch is not sent and has no `id`, so
a page's suffix can differ from its index in `results`: use `page.id` rather
than building one from the index. A search response's `warnings` lists what the
request should change, such as a deprecated parameter it used; it is empty
otherwise. Redirects are never followed, so the API key
cannot leak to another host.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `KEENABLE_API_KEY` | unset | Your API key. Unset means keyless. It gives your organization its own rate limit, and Monitors need it. Create one at [app.keenable.ai/console/api-keys](https://app.keenable.ai/console/api-keys) |
| `KEENABLE_API_URL` | `https://api.keenable.ai` | Override the API base URL |

Both can also be passed to the constructor as `apiKey` and `baseUrl`, alongside
`timeoutMs`, `maxRetries`, `defaultHeaders`, a custom `fetch` (e.g. for a
proxy), and `clientSource`. Building an integration on
top of this SDK? Set `clientSource: "Your Integration"` so your traffic is
attributed to you rather than to the bare SDK.

A custom `fetch` must honour `redirect: "manual"`, which the SDK passes on
every request so the API key never follows a redirect. If yours follows one
anyway, the SDK throws a `KeenableRedirectError` that tells you to rotate the
key, since it may already have been sent to the redirect's target.

## API reference

The API reference is generated from the TSDoc comments with
[TypeDoc](https://typedoc.org). The [TypeScript SDK guide](https://docs.keenable.ai/sdks/typescript)
is the published documentation. To build the reference locally (from `typescript/`):

```bash
npm run docs
```

It lands in `api-docs/`.
## Community

Questions, feedback and news: join the [Keenable Discord](https://discord.gg/be3QybVZ2P)
and follow [@KeenableAI on X](https://x.com/KeenableAI). Report SDK bugs in the
[issue tracker](https://github.com/keenableai/keenable-sdk/issues).

## License

MIT
