package keenable_test

import (
	"context"
	"errors"
	"fmt"
	"log"

	"github.com/keenableai/keenable-sdk/go"
)

func ExampleNew_keyless() {
	// A pointer to an empty string forces keyless even when KEENABLE_API_KEY is set.
	// A Go literal cannot be addressed, so the string lives in a variable.
	empty := ""
	client, err := keenable.New(&keenable.Options{APIKey: &empty})
	if err != nil {
		log.Fatal(err)
	}
	defer client.Close()
	fmt.Println(client.Keyless())
	// Output:
	// true
}

func ExampleInvalidRequestError() {
	empty := ""
	_, err := keenable.New(&keenable.Options{BaseURL: &empty})
	fmt.Println(err)
	var sdk keenable.Error
	if errors.As(err, &sdk) {
		fmt.Println(sdk.SDKCode())
	}
	// Output:
	// baseURL must be an https:// URL with a host, got "" (invalid_request)
	// invalid_request
}

func ExampleClient_Search_domainFilters() {
	client, err := keenable.New(nil)
	if err != nil {
		log.Fatal(err)
	}
	defer client.Close()

	results, err := client.Search(context.Background(), "security council resolution on sudan", &keenable.SearchOptions{
		ExcludeDomains: []string{"pinterest.com", "quora.com"},
	})
	var api *keenable.APIError
	if errors.As(err, &api) && api.APICode == "invalid_parameter" {
		log.Fatalf("bad %s entry %q: %s", api.Param, api.Value, api.Reason)
	}
	if errors.As(err, &api) {
		log.Fatal(api.Body)
	}
	if err != nil {
		log.Fatal(err)
	}
	for _, result := range results.Results {
		fmt.Println(result.URL)
	}
}

func ExampleToolErrorResult() {
	// In an agent loop, send this back as the tool message when RunToolCall fails.
	_, err := keenable.RunToolCall(context.Background(), nil, "keenable_search", `{"query":"q"}`)
	fmt.Println(keenable.ToolErrorResult(err))
	// Output:
	// {"error":"invalid_request","message":"RunToolCall needs a client. Call keenable.New and pass that client.","retryable":false}
}
