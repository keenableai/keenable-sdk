"""Create a topic subscription and read deliveries after a saved delivery ID."""
import os

from keenable import Keenable

with Keenable() as client:
    monitor_id = os.getenv("MONITOR_ID")
    after = os.getenv("LAST_DELIVERY_ID")
    if after and not monitor_id:
        raise SystemExit("Set MONITOR_ID to the monitor that produced LAST_DELIVERY_ID")
    if not monitor_id:
        monitor = client.monitors.create(
            search={"query": "New open-weights LLM releases"},
            min_importance="notable",
            schedule={"interval": "6h"},
        )
        monitor_id = monitor.id
        print("Created", monitor_id)
    while True:
        page = client.monitors.deliveries(monitor_id, after=after)
        for delivery in page.data:
            for result in delivery.results:
                print(result.title, result.url)
            cursor = delivery.next_cursor
            while cursor:
                continuation = client.monitors.delivery_page(monitor_id, delivery.id, cursor)
                for item in continuation["results"]:
                    print(item.get("title"), item["url"])
                cursor = continuation.get("next_cursor")
            after = delivery.id
        if not page.has_more:
            break
