package keenable

import (
	"bytes"
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
)

// ToolDefinition is an OpenAI-compatible function tool.
//
// Pass [Tools] straight into a chat completion that speaks that schema.
type ToolDefinition struct {
	Type     string       `json:"type"`
	Function ToolFunction `json:"function"`
}

// ToolFunction is the function half of a [ToolDefinition].
type ToolFunction struct {
	Name        string         `json:"name"`
	Description string         `json:"description"`
	Parameters  map[string]any `json:"parameters"`
}

// Tools is keenable_search and keenable_fetch, in that order.
var Tools = newTools()

// SearchTool is the keenable_search function definition.
var SearchTool = Tools[0]

// FetchTool is the keenable_fetch function definition. It requires urls.
var FetchTool = Tools[1]

// newTools builds both tools afresh, so each format owns its schemas.
func newTools() []ToolDefinition {
	return []ToolDefinition{newSearchTool(), newFetchTool()}
}

func newFetchTool() ToolDefinition {
	return ToolDefinition{
		Type: "function",
		Function: ToolFunction{
			Name: "keenable_fetch",
			Description: "Fetch up to 20 web pages and return each one's main content as markdown. " +
				"Use after keenable_search when a search snippet is not enough. Add a prompt " +
				"to get back only the part you need from long pages.",
			Parameters: map[string]any{
				"type": "object",
				"properties": map[string]any{
					"urls": map[string]any{
						"type":        "array",
						"items":       map[string]any{"type": "string"},
						"minItems":    1,
						"maxItems":    20,
						"description": "The URLs of the pages to read, 1 to 20.",
					},
					"max_chars": map[string]any{
						"type":        "integer",
						"minimum":     1,
						"description": "The most characters of content to return for each page.",
					},
					"prompt": map[string]any{
						"type": "string",
						"description": "An instruction applied to every page; each page's content is then only " +
							"the answer to it. Use it to get one detail from long pages.",
					},
					"max_age_hours": map[string]any{
						"type":    "number",
						"minimum": -1,
						"maximum": 720,
						"description": "How old Keenable's stored copy may be, in hours; an older copy is read " +
							"again from the source. 0 reads every page live. -1 reads only the stored " +
							"copy, never the live page; other negative values are refused.",
					},
				},
				"required": []string{"urls"},
			},
		},
	}
}

// AnthropicToolDefinition is a tool in the Anthropic Messages API shape: the
// schema goes under input_schema.
type AnthropicToolDefinition struct {
	Name        string         `json:"name"`
	Description string         `json:"description"`
	InputSchema map[string]any `json:"input_schema"`
}

// GeminiToolDefinition is a function tool in the Gemini Interactions API
// shape: flat, with Type "function". For generateContent, make a function
// declaration of Name, Description and Parameters, the last as
// ParametersJsonSchema.
type GeminiToolDefinition struct {
	Type        string         `json:"type"`
	Name        string         `json:"name"`
	Description string         `json:"description"`
	Parameters  map[string]any `json:"parameters"`
}

// AnthropicTools is [Tools] in the Anthropic Messages API shape. Pass each
// tool_use block's name and input to [RunToolCall]. Its schemas are copies, so
// changing one leaves [Tools] and [GeminiTools] as they are.
var AnthropicTools = anthropicTools(newTools())

// GeminiTools is [Tools] in the Gemini Interactions API shape. Pass each
// function_call step's name and arguments to [RunToolCall]. Its schemas are
// copies, so changing one leaves [Tools] and [AnthropicTools] as they are.
var GeminiTools = geminiTools(newTools())

func anthropicTools(tools []ToolDefinition) []AnthropicToolDefinition {
	out := make([]AnthropicToolDefinition, len(tools))
	for i, t := range tools {
		out[i] = AnthropicToolDefinition{Name: t.Function.Name, Description: t.Function.Description, InputSchema: t.Function.Parameters}
	}
	return out
}

func geminiTools(tools []ToolDefinition) []GeminiToolDefinition {
	out := make([]GeminiToolDefinition, len(tools))
	for i, t := range tools {
		out[i] = GeminiToolDefinition{Type: "function", Name: t.Function.Name, Description: t.Function.Description, Parameters: t.Function.Parameters}
	}
	return out
}

func newSearchTool() ToolDefinition {
	props := map[string]any{
		"query": map[string]any{
			"type":        "string",
			"description": "What to look for, described in natural language rather than keywords.",
		},
	}
	for name, prop := range toolProperties() {
		props[name] = prop
	}
	return ToolDefinition{
		Type: "function",
		Function: ToolFunction{
			Name: "keenable_search",
			Description: "Search the web for current information. Returns ranked pages with " +
				"their title, URL and extracted page text. Use this whenever the " +
				"answer depends on recent events or facts you are unsure about.",
			Parameters: map[string]any{
				"type":       "object",
				"properties": props,
				"required":   []string{"query"},
			},
		},
	}
}

// ToolCallOptions are the host's settings for [RunToolCallWith].
type ToolCallOptions struct {
	// RequestOptions holds this call's timeout, retry budget and headers,
	// sent with the search or fetch the tool call makes. They come from the
	// host, never from the model's arguments.
	RequestOptions
	// AllowURL is asked about each URL a keenable_fetch call names, before
	// anything is sent. Return false to refuse it: a refused URL is not
	// fetched and comes back to the model as a failed block with code
	// url_not_allowed. Use it to keep a model that has private data in context
	// from sending that data out in a URL. Nil allows every URL.
	//
	// It is also asked about a keenable_search query that the API would fetch
	// as a page rather than search: a single URL with no exclude_domains. The
	// URL it is asked about is the query without a "site:" prefix, with
	// "https://" in front when it has no scheme. That URL first goes through
	// the same target check as Client.Fetch: one it refuses (a "%" or a backslash in
	// the host, a private address) is an [InvalidRequestError] without asking
	// the policy. A refused query is an [InvalidRequestError] and nothing is
	// sent.
	AllowURL func(url string) bool
}

// RunToolCall executes one tool call and returns text for a role=tool message.
// It is [RunToolCallWith] with zero options.
//
// arguments may be a JSON string, []byte, json.RawMessage, or map[string]any:
// an OpenAI-compatible function.arguments string, an Anthropic tool_use
// block's input, or a Gemini function call's arguments, as they come.
// Anything else, including invalid JSON, is an [InvalidRequestError].
// Both tools render the same numbered block, so a model can cite a fetched
// page the way it cites a search result. A URL that failed while others were
// read becomes an error block; if none was read, its error is returned.
// Hand a returned error back to the model with [ToolErrorResult].
func RunToolCall(ctx context.Context, client *Client, name string, arguments any) (string, error) {
	return RunToolCallWith(ctx, client, name, arguments, ToolCallOptions{})
}

// RunToolCallWith is [RunToolCall] with the host's options, such as
// [ToolCallOptions.AllowURL]. When AllowURL refuses every URL of a
// keenable_fetch call, or the URL a keenable_search query would fetch, it
// returns an [InvalidRequestError] and sends nothing. With AllowURL set, the
// whole URL list is first checked as [Client.FetchWithOptions] checks it (no
// empty URL, control character or surrounding space, and at most 20 URLs with
// a key, 10 without) before the policy is asked.
func RunToolCallWith(ctx context.Context, client *Client, name string, arguments any, opts ToolCallOptions) (string, error) {
	if client == nil {
		return "", &InvalidRequestError{msg: "RunToolCall needs a client. Call keenable.New and pass that client."}
	}
	args, err := parseArguments(arguments)
	if err != nil {
		return "", err
	}
	switch name {
	case "keenable_search":
		query, err := requireString(args["query"], "keenable_search needs a 'query'. Pass a JSON object with a query string.", "query")
		if err != nil {
			return "", err
		}
		searchOpts, err := toolSearchOptions(args)
		if err != nil {
			return "", err
		}
		searchOpts.RequestOptions = opts.RequestOptions
		if opts.AllowURL != nil && emptyList(searchOpts.excludeDomainsJSON) {
			if u, ok := fetchedQueryURL(query); ok {
				// The fetch() target check first, so the policy and the API
				// read the same host: it refuses a host URL parsers disagree on.
				if strings.Contains(urlHost(u), "%") || checkFetchTarget(u) != nil {
					return "", &InvalidRequestError{msg: "keenable_search: this URL query is not one the SDK would fetch; search with words instead", Param: "query"}
				}
				if !opts.AllowURL(u) {
					return "", &InvalidRequestError{msg: "keenable_search: the host's URL policy does not allow this URL; search with words instead", Param: "query"}
				}
			}
		}
		resp, err := client.Search(ctx, query, searchOpts)
		if err != nil {
			return "", err
		}
		return resp.ToContext(nil), nil
	case "keenable_fetch":
		urls, err := toolFetchURLs(args)
		if err != nil {
			return "", err
		}
		fetchOpts, err := toolFetchOptions(args)
		if err != nil {
			return "", err
		}
		fetchOpts.RequestOptions = opts.RequestOptions
		refused := make([]bool, len(urls))
		send := make([]string, 0, len(urls))
		if opts.AllowURL != nil {
			// The whole list first, as Fetch checks it: a refused entry must
			// not hide a malformed URL, and the API counts only what is sent.
			if err := client.checkFetchCount(len(urls)); err != nil {
				return "", err
			}
			for _, u := range urls {
				if malformedFetchURL(u) {
					err := rejectPrivateFetchTarget(u)
					var inv *InvalidRequestError
					if errors.As(err, &inv) {
						return "", &InvalidRequestError{msg: inv.msg, Param: "urls"}
					}
					return "", err
				}
			}
		}
		for i, u := range urls {
			if opts.AllowURL != nil && !opts.AllowURL(u) {
				refused[i] = true
				continue
			}
			send = append(send, u)
		}
		if len(send) == 0 {
			return "", &InvalidRequestError{msg: "keenable_fetch: the host's URL policy does not allow any of these URLs.", Param: "urls"}
		}
		resp, err := client.FetchWithOptions(ctx, send, fetchOpts)
		if err != nil {
			// A refused target is in the tool's urls, not fetch's url.
			var inv *InvalidRequestError
			if errors.As(err, &inv) && inv.Param == "url" {
				return "", &InvalidRequestError{msg: inv.msg, Param: "urls"}
			}
			return "", err
		}
		served := sentPages(resp, len(send))
		pages := make([]*Page, len(urls))
		next := 0
		for i := range urls {
			if refused[i] {
				continue
			}
			pages[i] = served[next]
			next++
		}
		return pagesContext(urls, refused, pages, fetchOpts.MaxChars, resp.RequestID)
	default:
		return "", &InvalidRequestError{msg: fmt.Sprintf("unknown Keenable tool: %q. Use keenable_search or keenable_fetch.", name)}
	}
}

func parseArguments(arguments any) (map[string]any, error) {
	switch v := arguments.(type) {
	case map[string]any:
		if v == nil {
			return map[string]any{}, nil
		}
		return v, nil
	case json.RawMessage:
		return decodeToolArgs(v)
	case []byte:
		return decodeToolArgs(v)
	case string:
		if v == "" {
			v = "{}"
		}
		return decodeToolArgs([]byte(v))
	default:
		return nil, &InvalidRequestError{msg: fmt.Sprintf(
			"tool call arguments must be a JSON string or an object, got %T. Pass the function arguments JSON.",
			arguments,
		)}
	}
}

func decodeToolArgs(raw []byte) (map[string]any, error) {
	var parsed any
	if err := json.Unmarshal(raw, &parsed); err != nil {
		return nil, &InvalidRequestError{msg: fmt.Sprintf(
			"tool call arguments are not valid JSON: %q. Pass a JSON object such as {\"query\":\"...\"}.",
			string(raw),
		)}
	}
	obj, ok := parsed.(map[string]any)
	if !ok {
		return nil, &InvalidRequestError{msg: fmt.Sprintf(
			"tool call arguments must be a JSON object, got %q. Pass an object, not an array or a scalar.",
			string(raw),
		)}
	}
	return obj, nil
}

func requireString(v any, message, param string) (string, error) {
	s, ok := v.(string)
	if !ok || strings.TrimSpace(s) == "" {
		return "", &InvalidRequestError{msg: message, Param: param}
	}
	return s, nil
}

// toolFetchURLs reads urls: 1 to 20 non-blank strings.
func toolFetchURLs(args map[string]any) ([]string, error) {
	raw := args["urls"]
	bad := &InvalidRequestError{msg: "keenable_fetch needs 'urls': a list of 1 to 20 URLs.", Param: "urls"}
	switch v := raw.(type) {
	case string:
		raw = []any{v}
	case []string:
		list := make([]any, len(v))
		for i, s := range v {
			list[i] = s
		}
		raw = list
	}
	list, ok := raw.([]any)
	if !ok || len(list) == 0 {
		return nil, bad
	}
	urls := make([]string, len(list))
	for i, v := range list {
		s, err := requireString(v, bad.msg, "urls")
		if err != nil {
			return nil, bad
		}
		urls[i] = s
	}
	return urls, nil
}

// toolFetchOptions reads max_chars, prompt and max_age_hours; null and "" are unset.
func toolFetchOptions(args map[string]any) (*FetchOptions, error) {
	opts := &FetchOptions{}
	if v, ok := toolNumber(args["max_chars"]); ok {
		if v < 1 || v != float64(int(v)) {
			return nil, &InvalidRequestError{msg: fmt.Sprintf("max_chars must be a positive integer, got %v.", v), Param: "max_chars"}
		}
		opts.MaxChars = int(v)
	} else if !toolUnset(args["max_chars"]) {
		return nil, &InvalidRequestError{msg: "max_chars must be a positive integer. Pass a JSON number.", Param: "max_chars"}
	}
	if s, ok := args["prompt"].(string); ok {
		opts.Prompt = s
	} else if !toolUnset(args["prompt"]) {
		return nil, &InvalidRequestError{msg: "prompt must be a string.", Param: "prompt"}
	}
	if v, ok := toolNumber(args["max_age_hours"]); ok {
		opts.MaxAgeHours = &v
	} else if !toolUnset(args["max_age_hours"]) {
		return nil, &InvalidRequestError{msg: "max_age_hours must be a number of hours. Pass a JSON number.", Param: "max_age_hours"}
	}
	return opts, nil
}

func toolNumber(v any) (float64, bool) {
	switch n := v.(type) {
	case float64:
		return n, true
	case int:
		return float64(n), true
	}
	return 0, false
}

func toolUnset(v any) bool {
	return v == nil || v == ""
}

// failedBlock is `[n] <url> - failed: <message> (status, code, retryable) Fix: <fix>`,
// with only the parts that are set.
func failedBlock(n int, url, message string, status int, code string, retryable *bool, fix string) string {
	var parts []string
	if status != 0 {
		parts = append(parts, fmt.Sprintf("status: %d", status))
	}
	if code != "" {
		parts = append(parts, "code: "+code)
	}
	if retryable != nil {
		parts = append(parts, fmt.Sprintf("retryable: %t", *retryable))
	}
	block := fmt.Sprintf("[%d] %s - failed: %s", n, url, message)
	if len(parts) > 0 {
		block += " (" + strings.Join(parts, ", ") + ")"
	}
	if fix != "" {
		block += " Fix: " + fix
	}
	return block
}

// sentPages is the page for each of the n URLs sent, nil where the API sent
// no object. Fetch drops entries that are not objects, so when the raw results
// list holds one, the positions come from that list: a missing entry never
// moves a later page into its slot.
func sentPages(resp *FetchResponse, n int) []*Page {
	pages := make([]*Page, n)
	entries, _ := resp.Raw["results"].([]any)
	// Only the API's own list can hold an entry that is not an object, so the
	// page count alone can't tell: an extra entry would hide a missing one.
	compacted := false
	for _, entry := range entries {
		if _, ok := entry.(map[string]any); !ok {
			compacted = true
			break
		}
	}
	if !compacted {
		for i := range pages {
			if i < len(resp.Results) {
				pages[i] = &resp.Results[i]
			}
		}
		return pages
	}
	next := 0
	for i, entry := range entries {
		if i >= n || next >= len(resp.Results) {
			break
		}
		if _, ok := entry.(map[string]any); ok {
			pages[i] = &resp.Results[next]
			next++
		}
	}
	return pages
}

// pageError is a failed page's error, with the API's message as Body. Its
// Type comes from the status and code when the page sent none, as for an HTTP
// error, so a page's target_unreachable is a target error too. A 402 gets the
// SDK's own message, as an HTTP 402 does: the API's text links to billing or
// checkout pages.
func pageError(e *FetchError, requestID string) *APIError {
	api := &APIError{
		StatusCode: e.Status, Body: e.Message, APICode: e.Code, Type: e.Type, Title: e.Error,
		Fix: e.Fix, Retryable: e.Retryable, SpendLimit: e.SpendLimit, RequestID: requestID, DocsURL: docsURLFor("", e.Code),
		msg: cmp.Or(e.Message, e.Error),
	}
	if api.Type == "" {
		api.Type = deriveType(e.Status, e.Code)
	}
	if e.Status == 402 && e.Code != codeKeySpendLimit {
		api.msg = paymentMessage(nil, e.Code, "")
	} else if e.Status == 402 && strings.TrimSpace(e.Message+e.Error) == "" {
		api.msg = keySpendLimitMessage("", "")
	}
	return api
}

// pagesContext renders each page as a numbered, citable block and a failed or
// refused URL as an error block; it fails only when no URL could be read.
// pages[i] is nil for a refused URL, or one the API sent no result for.
// A page error returned when no URL was read carries requestID, the fetch
// response's.
func pagesContext(urls []string, refused []bool, pages []*Page, maxChars int, requestID string) (string, error) {
	var firstErr *FetchError
	read := 0
	for _, page := range pages {
		switch {
		case page == nil:
		case page.Error != nil:
			if firstErr == nil {
				firstErr = page.Error
			}
		default:
			read++
		}
	}
	if read == 0 {
		if firstErr != nil {
			return "", pageError(firstErr, requestID)
		}
		return "", &APIError{StatusCode: 200, msg: "the Keenable API returned no result for the URL"}
	}
	// The API already cut each page to max_chars; leave room for its header.
	// Without max_chars, the default budget is split across the pages.
	ctxOpts := &ContextOptions{MaxChars: max(DefaultContextMaxChars/len(urls), 1_000)}
	if maxChars > 0 {
		ctxOpts.MaxChars = maxChars + 1_000
	}
	notAllowed := false
	blocks := make([]string, len(urls))
	for i, page := range pages {
		switch {
		case refused[i]:
			blocks[i] = failedBlock(i+1, urls[i], "the host's URL policy does not allow this URL", 0, "url_not_allowed", &notAllowed, "")
		case page == nil:
			blocks[i] = failedBlock(i+1, urls[i], "the Keenable API returned no result for the URL", 0, "", nil, "")
		case page.Error != nil:
			e := page.Error
			blocks[i] = failedBlock(i+1, page.URL, cmp.Or(e.Message, e.Error, "the page could not be read"), e.Status, e.Code, e.Retryable, e.Fix)
		default:
			blocks[i] = fmt.Sprintf("[%d]%s", i+1, strings.TrimPrefix(page.ToContext(ctxOpts), "[1]"))
		}
	}
	return strings.Join(blocks, "\n\n"), nil
}

type toolSpendLimit struct {
	AmountUSD float64 `json:"amount_usd,omitempty"`
	Period    string  `json:"period,omitempty"`
	ResetsAt  string  `json:"resets_at,omitempty"`
}

// toolError is the JSON [ToolErrorResult] writes, in the spec's key order.
type toolError struct {
	Error             string          `json:"error"`
	Message           string          `json:"message"`
	Status            int             `json:"status,omitempty"`
	Retryable         *bool           `json:"retryable,omitempty"`
	RetryAfterSeconds *float64        `json:"retry_after_seconds,omitempty"`
	RenewsAt          string          `json:"renews_at,omitempty"`
	SpendLimit        *toolSpendLimit `json:"spend_limit,omitempty"`
	Fix               string          `json:"fix,omitempty"`
	RequestID         string          `json:"request_id,omitempty"`
}

// ToolErrorResult renders an error from [RunToolCall] as the tool result to
// send back to the model: a JSON object with "error" (a stable code),
// "message", and, when set, "status", "retryable", "retry_after_seconds",
// "fix" and "request_id". The model can then retry, change its arguments or
// try another source.
//
// "retryable" is whether sending the request again can succeed, after waiting
// "retry_after_seconds" when it is set, however long: the client's 60-second
// cap on waiting is about blocking the caller, not about whether a retry
// helps. It is false for a payment_* code or a target error other than
// target_timeout, whatever the API sent, as the client never retries those. A 402's "message" is the SDK's own, and it has no
// "fix": the API's text links to billing or checkout pages. Its "renews_at",
// when the API sent it, is when the free allowance renews. A 402 for the API
// key's own spend limit (api_key_spend_limit_reached) has the API's message and
// fix, and "spend_limit", when the API sent it.
//
// "error" is an API error's APICode, else its Type; "invalid_request" for an
// [InvalidRequestError]; "timeout" or "connection" for a [ConnectionError];
// "tool_error" for anything else, such as context.Canceled. Wrapped errors
// are unwrapped with errors.As.
func ToolErrorResult(err error) string {
	var r toolError
	var (
		api  *APIError
		bad  *InvalidRequestError
		conn *ConnectionError
	)
	switch {
	case errors.As(err, &api) && api != nil:
		retryable := isRetryable(err) && !neverRetried(api)
		r = toolError{
			Error:     cmp.Or(api.APICode, api.Type, CodeAPI),
			Message:   cmp.Or(strings.TrimSpace(api.Body), api.Title, api.msg, api.Error()),
			Status:    api.StatusCode,
			Retryable: &retryable,
			Fix:       api.Fix,
			RequestID: api.RequestID,
		}
		if api.StatusCode == 402 && api.APICode == codeKeySpendLimit {
			if l := api.SpendLimit; l != nil {
				r.SpendLimit = &toolSpendLimit{AmountUSD: dollars(l.AmountUSD), Period: l.Period, ResetsAt: isoTime(l.ResetsAt)}
			}
			r.RenewsAt = isoTime(api.RenewsAt)
		} else if api.StatusCode == 402 {
			// The API's text for a 402 links to billing or checkout pages,
			// which the SDK does not pass on: use its own message.
			r.Message = cmp.Or(api.msg, api.Error())
			r.Fix = ""
			// A caller can build an APIError, so check the time here too.
			r.RenewsAt = isoTime(api.RenewsAt)
		}
		if api.retryAfterSet || api.RetryAfter > 0 {
			seconds := api.RetryAfter.Seconds()
			r.RetryAfterSeconds = &seconds
		}
	case errors.As(err, &bad) && bad != nil:
		retryable := false
		r = toolError{Error: CodeInvalidRequest, Message: bad.msg, Retryable: &retryable}
	case errors.As(err, &conn) && conn != nil:
		retryable := isRetryable(err)
		r = toolError{Error: CodeConnection, Message: conn.msg, Retryable: &retryable}
		if conn.Timeout() {
			r.Error = "timeout"
		}
	default:
		r = toolError{Error: "tool_error", Message: "the tool call failed"}
		if err != nil {
			r.Message = err.Error()
		}
	}
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	// Every field is a string, number or bool, so encoding cannot fail.
	_ = enc.Encode(r)
	return strings.TrimSuffix(buf.String(), "\n")
}

// emptyList reports whether a tool call's exclude_domains, as sent, is unset
// or an empty list: then the API fetches a URL query instead of searching.
func emptyList(raw json.RawMessage) bool {
	if raw == nil {
		return true
	}
	var list []any
	return json.Unmarshal(raw, &list) == nil && len(list) == 0
}

// fetchedQueryURL is the URL the API would fetch for a search query, and
// false when it would search. It is wider than the API's own check, which
// parses the URL, so a query the API fetches is never missed.
func fetchedQueryURL(query string) (string, bool) {
	q := strings.TrimFunc(query, jsSpace)
	if strings.IndexFunc(q, jsSpace) >= 0 || !strings.Contains(q, ".") {
		return "", false
	}
	if len(q) >= 5 && strings.EqualFold(q[:5], "site:") {
		q = q[5:]
	}
	rest, scheme := "", ""
	lower := strings.ToLower(q)
	switch {
	case strings.HasPrefix(lower, "https://"):
		scheme, rest = q[:8], q[8:]
	case strings.HasPrefix(lower, "http://"):
		scheme, rest = q[:7], q[7:]
	default:
		rest = q
		before := rest
		if i := strings.IndexAny(before, "?#"); i >= 0 {
			before = before[:i]
		}
		if !strings.ContainsAny(before, "/\\") {
			return "", false
		}
	}
	host := rest
	if i := strings.IndexAny(host, "/\\?#"); i >= 0 {
		host = host[:i]
	}
	if !hostHasDot(host) {
		return "", false
	}
	if scheme == "" {
		return "https://" + q, true
	}
	return q, true
}

// urlHost is the host part of a URL fetchedQueryURL returned: the text after
// the scheme up to the first "/", "\\", "?" or "#". A "%" there is refused:
// URL parsers decode a percent-encoded host differently.
func urlHost(u string) string {
	if i := strings.Index(u, "://"); i >= 0 {
		u = u[i+3:]
	}
	if i := strings.IndexAny(u, "/\\?#"); i >= 0 {
		u = u[:i]
	}
	return u
}

// hostHasDot reports a host that may have a dot as the API reads it: ".", any
// "%" (the API decodes the host, so "%2e" or "%E3%80%82" can be a dot), or a
// non-ASCII character, since the API maps Unicode dots to ".".
func hostHasDot(host string) bool {
	if strings.ContainsAny(host, ".%") {
		return true
	}
	for i := 0; i < len(host); i++ {
		if host[i] >= 0x80 {
			return true
		}
	}
	return false
}

// jsSpace is JavaScript's \s, the whitespace the API's check uses; unlike
// unicode.IsSpace it leaves out U+0085.
func jsSpace(r rune) bool {
	switch r {
	case '\t', '\n', '\v', '\f', '\r', ' ', 0x00a0, 0x1680, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000, 0xfeff:
		return true
	}
	return r >= 0x2000 && r <= 0x200a
}
