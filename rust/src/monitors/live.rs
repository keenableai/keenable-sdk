//! Live Monitors v2 topic subscriptions, settings and deliveries.
use super::*;
use reqwest::Method;

/// Schedule for a v2 digest.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveSchedule {
    /// Delivery interval.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub every: Option<String>,
    /// Local wall time in HH:MM.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub daily_at: Option<String>,
    /// Five-field cron expression.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cron: Option<String>,
    /// IANA time zone.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub timezone: Option<String>,
}

/// Webhook destination and event selection.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveWebhook {
    /// Public HTTPS destination.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
    /// Subscribed event names.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub events: Option<Vec<String>>,
    /// Optional authorization sent to the receiver.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub authorization: Option<String>,
    /// Signing secret returned on creation.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub secret: Option<String>,
}

/// Options for creating a topic monitor.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveCreateParams {
    /// Topic to monitor.
    pub query: String,
    /// Display name.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    /// Minimum match importance.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub importance: Option<String>,
    /// Moderation level.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub moderation: Option<String>,
    /// Maximum matches per delivery.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_matches: Option<u32>,
    /// Maximum snippet length.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub snippet_max_length: Option<u32>,
    /// Excluded domains.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exclude_domains: Option<Vec<String>>,
    /// User metadata.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub metadata: Option<HashMap<String, String>>,
    /// Digest schedule.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub schedule: Option<LiveSchedule>,
    /// Webhook settings.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webhook: Option<LiveWebhook>,
}

/// One page in a delivery.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveMatch {
    /// Match ID.
    pub id: String,
    /// Page URL.
    pub url: String,
    /// Page title.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    /// Publication time.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub published_at: Option<String>,
    /// Publication time source.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub published_at_source: Option<String>,
    /// Crawl time.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub acquired_at: Option<String>,
    /// Time of judgment.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub matched_at: Option<String>,
    /// Importance level.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub importance: Option<String>,
    /// Match classification.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub kind: Option<String>,
    /// Topic-relevant excerpt.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub snippet: Option<String>,
    /// Match type.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub r#type: Option<String>,
}

/// A delivery and its matching pages.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveDelivery {
    /// Ascending delivery ID.
    pub id: String,
    /// Delivery timestamp.
    pub delivered_at: String,
    /// Matching pages.
    pub matches: Vec<LiveMatch>,
    /// Whether more matches passed the threshold.
    pub truncated: bool,
    /// Webhook delivery status.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webhook_status: Option<String>,
    /// Last HTTP status.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webhook_status_code: Option<u16>,
    /// Live, schedule or trigger.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source: Option<String>,
}

/// A v2 monitor returned by the API.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveMonitor {
    /// Monitor ID.
    pub id: String,
    /// Active or paused.
    pub status: String,
    /// Reason for pausing.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub paused_reason: Option<String>,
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
    /// Restoration deadline.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub restorable_until: Option<String>,
    /// Topic to monitor.
    pub query: String,
    /// Display name.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    /// Minimum match importance.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub importance: Option<String>,
    /// Moderation level.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub moderation: Option<String>,
    /// Maximum matches per delivery.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_matches: Option<u32>,
    /// Maximum snippet length.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub snippet_max_length: Option<u32>,
    /// Excluded domains.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exclude_domains: Option<Vec<String>>,
    /// User metadata.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub metadata: Option<HashMap<String, String>>,
    /// Digest schedule.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub schedule: Option<LiveSchedule>,
    /// Webhook settings.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webhook: Option<LiveWebhook>,
    /// Request ID returned by the server.
    #[serde(skip)]
    pub request_id: Option<String>,
    /// Original JSON.
    #[serde(skip)]
    pub raw: Map<String, Value>,
}

/// Result of a bulk change.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct LiveBulkResult {
    /// Updated monitor IDs.
    pub affected: Vec<String>,
    /// Unresolved IDs.
    pub not_found: Vec<String>,
    /// New signing secrets.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub secrets: Option<HashMap<String, String>>,
    /// Request ID returned by the server.
    #[serde(skip)]
    pub request_id: Option<String>,
    /// Original JSON.
    #[serde(skip)]
    pub raw: Map<String, Value>,
}

response!(LiveMonitor, LiveBulkResult);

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
    /// Apply a bulk PATCH. Supply ids or filter and set.
    pub async fn update_many(&self, body: Map<String, Value>) -> Result<LiveBulkResult> {
        let mut call = Call::new(Method::PATCH, "monitors".into(), false);
        call.body = Some(Value::Object(body));
        self.0.send_version(call, "v2").await
    }
    /// Apply a bulk DELETE. Supply ids or filter.
    pub async fn delete_many(&self, body: Map<String, Value>) -> Result<LiveBulkResult> {
        let mut call = Call::new(Method::DELETE, "monitors".into(), false);
        call.body = Some(Value::Object(body));
        self.0.send_version(call, "v2").await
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
