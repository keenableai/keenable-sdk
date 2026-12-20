package keenable

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/url"
	"strconv"
)

// LiveMonitorsService manages topic subscriptions and their delivery history.
type LiveMonitorsService struct{ transport *MonitorsService }

// LiveSearch is the standing query: the /v1/search parameters a monitor uses.
type LiveSearch struct {
	Query          string   `json:"query"`
	Objective      string   `json:"objective,omitempty"`
	ExcludeDomains []string `json:"exclude_domains,omitempty"`
	Moderation     string   `json:"moderation,omitempty"`
}

// LiveSchedule sets when deliveries happen: Interval ("6h", "90m"; from 5m),
// or Cron with an optional Timezone (UTC when not sent), or live delivery,
// each result as soon as it is found: [ScheduleLive], sent as "live". A
// monitor created without a schedule delivers every 10 minutes.
type LiveSchedule struct {
	Interval string `json:"interval,omitempty"`
	Cron     string `json:"cron,omitempty"`
	Timezone string `json:"timezone,omitempty"`
	live     bool
}

// ScheduleLive is the schedule that delivers each result as soon as it is
// found. It is sent, and read back, as the string "live".
func ScheduleLive() *LiveSchedule { return &LiveSchedule{live: true} }

// IsLive reports whether the schedule is live delivery.
func (s *LiveSchedule) IsLive() bool { return s != nil && s.live }

// MarshalJSON writes "live" for [ScheduleLive], else the object. A live
// schedule that also has Interval, Cron or Timezone set is an error.
func (s LiveSchedule) MarshalJSON() ([]byte, error) {
	if s.live {
		if s.Interval != "" || s.Cron != "" || s.Timezone != "" {
			return nil, fmt.Errorf("keenable: a live schedule takes no Interval, Cron or Timezone; use ScheduleLive() alone")
		}
		return []byte(`"live"`), nil
	}
	type plain LiveSchedule
	return json.Marshal(plain(s))
}

// UnmarshalJSON reads "live" or an object with interval or cron.
func (s *LiveSchedule) UnmarshalJSON(data []byte) error {
	data = bytes.TrimSpace(data)
	if len(data) > 0 && data[0] == '"' {
		var text string
		if err := json.Unmarshal(data, &text); err != nil {
			return err
		}
		if text != "live" {
			return fmt.Errorf("keenable: schedule %q is not \"live\" or an object", text)
		}
		*s = LiveSchedule{live: true}
		return nil
	}
	type plain LiveSchedule
	var out plain
	if err := json.Unmarshal(data, &out); err != nil {
		return err
	}
	*s = LiveSchedule(out)
	return nil
}

// LiveWebhook is where deliveries go. Headers (up to 10) are sent with every
// event and never returned; Secret is returned only by the call that made it.
type LiveWebhook struct {
	URL     string            `json:"url"`
	Events  []string          `json:"events,omitempty"`
	Headers map[string]string `json:"headers,omitempty"`
	Secret  string            `json:"secret,omitempty"`
}

// Format prints the webhook without Secret and Headers, so formatting it
// with fmt never prints the signing secret or a header's credentials.
func (w LiveWebhook) Format(f fmt.State, verb rune) {
	type redacted LiveWebhook
	w.Secret, w.Headers = "", nil
	fmt.Fprintf(f, fmt.FormatString(f, verb), redacted(w))
}

// LiveCreateParams creates a monitor. MaxResults 0 leaves the server default
// (10); NoResultLimit sends null, so every result found is delivered.
// Schedule nil delivers every 10 minutes; [ScheduleLive] delivers each result
// as soon as it is found. SnippetMaxLength (180 to 10,000) caps a result's
// snippet; nil keeps the snippet's own length.
type LiveCreateParams struct {
	Deduplicate      *bool `json:"deduplicate,omitempty"`
	RequestOptions   `json:"-"`
	IdempotencyKey   string            `json:"-"`
	Search           LiveSearch        `json:"search"`
	Name             string            `json:"name,omitempty"`
	Schedule         *LiveSchedule     `json:"schedule,omitempty"`
	Webhook          *LiveWebhook      `json:"webhook,omitempty"`
	MaxResults       int               `json:"-"`
	NoResultLimit    bool              `json:"-"`
	SnippetMaxLength *int              `json:"snippet_max_length,omitempty"`
	MinImportance    string            `json:"min_importance,omitempty"`
	Metadata         map[string]string `json:"metadata,omitempty"`
}

// MarshalJSON writes max_results: the number, null for NoResultLimit, or
// nothing for the server default.
func (p LiveCreateParams) MarshalJSON() ([]byte, error) {
	type plain LiveCreateParams
	body := struct {
		plain
		MaxResults json.RawMessage `json:"max_results,omitempty"`
	}{plain: plain(p)}
	switch {
	case p.NoResultLimit:
		body.MaxResults = json.RawMessage("null")
	case p.MaxResults != 0:
		body.MaxResults = json.RawMessage(strconv.Itoa(p.MaxResults))
	}
	return json.Marshal(body)
}

// UnmarshalJSON preserves the difference between an omitted cap and explicit null.
func (p *LiveCreateParams) UnmarshalJSON(data []byte) error {
	type plain LiveCreateParams
	var wire struct {
		plain
		MaxResults json.RawMessage `json:"max_results"`
	}
	if err := json.Unmarshal(data, &wire); err != nil {
		return err
	}
	result := LiveCreateParams(wire.plain)
	result.RequestOptions = p.RequestOptions
	result.IdempotencyKey = p.IdempotencyKey
	if string(wire.MaxResults) == "null" {
		result.NoResultLimit = true
	} else if len(wire.MaxResults) != 0 {
		if err := json.Unmarshal(wire.MaxResults, &result.MaxResults); err != nil {
			return err
		}
	}
	*p = result
	return nil
}

// LiveMonitor is a v2 monitor. MaxResults nil means no limit;
// SnippetMaxLength nil means the snippet's own length. Status is active,
// paused or deleted; a deleted monitor has DeletedAt and RestorableUntil.
// Schedule is live when Schedule.IsLive().
type LiveMonitor struct {
	Deduplicate      *bool             `json:"deduplicate,omitempty"`
	ID               string            `json:"id"`
	Name             string            `json:"name"`
	Search           LiveSearch        `json:"search"`
	Status           string            `json:"status"`
	PausedReason     string            `json:"paused_reason"`
	Schedule         *LiveSchedule     `json:"schedule"`
	Webhook          *LiveWebhook      `json:"webhook"`
	MaxResults       *int              `json:"max_results"`
	SnippetMaxLength *int              `json:"snippet_max_length"`
	MinImportance    string            `json:"min_importance"`
	Metadata         map[string]string `json:"metadata"`
	LastDeliveryAt   *string           `json:"last_delivery_at"`
	NextDeliveryAt   *string           `json:"next_delivery_at"`
	CreatedAt        string            `json:"created_at"`
	UpdatedAt        string            `json:"updated_at"`
	DeletedAt        *string           `json:"deleted_at"`
	RestorableUntil  *string           `json:"restorable_until"`
	Activity         *LiveActivity     `json:"activity,omitempty"`
	RequestID        string            `json:"-"`
}

// LiveActivity is a count of deliveries over the past seven days, from a
// request with activity=true.
type LiveActivity struct {
	// Active is the active monitors in scope: the organization's on a list,
	// this one (1 or 0) on a single monitor.
	Active int `json:"active"`
	// Empty is the deliveries with no results.
	Empty int `json:"empty"`
	// WithMatches is the deliveries with at least one result.
	WithMatches int `json:"with_matches"`
	// ByImportance is the results delivered by importance ("regular",
	// "notable", "major"); an importance with none is left out.
	ByImportance map[string]int `json:"by_importance"`
	// Days is the monitor's last 14 UTC days, oldest first. Only on a single
	// monitor, and nil when the server predates it.
	Days []LiveActivityDay `json:"days,omitempty"`
}

// LivePageActivity is the counts of one monitor on a list page.
type LivePageActivity struct {
	// Deliveries7d is the deliveries over the past seven days.
	Deliveries7d int `json:"deliveries_7d"`
	// LastMatches is the results in the monitor's latest delivery; nil
	// before its first.
	LastMatches *int `json:"last_matches"`
	// Days is the monitor's last 14 UTC days, oldest first. Nil when the
	// server predates it.
	Days []LiveActivityDay `json:"days,omitempty"`
}

// normalizeActivityMoney rewrites each activity day's spend in a v2 body
// the way the SDK reads [Money] elsewhere (a missing amount_decimal is the
// amount as a decimal; an amount that is not a number is 0), so that
// decoding into [LiveMonitor] or a list page reads it. The body is
// returned unchanged when it has no activity.
func normalizeActivityMoney(raw []byte) []byte {
	if !bytes.Contains(raw, []byte(`"days"`)) {
		return raw
	}
	var body any
	if err := json.Unmarshal(raw, &body); err != nil {
		return raw
	}
	days := func(activity any) {
		for _, day := range objects(objectOrEmpty(activity)["days"]) {
			if _, ok := day["spend"]; ok {
				money := moneyFromJSON(day["spend"])
				day["spend"] = map[string]any{"amount": money.Amount, "amount_decimal": money.AmountDecimal, "currency": money.Currency}
			}
		}
	}
	monitor := func(m map[string]any) { days(m["activity"]) }
	top := objectOrEmpty(body)
	monitor(top)
	for _, row := range objects(top["data"]) {
		monitor(row)
	}
	for _, activity := range objectOrEmpty(top["page_activity"]) {
		days(activity)
	}
	out, err := json.Marshal(body)
	if err != nil {
		return raw
	}
	return out
}

// LiveActivityDay is one UTC day of a monitor's deliveries.
type LiveActivityDay struct {
	// Date is the day in UTC as YYYY-MM-DD.
	Date string `json:"date"`
	// Deliveries is the deliveries made that day, empty ones included.
	Deliveries int `json:"deliveries"`
	// Results is the results delivered that day.
	Results int `json:"results"`
	// Spend is what that day's deliveries cost.
	Spend Money `json:"spend"`
}

// LiveGetParams are the arguments to [LiveMonitorsService.GetWithOptions].
type LiveGetParams struct {
	// RequestOptions holds this call's timeout, retry budget and headers.
	RequestOptions
	// Activity asks for the monitor's activity counts (activity=true).
	Activity bool
}

// liveMonitorWire is the monitor as the API returns it: search always has
// objective and exclude_domains, null when empty, which LiveSearch, the
// request's shape, leaves out. It is a function, not a MarshalJSON method,
// so a struct that embeds LiveMonitor keeps its own fields when encoded.
func liveMonitorWire(m *LiveMonitor) any {
	type plain LiveMonitor
	search := struct {
		Query          string   `json:"query"`
		Objective      *string  `json:"objective"`
		ExcludeDomains []string `json:"exclude_domains"`
		Moderation     string   `json:"moderation,omitempty"`
	}{Query: m.Search.Query, ExcludeDomains: m.Search.ExcludeDomains, Moderation: m.Search.Moderation}
	if m.Search.Objective != "" {
		objective := m.Search.Objective
		search.Objective = &objective
	}
	return struct {
		plain
		Search any `json:"search"`
	}{plain: plain(*m), Search: search}
}

// LiveResult is one page in a delivery: a /v1/search result plus ID,
// MatchedAt and Importance.
type LiveResult struct {
	SourceURL   *string `json:"source_url,omitempty"`
	Duplicates  int     `json:"duplicates,omitempty"`
	DuplicateOf *string `json:"duplicate_of,omitempty"`
	ID          string  `json:"id"`
	URL         string  `json:"url"`
	Title       string  `json:"title"`
	Snippet     string  `json:"snippet"`
	PublishedAt *string `json:"published_at"`
	AcquiredAt  *string `json:"acquired_at"`
	MatchedAt   string  `json:"matched_at"`
	Importance  string  `json:"importance"`
}

// LiveUsageItem is one SKU billed for a delivery.
type LiveUsageItem struct {
	SKU      string `json:"sku"`
	Quantity int    `json:"quantity"`
	Price    Money  `json:"price"`
}

// LiveUsage is what a delivery was billed: one item per SKU, and the total.
type LiveUsage struct {
	Items []LiveUsageItem `json:"items"`
	Total Money           `json:"total"`
}

// UnmarshalJSON reads the amounts as [Money] is read elsewhere: a missing
// amount_decimal is Amount written as a decimal.
func (u *LiveUsage) UnmarshalJSON(data []byte) error {
	var raw any
	if err := json.Unmarshal(data, &raw); err != nil {
		return err
	}
	m := objectOrEmpty(raw)
	out := LiveUsage{Items: make([]LiveUsageItem, 0), Total: moneyFromJSON(m["total"])}
	for _, item := range objects(m["items"]) {
		quantity, _ := item["quantity"].(float64)
		out.Items = append(out.Items, LiveUsageItem{SKU: asString(item["sku"]), Quantity: int(quantity), Price: moneyFromJSON(item["price"])})
	}
	*u = out
	return nil
}

// LiveDelivery is one delivery and its results. ID is "dlv_" and a number,
// growing: pass the last one you got as LiveDeliveryParams.After (oldest
// first) or, with Order "desc", as LiveDeliveryParams.Before.
type LiveDelivery struct {
	Usage             *LiveUsage   `json:"usage,omitempty"`
	ID                string       `json:"id"`
	DeliveredAt       string       `json:"delivered_at"`
	Results           []LiveResult `json:"results"`
	Truncated         bool         `json:"truncated"`
	NextCursor        *string      `json:"next_cursor"`
	NextURL           *string      `json:"next_url"`
	Reason            *string      `json:"reason"`
	WebhookStatus     *string      `json:"webhook_status"`
	WebhookStatusCode *int         `json:"webhook_status_code"`
}

// LiveDeliveryParams lists a monitor's deliveries of the last 10 days. By
// default (Order "" or "asc") oldest first: page with After, the ID of the
// last delivery you got, such as "dlv_123". With Order "desc" newest first:
// page with Before. The API refuses After with "desc" and Before without it
// (400 invalid_request).
type LiveDeliveryParams struct {
	RequestOptions
	After string
	// Before is, with Order "desc", the ID of the last delivery you got; the
	// page lists the deliveries older than it.
	Before string
	// Order is "asc" (oldest first, the default) or "desc" (newest first).
	Order string
	Limit int
}

func (m *LiveMonitorsService) monitor(ctx context.Context, c monitorCall) (*LiveMonitor, error) {
	c.version = "v2"
	var out LiveMonitor
	_, id, err := m.transport.call(ctx, c, &out)
	if err != nil {
		return nil, err
	}
	out.RequestID = id
	return &out, nil
}
func (m *LiveMonitorsService) Create(ctx context.Context, p *LiveCreateParams) (*LiveMonitor, error) {
	if p == nil || p.Search.Query == "" {
		return nil, &InvalidRequestError{msg: "Create needs a search query", Param: "search"}
	}
	key := p.IdempotencyKey
	if key == "" {
		key = newIdempotencyKey()
	}
	return m.monitor(ctx, monitorCall{method: "POST", path: "monitors", body: p, headers: map[string]string{"Idempotency-Key": key}, safe: true, opts: &p.RequestOptions})
}

// LiveResultPage is the next portion of one committed delivery.
type LiveResultPage struct {
	Results    []LiveResult `json:"results"`
	NextCursor *string      `json:"next_cursor"`
	NextURL    *string      `json:"next_url"`
}

func (m *LiveMonitorsService) DeliveryPage(ctx context.Context, id, deliveryID, cursor string, opts *RequestOptions) (*LiveResultPage, error) {
	path, err := monitorPath(id, "deliveries")
	if err != nil {
		return nil, err
	}
	deliverySegment, err := segment("delivery_id", deliveryID)
	if err != nil {
		return nil, err
	}
	var out LiveResultPage
	_, _, err = m.transport.call(ctx, monitorCall{version: "v2", method: "GET", path: path + "/" + deliverySegment,
		query: url.Values{"cursor": {cursor}}, safe: true, opts: opts}, &out)
	if err != nil {
		return nil, err
	}
	return &out, nil
}

// CreateMany submits one atomic create and reuses the same key across transport retries.
func (m *LiveMonitorsService) CreateMany(ctx context.Context, monitors []LiveCreateParams, key string, opts *RequestOptions) (*List[LiveMonitor], error) {
	if key == "" {
		key = newIdempotencyKey()
	}
	return listCall[LiveMonitor](ctx, m.transport, monitorCall{version: "v2", method: "POST", path: "monitors",
		body: map[string]any{"monitors": monitors}, headers: map[string]string{"Idempotency-Key": key}, opts: opts, safe: true})
}

type LiveBulkSelector struct {
	IDs    []string       `json:"ids,omitempty"`
	Filter map[string]any `json:"filter,omitempty"`
}

// LiveBulkUpdateResult is the outcome of UpdateMany. Secrets holds the
// signing secret of each monitor given its first webhook.
type LiveBulkUpdateResult struct {
	Affected []string `json:"affected"`
	NotFound []string `json:"not_found"`
	Secrets  []struct {
		ID      string      `json:"id"`
		Webhook LiveWebhook `json:"webhook"`
	} `json:"secrets,omitempty"`
}

// LiveBulkDeleteResult is the outcome of DeleteMany: Data holds the deleted
// monitors. An unknown ID fails the whole call with a not-found error.
type LiveBulkDeleteResult struct {
	Affected []string      `json:"affected"`
	NotFound []string      `json:"not_found"`
	Data     []LiveMonitor `json:"data"`
}

// UpdateMany changes the monitors selected by IDs or Filter. changes takes
// the fields Update takes.
func (m *LiveMonitorsService) UpdateMany(ctx context.Context, selector LiveBulkSelector, changes map[string]any, opts *RequestOptions) (*LiveBulkUpdateResult, error) {
	body := struct {
		LiveBulkSelector
		Set map[string]any `json:"set"`
	}{selector, changes}
	var out LiveBulkUpdateResult
	if err := m.mutateMany(ctx, "PATCH", body, opts, &out); err != nil {
		return nil, err
	}
	return &out, nil
}

// DeleteMany deletes the monitors selected by IDs or Filter and returns them.
func (m *LiveMonitorsService) DeleteMany(ctx context.Context, selector LiveBulkSelector, opts *RequestOptions) (*LiveBulkDeleteResult, error) {
	var out LiveBulkDeleteResult
	if err := m.mutateMany(ctx, "DELETE", selector, opts, &out); err != nil {
		return nil, err
	}
	return &out, nil
}
func (m *LiveMonitorsService) mutateMany(ctx context.Context, method string, body any, opts *RequestOptions, out any) error {
	_, _, err := m.transport.call(ctx, monitorCall{version: "v2", method: method, path: "monitors", body: body, opts: opts}, out)
	return err
}

func (m *LiveMonitorsService) List(ctx context.Context, p *MonitorListParams) (*List[LiveMonitor], error) {
	if p == nil {
		p = &MonitorListParams{}
	}
	var status int
	query := monitorListQuery(p)
	if p.Activity {
		query.Set("activity", "true")
	}
	out, err := listCall[LiveMonitor](ctx, m.transport, monitorCall{version: "v2", method: "GET", path: "monitors", query: query, safe: true, opts: &p.RequestOptions, status: &status})
	return livePage(out, status, err)
}
func (m *LiveMonitorsService) resource(ctx context.Context, id, method, suffix string, body any, opts *RequestOptions) (*LiveMonitor, error) {
	path, err := monitorPath(id)
	if err != nil {
		return nil, err
	}
	return m.monitor(ctx, monitorCall{method: method, path: path + suffix, body: body, opts: opts, safe: method == "GET"})
}

// Update sends exactly the supplied fields: name, search, schedule ("live",
// a *LiveSchedule or an object with interval or cron; never nil), webhook,
// max_results, snippet_max_length, min_importance, deduplicate, metadata and
// status. Use nil for an explicit JSON null, as for max_results (no limit) or
// snippet_max_length (the snippet's own length).
func (m *LiveMonitorsService) Update(ctx context.Context, id string, fields map[string]any, opts *RequestOptions) (*LiveMonitor, error) {
	return m.resource(ctx, id, "PATCH", "", fields, opts)
}
func (m *LiveMonitorsService) Deliveries(ctx context.Context, id string, p *LiveDeliveryParams) (*List[LiveDelivery], error) {
	path, err := monitorPath(id, "deliveries")
	if err != nil {
		return nil, err
	}
	if p == nil {
		p = &LiveDeliveryParams{}
	}
	q := url.Values{}
	if p.After != "" {
		q.Set("after", p.After)
	}
	if p.Before != "" {
		q.Set("before", p.Before)
	}
	if p.Order != "" {
		q.Set("order", p.Order)
	}
	if p.Limit != 0 {
		q.Set("limit", strconv.Itoa(p.Limit))
	}
	var status int
	out, err := listCall[LiveDelivery](ctx, m.transport, monitorCall{version: "v2", method: "GET", path: path, query: q, opts: &p.RequestOptions, safe: true, status: &status})
	return livePage(out, status, err)
}

func livePage[T any](out *List[T], status int, err error) (*List[T], error) {
	if err != nil {
		return nil, err
	}
	rows, ok := out.Raw["data"].([]any)
	if !ok {
		return nil, unexpected(status, out.RequestID, "data must be a list", true)
	}
	for _, row := range rows {
		if _, ok := row.(map[string]any); !ok {
			return nil, unexpected(status, out.RequestID, "each entry of data must be an object", true)
		}
	}
	return out, nil
}
func (m *LiveMonitorsService) Get(ctx context.Context, id string, opts *RequestOptions) (*LiveMonitor, error) {
	return m.resource(ctx, id, "GET", "", nil, opts)
}

// GetWithOptions is [LiveMonitorsService.Get] with the options in
// [LiveGetParams]. p may be nil.
func (m *LiveMonitorsService) GetWithOptions(ctx context.Context, id string, p *LiveGetParams) (*LiveMonitor, error) {
	if p == nil {
		return m.Get(ctx, id, nil)
	}
	path, err := monitorPath(id)
	if err != nil {
		return nil, err
	}
	call := monitorCall{method: "GET", path: path, safe: true, opts: &p.RequestOptions}
	if p.Activity {
		call.query = url.Values{"activity": {"true"}}
	}
	return m.monitor(ctx, call)
}

func (m *LiveMonitorsService) Pause(ctx context.Context, id string, opts *RequestOptions) (*LiveMonitor, error) {
	return m.resource(ctx, id, "PATCH", "", map[string]any{"status": "paused"}, opts)
}

func (m *LiveMonitorsService) Resume(ctx context.Context, id string, opts *RequestOptions) (*LiveMonitor, error) {
	return m.resource(ctx, id, "PATCH", "", map[string]any{"status": "active"}, opts)
}

func (m *LiveMonitorsService) Trigger(ctx context.Context, id string, opts *RequestOptions) (*LiveMonitor, error) {
	return m.resource(ctx, id, "POST", "/trigger", nil, opts)
}

func (m *LiveMonitorsService) Restore(ctx context.Context, id string, opts *RequestOptions) (*LiveMonitor, error) {
	return m.resource(ctx, id, "POST", "/restore", nil, opts)
}

// Delete deletes a monitor and returns it with Status "deleted", DeletedAt
// and RestorableUntil; Restore brings it back until then.
func (m *LiveMonitorsService) Delete(ctx context.Context, id string, opts *RequestOptions) (*LiveMonitor, error) {
	return m.resource(ctx, id, "DELETE", "", nil, opts)
}

type LiveMonitorIterator struct {
	ctx     context.Context
	service *LiveMonitorsService
	params  MonitorListParams
	page    []LiveMonitor
	index   int
	current *LiveMonitor
	done    bool
	err     error
}

// ListAll returns an iterator over every monitor, newest first. params may be
// nil; its Cursor is where to start. It ignores Activity: activity counts are
// on [LiveMonitorsService.List] and [LiveMonitorsService.GetWithOptions] only.
func (m *LiveMonitorsService) ListAll(ctx context.Context, params *MonitorListParams) *LiveMonitorIterator {
	it := &LiveMonitorIterator{ctx: ctx, service: m}
	if params != nil {
		it.params = *params
		it.params.Activity = false
	}
	return it
}

// Next advances to the next monitor and reports whether there is one.
func (it *LiveMonitorIterator) Next() bool {
	for it.index >= len(it.page) {
		if it.done || it.err != nil {
			return false
		}
		list, err := it.service.List(it.ctx, &it.params)
		if err != nil {
			it.err = err
			return false
		}
		it.page, it.index = list.Data, 0
		if !list.HasMore || list.NextCursor == "" {
			it.done = true
		}
		it.params.Cursor = list.NextCursor
	}
	it.current = &it.page[it.index]
	it.index++
	return true
}

// Monitor is the monitor Next moved to.
func (it *LiveMonitorIterator) Monitor() *LiveMonitor { return it.current }

// Err is the error that stopped the iteration, if any.
func (it *LiveMonitorIterator) Err() error { return it.err }
