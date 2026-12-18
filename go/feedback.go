package keenable

import (
	"context"
	"encoding/json"
	"net/http"
)

// FeedbackTargetType is what a [Client.Feedback] call rates. The API may add
// types; any value is sent as given.
type FeedbackTargetType string

// The target types the API knows today.
const (
	FeedbackTargetSearch   FeedbackTargetType = "search"
	FeedbackTargetFetch    FeedbackTargetType = "fetch"
	FeedbackTargetSession  FeedbackTargetType = "session"
	FeedbackTargetMonitor  FeedbackTargetType = "monitor"
	FeedbackTargetDelivery FeedbackTargetType = "delivery"
)

// FeedbackRating is a verdict. The API may add values; any value is sent as
// given.
type FeedbackRating string

// The ratings the API knows today.
const (
	FeedbackPositive FeedbackRating = "positive"
	FeedbackNegative FeedbackRating = "negative"
)

// FeedbackTarget is the search, fetch, session, monitor or delivery being
// rated. ID is a search's srh_ ID or a fetch's fch_ ID
// (a Time Machine tmc_ ID for either), your SessionID, a monitor's
// mon_ id or a delivery's dlv_ id.
type FeedbackTarget struct {
	Type FeedbackTargetType `json:"type"`
	ID   string             `json:"id"`
}

// FeedbackResultLabel is a verdict on one result, named by its ID: a
// [SearchResult].ID, a fetched [Page].ID ("<target id>.<n>") or a delivery
// result's id. It judges the result as shown: was the page relevant at that
// rank, and were the title and snippet right. A result left out is not judged.
type FeedbackResultLabel struct {
	ID     string         `json:"id"`
	Rating FeedbackRating `json:"rating"`
}

// FeedbackOptions are the optional arguments to [Client.Feedback].
type FeedbackOptions struct {
	RequestOptions
	// Results are up to 100 verdicts on single results, for search, fetch and
	// delivery targets, each id at most once. Empty is unset.
	Results []FeedbackResultLabel
	// Comment is up to 2,000 characters on what went wrong or right. Never put
	// keys or other secrets in it: the API refuses them
	// ("feedback_contains_secret"). Empty is unset.
	Comment string
}

type feedbackBody struct {
	Target  FeedbackTarget        `json:"target"`
	Rating  FeedbackRating        `json:"rating"`
	Results []FeedbackResultLabel `json:"results,omitempty"`
	Comment string                `json:"comment,omitempty"`
}

// Feedback tells Keenable whether a search, fetch, session, monitor or
// delivery helped, with POST /v1/feedback, and returns the feedback's fbk_ id
// ("" if the API sent none).
//
//	resp, _ := client.Search(ctx, "rust async runtimes", nil)
//	opts := &keenable.FeedbackOptions{Comment: "No results."}
//	if len(resp.Results) > 0 {
//		opts.Results = []keenable.FeedbackResultLabel{{ID: resp.Results[0].ID, Rating: keenable.FeedbackNegative}}
//		opts.Comment = "#1 is from 2019; I asked for this year."
//	}
//	id, err := client.Feedback(ctx,
//		keenable.FeedbackTarget{Type: keenable.FeedbackTargetSearch, ID: resp.ID},
//		keenable.FeedbackNegative, opts)
//
// rating is the verdict on the target as a whole; for a session, whether the
// task was finished with Keenable's help (send it once, at the end). The same
// body sent again within 24 hours returns the first id, so a retry never
// stores it twice. The API checks every value; this SDK sends them as given.
// Organizations with zero data retention cannot send feedback: the API
// answers 403 "feedback_zdr_unsupported", an [AuthError]. The path is the same
// with and without a key. opts may be nil.
func (c *Client) Feedback(ctx context.Context, target FeedbackTarget, rating FeedbackRating, opts *FeedbackOptions) (string, error) {
	if err := requireClient(c); err != nil {
		return "", err
	}
	if err := requireContext(ctx); err != nil {
		return "", err
	}
	payload := feedbackBody{Target: target, Rating: rating}
	var req *RequestOptions
	if opts != nil {
		payload.Results = opts.Results
		payload.Comment = opts.Comment
		req = &opts.RequestOptions
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return "", &InvalidRequestError{msg: "could not encode the feedback request: " + err.Error()}
	}
	rawURL, err := c.endpointURL("feedback", nil)
	if err != nil {
		return "", err
	}
	data, _, err := c.send(ctx, http.MethodPost, rawURL, body, req, nil, true)
	if err != nil {
		return "", err
	}
	return stringField(data, "id"), nil
}
