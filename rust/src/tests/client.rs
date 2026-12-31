//! The client against a local server: what it sends and what it returns.

use serde_json::{json, Value};

use super::server::{start, Reply, Script};
use super::*;
use crate::{Error, FetchOptions, RequestOptions, SearchOptions};

fn search_reply() -> Reply {
    Reply::new(
        200,
        r#"{"query":"q","mode":"pro","request_id":"r1","extra":1,"results":[{"title":"T","url":"https://e.com/","snippet":"S"}]}"#,
    )
}

#[tokio::test]
async fn a_keyed_search_sends_the_key_and_the_sdk_headers() {
    let server = start(Script::Replies(vec![search_reply()])).await;
    let resp = keyed(&server).search("q").await.unwrap();
    let seen = &server.requests()[0];
    assert_eq!(seen.method, "POST");
    assert_eq!(seen.path, "/v1/search");
    assert_eq!(seen.header("X-API-Key"), Some("k"));
    assert_eq!(seen.header("X-Keenable-Title"), Some("Keenable SDK"));
    assert_eq!(seen.header("Content-Type"), Some("application/json"));
    assert_eq!(seen.header("Accept"), Some("application/json"));
    assert_eq!(
        seen.header("User-Agent"),
        Some(format!("keenable-rust/{}", crate::VERSION).as_str())
    );
    assert_eq!(resp.request_id.as_deref(), Some("r1"));
    assert_eq!(resp.raw["extra"], json!(1));
    assert_eq!(resp.to_context(), "[1] T (https://e.com/)\nS");
    assert_eq!(resp.cited().len(), 1);
}

#[tokio::test]
async fn a_search_result_keeps_the_unmodified_object_in_raw() {
    let result = json!({
        "title": "T", "url": "https://e.com/", "snippet": "S",
        "description": "D", "score": 0.9,
    });
    let body = json!({ "results": [&result] }).to_string();
    let server = start(Script::Replies(vec![Reply::new(200, &body)])).await;
    let resp = keyed(&server).search("q").await.unwrap();
    assert_eq!(Value::Object(resp.results[0].raw.clone()), result);
}

#[tokio::test]
async fn a_keyless_client_calls_the_public_endpoints_without_a_key() {
    let server = start(Script::Replies(vec![
        search_reply(),
        Reply::new(200, r#"{"results":[{"content":"c"}]}"#),
    ]))
    .await;
    let client = Client::with_options(Options {
        api_key: Some(" ".into()),
        base_url: Some(server.base_url.clone()),
        client_source: Some("My Agent".into()),
        ..Default::default()
    })
    .unwrap();
    assert!(client.is_keyless());
    client.search("q").await.unwrap();
    let page = client.fetch(["https://example.com/a"]).await.unwrap();
    let seen = server.requests();
    assert_eq!(seen[0].path, "/v1/search/public");
    assert_eq!(seen[1].path, "/v1/fetch/public");
    assert!(seen.iter().all(|r| r.header("X-API-Key").is_none()));
    assert_eq!(seen[0].header("X-Keenable-Title"), Some("My Agent"));
    assert_eq!(page.results[0].url, "https://example.com/a");
}

#[tokio::test]
async fn call_headers_go_over_client_headers_and_never_set_the_key() {
    let server = start(Script::Replies(vec![search_reply()])).await;
    let client = Client::with_options(Options {
        api_key: Some("k".into()),
        base_url: Some(server.base_url.clone()),
        headers: [
            ("X-Gateway".to_string(), "client".to_string()),
            ("X-API-Key".into(), "nope".into()),
        ]
        .into(),
        ..Default::default()
    })
    .unwrap();
    let opts = SearchOptions {
        request: RequestOptions {
            headers: [("x-gateway".to_string(), "call".to_string())].into(),
            ..Default::default()
        },
        ..Default::default()
    };
    client.search_with("q", &opts).await.unwrap();
    let seen = &server.requests()[0];
    assert_eq!(seen.header("X-Gateway"), Some("call"));
    assert_eq!(seen.header("X-API-Key"), Some("k"));
}

#[tokio::test]
async fn a_redirect_is_not_followed() {
    let server = start(Script::Replies(vec![
        Reply::new(302, "").header("Location", "https://elsewhere.example/v1/search")
    ]))
    .await;
    let err = keyed(&server).search("q").await.unwrap_err();
    assert!(
        matches!(&err, Error::Connection(c) if c.is_redirect()),
        "{err:?}"
    );
    assert!(err.to_string().contains("https://elsewhere.example"));
    assert_eq!(server.count(), 1);
}

#[tokio::test]
async fn a_server_error_is_retried() {
    let server = start(Script::Replies(vec![Reply::new(503, "{}"), search_reply()])).await;
    let resp = keyed(&server).search("q").await.unwrap();
    assert_eq!(resp.results.len(), 1);
    assert_eq!(server.count(), 2);
    assert_eq!(crate::test_hooks::take_waits().len(), 1);
}

/// A page may have been read and billed although no answer arrived.
#[tokio::test]
async fn a_keyed_fetch_with_no_answer_is_not_sent_again() {
    let client = |key: &str| {
        Client::with_options(Options {
            api_key: Some(key.into()),
            base_url: Some("http://127.0.0.1:1".into()),
            ..Default::default()
        })
        .unwrap()
    };
    for (key, retries) in [("k", 0), ("", 2)] {
        crate::test_hooks::start_recording();
        let err = client(key).fetch(["https://e.com"]).await.unwrap_err();
        assert!(matches!(err, Error::Connection(_)), "{err:?}");
        assert_eq!(crate::test_hooks::take_waits().len(), retries, "{key:?}");
    }
}

#[tokio::test]
async fn an_unreachable_api_is_a_connection_error() {
    let client = Client::with_options(Options {
        api_key: Some("k".into()),
        base_url: Some("http://127.0.0.1:1".into()),
        max_retries: Some(0),
        ..Default::default()
    })
    .unwrap();
    let err = client.search("q").await.unwrap_err();
    assert!(
        matches!(&err, Error::Connection(c) if !c.is_timeout()),
        "{err:?}"
    );
    assert_eq!(err.sdk_code(), "connection");
    assert!(err.to_string().ends_with("(connection)"));
}

#[tokio::test]
async fn the_keyless_rate_limit_says_how_to_lift_it() {
    let server = start(Script::Replies(vec![Reply::new(
        429,
        r#"{"error":"Rate limit exceeded"}"#,
    )
    .header("Retry-After", "3600")
    .header("X-RateLimit-Limit", "100")
    .header("X-RateLimit-Remaining", "0")]))
    .await;
    let client = Client::with_options(Options {
        api_key: Some(String::new()),
        base_url: Some(server.base_url.clone()),
        ..Default::default()
    })
    .unwrap();
    let err = client.search("q").await.unwrap_err();
    let Error::RateLimit(rate) = &err else {
        panic!("{err:?}")
    };
    assert_eq!(rate.header_limit, Some(100));
    assert_eq!(rate.header_remaining, Some(0));
    assert_eq!(rate.status_code, 429);
    assert!(err.to_string().contains("Set KEENABLE_API_KEY"), "{err}");
    // An hour is not waited out.
    assert_eq!(server.count(), 1);
}

#[tokio::test]
async fn the_environment_supplies_the_key_and_base_url() {
    let server = start(Script::Replies(vec![search_reply()])).await;
    // Every other test passes both explicitly, so this cannot leak into them.
    std::env::set_var("KEENABLE_API_KEY", " env-key ");
    std::env::set_var("KEENABLE_API_URL", format!("{}/", server.base_url));
    let client = Client::new();
    std::env::remove_var("KEENABLE_API_KEY");
    std::env::remove_var("KEENABLE_API_URL");
    client.unwrap().search("q").await.unwrap();
    let seen = &server.requests()[0];
    assert_eq!(seen.header("X-API-Key"), Some("env-key"));
    assert_eq!(seen.path, "/v1/search");
}

#[test]
fn the_tool_definitions_match_the_other_sdks() {
    let tools = serde_json::to_value(crate::tools()).unwrap();
    assert_eq!(tools[0]["type"], "function");
    assert_eq!(tools[0]["function"]["name"], "keenable_search");
    assert_eq!(tools[1]["function"]["name"], "keenable_fetch");
    assert_eq!(
        tools[0]["function"]["parameters"]["required"],
        json!(["query"])
    );
    let props = tools[0]["function"]["parameters"]["properties"]
        .as_object()
        .unwrap();
    let mut names: Vec<&str> = props.keys().map(String::as_str).collect();
    names.sort_unstable();
    assert_eq!(
        names,
        [
            "disable_cards",
            "exclude_domains",
            "moderation",
            "objective",
            "published_after",
            "query",
            "site"
        ]
    );
    assert_eq!(props["exclude_domains"]["items"], json!({"type": "string"}));
    assert_eq!(props["disable_cards"]["type"], "boolean");
    assert_eq!(props["moderation"]["type"], "string");
    assert_eq!(props["moderation"]["enum"], json!(["moderate", "strict"]));
    assert!(props["moderation"]["description"]
        .as_str()
        .unwrap()
        .contains("no moderation"));
    let max_age = &tools[1]["function"]["parameters"]["properties"]["max_age_hours"];
    assert_eq!(max_age["minimum"], json!(-1));
    assert!(max_age["description"]
        .as_str()
        .unwrap()
        .contains("-1 reads only the stored copy"));
}

#[tokio::test]
async fn search_sends_moderation_only_when_set() {
    let server = start(Script::Replies(vec![search_reply(), search_reply()])).await;
    let client = keyed(&server);
    let opts = SearchOptions {
        mode: Some("realtime".into()),
        moderation: Some("strict".into()),
        ..Default::default()
    };
    client.search_with("q", &opts).await.unwrap();
    client.search("q").await.unwrap();
    let first: Value = serde_json::from_slice(&server.requests()[0].body).unwrap();
    assert_eq!(
        first,
        json!({"query": "q", "mode": "realtime", "moderation": "strict"})
    );
    let second: Value = serde_json::from_slice(&server.requests()[1].body).unwrap();
    assert!(second.get("moderation").is_none());
}

#[tokio::test]
async fn search_sends_no_mode_unless_set() {
    let server = start(Script::Replies(vec![
        search_reply(),
        search_reply(),
        search_reply(),
    ]))
    .await;
    let client = keyed(&server);
    client.search("q").await.unwrap();
    let empty = SearchOptions {
        mode: Some(String::new()),
        ..Default::default()
    };
    client.search_with("q", &empty).await.unwrap();
    let pro = SearchOptions {
        mode: Some("pro".into()),
        ..Default::default()
    };
    client.search_with("q", &pro).await.unwrap();
    let bodies: Vec<Value> = server
        .requests()
        .iter()
        .map(|r| serde_json::from_slice(&r.body).unwrap())
        .collect();
    assert_eq!(bodies[0], json!({"query": "q"}));
    assert_eq!(bodies[1], json!({"query": "q"}));
    assert_eq!(bodies[2], json!({"query": "q", "mode": "pro"}));
}

#[tokio::test]
async fn search_parses_warnings() {
    let server = start(Script::Replies(vec![
        Reply::new(
            200,
            r#"{"query":"q","results":[],"warnings":[{"code":"deprecated_parameter","path":"/safety_mode","message":"safety_mode is deprecated. Use moderation."}]}"#,
        ),
        search_reply(),
    ]))
    .await;
    let client = keyed(&server);
    let resp = client.search("q").await.unwrap();
    assert_eq!(resp.warnings.len(), 1);
    assert_eq!(resp.warnings[0].code, "deprecated_parameter");
    assert_eq!(resp.warnings[0].path, "/safety_mode");
    assert_eq!(
        resp.warnings[0].message,
        "safety_mode is deprecated. Use moderation."
    );
    assert!(client.search("q").await.unwrap().warnings.is_empty());
}

#[tokio::test]
async fn fetch_posts_the_urls_and_only_the_options_set() {
    let server = start(Script::Replies(vec![
        Reply::new(200, r#"{"results":[]}"#),
        Reply::new(200, r#"{"results":[]}"#),
    ]))
    .await;
    let opts = FetchOptions {
        max_chars: Some(500),
        prompt: Some("List the prices".into()),
        schema: Some(json!({"type": "object"})),
        links: Some(5),
        images: Some(2),
        max_age_hours: Some(0.0),
        ..Default::default()
    };
    let client = keyed(&server);
    client
        .fetch_with(["https://example.com"], &opts)
        .await
        .unwrap();
    let empty_prompt = FetchOptions {
        prompt: Some(String::new()),
        ..Default::default()
    };
    client
        .fetch_with(["https://example.com"], &empty_prompt)
        .await
        .unwrap();
    let seen = &server.requests()[0];
    assert_eq!(
        (seen.method.as_str(), seen.path.as_str()),
        ("POST", "/v1/fetch")
    );
    let body: Value = serde_json::from_slice(&seen.body).unwrap();
    assert_eq!(
        body,
        json!({
            "urls": ["https://example.com"],
            "content": {
                "max_chars": 500,
                "prompt": "List the prices",
                "schema": {"type": "object"},
                "links": 5,
                "images": 2,
            },
            "retrieval": {"max_age_hours": 0.0},
        })
    );
    let body: Value = serde_json::from_slice(&server.requests()[1].body).unwrap();
    assert_eq!(body, json!({"urls": ["https://example.com"]}));
}

#[tokio::test]
async fn fetch_parses_a_page_and_a_failed_url() {
    let server = start(Script::Replies(vec![Reply::new(
        200,
        r#"{"results":[{"url":"https://e.com/","title":"T","content":"Body"},{"url":"https://e.com/x","error":{"status":404,"error":"Not found","code":"page_not_found"}},{"url":"https://e.com/y","error":{"message":"gone"}}]}"#,
    )]))
    .await;
    let resp = keyed(&server)
        .fetch(["https://e.com/", "https://e.com/x", "https://e.com/y"])
        .await
        .unwrap();
    let (page, missing) = (&resp.results[0], &resp.results[1]);
    assert_eq!((page.title.as_str(), page.content.as_str()), ("T", "Body"));
    assert!(page.error.is_none());
    assert_eq!(missing.url, "https://e.com/x");
    let error = missing.error.as_ref().unwrap();
    assert_eq!(
        (error.status, error.code.as_deref()),
        (404, Some("page_not_found"))
    );
    let partial = resp.results[2].error.as_ref().unwrap();
    assert_eq!(
        (partial.status, partial.message.as_deref()),
        (0, Some("gone"))
    );
}

#[test]
fn the_anthropic_and_gemini_tools_are_the_tools_reshaped() {
    let tools = serde_json::to_value(crate::tools()).unwrap();
    let anthropic = serde_json::to_value(crate::anthropic_tools()).unwrap();
    let gemini = serde_json::to_value(crate::gemini_tools()).unwrap();
    let expect_anthropic: Vec<Value> = tools
        .as_array()
        .unwrap()
        .iter()
        .map(|t| {
            let f = &t["function"];
            json!({"name": f["name"], "description": f["description"], "input_schema": f["parameters"]})
        })
        .collect();
    let expect_gemini: Vec<Value> = tools
        .as_array()
        .unwrap()
        .iter()
        .map(|t| {
            let f = &t["function"];
            json!({"type": "function", "name": f["name"], "description": f["description"], "parameters": f["parameters"]})
        })
        .collect();
    assert_eq!(anthropic, json!(expect_anthropic));
    assert_eq!(gemini, json!(expect_gemini));
    assert_eq!(anthropic[0]["name"], "keenable_search");
    assert_eq!(gemini[1]["name"], "keenable_fetch");
}

#[tokio::test]
async fn anthropic_and_gemini_tool_calls_run_as_they_come() {
    let server = start(Script::Replies(vec![
        search_reply(),
        Reply::new(
            200,
            r#"{"results":[{"url":"https://e.com/","title":"T","content":"Body"}]}"#,
        ),
    ]))
    .await;
    let client = keyed(&server);
    // An Anthropic tool_use block's input and a Gemini function call's
    // arguments are decoded JSON objects.
    let tool_use = json!({"type": "tool_use", "id": "toolu_1", "name": "keenable_search",
        "input": {"query": "q", "site": "cerebras.ai"}});
    client
        .run_tool_call(tool_use["name"].as_str().unwrap(), &tool_use["input"])
        .await
        .unwrap();
    let sent: Value = serde_json::from_slice(&server.requests()[0].body).unwrap();
    assert_eq!(sent["site"], "cerebras.ai");
    let function_call = json!({"type": "function_call", "id": "c1", "name": "keenable_fetch",
        "arguments": {"urls": ["https://e.com/"]}});
    let text = client
        .run_tool_call(
            function_call["name"].as_str().unwrap(),
            &function_call["arguments"],
        )
        .await
        .unwrap();
    assert!(text.starts_with("[1] T (https://e.com/)"), "{text}");
}

#[tokio::test]
async fn a_fetch_tool_call_renders_the_page() {
    let server = start(Script::Replies(vec![Reply::new(
        200,
        r#"{"results":[{"url":"https://e.com/","title":"T","content":"Body","published_at":1714564800}]}"#,
    )]))
    .await;
    let text = keyed(&server)
        .run_tool_call("keenable_fetch", json!({"urls": ["https://e.com/"]}))
        .await
        .unwrap();
    assert_eq!(
        text,
        "[1] T (https://e.com/) - published 2024-05-01T12:00:00Z\nBody"
    );
}

#[tokio::test]
async fn a_fetch_tool_call_reads_several_urls_and_keeps_a_failed_one() {
    let server = start(Script::Replies(vec![Reply::new(
        200,
        r#"{"results":[{"url":"https://e.com/","title":"T","content":"Body"},{"url":"https://e.com/x","error":{"status":404,"error":"Not found"}}]}"#,
    )]))
    .await;
    let text = keyed(&server)
        .run_tool_call(
            "keenable_fetch",
            json!({"urls": ["https://e.com/", "https://e.com/x"], "max_chars": 500,
                   "prompt": "Who runs it?", "max_age_hours": 0}),
        )
        .await
        .unwrap();
    let body: Value = serde_json::from_slice(&server.requests()[0].body).unwrap();
    assert_eq!(
        body,
        json!({
            "urls": ["https://e.com/", "https://e.com/x"],
            "content": {"max_chars": 500, "prompt": "Who runs it?"},
            "retrieval": {"max_age_hours": 0.0},
        })
    );
    assert_eq!(
        text,
        "[1] T (https://e.com/)\nBody\n\n[2] https://e.com/x - failed: Not found (status: 404)"
    );
}

#[tokio::test]
async fn tool_call_options_reach_the_request() {
    let server = start(Script::Replies(vec![search_reply()])).await;
    let mut request = RequestOptions::default();
    request.headers.insert("X-Trace".into(), "agent-7".into());
    let opts = crate::ToolCallOptions::default().request(request);
    keyed(&server)
        .run_tool_call_with("keenable_search", json!({"query": "q"}), &opts)
        .await
        .unwrap();
    assert_eq!(server.requests()[0].header("X-Trace"), Some("agent-7"));
}

#[test]
fn a_timeout_renders_as_a_retryable_tool_error() {
    let err = Error::Connection(crate::ConnectionError {
        msg: "the request timed out after 1s".into(),
        timeout: true,
        redirect: false,
    });
    let got = crate::tool_error_result(&err);
    assert_eq!(
        got,
        r#"{"error":"timeout","message":"the request timed out after 1s","retryable":true}"#
    );
}

#[test]
fn a_changed_renews_at_is_checked_in_the_tool_error() {
    for (status, renews_at, kept) in [
        (402, "2027-01-15T00:00:00Z", true),
        (402, "https://pay.example.com", false),
        (402, "2027-02-29T00:00:00Z", false),
        (429, "2027-01-15T00:00:00Z", false),
    ] {
        let mut api = crate::ApiError::plain(status, "m".into(), None);
        api.renews_at = Some(renews_at.into());
        let text = crate::tool_error_result(&Error::InsufficientCredits(Box::new(api)));
        assert_eq!(text.contains("renews_at"), kept, "{text}");
        assert_eq!(text.contains(renews_at), kept, "{text}");
    }
}

#[test]
fn a_malformed_spend_limit_does_not_lose_the_page_error() {
    let read = |v: serde_json::Value| serde_json::from_value::<crate::FetchError>(v).unwrap();
    let e = read(
        json!({"status": 402, "error": "Limit reached", "spend_limit": {"amount_usd": "50", "period": "month"}}),
    );
    assert_eq!(e.error, "Limit reached");
    let limit = e.spend_limit.clone().unwrap();
    assert_eq!(
        (limit.amount_usd, limit.period.as_deref()),
        (None, Some("month"))
    );
    assert_eq!(read(serde_json::to_value(&e).unwrap()), e);
    let other = read(json!({"status": 404, "error": "e", "spend_limit": {"amount_usd": 50}}));
    assert_eq!(other.spend_limit, None);
}

#[test]
fn a_page_error_needs_a_status_and_an_error_and_skips_unknown_fields() {
    #[derive(serde::Deserialize)]
    #[serde(untagged)]
    enum PageOrError {
        Error(crate::FetchError),
        Page { content: String },
    }
    match serde_json::from_str(r#"{"content":"page text"}"#).unwrap() {
        PageOrError::Page { content } => assert_eq!(content, "page text"),
        PageOrError::Error(e) => panic!("a page was read as {e:?}"),
    }
    let e: crate::FetchError =
        serde_json::from_str(r#"{"status":404,"error":"Not found","extra":1e400}"#).unwrap();
    assert_eq!((e.status, e.error.as_str()), (404, "Not found"));
}

#[test]
fn a_changed_spend_limit_is_checked_in_the_tool_error() {
    for (amount, want) in [
        (f64::NAN, r#""spend_limit":{"period":"month"}"#),
        (f64::INFINITY, r#""spend_limit":{"period":"month"}"#),
        (-5.0, r#""spend_limit":{"period":"month"}"#),
        (50.0, r#""spend_limit":{"amount_usd":50,"period":"month"}"#),
    ] {
        let mut api = crate::ApiError::plain(402, "m".into(), None);
        api.code = Some("api_key_spend_limit_reached".into());
        api.spend_limit = Some(crate::SpendLimitInfo {
            amount_usd: Some(amount),
            period: Some("month".into()),
            resets_at: None,
        });
        let text = crate::tool_error_result(&Error::InsufficientCredits(Box::new(api)));
        assert!(text.contains(want), "{text}");
    }
}

#[tokio::test]
async fn every_page_failing_returns_the_api_message_as_the_body() {
    let server = start(Script::Replies(vec![Reply::new(
        200,
        r#"{"results":[{"url":"https://e.com/x","error":{"status":404,"error":"Not found","code":"page_not_found","message":"The page returned 404."}}]}"#,
    )]))
    .await;
    let err = keyed(&server)
        .run_tool_call("keenable_fetch", json!({"urls": ["https://e.com/x"]}))
        .await
        .unwrap_err();
    let api = err.api_error().unwrap();
    assert_eq!(api.body.as_deref(), Some("The page returned 404."));
    let result: Value = serde_json::from_str(&crate::tool_error_result(&err)).unwrap();
    assert_eq!(
        result,
        json!({"error": "page_not_found", "message": "The page returned 404.",
               "status": 404, "retryable": false})
    );
}

#[tokio::test]
async fn a_bad_tool_call_sends_nothing() {
    let server = start(Script::Replies(vec![search_reply()])).await;
    let client = keyed(&server);
    for (name, args) in [
        ("keenable_search", Value::from("{}")),
        ("keenable_search", Value::from("[1]")),
        ("keenable_search", Value::from("not json")),
        ("keenable_fetch", Value::from(r#"{"url":"https://e.com/"}"#)),
        ("other_tool", Value::from(r#"{"query":"q"}"#)),
    ] {
        let got = client.run_tool_call(name, args.as_str().unwrap()).await;
        assert!(
            matches!(got, Err(Error::InvalidRequest(_))),
            "{name} {args}: {got:?}"
        );
    }
    let got = client
        .run_tool_call("keenable_fetch", json!({"url": "https://e.com/"}))
        .await;
    assert!(
        matches!(&got, Err(Error::InvalidRequest(m)) if m.to_string().contains("'urls'")),
        "{got:?}"
    );
    assert_eq!(server.count(), 0);
}

#[tokio::test]
async fn a_tool_call_with_a_moderation_that_is_not_a_string_sends_nothing() {
    let server = start(Script::Replies(vec![search_reply()])).await;
    let client = keyed(&server);
    for moderation in [
        json!(true),
        json!(false),
        json!(1),
        json!(["strict"]),
        json!({"level": "strict"}),
    ] {
        let got = client
            .run_tool_call(
                "keenable_search",
                json!({"query": "q", "moderation": moderation}),
            )
            .await;
        assert!(
            matches!(&got, Err(Error::InvalidRequest(m)) if m.to_string().contains(r#"moderation must be "moderate" or "strict""#)),
            "{moderation}: {got:?}"
        );
    }
    assert_eq!(server.count(), 0);
}

#[test]
fn debug_output_never_shows_the_api_key() {
    let opts = Options {
        api_key: Some("keen_secret_value".into()),
        headers: [("X-Gateway".to_string(), "header-secret".to_string())].into(),
        ..Default::default()
    };
    let shown = format!("{opts:?}");
    assert!(
        !shown.contains("keen_secret_value") && !shown.contains("header-secret"),
        "{shown}"
    );
    assert!(shown.contains("<redacted>"), "{shown}");
    let client = Client::with_options(opts).unwrap();
    let shown = format!("{client:?}");
    assert!(
        !shown.contains("keen_secret_value") && !shown.contains("header-secret"),
        "{shown}"
    );
    assert!(shown.contains("<redacted>"), "{shown}");
    let keyless = Client::with_options(Options {
        api_key: Some(String::new()),
        ..Default::default()
    })
    .unwrap();
    assert!(format!("{keyless:?}").contains("<empty>"));
}

#[tokio::test]
async fn parsed_null_arguments_are_rejected_like_the_text_null() {
    let server = start(Script::Replies(vec![search_reply()])).await;
    let client = keyed(&server);
    let parsed = client.run_tool_call("keenable_search", Value::Null).await;
    let text = client.run_tool_call("keenable_search", "null").await;
    for got in [parsed, text] {
        let Err(Error::InvalidRequest(e)) = got else {
            panic!("{got:?}")
        };
        assert!(e.to_string().contains("must be a JSON object"), "{e}");
    }
    assert_eq!(server.count(), 0);
}

#[tokio::test]
async fn billing_retries_and_sends_the_call_headers() {
    let server = start(Script::Replies(vec![
        Reply::new(503, "{}"),
        Reply::new(200, r#"{"object":"billing","prices":[],"account":null}"#),
    ]))
    .await;
    let opts = RequestOptions {
        max_retries: Some(1),
        headers: [("X-Trace".to_string(), "t".to_string())].into(),
        ..Default::default()
    };
    let billing = keyed(&server).billing_with(&opts).await.unwrap();
    assert!(billing.prices.is_empty());
    assert!(billing.account.is_none());
    assert_eq!(crate::test_hooks::take_waits().len(), 1);
    let seen = server.requests();
    assert!(seen.iter().all(|r| r.path == "/v1/billing"));
    assert_eq!(seen[1].header("X-Trace"), Some("t"));
    assert_eq!(seen[1].header("X-API-Key"), Some("k"));
}

#[tokio::test]
async fn a_local_error_has_the_invalid_request_code_and_the_argument_at_fault() {
    let server = start(Script::Replies(vec![search_reply()])).await;
    let client = keyed(&server);
    let Err(Error::InvalidRequest(e)) = client.search("  ").await else {
        panic!("not an invalid-request error")
    };
    assert_eq!((e.code(), e.param()), ("invalid_request", Some("query")));
    let Err(Error::InvalidRequest(e)) = client.monitors_v1().get("").await else {
        panic!("not an invalid-request error")
    };
    assert_eq!(e.param(), Some("monitor_id"));
    let Err(Error::InvalidRequest(e)) = client
        .run_tool_call("keenable_search", json!({"query": " "}))
        .await
    else {
        panic!("not an invalid-request error")
    };
    assert_eq!(e.param(), Some("query"));
    let opts = SearchOptions {
        session_id: Some("caf\u{e9}".into()),
        ..Default::default()
    };
    let Err(Error::InvalidRequest(e)) = client.search_with("q", &opts).await else {
        panic!("not an invalid-request error")
    };
    assert_eq!(e.param(), Some("session_id"));
    let opts = SearchOptions {
        client_model: Some("caf\u{e9}".into()),
        ..Default::default()
    };
    let Err(Error::InvalidRequest(e)) = client.search_with("q", &opts).await else {
        panic!("not an invalid-request error")
    };
    assert_eq!(e.param(), Some("client_model"));
    assert_eq!(server.count(), 0);
}

#[tokio::test]
async fn a_bad_header_value_names_the_option_it_came_from() {
    let server = start(Script::Replies(vec![search_reply()])).await;
    let client = Client::with_options(Options {
        api_key: Some("abc\ndef".into()),
        base_url: Some(server.base_url.clone()),
        ..Default::default()
    })
    .unwrap();
    let Err(Error::InvalidRequest(e)) = client.search("q").await else {
        panic!("not an invalid-request error")
    };
    assert_eq!(e.param(), Some("api_key"));
    assert!(!e.to_string().contains("abc"), "{e}");
    let client = Client::with_options(Options {
        client_source: Some("My\nAgent".into()),
        base_url: Some(server.base_url.clone()),
        ..Default::default()
    })
    .unwrap();
    let Err(Error::InvalidRequest(e)) = client.search("q").await else {
        panic!("not an invalid-request error")
    };
    assert_eq!(e.param(), Some("client_source"));
    assert_eq!(server.count(), 0);
}

#[tokio::test]
async fn a_target_the_fetch_tool_refuses_names_urls() {
    let server = start(Script::Replies(vec![search_reply()])).await;
    let client = keyed(&server);
    let Err(Error::InvalidRequest(direct)) = client.fetch(["ftp://example.com"]).await else {
        panic!("not an invalid-request error")
    };
    assert_eq!(direct.param(), Some("url"));
    let Err(Error::InvalidRequest(tool)) = client
        .run_tool_call("keenable_fetch", json!({"urls": ["ftp://example.com"]}))
        .await
    else {
        panic!("not an invalid-request error")
    };
    assert_eq!(tool.param(), Some("urls"));
    assert_eq!(tool.to_string(), direct.to_string());
    assert_eq!(server.count(), 0);
}

#[tokio::test]
async fn the_docs_url_is_built_from_the_code_and_kept_out_of_the_text() {
    let server = start(Script::Replies(vec![Reply::new(
        429,
        r#"{"code":"rate_limit_per_second"}"#,
    )]))
    .await;
    let client = Client::with_options(Options {
        api_key: Some("k".into()),
        base_url: Some(server.base_url.clone()),
        max_retries: Some(0),
        ..Default::default()
    })
    .unwrap();
    let err = client.search("q").await.unwrap_err();
    let api = err.api_error().unwrap();
    assert_eq!(
        api.docs_url.as_deref(),
        Some("https://docs.keenable.ai/errors#rate-limit-per-second")
    );
    assert!(!err.to_string().contains("docs.keenable.ai"), "{err}");
}

#[tokio::test]
async fn a_docs_url_outside_the_error_reference_is_not_passed_on() {
    let server = start(Script::Replies(vec![Reply::new(
        500,
        r#"{"error":"Internal server error","docs_url":"https://d/e#x"}"#,
    )]))
    .await;
    let client = Client::with_options(Options {
        api_key: Some("k".into()),
        base_url: Some(server.base_url.clone()),
        max_retries: Some(0),
        ..Default::default()
    })
    .unwrap();
    let err = client.search("q").await.unwrap_err();
    assert_eq!(err.api_error().unwrap().docs_url, None);
}

#[tokio::test]
async fn identity_reads_the_key_owner_and_retries() {
    let server = start(Script::Replies(vec![
        Reply::new(503, "{}"),
        Reply::new(
            200,
            r#"{"user_id":"u1","email":"ada@example.com","display_name":null,"org_id":"o1","org_name":"Analytical Engines"}"#,
        )
        .header("X-Request-Id", "req-9"),
    ]))
    .await;
    let opts = RequestOptions {
        max_retries: Some(1),
        headers: [("X-Trace".to_string(), "t".to_string())].into(),
        ..Default::default()
    };
    let identity = keyed(&server).identity_with(&opts).await.unwrap();
    assert_eq!(identity.user_id, "u1");
    assert_eq!(identity.email.as_deref(), Some("ada@example.com"));
    assert_eq!(identity.display_name, None);
    assert_eq!(identity.org_id, "o1");
    assert_eq!(identity.org_name.as_deref(), Some("Analytical Engines"));
    assert_eq!(identity.request_id.as_deref(), Some("req-9"));
    assert_eq!(crate::test_hooks::take_waits().len(), 1);
    let seen = server.requests();
    assert!(seen
        .iter()
        .all(|r| r.method == "GET" && r.path == "/v1/auth/user"));
    assert_eq!(seen[1].header("X-Trace"), Some("t"));
    assert_eq!(seen[1].header("X-API-Key"), Some("k"));
}

#[tokio::test]
async fn identity_without_a_key_sends_nothing() {
    let server = start(Script::Replies(vec![Reply::new(200, "{}")])).await;
    let client = crate::Client::with_options(crate::Options {
        api_key: Some(String::new()),
        base_url: Some(server.base_url.clone()),
        ..Default::default()
    })
    .unwrap();
    let got = client.identity().await;
    let Err(Error::Auth(e)) = got else {
        panic!("{got:?}")
    };
    assert_eq!(e.code.as_deref(), Some("missing_api_key"));
    let message = Error::Auth(e).to_string();
    assert!(message.contains("identity() needs an API key"), "{message}");
    assert_eq!(server.count(), 0);
}

#[tokio::test]
async fn the_keyless_monthly_budget_is_raised_at_once_without_a_limit_object() {
    let body = r#"{"error":"Too Many Requests","type":"rate_limit_error","code":"keyless_monthly_budget_exhausted","message":"Keyless budget used up","retry_after_seconds":432000}"#;
    let server = start(Script::Replies(vec![
        Reply::new(429, body).header("Retry-After", "432000")
    ]))
    .await;
    let client = Client::with_options(Options {
        api_key: Some(String::new()),
        base_url: Some(server.base_url.clone()),
        ..Default::default()
    })
    .unwrap();
    crate::test_hooks::start_recording();
    let err = client.search("q").await.unwrap_err();
    let Error::RateLimit(rate) = &err else {
        panic!("{err:?}")
    };
    assert_eq!(
        rate.code.as_deref(),
        Some("keyless_monthly_budget_exhausted")
    );
    assert_eq!(rate.status_code, 429);
    assert_eq!(
        rate.retry_after,
        Some(std::time::Duration::from_secs(432_000))
    );
    assert_eq!(rate.header_limit, None);
    assert_eq!(server.count(), 1);
    assert!(crate::test_hooks::take_waits().is_empty());
}

#[tokio::test]
async fn search_sends_max_images_and_reads_result_media() {
    let server = start(Script::Replies(vec![Reply::new(
        200,
        r#"{"query":"q","results":[
            {"title":"A","url":"https://a.com/","snippet":"s","image":"https://a.com/og.png","favicon":"https://a.com/f.ico","images":[{"url":"https://a.com/1.png","alt":"One"},{"url":"https://a.com/2.png"},{"url":" "},{"alt":"no url"}]},
            {"title":"B","url":"https://b.com/","snippet":"s","image":null,"favicon":"  ","images":[]},
            {"title":"C","url":"https://c.com/","snippet":"s"}]}"#,
    )]))
    .await;
    let client = keyed(&server);
    let opts = SearchOptions {
        max_images: Some(3),
        ..Default::default()
    };
    let resp = client.search_with("q", &opts).await.unwrap();
    let zero = SearchOptions {
        max_images: Some(0),
        ..Default::default()
    };
    client.search_with("q", &zero).await.unwrap();
    client.search("q").await.unwrap();
    let seen = server.requests();
    let sent = |i: usize| -> Value { serde_json::from_slice(&seen[i].body).unwrap() };
    assert_eq!(sent(0)["max_images"], json!(3));
    assert_eq!(sent(1)["max_images"], json!(0));
    assert!(sent(2).get("max_images").is_none());
    let a = &resp.results[0];
    assert_eq!(a.image.as_deref(), Some("https://a.com/og.png"));
    assert_eq!(a.favicon.as_deref(), Some("https://a.com/f.ico"));
    let images = a.images.as_ref().unwrap();
    assert_eq!(images.len(), 2);
    assert_eq!(
        (images[0].url.as_str(), images[0].alt.as_deref()),
        ("https://a.com/1.png", Some("One"))
    );
    assert_eq!(images[1].alt, None);
    for r in &resp.results[1..] {
        assert!(r.image.is_none() && r.favicon.is_none() && r.images.is_none());
    }
}

#[tokio::test]
async fn fetch_reads_statuses_and_warnings() {
    let server = start(Script::Replies(vec![Reply::new(
        200,
        r#"{"status":"partial","results":[
            {"url":"https://e.com/","title":"T","content":"c","status":"ok","warnings":[{"code":"prompt_input_truncated","path":"/content/prompt","message":"too long"},"junk"]},
            {"url":"https://e.com/x","status":"invalid_url","error":{"status":400,"error":"Bad URL","code":"invalid_url"}},
            {"url":"https://e.com/y","content":"c"}]}"#,
    )]))
    .await;
    let resp = keyed(&server)
        .fetch(["https://e.com/", "https://e.com/x", "https://e.com/y"])
        .await
        .unwrap();
    assert_eq!(resp.status.as_deref(), Some("partial"));
    let [ok, bad, old] = &resp.results[..] else {
        panic!("{resp:?}")
    };
    assert_eq!(ok.status.as_deref(), Some("ok"));
    assert_eq!(ok.warnings.len(), 1);
    assert_eq!(ok.warnings[0].code, "prompt_input_truncated");
    assert_eq!(ok.warnings[0].path, "/content/prompt");
    assert_eq!(ok.warnings[0].message, "too long");
    assert_eq!(bad.status.as_deref(), Some("invalid_url"));
    assert!(bad.warnings.is_empty());
    assert!(old.status.is_none() && old.warnings.is_empty());
}

#[tokio::test]
async fn fetch_stops_reading_urls_past_the_limit() {
    let server = start(Script::Replies(vec![Reply::new(200, "{}")])).await;
    let client = keyed(&server);
    let endless = client.fetch(std::iter::repeat("https://e.com/")).await;
    let listed = client.fetch(vec!["https://e.com/"; 137]).await;
    for (got, want) in [(endless, "got more than 20."), (listed, "got 137.")] {
        let Err(Error::InvalidRequest(e)) = got else {
            panic!("want the invalid-request error");
        };
        assert_eq!(e.param(), Some("urls"));
        assert!(e.to_string().contains(want), "{e}");
    }
    assert_eq!(server.count(), 0);
}

#[tokio::test]
async fn a_batch_does_not_send_refused_urls_and_merges_them_back() {
    let server = start(Script::Replies(vec![Reply::new(
        200,
        r#"{"id":"fch_x","status":"ok","results":[{"id":"fch_x.1","url":"https://e.com/","content":"c","status":"ok"}]}"#,
    )]))
    .await;
    let client = keyed(&server);
    let urls = ["https://e.com/", "ftp://e.com/", "http://127.0.0.1/"];
    let resp = client.fetch(urls).await.unwrap();
    assert_eq!(server.count(), 1);
    let body: Value = serde_json::from_slice(&server.requests()[0].body).unwrap();
    assert_eq!(body["urls"], json!(["https://e.com/"]));
    assert_eq!(resp.status.as_deref(), Some("partial"));
    // raw is the body the API sent: the refused URLs never left the process.
    assert_eq!(resp.raw["status"], "ok");
    assert_eq!(resp.raw["results"].as_array().unwrap().len(), 1);
    let raw = serde_json::to_string(&resp.raw).unwrap();
    assert!(!raw.contains("127.0.0.1") && !raw.contains("ftp://"));
    assert_eq!(resp.results[0].id.as_deref(), Some("fch_x.1"));
    let codes = [
        ("invalid_parameter", 400, "invalid_request_error"),
        ("private_url_not_allowed", 403, "permission_error"),
    ];
    for ((page, url), (code, status, kind)) in resp.results[1..].iter().zip(&urls[1..]).zip(codes) {
        assert_eq!(page.url, *url);
        assert_eq!(page.status.as_deref(), Some("invalid_url"));
        assert!(page.id.is_none());
        let error = page.error.as_ref().unwrap();
        assert_eq!(error.code.as_deref(), Some(code));
        assert_eq!(error.status, status);
        assert_eq!(error.error_type.as_deref(), Some(kind));
        assert_eq!(error.retryable, Some(false));
    }

    for refused in [
        vec!["example.com", "ftp://e.com/"],
        vec!["http://127.0.0.1/", "http://localhost/"],
        vec!["ftp://e.com/"],
    ] {
        let err = client.fetch(refused.clone()).await.unwrap_err();
        assert!(
            matches!(err, Error::InvalidRequest(_)),
            "{refused:?}: {err:?}"
        );
    }
    assert_eq!(server.count(), 1);
}

#[tokio::test]
async fn billing_reads_price_variants_and_skips_malformed_ones() {
    let money = |a: &str| json!({"amount": a.parse::<f64>().unwrap(), "amount_decimal": a, "currency": "usd"});
    let body = json!({"prices": [
        {"sku": "search.pro", "unit": "search", "unit_price": money("0.004"), "variants": [
            {"snippets": false, "data_policy": "standard", "unit_price": money("0.0004"), "source": "contract"},
            {"snippets": true, "data_policy": "zdr", "unit_price": money("0.0021"), "source": "list"},
            {"snippets": "yes", "data_policy": "zdr", "unit_price": money("0.1"), "source": "list"},
            {"snippets": true, "data_policy": "", "unit_price": money("0.1"), "source": "list"},
            {"snippets": true, "data_policy": "zdr", "unit_price": 1, "source": "list"},
            {"snippets": true, "data_policy": "zdr", "unit_price": money("0.1")},
            "junk"
        ]},
        {"sku": "fetch", "unit": "page", "unit_price": money("0.001")},
        {"sku": "x", "unit": "page", "unit_price": money("0.001"), "variants": null}
    ]});
    let server = start(Script::Replies(vec![Reply::new(200, &body.to_string())])).await;
    let billing = keyed(&server).billing().await.unwrap();
    let variants = &billing.prices[0].variants;
    assert_eq!(variants.len(), 2);
    assert_eq!(
        (variants[0].snippets, variants[0].data_policy.as_str()),
        (false, "standard")
    );
    assert_eq!(variants[0].unit_price.amount_decimal, "0.0004");
    assert_eq!(variants[0].source, "contract");
    assert_eq!(
        (variants[1].snippets, variants[1].data_policy.as_str()),
        (true, "zdr")
    );
    assert!(billing.prices[1].variants.is_empty());
    assert!(billing.prices[2].variants.is_empty());
}
