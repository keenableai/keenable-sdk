//! Live Monitors v2 topic subscriptions, settings and deliveries.
use super::*;
use reqwest::Method;

/// The standing query: the `/v1/search` parameters a monitor uses.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveSearch {
    /// What to watch, in plain words.
    pub query: String,
    /// What the results are for; the monitor's judge reads it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub objective: Option<String>,
    /// Hosts whose pages are never delivered.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exclude_domains: Option<Vec<String>>,
    /// `moderate` (the default) or `strict`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub moderation: Option<String>,
}

/// When deliveries happen: `interval` ("6h", "90m"; from 5m), or `cron` with
/// an optional `timezone`. Omitting the schedule on create selects a ten-minute interval.
#[derive(Clone, Default)]
pub struct LiveSchedule {
    /// Set to true for as-found delivery. Leave the remaining fields empty.
    pub live: bool,
    /// A delivery every N, one unit: `m`, `h`, `d` or `w`.
    pub interval: Option<String>,
    /// Five-field cron expression.
    pub cron: Option<String>,
    /// IANA time zone for `cron`.
    pub timezone: Option<String>,
}

#[derive(Serialize, Deserialize)]
struct TimedSchedule {
    #[serde(skip_serializing_if = "Option::is_none")]
    interval: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cron: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    timezone: Option<String>,
}

impl Serialize for LiveSchedule {
    fn serialize<S: serde::Serializer>(
        &self,
        serializer: S,
    ) -> std::result::Result<S::Ok, S::Error> {
        if self.live {
            if self.interval.is_some() || self.cron.is_some() || self.timezone.is_some() {
                return Err(serde::ser::Error::custom(
                    "live delivery cannot have an interval, cron or timezone",
                ));
            }
            return serializer.serialize_str("live");
        }
        TimedSchedule {
            interval: self.interval.clone(),
            cron: self.cron.clone(),
            timezone: self.timezone.clone(),
        }
        .serialize(serializer)
    }
}

impl<'de> Deserialize<'de> for LiveSchedule {
    fn deserialize<D: serde::Deserializer<'de>>(
        deserializer: D,
    ) -> std::result::Result<Self, D::Error> {
        #[derive(Deserialize)]
        #[serde(untagged)]
        enum Wire {
            Mode(String),
            Timed(TimedSchedule),
        }
        match Wire::deserialize(deserializer)? {
            Wire::Mode(s) if s == "live" => Ok(Self {
                live: true,
                ..Self::default()
            }),
            Wire::Mode(_) => Err(serde::de::Error::custom(
                "expected live or a schedule object",
            )),
            Wire::Timed(t) => Ok(Self {
                live: false,
                interval: t.interval,
                cron: t.cron,
                timezone: t.timezone,
            }),
        }
    }
}

/// Webhook destination and event selection.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveWebhook {
    /// Public HTTPS destination.
    pub url: String,
    /// Subscribed event names; the server default is `monitor.delivered`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub events: Option<Vec<String>>,
    /// Headers sent with every event (up to 10). Write-only, never returned.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub headers: Option<HashMap<String, String>>,
    /// Signing secret, returned only by the call that made it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub secret: Option<String>,
}

fn result_cap<'de, D: serde::Deserializer<'de>>(
    value: D,
) -> std::result::Result<Option<Option<u32>>, D::Error> {
    Option::<u32>::deserialize(value).map(Some)
}

/// Options for creating a topic monitor.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveCreateParams {
    /// Group reports about the same event.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub deduplicate: Option<bool>,
    /// The standing query.
    pub search: LiveSearch,
    /// Display name; defaults to `search.query`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    /// Delivery schedule. Omit to use the ten-minute default.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub schedule: Option<LiveSchedule>,
    /// Webhook settings.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webhook: Option<LiveWebhook>,
    /// Most results per delivery. `None` keeps the default (10);
    /// `Some(None)` sends null: no limit.
    #[serde(
        default,
        deserialize_with = "result_cap",
        skip_serializing_if = "Option::is_none"
    )]
    pub max_results: Option<Option<u32>>,
    /// Deliver only results of this importance or higher: `regular`,
    /// `notable` or `major`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min_importance: Option<String>,
    /// User metadata.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub metadata: Option<HashMap<String, String>>,
}

/// One page in a delivery: a `/v1/search` result plus `id`, `matched_at` and
/// `importance`.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct LiveResult {
    /// Source document from which this result was extracted.
    pub source_url: Option<String>,
    /// Number of repeat reports.
    #[serde(default)]
    pub duplicates: u32,
    /// Original report for a repeat.
    pub duplicate_of: Option<String>,
    /// Result ID.
    pub id: String,
    /// Page URL.
    pub url: String,
    /// Page title.
    #[serde(default)]
    pub title: String,
    /// Snippet, as in search.
    #[serde(default)]
    pub snippet: String,
    /// Publication time, when known.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub published_at: Option<String>,
    /// When Keenable indexed the page.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub acquired_at: Option<String>,
    /// When the monitor matched it.
    #[serde(default)]
    pub matched_at: String,
    /// `regular`, `notable` or `major`.
    #[serde(default)]
    pub importance: String,
}

/// A delivery and its results.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct LiveDelivery {
    /// Frozen cost and SKU quantities for this delivery.
    pub usage: Option<Value>,
    /// Ascending delivery ID; the `after` cursor.
    pub id: String,
    /// Delivery timestamp.
    pub delivered_at: String,
    /// Up to `max_results` results, most important first.
    #[serde(default)]
    pub results: Vec<LiveResult>,
    /// Whether more results were found than `max_results`.
    #[serde(default)]
    pub truncated: bool,
    /// Cursor for the next result page within this delivery.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub next_cursor: Option<String>,
    /// URL for the next result page within this delivery.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub next_url: Option<String>,
    /// Why a delivery is empty when the search did not decide it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    /// `pending`, `sent` or `failed`; `None` without a webhook.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webhook_status: Option<String>,
    /// The receiver's HTTP status on the last attempt.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webhook_status_code: Option<u16>,
}

/// A v2 monitor returned by the API.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveMonitor {
    /// Group reports about the same event.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub deduplicate: Option<bool>,
    /// Monitor ID.
    pub id: String,
    /// Display name.
    #[serde(default)]
    pub name: String,
    /// The standing query.
    #[serde(default)]
    pub search: LiveSearch,
    /// Active, paused or deleted.
    pub status: String,
    /// Why it is paused: `client`, `internal_error` or `insufficient_credits`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub paused_reason: Option<String>,
    /// Delivery schedule. Earlier servers may return null for live delivery.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub schedule: Option<LiveSchedule>,
    /// Webhook settings, when set.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webhook: Option<LiveWebhook>,
    /// Most results per delivery; `None` means no limit.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_results: Option<u32>,
    /// Minimum result importance.
    #[serde(default)]
    pub min_importance: String,
    /// User metadata.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub metadata: Option<HashMap<String, String>>,
    /// Last delivery timestamp.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub last_delivery_at: Option<String>,
    /// Next scheduled delivery.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub next_delivery_at: Option<String>,
    /// Creation timestamp.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub created_at: Option<String>,
    /// Update timestamp.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub updated_at: Option<String>,
    /// Time the monitor was deleted.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub deleted_at: Option<String>,
    /// Restoration deadline, on a deleted monitor.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub restorable_until: Option<String>,
    /// Request ID returned by the server.
    #[serde(skip)]
    pub request_id: Option<String>,
    /// Original JSON.
    #[serde(skip)]
    pub raw: Map<String, Value>,
}

response!(LiveMonitor);

/// Outcome of a collection update or delete.
#[derive(Clone, Default, Deserialize)]
pub struct LiveBulkResult {
    /// Deleted monitor objects when returned by the server.
    #[serde(default)]
    pub data: Vec<LiveMonitor>,
    /// IDs changed by this call.
    pub affected: Vec<String>,
    /// IDs outside the selection.
    pub not_found: Vec<String>,
    /// New webhook secrets returned by updates.
    #[serde(default)]
    pub secrets: Vec<Value>,
}
impl Response for LiveBulkResult {}

/// One continuation page from a delivery.
#[derive(Clone, Deserialize)]
pub struct LiveResultPage {
    /// Results in this page.
    pub results: Vec<LiveResult>,
    /// Cursor for the following page.
    pub next_cursor: Option<String>,
    /// Following page URL.
    pub next_url: Option<String>,
}
impl Response for LiveResultPage {}

/// v2 methods use the same credentials, retry policy and request options as the client.
#[derive(Clone)]
pub struct LiveMonitors<'a>(Monitors<'a>);
impl<'a> LiveMonitors<'a> {
    pub(crate) fn new(client: &'a Client) -> Self {
        Self(Monitors::new(client))
    }
    /// Override the timeout, headers or retry budget for subsequent requests.
    pub fn with_request(&self, opts: RequestOptions) -> Self {
        Self(self.0.with_request(opts))
    }
    /// Create a subscription. Omitting the idempotency key generates one for this call.
    pub async fn create(
        &self,
        p: &LiveCreateParams,
        idempotency_key: Option<&str>,
    ) -> Result<LiveMonitor> {
        let mut call = Call::new(Method::POST, "monitors".into(), true);
        call.headers.insert(
            "Idempotency-Key".into(),
            idempotency_key
                .filter(|k| !k.is_empty())
                .map(ToString::to_string)
                .unwrap_or_else(new_idempotency_key),
        );
        call.body = Some(serde_json::to_value(p).map_err(|e| Error::invalid(e.to_string()))?);
        self.0.send_version(call, "v2").await
    }
    /// Read the next page inside a delivery.
    pub async fn delivery_page(
        &self,
        id: &str,
        delivery_id: &str,
        cursor: &str,
    ) -> Result<LiveResultPage> {
        let path = format!(
            "{}/{}",
            monitor_path(id, &["deliveries"])?,
            segment("delivery_id", delivery_id)?
        );
        let mut call = Call::new(Method::GET, path, true);
        call.query.push(("cursor".into(), cursor.into()));
        self.0.send_version(call, "v2").await
    }
    /// Create a batch atomically with one idempotency key.
    pub async fn create_many(
        &self,
        monitors: &[LiveCreateParams],
        key: Option<&str>,
    ) -> Result<List<LiveMonitor>> {
        let mut call = Call::new(Method::POST, "monitors".into(), true);
        call.headers.insert(
            "Idempotency-Key".into(),
            key.filter(|value| !value.is_empty())
                .map(ToOwned::to_owned)
                .unwrap_or_else(new_idempotency_key),
        );
        call.body = Some(serde_json::json!({ "monitors": monitors }));
        self.0.send_version(call, "v2").await
    }
    /// Change the monitors selected by ids or filter.
    pub async fn update_many(
        &self,
        mut selector: Map<String, Value>,
        changes: Map<String, Value>,
    ) -> Result<LiveBulkResult> {
        selector.insert("set".into(), Value::Object(changes));
        self.mutate_many(Method::PATCH, selector).await
    }
    /// Delete the monitors selected by ids or filter.
    pub async fn delete_many(&self, selector: Map<String, Value>) -> Result<LiveBulkResult> {
        self.mutate_many(Method::DELETE, selector).await
    }
    async fn mutate_many(
        &self,
        method: Method,
        selector: Map<String, Value>,
    ) -> Result<LiveBulkResult> {
        let mut call = Call::new(method, "monitors".into(), false);
        call.body = Some(Value::Object(selector));
        self.0.send_version(call, "v2").await
    }
    /// List this organization's monitors.
    pub async fn list(&self, p: &MonitorListParams) -> Result<List<LiveMonitor>> {
        self.0.send_version(list_call(p), "v2").await
    }
    /// Iterate through monitors in server order.
    pub fn list_all(&self, p: &MonitorListParams) -> LivePager<'a> {
        LivePager {
            monitors: self.clone(),
            params: p.clone(),
            buffer: VecDeque::new(),
            done: false,
        }
    }
    /// Apply a partial update. Explicit JSON null clears a nullable setting.
    pub async fn update(&self, id: &str, fields: Map<String, Value>) -> Result<LiveMonitor> {
        let mut call = Call::new(Method::PATCH, monitor_path(id, &[])?, false);
        call.body = Some(Value::Object(fields));
        self.0.send_version(call, "v2").await
    }
    /// Read deliveries after the last processed ID.
    pub async fn deliveries(
        &self,
        id: &str,
        after: Option<&str>,
        limit: Option<u32>,
    ) -> Result<List<LiveDelivery>> {
        let mut call = Call::new(Method::GET, monitor_path(id, &["deliveries"])?, true);
        if let Some(s) = after {
            call.query.push(("after".into(), s.into()));
        }
        if let Some(n) = limit {
            call.query.push(("limit".into(), n.to_string()));
        }
        self.0.send_version(call, "v2").await
    }
    /// Get a monitor by ID.
    pub async fn get(&self, id: &str) -> Result<LiveMonitor> {
        self.0
            .send_version(Call::new(Method::GET, monitor_path(id, &[])?, true), "v2")
            .await
    }
    /// Trigger a monitor by ID.
    pub async fn trigger(&self, id: &str) -> Result<LiveMonitor> {
        self.0
            .send_version(
                Call::new(Method::POST, monitor_path(id, &["trigger"])?, false),
                "v2",
            )
            .await
    }
    /// Restore a monitor by ID.
    pub async fn restore(&self, id: &str) -> Result<LiveMonitor> {
        self.0
            .send_version(
                Call::new(Method::POST, monitor_path(id, &["restore"])?, false),
                "v2",
            )
            .await
    }
    /// Delete a monitor by ID.
    pub async fn delete(&self, id: &str) -> Result<LiveMonitor> {
        self.0
            .send_version(
                Call::new(Method::DELETE, monitor_path(id, &[])?, false),
                "v2",
            )
            .await
    }
    /// Pause a monitor.
    pub async fn pause(&self, id: &str) -> Result<LiveMonitor> {
        self.update(
            id,
            Map::from_iter([("status".into(), Value::String("paused".into()))]),
        )
        .await
    }
    /// Resume a monitor.
    pub async fn resume(&self, id: &str) -> Result<LiveMonitor> {
        self.update(
            id,
            Map::from_iter([("status".into(), Value::String("active".into()))]),
        )
        .await
    }
}
/// Cursor-backed iterator over live monitors.
pub struct LivePager<'a> {
    monitors: LiveMonitors<'a>,
    params: MonitorListParams,
    buffer: VecDeque<LiveMonitor>,
    done: bool,
}

impl LivePager<'_> {
    /// The next monitor, or `None` after the last.
    pub async fn next(&mut self) -> Result<Option<LiveMonitor>> {
        while self.buffer.is_empty() {
            if self.done {
                return Ok(None);
            }
            let page = self.monitors.list(&self.params).await?;
            self.buffer.extend(page.data);
            if !page.has_more || page.next_cursor.as_deref().unwrap_or("").is_empty() {
                self.done = true;
            }
            self.params.cursor = page.next_cursor;
        }
        Ok(self.buffer.pop_front())
    }
}
