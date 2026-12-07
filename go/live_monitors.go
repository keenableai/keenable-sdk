package keenable

import (
	"context"
	"net/url"
	"strconv"
)

// LiveMonitorsService manages topic subscriptions and their delivery history.
type LiveMonitorsService struct{ transport *MonitorsService }
type LiveSchedule struct {
	Every    string `json:"every,omitempty"`
	DailyAt  string `json:"daily_at,omitempty"`
	Cron     string `json:"cron,omitempty"`
	Timezone string `json:"timezone,omitempty"`
}
type LiveWebhook struct {
	URL           string   `json:"url,omitempty"`
	Events        []string `json:"events,omitempty"`
	Authorization string   `json:"authorization,omitempty"`
	Secret        string   `json:"secret,omitempty"`
}
type LiveCreateParams struct {
	RequestOptions   `json:"-"`
	IdempotencyKey   string            `json:"-"`
	Query            string            `json:"query"`
	Name             string            `json:"name,omitempty"`
	Importance       string            `json:"importance,omitempty"`
	Moderation       string            `json:"moderation,omitempty"`
	MaxMatches       int               `json:"max_matches,omitempty"`
	SnippetMaxLength int               `json:"snippet_max_length,omitempty"`
	ExcludeDomains   []string          `json:"exclude_domains,omitempty"`
	Schedule         *LiveSchedule     `json:"schedule,omitempty"`
	Webhook          *LiveWebhook      `json:"webhook,omitempty"`
	Metadata         map[string]string `json:"metadata,omitempty"`
}
type LiveMonitor struct {
	LiveCreateParams
	ID              string  `json:"id"`
	Status          string  `json:"status"`
	PausedReason    string  `json:"paused_reason"`
	CreatedAt       string  `json:"created_at"`
	UpdatedAt       string  `json:"updated_at"`
	LastDeliveryAt  *string `json:"last_delivery_at"`
	NextDeliveryAt  *string `json:"next_delivery_at"`
	RestorableUntil *string `json:"restorable_until"`
	RequestID       string  `json:"-"`
}
type LiveMatch struct {
	ID                string  `json:"id"`
	URL               string  `json:"url"`
	Title             *string `json:"title"`
	PublishedAt       *string `json:"published_at"`
	PublishedAtSource *string `json:"published_at_source"`
	AcquiredAt        *string `json:"acquired_at"`
	MatchedAt         string  `json:"matched_at"`
	Type              string  `json:"type"`
	Importance        string  `json:"importance"`
	Kind              *string `json:"kind"`
	Snippet           string  `json:"snippet"`
}
type LiveDelivery struct {
	ID                string      `json:"id"`
	DeliveredAt       string      `json:"delivered_at"`
	Matches           []LiveMatch `json:"matches"`
	Truncated         bool        `json:"truncated"`
	Source            *string     `json:"source"`
	WebhookStatus     *string     `json:"webhook_status"`
	WebhookStatusCode *int        `json:"webhook_status_code"`
}
type LiveBulkResult struct {
	Affected []string          `json:"affected"`
	NotFound []string          `json:"not_found"`
	Secrets  map[string]string `json:"secrets"`
}
type LiveSelector struct {
	IDs    []string       `json:"ids,omitempty"`
	Filter map[string]any `json:"filter,omitempty"`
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
	if p == nil || p.Query == "" {
		return nil, &InvalidRequestError{msg: "Create needs a query"}
	}
	key := p.IdempotencyKey
	if key == "" {
		key = newIdempotencyKey()
	}
	return m.monitor(ctx, monitorCall{method: "POST", path: "monitors", body: p, headers: map[string]string{"Idempotency-Key": key}, safe: true, opts: &p.RequestOptions})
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
func (m *LiveMonitorsService) bulk(ctx context.Context, method string, body any, opts *RequestOptions) (*LiveBulkResult, error) {
	var out LiveBulkResult
	_, _, err := m.transport.call(ctx, monitorCall{version: "v2", method: method, path: "monitors", body: body, opts: opts}, &out)
	if err != nil {
		return nil, err
	}
	return &out, nil
}
func (m *LiveMonitorsService) UpdateMany(ctx context.Context, selectBy LiveSelector, set map[string]any, opts *RequestOptions) (*LiveBulkResult, error) {
	return m.bulk(ctx, "PATCH", struct {
		LiveSelector
		Set map[string]any `json:"set"`
	}{selectBy, set}, opts)
}
func (m *LiveMonitorsService) DeleteMany(ctx context.Context, selectBy LiveSelector, opts *RequestOptions) (*LiveBulkResult, error) {
	return m.bulk(ctx, "DELETE", selectBy, opts)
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
