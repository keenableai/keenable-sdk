//! Live Monitors v2 topic subscriptions, settings and deliveries.
use super::*;
use crate::Money;
use reqwest::Method;

/// The standing query: the `/v1/search` parameters a monitor uses.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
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

/// When deliveries happen. A monitor created without a schedule delivers
/// every 10 minutes.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "ScheduleWire", into = "ScheduleWire")]
pub enum LiveSchedule {
    /// Each result as soon as it is found; sent and read as `"live"`.
    Live,
    /// A delivery every N, one unit: `m`, `h`, `d` or `w` ("6h", "90m"; from 5m).
    Interval(String),
    /// At the times of a five-field cron expression.
    Cron {
        /// The cron expression.
        cron: String,
        /// IANA time zone; UTC when `None`. Responses always carry it.
        timezone: Option<String>,
    },
}

impl LiveSchedule {
    /// Whether this is live delivery.
    pub fn is_live(&self) -> bool {
        matches!(self, LiveSchedule::Live)
    }
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(untagged)]
enum ScheduleWire {
    Text(String),
    Interval {
        interval: String,
    },
    Cron {
        cron: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        timezone: Option<String>,
    },
}

impl TryFrom<ScheduleWire> for LiveSchedule {
    type Error = String;
    fn try_from(wire: ScheduleWire) -> std::result::Result<Self, String> {
        match wire {
            ScheduleWire::Text(text) if text == "live" => Ok(LiveSchedule::Live),
            ScheduleWire::Text(text) => Err(format!(
                "schedule {text:?} is not \"live\" or an object with interval or cron"
            )),
            ScheduleWire::Interval { interval } => Ok(LiveSchedule::Interval(interval)),
            ScheduleWire::Cron { cron, timezone } => Ok(LiveSchedule::Cron { cron, timezone }),
        }
    }
}

impl From<LiveSchedule> for ScheduleWire {
    fn from(schedule: LiveSchedule) -> Self {
        match schedule {
            LiveSchedule::Live => ScheduleWire::Text("live".into()),
            LiveSchedule::Interval(interval) => ScheduleWire::Interval { interval },
            LiveSchedule::Cron { cron, timezone } => ScheduleWire::Cron { cron, timezone },
        }
    }
}

/// Webhook destination and event selection.
#[derive(Clone, Default, PartialEq, Serialize, Deserialize)]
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

impl std::fmt::Debug for LiveWebhook {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("LiveWebhook")
            .field("url", &self.url)
            .field("events", &self.events)
            .finish_non_exhaustive()
    }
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
    /// Delivery schedule; `None` delivers every 10 minutes and
    /// [`LiveSchedule::Live`] each result as soon as it is found.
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
    /// Most characters of a result's snippet, 180 to 10,000. `None` keeps
    /// the snippet's own length.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub snippet_max_length: Option<u32>,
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

/// One SKU billed for a delivery.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LiveUsageItem {
    /// The SKU, such as `monitors.delivery`.
    pub sku: String,
    /// How many units.
    pub quantity: u32,
    /// The price of one unit.
    pub price: Money,
}

/// What a delivery was billed: one item per SKU, and the total.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LiveUsage {
    /// One entry per SKU; entries that are not objects are skipped.
    #[serde(default, deserialize_with = "usage_items")]
    pub items: Vec<LiveUsageItem>,
    /// The cost of the whole delivery.
    pub total: Money,
}

fn page_rows(page: &Map<String, Value>) -> Option<&'static str> {
    match page.get("data") {
        Some(Value::Array(rows)) if rows.iter().all(Value::is_object) => None,
        Some(Value::Array(_)) => Some("each entry of data must be an object"),
        _ => Some("data must be a list"),
    }
}

fn usage_items<'de, D: serde::Deserializer<'de>>(
    d: D,
) -> std::result::Result<Vec<LiveUsageItem>, D::Error> {
    use serde::de::Error as _;
    let items = Option::<Vec<Value>>::deserialize(d)?.unwrap_or_default();
    items
        .into_iter()
        .filter(Value::is_object)
        .map(|item| serde_json::from_value(item).map_err(D::Error::custom))
        .collect()
}

/// A delivery and its results.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct LiveDelivery {
    /// What this delivery was billed.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub usage: Option<LiveUsage>,
    /// `dlv_` and a growing number; pass the last one you got as `after`
    /// (oldest first) or, with [`LiveDeliveryOrder::Desc`], as `before`.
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

/// One UTC day of a monitor's deliveries.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MonitorDay {
    /// The day in UTC, as `YYYY-MM-DD`.
    pub date: String,
    /// Deliveries made that day, including those with no results.
    #[serde(default)]
    pub deliveries: u64,
    /// Results delivered that day.
    #[serde(default)]
    pub results: u64,
    /// What that day's deliveries cost.
    pub spend: Money,
}

fn days_lenient<'de, D: serde::Deserializer<'de>>(
    d: D,
) -> std::result::Result<Vec<MonitorDay>, D::Error> {
    let days = Option::<Vec<Value>>::deserialize(d)?.unwrap_or_default();
    Ok(days
        .into_iter()
        .filter_map(|day| serde_json::from_value(day).ok())
        .collect())
}

/// Delivery counts over the past seven days, from `activity=true`: the
/// organization's totals on a list's first page, or one monitor's on
/// [`LiveMonitors::get_with`].
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct MonitorActivity {
    /// Active monitors in scope: the organization's on a list, this one (1 or
    /// 0) on a single monitor.
    #[serde(default)]
    pub active: u64,
    /// Deliveries with no results.
    #[serde(default)]
    pub empty: u64,
    /// Deliveries with at least one result.
    #[serde(default)]
    pub with_matches: u64,
    /// Results delivered by `importance` (`regular`, `notable`, `major`); an
    /// importance with none is left out.
    #[serde(default)]
    pub by_importance: HashMap<String, u64>,
    /// The monitor's last 14 UTC days, oldest first. Only on a single
    /// monitor, and empty on a server that predates it.
    #[serde(default, deserialize_with = "days_lenient")]
    pub days: Vec<MonitorDay>,
}

/// One monitor's counts on a list page, from `activity=true`.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct MonitorPageActivity {
    /// Deliveries over the past seven days.
    #[serde(default)]
    pub deliveries_7d: u64,
    /// Results in the monitor's latest delivery; `None` before its first.
    #[serde(default)]
    pub last_matches: Option<u64>,
    /// The monitor's last 14 UTC days, oldest first. Empty on a server that
    /// predates it.
    #[serde(default, deserialize_with = "days_lenient")]
    pub days: Vec<MonitorDay>,
}

/// The arguments to [`LiveMonitors::get_with`].
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct LiveGetParams {
    /// Adds [`LiveMonitor::activity`]: the monitor's counts over the past
    /// seven days and its last 14 days.
    pub activity: bool,
}

/// The order of [`LiveMonitors::deliveries_with`].
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum LiveDeliveryOrder {
    /// Oldest first, paged with `after` (the API's default).
    #[default]
    Asc,
    /// Newest first, paged with `before`.
    Desc,
}

impl LiveDeliveryOrder {
    /// The query value: `"asc"` or `"desc"`.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Asc => "asc",
            Self::Desc => "desc",
        }
    }
}

/// The arguments to [`LiveMonitors::deliveries_with`]: a monitor's
/// deliveries of the last 10 days. Oldest first by default, paged with
/// `after`, the ID of the last delivery you got; with
/// [`LiveDeliveryOrder::Desc`] newest first, paged with `before`. The API
/// refuses `after` with `Desc` and `before` without it (400
/// `invalid_request`).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct LiveDeliveriesParams {
    /// The ID of the last delivery you got, such as `dlv_42`, oldest first.
    pub after: Option<String>,
    /// With [`LiveDeliveryOrder::Desc`]: the ID of the last delivery you got;
    /// the page lists the deliveries older than it.
    pub before: Option<String>,
    /// `None` sends no order: oldest first.
    pub order: Option<LiveDeliveryOrder>,
    /// The most deliveries in one page.
    pub limit: Option<u32>,
}

/// A v2 monitor returned by the API.
#[derive(Clone, Default, PartialEq, Serialize, Deserialize)]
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
    /// `active`, `paused` or `deleted`.
    pub status: String,
    /// Why it is paused: `client`, `internal_error` or `insufficient_credits`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub paused_reason: Option<String>,
    /// Delivery schedule, [`LiveSchedule::Live`] when live; `None` only when
    /// the API sent none.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub schedule: Option<LiveSchedule>,
    /// Webhook settings, when set.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webhook: Option<LiveWebhook>,
    /// Most results per delivery; `None` means no limit.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_results: Option<u32>,
    /// Most characters of a result's snippet; `None` means the snippet's
    /// own length.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub snippet_max_length: Option<u32>,
    /// Minimum result importance: `regular`, `notable` or `major`.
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
    /// When it was deleted, on a deleted monitor.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub deleted_at: Option<String>,
    /// Restoration deadline, on a deleted monitor.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub restorable_until: Option<String>,
    /// Counts over the past seven days and the last 14 days. Only on a monitor
    /// read with `activity` set ([`LiveMonitors::get_with`]).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub activity: Option<MonitorActivity>,
    /// Request ID returned by the server.
    #[serde(skip)]
    pub request_id: Option<String>,
    /// Original JSON.
    #[serde(skip)]
    pub raw: Map<String, Value>,
}

response!(LiveMonitor);

impl std::fmt::Debug for LiveMonitor {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("LiveMonitor")
            .field("deduplicate", &self.deduplicate)
            .field("id", &self.id)
            .field("name", &self.name)
            .field("search", &self.search)
            .field("status", &self.status)
            .field("paused_reason", &self.paused_reason)
            .field("schedule", &self.schedule)
            .field("webhook", &self.webhook)
            .field("max_results", &self.max_results)
            .field("snippet_max_length", &self.snippet_max_length)
            .field("min_importance", &self.min_importance)
            .field("metadata", &self.metadata)
            .field("last_delivery_at", &self.last_delivery_at)
            .field("next_delivery_at", &self.next_delivery_at)
            .field("created_at", &self.created_at)
            .field("updated_at", &self.updated_at)
            .field("deleted_at", &self.deleted_at)
            .field("restorable_until", &self.restorable_until)
            .field("activity", &self.activity)
            .field("request_id", &self.request_id)
            .finish_non_exhaustive()
    }
}

/// Outcome of [`LiveMonitors::update_many`].
#[derive(Clone, Default, Deserialize)]
pub struct LiveBulkUpdateResult {
    /// IDs changed by this call.
    pub affected: Vec<String>,
    /// IDs outside the selection.
    #[serde(default)]
    pub not_found: Vec<String>,
    /// `{"id", "webhook": {"secret"}}` for each monitor given its first webhook.
    #[serde(default)]
    pub secrets: Vec<Value>,
}
impl Response for LiveBulkUpdateResult {}

/// Outcome of [`LiveMonitors::delete_many`]. An unknown ID fails the whole
/// call with a not-found error and deletes nothing.
#[derive(Clone, Default, Deserialize)]
pub struct LiveBulkDeleteResult {
    /// IDs deleted by this call.
    pub affected: Vec<String>,
    /// Always empty.
    #[serde(default)]
    pub not_found: Vec<String>,
    /// The deleted monitors.
    #[serde(default)]
    pub data: Vec<LiveMonitor>,
}
impl Response for LiveBulkDeleteResult {}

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
    ) -> Result<LiveBulkUpdateResult> {
        selector.insert("set".into(), Value::Object(changes));
        self.mutate_many(Method::PATCH, selector).await
    }
    /// Delete the monitors selected by ids or filter, and return them.
    pub async fn delete_many(&self, selector: Map<String, Value>) -> Result<LiveBulkDeleteResult> {
        self.mutate_many(Method::DELETE, selector).await
    }
    async fn mutate_many<T: Response>(
        &self,
        method: Method,
        selector: Map<String, Value>,
    ) -> Result<T> {
        let mut call = Call::new(method, "monitors".into(), false);
        call.body = Some(Value::Object(selector));
        self.0.send_version(call, "v2").await
    }
    /// List this organization's monitors.
    pub async fn list(&self, p: &MonitorListParams) -> Result<List<LiveMonitor>> {
        let mut call = list_call(p);
        if p.activity {
            call.query.push(("activity".into(), "true".into()));
        }
        call.check = Some(page_rows);
        self.0.send_version(call, "v2").await
    }
    /// Iterate through monitors in server order. `activity` is ignored: it is
    /// available on [`LiveMonitors::list`] and [`LiveMonitors::get_with`] only.
    pub fn list_all(&self, p: &MonitorListParams) -> LivePager<'a> {
        let mut params = p.clone();
        params.activity = false;
        LivePager {
            monitors: self.clone(),
            params,
            buffer: VecDeque::new(),
            done: false,
        }
    }
    /// Apply a partial update: only the fields sent change. `schedule` takes
    /// `"live"` or an object with `interval` or `cron`, never null; an
    /// explicit null clears `max_results` (no limit), `snippet_max_length`
    /// (the snippet's own length) or `webhook`.
    pub async fn update(&self, id: &str, fields: Map<String, Value>) -> Result<LiveMonitor> {
        let mut call = Call::new(Method::PATCH, monitor_path(id, &[])?, false);
        call.body = Some(Value::Object(fields));
        self.0.send_version(call, "v2").await
    }
    /// Read deliveries after the last processed ID, such as `dlv_123`,
    /// oldest first. [`LiveMonitors::deliveries_with`] also reads them
    /// newest first.
    pub async fn deliveries(
        &self,
        id: &str,
        after: Option<&str>,
        limit: Option<u32>,
    ) -> Result<List<LiveDelivery>> {
        let p = LiveDeliveriesParams {
            after: after.map(str::to_owned),
            limit,
            ..LiveDeliveriesParams::default()
        };
        self.deliveries_with(id, &p).await
    }
    /// [`LiveMonitors::deliveries`] with the options in
    /// [`LiveDeliveriesParams`], such as newest first.
    pub async fn deliveries_with(
        &self,
        id: &str,
        p: &LiveDeliveriesParams,
    ) -> Result<List<LiveDelivery>> {
        let mut call = Call::new(Method::GET, monitor_path(id, &["deliveries"])?, true);
        if let Some(s) = &p.after {
            call.query.push(("after".into(), s.clone()));
        }
        if let Some(s) = &p.before {
            call.query.push(("before".into(), s.clone()));
        }
        if let Some(o) = p.order {
            call.query.push(("order".into(), o.as_str().into()));
        }
        if let Some(n) = p.limit {
            call.query.push(("limit".into(), n.to_string()));
        }
        call.check = Some(page_rows);
        self.0.send_version(call, "v2").await
    }
    /// Get a monitor by ID.
    pub async fn get(&self, id: &str) -> Result<LiveMonitor> {
        self.get_with(id, &LiveGetParams::default()).await
    }
    /// [`LiveMonitors::get`] with the options in [`LiveGetParams`].
    pub async fn get_with(&self, id: &str, p: &LiveGetParams) -> Result<LiveMonitor> {
        let mut call = Call::new(Method::GET, monitor_path(id, &[])?, true);
        if p.activity {
            call.query.push(("activity".into(), "true".into()));
        }
        self.0.send_version(call, "v2").await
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
    /// Delete a monitor by ID. It comes back with status `deleted`,
    /// `deleted_at` and `restorable_until`; [`LiveMonitors::restore`] brings
    /// it back until then.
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
