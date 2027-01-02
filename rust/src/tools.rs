//! Tool definitions in the OpenAI-compatible, Anthropic Messages and Gemini
//! Interactions shapes, and a runner for the calls a model makes.

use std::fmt;
use std::sync::Arc;

use serde::Serialize;
use serde_json::{json, Map, Value};

use crate::client::{
    is_dollars, is_iso_time, key_spend_limit_message, Client, FetchOptions, RequestOptions,
    KEY_SPEND_LIMIT,
};
use crate::error::{codes, ApiError, Error, Result};
use crate::guard::{fetch_target_refusal, is_malformed_fetch_string};
use crate::json;
use crate::models::{ContextOptions, FetchError, Page, DEFAULT_CONTEXT_MAX_CHARS};
use crate::retry::{is_retryable, never_retried};

/// An OpenAI-compatible function tool. Serialize [`tools`] straight into a
/// chat completion request that speaks that schema.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[non_exhaustive]
pub struct ToolDefinition {
    /// Always "function".
    #[serde(rename = "type")]
    pub kind: String,
    /// The function the model may call.
    pub function: ToolFunction,
}

/// The function half of a [`ToolDefinition`].
#[derive(Debug, Clone, PartialEq, Serialize)]
#[non_exhaustive]
pub struct ToolFunction {
    /// `keenable_search` or `keenable_fetch`.
    pub name: String,
    /// What the tool does, for the model.
    pub description: String,
    /// The arguments, as JSON Schema.
    pub parameters: Value,
}

/// The name of the search tool.
pub const SEARCH_TOOL_NAME: &str = "keenable_search";
/// The name of the fetch tool.
pub const FETCH_TOOL_NAME: &str = "keenable_fetch";

/// The search filters a model may set, with their JSON type, description and
/// the values the schema offers (empty for any). They are both the tool
/// schema's properties and the allow-list `run_tool_call` reads.
const TOOL_FILTERS: [(&str, &str, &str, &[&str]); 6] = [
    (
        "site",
        "string",
        "Optional. Restrict results to one domain, e.g. 'arxiv.org'.",
        &[],
    ),
    (
        "exclude_domains",
        "array",
        "Optional. Never return results from these hosts or their subdomains, e.g. 'pinterest.com'. Hosts only, no paths or wildcards. Up to 1,000.",
        &[],
    ),
    (
        "published_after",
        "string",
        "Optional. Only pages published on or after this date (YYYY-MM-DD).",
        &[],
    ),
    (
        "objective",
        "string",
        "Strongly encouraged: always fill this in. Write 2-3 natural sentences, with no field labels and no line breaks, that cover: the facts, figures, dates or names a useful page would state (only ones you actually know; never guess); task context the query does not state (who, where, when, eligibility, date window); which kinds of sources count or must be excluded; what is already established from earlier steps; and what is still unknown. Do not paste the conversation. At most 1,000 characters.",
        &[],
    ),
    (
        "disable_cards",
        "boolean",
        "Optional. true returns ordinary web pages in place of Keenable's cards (results Keenable writes for prices, exchange rates or company facts, whose URLs expire after one day). Default false.",
        &[],
    ),
    (
        "moderation",
        "string",
        "Filter unsafe results: 'moderate' or 'strict'. Leave it out for no moderation. Not supported for a URL query unless exclude_domains is set.",
        &["moderate", "strict"],
    ),
];

/// The `keenable_search` function definition.
pub fn search_tool() -> ToolDefinition {
    let mut props = Map::new();
    props.insert(
        "query".into(),
        json!({
            "type": "string",
            "description": "What to look for, described in natural language rather than keywords.",
        }),
    );
    for (name, kind, description, values) in TOOL_FILTERS {
        let mut prop = json!({"type": kind, "description": description});
        if kind == "array" {
            prop["items"] = json!({"type": "string"});
        }
        if !values.is_empty() {
            prop["enum"] = json!(values);
        }
        props.insert(name.into(), prop);
    }
    ToolDefinition {
        kind: "function".into(),
        function: ToolFunction {
            name: SEARCH_TOOL_NAME.into(),
            description: "Search the web for current information. Returns ranked pages with \
                their title, URL and extracted page text. Use this whenever the answer depends \
                on recent events or facts you are unsure about."
                .into(),
            parameters: json!({
                "type": "object",
                "properties": props,
                "required": ["query"],
            }),
        },
    }
}

/// The `keenable_fetch` function definition. It requires `urls`.
pub fn fetch_tool() -> ToolDefinition {
    ToolDefinition {
        kind: "function".into(),
        function: ToolFunction {
            name: FETCH_TOOL_NAME.into(),
            description: "Fetch up to 20 web pages and return each one's main content as \
                markdown. Use after keenable_search when a search snippet is not enough. Add a \
                prompt to get back only the part you need from long pages."
                .into(),
            parameters: json!({
                "type": "object",
                "properties": {
                    "urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 20,
                        "description": "The URLs of the pages to read, 1 to 20.",
                    },
                    "max_chars": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "The most characters of content to return for each page.",
                    },
                    "prompt": {
                        "type": "string",
                        "description": "An instruction applied to every page; each page's content \
                            is then only the answer to it. Use it to get one detail from long pages.",
                    },
                    "max_age_hours": {
                        "type": "number",
                        "minimum": -1,
                        "maximum": 720,
                        "description": "How old Keenable's stored copy may be, in hours; an older \
                            copy is read again from the source. 0 reads every page live. -1 reads \
                            only the stored copy, never the live page; other negative values are \
                            refused.",
                    },
                },
                "required": ["urls"],
            }),
        },
    }
}

/// `keenable_search` and `keenable_fetch`, in that order.
pub fn tools() -> Vec<ToolDefinition> {
    vec![search_tool(), fetch_tool()]
}

/// A tool in the Anthropic Messages API shape: the schema goes under
/// `input_schema`.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[non_exhaustive]
pub struct AnthropicToolDefinition {
    /// `keenable_search` or `keenable_fetch`.
    pub name: String,
    /// What the tool does, for the model.
    pub description: String,
    /// The arguments, as JSON Schema.
    pub input_schema: Value,
}

/// A function tool in the Gemini Interactions API shape: flat, with `type`
/// "function". For `generateContent`, send `name`, `description` and
/// `parameters` as a function declaration, the last as
/// `parametersJsonSchema`.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[non_exhaustive]
pub struct GeminiToolDefinition {
    /// Always "function".
    #[serde(rename = "type")]
    pub kind: String,
    /// `keenable_search` or `keenable_fetch`.
    pub name: String,
    /// What the tool does, for the model.
    pub description: String,
    /// The arguments, as JSON Schema.
    pub parameters: Value,
}

/// [`tools`] in the Anthropic Messages API shape. Pass each `tool_use`
/// block's `name` and `input` to [`run_tool_call`].
pub fn anthropic_tools() -> Vec<AnthropicToolDefinition> {
    tools()
        .into_iter()
        .map(|t| AnthropicToolDefinition {
            name: t.function.name,
            description: t.function.description,
            input_schema: t.function.parameters,
        })
        .collect()
}

/// [`tools`] in the Gemini Interactions API shape. Pass each `function_call`
/// step's `name` and `arguments` to [`run_tool_call`].
pub fn gemini_tools() -> Vec<GeminiToolDefinition> {
    tools()
        .into_iter()
        .map(|t| GeminiToolDefinition {
            kind: "function".into(),
            name: t.function.name,
            description: t.function.description,
            parameters: t.function.parameters,
        })
        .collect()
}

/// The arguments of a tool call: the JSON text a model sent, or an object
/// already parsed.
pub trait ToolArguments {
    /// The arguments as a JSON object, or an invalid-request error.
    fn into_arguments(self) -> Result<Map<String, Value>>;
}

fn not_an_object(text: &str) -> Error {
    Error::invalid(format!(
        "tool call arguments must be a JSON object, got {text:?}. Pass an object, not an array or a scalar."
    ))
}

impl ToolArguments for &str {
    fn into_arguments(self) -> Result<Map<String, Value>> {
        let text = if self.is_empty() { "{}" } else { self };
        match json::parse(text.as_bytes()) {
            Some(Value::Object(obj)) => Ok(obj),
            Some(_) => Err(not_an_object(text)),
            None => Err(Error::invalid(format!(
                "tool call arguments are not valid JSON: {text:?}. Pass a JSON object such as {{\"query\":\"...\"}}."
            ))),
        }
    }
}

impl ToolArguments for &String {
    fn into_arguments(self) -> Result<Map<String, Value>> {
        self.as_str().into_arguments()
    }
}

impl ToolArguments for String {
    fn into_arguments(self) -> Result<Map<String, Value>> {
        self.as_str().into_arguments()
    }
}

impl ToolArguments for Map<String, Value> {
    fn into_arguments(self) -> Result<Map<String, Value>> {
        Ok(self)
    }
}

impl ToolArguments for Value {
    fn into_arguments(self) -> Result<Map<String, Value>> {
        match self {
            Value::Object(obj) => Ok(obj),
            // null is not an object, as the JSON text "null" is not.
            other => Err(not_an_object(&other.to_string())),
        }
    }
}

impl ToolArguments for &Value {
    fn into_arguments(self) -> Result<Map<String, Value>> {
        self.clone().into_arguments()
    }
}

fn require_string<'a>(v: Option<&'a Value>, message: &str) -> Result<&'a str> {
    match v {
        Some(Value::String(s)) if !s.trim().is_empty() => Ok(s),
        _ => Err(Error::invalid(message)),
    }
}

/// The search body filters a model's arguments set, from the tool-exposed
/// filters only. A list filter is sent as the model gave it, a lone string
/// wrapped, so the API judges a malformed one; null and "" are unset.
fn tool_filters(args: &Map<String, Value>) -> Result<Map<String, Value>> {
    let mut payload = Map::new();
    for (name, kind, _, values) in TOOL_FILTERS {
        let Some(v) = args.get(name) else { continue };
        if !values.is_empty() && !matches!(v, Value::Null | Value::String(_)) {
            let choices: Vec<String> = values.iter().map(|v| format!("\"{v}\"")).collect();
            return Err(Error::invalid(format!(
                "{name} must be {}. Pass a JSON string, or leave it out.",
                choices.join(" or ")
            ))
            .with_param(name));
        }
        match (kind, v) {
            (_, Value::Null) => {}
            ("array", Value::String(s)) if s.is_empty() => {}
            ("array", Value::String(s)) => {
                payload.insert(name.into(), json!([s]));
            }
            ("array", other) => {
                payload.insert(name.into(), other.clone());
            }
            ("boolean", Value::Bool(true)) => {
                payload.insert(name.into(), Value::Bool(true));
            }
            ("boolean", Value::Bool(false)) => {}
            ("boolean", Value::String(s)) if s.is_empty() => {}
            ("boolean", _) => {
                return Err(Error::invalid(format!(
                    "{name} must be true or false. Pass a JSON boolean."
                ))
                .with_param(name))
            }
            (_, Value::String(s)) if !s.is_empty() => {
                payload.insert(name.into(), Value::String(s.clone()));
            }
            _ => {}
        }
    }
    Ok(payload)
}

/// Whitespace as JavaScript's `\s` matches it, which the API's URL check
/// uses. Not `char::is_whitespace`: that also takes U+0085, so a query the
/// API fetches could pass for a phrase.
fn js_space(c: char) -> bool {
    matches!(
        c,
        '\t' | '\n' | '\u{0B}' | '\u{0C}' | '\r' | ' ' | '\u{A0}' | '\u{1680}' | '\u{2000}'
            ..='\u{200A}'
                | '\u{2028}'
                | '\u{2029}'
                | '\u{202F}'
                | '\u{205F}'
                | '\u{3000}'
                | '\u{FEFF}'
    )
}

/// Strips `prefix` from the start of `s`, in any ASCII case.
fn strip_prefix_ci<'a>(s: &'a str, prefix: &str) -> Option<&'a str> {
    let head = s.get(..prefix.len())?;
    head.eq_ignore_ascii_case(prefix)
        .then(|| &s[prefix.len()..])
}

/// The URL the API would fetch for a `keenable_search` query, or `None` when
/// it would search: a query that is a single URL is fetched unless
/// `exclude_domains` is set. Wider than the API's own check, which parses the
/// URL, so a query it would fetch is never missed.
fn fetched_query_url(query: &str, filters: &Map<String, Value>) -> Option<String> {
    if let Some(Value::Array(domains)) = filters.get("exclude_domains") {
        if !domains.is_empty() {
            return None;
        }
    }
    let candidate = query.trim_matches(js_space);
    if candidate.contains(js_space) || !candidate.contains('.') {
        return None;
    }
    let candidate = strip_prefix_ci(candidate, "site:").unwrap_or(candidate);
    let rest =
        strip_prefix_ci(candidate, "https://").or_else(|| strip_prefix_ci(candidate, "http://"));
    let has_scheme = rest.is_some();
    let rest = rest.unwrap_or(candidate);
    if !has_scheme {
        let before_query = rest.split(['?', '#']).next().unwrap_or("");
        if !before_query.contains(['/', '\\']) {
            return None;
        }
    }
    let host = rest.split(['/', '\\', '?', '#']).next().unwrap_or("");
    // The API percent-decodes the host and maps Unicode dots to '.', so any
    // '%' or non-ASCII character may stand for one.
    let has_dot = host.contains(['.', '%']) || !host.is_ascii();
    if !has_dot {
        return None;
    }
    Some(if has_scheme {
        candidate.to_string()
    } else {
        format!("https://{candidate}")
    })
}

/// Whether a derived URL's host (after the scheme, up to the first `/`, `\`,
/// `?` or `#`) has a `%`: URL parsers decode it differently, so such a query
/// is refused rather than asked about.
fn percent_in_host(url: &str) -> bool {
    let rest = url.split_once("://").map_or(url, |(_, rest)| rest);
    rest.split(['/', '\\', '?', '#'])
        .next()
        .unwrap_or("")
        .contains('%')
}

/// The `urls` a model sent: 1 to 20 non-blank strings.
fn tool_fetch_urls(args: &Map<String, Value>) -> Result<Vec<&str>> {
    const BAD: &str = "keenable_fetch needs 'urls': a list of 1 to 20 URLs.";
    let raw = args.get("urls");
    match raw {
        Some(Value::String(_)) => Ok(vec![
            require_string(raw, BAD).map_err(|e| e.with_param("urls"))?
        ]),
        Some(Value::Array(list)) if !list.is_empty() => list
            .iter()
            .map(|v| require_string(Some(v), BAD).map_err(|e| e.with_param("urls")))
            .collect(),
        _ => Err(Error::invalid(BAD).with_param("urls")),
    }
}

/// `max_chars`, `prompt` and `max_age_hours`; null and "" are unset.
fn tool_fetch_options(args: &Map<String, Value>) -> Result<FetchOptions> {
    let unset = |v: Option<&Value>| matches!(v, None | Some(Value::Null)) || v == Some(&json!(""));
    let mut opts = FetchOptions::default();
    match args.get("max_chars") {
        Some(Value::Number(n)) if n.as_u64().is_some_and(|n| n >= 1) => {
            let n = n.as_u64().unwrap_or_default();
            opts.max_chars = Some(u32::try_from(n).unwrap_or(u32::MAX));
        }
        v if unset(v) => {}
        _ => {
            return Err(
                Error::invalid("max_chars must be a positive integer. Pass a JSON number.")
                    .with_param("max_chars"),
            )
        }
    }
    match args.get("prompt") {
        Some(Value::String(s)) if !s.is_empty() => opts.prompt = Some(s.clone()),
        v if unset(v) => {}
        _ => return Err(Error::invalid("prompt must be a string.").with_param("prompt")),
    }
    match args.get("max_age_hours") {
        Some(Value::Number(n)) => opts.max_age_hours = n.as_f64(),
        v if unset(v) => {}
        _ => {
            return Err(Error::invalid(
                "max_age_hours must be a number of hours. Pass a JSON number.",
            )
            .with_param("max_age_hours"))
        }
    }
    Ok(opts)
}

/// A refused target is in the tool's `urls`, not fetch's `url`.
fn urls_param(e: Error) -> Error {
    let refused = matches!(&e, Error::InvalidRequest(inv) if inv.param.as_deref() == Some("url"));
    if refused {
        e.with_param("urls")
    } else {
        e
    }
}

/// The error for a fetch whose every page failed: the first page's error,
/// with the API's own `message` as the body. Its type, when the page sent
/// none, comes from its status and code as for an HTTP error, and a 402 gets
/// the SDK's own message, since the API's links to billing or checkout pages.
fn page_error(e: FetchError, request_id: Option<String>) -> Error {
    let payment = e.status == 402 && e.code.as_deref() != Some(KEY_SPEND_LIMIT);
    let msg = if payment {
        crate::client::payment_message(&Map::new(), e.code.as_deref(), None)
    } else {
        [e.message.as_deref(), Some(e.error.as_str())]
            .into_iter()
            .flatten()
            .find(|m| !m.trim().is_empty())
            .map_or_else(
                || match e.code.as_deref() {
                    Some(KEY_SPEND_LIMIT) if e.status == 402 => key_spend_limit_message(None, None),
                    _ => String::new(),
                },
                str::to_owned,
            )
    };
    let mut err = ApiError::plain(e.status, msg, request_id);
    err.body = if payment { None } else { e.message };
    err.error_type = e
        .error_type
        .filter(|t| !t.is_empty())
        .unwrap_or_else(|| crate::client::derive_type(e.status, e.code.as_deref()).to_string());
    err.code = e.code;
    err.error = Some(e.error);
    err.fix = e.fix;
    err.retryable = e.retryable;
    err.spend_limit = e.spend_limit;
    err.docs_url = crate::error::docs_url_for(None, err.code.as_deref());
    Error::Api(Box::new(err))
}

/// What a failed block says about one URL.
struct Failure<'a> {
    message: &'a str,
    status: Option<u16>,
    code: Option<&'a str>,
    retryable: Option<bool>,
    fix: Option<&'a str>,
}

/// A URL the host's URL policy refused.
const MISSING: Failure<'static> = Failure {
    message: "the Keenable API returned no result for the URL",
    status: None,
    code: None,
    retryable: None,
    fix: None,
};

const REFUSED: Failure<'static> = Failure {
    message: "the host's URL policy does not allow this URL",
    status: None,
    code: Some("url_not_allowed"),
    retryable: Some(false),
    fix: None,
};

/// `[n] <url> - failed: <message> (status, code, retryable) Fix: <fix>`, with
/// only the parts that are set.
fn failed_block(n: usize, url: &str, f: &Failure<'_>) -> String {
    let mut parts = Vec::new();
    if let Some(status) = f.status {
        parts.push(format!("status: {status}"));
    }
    if let Some(code) = f.code.filter(|c| !c.is_empty()) {
        parts.push(format!("code: {code}"));
    }
    if let Some(retryable) = f.retryable {
        parts.push(format!("retryable: {retryable}"));
    }
    let mut block = format!("[{n}] {url} - failed: {}", f.message);
    if !parts.is_empty() {
        block.push_str(&format!(" ({})", parts.join(", ")));
    }
    if let Some(fix) = f.fix.filter(|f| !f.is_empty()) {
        block.push_str(&format!(" Fix: {fix}"));
    }
    block
}

fn page_failure(e: &FetchError) -> Failure<'_> {
    let message = e
        .message
        .as_deref()
        .filter(|m| !m.is_empty())
        .unwrap_or(&e.error);
    Failure {
        message: if message.is_empty() {
            "the page could not be read"
        } else {
            message
        },
        // 0 is a page error with no status.
        status: (e.status != 0).then_some(e.status),
        code: e.code.as_deref(),
        retryable: e.retryable,
        fix: e.fix.as_deref(),
    }
}

/// One URL of a `keenable_fetch` call and what became of it.
enum Fetched {
    /// The host's URL policy refused it; it was not sent.
    Refused,
    /// Sent, but the API returned no result for it.
    Missing,
    /// The API's result, which may be a failed page.
    Page(Box<Page>),
}

/// One page or none for each URL sent, by its position in the API's
/// `results`. fetch() leaves out an entry that is not an object, so when the
/// raw list holds one, pages are matched to the raw list's objects, and a
/// later page never moves into an earlier URL's slot.
fn sent_slots(pages: Vec<Page>, raw: &Map<String, Value>, sent: usize) -> Vec<Option<Page>> {
    let mut pages = pages.into_iter();
    match raw.get("results") {
        // Only the API's own list can hold an entry that is not an object, so
        // the page count alone can't tell: an extra entry would hide a missing one.
        Some(Value::Array(items)) if items.iter().any(|item| !item.is_object()) => (0..sent)
            .map(|i| {
                items
                    .get(i)
                    .filter(|item| item.is_object())
                    .and_then(|_| pages.next())
            })
            .collect(),
        _ => (0..sent).map(|_| pages.next()).collect(),
    }
}

/// Each page as a numbered, citable block and a failed or refused URL as an
/// error block; an error only when no URL could be read.
fn pages_context(
    urls: &[&str],
    pages: Vec<Fetched>,
    max_chars: Option<u32>,
    request_id: Option<String>,
) -> Result<String> {
    let mut fetched = pages.iter().filter_map(|p| match p {
        Fetched::Page(page) => Some(page),
        _ => None,
    });
    let Some(first) = fetched.next() else {
        return Err(Error::Api(Box::new(ApiError::plain(
            200,
            "the Keenable API returned no result for the URL".into(),
            None,
        ))));
    };
    if first.error.is_some() && fetched.all(|p| p.error.is_some()) {
        return Err(page_error(
            first.error.clone().expect("checked above"),
            request_id,
        ));
    }
    // The API already cut each page to max_chars; leave room for its header.
    // Without max_chars, the default budget is split across the URLs.
    let opts = ContextOptions {
        max_chars: max_chars.map_or((DEFAULT_CONTEXT_MAX_CHARS / urls.len()).max(1_000), |n| {
            n as usize + 1_000
        }),
        ..ContextOptions::default()
    };
    let blocks: Vec<String> = urls
        .iter()
        .zip(&pages)
        .enumerate()
        .map(|(i, (url, fetched))| match fetched {
            Fetched::Refused => failed_block(i + 1, url, &REFUSED),
            Fetched::Missing => failed_block(i + 1, url, &MISSING),
            Fetched::Page(page) => match &page.error {
                Some(e) => failed_block(i + 1, &page.url, &page_failure(e)),
                None => {
                    let block = page.to_context_with(&opts);
                    format!("[{}]{}", i + 1, block.strip_prefix("[1]").unwrap_or(&block))
                }
            },
        })
        .collect();
    Ok(blocks.join("\n\n"))
}

/// A host's URL policy: `true` lets the URL be fetched.
type AllowUrl = Arc<dyn Fn(&str) -> bool + Send + Sync>;

/// Options for [`Client::run_tool_call_with`]: per-call transport settings
/// and the host's URL policy.
///
/// ```
/// let opts = keenable::ToolCallOptions::default()
///     .allow_url(|url| url.starts_with("https://docs.example.com/"));
/// # let _ = opts;
/// ```
#[derive(Clone, Default)]
#[non_exhaustive]
pub struct ToolCallOptions {
    /// The timeout, retry budget and headers of the search or fetch the call
    /// makes.
    pub request: RequestOptions,
    /// The host's URL policy, asked about each URL a `keenable_fetch` call
    /// names before anything is sent. A URL it refuses is not fetched and
    /// comes back to the model as a failed block with code `url_not_allowed`.
    /// It is also asked about a `keenable_search` query that is a single URL
    /// (with no `exclude_domains`), which the API fetches instead of
    /// searching; a refused one is an invalid-request error and nothing is
    /// sent. Such a URL first goes through the same check as `fetch()`, so a
    /// host that URL parsers read differently (a backslash or a `%` in it) or a
    /// private address is refused without asking the policy. `None` allows
    /// every URL.
    pub allow_url: Option<AllowUrl>,
}

impl ToolCallOptions {
    /// Sets the per-call transport settings.
    pub fn request(mut self, request: RequestOptions) -> Self {
        self.request = request;
        self
    }

    /// Sets the host's URL policy: return `false` to refuse a URL. Use it to
    /// keep a model that has private data in context from sending it out in a
    /// URL it fetches.
    pub fn allow_url(mut self, policy: impl Fn(&str) -> bool + Send + Sync + 'static) -> Self {
        self.allow_url = Some(Arc::new(policy));
        self
    }
}

impl fmt::Debug for ToolCallOptions {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("ToolCallOptions")
            .field("request", &self.request)
            .field("allow_url", &self.allow_url.as_ref().map(|_| "<fn>"))
            .finish()
    }
}

impl Client {
    /// Runs one tool call and returns the text for a `role: tool` message.
    ///
    /// `arguments` is the JSON text the model sent, or a parsed
    /// [`serde_json::Value`] or map: an OpenAI-compatible `function.arguments`
    /// string, an Anthropic `tool_use` block's `input`, or a Gemini function
    /// call's `arguments`, as they come. Anything that is not a JSON object is
    /// an invalid-request error. Both tools render the same numbered block, so a
    /// model can cite a fetched page the way it cites a search result. A URL
    /// that failed while others were read becomes an error block; if none was
    /// read, its error is returned. Hand a returned error back to the model
    /// with [`tool_error_result`].
    ///
    /// This is [`Client::run_tool_call_with`] with default options.
    pub async fn run_tool_call(&self, name: &str, arguments: impl ToolArguments) -> Result<String> {
        self.run_tool_call_with(name, arguments, &ToolCallOptions::default())
            .await
    }

    /// [`Client::run_tool_call`] with per-call transport settings and the
    /// host's URL policy.
    ///
    /// `opts.request` reaches the search or fetch the call makes. For
    /// `keenable_fetch`, `opts.allow_url` is asked about each URL before
    /// anything is sent: a refused URL is not sent, keeps its number and
    /// renders as a failed block with code `url_not_allowed`. When every URL
    /// is refused, nothing is sent and the call returns
    /// [`Error::InvalidRequest`]. For `keenable_search`, a query that is a
    /// single URL, which the API would fetch, is asked about the same way; a
    /// refused one returns [`Error::InvalidRequest`] with nothing sent.
    pub async fn run_tool_call_with(
        &self,
        name: &str,
        arguments: impl ToolArguments,
        opts: &ToolCallOptions,
    ) -> Result<String> {
        let args = arguments.into_arguments()?;
        match name {
            SEARCH_TOOL_NAME => {
                let query = require_string(
                    args.get("query"),
                    "keenable_search needs a 'query'. Pass a JSON object with a query string.",
                )
                .map_err(|e| e.with_param("query"))?;
                let filters = tool_filters(&args)?;
                if let Some(allow) = &opts.allow_url {
                    if let Some(url) = fetched_query_url(query, &filters) {
                        if percent_in_host(&url) || fetch_target_refusal(&url).is_err() {
                            return Err(Error::invalid(
                                "keenable_search: this URL query is not one the SDK would fetch; search with words instead",
                            )
                            .with_param("query"));
                        }
                        if !allow(&url) {
                            return Err(Error::invalid(
                                "keenable_search: the host's URL policy does not allow this URL; search with words instead",
                            )
                            .with_param("query"));
                        }
                    }
                }
                let resp = self
                    .search_payload(query, None, filters, &opts.request)
                    .await?;
                Ok(resp.to_context())
            }
            FETCH_TOOL_NAME => {
                let urls = tool_fetch_urls(&args)?;
                let mut fetch_opts = tool_fetch_options(&args)?;
                fetch_opts.request = opts.request.clone();
                if opts.allow_url.is_some() {
                    // Checked as fetch() would check the whole list, before
                    // the policy: a refused entry must not hide a mistake in
                    // the call, and the API only counts the URLs it is sent.
                    if let Some(e) = self.fetch_count_error(urls.len()) {
                        return Err(e);
                    }
                    if let Some(bad) = urls.iter().find(|u| is_malformed_fetch_string(u)) {
                        return Err(fetch_target_refusal(bad)
                            .err()
                            .map_or_else(
                                || {
                                    Error::invalid(format!(
                                        "fetch() needs an http(s) URL, got {bad:?}."
                                    ))
                                },
                                |r| r.error,
                            )
                            .with_param("urls"));
                    }
                }
                let allowed: Vec<bool> = urls
                    .iter()
                    .map(|url| opts.allow_url.as_ref().is_none_or(|allow| allow(url)))
                    .collect();
                let send: Vec<&str> = urls
                    .iter()
                    .zip(&allowed)
                    .filter_map(|(url, ok)| ok.then_some(*url))
                    .collect();
                if send.is_empty() {
                    return Err(Error::invalid(
                        "keenable_fetch: the host's URL policy does not allow any of these URLs. Fetch other URLs.",
                    )
                    .with_param("urls"));
                }
                let sent = send.len();
                let resp = self
                    .fetch_with(send, &fetch_opts)
                    .await
                    .map_err(urls_param)?;
                let slots = sent_slots(resp.results, &resp.raw, sent);
                let mut slots = slots.into_iter();
                let pages = allowed
                    .iter()
                    .map(|&ok| {
                        if !ok {
                            Fetched::Refused
                        } else {
                            slots
                                .next()
                                .flatten()
                                .map_or(Fetched::Missing, |page| Fetched::Page(Box::new(page)))
                        }
                    })
                    .collect();
                pages_context(&urls, pages, fetch_opts.max_chars, resp.request_id)
            }
            other => Err(Error::invalid(format!(
                "unknown Keenable tool: {other:?}. Use keenable_search or keenable_fetch."
            ))),
        }
    }
}

#[derive(Serialize)]
struct ToolSpendLimit<'a> {
    #[serde(skip_serializing_if = "Option::is_none")]
    amount_usd: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    period: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    resets_at: Option<&'a str>,
}

/// The JSON object [`tool_error_result`] renders, keys in this order.
#[derive(Serialize)]
struct ToolError<'a> {
    error: &'a str,
    message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    status: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")]
    retryable: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    retry_after_seconds: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    renews_at: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    spend_limit: Option<ToolSpendLimit<'a>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    fix: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    request_id: Option<&'a str>,
}

/// An amount [`is_dollars`] accepted, as the other SDKs write it: 50, not 50.0.
fn whole_number(n: f64) -> Value {
    if n.fract() == 0.0 {
        Value::from(n as u64)
    } else {
        Value::from(n)
    }
}

/// Renders an error from [`Client::run_tool_call`] as the tool result to send
/// back to the model, so it can retry, change its arguments or try another
/// source.
///
/// The result is a compact JSON object with `error` (a stable code: the API's
/// `code` or error type, `invalid_request`, `timeout`, `connection`, or
/// `tool_error` for anything else) and `message`, then, when set, `status`,
/// `retryable`, `retry_after_seconds`, `fix` and `request_id`. `retryable` is
/// whether sending the request again can succeed, after waiting
/// `retry_after_seconds` when it is set, however long (the client's
/// 60-second cap on waiting is about blocking the caller, not about whether
/// a retry helps). It is never true for a `payment_*` code or a target error
/// other than `target_timeout`; a failed page with no `type` gets one from
/// its status and code, as an HTTP error does. A 402, from the API or a
/// failed page, carries the SDK's own message and no `fix`, since the API's
/// text links to billing or checkout pages; `renews_at` says when the free
/// allowance renews, if the API sent it. A 402 for the API key's own spend
/// limit (`api_key_spend_limit_reached`) carries the API's message and `fix`,
/// and `spend_limit`, if the API sent it.
///
/// ```no_run
/// # async fn run(client: keenable::Client, name: &str, arguments: &str) {
/// let content = match client.run_tool_call(name, arguments).await {
///     Ok(text) => text,
///     Err(err) => keenable::tool_error_result(&err),
/// };
/// # let _ = content;
/// # }
/// ```
pub fn tool_error_result(error: &Error) -> String {
    let out = if let Some(api) = error.api_error() {
        let status = api.status_code;
        let code = api
            .code
            .as_deref()
            .filter(|c| !c.is_empty())
            .or_else(|| Some(api.error_type.as_str()).filter(|t| !t.is_empty()))
            .unwrap_or(codes::API);
        // A 402's own text links to billing or checkout pages, which the SDK
        // does not pass on: its message is the SDK's, and its fix is dropped.
        let payment = status == 402;
        let key_limit = payment && api.code.as_deref() == Some(KEY_SPEND_LIMIT);
        let api_text = key_limit || !payment;
        let message = if !api_text {
            api.message().to_string()
        } else {
            [api.body.as_deref(), api.error.as_deref()]
                .into_iter()
                .flatten()
                .map(str::trim)
                .find(|m| !m.is_empty())
                .unwrap_or(api.message())
                .to_string()
        };
        let retry_after_seconds = api.retry_after.map(|d| {
            if d.subsec_nanos() == 0 {
                Value::from(d.as_secs())
            } else {
                Value::from(d.as_secs_f64())
            }
        });
        ToolError {
            error: code,
            message,
            // 0 is a failed page whose error has no status.
            status: (status != 0).then_some(status),
            retryable: Some(is_retryable(error) && !never_retried(api)),
            retry_after_seconds,
            // A caller can change the field, so check the time here too.
            renews_at: api
                .renews_at
                .as_deref()
                .filter(|at| payment && is_iso_time(at)),
            spend_limit: api.spend_limit.as_ref().filter(|_| key_limit).map(|limit| {
                ToolSpendLimit {
                    amount_usd: limit.amount_usd.filter(is_dollars).map(whole_number),
                    period: limit.period.as_deref(),
                    resets_at: limit.resets_at.as_deref().filter(|at| is_iso_time(at)),
                }
            }),
            fix: api.fix.as_deref().filter(|f| api_text && !f.is_empty()),
            request_id: api.request_id.as_deref().filter(|r| !r.is_empty()),
        }
    } else {
        let (code, message, retryable) = match error {
            Error::InvalidRequest(e) => (codes::INVALID_REQUEST, e.msg.clone(), Some(false)),
            Error::Connection(e) => (
                if e.is_timeout() {
                    "timeout"
                } else {
                    codes::CONNECTION
                },
                e.msg.clone(),
                Some(is_retryable(error)),
            ),
            // Every API error was handled above.
            other => ("tool_error", other.to_string(), None),
        };
        ToolError {
            error: code,
            message,
            status: None,
            retryable,
            retry_after_seconds: None,
            renews_at: None,
            spend_limit: None,
            fix: None,
            request_id: None,
        }
    };
    serde_json::to_string(&out).expect("strings, numbers and bools always serialize")
}

/// Runs one tool call with `client`: the same as [`Client::run_tool_call`].
pub async fn run_tool_call(
    client: &Client,
    name: &str,
    arguments: impl ToolArguments,
) -> Result<String> {
    client.run_tool_call(name, arguments).await
}
