"""Create a topic subscription and read deliveries after a saved delivery ID."""
import os

from keenable import Keenable

with Keenable() as client:
    monitor = client.monitors.create(
        query="New open-weights LLM releases", importance="notable", schedule={"every": "6h"},
    )
    print("Created", monitor.id)
    after = os.getenv("LAST_DELIVERY_ID")
    while True:
        page = client.monitors.deliveries(monitor.id, after=after)
        for delivery in page.data:
            for match in delivery.matches:
                print(match.title, match.url)
            after = delivery.id
        if not page.has_more:
            break
