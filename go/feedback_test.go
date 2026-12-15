package keenable_test

import (
	"context"
	"errors"
	"net/http"
	"reflect"
	"testing"

	"github.com/keenableai/keenable-sdk/go"
)

const (
	feedbackSearchID = "0193d0aa-5b21-7c3e-9f10-aa11bb22cc33"
	feedbackID       = "fb_0123456789abcdef0123456789abcdef"
)

func feedbackAccepted() http.Handler {
	return jsonHandler(http.StatusAccepted, map[string]string{"id": feedbackID})
}

func TestFeedbackPostsTheBodyAndReturnsTheID(t *testing.T) {
	key := "sk-test"
	c, seen := start(t, feedbackAccepted(), &keenable.Options{APIKey: &key})
	id, err := c.Feedback(context.Background(),
		keenable.FeedbackTarget{Type: keenable.FeedbackTargetSearch, ID: feedbackSearchID},
		keenable.FeedbackNegative,
		&keenable.FeedbackOptions{
			Results: []keenable.FeedbackResultLabel{
				{ID: feedbackSearchID + ".1", Rating: keenable.FeedbackNegative},
				{ID: feedbackSearchID + ".3", Rating: keenable.FeedbackPositive},
			},
			Comment: "#1 is from 2025.",
		})
	if err != nil {
		t.Fatalf("Feedback: %v", err)
	}
	if id != feedbackID {
		t.Fatalf("id = %q, want %q", id, feedbackID)
	}
	req := one(t, seen)
	if req.Path != "/v1/feedback" {
		t.Fatalf("path = %q", req.Path)
	}
	if got := req.Header.Get("X-API-Key"); got != key {
		t.Fatalf("X-API-Key = %q", got)
	}
	want := map[string]any{
		"target": map[string]any{"type": "search", "id": feedbackSearchID},
		"rating": "negative",
		"results": []any{
			map[string]any{"id": feedbackSearchID + ".1", "rating": "negative"},
			map[string]any{"id": feedbackSearchID + ".3", "rating": "positive"},
		},
		"comment": "#1 is from 2025.",
	}
	if got := payloadOf(t, req); !reflect.DeepEqual(got, want) {
		t.Fatalf("body = %#v\nwant %#v", got, want)
	}
}

func TestFeedbackLeavesUnsetFieldsOutKeylessOnTheSamePath(t *testing.T) {
	c, seen := startKeyless(t, feedbackAccepted(), nil)
	target := keenable.FeedbackTarget{Type: keenable.FeedbackTargetSession, ID: "run-42"}
	for _, opts := range []*keenable.FeedbackOptions{nil, {}, {Results: []keenable.FeedbackResultLabel{}}} {
		if _, err := c.Feedback(context.Background(), target, keenable.FeedbackPositive, opts); err != nil {
			t.Fatalf("Feedback: %v", err)
		}
	}
	want := map[string]any{
		"target": map[string]any{"type": "session", "id": "run-42"},
		"rating": "positive",
	}
	for _, req := range *seen {
		if req.Path != "/v1/feedback" {
			t.Fatalf("path = %q", req.Path)
		}
		if req.Header.Get("X-API-Key") != "" {
			t.Fatal("keyless call sent X-API-Key")
		}
		if got := payloadOf(t, req); !reflect.DeepEqual(got, want) {
			t.Fatalf("body = %#v", got)
		}
	}
}

func TestFeedbackSendsValuesItDoesNotKnow(t *testing.T) {
	key := "k"
	c, seen := start(t, feedbackAccepted(), &keenable.Options{APIKey: &key})
	_, err := c.Feedback(context.Background(),
		keenable.FeedbackTarget{Type: "bookmark", ID: "bk_1"},
		"mixed",
		&keenable.FeedbackOptions{Results: []keenable.FeedbackResultLabel{{ID: "bk_1.2", Rating: "neutral"}}})
	if err != nil {
		t.Fatalf("Feedback: %v", err)
	}
	got := payloadOf(t, one(t, seen))
	if got["rating"] != "mixed" || got["target"].(map[string]any)["type"] != "bookmark" {
		t.Fatalf("body = %#v", got)
	}
}

func TestFeedbackWithoutAnIDReturnsEmpty(t *testing.T) {
	key := "k"
	c, _ := start(t, jsonHandler(http.StatusAccepted, map[string]int{"id": 7}), &keenable.Options{APIKey: &key})
	id, err := c.Feedback(context.Background(),
		keenable.FeedbackTarget{Type: keenable.FeedbackTargetMonitor, ID: "mon_1"}, keenable.FeedbackPositive, nil)
	if err != nil || id != "" {
		t.Fatalf("id, err = %q, %v", id, err)
	}
}

func TestFeedbackRetriesA503AndReturnsTheZDRRefusal(t *testing.T) {
	key := "k"
	calls := 0
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		if calls == 1 {
			jsonHandler(http.StatusServiceUnavailable, map[string]any{
				"code": "feedback_unavailable", "retryable": true, "retry_after_seconds": 0,
			}).ServeHTTP(w, r)
			return
		}
		feedbackAccepted().ServeHTTP(w, r)
	})
	c, seen := start(t, h, &keenable.Options{APIKey: &key})
	retries := 1
	id, err := c.Feedback(context.Background(),
		keenable.FeedbackTarget{Type: keenable.FeedbackTargetFetch, ID: feedbackSearchID},
		keenable.FeedbackPositive,
		&keenable.FeedbackOptions{RequestOptions: keenable.RequestOptions{MaxRetries: &retries}})
	if err != nil || id != feedbackID {
		t.Fatalf("id, err = %q, %v", id, err)
	}
	if len(*seen) != 2 {
		t.Fatalf("got %d requests, want 2", len(*seen))
	}

	zdr, _ := start(t, jsonHandler(http.StatusForbidden, map[string]string{
		"error": "This organization does not store content.",
		"code":  "feedback_zdr_unsupported",
		"type":  "permission_error",
	}), &keenable.Options{APIKey: &key})
	_, err = zdr.Feedback(context.Background(),
		keenable.FeedbackTarget{Type: keenable.FeedbackTargetSearch, ID: feedbackSearchID}, keenable.FeedbackNegative, nil)
	var auth *keenable.AuthError
	if !errors.As(err, &auth) || auth.APICode != "feedback_zdr_unsupported" {
		t.Fatalf("err = %v, want an AuthError with code feedback_zdr_unsupported", err)
	}
}

func TestSearchAndFetchCarryTheIDToRate(t *testing.T) {
	key := "k"
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/v1/search" {
			jsonHandler(http.StatusOK, map[string]any{"query": "q", "results": []any{}, "id": feedbackSearchID}).ServeHTTP(w, r)
			return
		}
		w.Header().Set("X-Request-Id", "fetch-id")
		jsonHandler(http.StatusOK, map[string]any{"results": []any{}}).ServeHTTP(w, r)
	})
	c, _ := start(t, h, &keenable.Options{APIKey: &key})
	s, err := c.Search(context.Background(), "q", nil)
	if err != nil {
		t.Fatalf("Search: %v", err)
	}
	if s.ID != feedbackSearchID {
		t.Fatalf("search ID = %q", s.ID)
	}
	f, err := c.Fetch(context.Background(), []string{"https://example.com/"})
	if err != nil {
		t.Fatalf("Fetch: %v", err)
	}
	if f.ID != "fetch-id" {
		t.Fatalf("fetch ID = %q", f.ID)
	}
}

func TestEachSearchResultAndFetchedPageHasAnID(t *testing.T) {
	key := "k"
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/v1/search" {
			jsonHandler(http.StatusOK, map[string]any{"id": feedbackSearchID, "results": []any{
				map[string]any{"id": feedbackSearchID + ".1", "title": "a"},
				"skipped",
				map[string]any{"title": "c"},
				map[string]any{"id": " ", "title": "d"},
			}}).ServeHTTP(w, r)
			return
		}
		w.Header().Set("X-Request-Id", "fetch-id")
		jsonHandler(http.StatusOK, map[string]any{"results": []any{
			map[string]any{"content": "a"},
			map[string]any{"id": "own", "content": "b"},
		}}).ServeHTTP(w, r)
	})
	c, _ := start(t, h, &keenable.Options{APIKey: &key})
	s, err := c.Search(context.Background(), "q", nil)
	if err != nil {
		t.Fatalf("Search: %v", err)
	}
	var got []string
	for _, r := range s.Results {
		got = append(got, r.ID)
	}
	if want := []string{feedbackSearchID + ".1", feedbackSearchID + ".3", feedbackSearchID + ".4"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("search result IDs = %q, want %q", got, want)
	}
	f, err := c.Fetch(context.Background(), []string{"https://a.example/", "https://b.example/"})
	if err != nil {
		t.Fatalf("Fetch: %v", err)
	}
	got = nil
	for _, p := range f.Results {
		got = append(got, p.ID)
	}
	if want := []string{"fetch-id.1", "own"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("page IDs = %q, want %q", got, want)
	}
}

func TestResultsHaveNoIDWhenTheResponseHasNone(t *testing.T) {
	key := "k"
	c, _ := start(t, jsonHandler(http.StatusOK, map[string]any{"results": []any{map[string]any{"title": "a", "content": "c"}}}), &keenable.Options{APIKey: &key})
	s, err := c.Search(context.Background(), "q", nil)
	if err != nil || len(s.Results) != 1 || s.Results[0].ID != "" {
		t.Fatalf("search = %+v, %v", s, err)
	}
	f, err := c.Fetch(context.Background(), []string{"https://a.example/"})
	if err != nil || len(f.Results) != 1 || f.Results[0].ID != "" {
		t.Fatalf("fetch = %+v, %v", f, err)
	}
}
