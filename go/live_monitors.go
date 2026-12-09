package keenable

import (
	"context"
	"encoding/json"
	"errors"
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
// or Cron with an optional Timezone. Omitting the schedule on create selects a ten-minute interval.
type LiveSchedule struct {
	Live     bool   `json:"-"`
	Interval string `json:"interval,omitempty"`
	Cron     string `json:"cron,omitempty"`
	Timezone string `json:"timezone,omitempty"`
}

// MarshalJSON encodes live delivery as the API's string and timed delivery as an object.
func (s LiveSchedule) MarshalJSON() ([]byte, error) {
	type timed LiveSchedule
	if !s.Live {
		return json.Marshal(timed(s))
	}
	if s.Interval != "" || s.Cron != "" || s.Timezone != "" {
		return nil, errors.New("live delivery cannot have an interval, cron or timezone")
	}
	return json.Marshal("live")
}

func (s *LiveSchedule) UnmarshalJSON(data []byte) error {
	type timed LiveSchedule
	var mode string
	if err := json.Unmarshal(data, &mode); err == nil && mode == "live" {
		*s = LiveSchedule{Live: true}
		return nil
	}
	var value timed
	if err := json.Unmarshal(data, &value); err != nil {
		return err
	}
	*s = LiveSchedule(value)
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

// LiveCreateParams creates a monitor. MaxResults 0 leaves the server default
// (10); NoResultLimit sends null, so every result found is delivered.
type LiveCreateParams struct {
	Deduplicate    *bool `json:"deduplicate,omitempty"`
	RequestOptions `json:"-"`
	IdempotencyKey string            `json:"-"`
	Search         LiveSearch        `json:"search"`
	Name           string            `json:"name,omitempty"`
	Schedule       *LiveSchedule     `json:"schedule,omitempty"`
	Webhook        *LiveWebhook      `json:"webhook,omitempty"`
	MaxResults     int               `json:"-"`
	NoResultLimit  bool              `json:"-"`
	MinImportance  string            `json:"min_importance,omitempty"`
	Metadata       map[string]string `json:"metadata,omitempty"`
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

// LiveMonitor is a v2 monitor. MaxResults nil means no limit.
type LiveMonitor struct {
	Deduplicate     *bool             `json:"deduplicate,omitempty"`
	ID              string            `json:"id"`
	Name            string            `json:"name"`
	Search          LiveSearch        `json:"search"`
	Status          string            `json:"status"`
	PausedReason    string            `json:"paused_reason"`
	Schedule        *LiveSchedule     `json:"schedule"`
	Webhook         *LiveWebhook      `json:"webhook"`
	MaxResults      *int              `json:"max_results"`
	MinImportance   string            `json:"min_importance"`
	Metadata        map[string]string `json:"metadata"`
	LastDeliveryAt  *string           `json:"last_delivery_at"`
	NextDeliveryAt  *string           `json:"next_delivery_at"`
	CreatedAt       string            `json:"created_at"`
	UpdatedAt       string            `json:"updated_at"`
	DeletedAt       *string           `json:"deleted_at,omitempty"`
	RestorableUntil *string           `json:"restorable_until"`
	RequestID       string            `json:"-"`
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

// LiveDelivery is one delivery and its results.
type LiveDelivery struct {
	Usage             json.RawMessage `json:"usage,omitempty"`
	ID                string          `json:"id"`
	DeliveredAt       string          `json:"delivered_at"`
	Results           []LiveResult    `json:"results"`
	Truncated         bool            `json:"truncated"`
	NextCursor        *string         `json:"next_cursor"`
	NextURL           *string         `json:"next_url"`
	Reason            *string         `json:"reason"`
	WebhookStatus     *string         `json:"webhook_status"`
	WebhookStatusCode *int            `json:"webhook_status_code"`
}
type LiveDeliveryParams struct {
	RequestOptions
	After string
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
		return nil, &InvalidRequestError{msg: "Create needs a search query"}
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

type LiveBulkResult struct {
	Data     []LiveMonitor `json:"data,omitempty"`
	Affected []string      `json:"affected"`
	NotFound []string      `json:"not_found"`
	Secrets  []struct {
		ID      string      `json:"id"`
		Webhook LiveWebhook `json:"webhook"`
	} `json:"secrets,omitempty"`
}

func (m *LiveMonitorsService) UpdateMany(ctx context.Context, selector LiveBulkSelector, changes map[string]any, opts *RequestOptions) (*LiveBulkResult, error) {
	body := struct {
		LiveBulkSelector
		Set map[string]any `json:"set"`
	}{selector, changes}
	return m.mutateMany(ctx, "PATCH", body, opts)
}
func (m *LiveMonitorsService) DeleteMany(ctx context.Context, selector LiveBulkSelector, opts *RequestOptions) (*LiveBulkResult, error) {
	return m.mutateMany(ctx, "DELETE", selector, opts)
}
func (m *LiveMonitorsService) mutateMany(ctx context.Context, method string, body any, opts *RequestOptions) (*LiveBulkResult, error) {
	var out LiveBulkResult
	_, _, err := m.transport.call(ctx, monitorCall{version: "v2", method: method, path: "monitors", body: body, opts: opts}, &out)
	if err != nil {
		return nil, err
	}
	return &out, nil
}

func (m *LiveMonitorsService) List(ctx context.Context, p *MonitorListParams) (*List[LiveMonitor], error) {
	if p == nil {
		p = &MonitorListParams{}
	}
	return listCall[LiveMonitor](ctx, m.transport, monitorCall{version: "v2", method: "GET", path: "monitors", query: monitorListQuery(p), safe: true, opts: &p.RequestOptions})
}
func (m *LiveMonitorsService) resource(ctx context.Context, id, method, suffix string, body any, opts *RequestOptions) (*LiveMonitor, error) {
	path, err := monitorPath(id)
	if err != nil {
		return nil, err
	}
	return m.monitor(ctx, monitorCall{method: method, path: path + suffix, body: body, opts: opts, safe: method == "GET"})
}

// Update sends exactly the supplied fields. Use nil for an explicit JSON null.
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
	if p.Limit != 0 {
		q.Set("limit", strconv.Itoa(p.Limit))
	}
	return listCall[LiveDelivery](ctx, m.transport, monitorCall{version: "v2", method: "GET", path: path, query: q, opts: &p.RequestOptions, safe: true})
}
func (m *LiveMonitorsService) Get(ctx context.Context, id string, opts *RequestOptions) (*LiveMonitor, error) {
	return m.resource(ctx, id, "GET", "", nil, opts)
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
// nil; its Cursor is where to start.
func (m *LiveMonitorsService) ListAll(ctx context.Context, params *MonitorListParams) *LiveMonitorIterator {
	it := &LiveMonitorIterator{ctx: ctx, service: m}
	if params != nil {
		it.params = *params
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
