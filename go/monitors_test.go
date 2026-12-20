package keenable_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/keenableai/keenable-sdk/go"
)

var monitorBody = map[string]any{
	"id":     "mon_1",
	"object": "monitor",
	"name":   "LLM releases",
	"status": "active",
	"search": map[string]any{
		"query": "new open-weights LLM releases", "max_results": 10, "include_domains": nil,
		"exclude_domains": []string{"example.com"}, "content": map[string]any{"text": true},
	},
	"schedule":      map[string]any{"type": "cron", "value": "0 9 * * 1-5", "timezone": "Europe/Paris"},
	"output_schema": nil,
	"webhook":       map[string]any{"url": "https://hooks.example.com/k", "events": []string{"monitor.result.found"}, "secret": "whsec_abc"},
	"metadata":      map[string]any{"team": "research"},
	"last_run_at":   nil, "next_run_at": "2026-11-18T08:00:00Z",
	"upcoming_runs": []string{"2026-11-18T08:00:00Z"},
	"created_at":    "2026-11-17T10:00:00Z", "updated_at": "2026-11-17T10:00:00Z",
}

var resultBody = map[string]any{
	"url": "https://example.org/a", "title": "A model", "author": nil,
	"published_at": "2026-11-17T09:00:00Z", "acquired_at": "2026-11-17T09:05:00Z",
	"image": nil, "matched_at": "2026-11-17T09:10:00Z",
	"published_at_source": "declared", "summary": "A lab released a model.", "importance": 4,
	"kind": "news", "source_type": "original",
}

var runBody = map[string]any{
	"id": "mrun_1", "object": "monitor_run", "monitor_id": "mon_1", "status": "completed",
	"results": []any{resultBody}, "changes": nil,
	"output": map[string]any{"structured": map[string]any{"n": 1}, "text": nil, "grounding": []any{}},
	"error":  nil, "created_at": "2026-11-17T10:00:00Z",
	"started_at": "2026-11-17T10:00:01Z", "ended_at": "2026-11-17T10:00:09Z",
}

type monitorRequest struct {
	Method  string
	Path    string
	RawPath string
	Query   url.Values
	Header  http.Header
	Body    map[string]any
}

type mreply struct {
	status int
	body   any
}

func monitorServer(t *testing.T, key string, replies ...mreply) (*keenable.Client, *[]monitorRequest) {
	t.Helper()
	var mu sync.Mutex
	seen := &[]monitorRequest{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		var body map[string]any
		_ = json.Unmarshal(raw, &body)
		mu.Lock()
		*seen = append(*seen, monitorRequest{r.Method, r.URL.Path, r.URL.EscapedPath(), r.URL.Query(), r.Header.Clone(), body})
		n := len(*seen)
		mu.Unlock()
		rep := replies[min(n, len(replies))-1]
		out, _ := json.Marshal(rep.body)
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(rep.status)
		_, _ = w.Write(out)
	}))
	t.Cleanup(srv.Close)
	base := srv.URL
	retries := 2
	c, err := keenable.New(&keenable.Options{APIKey: &key, BaseURL: &base, MaxRetries: &retries})
	if err != nil {
		t.Fatal(err)
	}
	return c, seen
}

func TestMonitorsCreate(t *testing.T) {
	c, seen := monitorServer(t, "k", mreply{201, monitorBody})
	text := true
	m, err := c.MonitorsV1.Create(context.Background(), &keenable.MonitorCreateParams{
		Search:   keenable.MonitorSearchParams{Query: "new open-weights LLM releases", ExcludeDomains: []string{"x.com"}, ContentText: &text},
		Name:     "LLM releases",
		Schedule: &keenable.MonitorScheduleParams{Type: "cron", Value: "0 9 * * 1-5", Timezone: "Europe/Paris"},
		Webhook:  &keenable.MonitorWebhookParams{URL: "https://hooks.example.com/k", Events: []string{"monitor.result.found"}},
		Metadata: map[string]string{"team": "research"},
	})
	if err != nil {
		t.Fatal(err)
	}
	req := (*seen)[0]
	if req.Method != "POST" || req.Path != "/v1/monitors" || req.Header.Get("X-API-Key") != "k" {
		t.Fatalf("request %+v", req)
	}
	if len(req.Header.Get("Idempotency-Key")) != 36 {
		t.Fatalf("Idempotency-Key %q", req.Header.Get("Idempotency-Key"))
	}
	want := map[string]any{
		"search": map[string]any{
			"query": "new open-weights LLM releases", "exclude_domains": []any{"x.com"},
			"content": map[string]any{"text": true},
		},
		"name":     "LLM releases",
		"schedule": map[string]any{"type": "cron", "value": "0 9 * * 1-5", "timezone": "Europe/Paris"},
		"webhook":  map[string]any{"url": "https://hooks.example.com/k", "events": []any{"monitor.result.found"}},
		"metadata": map[string]any{"team": "research"},
	}
	if !reflect.DeepEqual(req.Body, want) {
		t.Fatalf("body %v", req.Body)
	}
	if m.ID != "mon_1" || !m.Search.ContentText || m.Search.ExcludeDomains[0] != "example.com" {
		t.Fatalf("monitor %+v", m)
	}
	if m.Webhook == nil || m.Webhook.Secret == nil || *m.Webhook.Secret != "whsec_abc" {
		t.Fatalf("webhook %+v", m.Webhook)
	}
	if m.Schedule == nil || *m.Schedule.Timezone != "Europe/Paris" || m.Metadata["team"] != "research" {
		t.Fatalf("monitor %+v", m)
	}
	if len(m.UpcomingRuns) != 1 || m.Raw["id"] != "mon_1" {
		t.Fatalf("monitor %+v", m)
	}
}

func TestMonitorsCreateRetriesWithTheSameKey(t *testing.T) {
	c, seen := monitorServer(t, "k", mreply{503, map[string]any{"retry_after_seconds": 0}}, mreply{201, monitorBody})
	_, err := c.MonitorsV1.Create(context.Background(), &keenable.MonitorCreateParams{
		Search: keenable.MonitorSearchParams{Query: "q"}, IdempotencyKey: "key-1",
	})
	if err != nil {
		t.Fatal(err)
	}
	if len(*seen) != 2 || (*seen)[0].Header.Get("Idempotency-Key") != "key-1" || (*seen)[1].Header.Get("Idempotency-Key") != "key-1" {
		t.Fatalf("requests %+v", *seen)
	}
}

func TestMonitorsCreateNeedsAQuery(t *testing.T) {
	c, seen := monitorServer(t, "k", mreply{201, monitorBody})
	_, err := c.MonitorsV1.Create(context.Background(), &keenable.MonitorCreateParams{})
	var bad *keenable.InvalidRequestError
	if !errors.As(err, &bad) || len(*seen) != 0 {
		t.Fatalf("err %v, %d requests", err, len(*seen))
	}
}

func TestMonitorsNeedAKey(t *testing.T) {
	t.Setenv("KEENABLE_API_KEY", "")
	c, seen := monitorServer(t, "", mreply{200, monitorBody})
	_, err := c.MonitorsV1.Get(context.Background(), "mon_1", nil)
	var auth *keenable.AuthError
	if !errors.As(err, &auth) || auth.APICode != "missing_api_key" || len(*seen) != 0 {
		t.Fatalf("err %v, %d requests", err, len(*seen))
	}
}

func TestMonitorsListAll(t *testing.T) {
	second := map[string]any{}
	for k, v := range monitorBody {
		second[k] = v
	}
	second["id"] = "mon_2"
	c, seen := monitorServer(t, "k",
		mreply{200, map[string]any{"data": []any{monitorBody}, "has_more": true, "next_cursor": "c1"}},
		mreply{200, map[string]any{"data": []any{second}, "has_more": false, "next_cursor": nil}},
	)
	it := c.MonitorsV1.ListAll(context.Background(), &keenable.MonitorListParams{
		Status: "active", Limit: 1, Metadata: map[string]string{"team": "research"},
	})
	var ids []string
	for it.Next() {
		ids = append(ids, it.Monitor().ID)
	}
	if err := it.Err(); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(ids, []string{"mon_1", "mon_2"}) {
		t.Fatalf("ids %v", ids)
	}
	q := (*seen)[0].Query
	if q.Get("status") != "active" || q.Get("limit") != "1" || q.Get("metadata[team]") != "research" || q.Get("cursor") != "" {
		t.Fatalf("query %v", q)
	}
	if (*seen)[1].Query.Get("cursor") != "c1" {
		t.Fatalf("query %v", (*seen)[1].Query)
	}
}

func TestMonitorsPathsGetAndDelete(t *testing.T) {
	c, seen := monitorServer(t, "k", mreply{200, monitorBody})
	if _, err := c.MonitorsV1.Get(context.Background(), "mon/1", nil); err != nil {
		t.Fatal(err)
	}
	if _, err := c.MonitorsV1.Delete(context.Background(), "mon_1", nil); err != nil {
		t.Fatal(err)
	}
	if (*seen)[0].RawPath != "/v1/monitors/mon%2F1" || (*seen)[1].Method != "DELETE" {
		t.Fatalf("requests %+v", *seen)
	}
}

func TestMonitorsUpdatePauseResume(t *testing.T) {
	c, seen := monitorServer(t, "k", mreply{200, monitorBody})
	name := "New"
	ctx := context.Background()
	if _, err := c.MonitorsV1.Update(ctx, "mon_1", &keenable.MonitorUpdateParams{
		Name: &name, RemoveSchedule: true, Search: &keenable.MonitorSearchParams{MaxResults: 5},
	}); err != nil {
		t.Fatal(err)
	}
	if _, err := c.MonitorsV1.Pause(ctx, "mon_1", nil); err != nil {
		t.Fatal(err)
	}
	if _, err := c.MonitorsV1.Resume(ctx, "mon_1", nil); err != nil {
		t.Fatal(err)
	}
	if _, err := c.MonitorsV1.Update(ctx, "mon_1", &keenable.MonitorUpdateParams{Name: &name, RemoveName: true}); err != nil {
		t.Fatal(err)
	}
	if (*seen)[0].Method != "PATCH" {
		t.Fatalf("method %s", (*seen)[0].Method)
	}
	want := []map[string]any{
		{"name": "New", "schedule": nil, "search": map[string]any{"max_results": float64(5)}},
		{"status": "paused"},
		{"status": "active"},
		{"name": nil},
	}
	for i, w := range want {
		if !reflect.DeepEqual((*seen)[i].Body, w) {
			t.Fatalf("body %d: %v", i, (*seen)[i].Body)
		}
	}
}

func TestMonitorsUnsafeCallsAreNotRetriedOn5xx(t *testing.T) {
	c, seen := monitorServer(t, "k", mreply{503, map[string]any{"retry_after_seconds": 0}})
	ctx := context.Background()
	name := "x"
	if _, err := c.MonitorsV1.Update(ctx, "mon_1", &keenable.MonitorUpdateParams{Name: &name}); err == nil {
		t.Fatal("want an error")
	}
	if _, err := c.MonitorsV1.Trigger(ctx, "mon_1", nil); err == nil {
		t.Fatal("want an error")
	}
	if _, err := c.MonitorsV1.Bulk(ctx, "pause", &keenable.MonitorBulkParams{IDs: []string{"mon_1"}}); err == nil {
		t.Fatal("want an error")
	}
	if len(*seen) != 3 {
		t.Fatalf("%d requests, want 3", len(*seen))
	}
}

func TestMonitorsTriggerIsRetriedOn429(t *testing.T) {
	queued := map[string]any{}
	for k, v := range runBody {
		queued[k] = v
	}
	queued["status"], queued["results"] = "queued", nil
	c, seen := monitorServer(t, "k", mreply{429, map[string]any{"retry_after_seconds": 0}}, mreply{200, queued})
	run, err := c.MonitorsV1.Trigger(context.Background(), "mon_1", nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(*seen) != 2 || (*seen)[0].Path != "/v1/monitors/mon_1/trigger" || run.Status != "queued" || run.Results != nil {
		t.Fatalf("run %+v, %d requests", run, len(*seen))
	}
}

func TestMonitorsReads(t *testing.T) {
	hit := map[string]any{}
	for k, v := range resultBody {
		hit[k] = v
	}
	hit["id"], hit["same_story"] = "h1", 2
	delivery := map[string]any{
		"id": "evt_1", "type": "monitor.result.found", "url": "https://hooks.example.com/k",
		"created_at": "2026-11-17T10:00:00Z", "attempts": 2, "delivered_at": nil,
		"last_error": "HTTP 500", "next_attempt_at": nil,
	}
	page := func(items ...any) map[string]any {
		return map[string]any{"data": items, "has_more": false, "next_cursor": nil}
	}
	c, seen := monitorServer(t, "k",
		mreply{200, page(runBody)},
		mreply{200, runBody},
		mreply{200, page(hit)},
		mreply{200, page(delivery)},
		mreply{200, map[string]any{"total": 3, "by_status": map[string]any{"active": 2}, "by_schedule": map[string]any{"manual": 3}}},
		mreply{200, map[string]any{"action": "pause", "affected": 1, "ids": []string{"mon_1"}, "dry_run": true, "has_more": false, "not_found": []string{"mon_x"}}},
	)
	ctx := context.Background()
	runs, err := c.MonitorsV1.Runs(ctx, "mon_1", &keenable.MonitorPageParams{Limit: 5, Cursor: "r0"})
	if err != nil {
		t.Fatal(err)
	}
	run, err := c.MonitorsV1.Run(ctx, "mon_1", "mrun_1", nil)
	if err != nil {
		t.Fatal(err)
	}
	results, err := c.MonitorsV1.Results(ctx, "mon_1", &keenable.MonitorResultsParams{MinImportance: 4})
	if err != nil {
		t.Fatal(err)
	}
	deliveries, err := c.MonitorsV1.Deliveries(ctx, "mon_1", nil)
	if err != nil {
		t.Fatal(err)
	}
	stats, err := c.MonitorsV1.Stats(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	result, err := c.MonitorsV1.Bulk(ctx, "pause", &keenable.MonitorBulkParams{IDs: []string{"mon_1", "mon_x"}, Filter: &keenable.BulkFilter{Status: "active"}})
	if err != nil {
		t.Fatal(err)
	}
	paths := []string{}
	for _, r := range *seen {
		paths = append(paths, r.Path)
	}
	wantPaths := []string{
		"/v1/monitors/mon_1/runs", "/v1/monitors/mon_1/runs/mrun_1", "/v1/monitors/mon_1/results",
		"/v1/monitors/mon_1/deliveries", "/v1/monitors/stats", "/v1/monitors/bulk",
	}
	if !reflect.DeepEqual(paths, wantPaths) {
		t.Fatalf("paths %v", paths)
	}
	if (*seen)[0].Query["limit"][0] != "5" || (*seen)[0].Query["cursor"][0] != "r0" || (*seen)[2].Query["min_importance"][0] != "4" {
		t.Fatalf("queries %v %v", (*seen)[0].Query, (*seen)[2].Query)
	}
	wantBulk := map[string]any{"action": "pause", "dry_run": true, "ids": []any{"mon_1", "mon_x"}, "filter": map[string]any{"status": "active"}}
	if !reflect.DeepEqual((*seen)[5].Body, wantBulk) {
		t.Fatalf("bulk body %v", (*seen)[5].Body)
	}
	if runs.Data[0].MonitorID != "mon_1" || *run.Results[0].Importance != 4 || run.Output.Structured.(map[string]any)["n"] != float64(1) {
		t.Fatalf("run %+v", run)
	}
	if *results.Data[0].ID != "h1" || *results.Data[0].SameStory != 2 || *results.Data[0].SourceType != "original" {
		t.Fatalf("results %+v", results.Data[0])
	}
	if *deliveries.Data[0].LastError != "HTTP 500" || stats.ByStatus["active"] != 2 || result.NotFound[0] != "mon_x" || !result.DryRun {
		t.Fatalf("deliveries %+v stats %+v bulk %+v", deliveries, stats, result)
	}
}

func TestMonitorsBulkChecksItsArguments(t *testing.T) {
	c, seen := monitorServer(t, "k", mreply{200, map[string]any{}})
	ctx := context.Background()
	if _, err := c.MonitorsV1.Bulk(ctx, "archive", &keenable.MonitorBulkParams{IDs: []string{"mon_1"}}); err == nil {
		t.Fatal("want an error")
	}
	if _, err := c.MonitorsV1.Bulk(ctx, "pause", nil); err == nil {
		t.Fatal("want an error")
	}
	if len(*seen) != 0 {
		t.Fatalf("%d requests", len(*seen))
	}
}

const webhookBody = `{"id":"msg_2nY8kTestVector01","type":"monitor.result.found","created_at":"2026-11-17T17:20:00Z","data":{"monitor_id":"mon_test01","result":{"url":"https://example.com/news/1","title":"Open weights model released","author":null,"published_at":"2026-11-17T16:00:00Z","acquired_at":"2026-11-17T16:05:00Z","image":null,"matched_at":"2026-11-17T16:10:00Z","published_at_source":"declared","summary":"A lab released an open-weights model.","importance":4,"kind":"news","source_type":"original"}},"metadata":{"team":"research"}}`

func webhookHeaders() http.Header {
	h := http.Header{}
	h.Set("webhook-id", "msg_2nY8kTestVector01")
	h.Set("webhook-timestamp", "1763400000")
	h.Set("webhook-signature", "v1,ifN2KIni7msErjuVooGtcP9OlWfUymaJfl41PUpTBMc=")
	return h
}

func TestVerifyWebhookKnownVector(t *testing.T) {
	event, err := keenable.VerifyWebhook([]byte(webhookBody), webhookHeaders(),
		"whsec_a2VlbmFibGUtbW9uaXRvcnMtd2ViaG9vay10ZXN0ISE=", &keenable.WebhookOptions{Now: time.Unix(1763400000, 0)})
	if err != nil {
		t.Fatal(err)
	}
	if event.ID != "msg_2nY8kTestVector01" || event.Type != "monitor.result.found" || event.Data.MonitorID != "mon_test01" {
		t.Fatalf("event %+v", event)
	}
	if event.Data.Result == nil || event.Data.Result.URL != "https://example.com/news/1" || *event.Data.Result.Importance != 4 {
		t.Fatalf("result %+v", event.Data.Result)
	}
	if event.Metadata["team"] != "research" || event.Raw["id"] != "msg_2nY8kTestVector01" {
		t.Fatalf("event %+v", event)
	}
}

func TestVerifyWebhookRefusesAStaleDeliveryByTheClock(t *testing.T) {
	_, err := keenable.VerifyWebhook([]byte(webhookBody), webhookHeaders(),
		"whsec_a2VlbmFibGUtbW9uaXRvcnMtd2ViaG9vay10ZXN0ISE=", nil)
	var bad *keenable.WebhookVerificationError
	if !errors.As(err, &bad) || bad.SDKCode() != keenable.CodeWebhookVerification {
		t.Fatalf("err %v", err)
	}
}

func TestMonitorsDotIDsAreRefused(t *testing.T) {
	c, seen := monitorServer(t, "k", mreply{200, monitorBody})
	ctx := context.Background()
	for _, id := range []string{".", ".."} {
		var bad *keenable.InvalidRequestError
		if _, err := c.MonitorsV1.Get(ctx, id, nil); !errors.As(err, &bad) {
			t.Fatalf("Get(%q) err %v", id, err)
		}
		if _, err := c.MonitorsV1.Delete(ctx, id, nil); !errors.As(err, &bad) {
			t.Fatalf("Delete(%q) err %v", id, err)
		}
	}
	if len(*seen) != 0 {
		t.Fatalf("%d requests, want 0", len(*seen))
	}
}

func TestVerifyWebhookRefusesAnEmptyKeyAndALongTimestamp(t *testing.T) {
	opts := &keenable.WebhookOptions{Now: time.Unix(1763400000, 0)}
	var bad *keenable.WebhookVerificationError
	if _, err := keenable.VerifyWebhook([]byte(webhookBody), webhookHeaders(), "whsec_", opts); !errors.As(err, &bad) {
		t.Fatalf("empty key: err %v", err)
	}
	h := webhookHeaders()
	h.Set("webhook-timestamp", strings.Repeat("1", 400))
	_, err := keenable.VerifyWebhook([]byte(webhookBody), h, "whsec_a2VlbmFibGUtbW9uaXRvcnMtd2ViaG9vay10ZXN0ISE=", opts)
	if !errors.As(err, &bad) || !strings.Contains(err.Error(), "not a Unix time") {
		t.Fatalf("long timestamp: err %v", err)
	}
}

var liveMonitorBody = map[string]any{
	"id": "m", "name": "banks", "status": "active",
	"search":      map[string]any{"query": "banks", "objective": nil, "exclude_domains": nil, "moderation": "moderate"},
	"schedule":    map[string]any{"interval": "90m"},
	"webhook":     map[string]any{"url": "https://example.com/hook", "events": []string{"monitor.delivered"}, "secret": "whsec_x"},
	"max_results": nil, "min_importance": "notable",
	"last_delivery_at": nil, "next_delivery_at": nil,
	"created_at": "2026-12-07T08:00:00Z", "updated_at": "2026-12-07T08:00:00Z",
}

func TestLiveCreateSendsASearchObject(t *testing.T) {
	c, seen := monitorServer(t, "key", mreply{201, liveMonitorBody})
	m, err := c.Monitors.Create(context.Background(), &keenable.LiveCreateParams{
		Search:        keenable.LiveSearch{Query: "banks", ExcludeDomains: []string{"x.com"}},
		Schedule:      &keenable.LiveSchedule{Interval: "90m"},
		Webhook:       &keenable.LiveWebhook{URL: "https://example.com/hook", Headers: map[string]string{"Authorization": "Bearer k"}},
		NoResultLimit: true,
		MinImportance: "notable",
	})
	if err != nil {
		t.Fatal(err)
	}
	if m.Search.Query != "banks" || m.MaxResults != nil || m.MinImportance != "notable" || m.Schedule.Interval != "90m" || m.Webhook.Secret != "whsec_x" {
		t.Fatalf("monitor %+v", m)
	}
	r := (*seen)[0]
	body := r.Body
	search, _ := body["search"].(map[string]any)
	hook, _ := body["webhook"].(map[string]any)
	headers, _ := hook["headers"].(map[string]any)
	maxResults, present := body["max_results"]
	if r.Path != "/v2/monitors" || r.Header.Get("Idempotency-Key") == "" || search["query"] != "banks" || body["query"] != nil ||
		!present || maxResults != nil || body["min_importance"] != "notable" || headers["Authorization"] != "Bearer k" {
		t.Fatalf("request %+v", r)
	}
	c, seen = monitorServer(t, "key", mreply{201, liveMonitorBody})
	if _, err := c.Monitors.Create(context.Background(), &keenable.LiveCreateParams{Search: keenable.LiveSearch{Query: "banks"}, MaxResults: 5}); err != nil {
		t.Fatal(err)
	}
	if (*seen)[0].Body["max_results"] != float64(5) {
		t.Fatalf("max_results %v", (*seen)[0].Body)
	}
	if _, err := c.Monitors.Create(context.Background(), &keenable.LiveCreateParams{}); err == nil {
		t.Fatal("want an error without a query")
	}
}

func TestLiveDeliveryCursorAndRestore(t *testing.T) {
	delivery := map[string]any{
		"id": "dlv_8", "delivered_at": "2026-12-07T08:00:00Z", "truncated": true,
		"results":     []map[string]any{{"id": "r", "url": "https://example.com", "title": "T", "snippet": "S", "matched_at": "2026-12-07T08:00:00Z", "importance": "major"}},
		"next_cursor": nil, "next_url": nil, "reason": nil, "webhook_status": "sent", "webhook_status_code": 200,
	}
	c, seen := monitorServer(t, "key", mreply{200, map[string]any{"data": []map[string]any{delivery}, "has_more": false}}, mreply{200, liveMonitorBody})
	page, err := c.Monitors.Deliveries(context.Background(), "m", &keenable.LiveDeliveryParams{After: "dlv_7"})
	if err != nil || len(page.Data) != 1 || page.Data[0].Results[0].Importance != "major" || *page.Data[0].WebhookStatus != "sent" || page.Data[0].Reason != nil {
		t.Fatalf("deliveries: %+v %v", page, err)
	}
	_, err = c.Monitors.Restore(context.Background(), "m", nil)
	if err != nil || (*seen)[0].Path != "/v2/monitors/m/deliveries" || (*seen)[0].Query.Get("after") != "dlv_7" || page.Data[0].ID != "dlv_8" || (*seen)[1].Path != "/v2/monitors/m/restore" {
		t.Fatalf("calls: %+v %v", *seen, err)
	}
}

func TestLiveDeliveriesSendOrderAndBefore(t *testing.T) {
	empty := mreply{200, map[string]any{"data": []any{}, "has_more": false}}
	c, seen := monitorServer(t, "key", empty, empty)
	if _, err := c.Monitors.Deliveries(context.Background(), "m", &keenable.LiveDeliveryParams{Order: "desc", Before: "dlv_42", Limit: 5}); err != nil {
		t.Fatal(err)
	}
	if _, err := c.Monitors.Deliveries(context.Background(), "m", nil); err != nil {
		t.Fatal(err)
	}
	got := (*seen)[0].Query
	if (*seen)[0].Path != "/v2/monitors/m/deliveries" || got.Get("order") != "desc" || got.Get("before") != "dlv_42" || got.Get("limit") != "5" || got.Has("after") || len(got) != 3 {
		t.Fatalf("query %v", got)
	}
	if len((*seen)[1].Query) != 0 {
		t.Fatalf("default query %v", (*seen)[1].Query)
	}
}

func TestLiveDeliveriesRefuseAPageWithoutADataList(t *testing.T) {
	for _, body := range []map[string]any{{"has_more": true}, {"data": nil, "has_more": true}, {"data": map[string]any{"id": "dlv_1"}}} {
		c, _ := monitorServer(t, "key", mreply{200, body})
		_, err := c.Monitors.Deliveries(context.Background(), "m", nil)
		var apiErr *keenable.APIError
		if !errors.As(err, &apiErr) || apiErr.StatusCode != 200 || !strings.Contains(err.Error(), "data") {
			t.Fatalf("%v: err %v", body, err)
		}
	}
	c, _ := monitorServer(t, "key", mreply{200, map[string]any{"data": []any{}, "has_more": false}})
	page, err := c.Monitors.Deliveries(context.Background(), "m", nil)
	if err != nil || len(page.Data) != 0 || page.HasMore {
		t.Fatalf("empty page %+v %v", page, err)
	}
}

func TestLiveListRefusesAPageWithoutADataList(t *testing.T) {
	for _, body := range []map[string]any{{"has_more": true}, {"data": nil, "has_more": true}, {"data": map[string]any{"id": "m"}}} {
		c, _ := monitorServer(t, "key", mreply{200, body})
		_, err := c.Monitors.List(context.Background(), nil)
		var apiErr *keenable.APIError
		if !errors.As(err, &apiErr) || apiErr.StatusCode != 200 || !strings.Contains(err.Error(), "data") {
			t.Fatalf("%v: err %v", body, err)
		}
	}
	c, _ := monitorServer(t, "key", mreply{200, map[string]any{"data": []any{}, "has_more": false}})
	page, err := c.Monitors.List(context.Background(), nil)
	if err != nil || len(page.Data) != 0 || page.HasMore {
		t.Fatalf("empty page %+v %v", page, err)
	}
}

func TestLiveBulkCreateAndDeliveryCursor(t *testing.T) {
	c, seen := monitorServer(t, "key",
		mreply{201, map[string]any{"data": []any{liveMonitorBody}}},
		mreply{200, map[string]any{
			"results":     []any{map[string]any{"id": "r", "url": "https://example.com", "source_url": "https://example.com/feed"}},
			"next_cursor": "dlv_12.100", "next_url": "https://api.keenable.ai/v2/monitors/m/deliveries/dlv_12?cursor=dlv_12.100",
		}})
	ctx := context.Background()
	out, err := c.Monitors.CreateMany(ctx, []keenable.LiveCreateParams{{Search: keenable.LiveSearch{Query: "banks"}}}, "request-id", nil)
	if err != nil || len(out.Data) != 1 || out.Data[0].ID != "m" {
		t.Fatalf("bulk response %v, %v", out, err)
	}
	rest, err := c.Monitors.DeliveryPage(ctx, "m", "dlv_12", "dlv_12.50", nil)
	if err != nil {
		t.Fatal(err)
	}
	if rest.NextCursor == nil || *rest.NextCursor != "dlv_12.100" || rest.NextURL == nil || *rest.Results[0].SourceURL != "https://example.com/feed" {
		t.Fatalf("result page %+v", rest)
	}
	if (*seen)[0].Header.Get("Idempotency-Key") != "request-id" || (*seen)[0].Body["monitors"] == nil ||
		(*seen)[1].Path != "/v2/monitors/m/deliveries/dlv_12" || (*seen)[1].Query.Get("cursor") != "dlv_12.50" {
		t.Fatalf("requests %+v", *seen)
	}
}

func TestLiveCreateCapRoundTrip(t *testing.T) {
	for _, field := range []string{"", `,"max_results":null`, `,"max_results":17`, `,"schedule":"live"`, `,"schedule":{"interval":"6h"}`, `,"snippet_max_length":500`} {
		raw := `{"search":{"query":"topic"}` + field + "}"
		var input keenable.LiveCreateParams
		if err := json.Unmarshal([]byte(raw), &input); err != nil {
			t.Fatal(err)
		}
		got, err := json.Marshal(input)
		if err != nil || string(got) != raw {
			t.Fatalf("round trip %s: %s, %v", raw, got, err)
		}
	}
}

func TestLiveScheduleJSON(t *testing.T) {
	for raw, live := range map[string]bool{`"live"`: true, `{"interval":"15m"}`: false, `{"cron":"0 9 * * 1-5","timezone":"UTC"}`: false} {
		var s keenable.LiveSchedule
		if err := json.Unmarshal([]byte(raw), &s); err != nil || s.IsLive() != live {
			t.Fatalf("%s: %+v %v", raw, s, err)
		}
		got, err := json.Marshal(s)
		if err != nil || string(got) != raw {
			t.Fatalf("round trip %s: %s %v", raw, got, err)
		}
	}
	var s keenable.LiveSchedule
	if err := json.Unmarshal([]byte(`"weekly"`), &s); err == nil {
		t.Fatal("want an error for a string other than live")
	}
	var nilSchedule *keenable.LiveSchedule
	if nilSchedule.IsLive() || !keenable.ScheduleLive().IsLive() {
		t.Fatal("IsLive")
	}
}

func TestLiveCreateLiveDefaultAndSnippetLength(t *testing.T) {
	live := map[string]any{}
	for k, v := range liveMonitorBody {
		live[k] = v
	}
	live["schedule"], live["snippet_max_length"] = "live", 500
	c, seen := monitorServer(t, "key", mreply{201, live}, mreply{201, liveMonitorBody})
	ctx := context.Background()
	n := 500
	m, err := c.Monitors.Create(ctx, &keenable.LiveCreateParams{Search: keenable.LiveSearch{Query: "banks"}, Schedule: keenable.ScheduleLive(), SnippetMaxLength: &n})
	if err != nil || !m.Schedule.IsLive() || m.SnippetMaxLength == nil || *m.SnippetMaxLength != 500 {
		t.Fatalf("live monitor %+v %v", m, err)
	}
	if body := (*seen)[0].Body; body["schedule"] != "live" || body["snippet_max_length"] != float64(500) {
		t.Fatalf("live request %v", body)
	}
	m, err = c.Monitors.Create(ctx, &keenable.LiveCreateParams{Search: keenable.LiveSearch{Query: "banks"}})
	if err != nil || m.SnippetMaxLength != nil {
		t.Fatalf("default monitor %+v %v", m, err)
	}
	if _, sent := (*seen)[1].Body["schedule"]; sent {
		t.Fatalf("an omitted schedule is not sent: %v", (*seen)[1].Body)
	}
	if _, sent := (*seen)[1].Body["snippet_max_length"]; sent {
		t.Fatalf("an unset snippet_max_length is not sent: %v", (*seen)[1].Body)
	}
}

func TestLiveDeleteReturnsDeletedMonitors(t *testing.T) {
	deleted := map[string]any{}
	for k, v := range liveMonitorBody {
		deleted[k] = v
	}
	deleted["status"], deleted["deleted_at"], deleted["restorable_until"] = "deleted", "2026-12-08T00:00:00Z", "2027-01-07T00:00:00Z"
	c, seen := monitorServer(t, "key",
		mreply{200, deleted},
		mreply{200, map[string]any{"affected": []string{"m"}, "not_found": []string{}, "data": []any{deleted}}},
		mreply{200, map[string]any{"affected": []string{"m"}, "not_found": []string{}, "secrets": []any{map[string]any{"id": "m", "webhook": map[string]any{"secret": "whsec_y"}}}}})
	ctx := context.Background()
	m, err := c.Monitors.Delete(ctx, "m", nil)
	if err != nil || m.Status != "deleted" || m.DeletedAt == nil || *m.DeletedAt != "2026-12-08T00:00:00Z" || *m.RestorableUntil != "2027-01-07T00:00:00Z" {
		t.Fatalf("delete %+v %v", m, err)
	}
	many, err := c.Monitors.DeleteMany(ctx, keenable.LiveBulkSelector{IDs: []string{"m"}}, nil)
	if err != nil || len(many.Data) != 1 || many.Data[0].Status != "deleted" || *many.Data[0].DeletedAt != "2026-12-08T00:00:00Z" || many.Affected[0] != "m" || len(many.NotFound) != 0 {
		t.Fatalf("delete many %+v %v", many, err)
	}
	updated, err := c.Monitors.UpdateMany(ctx, keenable.LiveBulkSelector{IDs: []string{"m"}}, map[string]any{"schedule": keenable.ScheduleLive(), "snippet_max_length": nil}, nil)
	if err != nil || updated.Secrets[0].Webhook.Secret != "whsec_y" {
		t.Fatalf("update many %+v %v", updated, err)
	}
	set, _ := (*seen)[2].Body["set"].(map[string]any)
	if v, present := set["snippet_max_length"]; set["schedule"] != "live" || !present || v != nil {
		t.Fatalf("update many request %v", (*seen)[2].Body)
	}
	if (*seen)[0].Method != "DELETE" || (*seen)[0].Path != "/v2/monitors/m" || (*seen)[1].Method != "DELETE" || (*seen)[1].Path != "/v2/monitors" {
		t.Fatalf("requests %+v", *seen)
	}
}

func TestLiveDeleteManyReturnsDeletedMonitors(t *testing.T) {
	const timestamp = "2026-12-09T18:01:20Z"
	c, _ := monitorServer(t, "key", mreply{200, map[string]any{
		"affected": []string{"m"}, "not_found": []string{},
		"data": []any{map[string]any{"id": "m", "status": "deleted", "deleted_at": timestamp}},
	}})
	out, err := c.Monitors.DeleteMany(context.Background(), keenable.LiveBulkSelector{IDs: []string{"m"}}, nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(out.Data) != 1 || out.Data[0].DeletedAt == nil || *out.Data[0].DeletedAt != timestamp || out.Data[0].Status != "deleted" {
		t.Fatalf("deleted monitor details: %+v", out)
	}
}

func TestLiveUpdateSendsAPartialSearch(t *testing.T) {
	c, seen := monitorServer(t, "key", mreply{200, liveMonitorBody})
	if _, err := c.Monitors.Update(context.Background(), "m", map[string]any{"search": map[string]any{"objective": "deals"}}, nil); err != nil {
		t.Fatal(err)
	}
	search, _ := (*seen)[0].Body["search"].(map[string]any)
	if len(search) != 1 || search["objective"] != "deals" {
		t.Fatalf("partial search %v", (*seen)[0].Body)
	}
}

func TestWebhookEventDataMarshalKeepsTheMonitor(t *testing.T) {
	cases := map[string]string{
		"v1": `{"monitor_id":"mon_1","monitor":{"id":"mon_1","object":"monitor","type":"search","status":"active","created_at":"2026-12-06T12:00:00Z","updated_at":"2026-12-06T12:00:00Z"}}`,
		"v2": `{"monitor_id":"mon_a","monitor":{"id":"mon_a","name":"bank openings","status":"deleted","search":{"query":"bank openings"},"schedule":"live","max_results":null,"min_importance":"notable","deleted_at":"2026-12-06T13:00:00Z"}}`,
	}
	for name, body := range cases {
		t.Run(name, func(t *testing.T) {
			var first keenable.WebhookEventData
			if err := json.Unmarshal([]byte(body), &first); err != nil {
				t.Fatal(err)
			}
			out, err := json.Marshal(first)
			if err != nil {
				t.Fatal(err)
			}
			var keys map[string]json.RawMessage
			if err := json.Unmarshal(out, &keys); err != nil {
				t.Fatal(err)
			}
			if _, ok := keys["monitor"]; !ok {
				t.Fatalf("monitor dropped: %s", out)
			}
			var again keenable.WebhookEventData
			if err := json.Unmarshal(out, &again); err != nil {
				t.Fatal(err)
			}
			if !reflect.DeepEqual(first, again) {
				t.Fatalf("round trip changed the data:\n%+v\n%+v", first, again)
			}
			if name == "v1" && (again.Monitor == nil || again.LiveMonitor != nil || again.Monitor.ID != "mon_1") {
				t.Fatalf("v1 monitor not kept: %+v", again)
			}
			if name == "v2" && (again.LiveMonitor == nil || again.Monitor != nil || !again.LiveMonitor.Schedule.IsLive() || again.LiveMonitor.DeletedAt == nil) {
				t.Fatalf("v2 monitor not kept: %+v", again)
			}
		})
	}
}

func TestWebhookEventDataMarshalRefusesBothMonitors(t *testing.T) {
	_, err := json.Marshal(keenable.WebhookEventData{Monitor: &keenable.Monitor{ID: "a"}, LiveMonitor: &keenable.LiveMonitor{ID: "b"}})
	if err == nil {
		t.Fatal("want an error when both monitors are set")
	}
}

func TestLiveScheduleRefusesLiveWithOtherFields(t *testing.T) {
	for _, edit := range []func(*keenable.LiveSchedule){
		func(s *keenable.LiveSchedule) { s.Interval = "6h" },
		func(s *keenable.LiveSchedule) { s.Cron = "0 8 * * *" },
		func(s *keenable.LiveSchedule) { s.Timezone = "Europe/London" },
	} {
		s := keenable.ScheduleLive()
		edit(s)
		if _, err := json.Marshal(s); err == nil {
			t.Fatalf("want an error for %+v", *s)
		}
		if _, err := json.Marshal(keenable.LiveCreateParams{Search: keenable.LiveSearch{Query: "q"}, Schedule: s}); err == nil {
			t.Fatalf("want create params to refuse %+v", *s)
		}
	}
	c, seen := monitorServer(t, "k", mreply{201, map[string]any{}})
	mixed := keenable.ScheduleLive()
	mixed.Cron = "0 8 * * *"
	_, err := c.Monitors.Create(context.Background(), &keenable.LiveCreateParams{Search: keenable.LiveSearch{Query: "q"}, Schedule: mixed})
	var invalid *keenable.InvalidRequestError
	if !errors.As(err, &invalid) || len(*seen) != 0 {
		t.Fatalf("want InvalidRequestError and nothing sent, got %v and %d requests", err, len(*seen))
	}
	out, err := json.Marshal(keenable.ScheduleLive())
	if err != nil || string(out) != `"live"` {
		t.Fatalf("live alone: %s %v", out, err)
	}
}

func TestFormattingLeavesOutWebhookSecrets(t *testing.T) {
	c, _ := monitorServer(t, "k", mreply{201, monitorBody},
		mreply{201, map[string]any{"data": []any{liveMonitorBody}}})
	ctx := context.Background()
	m, err := c.MonitorsV1.Create(ctx, &keenable.MonitorCreateParams{Search: keenable.MonitorSearchParams{Query: "q"}})
	if err != nil {
		t.Fatal(err)
	}
	if m.Webhook == nil || m.Webhook.Secret == nil || *m.Webhook.Secret != "whsec_abc" {
		t.Fatalf("webhook %+v", m.Webhook)
	}
	hook, _ := m.Raw["webhook"].(map[string]any)
	if hook["secret"] != "whsec_abc" {
		t.Fatalf("raw %v", m.Raw)
	}
	printed := fmt.Sprintf("%v %+v %#v %v %+v %s", m, m, m, *m, m.Webhook, m)
	if strings.Contains(printed, "whsec_abc") || !strings.Contains(printed, "mon_1") {
		t.Fatalf("printed %s", printed)
	}
	page, err := c.Monitors.CreateMany(ctx, []keenable.LiveCreateParams{{Search: keenable.LiveSearch{Query: "banks"}}}, "", nil)
	if err != nil {
		t.Fatal(err)
	}
	printed = fmt.Sprintf("%v %+v %#v %v", page, page, page, *page)
	if strings.Contains(printed, "whsec_x") || !strings.Contains(printed, "banks") {
		t.Fatalf("printed %s", printed)
	}
	hookIn := keenable.LiveWebhook{URL: "https://example.com/hook", Secret: "whsec_y", Headers: map[string]string{"Authorization": "Bearer token-1"}}
	params := keenable.LiveCreateParams{Search: keenable.LiveSearch{Query: "banks"}, Webhook: &hookIn}
	printed = fmt.Sprintf("%v %+v %#v %v %+v", hookIn, hookIn, hookIn, &hookIn, params)
	if strings.Contains(printed, "whsec_y") || strings.Contains(printed, "token-1") || !strings.Contains(printed, "example.com/hook") {
		t.Fatalf("printed %s", printed)
	}
	if hookIn.Secret != "whsec_y" || hookIn.Headers["Authorization"] != "Bearer token-1" {
		t.Fatal("formatting changed the webhook")
	}
}

func TestLiveMonitorEmbeddedKeepsItsOwnFields(t *testing.T) {
	type record struct {
		keenable.LiveMonitor
		OwnerID string `json:"owner_id"`
	}
	out, err := json.Marshal(record{LiveMonitor: keenable.LiveMonitor{ID: "mon_a", Search: keenable.LiveSearch{Query: "banks"}}, OwnerID: "u1"})
	if err != nil {
		t.Fatal(err)
	}
	var keys map[string]any
	if err := json.Unmarshal(out, &keys); err != nil {
		t.Fatal(err)
	}
	if keys["owner_id"] != "u1" || keys["id"] != "mon_a" {
		t.Fatalf("encoded %s", out)
	}
	data := keenable.WebhookEventData{MonitorID: "mon_a", LiveMonitor: &keenable.LiveMonitor{ID: "mon_a", Search: keenable.LiveSearch{Query: "banks", Moderation: "moderate"}}}
	out, err = json.Marshal(data)
	if err != nil {
		t.Fatal(err)
	}
	var event struct {
		Monitor struct {
			Search map[string]any `json:"search"`
		} `json:"monitor"`
	}
	if err := json.Unmarshal(out, &event); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{"query": "banks", "objective": nil, "exclude_domains": nil, "moderation": "moderate"}
	if !reflect.DeepEqual(event.Monitor.Search, want) {
		t.Fatalf("search %v", event.Monitor.Search)
	}
}

func TestLivePagesRefuseRowsThatAreNotObjects(t *testing.T) {
	for _, row := range []any{nil, "dlv_1", 3, []any{"dlv_1"}} {
		body := map[string]any{"data": []any{row}, "has_more": true, "request_id": "req-1"}
		c, _ := monitorServer(t, "key", mreply{200, body}, mreply{200, body})
		_, derr := c.Monitors.Deliveries(context.Background(), "m", nil)
		_, lerr := c.Monitors.List(context.Background(), nil)
		for _, err := range []error{derr, lerr} {
			var apiErr *keenable.APIError
			if !errors.As(err, &apiErr) || apiErr.RequestID != "req-1" || apiErr.StatusCode != 200 {
				t.Fatalf("row %v: err %v", row, err)
			}
		}
	}
	body := map[string]any{"data": []any{nil}, "has_more": true}
	c, _ := monitorServer(t, "key", mreply{200, body})
	_, err := c.Monitors.Deliveries(context.Background(), "m", nil)
	if err == nil || !strings.Contains(err.Error(), "each entry of data must be an object") {
		t.Fatalf("null row: err %v", err)
	}
}

func TestMalformedRepliesKeepTheStatusAndAdviseOnWrites(t *testing.T) {
	pending := map[string]any{"status": "pending", "request_id": "req-body"}
	c, _ := monitorServer(t, "key", mreply{202, pending}, mreply{202, pending}, mreply{200, map[string]any{"affected": "m"}})
	ctx := context.Background()
	_, derr := c.Monitors.Deliveries(ctx, "m", nil)
	_, lerr := c.Monitors.List(ctx, nil)
	for _, err := range []error{derr, lerr} {
		var apiErr *keenable.APIError
		if !errors.As(err, &apiErr) || apiErr.StatusCode != 202 || apiErr.RequestID != "req-body" || !strings.Contains(err.Error(), "Retry the request") {
			t.Fatalf("err %v", err)
		}
	}
	_, err := c.Monitors.DeleteMany(ctx, keenable.LiveBulkSelector{IDs: []string{"m"}}, nil)
	if err == nil || !strings.Contains(err.Error(), "may have been applied") || strings.Contains(err.Error(), "Retry the request") {
		t.Fatalf("write err %v", err)
	}
}
