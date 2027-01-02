package keenable_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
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

var searchBody = map[string]any{
	"query": "wafer scale engine",
	"mode":  "pro",
	"results": []any{
		map[string]any{
			"title":        "How Cerebras works",
			"url":          "https://cerebras.ai/chip",
			"description":  "",
			"snippet":      "The WSE keeps the whole model\nin on-chip memory.",
			"published_at": "2026-05-31T23:57:19Z",
			"acquired_at":  "2026-07-24T01:32:23Z",
		},
		map[string]any{
			"title":   "MoE guide",
			"url":     "https://cerebras.ai/blog/moe-guide-scale",
			"snippet": "Mixture-of-experts routing at scale.",
		},
	},
}

var pageBody = map[string]any{
	"url":         "https://example.com/",
	"title":       "Example Domain",
	"content":     "# Example Domain\n\nThis domain is for use in examples.",
	"description": "",
}

var fetchBody = map[string]any{"results": []any{pageBody}}

type captured struct {
	Path   string
	Query  url.Values
	Header http.Header
	Body   []byte
}

var captureMu sync.Mutex

// Canonical agent-facing objective description, shared with the Keenable MCP tool and the docs tool definitions.
const canonicalObjectiveDescription = "Strongly encouraged: always fill this in. Write 2-3 natural sentences, with no field labels and no line breaks, that cover: the facts, figures, dates or names a useful page would state (only ones you actually know; never guess); task context the query does not state (who, where, when, eligibility, date window); which kinds of sources count or must be excluded; what is already established from earlier steps; and what is still unknown. Do not paste the conversation. At most 1,000 characters."

func capture(next http.Handler) (*[]captured, http.Handler) {
	seen := &[]captured{}
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		_ = r.Body.Close()
		// Concurrent calls reach the handler from several goroutines.
		captureMu.Lock()
		*seen = append(*seen, captured{
			Path:   r.URL.Path,
			Query:  r.URL.Query(),
			Header: r.Header.Clone(),
			Body:   body,
		})
		captureMu.Unlock()
		next.ServeHTTP(w, r)
	})
	return seen, h
}

func jsonHandler(status int, body any) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, err := json.Marshal(body)
		if err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		_, _ = w.Write(raw)
	})
}

func textHandler(status int, body string) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(status)
		_, _ = w.Write([]byte(body))
	})
}

func routed() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if strings.Contains(r.URL.Path, "/v1/search") {
			jsonHandler(http.StatusOK, searchBody).ServeHTTP(w, r)
			return
		}
		jsonHandler(http.StatusOK, fetchBody).ServeHTTP(w, r)
	})
}

func start(t *testing.T, h http.Handler, opts *keenable.Options) (*keenable.Client, *[]captured) {
	t.Helper()
	seen, handler := capture(h)
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)
	if opts == nil {
		opts = &keenable.Options{}
	}
	if opts.MaxRetries == nil {
		// Most tests check one response's handling; retries have their own.
		none := 0
		opts.MaxRetries = &none
	}
	base := srv.URL
	opts.BaseURL = &base
	c, err := keenable.New(opts)
	if err != nil {
		t.Fatalf("New: %v", err)
	}
	t.Cleanup(c.Close)
	return c, seen
}

func startKeyless(t *testing.T, h http.Handler, opts *keenable.Options) (*keenable.Client, *[]captured) {
	t.Helper()
	t.Setenv("KEENABLE_API_KEY", "")
	t.Setenv("KEENABLE_API_URL", "")
	return start(t, h, opts)
}

func one(t *testing.T, seen *[]captured) captured {
	t.Helper()
	if len(*seen) != 1 {
		t.Fatalf("got %d requests, want 1", len(*seen))
	}
	return (*seen)[0]
}

func payloadOf(t *testing.T, req captured) map[string]any {
	t.Helper()
	var payload map[string]any
	if err := json.Unmarshal(req.Body, &payload); err != nil {
		t.Fatalf("body: %v", err)
	}
	return payload
}

func TestSearchParsesResults(t *testing.T) {
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	resp, err := c.Search(context.Background(), "wafer scale engine", nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(resp.Results) != 2 {
		t.Fatalf("len %d", len(resp.Results))
	}
	first := resp.Results[0]
	if first.Title != "How Cerebras works" {
		t.Fatal(first.Title)
	}
	if !strings.HasPrefix(first.Snippet, "The WSE") {
		t.Fatal(first.Snippet)
	}
	// An API that still sends the empty description: only Raw carries it.
	if first.Raw["description"] != "" {
		t.Fatalf("raw description %#v", first.Raw["description"])
	}
	if first.PublishedAt == nil || *first.PublishedAt != "2026-05-31T23:57:19Z" {
		t.Fatalf("published %#v", first.PublishedAt)
	}
	if first.AcquiredAt == nil || *first.AcquiredAt != "2026-07-24T01:32:23Z" {
		t.Fatalf("acquired %#v", first.AcquiredAt)
	}
	if resp.Results[1].AcquiredAt != nil {
		t.Fatal("second result should omit empty fields")
	}
}

func TestSearchSendsFiltersAndNoModeWhenUnset(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	capLen := 200
	_, err := c.Search(context.Background(), "wafer scale engine", &keenable.SearchOptions{
		Site:             "cerebras.ai",
		PublishedAfter:   "2026-01-01",
		SnippetMaxLength: &capLen,
	})
	if err != nil {
		t.Fatal(err)
	}
	payload := payloadOf(t, one(t, seen))
	if payload["query"] != "wafer scale engine" {
		t.Fatalf("payload %#v", payload)
	}
	if _, sent := payload["mode"]; sent {
		t.Fatalf("an unset mode was sent: %#v", payload)
	}
	if payload["site"] != "cerebras.ai" || payload["published_after"] != "2026-01-01" {
		t.Fatalf("payload %#v", payload)
	}
	if payload["snippet_max_length"] != float64(200) {
		t.Fatalf("snippet cap %#v", payload["snippet_max_length"])
	}
	for _, absent := range []string{"published_before", "acquired_after", "acquired_before"} {
		if _, ok := payload[absent]; ok {
			t.Fatalf("sent unset filter %s", absent)
		}
	}
}

func TestSearchSendsEveryFilter(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	zero := 0
	_, err := c.Search(context.Background(), "q", &keenable.SearchOptions{
		Site:             "arxiv.org",
		PublishedAfter:   "2026-01-01",
		PublishedBefore:  "2026-02-01",
		AcquiredAfter:    "2026-03-01",
		AcquiredBefore:   "2026-04-01",
		SnippetMaxLength: &zero,
		MaxResults:       25,
		QueryTime:        "2026-05-01",
	})
	if err != nil {
		t.Fatal(err)
	}
	payload := payloadOf(t, one(t, seen))
	if payload["max_results"] != float64(25) || payload["query_time"] != "2026-05-01" {
		t.Fatalf("max_results/query_time not sent: %#v", payload)
	}
	for _, key := range []string{"site", "published_after", "published_before", "acquired_after", "acquired_before", "snippet_max_length", "max_results", "query_time"} {
		if _, ok := payload[key]; !ok {
			t.Fatalf("missing %s in %#v", key, payload)
		}
	}
	if payload["snippet_max_length"] != float64(0) {
		t.Fatalf("zero cap not sent: %#v", payload["snippet_max_length"])
	}
}

func TestSearchSendsObjectiveOnlyWhenSet(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	if _, err := c.Search(context.Background(), "q", &keenable.SearchOptions{Objective: "Find the 2024 CBP count for NAICS 812112."}); err != nil {
		t.Fatal(err)
	}
	if _, err := c.Search(context.Background(), "q", &keenable.SearchOptions{}); err != nil {
		t.Fatal(err)
	}
	requests := *seen
	if len(requests) != 2 {
		t.Fatalf("got %d requests", len(requests))
	}
	if got := payloadOf(t, requests[0])["objective"]; got != "Find the 2024 CBP count for NAICS 812112." {
		t.Fatalf("objective not sent: %#v", got)
	}
	if _, ok := payloadOf(t, requests[1])["objective"]; ok {
		t.Fatal("sent an unset objective")
	}
}

func TestSearchSendsModerationOnlyWhenSet(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	ctx := context.Background()
	for _, opts := range []*keenable.SearchOptions{
		{Moderation: "strict"},
		{Mode: "realtime", Moderation: "moderate"},
		{},
	} {
		if _, err := c.Search(ctx, "q", opts); err != nil {
			t.Fatal(err)
		}
	}
	requests := *seen
	if got := payloadOf(t, requests[0])["moderation"]; got != "strict" {
		t.Fatalf("moderation not sent: %#v", got)
	}
	second := payloadOf(t, requests[1])
	if second["moderation"] != "moderate" || second["mode"] != "realtime" {
		t.Fatalf("realtime moderation: %#v", second)
	}
	if _, ok := payloadOf(t, requests[2])["moderation"]; ok {
		t.Fatal("sent an unset moderation")
	}
}

func TestToolSchemaOffersModerationAsAnEnum(t *testing.T) {
	prop, _ := searchToolProperties(t)["moderation"].(map[string]any)
	if prop["type"] != "string" {
		t.Fatalf("moderation should be a string: %#v", prop)
	}
	enum, _ := prop["enum"].([]any)
	if len(enum) != 2 || enum[0] != "moderate" || enum[1] != "strict" {
		t.Fatalf("moderation enum: %#v", prop)
	}
	if desc, _ := prop["description"].(string); !strings.Contains(desc, "no moderation") {
		t.Fatalf("moderation description: %#v", prop)
	}
}

func TestSearchParsesWarnings(t *testing.T) {
	body := map[string]any{
		"query":   "q",
		"results": []any{},
		"warnings": []any{map[string]any{
			"code":    "deprecated_parameter",
			"path":    "/safety_mode",
			"message": "safety_mode is deprecated. Use moderation.",
		}},
	}
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, body), nil)
	resp, err := c.Search(context.Background(), "q", nil)
	if err != nil {
		t.Fatal(err)
	}
	want := []keenable.SearchWarning{{Code: "deprecated_parameter", Path: "/safety_mode", Message: "safety_mode is deprecated. Use moderation."}}
	if !reflect.DeepEqual(resp.Warnings, want) {
		t.Fatalf("warnings: %#v", resp.Warnings)
	}
}

func TestSearchWarningsEmptyWhenNoneSent(t *testing.T) {
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	resp, err := c.Search(context.Background(), "q", nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(resp.Warnings) != 0 {
		t.Fatalf("warnings: %#v", resp.Warnings)
	}
}

func TestSearchRawKeepsWarning(t *testing.T) {
	body := map[string]any{
		"query":   "q",
		"results": []any{},
		"warning": "3 results were removed by your domain filter",
	}
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, body), nil)
	resp, err := c.Search(context.Background(), "q", nil)
	if err != nil {
		t.Fatal(err)
	}
	if resp.Raw["warning"] != "3 results were removed by your domain filter" {
		t.Fatalf("Raw: %#v", resp.Raw)
	}
}

func TestToolSchemaOffersSiteAndExcludeDomains(t *testing.T) {
	props := searchToolProperties(t)
	prop, _ := props["exclude_domains"].(map[string]any)
	if prop["type"] != "array" {
		t.Fatalf("exclude_domains should be an array: %#v", prop)
	}
	items, _ := prop["items"].(map[string]any)
	if items["type"] != "string" {
		t.Fatalf("exclude_domains items should be strings: %#v", prop)
	}
	site, _ := props["site"].(map[string]any)
	if site["type"] != "string" {
		t.Fatalf("site: %#v", site)
	}
}

func TestToolSchemaOffersObjectiveAsAString(t *testing.T) {
	prop, _ := searchToolProperties(t)["objective"].(map[string]any)
	if prop["type"] != "string" {
		t.Fatalf("objective should be a string: %#v", prop)
	}
	if desc, _ := prop["description"].(string); desc != canonicalObjectiveDescription {
		t.Fatalf("objective description: %#v", prop)
	}
}

func TestToolSchemaOffersDisableCardsAsABoolean(t *testing.T) {
	prop, _ := searchToolProperties(t)["disable_cards"].(map[string]any)
	if prop["type"] != "boolean" {
		t.Fatalf("disable_cards should be a boolean: %#v", prop)
	}
	if desc, _ := prop["description"].(string); !strings.Contains(desc, "cards") {
		t.Fatalf("disable_cards description: %#v", prop)
	}
}

func TestSearchSendsDisableCardsOnlyWhenTrue(t *testing.T) {
	c, seen := startKeyless(t, routed(), nil)
	ctx := context.Background()
	for _, opts := range []*keenable.SearchOptions{
		{DisableCards: true},
		{DisableCards: false},
		{Mode: "realtime", DisableCards: true},
	} {
		if _, err := c.Search(ctx, "q", opts); err != nil {
			t.Fatal(err)
		}
	}
	reqs := *seen
	if len(reqs) != 3 {
		t.Fatalf("requests: %d", len(reqs))
	}
	want := []map[string]any{
		{"query": "q", "disable_cards": true},
		{"query": "q"},
		{"query": "q", "mode": "realtime", "disable_cards": true},
	}
	for i, r := range reqs {
		if got := payloadOf(t, r); !reflect.DeepEqual(got, want[i]) {
			t.Fatalf("request %d sent %#v, want %#v", i, got, want[i])
		}
	}
}

// The JSON forms are shared conformance cases (tool_call); these are the
// Go values a caller can put in an arguments map.
func TestToolCallGoDomainLists(t *testing.T) {
	cases := []struct {
		name string
		list any
		sent bool
		want any
	}{
		{"slice", []string{"a.com"}, true, []any{"a.com"}},
		{"empty slice", []string{}, true, []any{}},
		{"nil slice", []string(nil), false, nil},
		{"nil any slice", []any(nil), false, nil},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			c, seen := startKeyless(t, routed(), nil)
			args := map[string]any{"query": "q", "exclude_domains": tc.list}
			if _, err := keenable.RunToolCall(context.Background(), c, "keenable_search", args); err != nil {
				t.Fatal(err)
			}
			got, ok := payloadOf(t, one(t, seen))["exclude_domains"]
			if ok != tc.sent || (tc.sent && !jsonEqual(got, tc.want)) {
				t.Fatalf("exclude_domains sent=%v %#v, want %v %#v", ok, got, tc.sent, tc.want)
			}
		})
	}
}

func TestToolCallUnencodableDomainListIsInvalidRequest(t *testing.T) {
	c, seen := startKeyless(t, routed(), nil)
	_, err := keenable.RunToolCall(context.Background(), c, "keenable_search", map[string]any{"query": "q", "exclude_domains": make(chan int)})
	if !errors.As(err, new(*keenable.InvalidRequestError)) {
		t.Fatalf("want an InvalidRequestError, got %v", err)
	}
	if len(*seen) != 0 {
		t.Fatal("an unencodable argument sent a request")
	}
}

func TestToolCallNonStringModerationIsInvalidRequest(t *testing.T) {
	c, seen := startKeyless(t, routed(), nil)
	for _, v := range []any{true, false, 1, []string{"strict"}, map[string]any{"level": "strict"}} {
		_, err := keenable.RunToolCall(context.Background(), c, "keenable_search", map[string]any{"query": "q", "moderation": v})
		var invalid *keenable.InvalidRequestError
		if !errors.As(err, &invalid) || !strings.Contains(err.Error(), `moderation must be "moderate" or "strict"`) {
			t.Fatalf("moderation %#v: want an InvalidRequestError naming the values, got %v", v, err)
		}
	}
	if len(*seen) != 0 {
		t.Fatal("a malformed moderation sent a request")
	}
}

func jsonEqual(a, b any) bool {
	ja, errA := json.Marshal(a)
	jb, errB := json.Marshal(b)
	return errA == nil && errB == nil && string(ja) == string(jb)
}

func TestKeylessUsesPublicEndpoint(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	if _, err := c.Search(context.Background(), "hello", nil); err != nil {
		t.Fatal(err)
	}
	if !c.Keyless() {
		t.Fatal("expected keyless")
	}
	req := one(t, seen)
	if req.Path != "/v1/search/public" {
		t.Fatal(req.Path)
	}
	if req.Header.Get("X-API-Key") != "" {
		t.Fatal(req.Header.Get("X-API-Key"))
	}
	if req.Header.Get("X-Keenable-Title") != "Keenable SDK" {
		t.Fatal(req.Header.Get("X-Keenable-Title"))
	}
	if req.Header.Get("Accept") != "application/json" {
		t.Fatal(req.Header.Get("Accept"))
	}
	if req.Header.Get("Content-Type") != "application/json" {
		t.Fatal(req.Header.Get("Content-Type"))
	}
	if got := req.Header.Get("User-Agent"); got != "keenable-go/"+keenable.Version {
		t.Fatal(got)
	}
}

func TestClientSourceOverride(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, searchBody), &keenable.Options{
		ClientSource: "Acme Agent",
	})
	if _, err := c.Search(context.Background(), "hello", nil); err != nil {
		t.Fatal(err)
	}
	if got := one(t, seen).Header.Get("X-Keenable-Title"); got != "Acme Agent" {
		t.Fatal(got)
	}
}

func TestAPIKeySelectsKeyedEndpoint(t *testing.T) {
	t.Setenv("KEENABLE_API_KEY", "ignored")
	key := "keen_test"
	c, seen := start(t, jsonHandler(http.StatusOK, searchBody), &keenable.Options{APIKey: &key})
	if _, err := c.Search(context.Background(), "hello", nil); err != nil {
		t.Fatal(err)
	}
	if c.Keyless() {
		t.Fatal("expected a key")
	}
	req := one(t, seen)
	if req.Path != "/v1/search" {
		t.Fatal(req.Path)
	}
	if req.Header.Get("X-API-Key") != "keen_test" {
		t.Fatal(req.Header.Get("X-API-Key"))
	}
}

func TestEmptyAPIKeyStaysKeylessWhenEnvIsSet(t *testing.T) {
	t.Setenv("KEENABLE_API_KEY", "keen_env")
	empty := ""
	c, seen := start(t, jsonHandler(http.StatusOK, searchBody), &keenable.Options{APIKey: &empty})
	if _, err := c.Search(context.Background(), "hello", nil); err != nil {
		t.Fatal(err)
	}
	if !c.Keyless() {
		t.Fatal("explicit empty key should force keyless")
	}
	req := one(t, seen)
	if req.Path != "/v1/search/public" || req.Header.Get("X-API-Key") != "" {
		t.Fatalf("path %s key %q", req.Path, req.Header.Get("X-API-Key"))
	}
}

func TestBlankAPIKeyIsKeyless(t *testing.T) {
	for _, blank := range []string{" ", "\t\n", "   \r\n "} {
		// Explicit: keyless, and the env key is not used instead.
		t.Setenv("KEENABLE_API_KEY", "keen_env")
		key := blank
		c, seen := start(t, jsonHandler(http.StatusOK, searchBody), &keenable.Options{APIKey: &key})
		if _, err := c.Search(context.Background(), "hello", nil); err != nil {
			t.Fatal(err)
		}
		req := one(t, seen)
		if !c.Keyless() || req.Path != "/v1/search/public" || len(req.Header.Values("X-API-Key")) != 0 {
			t.Fatalf("explicit %q: keyless %v path %s key %q", blank, c.Keyless(), req.Path, req.Header.Values("X-API-Key"))
		}

		// From the environment: the same.
		t.Setenv("KEENABLE_API_KEY", blank)
		c, seen = start(t, jsonHandler(http.StatusOK, searchBody), nil)
		if _, err := c.Search(context.Background(), "hello", nil); err != nil {
			t.Fatal(err)
		}
		req = one(t, seen)
		if !c.Keyless() || req.Path != "/v1/search/public" || len(req.Header.Values("X-API-Key")) != 0 {
			t.Fatalf("env %q: keyless %v path %s key %q", blank, c.Keyless(), req.Path, req.Header.Values("X-API-Key"))
		}
	}
}

func TestEnvAPIKey(t *testing.T) {
	t.Setenv("KEENABLE_API_KEY", "keen_env")
	c, seen := start(t, jsonHandler(http.StatusOK, searchBody), nil)
	if _, err := c.Search(context.Background(), "hello", nil); err != nil {
		t.Fatal(err)
	}
	if c.Keyless() {
		t.Fatal("env key ignored")
	}
	req := one(t, seen)
	if req.Path != "/v1/search" || req.Header.Get("X-API-Key") != "keen_env" {
		t.Fatalf("path %s key %q", req.Path, req.Header.Get("X-API-Key"))
	}
}

func TestToContextBudget(t *testing.T) {
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	resp, err := c.Search(context.Background(), "wafer scale engine", nil)
	if err != nil {
		t.Fatal(err)
	}
	context := resp.ToContext(nil)
	if !strings.HasPrefix(context, "[1] How Cerebras works (https://cerebras.ai/chip)") {
		t.Fatal(context)
	}
	if !strings.Contains(context, "[2] MoE guide") {
		t.Fatal(context)
	}
	if !strings.Contains(context, "The WSE keeps the whole model in on-chip memory.") {
		t.Fatal(context)
	}
	if !strings.Contains(context, "published 2026-05-31T23:57:19Z") {
		t.Fatal(context)
	}

	trimmed := resp.ToContext(&keenable.ContextOptions{MaxChars: 120})
	if !strings.Contains(trimmed, "[1]") || strings.Contains(trimmed, "[2]") {
		t.Fatal(trimmed)
	}
	if !strings.HasSuffix(trimmed, "memory.") {
		t.Fatal(trimmed)
	}
	if resp.ToContext(&keenable.ContextOptions{MaxResults: intPtr(1)}) != trimmed {
		t.Fatal("max results 1 should match the budget trim")
	}

	off := false
	if strings.Contains(resp.ToContext(&keenable.ContextOptions{IncludeDates: &off}), "published") {
		t.Fatal("dates should be omitted")
	}
	if resp.ToContext(&keenable.ContextOptions{MaxResults: intPtr(0)}) != "" {
		t.Fatal("zero max results should render nothing")
	}
}

func TestToContextStopsAtOversizedMiddle(t *testing.T) {
	body := map[string]any{
		"query": "q",
		"results": []any{
			map[string]any{"title": "First", "url": "https://example.com/1", "snippet": "short"},
			map[string]any{"title": "Second", "url": "https://example.com/2", "snippet": strings.Repeat("x", 500)},
			map[string]any{"title": "Third", "url": "https://example.com/3", "snippet": "also short"},
		},
	}
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, body), nil)
	resp, err := c.Search(context.Background(), "q", nil)
	if err != nil {
		t.Fatal(err)
	}
	context := resp.ToContext(&keenable.ContextOptions{MaxChars: 120})
	if !strings.Contains(context, "[1] First") || strings.Contains(context, "[2]") || strings.Contains(context, "Third") {
		t.Fatal(context)
	}
}

func TestCitedMatchesRendered(t *testing.T) {
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	resp, err := c.Search(context.Background(), "wafer scale engine", nil)
	if err != nil {
		t.Fatal(err)
	}
	if titles(resp.Cited(nil)) != "How Cerebras works|MoE guide" {
		t.Fatal(titles(resp.Cited(nil)))
	}
	if titles(resp.Cited(&keenable.ContextOptions{MaxChars: 120})) != "How Cerebras works" {
		t.Fatal(titles(resp.Cited(&keenable.ContextOptions{MaxChars: 120})))
	}
}

func TestFetchPostsTheURLsAndOnlyTheOptionsSet(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, fetchBody), nil)
	live, links, images := 0.0, 5, 2
	opts := &keenable.FetchOptions{MaxChars: 500, Prompt: "List the prices", Schema: map[string]any{"type": "object"}, Links: &links, Images: &images, MaxAgeHours: &live}
	if _, err := c.FetchWithOptions(context.Background(), []string{"https://example.com"}, opts); err != nil {
		t.Fatal(err)
	}
	req := one(t, seen)
	if req.Path != "/v1/fetch/public" {
		t.Fatal(req.Path)
	}
	want := `{"content":{"images":2,"links":5,"max_chars":500,"prompt":"List the prices","schema":{"type":"object"}},"retrieval":{"max_age_hours":0},"urls":["https://example.com"]}`
	if string(req.Body) != want {
		t.Fatalf("sent %s, want %s", req.Body, want)
	}
}

func TestFetchParsesAPageAndAFailedURL(t *testing.T) {
	failed := map[string]any{
		"url":   "https://e.com/x",
		"error": map[string]any{"status": 404, "error": "Not found", "code": "page_not_found"},
	}
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, map[string]any{"results": []any{pageBody, failed}}), nil)
	resp, err := c.Fetch(context.Background(), []string{"https://example.com", "https://e.com/x"})
	if err != nil || len(resp.Results) != 2 {
		t.Fatalf("resp=%+v err=%v", resp, err)
	}
	page, missing := resp.Results[0], resp.Results[1]
	if page.Title != "Example Domain" || !strings.HasPrefix(page.Content, "# Example Domain") || page.Error != nil {
		t.Fatalf("%#v", page)
	}
	if missing.URL != "https://e.com/x" || missing.Error == nil || missing.Error.Status != 404 || missing.Error.Code != "page_not_found" {
		t.Fatalf("%#v", missing)
	}
}

func TestFetchParsesTheCostAndBalanceInUsage(t *testing.T) {
	billed := map[string]any{
		"url": "https://example.com", "title": "Example Domain", "content": "# Example Domain",
		"usage": map[string]any{
			"sku": "fetch", "amount": 1, "credits": 1, "paid": true, "credits_remaining": 11998,
			"cost":    map[string]any{"amount": 0.004, "amount_decimal": "0.004", "currency": "usd"},
			"balance": map[string]any{"amount": 47.992, "amount_decimal": "47.992", "currency": "usd"},
		},
	}
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, map[string]any{"results": []any{billed, pageBody}}), nil)
	resp, err := c.Fetch(context.Background(), []string{"https://example.com", "https://example.org"})
	if err != nil || len(resp.Results) != 2 {
		t.Fatalf("resp=%+v err=%v", resp, err)
	}
	usage := resp.Results[0].Usage
	if usage == nil || usage.Cost == nil || usage.Balance == nil {
		t.Fatalf("usage=%#v", usage)
	}
	want := [2]keenable.Money{
		{Amount: 0.004, AmountDecimal: "0.004", Currency: "usd"},
		{Amount: 47.992, AmountDecimal: "47.992", Currency: "usd"},
	}
	if *usage.Cost != want[0] || *usage.Balance != want[1] {
		t.Fatalf("cost=%#v balance=%#v", usage.Cost, usage.Balance)
	}
	if resp.Results[1].Usage != nil {
		t.Fatalf("a page without usage got %#v", resp.Results[1].Usage)
	}
}

func TestFetchAllowsPublicAddress(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, fetchBody), nil)
	if _, err := c.Fetch(context.Background(), []string{"https://8.8.8.8/path"}); err != nil {
		t.Fatal(err)
	}
	if len(*seen) != 1 {
		t.Fatalf("public IP was refused, requests=%d", len(*seen))
	}
}

func TestPageToContextCuts(t *testing.T) {
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, fetchBody), nil)
	resp, err := c.Fetch(context.Background(), []string{"https://example.com"})
	if err != nil {
		t.Fatal(err)
	}
	page := resp.Results[0]
	context := page.ToContext(nil)
	if !strings.HasPrefix(context, "[1] Example Domain (https://example.com/)") {
		t.Fatal(context)
	}
	if !strings.Contains(context, "This domain is for use in examples.") {
		t.Fatal(context)
	}
	if !strings.HasPrefix(page.ToContext(&keenable.ContextOptions{MaxChars: 60}), "[1] Example Domain") {
		t.Fatal(page.ToContext(&keenable.ContextOptions{MaxChars: 60}))
	}
}

func TestFetchRefusesInternalTargets(t *testing.T) {
	urls := []string{
		"http://localhost:8080/admin",
		"http://127.0.0.1/",
		"https://169.254.169.254/latest/meta-data/",
		"https://10.0.0.5/",
		"https://192.168.1.1/",
		"file:///etc/passwd",
		"https://metadata.google.internal/",
		"https://localhost./",
		"https://metadata.google.internal./",
		"https://[::ffff:169.254.169.254]/latest/meta-data/",
		"https://[::ffff:127.0.0.1]/",
		"https://[::ffff:10.0.0.1]/",
		"https://[::ffff:7f00:1]/",
		"https://[0:0:0:0:0:ffff:169.254.169.254]/",
	}
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, fetchBody), nil)
	for _, raw := range urls {
		before := len(*seen)
		_, err := c.Fetch(context.Background(), []string{raw})
		var inv *keenable.InvalidRequestError
		if !errors.As(err, &inv) {
			t.Fatalf("%s: %v", raw, err)
		}
		if len(*seen) != before {
			t.Fatalf("%s sent a request", raw)
		}
	}
}

func TestEmptyQuerySendsNothing(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	_, err := c.Search(context.Background(), "   ", nil)
	var inv *keenable.InvalidRequestError
	if !errors.As(err, &inv) {
		t.Fatal(err)
	}
	var sdk keenable.Error
	if !errors.As(err, &sdk) {
		t.Fatal("InvalidRequestError should implement Error")
	}
	if len(*seen) != 0 {
		t.Fatal("empty query sent a request")
	}
}

func TestNilContext(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	var bad *keenable.InvalidRequestError
	if _, err := c.Search(nil, "q", nil); !errors.As(err, &bad) || bad.Param != "ctx" {
		t.Fatal(err)
	}
	if _, err := c.Fetch(nil, []string{"https://example.com"}); !errors.As(err, &bad) || bad.Param != "ctx" {
		t.Fatal(err)
	}
	if len(*seen) != 0 {
		t.Fatal("nil context sent a request")
	}
}

func TestStatusErrors(t *testing.T) {
	t.Run("429", func(t *testing.T) {
		c, _ := startKeyless(t, jsonHandler(http.StatusTooManyRequests, map[string]any{"message": "hourly cap reached"}), nil)
		_, err := c.Search(context.Background(), "q", nil)
		var rate *keenable.RateLimitError
		if !errors.As(err, &rate) {
			t.Fatal(err)
		}
		if rate.StatusCode != 429 || !strings.Contains(err.Error(), "hourly cap reached") {
			t.Fatal(err)
		}
		var api *keenable.APIError
		if !errors.As(err, &api) {
			t.Fatal("rate limit should unwrap to APIError")
		}
	})
	t.Run("401", func(t *testing.T) {
		c, _ := startKeyless(t, jsonHandler(http.StatusUnauthorized, map[string]any{"error": "bad key"}), nil)
		_, err := c.Search(context.Background(), "q", nil)
		var auth *keenable.AuthError
		if !errors.As(err, &auth) || auth.StatusCode != 401 || !strings.Contains(err.Error(), "bad key") {
			t.Fatal(err)
		}
	})
	t.Run("403", func(t *testing.T) {
		c, _ := startKeyless(t, jsonHandler(http.StatusForbidden, map[string]any{"error": "forbidden"}), nil)
		_, err := c.Search(context.Background(), "q", nil)
		if !errors.As(err, new(*keenable.AuthError)) {
			t.Fatal(err)
		}
	})
	t.Run("402", func(t *testing.T) {
		c, _ := startKeyless(t, jsonHandler(http.StatusPaymentRequired, map[string]any{"detail": "no credits"}), nil)
		_, err := c.Search(context.Background(), "q", nil)
		var api *keenable.APIError
		if !errors.As(err, &api) || api.StatusCode != 402 {
			t.Fatal(err)
		}
		if errors.As(err, new(*keenable.AuthError)) || errors.As(err, new(*keenable.RateLimitError)) {
			t.Fatal("402 should stay a plain APIError")
		}
		// The SDK's own sentence; the API's text stays in Body.
		if !strings.Contains(err.Error(), "insufficient credits (402)") || api.Body != "no credits" {
			t.Fatal(err)
		}
	})
	t.Run("500", func(t *testing.T) {
		c, _ := startKeyless(t, jsonHandler(http.StatusInternalServerError, map[string]any{"error": "boom"}), nil)
		_, err := c.Search(context.Background(), "q", nil)
		var api *keenable.APIError
		if !errors.As(err, &api) || !strings.Contains(err.Error(), "Keenable API error (500)") || !strings.Contains(err.Error(), "boom") {
			t.Fatal(err)
		}
	})
}

func TestNonJSONAndNonObjectBodies(t *testing.T) {
	c, _ := startKeyless(t, textHandler(http.StatusOK, "nope"), nil)
	_, err := c.Search(context.Background(), "q", nil)
	var api *keenable.APIError
	if !errors.As(err, &api) || !strings.Contains(err.Error(), "non-JSON") {
		t.Fatal(err)
	}

	c, _ = startKeyless(t, textHandler(http.StatusOK, "[1,2]"), nil)
	_, err = c.Search(context.Background(), "q", nil)
	if !errors.As(err, &api) || !strings.Contains(err.Error(), "Unexpected response") {
		t.Fatal(err)
	}
}

func TestBaseURLValidation(t *testing.T) {
	t.Setenv("KEENABLE_API_KEY", "")
	t.Setenv("KEENABLE_API_URL", "")
	for _, raw := range []string{"ftp://api.keenable.ai", "http://api.keenable.ai", "", "https://api.keenable.ai?tenant=x", "https://api.keenable.ai#section"} {
		_, err := keenable.New(&keenable.Options{BaseURL: &raw})
		if !errors.As(err, new(*keenable.InvalidRequestError)) {
			t.Fatalf("%q: %v", raw, err)
		}
	}
	for _, raw := range []string{"http://127.0.0.1:9", "http://localhost:8000", "http://[::1]:8000", "https://api.keenable.ai"} {
		c, err := keenable.New(&keenable.Options{BaseURL: &raw})
		if err != nil {
			t.Fatalf("%q: %v", raw, err)
		}
		c.Close()
	}
}

func TestRunToolCall(t *testing.T) {
	c, seen := startKeyless(t, routed(), nil)
	searched, err := keenable.RunToolCall(context.Background(), c, "keenable_search", `{"query":"wafer scale","site":"cerebras.ai"}`)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasPrefix(searched, "[1] How Cerebras works") {
		t.Fatal(searched)
	}
	if payloadOf(t, (*seen)[0])["site"] != "cerebras.ai" {
		t.Fatal(payloadOf(t, (*seen)[0]))
	}

	fetched, err := keenable.RunToolCall(context.Background(), c, "keenable_fetch", map[string]any{"urls": []string{"https://example.com"}})
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasPrefix(fetched, "[1] Example Domain (https://example.com/)") {
		t.Fatal(fetched)
	}

	if _, err := keenable.RunToolCall(context.Background(), c, "keenable_search", "not json"); !errors.As(err, new(*keenable.InvalidRequestError)) {
		t.Fatal(err)
	}
	if _, err := keenable.RunToolCall(context.Background(), c, "nope", "{}"); !errors.As(err, new(*keenable.InvalidRequestError)) {
		t.Fatal(err)
	}
	_, err = keenable.RunToolCall(context.Background(), c, "keenable_fetch", map[string]any{"url": "https://example.com"})
	if !errors.As(err, new(*keenable.InvalidRequestError)) || !strings.Contains(err.Error(), "'urls'") {
		t.Fatal(err)
	}
	var syntax *json.SyntaxError
	if _, err := keenable.RunToolCall(context.Background(), c, "keenable_search", "not json"); errors.As(err, &syntax) {
		t.Fatal("leaked json.SyntaxError")
	}
	var bad *keenable.InvalidRequestError
	_, err = keenable.RunToolCall(context.Background(), c, "keenable_fetch", map[string]any{"urls": []any{"ftp://example.com"}})
	if !errors.As(err, &bad) || bad.Param != "urls" {
		t.Fatalf("refused target: %v", err)
	}
	_, err = keenable.RunToolCall(context.Background(), c, "keenable_search", map[string]any{"query": "q", "exclude_domains": []any{math.NaN()}})
	if !errors.As(err, &bad) || bad.Param != "exclude_domains" {
		t.Fatalf("unencodable filter: %v", err)
	}
}

func TestFetchToolReadsSeveralURLs(t *testing.T) {
	failed := map[string]any{"url": "https://e.com/x", "error": map[string]any{"status": 404, "error": "Not found"}}
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, map[string]any{"results": []any{pageBody, failed}}), nil)
	out, err := keenable.RunToolCall(context.Background(), c, "keenable_fetch",
		`{"urls":["https://example.com","https://e.com/x"],"max_chars":500,"prompt":"Who runs it?","max_age_hours":0}`)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]any{
		"urls":      []any{"https://example.com", "https://e.com/x"},
		"content":   map[string]any{"max_chars": float64(500), "prompt": "Who runs it?"},
		"retrieval": map[string]any{"max_age_hours": float64(0)},
	}
	if got := payloadOf(t, (*seen)[0]); !reflect.DeepEqual(got, want) {
		t.Fatal(got)
	}
	if !strings.HasPrefix(out, "[1] Example Domain (https://example.com/)") || !strings.HasSuffix(out, "\n\n[2] https://e.com/x - failed: Not found (status: 404)") {
		t.Fatal(out)
	}
}

func TestToolErrorResultTimeout(t *testing.T) {
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		select {
		case <-r.Context().Done():
		case <-time.After(2 * time.Second):
		}
	})
	c, _ := startKeyless(t, h, &keenable.Options{Timeout: 50 * time.Millisecond})
	_, err := keenable.RunToolCall(context.Background(), c, "keenable_search", `{"query":"q"}`)
	got := keenable.ToolErrorResult(err)
	if !strings.HasPrefix(got, `{"error":"timeout","message":"`) || !strings.HasSuffix(got, `","retryable":true}`) || strings.Contains(got, "(connection)") {
		t.Fatal(got)
	}
}

func TestToolErrorResultWrappedRateLimit(t *testing.T) {
	body := `{"error":"Rate limit exceeded","code":"rate_limit_per_second","message":"Too many <requests>.","retryable":true,"retry_after_seconds":1.5,"request_id":"req_1"}`
	c, _ := startKeyless(t, raw(429, body), nil)
	_, err := keenable.RunToolCall(context.Background(), c, "keenable_search", `{"query":"q"}`)
	if !errors.As(err, new(*keenable.RateLimitError)) {
		t.Fatal(err)
	}
	got := keenable.ToolErrorResult(fmt.Errorf("agent step 3: %w", err))
	want := `{"error":"rate_limit_per_second","message":"Too many <requests>.","status":429,"retryable":true,"retry_after_seconds":1.5,"request_id":"req_1"}`
	if got != want {
		t.Fatalf("got  %s\nwant %s", got, want)
	}
}

func TestToolErrorResultOtherErrors(t *testing.T) {
	for err, want := range map[error]string{
		errors.New("disk full"): `{"error":"tool_error","message":"disk full"}`,
		context.Canceled:        `{"error":"tool_error","message":"context canceled"}`,
	} {
		if got := keenable.ToolErrorResult(err); got != want {
			t.Errorf("got %s, want %s", got, want)
		}
	}
}

func TestFetchErrorSpendLimitSurvivesJSON(t *testing.T) {
	for _, tc := range []struct{ in, want string }{
		{
			`{"status":402,"error":"e","spend_limit":{"amount_usd":50,"period":"month","resets_at":"2027-01-01T00:00:00.000Z"}}`,
			`{"status":402,"error":"e","spend_limit":{"amount_usd":50,"period":"month","resets_at":"2027-01-01T00:00:00.000Z"}}`,
		},
		{
			`{"status":402,"error":"e","spend_limit":{"amount_usd":"50","period":"month"}}`,
			`{"status":402,"error":"e","spend_limit":{"period":"month"}}`,
		},
		{`{"status":404,"error":"e","spend_limit":{"amount_usd":50}}`, `{"status":404,"error":"e"}`},
		{`{"status":402,"error":"e","spend_limit":"50"}`, `{"status":402,"error":"e"}`},
		{`{"status":404,"error":"e","spend_limit":{"amount_usd":1e400}}`, `{"status":404,"error":"e"}`},
		{
			`{"status":402,"error":"e","spend_limit":{"amount_usd":1e400,"period":"month"}}`,
			`{"status":402,"error":"e","spend_limit":{"period":"month"}}`,
		},
	} {
		var e keenable.FetchError
		if err := json.Unmarshal([]byte(tc.in), &e); err != nil {
			t.Fatal(err)
		}
		out, err := json.Marshal(e)
		if err != nil {
			t.Fatal(err)
		}
		var got, want map[string]any
		if err := errors.Join(json.Unmarshal(out, &got), json.Unmarshal([]byte(tc.want), &want)); err != nil {
			t.Fatal(err)
		}
		if !reflect.DeepEqual(got, want) {
			t.Errorf("%s became %s, want %s", tc.in, out, tc.want)
		}
	}
}

func TestToolErrorResultChecksTheSpendLimitOfABuiltError(t *testing.T) {
	for _, tc := range []struct {
		amount float64
		want   string
	}{
		{math.NaN(), `"spend_limit":{"period":"month"},"fix":"wait"`},
		{math.Inf(1), `"spend_limit":{"period":"month"},"fix":"wait"`},
		{-5, `"spend_limit":{"period":"month"},"fix":"wait"`},
		{50, `"spend_limit":{"amount_usd":50,"period":"month"},"fix":"wait"`},
	} {
		text := keenable.ToolErrorResult(&keenable.APIError{
			StatusCode: 402, APICode: "api_key_spend_limit_reached", Fix: "wait",
			SpendLimit: &keenable.SpendLimitInfo{AmountUSD: tc.amount, Period: "month"},
		})
		if !strings.Contains(text, tc.want) {
			t.Errorf("amount %v: %q does not contain %s", tc.amount, text, tc.want)
		}
	}
}

func TestToolErrorResultChecksRenewsAtOfABuiltError(t *testing.T) {
	const at = "2027-01-15T00:00:00Z"
	for _, tc := range []struct {
		status         int
		renewsAt, want string
	}{
		{402, at, at},
		{402, "https://pay.example.com", ""},
		{402, "2027-02-29T00:00:00Z", ""},
		{429, at, ""},
	} {
		var got struct {
			RenewsAt string `json:"renews_at"`
		}
		text := keenable.ToolErrorResult(&keenable.APIError{StatusCode: tc.status, RenewsAt: tc.renewsAt})
		if err := json.Unmarshal([]byte(text), &got); err != nil {
			t.Fatal(err)
		}
		if got.RenewsAt != tc.want || strings.Contains(text, "pay.example.com") {
			t.Errorf("%d %q: got %s", tc.status, tc.renewsAt, text)
		}
	}
}

func TestToolCallAllowURLRefusesOneOfTwo(t *testing.T) {
	c, seen := startKeyless(t, jsonHandler(http.StatusOK, map[string]any{"results": []any{pageBody}}), nil)
	var asked []string
	out, err := keenable.RunToolCallWith(context.Background(), c, "keenable_fetch",
		`{"urls":["http://169.254.169.254/latest/meta-data?secret=x","https://example.com/"]}`,
		keenable.ToolCallOptions{AllowURL: func(url string) bool {
			asked = append(asked, url)
			return strings.HasPrefix(url, "https://example.com/")
		}})
	if err != nil {
		t.Fatal(err)
	}
	if len(asked) != 2 {
		t.Fatal(asked)
	}
	if got := payloadOf(t, one(t, seen))["urls"]; !reflect.DeepEqual(got, []any{"https://example.com/"}) {
		t.Fatal(got)
	}
	want := "[1] http://169.254.169.254/latest/meta-data?secret=x - failed: the host's URL policy does not allow this URL (code: url_not_allowed, retryable: false)\n\n[2] Example Domain (https://example.com/)"
	if !strings.HasPrefix(out, want) {
		t.Fatal(out)
	}
}

func TestAnthropicAndGeminiToolsAreToolsReshaped(t *testing.T) {
	if len(keenable.AnthropicTools) != 2 || len(keenable.GeminiTools) != 2 {
		t.Fatal(len(keenable.AnthropicTools), len(keenable.GeminiTools))
	}
	for i, tool := range keenable.Tools {
		openai, err := json.Marshal(tool)
		if err != nil {
			t.Fatal(err)
		}
		var fn struct {
			Function map[string]any `json:"function"`
		}
		if err := json.Unmarshal(openai, &fn); err != nil {
			t.Fatal(err)
		}
		anthropic := map[string]any{"name": fn.Function["name"], "description": fn.Function["description"], "input_schema": fn.Function["parameters"]}
		gemini := map[string]any{"type": "function", "name": fn.Function["name"], "description": fn.Function["description"], "parameters": fn.Function["parameters"]}
		if got := roundTrip(t, keenable.AnthropicTools[i]); !reflect.DeepEqual(got, anthropic) {
			t.Fatalf("anthropic %d: %v", i, got)
		}
		if got := roundTrip(t, keenable.GeminiTools[i]); !reflect.DeepEqual(got, gemini) {
			t.Fatalf("gemini %d: %v", i, got)
		}
	}
	if keenable.AnthropicTools[0].Name != "keenable_search" || keenable.GeminiTools[1].Name != "keenable_fetch" {
		t.Fatal(keenable.AnthropicTools[0].Name, keenable.GeminiTools[1].Name)
	}
}

func TestEachToolFormatHasItsOwnSchemas(t *testing.T) {
	for i, tool := range keenable.Tools {
		search := tool.Function.Parameters
		anthropic := keenable.AnthropicTools[i].InputSchema
		gemini := keenable.GeminiTools[i].Parameters
		for _, key := range []string{"", "properties"} {
			at := func(m map[string]any) uintptr {
				if key == "" {
					return reflect.ValueOf(m).Pointer()
				}
				return reflect.ValueOf(m[key]).Pointer()
			}
			if at(search) == at(anthropic) || at(search) == at(gemini) || at(anthropic) == at(gemini) {
				t.Fatalf("tool %d shares %q", i, key)
			}
		}
		if &search["required"].([]string)[0] == &anthropic["required"].([]string)[0] || &search["required"].([]string)[0] == &gemini["required"].([]string)[0] {
			t.Fatalf("tool %d shares required", i)
		}
	}
}

func roundTrip(t *testing.T, v any) map[string]any {
	t.Helper()
	raw, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	var out map[string]any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
	return out
}

func TestRunToolCallTakesAnthropicAndGeminiCalls(t *testing.T) {
	c, seen := startKeyless(t, routed(), nil)
	// An Anthropic tool_use block's input is raw JSON; a Gemini function
	// call's args are a decoded map. Both pass as they come.
	input := json.RawMessage(`{"query":"wafer scale","site":"cerebras.ai"}`)
	out, err := keenable.RunToolCall(context.Background(), c, "keenable_search", input)
	if err != nil || !strings.HasPrefix(out, "[1] How Cerebras works") {
		t.Fatal(out, err)
	}
	if got := payloadOf(t, (*seen)[0])["site"]; got != "cerebras.ai" {
		t.Fatal(got)
	}
	args := map[string]any{"urls": []any{"https://example.com"}}
	out, err = keenable.RunToolCall(context.Background(), c, "keenable_fetch", args)
	if err != nil || !strings.HasPrefix(out, "[1] Example Domain (https://example.com/)") {
		t.Fatal(out, err)
	}
}

func TestFetchToolDefinitionAllowsMinusOneMaxAgeHours(t *testing.T) {
	props := keenable.FetchTool.Function.Parameters["properties"].(map[string]any)
	prop := props["max_age_hours"].(map[string]any)
	if prop["minimum"] != -1 {
		t.Fatal(prop)
	}
	if !strings.Contains(prop["description"].(string), "-1 reads only the stored copy") {
		t.Fatal(prop["description"])
	}
}

func TestToolArgumentTypes(t *testing.T) {
	c, _ := startKeyless(t, routed(), nil)
	for _, args := range []any{123, nil, []any{}, true} {
		_, err := keenable.RunToolCall(context.Background(), c, "keenable_search", args)
		if !errors.As(err, new(*keenable.InvalidRequestError)) {
			t.Fatalf("%#v: %v", args, err)
		}
		var syntax *json.SyntaxError
		if errors.As(err, &syntax) {
			t.Fatalf("%#v leaked json.SyntaxError", args)
		}
	}
}

func TestToolCallForwardsOnlySchemaFilters(t *testing.T) {
	c, seen := startKeyless(t, routed(), nil)
	props := searchToolProperties(t)
	args := map[string]any{"query": "q", "acquired_after": "2026-01-01"}
	for name, raw := range props {
		if name == "query" {
			continue
		}
		prop, _ := raw.(map[string]any)
		if prop["type"] == "integer" {
			args[name] = 10
		} else if prop["type"] == "boolean" {
			args[name] = true
		} else if prop["type"] == "array" {
			args[name] = []any{"value.example"}
		} else {
			args[name] = "value"
		}
	}
	if _, err := keenable.RunToolCall(context.Background(), c, "keenable_search", args); err != nil {
		t.Fatal(err)
	}
	payload := payloadOf(t, one(t, seen))
	if _, ok := payload["acquired_after"]; ok {
		t.Fatal("acquired_after is not in the tool schema")
	}
	for name := range props {
		if name == "query" {
			continue
		}
		if _, ok := payload[name]; !ok {
			t.Fatalf("schema filter %s was not forwarded: %#v", name, payload)
		}
	}
	if _, ok := props["site"]; !ok {
		t.Fatal("site should be tool-exposed")
	}
	if _, ok := props["published_after"]; !ok {
		t.Fatal("published_after should be tool-exposed")
	}
	if _, ok := props["acquired_after"]; ok {
		t.Fatal("acquired_after should not be in the schema")
	}
}

func TestTimeoutCoversSlowBody(t *testing.T) {
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
		if f, ok := w.(http.Flusher); ok {
			f.Flush()
		}
		time.Sleep(2 * time.Second)
		_, _ = w.Write([]byte(`{"query":"q","results":[]}`))
	})
	timeout := 40 * time.Millisecond
	c, _ := startKeyless(t, h, &keenable.Options{Timeout: timeout})
	_, err := c.Search(context.Background(), "q", nil)
	var conn *keenable.ConnectionError
	if !errors.As(err, &conn) {
		t.Fatal(err)
	}
	if errors.Is(err, context.DeadlineExceeded) {
		t.Fatal("client timeout should be a ConnectionError, not the caller context")
	}
	if !strings.Contains(err.Error(), timeout.String()) {
		t.Fatal(err)
	}
}

func TestCallerCancelIsNotConnectionError(t *testing.T) {
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		<-r.Context().Done()
	})
	c, _ := startKeyless(t, h, &keenable.Options{Timeout: 5 * time.Second})
	ctx, cancel := context.WithCancel(context.Background())
	go func() {
		time.Sleep(20 * time.Millisecond)
		cancel()
	}()
	_, err := c.Search(ctx, "q", nil)
	if !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	if errors.As(err, new(*keenable.ConnectionError)) {
		t.Fatal("canceled context became ConnectionError")
	}
}

func TestSlowBodyInsideDeadline(t *testing.T) {
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(30 * time.Millisecond)
		jsonHandler(http.StatusOK, searchBody).ServeHTTP(w, r)
	})
	c, _ := startKeyless(t, h, &keenable.Options{Timeout: 2 * time.Second})
	resp, err := c.Search(context.Background(), "q", nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(resp.Results) != 2 {
		t.Fatalf("len %d", len(resp.Results))
	}
}

func TestErrorCarriesCodeAndRequestID(t *testing.T) {
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Request-Id", "req_test")
		w.Header().Set("X-RateLimit-Limit", "1000")
		w.Header().Set("X-RateLimit-Remaining", "0")
		w.Header().Set("X-RateLimit-Reset", "2026-10-28T14:52:48.084Z")
		jsonHandler(http.StatusTooManyRequests, map[string]any{"message": "hourly cap reached"}).ServeHTTP(w, r)
	})
	c, _ := startKeyless(t, h, nil)
	_, err := c.Search(context.Background(), "q", nil)
	var rate *keenable.RateLimitError
	if !errors.As(err, &rate) {
		t.Fatal(err)
	}
	if rate.SDKCode() != keenable.CodeRateLimit || rate.RequestID != "req_test" || rate.Reset == "" || rate.Limit != 1000 {
		t.Fatalf("%s limit=%d reset=%q id=%q", err, rate.Limit, rate.Reset, rate.RequestID)
	}
	if !strings.Contains(err.Error(), "req_test") || !strings.Contains(err.Error(), "Retry after 2026-10-28T14:52:48.084Z") || !strings.Contains(err.Error(), "(rate_limit)") {
		t.Fatal(err)
	}
	var sdk keenable.Error
	if !errors.As(err, &sdk) || sdk.SDKCode() != keenable.CodeRateLimit {
		t.Fatal(err)
	}
}

func TestNilClientDoesNotPanic(t *testing.T) {
	var client *keenable.Client
	if client.Keyless() {
		t.Fatal("nil client is not keyless")
	}
	if _, err := client.Search(context.Background(), "q", nil); !errors.As(err, new(*keenable.InvalidRequestError)) {
		t.Fatal(err)
	}
	if _, err := client.Fetch(context.Background(), []string{"https://example.com"}); !errors.As(err, new(*keenable.InvalidRequestError)) {
		t.Fatal(err)
	}
	if (*keenable.SearchResponse)(nil).ToContext(nil) != "" {
		t.Fatal("nil response should render nothing")
	}
	if (*keenable.SearchResponse)(nil).Cited(nil) != nil {
		t.Fatal("nil response has no citations")
	}
	if (*keenable.Page)(nil).ToContext(nil) != "" {
		t.Fatal("nil page should render nothing")
	}
}

func TestCustomHTTPClientTimeoutIsTheDeadlineWeName(t *testing.T) {
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(2 * time.Second)
		jsonHandler(http.StatusOK, searchBody).ServeHTTP(w, r)
	})
	optsTimeout := 5 * time.Second
	httpTimeout := 40 * time.Millisecond
	c, _ := startKeyless(t, h, &keenable.Options{
		Timeout:    optsTimeout,
		HTTPClient: &http.Client{Timeout: httpTimeout},
	})
	_, err := c.Search(context.Background(), "q", nil)
	var conn *keenable.ConnectionError
	if !errors.As(err, &conn) {
		t.Fatal(err)
	}
	if !strings.Contains(err.Error(), httpTimeout.String()) || !strings.Contains(err.Error(), "http.Client") {
		t.Fatal(err)
	}
	if strings.Contains(err.Error(), optsTimeout.String()) || strings.Contains(err.Error(), "pass a context") {
		t.Fatal(err)
	}
}

func TestSuppliedClientStillHonorsOptionsTimeout(t *testing.T) {
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(2 * time.Second)
		jsonHandler(http.StatusOK, searchBody).ServeHTTP(w, r)
	})
	timeout := 40 * time.Millisecond
	hc := &http.Client{}
	c, _ := startKeyless(t, h, &keenable.Options{
		Timeout:    timeout,
		HTTPClient: hc,
	})
	_, err := c.Search(context.Background(), "q", nil)
	var conn *keenable.ConnectionError
	if !errors.As(err, &conn) || !strings.Contains(err.Error(), timeout.String()) || !strings.Contains(err.Error(), "Options.Timeout") {
		t.Fatal(err)
	}
	if hc.Timeout != 0 || hc.CheckRedirect != nil {
		t.Fatal("New mutated the supplied http.Client")
	}
}

func TestBaseURLPathIsPreserved(t *testing.T) {
	seen, handler := capture(jsonHandler(http.StatusOK, searchBody))
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)
	base := srv.URL + "/prefix"
	empty := ""
	c, err := keenable.New(&keenable.Options{BaseURL: &base, APIKey: &empty})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(c.Close)
	if _, err := c.Search(context.Background(), "q", nil); err != nil {
		t.Fatal(err)
	}
	if got := one(t, seen).Path; got != "/prefix/v1/search/public" {
		t.Fatal(got)
	}
}

func TestCrossHostRedirectDoesNotSendTheAPIKey(t *testing.T) {
	var hits int
	other := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits++
		if r.Header.Get("X-API-Key") != "" {
			t.Error("API key was forwarded")
		}
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte(`{"query":"q","results":[]}`))
	}))
	t.Cleanup(other.Close)

	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, other.URL+"/stolen", http.StatusTemporaryRedirect)
	}))
	t.Cleanup(api.Close)

	key := "keen_secret"
	base := api.URL
	userCalled := false
	hc := &http.Client{CheckRedirect: func(*http.Request, []*http.Request) error {
		userCalled = true
		return nil
	}}
	c, err := keenable.New(&keenable.Options{APIKey: &key, BaseURL: &base, HTTPClient: hc})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(c.Close)
	_, err = c.Search(context.Background(), "q", nil)
	if hits != 0 {
		t.Fatalf("followed the redirect, hits=%d", hits)
	}
	if userCalled {
		t.Fatal("caller CheckRedirect ran for a cross-host redirect")
	}
	if err == nil || strings.Contains(err.Error(), key) || !strings.Contains(err.Error(), "redirect") {
		t.Fatal(err)
	}
	var conn *keenable.ConnectionError
	if !errors.As(err, &conn) {
		t.Fatal(err)
	}
}

func TestASameHostRedirectIsNotFollowed(t *testing.T) {
	// Python and TypeScript follow no redirect, so neither does Go: a
	// same-host hop used to be followed with the key.
	var hits, followed int
	var srv *httptest.Server
	srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits++
		if r.URL.Query().Get("ok") == "" {
			http.Redirect(w, r, srv.URL+r.URL.Path+"?ok=1", http.StatusTemporaryRedirect)
			return
		}
		followed++
		jsonHandler(http.StatusOK, searchBody).ServeHTTP(w, r)
	}))
	t.Cleanup(srv.Close)
	key := "keen_secret"
	base := srv.URL
	for _, hc := range []*http.Client{nil, {}} {
		c, err := keenable.New(&keenable.Options{APIKey: &key, BaseURL: &base, HTTPClient: hc})
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(c.Close)
		_, err = c.Search(context.Background(), "q", nil)
		var conn *keenable.ConnectionError
		if !errors.As(err, &conn) || !strings.Contains(err.Error(), "redirect") || strings.Contains(err.Error(), key) {
			t.Fatal(err)
		}
	}
	if hits != 2 || followed != 0 {
		t.Fatalf("hits=%d followed=%d", hits, followed)
	}
}

func TestKeyedRateLimitDoesNotAskForAKey(t *testing.T) {
	var sawKey string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		sawKey = r.Header.Get("X-API-Key")
		jsonHandler(http.StatusTooManyRequests, map[string]any{"message": "slow down"}).ServeHTTP(w, r)
	}))
	t.Cleanup(srv.Close)
	key := "keen_test"
	base := srv.URL
	c, err := keenable.New(&keenable.Options{APIKey: &key, BaseURL: &base})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(c.Close)
	_, err = c.Search(context.Background(), "q", nil)
	if sawKey != key {
		t.Fatalf("request key %q", sawKey)
	}
	var rate *keenable.RateLimitError
	if !errors.As(err, &rate) || strings.Contains(err.Error(), "KEENABLE_API_KEY") || !strings.Contains(err.Error(), "window") {
		t.Fatal(err)
	}
}

func TestLocalErrorsNameTheFix(t *testing.T) {
	c, _ := startKeyless(t, jsonHandler(http.StatusOK, searchBody), nil)
	_, err := c.Search(context.Background(), "  ", nil)
	if !strings.Contains(err.Error(), "query argument") {
		t.Fatal(err)
	}
	_, err = c.Fetch(context.Background(), []string{"http://127.0.0.1/"})
	if !strings.Contains(err.Error(), "public http(s) URL") {
		t.Fatal(err)
	}
	_, err = keenable.RunToolCall(context.Background(), c, "nope", "{}")
	if !strings.Contains(err.Error(), "keenable_search") {
		t.Fatal(err)
	}
}

func searchToolProperties(t *testing.T) map[string]any {
	t.Helper()
	raw, err := json.Marshal(keenable.SearchTool)
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Function struct {
			Parameters struct {
				Properties map[string]any `json:"properties"`
			} `json:"parameters"`
		} `json:"function"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}
	return doc.Function.Parameters.Properties
}

func titles(results []keenable.SearchResult) string {
	names := make([]string, len(results))
	for i, r := range results {
		names[i] = r.Title
	}
	return strings.Join(names, "|")
}

func intPtr(n int) *int { return &n }

func durPtr(d time.Duration) *time.Duration { return &d }

func TestToolCallSendsTheHostsRequestOptions(t *testing.T) {
	for _, call := range []struct{ name, args string }{
		{"keenable_search", `{"query":"q"}`},
		{"keenable_fetch", `{"urls":["https://example.com/"]}`},
	} {
		t.Run(call.name, func(t *testing.T) {
			c, seen := start(t, raw(http.StatusServiceUnavailable, `{"error":"Unavailable"}`), nil)
			noRetries := 0
			_, err := keenable.RunToolCallWith(context.Background(), c, call.name, call.args,
				keenable.ToolCallOptions{RequestOptions: keenable.RequestOptions{
					MaxRetries: &noRetries,
					Headers:    map[string]string{"X-Trace-Id": "trace-1"},
				}})
			if err == nil {
				t.Fatal("no error")
			}
			// One request: retries are off for this call only.
			if got := one(t, seen).Header.Get("X-Trace-Id"); got != "trace-1" {
				t.Fatalf("X-Trace-Id %q", got)
			}
		})
	}
}
