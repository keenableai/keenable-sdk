// Command objective passes the goal behind a search as Objective and keeps the
// query short.
//
//	go run ./example/objective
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

	results, err := client.Search(context.Background(), "vercel pro seat price", &keenable.SearchOptions{
		Objective: "I am comparing hosting costs for a 5-person team; " +
			"need the current per-seat price, not older blog posts.",
	})
	if err != nil {
		log.Fatal(err)
	}
	for _, r := range results.Results {
		fmt.Printf("%s\n  %s\n", r.URL, r.Title)
	}
}
