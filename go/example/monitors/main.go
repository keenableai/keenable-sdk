// Command monitors creates two Live Monitors, one delivering every 10 minutes
// and one live, reads the first one's deliveries, and shows a webhook handler
// that verifies deliveries.
//
//	KEENABLE_API_KEY=keen_... go run ./example/monitors
package main

import (
	"context"
	"fmt"
	"io"
	"log"
	"net/http"

	"github.com/keenableai/keenable-sdk/go"
)

func main() {
	client, err := keenable.New(nil)
	if err != nil {
		log.Fatal(err)
	}
	defer client.Close()
	ctx := context.Background()

	funding, err := client.Monitors.Create(ctx, &keenable.LiveCreateParams{
		Search:        keenable.LiveSearch{Query: "Funding rounds for AI infrastructure startups"},
		MinImportance: "notable",
		Metadata:      map[string]string{"team": "research"},
	})
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println("created", funding.ID, "delivering every 10 minutes")

	breaches, err := client.Monitors.Create(ctx, &keenable.LiveCreateParams{
		Search:   keenable.LiveSearch{Query: "Data breaches and zero-day exploits"},
		Schedule: keenable.ScheduleLive(),
	})
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println("created", breaches.ID, "live:", breaches.Schedule.IsLive())

	after := ""
	for {
		page, err := client.Monitors.Deliveries(ctx, funding.ID, &keenable.LiveDeliveryParams{After: after})
		if err != nil {
			log.Fatal(err)
		}
		for _, d := range page.Data {
			for _, r := range d.Results {
				fmt.Println(r.Importance, r.Title, r.URL)
			}
			for cursor := d.NextCursor; cursor != nil; {
				rest, err := client.Monitors.DeliveryPage(ctx, funding.ID, d.ID, *cursor, nil)
				if err != nil {
					log.Fatal(err)
				}
				for _, r := range rest.Results {
					fmt.Println(r.Importance, r.Title, r.URL)
				}
				cursor = rest.NextCursor
			}
			after = d.ID
		}
		if !page.HasMore {
			break
		}
	}

	for _, id := range []string{funding.ID, breaches.ID} {
		if _, err := client.Monitors.Delete(ctx, id, nil); err != nil {
			log.Fatal(err)
		}
	}
}

// webhookHandler verifies each delivery before acting on it.
func webhookHandler(secret string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		body, err := io.ReadAll(r.Body)
		if err != nil {
			http.Error(w, "unreadable body", http.StatusBadRequest)
			return
		}
		event, err := keenable.VerifyWebhook(body, r.Header, secret, nil)
		if err != nil {
			http.Error(w, "bad signature", http.StatusBadRequest)
			return
		}
		if event.Type == "monitor.delivered" && event.Data.Delivery != nil {
			for _, r := range event.Data.Delivery.Results {
				fmt.Println("new result:", r.URL)
			}
		}
		if event.Data.LiveMonitor != nil {
			fmt.Println(event.Type, event.Data.LiveMonitor.Status)
		}
	}
}
