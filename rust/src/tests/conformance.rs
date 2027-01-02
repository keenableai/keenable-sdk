//! Runs scripts/conformance/cases, as copied to tests/fixtures/conformance.json
//! by scripts/conformance/sync.ts. The Go, Python and TypeScript SDKs run the
//! same cases, so a behaviour that differs between the SDKs fails here or
//! there. See scripts/conformance/README.md for the rules.

use std::collections::HashMap;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};

use super::server::{deadline_server, start, Reply, Script, Server};
use super::*;
use crate::retry::retry_after_at;
use crate::test_hooks::{start_recording, take_waits};
use crate::{
    Client, Error, FeedbackOptions, FeedbackResultLabel, FeedbackTarget, FetchOptions, Options,
    RequestOptions, SearchOptions,
};

fn fixture() -> Value {
    load_fixture("conformance.json")
}

fn cases<'a>(fixture: &'a Value, section: &str) -> &'a Vec<Value> {
    fixture[section].as_array().expect("a list of cases")
}

fn name(case: &Value) -> String {
    case["name"].as_str().unwrap_or("?").to_string()
}

/// The reason this SDK skips a case, if the fixture names one.
fn skipped(case: &Value) -> Option<&str> {
    case["skip"]["rust"].as_str()
}

fn ok_both() -> Script {
    Script::ByPath {
        search: Reply::new(200, r#"{"query":"q","results":[]}"#),
        fetch: Reply::new(
            200,
            r#"{"results":[{"url":"https://e.com","content":"c"}]}"#,
        ),
    }
}

fn reply_for(case: &Value) -> Reply {
    let mut reply = Reply::new(
        case["status"].as_u64().unwrap_or(200) as u16,
        case["body"].as_str().unwrap_or(""),
    );
    if let Some(headers) = case["headers"].as_object() {
        for (k, v) in headers {
            reply = reply.header(k, v.as_str().unwrap_or(""));
        }
    }
    reply
}

/// Every number as an f64, so an amount of `-1.0` matches the fixture's `-1`.
fn as_floats(v: &Value) -> Value {
    match v {
        Value::Number(n) => n.as_f64().map_or(Value::Null, Value::from),
        Value::Array(items) => Value::Array(items.iter().map(as_floats).collect()),
        Value::Object(m) => {
            Value::Object(m.iter().map(|(k, v)| (k.clone(), as_floats(v))).collect())
        }
        other => other.clone(),
    }
}

/// Fails with every failing case at once, so one run shows them all.
fn report(section: &str, failures: Vec<String>) {
    assert!(
        failures.is_empty(),
        "{section}: {} failing case(s):\n{}",
        failures.len(),
        failures.join("\n")
    );
}

fn is_invalid(r: &Result<impl std::fmt::Debug, Error>) -> bool {
    matches!(r, Err(Error::InvalidRequest(_)))
}

/// The invalid-request error, with its code and the argument a case names.
fn is_invalid_for(r: &Result<impl std::fmt::Debug, Error>, param: &Value) -> bool {
    matches!(r, Err(Error::InvalidRequest(e))
        if e.code() == "invalid_request" && e.param() == param.as_str())
}

/// Whether `err` is the class a case names.
fn kind_matches(err: &Error, kind: &str) -> bool {
    match kind {
        "redirect" => matches!(err, Error::Connection(c) if c.is_redirect()),
        "auth" => matches!(err, Error::Auth(_)),
        "rate_limit" => matches!(err, Error::RateLimit(_)),
        "insufficient_credits" => matches!(err, Error::InsufficientCredits(_)),
        "api" => matches!(err, Error::Api(_)),
        _ => false,
    }
}

#[test]
fn the_fixture_is_the_same_in_every_sdk() {
    same_in_every_sdk("conformance.json", "tests/fixtures/conformance.json");
}

#[tokio::test]
async fn fetch_url() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "fetch_url") {
        let server = start(ok_both()).await;
        let client = keyed(&server);
        let url = case["url"].as_str().unwrap();
        let got = client.fetch([url]).await;
        let allowed = case["allowed"].as_bool().unwrap();
        let ok = if allowed {
            got.is_ok() && server.count() == 1
        } else {
            is_invalid_for(&got, &case["param"]) && server.count() == 0
        };
        if !ok {
            failures.push(format!(
                "{}: {:?} requests={}",
                name(case),
                got.err(),
                server.count()
            ));
        }
    }
    report("fetch_url", failures);
}

#[tokio::test]
async fn fetch_batch() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "fetch_batch") {
        if skipped(case).is_some() {
            continue;
        }
        let body = serde_json::to_string(&case["server"]).unwrap();
        let status = case["reply_status"].as_u64().unwrap() as u16;
        let server = start(Script::Replies(vec![Reply::new(status, &body)])).await;
        let client = if case["key"].as_bool().unwrap() {
            keyed(&server)
        } else {
            crate::test_hooks::start_recording();
            Client::with_options(Options {
                api_key: Some(String::new()),
                base_url: Some(server.base_url.clone()),
                ..Default::default()
            })
            .unwrap()
        };
        let urls: Vec<&str> = case["urls"]
            .as_array()
            .unwrap()
            .iter()
            .map(|u| u.as_str().unwrap())
            .collect();
        let want = &case["expect"];
        let got = client
            .fetch_with(
                urls,
                &FetchOptions {
                    request: RequestOptions {
                        max_retries: Some(0),
                        ..Default::default()
                    },
                    ..Default::default()
                },
            )
            .await;
        let requests = server.requests();
        let sent = match requests.as_slice() {
            [] => Value::Null,
            [one] => serde_json::from_slice::<Value>(&one.body)
                .map(|b| b["urls"].clone())
                .unwrap_or(Value::Null),
            _ => Value::from("more than one request"),
        };
        let path_ok = match requests.as_slice() {
            [one] => {
                one.path
                    == if case["key"].as_bool().unwrap() {
                        "/v1/fetch"
                    } else {
                        "/v1/fetch/public"
                    }
            }
            _ => true,
        };
        let problem = match (got, want["error"].as_str()) {
            (Err(e), Some("invalid_request")) => (!matches!(&e, Error::InvalidRequest(i)
                    if want["param"].is_null() || i.param() == want["param"].as_str())
                || !requests.is_empty())
            .then(|| format!("{e:?} requests={}", requests.len())),
            (Err(e), Some(kind)) => (!kind_matches(&e, kind) || sent != case["sent"])
                .then(|| format!("{e:?} sent {sent}")),
            (Ok(r), None) => {
                let pages: Vec<Value> = r
                    .results
                    .iter()
                    .zip(
                        want["results"]
                            .as_array()
                            .unwrap()
                            .iter()
                            .map(Some)
                            .chain(std::iter::repeat(None)),
                    )
                    .map(|(p, w)| {
                        let error = match (&p.error, w.map(|w| &w["error"])) {
                            (None, _) => Value::Null,
                            (Some(e), Some(Value::Object(keys))) => {
                                let all = serde_json::json!({
                                    "status": e.status,
                                    "code": e.code,
                                    "type": e.error_type,
                                    "retryable": e.retryable,
                                });
                                keys.keys()
                                    .map(|k| (k.clone(), all[k].clone()))
                                    .collect::<Map<String, Value>>()
                                    .into()
                            }
                            (Some(_), _) => Value::from("an error"),
                        };
                        serde_json::json!({
                            "url": p.url, "status": p.status, "id": p.id, "error": error,
                        })
                    })
                    .collect();
                (sent != case["sent"]
                    || !path_ok
                    || Value::from(pages.clone()) != want["results"]
                    || r.status.as_deref() != want["status"].as_str())
                .then(|| format!("sent {sent} results {pages:?} status {:?}", r.status))
            }
            (got, _) => Some(format!("{got:?}")),
        };
        if let Some(p) = problem {
            failures.push(format!("{}: {p}, want {want}", name(case)));
        }
    }
    report("fetch_batch", failures);
}

#[test]
fn base_url() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "base_url") {
        let got = Client::with_options(Options {
            api_key: Some("k".into()),
            base_url: Some(case["base_url"].as_str().unwrap().into()),
            ..Default::default()
        });
        let valid = case["valid"].as_bool().unwrap();
        let ok = if valid {
            got.is_ok()
        } else {
            is_invalid_for(&got, &case["param"])
        };
        if !ok {
            failures.push(format!("{}: {:?}", name(case), got.err()));
        }
    }
    report("base_url", failures);
}

/// Unix seconds for an RFC 3339 UTC time such as 2026-01-01T00:00:00.250Z.
fn unix_seconds(text: &str) -> f64 {
    let (date, time) = text.trim_end_matches('Z').split_once('T').unwrap();
    let d: Vec<i64> = date.split('-').map(|p| p.parse().unwrap()).collect();
    let t: Vec<f64> = time.split(':').map(|p| p.parse().unwrap()).collect();
    let days = crate::retry::days_from_civil(d[0], d[1], d[2]);
    days as f64 * 86_400.0 + t[0] * 3600.0 + t[1] * 60.0 + t[2]
}

#[test]
fn retry_after() {
    let fixture = fixture();
    let section = &fixture["retry_after"];
    let now = unix_seconds(section["now"].as_str().unwrap());
    let mut failures = Vec::new();
    for case in section["cases"].as_array().unwrap() {
        let got = retry_after_at(case["value"].as_str().unwrap(), now);
        let want = case["seconds"].as_f64().map(Duration::from_secs_f64);
        if got != want {
            failures.push(format!("{}: got {got:?}, want {want:?}", name(case)));
        }
    }
    report("retry_after", failures);
}

#[tokio::test]
async fn retry() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "retry") {
        let server = start(Script::Replies(vec![reply_for(case), ok_search()])).await;
        let client = Client::with_options(Options {
            api_key: Some(if case["keyless"] == true { "" } else { "k" }.into()),
            base_url: Some(server.base_url.clone()),
            max_retries: Some(case["max_retries"].as_u64().unwrap() as u32),
            ..Default::default()
        })
        .unwrap();
        start_recording();
        let got = if case["call"] == "fetch" {
            client.fetch(["https://example.com"]).await.map(|_| ())
        } else {
            client.search("q").await.map(|_| ())
        };
        let waits = take_waits();
        let n = server.count();
        let problem = if case["retried"].as_bool().unwrap() {
            if got.is_err() || n != 2 || waits.len() != 1 {
                Some(format!("{:?} requests={n} waits={waits:?}", got.err()))
            } else if let Some(seconds) = case["wait"].as_f64() {
                (waits[0] != Duration::from_secs_f64(seconds))
                    .then(|| format!("wait {:?}, want {seconds}s", waits[0]))
            } else {
                let w = waits[0];
                (w < Duration::from_millis(375) || w > Duration::from_millis(500))
                    .then(|| format!("wait {w:?} is not the first backoff step"))
            }
        } else {
            let kind = case["kind"].as_str().unwrap();
            match &got {
                Err(e) if n == 1 && waits.is_empty() && kind_matches(e, kind) => {
                    let want = case["error_retryable"].as_bool();
                    let have = e.api_error().and_then(|api| api.retryable);
                    (kind != "redirect" && have != want)
                        .then(|| format!("retryable {have:?}, want {want:?}"))
                }
                _ => Some(format!("{got:?} requests={n} waits={waits:?}, want {kind}")),
            }
        };
        if let Some(p) = problem {
            failures.push(format!("{}: {p}", name(case)));
        }
    }
    report("retry", failures);
}

fn ok_search() -> Reply {
    Reply::new(200, r#"{"query":"q","results":[]}"#)
}

/// Every string an error shows a caller except `body` and `fix`, the API's
/// own text.
pub(super) fn exposed_text(err: &Error) -> Vec<String> {
    let mut out = vec![err.to_string()];
    if let Some(api) = err.api_error() {
        out.push(api.error_type.clone());
        for s in [
            &api.code,
            &api.error,
            &api.request_id,
            &api.param,
            &api.value,
            &api.reason,
            &api.docs_url,
            &api.renews_at,
        ]
        .into_iter()
        .flatten()
        {
            out.push(s.clone());
        }
        if let Some(limit) = &api.limit {
            out.push(format!("{limit:?}"));
        }
        if let Some(limit) = &api.spend_limit {
            out.push(format!("{limit:?}"));
        }
    }
    out
}

fn opt_str(v: &Value) -> Option<String> {
    v.as_str().map(str::to_string)
}

#[tokio::test]
async fn errors() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "errors") {
        let server = start(Script::Replies(vec![reply_for(case)])).await;
        let err = keyed(&server).search("q").await.unwrap_err();
        let want = &case["expect"];
        let mut problems = Vec::new();
        if !kind_matches(&err, want["kind"].as_str().unwrap()) {
            problems.push(format!("kind: got {err:?}"));
        }
        if let Some(api) = err.api_error() {
            let status = case["status"].as_u64().unwrap() as u16;
            if api.status_code != status || api.error_type != want["type"].as_str().unwrap() {
                problems.push(format!(
                    "status {} type {}",
                    api.status_code, api.error_type
                ));
            }
            for (field, got) in [
                ("detail", &api.body),
                ("code", &api.code),
                ("error", &api.error),
                ("fix", &api.fix),
                ("request_id", &api.request_id),
                ("param", &api.param),
                ("value", &api.value),
                ("reason", &api.reason),
                ("docs_url", &api.docs_url),
                ("renews_at", &api.renews_at),
            ] {
                if *got != opt_str(&want[field]) {
                    problems.push(format!("{field} = {got:?}, want {}", want[field]));
                }
            }
            if api.retryable != want["retryable"].as_bool() {
                problems.push(format!("retryable {:?}", api.retryable));
            }
            let wait = want["retry_after_seconds"]
                .as_f64()
                .map(Duration::from_secs_f64);
            if api.retry_after != wait {
                problems.push(format!("retry after {:?}, want {wait:?}", api.retry_after));
            }
            let limit = &want["limit"];
            let want_limit = limit.as_object().map(|l| crate::RateLimitInfo {
                scope: opt_str(&l["scope"]),
                window: opt_str(&l["window"]),
                max: l.get("max").and_then(Value::as_u64),
                resets_at: opt_str(&l["resets_at"]),
            });
            let want_spend = want["spend_limit"]
                .as_object()
                .map(|l| crate::SpendLimitInfo {
                    amount_usd: l["amount_usd"].as_f64(),
                    period: opt_str(&l["period"]),
                    resets_at: opt_str(&l["resets_at"]),
                });
            if api.spend_limit != want_spend {
                problems.push(format!(
                    "spend limit {:?}, want {want_spend:?}",
                    api.spend_limit
                ));
            }
            if api.limit != want_limit {
                problems.push(format!("limit {:?}, want {want_limit:?}", api.limit));
            }
        }
        let msg = err.to_string();
        for s in want["message_contains"].as_array().unwrap() {
            if !msg.contains(s.as_str().unwrap()) {
                problems.push(format!("message {msg:?} lacks {s}"));
            }
        }
        for s in want["message_excludes"].as_array().unwrap() {
            if msg.contains(s.as_str().unwrap()) {
                problems.push(format!("message {msg:?} has {s}"));
            }
        }
        for a in want["absent"].as_array().unwrap() {
            let a = a.as_str().unwrap();
            if !a.is_empty() && exposed_text(&err).iter().any(|t| t.contains(a)) {
                problems.push(format!("{a:?} exposed"));
            }
        }
        if !problems.is_empty() {
            failures.push(format!("{}: {}", name(case), problems.join("; ")));
        }
    }
    report("errors", failures);
}

#[tokio::test]
async fn responses() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "responses") {
        let server = start(Script::Replies(vec![reply_for(case)])).await;
        let client = keyed(&server);
        let want = &case["expect"];
        let arg = case["arg"].as_str().unwrap();
        let problem = match (client.search(arg).await, want["error"].as_str()) {
            (Err(e), Some(kind)) => {
                (!kind_matches(&e, kind) || server.count() != 1).then(|| format!("{e:?}"))
            }
            (Ok(r), None) => {
                let mut got = Map::new();
                got.insert("query".into(), r.query.clone().into());
                got.insert("mode".into(), r.mode.clone().into());
                got.insert("request_id".into(), r.request_id.clone().into());
                got.insert("id".into(), r.id.clone().into());
                let results: Vec<Value> = r
                    .results
                    .iter()
                    .map(|x| {
                        serde_json::json!({
                            "title": x.title, "url": x.url, "snippet": x.snippet,
                            "published_at": x.published_at,
                            "acquired_at": x.acquired_at,
                            "id": x.id,
                        })
                    })
                    .collect();
                // Every result the SDK returned is compared, so an extra one
                // fails; the expected entry only says whether to read images.
                let results: Vec<Value> = results
                    .into_iter()
                    .zip(&r.results)
                    .enumerate()
                    .map(|(i, (mut got, x))| {
                        if want["results"]
                            .get(i)
                            .and_then(|w| w.get("images"))
                            .is_some()
                        {
                            got["images"] = x.images.as_ref().map_or(Value::Null, |imgs| {
                                imgs.iter()
                                    .map(|i| serde_json::json!({"url": i.url, "alt": i.alt}))
                                    .collect()
                            });
                        }
                        got
                    })
                    .collect();
                got.insert("results".into(), results.into());
                let warnings: Vec<Value> = r
                    .warnings
                    .iter()
                    .map(|w| serde_json::json!({"code": w.code, "path": w.path, "message": w.message}))
                    .collect();
                got.insert("warnings".into(), warnings.into());
                got.insert("usage".into(), serde_json::to_value(&r.usage).unwrap());
                got.insert("error".into(), Value::Null);
                (as_floats(&Value::Object(got)) != as_floats(want)).then(|| format!("got {r:?}"))
            }
            (got, _) => Some(format!("{got:?}")),
        };
        if let Some(p) = problem {
            failures.push(format!("{}: {p}, want {want}", name(case)));
        }
    }
    report("responses", failures);
}

#[tokio::test]
async fn fetch_ids() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "fetch_ids") {
        let server = start(Script::Replies(vec![reply_for(case)])).await;
        let client = keyed(&server);
        let want = &case["expect"];
        let urls: Vec<&str> = case["urls"]
            .as_array()
            .unwrap()
            .iter()
            .map(|u| u.as_str().unwrap())
            .collect();
        let problem = match client.fetch(urls).await {
            Ok(r) => {
                let pages: Vec<Value> = r.results.iter().map(|p| p.id.clone().into()).collect();
                let got = serde_json::json!({
                    "id": r.id,
                    "request_id": r.request_id,
                    "pages": pages,
                });
                (got != *want || server.count() != 1).then(|| format!("got {got}"))
            }
            Err(e) => Some(format!("{e:?}")),
        };
        if let Some(p) = problem {
            failures.push(format!("{}: {p}, want {want}", name(case)));
        }
    }
    report("fetch_ids", failures);
}

#[tokio::test]
async fn billing() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "billing") {
        let server = start(Script::Replies(vec![reply_for(case)])).await;
        let keyed_case = case["keyed"].as_bool().unwrap();
        let client = Client::with_options(Options {
            api_key: Some(if keyed_case { "k" } else { "" }.into()),
            base_url: Some(server.base_url.clone()),
            max_retries: Some(0),
            ..Default::default()
        })
        .unwrap();
        let want = &case["expect"];
        let result = client.billing().await;
        let seen = server.requests();
        let sent_ok = seen.len() == 1
            && seen[0].method == "GET"
            && seen[0].path == want["path"].as_str().unwrap()
            && seen[0].query.is_empty()
            && seen[0].body.is_empty()
            && seen[0].header("X-API-Key") == keyed_case.then_some("k");
        let problem = if !sent_ok {
            Some(format!(
                "sent {:?}",
                seen.iter()
                    .map(|r| (
                        r.method.clone(),
                        r.path.clone(),
                        r.header("X-API-Key").map(str::to_string)
                    ))
                    .collect::<Vec<_>>()
            ))
        } else {
            match (result, want["error"].as_str()) {
                (Err(e), Some(kind)) => (!kind_matches(&e, kind)).then(|| format!("{e:?}")),
                (Ok(b), None) => {
                    let mut got = serde_json::to_value(&b).unwrap();
                    let request_id = got.as_object_mut().unwrap().remove("request_id");
                    for price in got["prices"].as_array_mut().unwrap() {
                        let price = price.as_object_mut().unwrap();
                        if price
                            .get("variants")
                            .is_some_and(|v| v == &serde_json::json!([]))
                        {
                            price.remove("variants");
                        }
                    }
                    (as_floats(&got) != as_floats(&want["billing"])
                        || request_id.as_ref() != Some(&want["request_id"]))
                    .then(|| format!("got {got} with request id {request_id:?}"))
                }
                (got, _) => Some(format!("{got:?}")),
            }
        };
        if let Some(p) = problem {
            failures.push(format!("{}: {p}, want {want}", name(case)));
        }
    }
    report("billing", failures);
}

#[tokio::test]
async fn feedback() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "feedback") {
        if skipped(case).is_some() {
            continue;
        }
        let want = &case["expect"];
        if want["invalid"].as_bool() == Some(true) {
            failures.push(format!(
                "{}: Rust refuses nothing before sending feedback; skip it",
                name(case)
            ));
            continue;
        }
        let args = &case["args"];
        let target: FeedbackTarget = serde_json::from_value(args["target"].clone()).unwrap();
        let results: Vec<FeedbackResultLabel> = if args["results"].is_null() {
            Vec::new()
        } else {
            serde_json::from_value(args["results"].clone()).unwrap()
        };
        let opts = FeedbackOptions {
            results,
            comment: args["comment"].as_str().map(str::to_string),
            ..Default::default()
        };
        let server = start(Script::Replies(vec![reply_for(case)])).await;
        let keyed_case = case["keyed"].as_bool().unwrap();
        let client = Client::with_options(Options {
            api_key: Some(if keyed_case { "k" } else { "" }.into()),
            base_url: Some(server.base_url.clone()),
            max_retries: Some(0),
            ..Default::default()
        })
        .unwrap();
        let result = client
            .feedback_with(&target, args["rating"].as_str().unwrap(), &opts)
            .await;
        let seen = server.requests();
        let sent_ok = seen.len() == 1
            && seen[0].method == "POST"
            && Some(seen[0].path.as_str()) == want["path"].as_str()
            && seen[0].query.is_empty()
            && serde_json::from_slice::<Value>(&seen[0].body).ok().as_ref() == Some(&want["sent"])
            && seen[0].header("X-API-Key") == keyed_case.then_some("k");
        let problem = if !sent_ok {
            Some(format!(
                "sent {:?}",
                seen.iter()
                    .map(|r| (
                        r.method.clone(),
                        r.path.clone(),
                        String::from_utf8_lossy(&r.body).to_string()
                    ))
                    .collect::<Vec<_>>()
            ))
        } else {
            match (result, want["error"].as_str()) {
                (Err(e), Some(kind)) => (!kind_matches(&e, kind)).then(|| format!("{e:?}")),
                (Ok(id), None) => {
                    (Some(id.as_str()) != want["id"].as_str()).then(|| format!("got id {id:?}"))
                }
                (got, _) => Some(format!("{got:?}")),
            }
        };
        if let Some(p) = problem {
            failures.push(format!("{}: {p}, want {want}", name(case)));
        }
    }
    report("feedback", failures);
}

#[tokio::test]
async fn identity() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "identity") {
        let keyed_case = case["keyed"].as_bool().unwrap();
        let replies = if case["body"].is_null() {
            Vec::new()
        } else {
            vec![reply_for(case)]
        };
        let server = start(Script::Replies(replies)).await;
        let client = Client::with_options(Options {
            api_key: Some(if keyed_case { "k" } else { "" }.into()),
            base_url: Some(server.base_url.clone()),
            max_retries: Some(0),
            ..Default::default()
        })
        .unwrap();
        let want = &case["expect"];
        let result = client.identity().await;
        let seen = server.requests();
        let problem = match want["path"].as_str() {
            None => match (&result, seen.is_empty()) {
                (Err(e @ Error::Auth(api)), true)
                    if kind_matches(e, want["error"].as_str().unwrap())
                        && api.code.as_deref() == Some("missing_api_key") =>
                {
                    None
                }
                _ => Some(format!("sent {} requests, got {result:?}", seen.len())),
            },
            Some(path) => {
                let sent_ok = seen.len() == 1
                    && seen[0].method == "GET"
                    && seen[0].path == path
                    && seen[0].query.is_empty()
                    && seen[0].body.is_empty()
                    && seen[0].header("X-API-Key") == Some("k");
                if !sent_ok {
                    Some(format!(
                        "sent {:?}",
                        seen.iter()
                            .map(|r| (r.method.clone(), r.path.clone()))
                            .collect::<Vec<_>>()
                    ))
                } else {
                    match (result, want["error"].as_str()) {
                        (Err(e), Some(kind)) => (!kind_matches(&e, kind)).then(|| format!("{e:?}")),
                        (Ok(identity), None) => {
                            let mut got = serde_json::to_value(&identity).unwrap();
                            let request_id = got.as_object_mut().unwrap().remove("request_id");
                            (got != want["identity"]
                                || request_id.as_ref() != Some(&want["request_id"]))
                            .then(|| format!("got {got} with request id {request_id:?}"))
                        }
                        (got, _) => Some(format!("{got:?}")),
                    }
                }
            }
        };
        if let Some(p) = problem {
            failures.push(format!("{}: {p}, want {want}", name(case)));
        }
    }
    report("identity", failures);
}

#[tokio::test]
async fn options() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "options") {
        if skipped(case).is_some() {
            continue;
        }
        let value = &case["value"];
        let client_scope = case["scope"] == "client";
        let mut client_opts = Options {
            api_key: Some("k".into()),
            ..Default::default()
        };
        let mut req = RequestOptions::default();
        let mut query = "q".to_string();
        let mut search = SearchOptions::default();
        let option = case["option"].as_str().unwrap();
        match option {
            "max_retries" => {
                let n = value.as_u64().map(|n| n as u32);
                if client_scope {
                    client_opts.max_retries = n;
                } else {
                    req.max_retries = n;
                }
            }
            "timeout" => {
                let t = value.as_f64().map(Duration::from_secs_f64);
                // No retries: a 1 ms deadline can time out after reaching the
                // server, and a retry would count a second request. This
                // checks the value is accepted, not the retries.
                client_opts.max_retries = Some(0);
                if client_scope {
                    client_opts.timeout = t;
                } else {
                    req.timeout = t;
                }
            }
            "headers" => {
                let h: HashMap<String, String> = serde_json::from_value(value.clone()).unwrap();
                if client_scope {
                    client_opts.headers = h;
                } else {
                    req.headers = h;
                }
            }
            "query" => query = value.as_str().unwrap().to_string(),
            "disable_cards" => search.disable_cards = value.as_bool().unwrap_or(false),
            other => {
                failures.push(format!("{}: no Rust mapping for {other}", name(case)));
                continue;
            }
        }
        let valid = case["valid"].as_bool().unwrap();
        let server = start(ok_both()).await;
        client_opts.base_url = Some(server.base_url.clone());
        let client = match Client::with_options(client_opts) {
            Ok(c) => c,
            Err(e) => {
                if valid || !is_invalid_for(&Err::<(), _>(e.clone()), &case["param"]) {
                    failures.push(format!("{}: with_options: {e:?}", name(case)));
                }
                continue;
            }
        };
        if client_scope && !valid {
            failures.push(format!("{}: with_options accepted it", name(case)));
            continue;
        }
        search.request = req;
        let got = client.search_with(&query, &search).await;
        let ok = if valid {
            // A real socket can outlast a 1 ms deadline; the value was still
            // accepted, which is what this checks.
            (option == "timeout" && matches!(&got, Err(e) if e.is_timeout()))
                || (got.is_ok() && server.count() == 1)
        } else {
            is_invalid_for(&got, &case["param"]) && server.count() == 0
        };
        if !ok {
            failures.push(format!(
                "{}: {:?} requests={}",
                name(case),
                got.err(),
                server.count()
            ));
        }
    }
    report("options", failures);
}

fn opt_string(v: &Value) -> Option<String> {
    v.as_str().map(str::to_string)
}

#[tokio::test]
async fn search_body() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "search_body") {
        if skipped(case).is_some() {
            continue;
        }
        let mut opts = SearchOptions::default();
        for (wire, v) in case["options"].as_object().unwrap() {
            match wire.as_str() {
                "mode" => opts.mode = opt_string(v),
                "site" => opts.site = opt_string(v),
                "exclude_domains" => {
                    opts.exclude_domains = Some(serde_json::from_value(v.clone()).unwrap())
                }
                "published_after" => opts.published_after = opt_string(v),
                "published_before" => opts.published_before = opt_string(v),
                "acquired_after" => opts.acquired_after = opt_string(v),
                "acquired_before" => opts.acquired_before = opt_string(v),
                "query_time" => opts.query_time = opt_string(v),
                "objective" => opts.objective = opt_string(v),
                "snippet_max_length" => opts.snippet_max_length = v.as_u64().map(|n| n as u32),
                "max_results" => opts.max_results = v.as_u64().map(|n| n as u32),
                "disable_cards" => opts.disable_cards = v.as_bool().unwrap(),
                "max_images" => opts.max_images = v.as_u64().map(|n| n as u32),
                "moderation" => opts.moderation = opt_string(v),
                other => failures.push(format!("{}: no Rust mapping for {other}", name(case))),
            }
        }
        let server = start(ok_both()).await;
        let got = keyed(&server)
            .search_with(case["query"].as_str().unwrap(), &opts)
            .await;
        let sent = only_body(&server);
        if got.is_err() || sent != case["sent"] {
            failures.push(format!("{}: {:?} sent {sent}", name(case), got.err()));
        }
    }
    report("search_body", failures);
}

#[tokio::test]
async fn fetch_body() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "fetch_body") {
        if skipped(case).is_some() {
            continue;
        }
        let mut opts = FetchOptions::default();
        for (wire, v) in case["options"].as_object().unwrap() {
            let n = v.as_u64().map(|n| n as u32);
            match wire.as_str() {
                "max_chars" => opts.max_chars = n,
                "prompt" => opts.prompt = opt_string(v),
                "schema" => opts.schema = Some(v.clone()),
                "links" => opts.links = n,
                "images" => opts.images = n,
                "max_age_hours" => opts.max_age_hours = v.as_f64(),
                other => failures.push(format!("{}: no Rust mapping for {other}", name(case))),
            }
        }
        let server = start(ok_both()).await;
        let got = keyed(&server)
            .fetch_with(&["https://example.com"], &opts)
            .await;
        let mut sent = only_body(&server);
        // JSON numbers compare by value: 24.0 and 24 are the same number, but
        // not equal as `Value`s.
        let mut want = case["sent"].clone();
        for body in [&mut want, &mut sent] {
            if let Some(hours) = body["retrieval"]["max_age_hours"].as_f64() {
                body["retrieval"]["max_age_hours"] = hours.into();
            }
        }
        if got.is_err() || sent != want {
            failures.push(format!("{}: {:?} sent {sent}", name(case), got.err()));
        }
    }
    report("fetch_body", failures);
}

#[tokio::test]
async fn session_id() {
    header_option("session_id", "x-keenable-session-id").await;
}

#[tokio::test]
async fn client_model() {
    header_option("client_model", "x-keenable-client-model").await;
}

/// Runs the cases of an option sent as a header: `section` is its fixture
/// section and its name in the body, which it must never be in.
async fn header_option(section: &str, header: &str) {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, section) {
        if skipped(case).is_some() {
            continue;
        }
        let server = start(ok_both()).await;
        let keyed_case = case["keyed"].as_bool().unwrap();
        let client = Client::with_options(Options {
            api_key: Some(if keyed_case { "k" } else { "" }.into()),
            base_url: Some(server.base_url.clone()),
            headers: serde_json::from_value(case["default_headers"].clone()).unwrap(),
            ..Default::default()
        })
        .unwrap();
        let request = RequestOptions {
            headers: serde_json::from_value(case["headers"].clone()).unwrap(),
            ..Default::default()
        };
        let value = opt_string(&case["value"]);
        let (session_id, client_model) = if section == "session_id" {
            (value, None)
        } else {
            (opt_string(&case["session_id"]), value)
        };
        let got = if case["endpoint"] == "fetch" {
            let opts = FetchOptions {
                session_id,
                client_model,
                request,
                ..Default::default()
            };
            client
                .fetch_with(["https://example.com/"], &opts)
                .await
                .map(|_| ())
        } else {
            let opts = SearchOptions {
                session_id,
                client_model,
                request,
                ..Default::default()
            };
            client.search_with("q", &opts).await.map(|_| ())
        };
        let seen = server.requests();
        let ok = if case["invalid"].as_bool().unwrap() {
            is_invalid(&got) && seen.is_empty()
        } else {
            let values = |name: &str| -> Vec<String> {
                seen.first()
                    .map(|r| {
                        r.headers
                            .iter()
                            .filter(|(k, _)| k.eq_ignore_ascii_case(name))
                            .map(|(_, v)| v.clone())
                            .collect()
                    })
                    .unwrap_or_default()
            };
            let want: Vec<String> = case["header"]
                .as_str()
                .map(String::from)
                .into_iter()
                .collect();
            let session_ok = case["session_id"].is_null()
                || values("x-keenable-session-id")
                    == case["session_header"]
                        .as_str()
                        .map(String::from)
                        .into_iter()
                        .collect::<Vec<_>>();
            let extras_ok = case["sent_headers"]
                .as_object()
                .unwrap()
                .iter()
                .all(|(name, value)| values(name) == [value.as_str().unwrap().to_string()]);
            got.is_ok()
                && seen.len() == 1
                && seen[0].path == case["path"].as_str().unwrap()
                && values(header) == want
                && session_ok
                && extras_ok
                && only_body(&server).get(section).is_none()
        };
        if !ok {
            failures.push(format!(
                "{}: {:?} sent {:?}",
                name(case),
                got.err(),
                seen.iter()
                    .map(|r| (r.path.clone(), r.headers.clone()))
                    .collect::<Vec<_>>()
            ));
        }
    }
    report(section, failures);
}

fn only_body(server: &Server) -> Value {
    let seen = server.requests();
    match seen.as_slice() {
        [one] => serde_json::from_slice(&one.body).unwrap_or(Value::Null),
        _ => Value::Null,
    }
}

#[tokio::test]
async fn tool_call() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "tool_call") {
        let server = start(ok_both()).await;
        let got = keyed(&server)
            .run_tool_call("keenable_search", case["arguments"].as_str().unwrap())
            .await;
        let ok = if case["invalid"].as_bool().unwrap() {
            is_invalid(&got) && server.count() == 0
        } else {
            got.is_ok() && only_body(&server) == case["sent"]
        };
        if !ok {
            failures.push(format!(
                "{}: {:?} sent {}",
                name(case),
                got.err(),
                only_body(&server)
            ));
        }
    }
    report("tool_call", failures);
}

#[tokio::test]
async fn tool_fetch() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "tool_fetch") {
        let body = serde_json::json!({"results": case["results"]}).to_string();
        let server = start(Script::Replies(vec![Reply::new(200, &body)])).await;
        let refuse: Vec<String> = case["refuse"]
            .as_array()
            .unwrap()
            .iter()
            .map(|u| u.as_str().unwrap().to_string())
            .collect();
        let opts = crate::ToolCallOptions::default()
            .allow_url(move |url| !refuse.iter().any(|r| r == url));
        let got = keyed(&server)
            .run_tool_call_with(
                "keenable_fetch",
                serde_json::json!({"urls": case["urls"]}),
                &opts,
            )
            .await;
        let mut problems = Vec::new();
        if case["invalid"].as_bool().unwrap() {
            if !is_invalid(&got) || server.count() != 0 {
                problems.push(format!("{got:?}, {} request(s)", server.count()));
            }
        } else {
            match &got {
                Ok(text) => {
                    let sent = &only_body(&server)["urls"];
                    if *sent != case["sent"] {
                        problems.push(format!("sent {sent}"));
                    }
                    let blocks: Vec<&str> = text.split("\n\n").collect();
                    for want in case["blocks"].as_array().unwrap() {
                        let want = want.as_str().unwrap();
                        if !blocks.contains(&want) {
                            problems.push(format!("no block {want:?} in {text:?}"));
                        }
                    }
                }
                Err(e) => problems.push(format!("{e:?}")),
            }
        }
        if !problems.is_empty() {
            failures.push(format!("{}: {}", name(case), problems.join("; ")));
        }
    }
    report("tool_fetch", failures);
}

#[tokio::test]
async fn tool_search() {
    let fixture = fixture();
    let reply = fixture["search_reply"].as_str().unwrap().to_string();
    let mut failures = Vec::new();
    for case in cases(&fixture, "tool_search") {
        let server = start(Script::Replies(vec![Reply::new(200, &reply)])).await;
        let refuse: Vec<String> = case["refuse"]
            .as_array()
            .unwrap()
            .iter()
            .map(|u| u.as_str().unwrap().to_string())
            .collect();
        let asked = std::sync::Arc::new(std::sync::Mutex::new(Vec::<String>::new()));
        let mut opts = crate::ToolCallOptions::default();
        if case["policy"].as_bool().unwrap() {
            let seen = asked.clone();
            opts = opts.allow_url(move |url| {
                seen.lock().unwrap().push(url.to_string());
                !refuse.iter().any(|r| r == url)
            });
        }
        let got = keyed(&server)
            .run_tool_call_with(
                "keenable_search",
                case["arguments"].as_str().unwrap(),
                &opts,
            )
            .await;
        let mut problems = Vec::new();
        let asked = asked.lock().unwrap().clone();
        let want_asked: Vec<&str> = case["asked"]
            .as_array()
            .unwrap()
            .iter()
            .map(|u| u.as_str().unwrap())
            .collect();
        if asked != want_asked {
            problems.push(format!("asked {asked:?}"));
        }
        if case["invalid"].as_bool().unwrap() {
            let want = if want_asked.is_empty() {
                "keenable_search: this URL query is not one the SDK would fetch; search with words instead"
            } else {
                "keenable_search: the host's URL policy does not allow this URL; search with words instead"
            };
            let message_ok = matches!(&got, Err(crate::Error::InvalidRequest(e)) if e.msg == want);
            if !is_invalid(&got) || !message_ok || server.count() != 0 {
                problems.push(format!("{got:?}, {} request(s)", server.count()));
            }
        } else if let Err(e) = &got {
            problems.push(format!("{e:?}"));
        } else if only_body(&server)["query"] != case["query"] {
            problems.push(format!("sent {}", only_body(&server)));
        }
        if !problems.is_empty() {
            failures.push(format!("{}: {}", name(case), problems.join("; ")));
        }
    }
    report("tool_search", failures);
}

#[tokio::test]
async fn tool_error() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "tool_error") {
        let mut reply = Reply::new(
            case["status"].as_u64().unwrap_or(200) as u16,
            case["json"].as_str().unwrap_or(""),
        );
        for (k, v) in case["headers"].as_object().into_iter().flatten() {
            reply = reply.header(k, v.as_str().unwrap());
        }
        let server = start(Script::Replies(vec![reply])).await;
        let client = Client::with_options(Options {
            api_key: Some("k".into()),
            base_url: Some(server.base_url.clone()),
            max_retries: Some(0),
            ..Default::default()
        })
        .unwrap();
        let got = client
            .run_tool_call(
                case["tool"].as_str().unwrap(),
                case["arguments"].as_str().unwrap(),
            )
            .await;
        let Err(err) = got else {
            failures.push(format!("{}: no error", name(case)));
            continue;
        };
        let text = crate::tool_error_result(&err);
        let Ok(Value::Object(mut result)) = serde_json::from_str::<Value>(&text) else {
            failures.push(format!("{}: not a JSON object: {text}", name(case)));
            continue;
        };
        let want = case["expect"].as_object().unwrap();
        if !want.contains_key("message") {
            match result.remove("message") {
                Some(Value::String(m)) if !m.trim().is_empty() => {}
                other => failures.push(format!("{}: message {other:?}", name(case))),
            }
        }
        if &result != want {
            failures.push(format!("{}: got {text}", name(case)));
        }
    }
    report("tool_error", failures);
}

#[tokio::test]
async fn fetch_options_do_not_bypass_the_url_refusal() {
    let server = start(ok_both()).await;
    let opts = FetchOptions {
        max_chars: Some(10),
        max_age_hours: Some(0.0),
        ..Default::default()
    };
    let got = keyed(&server)
        .fetch_with(["http://127.0.0.1/"], &opts)
        .await;
    assert!(is_invalid(&got) && server.count() == 0, "{got:?}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn deadline() {
    let fixture = fixture();
    let section = &fixture["deadline"];
    let slack = Duration::from_secs_f64(section["slack"].as_f64().unwrap());
    let mut failures = Vec::new();
    for case in section["cases"].as_array().unwrap() {
        if skipped(case).is_some() {
            continue;
        }
        let interval = Duration::from_secs_f64(case["interval"].as_f64().unwrap());
        let base = deadline_server(
            case["phase"].as_str().unwrap(),
            interval,
            case["pieces"].as_u64().unwrap() as usize,
        )
        .await;
        let timeout = Duration::from_secs_f64(case["timeout"].as_f64().unwrap());
        let client = Client::with_options(Options {
            api_key: Some(String::new()),
            base_url: Some(base),
            timeout: Some(timeout),
            max_retries: Some(0),
            ..Default::default()
        })
        .unwrap();
        let started = Instant::now();
        let got = client.search("q").await;
        let elapsed = started.elapsed();
        let problem = if case["outcome"] == "timeout" {
            let low = timeout.saturating_sub(Duration::from_millis(50));
            match &got {
                Err(e) if e.is_timeout() && elapsed >= low && elapsed <= timeout + slack => None,
                _ => Some(format!("{got:?} after {elapsed:?}")),
            }
        } else {
            match &got {
                Ok(r) if r.results.is_empty() && elapsed < timeout => None,
                _ => Some(format!("{got:?} after {elapsed:?}")),
            }
        };
        if let Some(p) = problem {
            failures.push(format!("{}: {p}", name(case)));
        }
    }
    report("deadline", failures);
}

fn webhook_monitor(data: &crate::WebhookEventData) -> Value {
    match (&data.monitor, &data.live_monitor) {
        (None, None) => Value::Null,
        (None, Some(m)) => {
            let schedule = match &m.schedule {
                None => Value::Null,
                Some(crate::LiveSchedule::Live) => json!("live"),
                Some(crate::LiveSchedule::Interval(interval)) => {
                    json!({"interval": interval, "cron": null, "timezone": null})
                }
                Some(crate::LiveSchedule::Cron { cron, timezone }) => {
                    json!({"interval": null, "cron": cron, "timezone": timezone})
                }
            };
            json!({
                "version": "v2", "id": m.id, "status": m.status, "schedule": schedule,
                "max_results": m.max_results, "min_importance": m.min_importance, "snippet_max_length": m.snippet_max_length,
                "deleted_at": m.deleted_at, "restorable_until": m.restorable_until,
            })
        }
        (Some(m), None) => json!({
            "version": "v1", "id": m.id, "status": m.status, "type": m.monitor_type,
            "schedule": m.schedule.as_ref().map(|s| json!({
                "type": s.schedule_type, "value": s.value, "timezone": s.timezone,
            })),
        }),
        (Some(_), Some(_)) => panic!("an event decoded both a v1 and a v2 monitor"),
    }
}

#[test]
fn webhook() {
    let fixture = fixture();
    let mut failures = Vec::new();
    for case in cases(&fixture, "webhook") {
        let mut headers = reqwest::header::HeaderMap::new();
        for (k, v) in case["headers"].as_object().unwrap() {
            headers.insert(
                reqwest::header::HeaderName::from_bytes(k.as_bytes()).unwrap(),
                reqwest::header::HeaderValue::from_str(v.as_str().unwrap()).unwrap(),
            );
        }
        let opts = crate::WebhookOptions {
            tolerance: Some(Duration::from_secs_f64(case["tolerance"].as_f64().unwrap())),
            now: Some(std::time::UNIX_EPOCH + Duration::from_secs(case["now"].as_u64().unwrap())),
        };
        let got = crate::verify_webhook_with(
            case["body"].as_str().unwrap().as_bytes(),
            &headers,
            case["secret"].as_str().unwrap(),
            &opts,
        );
        let ok = match (&got, case["valid"].as_bool().unwrap()) {
            (Ok(event), true) => {
                if event.event_type == "monitor.delivered" {
                    let d = event.data.delivery.as_ref().expect("delivery");
                    assert!(event.data.monitor.is_none() && event.data.live_monitor.is_none());
                    assert_eq!(d.id, "dlv_41");
                    assert_eq!(
                        d.results[0].source_url.as_deref(),
                        Some("https://example.com/feed")
                    );
                    assert_eq!(d.results[0].duplicates, 2);
                    assert_eq!(d.next_cursor.as_deref(), Some("dlv_41.50"));
                    assert_eq!(
                            d.next_url.as_deref(),
                            Some("https://api.keenable.ai/v2/monitors/mon_test01/deliveries/dlv_41?cursor=dlv_41.50")
                        );
                    let usage = d.usage.as_ref().expect("usage");
                    let items: Vec<_> = usage
                        .items
                        .iter()
                        .map(|i| (i.sku.as_str(), i.quantity))
                        .collect();
                    assert_eq!(
                        items,
                        vec![("monitors.delivery", 1), ("monitors.extra_result", 5)]
                    );
                    assert_eq!(usage.total.amount_decimal, "0.007");
                }
                assert_eq!(
                    webhook_monitor(&event.data),
                    case["monitor"],
                    "{}",
                    name(case)
                );
                case["type"].as_str() == Some(event.event_type.as_str())
            }
            (Err(Error::WebhookVerification(_)), false) => true,
            _ => false,
        };
        if !ok {
            failures.push(format!("{}: {got:?}", name(case)));
        }
    }
    report("webhook", failures);
}
