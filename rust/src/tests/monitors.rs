//! Monitors and verify_webhook against a local server.

use std::collections::HashMap;

use serde_json::{json, Value};

use super::server::{start, Reply, Script};
use super::*;
use crate::{
    BulkFilter, Error, LiveGetParams, MonitorBulkParams, MonitorCreateParams, MonitorListParams,
    MonitorPageParams, MonitorPageTarget, MonitorResultsParams, MonitorRunOutputError,
    MonitorScheduleParams, MonitorSearchParams, MonitorUpdateParams, MonitorVersionsParams,
    MonitorWebhookParams,
};

fn monitor() -> Value {
    json!({
        "id": "mon_1", "object": "monitor", "name": "LLM releases", "status": "active",
        "search": {"query": "new open-weights LLM releases", "max_results": 10, "include_domains": null,
                   "exclude_domains": ["example.com"], "content": {"text": true}},
        "schedule": {"type": "cron", "value": "0 9 * * 1-5", "timezone": "Europe/Paris"},
        "output_schema": null,
        "webhook": {"url": "https://hooks.example.com/k", "events": ["monitor.result.found"], "secret": "whsec_abc"},
        "metadata": {"team": "research"},
        "last_run_at": null, "next_run_at": "2026-11-18T08:00:00Z",
        "upcoming_runs": ["2026-11-18T08:00:00Z"],
        "created_at": "2026-11-17T10:00:00Z", "updated_at": "2026-11-17T10:00:00Z"
    })
}

fn result() -> Value {
    json!({
        "url": "https://example.org/a", "title": "A model", "author": null,
        "published_at": "2026-11-17T09:00:00Z", "acquired_at": "2026-11-17T09:05:00Z",
        "image": null, "matched_at": "2026-11-17T09:10:00Z",
        "published_at_source": "declared", "summary": "A lab released a model.", "importance": 4,
        "kind": "news", "source_type": "original"
    })
}

fn run() -> Value {
    json!({
        "id": "mrun_1", "object": "monitor_run", "monitor_id": "mon_1", "status": "completed",
        "results": [result()], "changes": null,
        "output": {"structured": {"n": 1}, "text": null, "grounding": []},
        "error": null, "created_at": "2026-11-17T10:00:00Z",
        "started_at": "2026-11-17T10:00:01Z", "ended_at": "2026-11-17T10:00:09Z"
    })
}

fn ok(status: u16, body: Value) -> Reply {
    Reply::new(status, &body.to_string())
}

fn body(seen: &super::server::Seen) -> Value {
    serde_json::from_slice(&seen.body).unwrap()
}

#[tokio::test]
async fn create_sends_the_body_and_an_idempotency_key() {
    let server = start(Script::Replies(vec![ok(201, monitor())])).await;
    let client = keyed(&server);
    let m = client
        .monitors_v1()
        .create(&MonitorCreateParams {
            search: MonitorSearchParams {
                exclude_domains: Some(vec!["x.com".into()]),
                content_text: Some(true),
                ..MonitorSearchParams::new("new open-weights LLM releases")
            },
            name: Some("LLM releases".into()),
            schedule: Some(MonitorScheduleParams {
                schedule_type: "cron".into(),
                value: Some("0 9 * * 1-5".into()),
                timezone: Some("Europe/Paris".into()),
            }),
            webhook: Some(MonitorWebhookParams {
                url: Some("https://hooks.example.com/k".into()),
                events: Some(vec!["monitor.result.found".into()]),
            }),
            metadata: Some(HashMap::from([("team".into(), "research".into())])),
            ..Default::default()
        })
        .await
        .unwrap();
    let seen = &server.requests()[0];
    assert_eq!(seen.method, "POST");
    assert_eq!(seen.path, "/v1/monitors");
    assert_eq!(seen.header("X-API-Key"), Some("k"));
    assert_eq!(seen.header("Idempotency-Key").map(str::len), Some(36));
    assert_eq!(
        body(seen),
        json!({
            "search": {"query": "new open-weights LLM releases", "exclude_domains": ["x.com"], "content": {"text": true}},
            "name": "LLM releases",
            "schedule": {"type": "cron", "value": "0 9 * * 1-5", "timezone": "Europe/Paris"},
            "webhook": {"url": "https://hooks.example.com/k", "events": ["monitor.result.found"]},
            "metadata": {"team": "research"}
        })
    );
    assert_eq!(m.id, "mon_1");
    let search = m.search.unwrap();
    assert!(search.content_text);
    assert_eq!(
        search.exclude_domains,
        Some(vec!["example.com".to_string()])
    );
    assert_eq!(m.monitor_type, "search");
    assert!(m.page.is_none());
    assert_eq!(m.webhook.unwrap().secret.as_deref(), Some("whsec_abc"));
    assert_eq!(
        m.schedule.unwrap().timezone.as_deref(),
        Some("Europe/Paris")
    );
    assert_eq!(m.metadata.unwrap()["team"], "research");
    assert_eq!(m.raw["id"], json!("mon_1"));
}

#[tokio::test]
async fn create_retries_with_the_same_key() {
    let server = start(Script::Replies(vec![
        ok(503, json!({})),
        ok(201, monitor()),
    ]))
    .await;
    keyed(&server)
        .monitors_v1()
        .create(&MonitorCreateParams {
            search: MonitorSearchParams::new("q"),
            idempotency_key: Some("key-1".into()),
            ..Default::default()
        })
        .await
        .unwrap();
    let seen = server.requests();
    assert_eq!(seen.len(), 2);
    assert!(seen
        .iter()
        .all(|r| r.header("Idempotency-Key") == Some("key-1")));
}

#[tokio::test]
async fn create_needs_a_query_and_monitors_need_a_key() {
    let server = start(Script::Replies(vec![ok(201, monitor())])).await;
    let err = keyed(&server)
        .monitors_v1()
        .create(&MonitorCreateParams::default())
        .await
        .unwrap_err();
    assert!(matches!(err, Error::InvalidRequest(_)));
    let keyless = Client::with_options(Options {
        api_key: Some(String::new()),
        base_url: Some(server.base_url.clone()),
        ..Default::default()
    })
    .unwrap();
    let err = keyless.monitors_v1().get("mon_1").await.unwrap_err();
    assert!(matches!(err, Error::Auth(_)));
    assert_eq!(
        err.api_error().unwrap().code.as_deref(),
        Some("missing_api_key")
    );
    assert_eq!(server.count(), 0);
}

#[tokio::test]
async fn list_all_follows_the_cursor() {
    let mut second = monitor();
    second["id"] = json!("mon_2");
    let server = start(Script::Replies(vec![
        ok(
            200,
            json!({"data": [monitor()], "has_more": true, "next_cursor": "c1"}),
        ),
        ok(
            200,
            json!({"data": [second], "has_more": false, "next_cursor": null}),
        ),
    ]))
    .await;
    let client = keyed(&server);
    let monitors = client.monitors_v1();
    let mut pager = monitors.list_all(&MonitorListParams {
        status: Some("active".into()),
        metadata: HashMap::from([("team".into(), "research".into())]),
        limit: Some(1),
        ..Default::default()
    });
    let mut ids = Vec::new();
    while let Some(m) = pager.next().await.unwrap() {
        ids.push(m.id);
    }
    assert_eq!(ids, ["mon_1", "mon_2"]);
    let seen = server.requests();
    assert_eq!(
        seen[0].query,
        [
            ("status".to_string(), "active".to_string()),
            ("metadata[team]".to_string(), "research".to_string()),
            ("limit".to_string(), "1".to_string()),
        ]
    );
    assert!(seen[1]
        .query
        .contains(&("cursor".to_string(), "c1".to_string())));
}

#[tokio::test]
async fn paths_get_delete_update_pause_resume() {
    let server = start(Script::Replies(vec![ok(200, monitor())])).await;
    let client = keyed(&server);
    let monitors = client.monitors_v1();
    monitors.get("mon/1").await.unwrap();
    monitors.delete("mon_1").await.unwrap();
    monitors
        .update(
            "mon_1",
            &MonitorUpdateParams {
                name: Some(Some("New".into())),
                schedule: Some(None),
                search: Some(MonitorSearchParams {
                    max_results: Some(5),
                    ..Default::default()
                }),
                ..Default::default()
            },
        )
        .await
        .unwrap();
    monitors.pause("mon_1").await.unwrap();
    monitors.resume("mon_1").await.unwrap();
    monitors
        .update(
            "mon_1",
            &MonitorUpdateParams {
                name: Some(None),
                ..Default::default()
            },
        )
        .await
        .unwrap();
    let seen = server.requests();
    assert_eq!(seen[0].path, "/v1/monitors/mon%2F1");
    assert_eq!(seen[1].method, "DELETE");
    assert_eq!(seen[2].method, "PATCH");
    assert_eq!(
        body(&seen[2]),
        json!({"name": "New", "schedule": null, "search": {"max_results": 5}})
    );
    assert_eq!(body(&seen[3]), json!({"status": "paused"}));
    assert_eq!(body(&seen[4]), json!({"status": "active"}));
    assert_eq!(body(&seen[5]), json!({"name": null}));
}

#[tokio::test]
async fn unsafe_calls_are_not_retried_on_a_5xx() {
    let server = start(Script::Replies(vec![ok(503, json!({}))])).await;
    let client = keyed(&server);
    let monitors = client.monitors_v1();
    assert!(monitors
        .update(
            "mon_1",
            &MonitorUpdateParams {
                name: Some(Some("x".into())),
                ..Default::default()
            }
        )
        .await
        .is_err());
    assert!(monitors.trigger("mon_1").await.is_err());
    assert!(monitors
        .bulk(
            "pause",
            &MonitorBulkParams {
                ids: Some(vec!["mon_1".into()]),
                ..Default::default()
            }
        )
        .await
        .is_err());
    assert_eq!(server.count(), 3);
}

#[tokio::test]
async fn trigger_is_retried_on_a_429() {
    let mut queued = run();
    queued["status"] = json!("queued");
    queued["results"] = Value::Null;
    let server = start(Script::Replies(vec![ok(429, json!({})), ok(200, queued)])).await;
    let r = keyed(&server).monitors_v1().trigger("mon_1").await.unwrap();
    let seen = server.requests();
    assert_eq!(seen.len(), 2);
    assert_eq!(seen[0].path, "/v1/monitors/mon_1/trigger");
    assert_eq!(r.status, "queued");
    assert_eq!(r.results, None);
}

#[tokio::test]
async fn reads() {
    let mut hit = result();
    hit["id"] = json!("h1");
    hit["same_story"] = json!(2);
    let delivery = json!({
        "id": "evt_1", "type": "monitor.result.found", "url": "https://hooks.example.com/k",
        "created_at": "2026-11-17T10:00:00Z", "attempts": 2, "delivered_at": null,
        "last_error": "HTTP 500", "next_attempt_at": null
    });
    let page = |items: Value| json!({"data": items, "has_more": false, "next_cursor": null});
    let server = start(Script::Replies(vec![
        ok(200, page(json!([run()]))),
        ok(200, run()),
        ok(200, page(json!([hit]))),
        ok(200, page(json!([delivery]))),
        ok(200, json!({"total": 3, "by_status": {"active": 2}, "by_schedule": {"manual": 3}})),
        ok(200, json!({"action": "pause", "affected": 1, "ids": ["mon_1"], "dry_run": true, "has_more": false, "not_found": ["mon_x"]})),
    ]))
    .await;
    let client = keyed(&server);
    let monitors = client.monitors_v1();
    let runs = monitors
        .runs(
            "mon_1",
            &MonitorPageParams {
                limit: Some(5),
                cursor: Some("r0".into()),
            },
        )
        .await
        .unwrap();
    let r = monitors.run("mon_1", "mrun_1").await.unwrap();
    let results = monitors
        .results(
            "mon_1",
            &MonitorResultsParams {
                min_importance: Some(4),
                ..Default::default()
            },
        )
        .await
        .unwrap();
    let deliveries = monitors
        .deliveries("mon_1", &MonitorPageParams::default())
        .await
        .unwrap();
    let stats = monitors.stats().await.unwrap();
    let bulk = monitors
        .bulk(
            "pause",
            &MonitorBulkParams {
                ids: Some(vec!["mon_1".into(), "mon_x".into()]),
                filter: Some(BulkFilter {
                    status: Some("active".into()),
                    name: Some(String::new()),
                    metadata: Some(HashMap::new()),
                }),
                ..Default::default()
            },
        )
        .await
        .unwrap();
    let seen = server.requests();
    let paths: Vec<&str> = seen.iter().map(|r| r.path.as_str()).collect();
    assert_eq!(
        paths,
        [
            "/v1/monitors/mon_1/runs",
            "/v1/monitors/mon_1/runs/mrun_1",
            "/v1/monitors/mon_1/results",
            "/v1/monitors/mon_1/deliveries",
            "/v1/monitors/stats",
            "/v1/monitors/bulk",
        ]
    );
    assert_eq!(
        seen[0].query,
        [
            ("limit".to_string(), "5".to_string()),
            ("cursor".to_string(), "r0".to_string())
        ]
    );
    assert_eq!(
        seen[2].query,
        [("min_importance".to_string(), "4".to_string())]
    );
    assert_eq!(
        body(&seen[5]),
        json!({"action": "pause", "dry_run": true, "ids": ["mon_1", "mon_x"], "filter": {"status": "active"}})
    );
    assert_eq!(runs.data[0].monitor_id, "mon_1");
    assert_eq!(r.results.as_ref().unwrap()[0].importance, Some(4));
    assert_eq!(r.output.as_ref().unwrap().structured, Some(json!({"n": 1})));
    assert_eq!(results.data[0].id.as_deref(), Some("h1"));
    assert_eq!(results.data[0].same_story, Some(2));
    assert_eq!(results.data[0].source_type.as_deref(), Some("original"));
    assert_eq!(deliveries.data[0].last_error.as_deref(), Some("HTTP 500"));
    assert_eq!(stats.by_status["active"], 2);
    assert!(bulk.dry_run);
    assert_eq!(bulk.not_found, ["mon_x"]);
}

#[tokio::test]
async fn bulk_checks_its_arguments() {
    let server = start(Script::Replies(vec![ok(200, json!({}))])).await;
    let client = keyed(&server);
    let ids = MonitorBulkParams {
        ids: Some(vec!["mon_1".into()]),
        ..Default::default()
    };
    assert!(matches!(
        client.monitors_v1().bulk("archive", &ids).await,
        Err(Error::InvalidRequest(_))
    ));
    assert!(matches!(
        client
            .monitors_v1()
            .bulk("pause", &MonitorBulkParams::default())
            .await,
        Err(Error::InvalidRequest(_))
    ));
    let empty = MonitorBulkParams {
        filter: Some(BulkFilter {
            status: Some(String::new()),
            name: Some(String::new()),
            metadata: Some(Default::default()),
        }),
        ..Default::default()
    };
    assert!(matches!(
        client.monitors_v1().bulk("pause", &empty).await,
        Err(Error::InvalidRequest(_))
    ));
    assert_eq!(server.count(), 0);
}

#[tokio::test]
async fn dot_ids_are_refused() {
    let server = start(Script::Replies(vec![ok(200, monitor())])).await;
    let client = keyed(&server);
    let monitors = client.monitors_v1();
    for id in [".", ".."] {
        assert!(matches!(
            monitors.get(id).await,
            Err(Error::InvalidRequest(_))
        ));
        assert!(matches!(
            monitors.delete(id).await,
            Err(Error::InvalidRequest(_))
        ));
    }
    assert_eq!(server.count(), 0);
}

const WEBHOOK_BODY: &str = r#"{"id":"msg_2nY8kTestVector01","type":"monitor.result.found","created_at":"2026-11-17T17:20:00Z","data":{"monitor_id":"mon_test01","result":{"url":"https://example.com/news/1","title":"Open weights model released","author":null,"published_at":"2026-11-17T16:00:00Z","acquired_at":"2026-11-17T16:05:00Z","image":null,"matched_at":"2026-11-17T16:10:00Z","published_at_source":"declared","summary":"A lab released an open-weights model.","importance":4,"kind":"news","source_type":"original"}},"metadata":{"team":"research"}}"#;
const WEBHOOK_SECRET: &str = "whsec_a2VlbmFibGUtbW9uaXRvcnMtd2ViaG9vay10ZXN0ISE=";

fn webhook_headers() -> reqwest::header::HeaderMap {
    let mut h = reqwest::header::HeaderMap::new();
    h.insert("webhook-id", "msg_2nY8kTestVector01".parse().unwrap());
    h.insert("webhook-timestamp", "1763400000".parse().unwrap());
    h.insert(
        "webhook-signature",
        "v1,ifN2KIni7msErjuVooGtcP9OlWfUymaJfl41PUpTBMc="
            .parse()
            .unwrap(),
    );
    h
}

#[test]
fn verify_webhook_with_the_known_vector() {
    let event = crate::verify_webhook_with(
        WEBHOOK_BODY.as_bytes(),
        &webhook_headers(),
        WEBHOOK_SECRET,
        &crate::WebhookOptions {
            now: Some(std::time::UNIX_EPOCH + std::time::Duration::from_secs(1_763_400_000)),
            ..Default::default()
        },
    )
    .unwrap();
    assert_eq!(event.id, "msg_2nY8kTestVector01");
    assert_eq!(event.event_type, "monitor.result.found");
    assert_eq!(event.data.monitor_id, "mon_test01");
    let result = event.data.result.unwrap();
    assert_eq!(result.url, "https://example.com/news/1");
    assert_eq!(result.importance, Some(4));
    assert_eq!(event.metadata.unwrap()["team"], "research");
}

#[test]
fn verify_webhook_refuses_a_stale_delivery_by_the_clock() {
    let err = crate::verify_webhook(WEBHOOK_BODY.as_bytes(), &webhook_headers(), WEBHOOK_SECRET)
        .unwrap_err();
    assert!(matches!(err, Error::WebhookVerification(_)));
    assert_eq!(err.sdk_code(), "webhook_verification");
}

#[test]
fn verify_webhook_refuses_an_empty_key_and_a_long_timestamp() {
    let opts = crate::WebhookOptions {
        now: Some(std::time::UNIX_EPOCH + std::time::Duration::from_secs(1_763_400_000)),
        ..Default::default()
    };
    let err =
        crate::verify_webhook_with(WEBHOOK_BODY.as_bytes(), &webhook_headers(), "whsec_", &opts)
            .unwrap_err();
    assert!(matches!(err, Error::WebhookVerification(_)));
    let mut headers = webhook_headers();
    headers.insert("webhook-timestamp", "1".repeat(400).parse().unwrap());
    let err = crate::verify_webhook_with(WEBHOOK_BODY.as_bytes(), &headers, WEBHOOK_SECRET, &opts)
        .unwrap_err();
    assert!(matches!(err, Error::WebhookVerification(_)));
    assert!(err.to_string().contains("not a Unix time"));
}

fn page_monitor() -> Value {
    let mut m = monitor();
    m["id"] = json!("mon_p");
    m["type"] = json!("page");
    m["search"] = Value::Null;
    m["page"] = json!({"url": "https://example.com/pricing", "watch_for": "plan prices", "sensitivity": "meaningful"});
    m["webhook"] = Value::Null;
    m["status"] = json!("disabled");
    m["disabled_reason"] = json!({"code": "data_policy", "message": "The organization turned on zero data retention."});
    m
}

fn diff() -> Value {
    json!({"previous_at": "2026-11-17T08:00:00Z", "ratio": 0.12,
           "added": ["Pro: $30/month"], "removed": ["Pro: $25/month"]})
}

fn page_run() -> Value {
    let mut r = run();
    r["id"] = json!("mrun_p");
    r["monitor_id"] = json!("mon_p");
    r["results"] = json!([]);
    r["changes"] = json!({
        "changed": true, "notified": true, "baseline": false, "version": 3, "source": "live",
        "summary": "The Pro plan went from $25 to $30 a month.", "items": ["Pro: $30/month"],
        "diff": diff()
    });
    r["output"] = json!({
        "structured": null, "text": null, "grounding": [], "fresh": false,
        "error": {"code": "output_invalid", "message": "missing field price"}
    });
    r
}

fn version() -> Value {
    json!({
        "id": "ver_3", "object": "page_version", "version": 3, "fetched_at": "2026-11-18T08:00:00Z",
        "title": "Pricing", "source": "live", "notified": true,
        "summary": "The Pro plan went from $25 to $30 a month.", "items": ["Pro: $30/month"],
        "diff": diff()
    })
}

#[tokio::test]
async fn create_a_page_monitor() {
    let server = start(Script::Replies(vec![ok(201, page_monitor())])).await;
    let client = keyed(&server);
    let m = client
        .monitors_v1()
        .create(&MonitorCreateParams {
            monitor_type: Some("page".into()),
            page: Some(MonitorPageTarget {
                watch_for: Some("plan prices".into()),
                sensitivity: Some("any".into()),
                ..MonitorPageTarget::new("https://example.com/pricing")
            }),
            schedule: Some(MonitorScheduleParams {
                schedule_type: "interval".into(),
                value: Some("10m".into()),
                timezone: None,
            }),
            ..Default::default()
        })
        .await
        .unwrap();
    assert_eq!(
        body(&server.requests()[0]),
        json!({
            "type": "page",
            "page": {"url": "https://example.com/pricing", "watch_for": "plan prices", "sensitivity": "any"},
            "schedule": {"type": "interval", "value": "10m"}
        })
    );
    assert_eq!(m.monitor_type, "page");
    assert!(m.search.is_none());
    assert_eq!(
        m.page,
        Some(MonitorPageTarget {
            url: "https://example.com/pricing".into(),
            watch_for: Some("plan prices".into()),
            sensitivity: Some("meaningful".into()),
        })
    );
    assert_eq!(m.disabled_reason.unwrap().code, "data_policy");
}

#[tokio::test]
async fn create_sends_type_search_when_given() {
    let server = start(Script::Replies(vec![ok(201, monitor())])).await;
    keyed(&server)
        .monitors_v1()
        .create(&MonitorCreateParams {
            monitor_type: Some("search".into()),
            search: MonitorSearchParams::new("q"),
            ..Default::default()
        })
        .await
        .unwrap();
    assert_eq!(
        body(&server.requests()[0]),
        json!({"type": "search", "search": {"query": "q"}})
    );
}

#[tokio::test]
async fn create_checks_the_kind_of_monitor() {
    let server = start(Script::Replies(vec![ok(201, monitor())])).await;
    let client = keyed(&server);
    let page = || Some(MonitorPageTarget::new("https://example.com"));
    let cases = [
        MonitorCreateParams {
            monitor_type: Some("page".into()),
            ..Default::default()
        },
        MonitorCreateParams {
            monitor_type: Some("page".into()),
            page: Some(MonitorPageTarget::new(" ")),
            ..Default::default()
        },
        MonitorCreateParams {
            monitor_type: Some("page".into()),
            page: page(),
            search: MonitorSearchParams::new("q"),
            ..Default::default()
        },
        MonitorCreateParams {
            search: MonitorSearchParams::new("q"),
            page: page(),
            ..Default::default()
        },
        MonitorCreateParams {
            monitor_type: Some("feed".into()),
            search: MonitorSearchParams::new("q"),
            ..Default::default()
        },
    ];
    for params in &cases {
        let err = client.monitors_v1().create(params).await.unwrap_err();
        assert!(matches!(err, Error::InvalidRequest(_)), "{params:?}");
    }
    assert_eq!(server.count(), 0);
}

#[tokio::test]
async fn update_sends_page() {
    let server = start(Script::Replies(vec![ok(200, page_monitor())])).await;
    let client = keyed(&server);
    client
        .monitors_v1()
        .update(
            "mon_p",
            &MonitorUpdateParams {
                page: Some(MonitorPageTarget {
                    watch_for: Some(String::new()),
                    sensitivity: Some("any".into()),
                    ..Default::default()
                }),
                ..Default::default()
            },
        )
        .await
        .unwrap();
    client
        .monitors_v1()
        .update(
            "mon_p",
            &MonitorUpdateParams {
                page: Some(MonitorPageTarget::new("https://example.com/plans")),
                ..Default::default()
            },
        )
        .await
        .unwrap();
    let seen = server.requests();
    assert_eq!(
        body(&seen[0]),
        json!({"page": {"watch_for": null, "sensitivity": "any"}})
    );
    assert_eq!(
        body(&seen[1]),
        json!({"page": {"url": "https://example.com/plans"}})
    );
}

#[tokio::test]
async fn a_page_run_has_changes_and_output() {
    let mut bare = run();
    bare["output"] = json!({"structured": null, "error": "output_failed"});
    let server = start(Script::Replies(vec![
        ok(200, page_run()),
        ok(200, run()),
        ok(200, bare),
    ]))
    .await;
    let client = keyed(&server);
    let r = client.monitors_v1().run("mon_p", "mrun_p").await.unwrap();
    let changes = r.changes.unwrap();
    assert!(changes.changed && changes.notified && !changes.baseline);
    assert_eq!(changes.version, Some(3));
    assert_eq!(changes.source.as_deref(), Some("live"));
    assert_eq!(changes.items, ["Pro: $30/month"]);
    let d = changes.diff.unwrap();
    assert_eq!(d.ratio, Some(0.12));
    assert_eq!(d.removed, ["Pro: $25/month"]);
    let output = r.output.unwrap();
    assert!(!output.fresh);
    let error = output.error.unwrap();
    assert_eq!(
        (error.code.as_str(), error.message.as_str()),
        ("output_invalid", "missing field price")
    );

    let search = client.monitors_v1().run("mon_1", "mrun_1").await.unwrap();
    assert!(search.changes.is_none());
    let output = search.output.unwrap();
    assert!(output.fresh && output.error.is_none());

    let bare = client.monitors_v1().run("mon_1", "mrun_2").await.unwrap();
    let error: MonitorRunOutputError = bare.output.unwrap().error.unwrap();
    assert_eq!(error.code, "output_failed");
    assert_eq!(error.message, "");
}

#[tokio::test]
async fn versions() {
    let mut first = version();
    first["id"] = json!("ver_1");
    first["version"] = json!(1);
    first["notified"] = json!(false);
    first["summary"] = Value::Null;
    first["items"] = json!([]);
    first["diff"] = Value::Null;
    let server = start(Script::Replies(vec![ok(
        200,
        json!({"data": [version(), first], "has_more": true, "next_cursor": "ver_1"}),
    )]))
    .await;
    let client = keyed(&server);
    let list = client
        .monitors_v1()
        .versions(
            "mon_p",
            &MonitorVersionsParams {
                limit: Some(2),
                cursor: Some("ver_4".into()),
            },
        )
        .await
        .unwrap();
    let seen = server.requests();
    assert_eq!(seen[0].method, "GET");
    assert_eq!(seen[0].path, "/v1/monitors/mon_p/versions");
    assert_eq!(
        seen[0].query,
        [
            ("limit".to_string(), "2".to_string()),
            ("cursor".to_string(), "ver_4".to_string())
        ]
    );
    assert!(list.has_more);
    assert_eq!(list.next_cursor.as_deref(), Some("ver_1"));
    let v = &list.data[0];
    assert_eq!(
        (v.version, v.source.as_str(), v.notified),
        (3, "live", true)
    );
    assert_eq!(v.diff.as_ref().unwrap().added, ["Pro: $30/month"]);
    assert!(list.data[1].diff.is_none() && list.data[1].items.is_empty());
    let err = client
        .monitors_v1()
        .versions("..", &Default::default())
        .await
        .unwrap_err();
    assert!(matches!(err, Error::InvalidRequest(_)));
    assert_eq!(server.count(), 1);
}

#[test]
fn verify_webhook_reads_a_page_changed() {
    use base64::Engine;
    use hmac::Mac;
    let body = json!({
        "id": "msg_change1", "type": "monitor.page.changed", "created_at": "2026-11-18T08:00:05Z",
        "data": {"monitor_id": "mon_p", "run": page_run()}, "metadata": null
    })
    .to_string();
    let key = base64::engine::general_purpose::STANDARD
        .decode(WEBHOOK_SECRET.trim_start_matches("whsec_"))
        .unwrap();
    let mut mac = hmac::Hmac::<sha2::Sha256>::new_from_slice(&key).unwrap();
    mac.update(format!("msg_change1.1763452805.{body}").as_bytes());
    let signature = base64::engine::general_purpose::STANDARD.encode(mac.finalize().into_bytes());
    let mut h = reqwest::header::HeaderMap::new();
    h.insert("webhook-id", "msg_change1".parse().unwrap());
    h.insert("webhook-timestamp", "1763452805".parse().unwrap());
    h.insert(
        "webhook-signature",
        format!("v1,{signature}").parse().unwrap(),
    );
    let event = crate::verify_webhook_with(
        body.as_bytes(),
        &h,
        WEBHOOK_SECRET,
        &crate::WebhookOptions {
            now: Some(std::time::UNIX_EPOCH + std::time::Duration::from_secs(1_763_452_805)),
            ..Default::default()
        },
    )
    .unwrap();
    assert_eq!(event.event_type, "monitor.page.changed");
    assert!(event.data.result.is_none());
    let changes = event.data.run.unwrap().changes.unwrap();
    assert_eq!(
        changes.summary.as_deref(),
        Some("The Pro plan went from $25 to $30 a month.")
    );
}

fn live_monitor() -> Value {
    json!({
        "id": "mon_a", "name": "bank openings", "status": "active",
        "search": {"query": "bank openings", "objective": null, "exclude_domains": null, "moderation": "moderate"},
        "schedule": {"cron": "0 8 * * *", "timezone": "Europe/London"},
        "webhook": {"url": "https://example.com/hook", "events": ["monitor.delivered"], "secret": "whsec_x"},
        "max_results": null, "min_importance": "notable",
        "last_delivery_at": null, "next_delivery_at": "2026-12-07T08:00:00Z",
        "created_at": "2026-12-06T12:00:00Z", "updated_at": "2026-12-06T12:00:00Z"
    })
}

#[tokio::test]
async fn live_monitor_create_and_read_delivery_page() {
    let delivery = json!({
        "id": "dlv_9", "delivered_at": "2026-12-06T12:00:00Z",
        "results": [{"id": "r", "url": "https://example.com/a", "title": "A", "snippet": "S",
                     "matched_at": "2026-12-06T12:00:00Z", "importance": "major"}],
        "truncated": false, "next_cursor": null, "next_url": null,
        "reason": "insufficient_credits", "webhook_status": "sent", "webhook_status_code": 200
    });
    let server = start(Script::Replies(vec![
        ok(201, live_monitor()),
        ok(200, json!({"data": [delivery], "has_more": false})),
    ]))
    .await;
    let client = keyed(&server);
    let params = crate::LiveCreateParams {
        search: crate::LiveSearch {
            query: "bank openings".into(),
            exclude_domains: Some(vec!["x.com".into()]),
            ..Default::default()
        },
        schedule: Some(crate::LiveSchedule::Cron {
            cron: "0 8 * * *".into(),
            timezone: Some("Europe/London".into()),
        }),
        webhook: Some(crate::LiveWebhook {
            url: "https://example.com/hook".into(),
            headers: Some(HashMap::from([("Authorization".into(), "Bearer k".into())])),
            ..Default::default()
        }),
        max_results: Some(None),
        min_importance: Some("notable".into()),
        ..Default::default()
    };
    let monitor = client
        .monitors()
        .create(&params, Some("retry-key"))
        .await
        .unwrap();
    assert_eq!(monitor.search.query, "bank openings");
    assert_eq!(monitor.max_results, None);
    assert_eq!(monitor.min_importance, "notable");
    let printed = format!("{monitor:?}");
    assert!(!printed.contains("whsec_x"), "{printed}");
    assert!(printed.contains("mon_a"), "{printed}");
    assert!(!printed.contains("raw"), "{printed}");
    assert_eq!(monitor.raw["webhook"]["secret"], "whsec_x");
    assert_eq!(monitor.webhook.unwrap().secret.as_deref(), Some("whsec_x"));
    let page = client
        .monitors()
        .deliveries(&monitor.id, Some("dlv_8"), None)
        .await
        .unwrap();
    assert_eq!(page.data[0].id, "dlv_9");
    assert_eq!(
        monitor.schedule,
        Some(crate::LiveSchedule::Cron {
            cron: "0 8 * * *".into(),
            timezone: Some("Europe/London".into())
        })
    );
    assert_eq!(page.data[0].results[0].importance, "major");
    assert_eq!(page.data[0].reason.as_deref(), Some("insufficient_credits"));
    let requests = server.requests();
    assert_eq!(requests[0].path, "/v2/monitors");
    assert_eq!(requests[0].header("Idempotency-Key"), Some("retry-key"));
    assert_eq!(
        body(&requests[0]),
        json!({
            "search": {"query": "bank openings", "exclude_domains": ["x.com"]},
            "schedule": {"cron": "0 8 * * *", "timezone": "Europe/London"},
            "webhook": {"url": "https://example.com/hook", "headers": {"Authorization": "Bearer k"}},
            "max_results": null,
            "min_importance": "notable"
        })
    );
    assert!(requests[1]
        .path
        .starts_with("/v2/monitors/mon_a/deliveries"));
    assert_eq!(
        requests[1].query,
        vec![("after".to_string(), "dlv_8".to_string())]
    );
}

#[tokio::test]
async fn live_monitor_update_sends_live_and_nulls() {
    let server = start(Script::Replies(vec![ok(200, live_monitor())])).await;
    let client = keyed(&server);
    let fields = serde_json::Map::from_iter([
        (
            "schedule".to_string(),
            serde_json::to_value(crate::LiveSchedule::Live).unwrap(),
        ),
        ("max_results".to_string(), json!(5)),
        ("snippet_max_length".to_string(), Value::Null),
    ]);
    client.monitors().update("mon_a", fields).await.unwrap();
    let requests = server.requests();
    assert_eq!(requests[0].method, "PATCH");
    assert_eq!(requests[0].path, "/v2/monitors/mon_a");
    assert_eq!(
        body(&requests[0]),
        json!({"schedule": "live", "max_results": 5, "snippet_max_length": null})
    );
}

#[tokio::test]
async fn live_bulk_create_and_delivery_cursor() {
    let server = start(Script::Replies(vec![
        ok(201, json!({"data": [live_monitor()]})),
        ok(
            200,
            json!({
                "results": [{"id": "r", "url": "https://example.com", "source_url": "https://example.com/feed"}],
                "next_cursor": "dlv_12.100",
                "next_url": "https://api.keenable.ai/v2/monitors/mon_a/deliveries/dlv_12?cursor=dlv_12.100"
            }),
        ),
    ]))
    .await;
    let client = keyed(&server);
    let params = crate::LiveCreateParams {
        search: crate::LiveSearch {
            query: "banks".into(),
            ..Default::default()
        },
        ..Default::default()
    };
    let created = client
        .monitors()
        .create_many(&[params], Some("retry-1"))
        .await
        .unwrap();
    assert_eq!(created.data[0].id, "mon_a");
    let rest = client
        .monitors()
        .delivery_page("mon_a", "dlv_12", "dlv_12.50")
        .await
        .unwrap();
    assert_eq!(rest.next_cursor.as_deref(), Some("dlv_12.100"));
    assert_eq!(
        rest.next_url.as_deref(),
        Some("https://api.keenable.ai/v2/monitors/mon_a/deliveries/dlv_12?cursor=dlv_12.100")
    );
    assert_eq!(
        rest.results[0].source_url.as_deref(),
        Some("https://example.com/feed")
    );
    let requests = server.requests();
    assert_eq!(requests[0].header("Idempotency-Key"), Some("retry-1"));
    assert_eq!(
        body(&requests[0])["monitors"][0]["search"]["query"],
        "banks"
    );
    assert_eq!(requests[1].path, "/v2/monitors/mon_a/deliveries/dlv_12");
    assert_eq!(
        requests[1].query,
        vec![("cursor".to_string(), "dlv_12.50".to_string())]
    );
}

#[test]
fn live_result_cap_round_trip() {
    for (field, value) in [
        ("", Value::Null),
        ("max_results", Value::Null),
        ("max_results", json!(17)),
        ("snippet_max_length", json!(500)),
        ("schedule", json!("live")),
        ("schedule", json!({"interval": "6h"})),
        ("schedule", json!({"cron": "0 9 * * 1-5"})),
    ] {
        let mut request = serde_json::json!({"search":{"query":"topic"}});
        if !field.is_empty() {
            request[field] = value;
        }
        let parsed: crate::LiveCreateParams = serde_json::from_value(request.clone()).unwrap();
        assert_eq!(serde_json::to_value(parsed).unwrap(), request);
    }
}

#[test]
fn live_schedule_decodes_live_and_refuses_other_strings() {
    let live: crate::LiveSchedule = serde_json::from_value(json!("live")).unwrap();
    assert!(live.is_live());
    let every: crate::LiveSchedule = serde_json::from_value(json!({"interval": "15m"})).unwrap();
    assert_eq!(every, crate::LiveSchedule::Interval("15m".into()));
    assert!(!every.is_live());
    let cron: crate::LiveSchedule =
        serde_json::from_value(json!({"cron": "0 9 * * 1-5", "timezone": "UTC"})).unwrap();
    assert_eq!(
        cron,
        crate::LiveSchedule::Cron {
            cron: "0 9 * * 1-5".into(),
            timezone: Some("UTC".into())
        }
    );
    assert!(serde_json::from_value::<crate::LiveSchedule>(json!("weekly")).is_err());
    let mut body = live_monitor();
    body["schedule"] = json!("live");
    body["snippet_max_length"] = json!(500);
    let monitor: crate::LiveMonitor = serde_json::from_value(body).unwrap();
    assert_eq!(monitor.schedule, Some(crate::LiveSchedule::Live));
    assert_eq!(monitor.snippet_max_length, Some(500));
    let params = crate::LiveCreateParams {
        search: crate::LiveSearch {
            query: "topic".into(),
            ..Default::default()
        },
        ..Default::default()
    };
    assert_eq!(
        serde_json::to_value(params).unwrap(),
        json!({"search": {"query": "topic"}})
    );
}

#[tokio::test]
async fn live_delete_returns_the_deleted_monitors() {
    let mut deleted = live_monitor();
    deleted["status"] = json!("deleted");
    deleted["next_delivery_at"] = Value::Null;
    deleted["deleted_at"] = json!("2026-12-08T00:00:00Z");
    deleted["restorable_until"] = json!("2027-01-07T00:00:00Z");
    let server = start(Script::Replies(vec![
        ok(200, deleted.clone()),
        ok(
            200,
            json!({"affected": ["mon_a"], "not_found": [], "data": [deleted]}),
        ),
    ]))
    .await;
    let client = keyed(&server);
    let one = client.monitors().delete("mon_a").await.unwrap();
    assert_eq!(one.status, "deleted");
    assert_eq!(one.deleted_at.as_deref(), Some("2026-12-08T00:00:00Z"));
    assert_eq!(
        one.restorable_until.as_deref(),
        Some("2027-01-07T00:00:00Z")
    );
    assert_eq!(one.next_delivery_at, None);
    let many = client
        .monitors()
        .delete_many(serde_json::Map::from_iter([(
            "ids".to_string(),
            json!(["mon_a"]),
        )]))
        .await
        .unwrap();
    assert_eq!(many.affected, vec!["mon_a".to_string()]);
    assert!(many.not_found.is_empty());
    assert_eq!(
        many.data[0].deleted_at.as_deref(),
        Some("2026-12-08T00:00:00Z")
    );
    let requests = server.requests();
    assert_eq!(requests[0].method, "DELETE");
    assert_eq!(requests[0].path, "/v2/monitors/mon_a");
    assert_eq!(requests[1].method, "DELETE");
    assert_eq!(requests[1].path, "/v2/monitors");
}

#[tokio::test]
async fn live_delete_many_returns_deleted_monitors() {
    let timestamp = "2026-12-09T18:01:20Z";
    let server = start(Script::Replies(vec![ok(
        200,
        json!({
            "affected": ["m"], "not_found": [],
            "data": [{"id":"m", "status":"deleted", "deleted_at":timestamp}]
        }),
    )]))
    .await;
    let client = keyed(&server);
    let selector = serde_json::Map::from_iter([("ids".into(), json!(["m"]))]);
    let result = client.monitors().delete_many(selector).await.unwrap();
    assert_eq!(result.data.len(), 1);
    assert_eq!(result.data[0].deleted_at.as_deref(), Some(timestamp));
    assert_eq!(result.data[0].status, "deleted");
}

#[test]
fn live_schedule_round_trips_as_the_literal() {
    let schedule: crate::LiveSchedule = serde_json::from_value(json!("live")).unwrap();
    assert!(schedule.is_live());
    assert_eq!(serde_json::to_value(schedule).unwrap(), json!("live"));
}

#[tokio::test]
async fn live_deliveries_refuse_a_page_without_a_data_list() {
    for page in [
        json!({"has_more": true}),
        json!({"data": null, "has_more": true}),
        json!({"data": {"id": "dlv_1"}}),
    ] {
        let server = start(Script::Replies(vec![ok(200, page.clone())])).await;
        let err = keyed(&server)
            .monitors()
            .deliveries("mon_a", None, None)
            .await
            .unwrap_err();
        match err {
            Error::Api(e) => assert_eq!(e.status_code, 200, "{page}"),
            other => panic!("{page}: {other:?}"),
        }
    }
    let server = start(Script::Replies(vec![ok(
        200,
        json!({"data": [], "has_more": false}),
    )]))
    .await;
    let page = keyed(&server)
        .monitors()
        .deliveries("mon_a", None, None)
        .await
        .unwrap();
    assert!(page.data.is_empty() && !page.has_more);
}

#[tokio::test]
async fn live_deliveries_with_sends_order_and_before() {
    let empty = || ok(200, json!({"data": [], "has_more": false}));
    let server = start(Script::Replies(vec![empty(), empty()])).await;
    let client = keyed(&server);
    let p = crate::LiveDeliveriesParams {
        before: Some("dlv_42".into()),
        order: Some(crate::LiveDeliveryOrder::Desc),
        limit: Some(5),
        ..Default::default()
    };
    client
        .monitors()
        .deliveries_with("mon_a", &p)
        .await
        .unwrap();
    client
        .monitors()
        .deliveries_with("mon_a", &Default::default())
        .await
        .unwrap();
    let requests = server.requests();
    assert!(requests[0]
        .path
        .starts_with("/v2/monitors/mon_a/deliveries"));
    let mut query = requests[0].query.clone();
    query.sort();
    assert_eq!(
        query,
        vec![
            ("before".to_string(), "dlv_42".to_string()),
            ("limit".to_string(), "5".to_string()),
            ("order".to_string(), "desc".to_string()),
        ]
    );
    assert!(requests[1].query.is_empty());
    assert_eq!(crate::LiveDeliveryOrder::Asc.as_str(), "asc");
}

#[test]
fn live_usage_skips_items_that_are_not_objects() {
    let usage: crate::LiveUsage = serde_json::from_value(json!({
        "items": [null, {"sku": "monitors.delivery", "quantity": 1,
                         "price": {"amount": 0.002, "amount_decimal": "0.002", "currency": "usd"}}, "x"],
        "total": {"amount": 0.002, "amount_decimal": "0.002", "currency": "usd"}
    }))
    .unwrap();
    assert_eq!(usage.items.len(), 1);
    assert_eq!(usage.items[0].sku, "monitors.delivery");
    let none: crate::LiveUsage = serde_json::from_value(json!({
        "items": null,
        "total": {"amount": 0, "amount_decimal": "0", "currency": "usd"}
    }))
    .unwrap();
    assert!(none.items.is_empty());
}

#[tokio::test]
async fn live_list_refuses_a_page_without_a_data_list() {
    for page in [
        json!({"has_more": true}),
        json!({"data": null, "has_more": true}),
        json!({"data": {"id": "mon_a"}}),
    ] {
        let server = start(Script::Replies(vec![ok(200, page.clone())])).await;
        let err = keyed(&server)
            .monitors()
            .list(&MonitorListParams::default())
            .await
            .unwrap_err();
        match err {
            Error::Api(e) => assert_eq!(e.status_code, 200, "{page}"),
            other => panic!("{page}: {other:?}"),
        }
    }
    let server = start(Script::Replies(vec![ok(
        200,
        json!({"data": [], "has_more": false}),
    )]))
    .await;
    let page = keyed(&server)
        .monitors()
        .list(&MonitorListParams::default())
        .await
        .unwrap();
    assert!(page.data.is_empty() && !page.has_more);
}

#[tokio::test]
async fn v1_monitor_debug_leaves_out_the_webhook_secret() {
    let server = start(Script::Replies(vec![
        ok(201, monitor()),
        ok(200, json!({"data": [monitor()], "has_more": false})),
    ]))
    .await;
    let client = keyed(&server);
    let monitor = client
        .monitors_v1()
        .create(&MonitorCreateParams {
            search: MonitorSearchParams::new("q"),
            ..Default::default()
        })
        .await
        .unwrap();
    assert_eq!(monitor.raw["webhook"]["secret"], "whsec_abc");
    assert_eq!(
        monitor.webhook.as_ref().unwrap().secret.as_deref(),
        Some("whsec_abc")
    );
    let printed = format!("{monitor:?} {monitor:#?} {:?}", monitor.webhook);
    assert!(!printed.contains("whsec_abc"), "{printed}");
    assert!(printed.contains("mon_1"), "{printed}");
    assert!(printed.contains("hooks.example.com"), "{printed}");
    let page = client
        .monitors_v1()
        .list(&MonitorListParams::default())
        .await
        .unwrap();
    let printed = format!("{page:?}");
    assert!(!printed.contains("whsec_abc"), "{printed}");
    assert!(printed.contains("mon_1"), "{printed}");
}

#[tokio::test]
async fn live_create_many_debug_leaves_out_the_webhook_secrets() {
    let server = start(Script::Replies(vec![ok(
        201,
        json!({"data": [live_monitor()]}),
    )]))
    .await;
    let page = keyed(&server)
        .monitors()
        .create_many(
            &[crate::LiveCreateParams {
                search: crate::LiveSearch {
                    query: "bank openings".into(),
                    ..Default::default()
                },
                ..Default::default()
            }],
            None,
        )
        .await
        .unwrap();
    assert_eq!(page.raw["data"][0]["webhook"]["secret"], "whsec_x");
    let printed = format!("{page:?}");
    assert!(!printed.contains("whsec_x"), "{printed}");
    assert!(printed.contains("mon_a"), "{printed}");
}

#[tokio::test]
async fn live_pages_refuse_rows_that_are_not_objects() {
    for row in [Value::Null, json!("dlv_1"), json!(3), json!(["dlv_1"])] {
        let page = json!({"data": [row], "has_more": true, "request_id": "req-1"});
        let server = start(Script::Replies(vec![ok(200, page.clone()), ok(200, page)])).await;
        let client = keyed(&server);
        let errs = [
            client
                .monitors()
                .deliveries("mon_a", None, None)
                .await
                .unwrap_err(),
            client
                .monitors()
                .list(&MonitorListParams::default())
                .await
                .unwrap_err(),
        ];
        for err in errs {
            match err {
                Error::Api(e) => {
                    assert_eq!(e.status_code, 200);
                    assert_eq!(e.request_id.as_deref(), Some("req-1"));
                    assert!(
                        e.message().contains("each entry of data must be an object"),
                        "{}",
                        e.message()
                    );
                }
                other => panic!("{row}: {other:?}"),
            }
        }
    }
}

#[tokio::test]
async fn malformed_replies_keep_the_status_and_advise_on_writes() {
    let pending = json!({"status": "pending", "request_id": "req-body"});
    let server = start(Script::Replies(vec![
        ok(202, pending.clone()),
        ok(202, pending),
        ok(200, json!({"not_found": []})),
    ]))
    .await;
    let client = keyed(&server);
    let reads = [
        client
            .monitors()
            .deliveries("mon_a", None, None)
            .await
            .unwrap_err(),
        client
            .monitors()
            .list(&MonitorListParams::default())
            .await
            .unwrap_err(),
    ];
    for err in reads {
        match err {
            Error::Api(e) => {
                assert_eq!(e.status_code, 202);
                assert_eq!(e.request_id.as_deref(), Some("req-body"));
                assert!(e.message().contains("Retry the request"), "{}", e.message());
            }
            other => panic!("{other:?}"),
        }
    }
    let mut selector = serde_json::Map::new();
    selector.insert("ids".into(), json!(["mon_a"]));
    match client.monitors().delete_many(selector).await {
        Err(Error::Api(e)) => {
            let text = e.message().to_string();
            assert!(text.contains("may have been applied"), "{text}");
            assert!(!text.contains("Retry the request"), "{text}");
        }
        other => panic!("{:?}", other.map(|_| ())),
    }
}

fn day(date: &str, deliveries: u64) -> Value {
    json!({
        "date": date, "deliveries": deliveries, "results": deliveries * 2,
        "spend": {"amount": 0.01, "amount_decimal": "0.01", "currency": "usd"}
    })
}

#[tokio::test]
async fn live_list_sends_activity_and_reads_the_counts() {
    let page = json!({
        "data": [{"id": "mon_a", "status": "active", "name": "A"}],
        "has_more": false, "next_cursor": null,
        "activity": {"active": 3, "empty": 4, "with_matches": 5,
                     "by_importance": {"regular": 6, "major": 1}},
        "page_activity": {
            "mon_a": {"deliveries_7d": 9, "last_matches": null, "days": [day("2026-12-18", 1), "junk", day("2026-12-19", 2)]},
            "mon_b": {"deliveries_7d": 0, "last_matches": 2}
        }
    });
    let server = start(Script::Replies(vec![ok(200, page)])).await;
    let client = keyed(&server);
    let monitors = client.monitors();
    let list = monitors
        .list(&MonitorListParams {
            activity: true,
            ..Default::default()
        })
        .await
        .unwrap();
    let seen = &server.requests()[0];
    assert_eq!(seen.path, "/v2/monitors");
    assert!(seen.query.contains(&("activity".into(), "true".into())));
    let totals = list.activity.unwrap();
    assert_eq!(
        (totals.active, totals.empty, totals.with_matches),
        (3, 4, 5)
    );
    assert_eq!(totals.by_importance["regular"], 6);
    assert!(totals.days.is_empty());
    let a = &list.page_activity["mon_a"];
    assert_eq!((a.deliveries_7d, a.last_matches), (9, None));
    assert_eq!(a.days.len(), 2);
    assert_eq!(a.days[1].date, "2026-12-19");
    assert_eq!((a.days[1].deliveries, a.days[1].results), (2, 4));
    assert_eq!(a.days[1].spend.amount_decimal, "0.01");
    let b = &list.page_activity["mon_b"];
    assert_eq!((b.last_matches, b.days.len()), (Some(2), 0));

    monitors.list(&MonitorListParams::default()).await.unwrap();
    assert!(server.requests()[1]
        .query
        .iter()
        .all(|(k, _)| k != "activity"));
}

#[tokio::test]
async fn live_list_all_does_not_send_activity() {
    let server = start(Script::Replies(vec![
        ok(
            200,
            json!({"data": [{"id": "mon_a", "status": "active"}], "has_more": true, "next_cursor": "c1"}),
        ),
        ok(
            200,
            json!({"data": [{"id": "mon_b", "status": "active"}], "has_more": false, "next_cursor": null}),
        ),
    ]))
    .await;
    let client = keyed(&server);
    let mut pager = client.monitors().list_all(&MonitorListParams {
        activity: true,
        ..Default::default()
    });
    while pager.next().await.unwrap().is_some() {}
    let seen = server.requests();
    assert_eq!(seen.len(), 2);
    assert!(seen
        .iter()
        .all(|s| s.query.iter().all(|(k, _)| k != "activity")));
}

#[tokio::test]
async fn live_get_with_activity_reads_the_detail() {
    let with = json!({
        "id": "mon_a", "status": "active",
        "activity": {"active": 1, "empty": 0, "with_matches": 2, "by_importance": {"notable": 2},
                     "days": [day("2026-12-19", 2)]}
    });
    let server = start(Script::Replies(vec![
        ok(200, with),
        ok(200, json!({"id": "mon_a", "status": "active"})),
        ok(
            200,
            json!({"id": "mon_a", "status": "active", "activity": {"active": 1, "empty": 0, "with_matches": 0, "by_importance": {}}}),
        ),
    ]))
    .await;
    let client = keyed(&server);
    let monitors = client.monitors();
    let m = monitors
        .get_with("mon_a", &LiveGetParams { activity: true })
        .await
        .unwrap();
    let seen = server.requests();
    assert_eq!(seen[0].path, "/v2/monitors/mon_a");
    assert!(seen[0].query.contains(&("activity".into(), "true".into())));
    let activity = m.activity.unwrap();
    assert_eq!((activity.active, activity.with_matches), (1, 2));
    assert_eq!(activity.days.len(), 1);

    let plain = monitors.get("mon_a").await.unwrap();
    assert!(plain.activity.is_none());
    assert!(server.requests()[1].query.is_empty());

    let old = monitors
        .get_with("mon_a", &LiveGetParams { activity: true })
        .await
        .unwrap();
    assert!(old.activity.unwrap().days.is_empty());
}
