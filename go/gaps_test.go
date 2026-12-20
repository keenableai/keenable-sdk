package keenable_test

import (
	"context"
	"encoding/json"
	"errors"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/keenableai/keenable-sdk/go"
)

func TestFetchPageStatusWarningsAcquiredAt(t *testing.T) {
	c, _ := start(t, reply(200, `{"status":"partial","results":[
		{"url":"https://a.com","title":"A","content":"x","status":"ok","acquired_at":"2026-12-01T10:00:00Z",
		 "warnings":[{"code":"prompt_input_truncated","path":"/content/prompt","message":"cut"}]},
		{"url":"https://b.com","status":"invalid_url","error":{"status":400,"error":"bad"}}]}`), nil)
	resp, err := c.Fetch(context.Background(), []string{"https://a.com", "https://b.com"})
	if err != nil {
		t.Fatal(err)
	}
	if resp.Status != "partial" || resp.Results[0].Status != "ok" || resp.Results[1].Status != "invalid_url" {
		t.Fatalf("status = %q %q %q", resp.Status, resp.Results[0].Status, resp.Results[1].Status)
	}
	p := resp.Results[0]
	if p.AcquiredAt == nil || *p.AcquiredAt != "2026-12-01T10:00:00Z" {
		t.Fatalf("AcquiredAt = %v", p.AcquiredAt)
	}
	want := []keenable.SearchWarning{{Code: "prompt_input_truncated", Path: "/content/prompt", Message: "cut"}}
	if !reflect.DeepEqual(p.Warnings, want) {
		t.Fatalf("warnings = %v", p.Warnings)
	}
	if resp.Results[1].Warnings != nil || resp.Results[1].AcquiredAt != nil {
		t.Fatalf("absent fields should be nil: %+v", resp.Results[1])
	}
}

func TestFetchBatchDoesNotSendRefusedURLsAndKeepsFailingWhenAllAreRefused(t *testing.T) {
	c, seen := start(t, reply(200, `{"id":"fch_x","status":"ok","results":[{"id":"fch_x.1","url":"https://ok.com","content":"c","status":"ok"}]}`), nil)
	resp, err := c.Fetch(context.Background(), []string{"ftp://example.com/", "https://ok.com"})
	if err != nil {
		t.Fatalf("a batch with one good URL must be sent: %v", err)
	}
	if len(*seen) != 1 || len(resp.Results) != 2 {
		t.Fatalf("requests=%d results=%d", len(*seen), len(resp.Results))
	}
	if got := payloadOf(t, (*seen)[0])["urls"]; !reflect.DeepEqual(got, []any{"https://ok.com"}) {
		t.Fatalf("urls = %v", got)
	}
	local := resp.Results[0]
	if local.URL != "ftp://example.com/" || local.Status != "invalid_url" || local.Error == nil || local.Error.Code != "invalid_parameter" || local.Error.Status != 400 || local.Error.Message == "" || local.ID != "" {
		t.Fatalf("local entry = %+v", local)
	}
	if resp.Results[1].ID != "fch_x.1" || resp.Status != "partial" {
		t.Fatalf("results[1] = %+v status %q", resp.Results[1], resp.Status)
	}

	for _, urls := range [][]string{{"ftp://example.com/"}, {"ftp://example.com/", "http://127.0.0.1/"}, {"https://ok.com", ""}, {"https://ok.com", " https://b.com"}} {
		before := len(*seen)
		var invalid *keenable.InvalidRequestError
		if _, err := c.Fetch(context.Background(), urls); !errors.As(err, &invalid) {
			t.Fatalf("%v: err = %v", urls, err)
		}
		if len(*seen) != before {
			t.Fatalf("%v: a request was sent", urls)
		}
	}
}

func TestBillingVariants(t *testing.T) {
	body := `{"prices":[{"sku":"search.pro","unit":"search","unit_price":{"amount":0.0004,"amount_decimal":"0.0004","currency":"usd"},
	"variants":[
	 {"snippets":false,"data_policy":"standard","unit_price":{"amount":0.0004,"amount_decimal":"0.0004","currency":"usd"},"source":"contract"},
	 {"snippets":true,"data_policy":"zdr","unit_price":{"amount":0.0021,"amount_decimal":"0.0021","currency":"usd"},"source":"list"},
	 {"snippets":"yes","data_policy":"zdr","unit_price":{"amount":1},"source":"list"},
	 {"snippets":true,"unit_price":{"amount":1},"source":"list"},
	 {"snippets":true,"data_policy":"zdr","source":"list"},
	 "junk"]},
	 {"sku":"fetch","unit":"page","unit_price":{"amount":0.001,"currency":"usd"}}],"account":null}`
	c, _ := start(t, reply(200, body), nil)
	b, err := c.Billing(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	v := b.Prices[0].Variants
	if len(v) != 2 {
		t.Fatalf("variants = %+v", v)
	}
	if v[0].Snippets || v[0].DataPolicy != "standard" || v[0].Source != "contract" || v[0].UnitPrice.AmountDecimal != "0.0004" {
		t.Fatalf("variant 0 = %+v", v[0])
	}
	if !v[1].Snippets || v[1].DataPolicy != "zdr" || v[1].Source != "list" || v[1].UnitPrice.AmountDecimal != "0.0021" {
		t.Fatalf("variant 1 = %+v", v[1])
	}
	if b.Prices[1].Variants != nil {
		t.Fatalf("absent variants should be nil: %v", b.Prices[1].Variants)
	}
}

func TestSearchMaxImagesAndMedia(t *testing.T) {
	c, seen := start(t, reply(200, `{"query":"q","results":[
		{"title":"t","url":"https://a.com","snippet":"s","image":"https://a.com/i.png","favicon":"https://a.com/f.ico",
		 "images":[{"url":"https://a.com/1.png","alt":"one"},{"url":"https://a.com/2.png","alt":""},{"alt":"no url"}]},
		{"title":"u","url":"https://b.com","snippet":"s","image":"","favicon":null}]}`), nil)
	three := 3
	resp, err := c.Search(context.Background(), "q", &keenable.SearchOptions{MaxImages: &three})
	if err != nil {
		t.Fatal(err)
	}
	if got := payloadOf(t, one(t, seen))["max_images"]; got != float64(3) {
		t.Fatalf("max_images = %v", got)
	}
	r := resp.Results[0]
	if r.Image == nil || *r.Image != "https://a.com/i.png" || r.Favicon == nil || *r.Favicon != "https://a.com/f.ico" {
		t.Fatalf("image/favicon = %v %v", r.Image, r.Favicon)
	}
	if len(r.Images) != 2 || r.Images[0].Alt == nil || *r.Images[0].Alt != "one" || r.Images[1].Alt != nil {
		t.Fatalf("images = %+v", r.Images)
	}
	r = resp.Results[1]
	if r.Image != nil || r.Favicon != nil || r.Images != nil {
		t.Fatalf("blank values must be nil: %+v", r)
	}
}

func TestSearchMaxImagesZeroIsSentAndNilIsNot(t *testing.T) {
	c, seen := start(t, reply(200, `{"query":"q","results":[]}`), nil)
	zero := 0
	if _, err := c.Search(context.Background(), "q", &keenable.SearchOptions{MaxImages: &zero}); err != nil {
		t.Fatal(err)
	}
	if _, err := c.Search(context.Background(), "q", &keenable.SearchOptions{}); err != nil {
		t.Fatal(err)
	}
	if v, ok := payloadOf(t, (*seen)[0])["max_images"]; !ok || v != float64(0) {
		t.Fatalf("zero not sent: %v", v)
	}
	if _, ok := payloadOf(t, (*seen)[1])["max_images"]; ok {
		t.Fatal("nil MaxImages was sent")
	}
}

func TestKeylessMonthlyBudgetExhaustedIsReturnedAtOnce(t *testing.T) {
	body := `{"error":"rate_limited","type":"rate_limit_error","code":"keyless_monthly_budget_exhausted","message":"over budget","retryable":true,"retry_after_seconds":259200}`
	c, n, _ := scripted(t, nil, reply(429, body, "Retry-After", "259200"))
	_, err := c.Search(context.Background(), "q", nil)
	var rl *keenable.RateLimitError
	if !errors.As(err, &rl) {
		t.Fatalf("err = %v", err)
	}
	if rl.APICode != "keyless_monthly_budget_exhausted" || rl.RetryAfter != 72*time.Hour || rl.RateLimit != nil {
		t.Fatalf("APICode=%q RetryAfter=%v RateLimit=%v", rl.APICode, rl.RetryAfter, rl.RateLimit)
	}
	if n.Load() != 1 {
		t.Fatalf("attempts = %d", n.Load())
	}
	if waits := keenable.TakeWaits(); len(waits) != 0 {
		t.Fatalf("waited %v", waits)
	}
}

func TestLiveMonitorsListActivity(t *testing.T) {
	list := map[string]any{
		"data": []any{map[string]any{"id": "mon_1", "name": "n", "status": "active"}}, "has_more": false, "next_cursor": nil,
		"activity": map[string]any{"active": 2, "empty": 1, "with_matches": 4, "by_importance": map[string]any{"notable": 3}},
		"page_activity": map[string]any{
			"mon_1": map[string]any{"deliveries_7d": 5, "last_matches": nil, "days": []any{map[string]any{
				"date": "2026-12-17", "deliveries": 3, "results": 5,
				"spend": map[string]any{"amount": 0.012, "amount_decimal": "0.012", "currency": "usd"}}}},
			"mon_2": map[string]any{"deliveries_7d": 0, "last_matches": 2},
		},
	}
	c, seen := monitorServer(t, "k", mreply{200, list}, mreply{200, map[string]any{"data": []any{}, "has_more": false, "next_cursor": nil}})
	page, err := c.Monitors.List(context.Background(), &keenable.MonitorListParams{Activity: true})
	if err != nil {
		t.Fatal(err)
	}
	if (*seen)[0].Query.Get("activity") != "true" {
		t.Fatalf("query %v", (*seen)[0].Query)
	}
	if page.Activity == nil || page.Activity.Active != 2 || page.Activity.WithMatches != 4 || page.Activity.ByImportance["notable"] != 3 || page.Activity.Days != nil {
		t.Fatalf("activity = %+v", page.Activity)
	}
	pa := page.PageActivity["mon_1"]
	if pa.Deliveries7d != 5 || pa.LastMatches != nil || len(pa.Days) != 1 || pa.Days[0].Spend.AmountDecimal != "0.012" || pa.Days[0].Results != 5 {
		t.Fatalf("page activity = %+v", pa)
	}
	old := page.PageActivity["mon_2"]
	if old.LastMatches == nil || *old.LastMatches != 2 || old.Days != nil {
		t.Fatalf("a server without days: %+v", old)
	}
	if _, err := c.Monitors.List(context.Background(), nil); err != nil {
		t.Fatal(err)
	}
	if _, ok := (*seen)[1].Query["activity"]; ok {
		t.Fatalf("activity sent by default: %v", (*seen)[1].Query)
	}
}

func TestLiveMonitorsListAllIgnoresActivity(t *testing.T) {
	c, seen := monitorServer(t, "k",
		mreply{200, map[string]any{"data": []any{map[string]any{"id": "mon_1"}}, "has_more": true, "next_cursor": "c1"}},
		mreply{200, map[string]any{"data": []any{map[string]any{"id": "mon_2"}}, "has_more": false, "next_cursor": nil}},
	)
	it := c.Monitors.ListAll(context.Background(), &keenable.MonitorListParams{Activity: true})
	for it.Next() {
	}
	if it.Err() != nil || len(*seen) != 2 {
		t.Fatalf("err=%v requests=%d", it.Err(), len(*seen))
	}
	for _, r := range *seen {
		if _, ok := r.Query["activity"]; ok {
			t.Fatalf("query %v", r.Query)
		}
	}
}

func TestLiveMonitorsGetWithActivity(t *testing.T) {
	body := map[string]any{"id": "mon_1", "status": "active", "activity": map[string]any{
		"active": 1, "empty": 0, "with_matches": 2, "by_importance": map[string]any{"major": 1},
		"days": []any{map[string]any{"date": "2026-12-17", "deliveries": 3, "results": 5,
			"spend": map[string]any{"amount": 0.012, "amount_decimal": "0.012", "currency": "usd"}}},
	}}
	c, seen := monitorServer(t, "k", mreply{200, body}, mreply{200, map[string]any{"id": "mon_1"}}, mreply{200, map[string]any{"id": "mon_1"}})
	m, err := c.Monitors.GetWithOptions(context.Background(), "mon_1", &keenable.LiveGetParams{Activity: true})
	if err != nil {
		t.Fatal(err)
	}
	if (*seen)[0].Query.Get("activity") != "true" || (*seen)[0].Path != "/v2/monitors/mon_1" {
		t.Fatalf("request %+v", (*seen)[0])
	}
	if m.Activity == nil || m.Activity.WithMatches != 2 || len(m.Activity.Days) != 1 || m.Activity.Days[0].Date != "2026-12-17" || m.Activity.Days[0].Spend.AmountDecimal != "0.012" {
		t.Fatalf("activity = %+v", m.Activity)
	}
	for _, p := range []*keenable.LiveGetParams{nil, {}} {
		m, err := c.Monitors.GetWithOptions(context.Background(), "mon_1", p)
		if err != nil || m.Activity != nil {
			t.Fatalf("err=%v activity=%v", err, m.Activity)
		}
	}
	if _, ok := (*seen)[1].Query["activity"]; ok {
		t.Fatalf("activity sent by default: %v", (*seen)[1].Query)
	}
	if _, ok := (*seen)[2].Query["activity"]; ok {
		t.Fatalf("activity sent by default: %v", (*seen)[2].Query)
	}
}

func TestActivityDaySpendFillsAmountDecimalFromTheResponse(t *testing.T) {
	day := `{"date":"2026-12-17","deliveries":2,"results":3,"spend":{"amount":0.012,"currency":"usd"}}`
	odd := `{"date":"2026-12-18","deliveries":0,"results":0,"spend":{"amount":"0.5","currency":"usd"}}`
	c, _ := start(t, reply(200, `{"id":"mon_1","activity":{"active":1,"empty":0,"with_matches":1,"by_importance":{},"days":[`+day+`,`+odd+`]}}`), keyed())
	m, err := c.Monitors.GetWithOptions(context.Background(), "mon_1", &keenable.LiveGetParams{Activity: true})
	if err != nil {
		t.Fatal(err)
	}
	days := m.Activity.Days
	if len(days) != 2 || days[0].Spend.AmountDecimal != "0.012" || days[0].Spend.Currency != "usd" || days[0].Results != 3 {
		t.Fatalf("got %+v", days)
	}
	if days[1].Spend.Amount != 0 || days[1].Spend.AmountDecimal != "0" {
		t.Fatalf("a string amount reads as 0, as elsewhere: %+v", days[1])
	}
}

func TestListPageActivityDaySpendFillsAmountDecimal(t *testing.T) {
	c, _ := start(t, reply(200, `{"data":[],"has_more":false,"page_activity":{"mon_1":{"deliveries_7d":5,"last_matches":2,
		"days":[{"date":"2026-12-17","deliveries":2,"results":3,"spend":{"amount":0.012,"currency":"usd"}}]}}}`), keyed())
	page, err := c.Monitors.List(context.Background(), &keenable.MonitorListParams{Activity: true})
	if err != nil {
		t.Fatal(err)
	}
	if got := page.PageActivity["mon_1"].Days; len(got) != 1 || got[0].Spend.AmountDecimal != "0.012" {
		t.Fatalf("got %+v", page.PageActivity)
	}
}

func TestMoneyAndActivityDayDecodeAsPlainStructs(t *testing.T) {
	var invoice struct {
		keenable.Money
		InvoiceID string `json:"invoice_id"`
	}
	if err := json.Unmarshal([]byte(`{"amount":2,"currency":"usd","invoice_id":"inv_1"}`), &invoice); err != nil {
		t.Fatal(err)
	}
	if invoice.InvoiceID != "inv_1" || invoice.Amount != 2 || invoice.Currency != "usd" {
		t.Fatalf("got %+v", invoice)
	}
	var row struct {
		keenable.LiveActivityDay
		MonitorID string `json:"monitor_id"`
	}
	if err := json.Unmarshal([]byte(`{"date":"2026-12-17","results":3,"monitor_id":"mon_1","spend":{"amount":0.012,"currency":"usd"}}`), &row); err != nil {
		t.Fatal(err)
	}
	if row.MonitorID != "mon_1" || row.Date != "2026-12-17" || row.Results != 3 || row.Spend.Amount != 0.012 {
		t.Fatalf("got %+v", row)
	}
	var m keenable.Money
	if err := json.Unmarshal([]byte(`{"amount":"not a number","currency":"usd"}`), &m); err == nil {
		t.Fatalf("a malformed amount must be a type error, got %+v", m)
	}
	var day keenable.LiveActivityDay
	if err := json.Unmarshal([]byte(`{"spend":{"amount":"not a number"}}`), &day); err == nil {
		t.Fatalf("a malformed spend must be a type error, got %+v", day)
	}
}

func TestFetchBatchKeepsRawAsTheServerSentIt(t *testing.T) {
	body := `{"id":"fch_x","status":"ok","results":[{"id":"fch_x.1","url":"https://ok.com","content":"c","status":"ok"}]}`
	c, _ := start(t, reply(200, body), keyed())
	resp, err := c.Fetch(context.Background(), []string{"https://ok.com", "http://10.0.0.1/?sig=secret"})
	if err != nil {
		t.Fatal(err)
	}
	encoded, _ := json.Marshal(resp.Raw)
	if strings.Contains(string(encoded), "10.0.0.1") || resp.Raw["status"] != "ok" {
		t.Fatalf("Raw = %s", encoded)
	}
	local := resp.Results[1]
	if resp.Status != "partial" || local.Error.Code != "private_url_not_allowed" || local.Error.Status != 403 || local.Error.Type != "permission_error" {
		t.Fatalf("status %q local %+v", resp.Status, local.Error)
	}
}
