"""Type-checked by mypy in CI, never run: how a caller's code sees the SDK types."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from decimal import Decimal

if sys.version_info >= (3, 11):
    from typing import assert_type
else:
    from typing_extensions import assert_type

from keenable import (
    DeliveryList,
    JSONValue,
    Keenable,
    ListPage,
    LiveDelivery,
    LiveMonitor,
    LiveMonitorList,
    MonitorList,
    Page,
)


def batches_need_no_exact_list_type(client: Keenable) -> None:
    batch: list[dict[str, str]] = [{"name": "plants"}]
    client.monitors.create_many([{"search": {"query": "plants"}}])
    client.monitors.create_many(batch)
    typed: list[Mapping[str, object]] = [{"search": {"query": "plants"}}]
    client.monitors.create_many(typed)


def pages_keep_their_item_type(client: Keenable) -> None:
    assert_type(client.monitors.list(), LiveMonitorList)
    page: ListPage[LiveMonitor] = client.monitors.list()
    print(page)
    assert_type(client.monitors.deliveries("m"), ListPage[LiveDelivery])
    newest = client.monitors.deliveries("m", order="desc", before="dlv_9")
    assert_type(newest, ListPage[LiveDelivery])
    client.monitors.deliveries("m", order="newest")  # type: ignore[arg-type]
    assert_type(client.monitors_v1.list(), MonitorList)
    assert_type(client.monitors_v1.deliveries("m"), DeliveryList)


def nested_json_narrows(page: Page) -> Decimal | None:
    usage = page.usage or {}
    cost: JSONValue = usage.get("cost")
    if isinstance(cost, dict):
        amount = cost.get("amount_decimal")
        if isinstance(amount, str):
            return Decimal(amount)
    return None
