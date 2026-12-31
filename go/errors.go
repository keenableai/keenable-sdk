package keenable

import (
	"regexp"
	"strings"
	"time"
)

// The SDK's own error categories, returned by SDKCode(). Each is also the last
// parentheses of Error(). They are not the API's error codes: those are in
// APIError.APICode ("invalid_parameter", "rate_limit_per_second", ...).
const (
	CodeInvalidRequest = "invalid_request"
	CodeConnection     = "connection"
	CodeAPI            = "api_error"
	CodeAuth           = "auth"
	CodeRateLimit      = "rate_limit"
)

// Error types the API sends as APIError.Type, Stripe-style. Switch on Type for
// coarse handling and on APICode for the exact reason. A newer API may send a
// type not listed here.
const (
	TypeInvalidRequestError = "invalid_request_error"
	TypeAuthenticationError = "authentication_error"
	TypePermissionError     = "permission_error"
	TypeBillingError        = "billing_error"
	TypeRateLimitError      = "rate_limit_error"
	// TypeTargetError means the page being fetched failed, not Keenable.
	TypeTargetError = "target_error"
	TypeAPIError    = "api_error"
)

// Error is implemented by every error this package returns.
//
// errors.As into Error catches the whole set, the way except KeenableError
// does in the other SDKs. errors.As into a concrete type catches one case.
// SDKCode is the SDK's stable category (one of the Code* constants), like
// Rust's Error::sdk_code. To branch on the API's own reason, such as
// "invalid_parameter", read [APIError.APICode]: that is the value the Python,
// TypeScript and Rust SDKs call the error's code. The human sentence is
// Error().
type Error interface {
	error
	keenableError()
	// SDKCode is the SDK's category: one of the Code* constants.
	SDKCode() string
	// Code returns the same value as SDKCode.
	//
	// Deprecated: Code is the SDK's category, not the API's error code,
	// which the other SDKs call code. Use SDKCode for the category, or
	// APIError.APICode for the API's code. Code will be removed in a later
	// release.
	Code() string
}

// InvalidRequestError means the arguments were rejected locally.
// No request was sent. SDKCode() is always CodeInvalidRequest, the code the other
// Keenable SDKs give this error too.
type InvalidRequestError struct {
	// Param names the argument at fault, spelled as the API spells it
	// ("query", "url", "max_retries", "base_url", ...), the same in every
	// Keenable SDK. Empty when no single argument is at fault.
	Param string
	msg   string
}

func (e *InvalidRequestError) Error() string {
	if e == nil {
		return ""
	}
	return e.msg + " (" + CodeInvalidRequest + ")"
}

// SDKCode is CodeInvalidRequest.
func (e *InvalidRequestError) SDKCode() string { return CodeInvalidRequest }

// Code returns SDKCode().
//
// Deprecated: use SDKCode, or APIError.APICode for the API's error code.
func (e *InvalidRequestError) Code() string { return e.SDKCode() }

func (e *InvalidRequestError) keenableError() {}

// ConnectionError means the API could not be reached, or the client deadline
// elapsed before the body arrived. A canceled caller context is returned as
// that context's own error, not as a ConnectionError.
type ConnectionError struct {
	msg      string
	timeout  bool
	redirect bool
}

// Timeout reports whether the deadline (Options.Timeout, RequestOptions.Timeout
// or the http.Client's) elapsed, as [net.Error] does.
func (e *ConnectionError) Timeout() bool { return e != nil && e.timeout }

func (e *ConnectionError) Error() string {
	if e == nil {
		return ""
	}
	return e.msg + " (" + CodeConnection + ")"
}

// SDKCode is CodeConnection.
func (e *ConnectionError) SDKCode() string { return CodeConnection }

// Code returns SDKCode().
//
// Deprecated: use SDKCode, or APIError.APICode for the API's error code.
func (e *ConnectionError) Code() string { return e.SDKCode() }

func (e *ConnectionError) keenableError() {}

// APIError is a non-2xx response.
//
// StatusCode is the HTTP status. Body is the API's error message when it sent
// one, otherwise empty. AuthError, RateLimitError and InsufficientCreditsError
// unwrap to APIError.
//
// The API's error body adds fields an agent can act on. Each is the zero value
// (nil for pointers) when the API did not send it, which is the case for
// older responses. Error() ends with "(code: <APICode>) (request_id:
// <RequestID>)" when the API sent them, then the SDK's own "(<SDKCode()>)".
//
// A 402's billing and top-up links and a pay-per-request (x402) offer are not
// exposed, in a field or in the message.
type APIError struct {
	StatusCode int
	Body       string
	// RequestID is the body's request_id, or else the X-Request-Id header.
	RequestID string
	// APICode is the API's stable, machine-readable reason, such as
	// "rate_limit_per_second" or "target_blocked". Branch on it, not on the
	// message. It is what the Python, TypeScript and Rust SDKs call the
	// error's code. SDKCode() is the SDK's own coarser category.
	APICode string
	// Type is the error's category, one of the Type* constants. It is
	// derived from the status and APICode when the API did not send it, so
	// it is set on every error response.
	Type string
	// Title is the API's short error title (the body's "error"), such as
	// "Rate limit exceeded".
	Title string
	// Fix is one sentence on what to do next.
	Fix string
	// Retryable says whether sending the same request again can succeed.
	// Nil when the API did not say.
	Retryable *bool
	// RetryAfter is how long to wait before retrying: the body's
	// retry_after_seconds, or else the Retry-After header. Zero when neither
	// was sent.
	RetryAfter time.Duration
	// Param is the request parameter a 400 is about.
	Param string
	// Value and Reason say what a 400 error (APICode "invalid_parameter")
	// rejected and why, when the API names it; Param names the parameter. Value is usually the entry as sent, but a
	// size cap reports the list's size ("2500 entries" or "more than 1000
	// distinct hosts") or the first 64 characters of an over-long entry
	// followed by "...".
	Value  string
	Reason string
	// RateLimit is the limit a 429 hit (the body's "limit").
	RateLimit *RateLimitInfo
	// DocsURL is the error's entry in the error reference,
	// https://docs.keenable.ai/errors#<code> with "_" written as "-". It is
	// the body's docs_url when that is such a link, else built from APICode;
	// empty when there is no code. It is not in Error().
	DocsURL string
	// RenewsAt is, on a 402, the ISO 8601 time when the organization's free
	// allowance renews. Until then a retry returns the same 402, unless
	// someone adds credits. Empty when the API did not send it.
	RenewsAt string
	// SpendLimit is, on a 402 with the APICode api_key_spend_limit_reached,
	// the limit set on this API key. Nil when the API did not send it.
	SpendLimit *SpendLimitInfo
	msg        string
	code       string
	// retryAfterSet tells a sent zero wait apart from none.
	retryAfterSet bool
}

// RateLimitInfo is the limit a 429 hit. A field the API left out is zero.
type RateLimitInfo struct {
	// Scope is who the limit counts: "organization", "ip", "payer" or "agent".
	Scope string
	// Window is the window length: "second" or "hour".
	Window string
	// Max is the requests allowed per window.
	Max int
	// ResetsAt is an ISO 8601 time when the window opens again.
	ResetsAt string
}

// SpendLimitInfo is the spend limit an API key reached. A field the API left
// out is zero.
type SpendLimitInfo struct {
	// AmountUSD is the limit in US dollars.
	AmountUSD float64 `json:"amount_usd,omitempty"`
	// Period is what the limit covers: "day", "week", "month", "year" or "total". A newer API
	// may send others.
	Period string `json:"period,omitempty"`
	// ResetsAt is an ISO 8601 time when the limit starts again. Empty when it
	// does not.
	ResetsAt string `json:"resets_at,omitempty"`
}

func (e *APIError) Error() string {
	if e == nil {
		return ""
	}
	msg := e.msg
	// The API's code gets its own parentheses, so the "(request_id: ...)"
	// and the SDK code that already shipped read as before.
	if e.APICode != "" {
		msg += " (code: " + e.APICode + ")"
	}
	if e.RequestID != "" {
		msg += " (request_id: " + e.RequestID + ")"
	}
	return msg + " (" + e.SDKCode() + ")"
}

// SDKCode is CodeAPI, CodeAuth or CodeRateLimit. The API's own code is
// APICode.
func (e *APIError) SDKCode() string {
	if e == nil {
		return ""
	}
	if e.code == "" {
		return CodeAPI
	}
	return e.code
}

// Code returns SDKCode().
//
// Deprecated: use SDKCode, or APIError.APICode for the API's error code.
func (e *APIError) Code() string { return e.SDKCode() }

func (e *APIError) keenableError() {}

// AuthError means the API key was rejected (HTTP 401 or 403).
type AuthError struct {
	*APIError
}

func (e *AuthError) Unwrap() error {
	if e == nil {
		return nil
	}
	return e.APIError
}

// RateLimitError means the rate limit was exceeded (HTTP 429).
//
// Keyless calls share a lower hourly cap. Set KEENABLE_API_KEY to lift it.
// Without a key, requests to some sites fail with the APICode
// public_domain_requires_api_key, and only a key helps.
// Reset is the API's X-RateLimit-Reset value when it sent one, so a retry
// knows when the window opens.
type RateLimitError struct {
	*APIError
	Limit     int
	Remaining int
	Reset     string
}

func (e *RateLimitError) Unwrap() error {
	if e == nil {
		return nil
	}
	return e.APIError
}

// InsufficientCreditsError is a 402: the organization has no credits left, the
// API key reached its own spend limit, or the API asked for a per-request
// (x402) payment, which this SDK cannot make.
// Retrying returns the same error until the free allowance renews, at RenewsAt
// when the API sends it, or a human with console access adds credits; with
// x402, call the API with a key instead. SDKCode() stays CodeAPI, as it was
// before this type existed.
//
// With the APICode api_key_spend_limit_reached the organization may still have
// credits: only this API key is stopped, until SpendLimit.ResetsAt or until an
// admin raises its limit. The message is then the API's own.
type InsufficientCreditsError struct {
	*APIError
}

func (e *InsufficientCreditsError) Unwrap() error {
	if e == nil {
		return nil
	}
	return e.APIError
}

// CreditsError is InsufficientCreditsError under the name the docs use.
type CreditsError = InsufficientCreditsError

var (
	_ Error = (*InvalidRequestError)(nil)
	_ Error = (*ConnectionError)(nil)
	_ Error = (*APIError)(nil)
	_ Error = (*AuthError)(nil)
	_ Error = (*RateLimitError)(nil)
	_ Error = (*InsufficientCreditsError)(nil)
)

// CodeWebhookVerification is the SDKCode() of a [WebhookVerificationError].
const CodeWebhookVerification = "webhook_verification"

// WebhookVerificationError means a webhook delivery failed [VerifyWebhook]:
// the signature did not match, a header was missing, the timestamp was too
// far from now, or the signed body was not a JSON object. Answer such a
// request with a 400 and do not act on it.
type WebhookVerificationError struct {
	msg string
}

func (e *WebhookVerificationError) Error() string {
	if e == nil {
		return ""
	}
	return e.msg + " (" + CodeWebhookVerification + ")"
}

// SDKCode is CodeWebhookVerification.
func (e *WebhookVerificationError) SDKCode() string { return CodeWebhookVerification }

// Code returns SDKCode().
//
// Deprecated: use SDKCode, or APIError.APICode for the API's error code.
func (e *WebhookVerificationError) Code() string { return e.SDKCode() }

func (e *WebhookVerificationError) keenableError() {}

var _ Error = (*WebhookVerificationError)(nil)

var (
	docsURLPattern = regexp.MustCompile(`^https://docs\.keenable\.ai/errors#[a-z0-9-]+$`)
	docsCode       = regexp.MustCompile(`^[a-z0-9_]+$`)
)

// docsURLFor is the error reference link: the body's when it is one, else
// built from the code. Only a link into https://docs.keenable.ai/errors is
// passed on, so the error never carries another URL from the response.
func docsURLFor(sent, code string) string {
	if docsURLPattern.MatchString(sent) {
		return sent
	}
	if docsCode.MatchString(code) {
		return "https://docs.keenable.ai/errors#" + strings.ReplaceAll(code, "_", "-")
	}
	return ""
}
