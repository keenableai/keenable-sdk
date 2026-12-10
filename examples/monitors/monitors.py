"""Create a Live Monitor and read its deliveries after a saved delivery ID.

LAST_DELIVERY_ID is the id of the last delivery you handled, such as dlv_123.
The monitor delivers every 10 minutes; pass schedule="live" to get each result
as soon as it is found.
"""

import os

from keenable import Keenable

with Keenable() as client:
    monitor_id = os.getenv("MONITOR_ID")
    after = os.getenv("LAST_DELIVERY_ID")
    if after and not monitor_id:
        raise SystemExit("Set MONITOR_ID to the monitor that produced LAST_DELIVERY_ID")
    if not monitor_id:
        monitor = client.monitors.create(
            search={"query": "Funding rounds for AI infrastructure startups"},
            min_importance="notable",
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
                rest = client.monitors.delivery_page(monitor_id, delivery.id, cursor)
                for item in rest.results:
                    print(item.title, item.url)
                cursor = rest.next_cursor
            after = delivery.id
        if not page.has_more:
            break
