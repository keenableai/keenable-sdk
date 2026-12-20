import asyncio
import json
import sys
import typing

import httpx
import pytest

from keenable import AsyncKeenable, Keenable, KeenableAPIError, LiveSearch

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
                        "id": "dlv_11",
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
        delivery = client.monitors.deliveries("m", after="dlv_10").data[0]
        assert delivery.results[0].importance == "major"
        assert delivery.results[0].snippet == "A plant"
        assert delivery.webhook_status == "sent" and delivery.reason is None
        assert calls[1].url.params["after"] == "dlv_10"
        assert delivery.id == "dlv_11" and delivery.usage is None


def test_update_sends_live_nulls_and_bulk_selectors():
    calls = []

    def handle(req):
        calls.append(req)
        if req.url.path == "/v2/monitors" and req.method == "PATCH":
            return httpx.Response(
                200, json={"affected": ["m"], "not_found": [], "secrets": []}
            )
        if req.url.path == "/v2/monitors" and req.method == "DELETE":
            return httpx.Response(
                200, json={"affected": ["m"], "not_found": [], "data": [MONITOR]}
            )
        return httpx.Response(200, json=MONITOR)

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        client = Keenable(api_key="test", client=hc)
        client.monitors.update(
            "m",
            schedule="live",
            search={"query": "plants"},
            max_results=None,
            snippet_max_length=None,
        )
        assert calls[0].method == "PATCH" and calls[0].url.path == "/v2/monitors/m"
        assert json.loads(calls[0].content) == {
            "schedule": "live",
            "search": {"query": "plants"},
            "max_results": None,
            "snippet_max_length": None,
        }
        updated = client.monitors.update_many({"ids": ["m"]}, {"status": "paused"})
        assert updated.affected == ["m"] and updated.secrets == []
        deleted = client.monitors.delete_many({"ids": ["m"]})
        assert deleted.affected == ["m"] and deleted.data[0].id == "m"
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
        assert request.url.path == "/v2/monitors/m/deliveries/dlv_11"
        assert request.url.params["cursor"] == "dlv_11.50"
        return httpx.Response(
            200,
            json={
                "results": [{"id": "r", "url": "https://example.com"}],
                "next_cursor": "dlv_11.100",
                "next_url": "https://api.keenable.ai/v2/monitors/m/deliveries/dlv_11"
                "?cursor=dlv_11.100",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        assert (
            monitors.create_many(
                [{"search": {"query": "plants"}}], idempotency_key="batch-1"
            )[0].id
            == "m"
        )
        page = monitors.delivery_page("m", "dlv_11", "dlv_11.50")
        assert page.results[0].url == "https://example.com"
        assert page.next_cursor == "dlv_11.100"
        assert page.next_url is not None and page.next_url.endswith("dlv_11.100")


def test_live_search_encodes_mapping_and_empty_exclusions():
    from collections import UserDict

    from keenable.live_monitors import _body, _monitor

    assert _body({"search": UserDict(query="topic")}) == {"search": {"query": "topic"}}
    assert _body({"search": LiveSearch("topic", exclude_domains=[])}) == {
        "search": {"query": "topic", "exclude_domains": []}
    }
    assert _monitor(dict(MONITOR, request_id="body-id")).request_id == "body-id"


DELETED = dict(
    MONITOR,
    status="deleted",
    schedule={"cron": "0 9 * * 1-5", "timezone": "UTC"},
    deleted_at="2026-12-08T00:00:00Z",
    restorable_until="2027-01-07T00:00:00Z",
    next_delivery_at=None,
)


def test_live_schedule_snippet_length_and_create_default():
    calls = []

    def handle(req):
        calls.append(req)
        return httpx.Response(
            201, json=dict(MONITOR, schedule="live", snippet_max_length=500)
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        client = Keenable(api_key="test", client=hc)
        monitor = client.monitors.create(
            {"query": "plants"}, schedule="live", snippet_max_length=500
        )
        assert monitor.schedule == "live" and monitor.snippet_max_length == 500
        assert json.loads(calls[0].content) == {
            "search": {"query": "plants"},
            "schedule": "live",
            "snippet_max_length": 500,
        }
        client.monitors.create({"query": "plants"})
        assert "schedule" not in json.loads(calls[1].content)


def test_schedule_decoding():
    from keenable.live_monitors import Schedule, _monitor

    assert _monitor(dict(MONITOR, schedule="live")).schedule == "live"
    assert _monitor(MONITOR).schedule == Schedule(interval="6h")
    cron = _monitor(DELETED).schedule
    assert cron == Schedule(cron="0 9 * * 1-5", timezone="UTC")
    assert _monitor(dict(MONITOR, schedule=None)).schedule is None
    assert _monitor(MONITOR).snippet_max_length is None


def test_delete_returns_deleted_monitor_and_bulk_delete_data():
    def handle(req):
        if req.url.path == "/v2/monitors/m":
            return httpx.Response(200, json=DELETED)
        return httpx.Response(
            200, json={"affected": ["m"], "not_found": [], "data": [DELETED]}
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        deleted = monitors.delete("m")
        assert deleted.status == "deleted"
        assert deleted.deleted_at == "2026-12-08T00:00:00Z"
        assert deleted.restorable_until == "2027-01-07T00:00:00Z"
        assert deleted.next_delivery_at is None
        result = monitors.delete_many({"ids": ["m"]})
        assert result.affected == ["m"] and result.not_found == []
        assert result.data[0].status == "deleted"
        assert result.data[0].deleted_at == "2026-12-08T00:00:00Z"


def test_bulk_update_result_and_async_delete_many():
    async def run():
        def handle(req):
            if req.method == "PATCH":
                return httpx.Response(
                    200,
                    json={
                        "affected": ["m"],
                        "not_found": [],
                        "secrets": [{"id": "m", "webhook": {"secret": "whsec_y"}}],
                    },
                )
            return httpx.Response(
                200, json={"affected": ["m"], "not_found": [], "data": [DELETED]}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as hc:
            monitors = AsyncKeenable(api_key="test", client=hc).monitors
            updated = await monitors.update_many(
                {"ids": ["m"]}, {"min_importance": "major", "schedule": "live"}
            )
            assert updated.affected == ["m"]
            assert updated.secrets[0]["webhook"]["secret"] == "whsec_y"
            deleted = await monitors.delete_many({"ids": ["m"]})
            assert deleted.data[0].restorable_until == "2027-01-07T00:00:00Z"

    asyncio.run(run())


def test_delivery_usage():
    from keenable.live_monitors import _delivery

    delivery = _delivery(
        {
            "id": "dlv_7",
            "delivered_at": "2026-12-01T00:00:00Z",
            "results": [],
            "usage": {
                "items": [
                    {
                        "sku": "monitors.delivery",
                        "quantity": 1,
                        "price": {
                            "amount": 0.002,
                            "amount_decimal": "0.002",
                            "currency": "usd",
                        },
                    }
                ],
                "total": {
                    "amount": 0.002,
                    "amount_decimal": "0.002",
                    "currency": "usd",
                },
            },
        }
    )
    assert delivery.usage is not None
    assert delivery.usage.items[0].sku == "monitors.delivery"
    assert delivery.usage.items[0].price.amount_decimal == "0.002"
    assert delivery.usage.total.currency == "usd"


def test_deleted_monitor_keeps_its_deletion_timestamp_and_partial_search():
    timestamp = "2026-12-09T18:01:20Z"
    deleted = {
        **MONITOR,
        "status": "deleted",
        "deleted_at": timestamp,
        "schedule": "live",
    }
    calls = []

    def handle(req):
        calls.append(req)
        return httpx.Response(200, json=deleted if req.method == "DELETE" else MONITOR)

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        monitors.update("m", search={"objective": "deals"})
        assert json.loads(calls[0].content) == {"search": {"objective": "deals"}}
        monitor = monitors.delete("m")
        assert monitor.status == "deleted"
        assert monitor.deleted_at == timestamp
        assert monitor.schedule == "live"


@pytest.mark.parametrize(
    "body",
    [
        {"next_cursor": None, "next_url": None},
        {"results": None, "next_cursor": None},
        {"results": {"id": "r"}},
    ],
)
def test_delivery_page_refuses_missing_results(body):
    def handle(req):
        return httpx.Response(200, json=body, headers={"X-Request-Id": "req-1"})

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        with pytest.raises(KeenableAPIError) as err:
            monitors.delivery_page("m", "dlv_11", "dlv_11.50")
        assert err.value.request_id == "req-1"


def test_delivery_page_accepts_empty_results():
    def handle(req):
        return httpx.Response(200, json={"results": [], "next_cursor": None})

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        page = Keenable(api_key="test", client=hc).monitors.delivery_page(
            "m", "dlv_11", "dlv_11.50"
        )
        assert page.results == [] and page.next_cursor is None


@pytest.mark.parametrize(
    "method, body",
    [
        ("PATCH", {"not_found": [], "secrets": []}),
        ("PATCH", {"affected": None, "not_found": []}),
        ("PATCH", {"affected": ["m"]}),
        ("PATCH", {"affected": ["m"], "not_found": [], "secrets": {}}),
        ("DELETE", {"not_found": [], "data": []}),
        ("DELETE", {"affected": ["m"], "not_found": None}),
        ("DELETE", {"affected": [1], "not_found": []}),
        ("DELETE", {"affected": ["m"], "not_found": [], "data": {}}),
    ],
)
def test_bulk_results_refuse_missing_arrays(method, body):
    def handle(req):
        return httpx.Response(200, json=body)

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        with pytest.raises(KeenableAPIError):
            if method == "PATCH":
                monitors.update_many({"ids": ["m"]}, {"status": "paused"})
            else:
                monitors.delete_many({"ids": ["m"]})


def test_malformed_bulk_update_error_leaves_out_the_body():
    secret = "whsec_c2lnbmluZy1zZWNyZXQ="

    def handle(req):
        return httpx.Response(
            200,
            json={"affected": ["m"], "secrets": [{"id": "m", "secret": secret}]},
            headers={"X-Request-Id": "req-1"},
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        with pytest.raises(KeenableAPIError) as err:
            monitors.update_many({"ids": ["m"]}, {"status": "paused"})
    text = str(err.value) + repr(err.value) + repr(err.value.args)
    assert secret not in text and "c2lnbmluZy1zZWNyZXQ" not in text
    assert "not_found must be a list of IDs" in str(err.value)
    assert err.value.request_id == "req-1"


@pytest.mark.parametrize(
    "body",
    [{"has_more": True}, {"data": None, "has_more": True}, {"data": {"id": "dlv_1"}}],
)
def test_deliveries_refuse_a_page_without_a_data_list(body):
    def handle(req):
        return httpx.Response(200, json=body, headers={"X-Request-Id": "req-1"})

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        with pytest.raises(KeenableAPIError) as err:
            monitors.deliveries("m")
    assert err.value.request_id == "req-1"
    assert "data must be a list" in str(err.value)


def test_deliveries_accept_an_empty_page():
    def handle(req):
        return httpx.Response(200, json={"data": [], "has_more": False})

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        page = Keenable(api_key="test", client=hc).monitors.deliveries("m")
    assert page.data == [] and page.has_more is False


def test_deliveries_send_order_and_before():
    calls = []

    def handle(req):
        calls.append(req)
        return httpx.Response(200, json={"data": [], "has_more": False})

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        monitors.deliveries("m", order="desc", before="dlv_42", limit=5)
        monitors.deliveries("m")
        monitors.deliveries("m", order="desc", before="")
    assert dict(calls[2].url.params) == {"order": "desc", "before": ""}
    assert dict(calls[0].url.params) == {
        "order": "desc",
        "before": "dlv_42",
        "limit": "5",
    }
    assert calls[0].url.path == "/v2/monitors/m/deliveries"
    assert dict(calls[1].url.params) == {}


def test_async_deliveries_send_order_and_before():
    calls = []

    async def run():
        def handle(req):
            calls.append(req)
            return httpx.Response(200, json={"data": [], "has_more": False})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as hc:
            monitors = AsyncKeenable(api_key="test", client=hc).monitors
            await monitors.deliveries("m", order="asc", after="dlv_7")
            await monitors.deliveries("m", order="desc", before="dlv_42")
            await monitors.deliveries("m", order="desc", before="")

    asyncio.run(run())
    assert dict(calls[0].url.params) == {"order": "asc", "after": "dlv_7"}
    assert dict(calls[1].url.params) == {"order": "desc", "before": "dlv_42"}
    assert dict(calls[2].url.params) == {"order": "desc", "before": ""}


@pytest.mark.parametrize(
    "body",
    [{"has_more": True}, {"data": None, "has_more": True}, {"data": {"id": "m"}}],
)
def test_list_refuses_a_page_without_a_data_list(body):
    def handle(req):
        return httpx.Response(200, json=body, headers={"X-Request-Id": "req-1"})

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        with pytest.raises(KeenableAPIError) as err:
            monitors.list()
    assert err.value.request_id == "req-1"
    assert "data must be a list" in str(err.value)


def test_list_accepts_an_empty_page():
    def handle(req):
        return httpx.Response(200, json={"data": [], "has_more": False})

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        page = Keenable(api_key="test", client=hc).monitors.list()
    assert page.data == [] and page.has_more is False


def test_async_list_refuses_a_page_without_a_data_list():
    async def run():
        def handle(req):
            return httpx.Response(200, json={"data": None, "has_more": True})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as hc:
            monitors = AsyncKeenable(api_key="test", client=hc).monitors
            with pytest.raises(KeenableAPIError):
                await monitors.list()

    asyncio.run(run())


def test_async_deliveries_refuse_a_page_without_a_data_list():
    async def run():
        def handle(req):
            return httpx.Response(200, json={"data": None, "has_more": True})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as hc:
            monitors = AsyncKeenable(api_key="test", client=hc).monitors
            with pytest.raises(KeenableAPIError):
                await monitors.deliveries("m")

    asyncio.run(run())


def test_async_delivery_page_refuses_missing_results():
    async def run():
        def handle(req):
            return httpx.Response(200, json={"next_cursor": None})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as hc:
            monitors = AsyncKeenable(api_key="test", client=hc).monitors
            with pytest.raises(KeenableAPIError):
                await monitors.delivery_page("m", "dlv_11", "dlv_11.50")

    asyncio.run(run())


@pytest.mark.skipif(
    sys.version_info < (3, 10), reason="X | None annotations need Python 3.10"
)
def test_type_hints_resolve_at_runtime():
    from keenable.live_monitors import (
        AsyncMonitors,
        MonitorChanges,
        MonitorFields,
        Monitors,
        Unpack,
    )

    for cls in (Monitors, AsyncMonitors):
        create = typing.get_type_hints(cls.create, include_extras=True)
        update = typing.get_type_hints(cls.update, include_extras=True)
        assert create["fields"] == Unpack[MonitorFields]
        assert update["fields"] == Unpack[MonitorChanges]


def _bad(body, status=200, headers=None):
    def handle(req):
        return httpx.Response(status, json=body, headers=headers or {})

    return httpx.Client(transport=httpx.MockTransport(handle))


@pytest.mark.parametrize("method", ["update_many", "delete_many"])
def test_malformed_bulk_write_says_the_change_may_have_been_applied(method):
    with _bad({"affected": ["m"]}) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        with pytest.raises(KeenableAPIError) as err:
            if method == "update_many":
                monitors.update_many({"ids": ["m"]}, {"status": "paused"})
            else:
                monitors.delete_many({"ids": ["m"]})
    text = str(err.value)
    assert "may have been applied" in text and "Retry the request" not in text


def test_malformed_read_says_to_retry():
    with _bad({"data": None}) as hc, pytest.raises(KeenableAPIError) as err:
        Keenable(api_key="test", client=hc).monitors.list()
    assert "Retry the request" in str(err.value)


@pytest.mark.parametrize("method", ["deliveries", "list"])
@pytest.mark.parametrize("row", [None, "dlv_1", 3, ["dlv_1"]])
def test_v2_pages_refuse_a_row_that_is_not_an_object(method, row):
    body = {"data": [row], "has_more": True}
    with _bad(body, headers={"X-Request-Id": "req-1"}) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        with pytest.raises(KeenableAPIError) as err:
            if method == "deliveries":
                monitors.deliveries("m")
            else:
                monitors.list()
    assert err.value.request_id == "req-1"
    assert "each entry of data must be an object" in str(err.value)


@pytest.mark.parametrize(
    "headers, want",
    [({}, "req-body"), ({"X-Request-Id": "req-header"}, "req-body")],
)
def test_malformed_page_takes_the_body_request_id_first(headers, want):
    body = {"request_id": "req-body", "data": None}
    with _bad(body, headers=headers) as hc, pytest.raises(KeenableAPIError) as err:
        Keenable(api_key="test", client=hc).monitors.deliveries("m")
    assert err.value.request_id == want


def test_malformed_page_falls_back_to_the_header_request_id():
    body = {"request_id": "  ", "data": None}
    headers = {"X-Request-Id": "h"}
    with _bad(body, headers=headers) as hc, pytest.raises(KeenableAPIError) as err:
        Keenable(api_key="test", client=hc).monitors.deliveries("m")
    assert err.value.request_id == "h"


def test_malformed_page_keeps_the_response_status():
    with _bad({"status": "pending"}, status=202) as hc:
        monitors = Keenable(api_key="test", client=hc).monitors
        with pytest.raises(KeenableAPIError) as err:
            monitors.deliveries("m")
        assert err.value.status_code == 202
        with pytest.raises(KeenableAPIError) as err:
            monitors.delete_many({"ids": ["m"]})
        assert err.value.status_code == 202


def test_async_malformed_page_keeps_the_response_status():
    async def run():
        def handle(req):
            return httpx.Response(202, json={"request_id": "r", "data": [None]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as hc:
            monitors = AsyncKeenable(api_key="test", client=hc).monitors
            with pytest.raises(KeenableAPIError) as err:
                await monitors.deliveries("m")
            assert err.value.status_code == 202 and err.value.request_id == "r"

    asyncio.run(run())
