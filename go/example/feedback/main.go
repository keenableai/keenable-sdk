// Command feedback rates a search, and its first result, with the ID
// it returned.
//
//	go run ./example/feedback
package main

import (
	"context"
	"fmt"
	"log"

	"github.com/keenableai/keenable-sdk/go"
)

func main() {
	client, err := keenable.New(nil) // or set KEENABLE_API_KEY
	if err != nil {
		log.Fatal(err)
	}
	defer client.Close()
	ctx := context.Background()

	results, err := client.Search(ctx, "rust async runtimes", nil)
	if err != nil {
		log.Fatal(err)
	}
	rating := keenable.FeedbackNegative
	opts := &keenable.FeedbackOptions{Comment: "No results for a common topic."}
	if len(results.Results) > 0 {
		rating = keenable.FeedbackPositive
		opts = &keenable.FeedbackOptions{
			Results: []keenable.FeedbackResultLabel{{ID: results.Results[0].ID, Rating: keenable.FeedbackPositive}},
		}
	}
	id, err := client.Feedback(ctx,
		keenable.FeedbackTarget{Type: keenable.FeedbackTargetSearch, ID: results.ID}, rating, opts)
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println(id)
}
