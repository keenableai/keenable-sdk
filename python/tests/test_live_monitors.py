import asyncio
import json

import httpx

from keenable import AsyncKeenable, Keenable, LiveSearch

MONITOR = {
    "id": "m",
    "name": "new plants",
    "search": {
        "query": "new plants",
        "objective": None,
        "exclude_domains": None,
        "moderation": "moderate",
    },
    "status": "active",
    "schedule": {"interval": "6h"},
    "webhook": {
        "url": "https://example.com/hook",
        "events": ["monitor.delivered"],
        "secret": "whsec_x",
    },
    "max_results": None,
    "min_importance": "notable",
    "last_delivery_at": None,
    "next_delivery_at": "2026-12-07T08:00:00Z",
    "created_at": "2026-12-07T02:00:00Z",
    "updated_at": "2026-12-07T02:00:00Z",
}


def test_delivery_and_idempotent_create():
    calls = []

    def handle(req):
        calls.append(req)
        if req.method == "POST":
            return httpx.Response(201, json=MONITOR)
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "11",
                        "delivered_at": "2026-12-01T00:00:00Z",
                        "results": [
                            {
                                "id": "h",
                                "url": "https://example.com",
                                "title": "Plant",
                                "snippet": "A plant",
                                "matched_at": "2026-12-01T00:00:00Z",
                                "importance": "major",
                            }
                        ],
                        "truncated": False,
                        "next_cursor": None,
                        "next_url": None,
                        "reason": None,
                        "webhook_status": "sent",
                        "webhook_status_code": 200,
                    }
                ],
                "has_more": False,
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        client = Keenable(api_key="test", client=hc)
        monitor = client.monitors.create(
            LiveSearch(query="new plants", exclude_domains=["x.com"]),
            schedule={"interval": "6h"},
            webhook={
                "url": "https://example.com/hook",
                "headers": {"Authorization": "Bearer k"},
            },
            max_results=None,
            min_importance="notable",
        )
        assert monitor.id == "m" and monitor.search.query == "new plants"
        assert monitor.max_results is None and monitor.min_importance == "notable"
        assert monitor.schedule.interval == "6h"
        assert monitor.webhook.secret == "whsec_x"
        assert (
            calls[0].headers["Idempotency-Key"] and calls[0].url.path == "/v2/monitors"
        )
        assert json.loads(calls[0].content) == {
            "search": {"query": "new plants", "exclude_domains": ["x.com"]},
            "schedule": {"interval": "6h"},
            "webhook": {
                "url": "https://example.com/hook",
                "headers": {"Authorization": "Bearer k"},
            },
            "max_results": None,
            "min_importance": "notable",
        }
        delivery = client.monitors.deliveries("m", after="10").data[0]
        assert delivery.results[0].importance == "major"
        assert delivery.results[0].snippet == "A plant"
        assert delivery.webhook_status == "sent" and delivery.reason is None
        assert calls[1].url.params["after"] == "10"


def test_update_sends_nulls_and_bulk_selectors():
    calls = []

    def handle(req):
        calls.append(req)
        return httpx.Response(200, json=MONITOR)

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        client = Keenable(api_key="test", client=hc)
        client.monitors.update(
            "m", schedule="live", search={"query": "plants"}, max_results=5
        )
        assert calls[0].method == "PATCH" and calls[0].url.path == "/v2/monitors/m"
        assert json.loads(calls[0].content) == {
            "schedule": "live",
            "search": {"query": "plants"},
            "max_results": 5,
        }
        client.monitors.update_many({"ids": ["m"]}, {"status": "paused"})
        client.monitors.delete_many({"ids": ["m"]})
        assert [(req.method, req.url.path) for req in calls[1:]] == [
            ("PATCH", "/v2/monitors"),
            ("DELETE", "/v2/monitors"),
        ]
        assert json.loads(calls[1].content) == {
            "ids": ["m"],
            "set": {"status": "paused"},
        }
        assert json.loads(calls[2].content) == {"ids": ["m"]}


def test_async_restore():
    async def run():
        def handle(req):
            assert req.method == "POST" and req.url.path == "/v2/monitors/m/restore"
            return httpx.Response(200, json=MONITOR)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as hc:
            assert (
                await AsyncKeenable(api_key="test", client=hc).monitors.restore("m")
            ).id == "m"

    asyncio.run(run())


def test_bulk_create_and_delivery_cursor():
    def handle(request):
        if request.method == "POST":
            assert request.headers["Idempotency-Key"] == "batch-1"
            assert json.loads(request.content) == {
                "monitors": [{"search": {"query": "plants"}}]
            }
            return httpx.Response(201, json={"data": [MONITOR]})
        assert request.url.path == "/v2/monitors/m/deliveries/11"
        assert request.url.params["cursor"] == "11.50"
        return httpx.Response(200, json={"results": [], "next_cursor": None})

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        assert (
            monitors.create_many(
                [{"search": {"query": "plants"}}], idempotency_key="batch-1"
            )[0].id
            == "m"
        )
        assert monitors.delivery_page("m", "11", "11.50")["next_cursor"] is None


def test_live_search_encodes_mapping_and_empty_exclusions():
    from collections import UserDict

    from keenable.live_monitors import _body, _monitor

    assert _body({"search": UserDict(query="topic")}) == {"search": {"query": "topic"}}
    assert _body({"search": LiveSearch("topic", exclude_domains=[])}) == {
        "search": {"query": "topic", "exclude_domains": []}
    }
    assert _monitor(dict(MONITOR, request_id="body-id")).request_id == "body-id"


def test_deleted_monitor_keeps_its_deletion_timestamp():
    timestamp = "2026-12-09T18:01:20Z"
    deleted = {
        **MONITOR,
        "status": "deleted",
        "deleted_at": timestamp,
        "schedule": "live",
    }

    def handle(req):
        assert req.method == "DELETE"
        return httpx.Response(200, json=deleted)

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitor = Keenable(api_key="test", client=hc).monitors.delete("m")
        assert monitor.status == "deleted"
        assert monitor.deleted_at == timestamp
        assert monitor.schedule == "live"
