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
	// AllowURL is asked about each URL a keenable_fetch call names, before
	// anything is sent. Return false to refuse it: a refused URL is not
	// fetched and comes back to the model as a failed block with code
	// url_not_allowed. Use it to keep a model that has private data in context
	// from sending that data out in a URL. Nil allows every URL.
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
// keenable_fetch call, it returns an [InvalidRequestError] and sends nothing.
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
		query, err := requireString(args["query"], "keenable_search needs a 'query'. Pass a JSON object with a query string.")
		if err != nil {
			return "", err
		}
		searchOpts, err := toolSearchOptions(args)
		if err != nil {
			return "", err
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
		refused := make([]bool, len(urls))
		send := make([]string, 0, len(urls))
		for i, u := range urls {
			if opts.AllowURL != nil && !opts.AllowURL(u) {
				refused[i] = true
				continue
			}
			send = append(send, u)
		}
		if len(send) == 0 {
			return "", &InvalidRequestError{msg: "keenable_fetch: the host's URL policy does not allow any of these URLs."}
		}
		resp, err := client.FetchWithOptions(ctx, send, fetchOpts)
		if err != nil {
			return "", err
		}
		pages := make([]*Page, len(urls))
		next := 0
		for i := range urls {
			if refused[i] {
				continue
			}
			if next < len(resp.Results) {
				pages[i] = &resp.Results[next]
			}
			next++
		}
		return pagesContext(urls, refused, pages, fetchOpts.MaxChars)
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

func requireString(v any, message string) (string, error) {
	s, ok := v.(string)
	if !ok || strings.TrimSpace(s) == "" {
		return "", &InvalidRequestError{msg: message}
	}
	return s, nil
}

// toolFetchURLs reads urls: 1 to 20 non-blank strings.
func toolFetchURLs(args map[string]any) ([]string, error) {
	raw := args["urls"]
	bad := &InvalidRequestError{msg: "keenable_fetch needs 'urls': a list of 1 to 20 URLs."}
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
		s, err := requireString(v, bad.msg)
		if err != nil {
			return nil, err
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
			return nil, &InvalidRequestError{msg: fmt.Sprintf("max_chars must be a positive integer, got %v.", v)}
		}
		opts.MaxChars = int(v)
	} else if !toolUnset(args["max_chars"]) {
		return nil, &InvalidRequestError{msg: "max_chars must be a positive integer. Pass a JSON number."}
	}
	if s, ok := args["prompt"].(string); ok {
		opts.Prompt = s
	} else if !toolUnset(args["prompt"]) {
		return nil, &InvalidRequestError{msg: "prompt must be a string."}
	}
	if v, ok := toolNumber(args["max_age_hours"]); ok {
		opts.MaxAgeHours = &v
	} else if !toolUnset(args["max_age_hours"]) {
		return nil, &InvalidRequestError{msg: "max_age_hours must be a number of hours. Pass a JSON number."}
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

// pageError is a failed page's error, with the API's message as Body.
func pageError(e *FetchError) *APIError {
	return &APIError{
		StatusCode: e.Status, Body: e.Message, APICode: e.Code, Type: e.Type, Title: e.Error,
		Fix: e.Fix, Retryable: e.Retryable, msg: cmp.Or(e.Message, e.Error),
	}
}

// pagesContext renders each page as a numbered, citable block and a failed or
// refused URL as an error block; it fails only when no URL could be read.
// pages[i] is nil for a refused URL, or one the API sent no result for.
func pagesContext(urls []string, refused []bool, pages []*Page, maxChars int) (string, error) {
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
			return "", pageError(firstErr)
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

// toolError is the JSON [ToolErrorResult] writes, in the spec's key order.
type toolError struct {
	Error             string   `json:"error"`
	Message           string   `json:"message"`
	Status            int      `json:"status,omitempty"`
	Retryable         *bool    `json:"retryable,omitempty"`
	RetryAfterSeconds *float64 `json:"retry_after_seconds,omitempty"`
	Fix               string   `json:"fix,omitempty"`
	RequestID         string   `json:"request_id,omitempty"`
}

// ToolErrorResult renders an error from [RunToolCall] as the tool result to
// send back to the model: a JSON object with "error" (a stable code),
// "message", and, when set, "status", "retryable", "retry_after_seconds",
// "fix" and "request_id". The model can then retry, change its arguments or
// try another source.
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
		retryable := isRetryable(err)
		r = toolError{
			Error:     cmp.Or(api.APICode, api.Type, CodeAPI),
			Message:   cmp.Or(strings.TrimSpace(api.Body), api.Title, api.msg, api.Error()),
			Status:    api.StatusCode,
			Retryable: &retryable,
			Fix:       api.Fix,
			RequestID: api.RequestID,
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
