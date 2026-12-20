"""Fields and options added for fetch status/warnings, search media, billing
variants, monitor activity and the keyless monthly budget 429."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from keenable import (
    AsyncKeenable,
    Keenable,
    KeenableInvalidRequestError,
    KeenableRateLimitError,
)
from keenable import client as client_module
from keenable.live_monitors import _ListOptions

MONITOR: dict[str, Any] = {"id": "mon_1", "search": {"query": "q"}}
DAYS = [
    {
        "date": "2026-12-18",
        "deliveries": 3,
        "results": 5,
        "spend": {"amount": 0.012, "amount_decimal": "0.012", "currency": "usd"},
    },
    {"date": "2026-12-19", "deliveries": 0, "results": 0, "spend": {"amount": 0}},
    {"deliveries": 1},
]


def _client(handler: Any, api_key: str | None = None) -> tuple[Keenable, list[Any]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return Keenable(
        api_key,
        client=httpx.Client(transport=httpx.MockTransport(record)),
        max_retries=0,
    ), seen


def _json(body: Any, status: int = 200) -> Any:
    return lambda request: httpx.Response(status, json=body)


def test_page_status_warnings_and_acquired_at() -> None:
    body = {
        "status": "partial",
        "results": [
            {
                "url": "https://a.com/",
                "title": "A",
                "content": "x",
                "status": "ok",
                "acquired_at": "2026-12-01T10:00:00Z",
                "warnings": [
                    {
                        "code": "prompt_input_truncated",
                        "path": "/content/prompt",
                        "message": "Only the start was read.",
                    },
                    "junk",
                ],
            },
            {
                "url": "https://b.com/",
                "status": "invalid_url",
                "error": {"status": 400, "code": "invalid_url", "error": "bad"},
            },
        ],
    }
    keenable, _ = _client(_json(body))
    response = keenable.fetch(["https://a.com/", "https://b.com/"])
    assert response.status == "partial"
    page, failed = response.results
    assert page.status == "ok"
    assert page.acquired_at == "2026-12-01T10:00:00Z"
    assert [(w.code, w.path) for w in page.warnings] == [
        ("prompt_input_truncated", "/content/prompt")
    ]
    assert failed.status == "invalid_url"
    assert failed.warnings == []
    assert failed.acquired_at is None


def test_fetch_without_the_new_fields() -> None:
    keenable, _ = _client(_json({"results": [{"url": "https://a.com/"}]}))
    response = keenable.fetch("https://a.com/")
    assert response.status is None
    assert response.results[0].status is None
    assert response.results[0].warnings == []


def test_a_batch_does_not_send_refused_urls_and_returns_them_in_place() -> None:
    keenable, seen = _client(
        _json({"results": [{"url": "https://example.com", "status": "ok"}]})
    )
    urls = ["http://127.0.0.1/", "https://example.com", "example.org"]
    response = keenable.fetch(urls)
    assert json.loads(seen[0].content)["urls"] == ["https://example.com"]
    assert [(p.url, p.status) for p in response.results] == [
        ("http://127.0.0.1/", "invalid_url"),
        ("https://example.com", "ok"),
        ("example.org", "invalid_url"),
    ]
    private, scheme = response.results[0].error, response.results[2].error
    assert private is not None and scheme is not None
    assert (private.status, private.code, private.type) == (
        403,
        "private_url_not_allowed",
        "permission_error",
    )
    assert (scheme.status, scheme.code, scheme.type) == (
        400,
        "invalid_parameter",
        "invalid_request_error",
    )
    assert private.retryable is False and private.message
    assert response.results[0].id is None
    assert response.status == "partial"


@pytest.mark.parametrize(
    "urls",
    [
        "http://127.0.0.1/",
        ["http://127.0.0.1/", "ftp://x.com/", "example.org"],
    ],
)
def test_fetch_raises_when_every_url_is_refused(urls: Any) -> None:
    keenable, seen = _client(_json({"results": []}))
    with pytest.raises(KeenableInvalidRequestError):
        keenable.fetch(urls)
    assert seen == []


def test_a_non_string_url_still_raises_in_a_batch() -> None:
    keenable, seen = _client(_json({"results": []}))
    with pytest.raises(KeenableInvalidRequestError):
        keenable.fetch(["https://example.com", 5])  # type: ignore[list-item]
    assert seen == []


def test_search_max_images_and_media() -> None:
    body = {
        "query": "q",
        "results": [
            {
                "title": "t",
                "url": "https://e.com",
                "snippet": "s",
                "image": "https://e.com/og.png",
                "favicon": "",
                "images": [{"url": "https://e.com/1.png", "alt": "one"}, "junk"],
            },
            {"title": "u", "url": "https://f.com", "snippet": "s", "image": None},
        ],
    }
    keenable, seen = _client(_json(body))
    response = keenable.search("q", max_images=3)
    assert json.loads(seen[0].content) == {"query": "q", "max_images": 3}
    first, second = response.results
    assert first.image == "https://e.com/og.png"
    assert first.favicon is None
    assert first.images == [{"url": "https://e.com/1.png", "alt": "one"}]
    assert (second.image, second.favicon, second.images) == (None, None, None)

    keenable.search("q", max_images=0)
    assert json.loads(seen[1].content) == {"query": "q", "max_images": 0}
    keenable.search("q")
    assert "max_images" not in json.loads(seen[2].content)


def test_billing_variants_skip_malformed_entries() -> None:
    price = {"amount": 0.0004, "amount_decimal": "0.0004", "currency": "usd"}
    body = {
        "prices": [
            {
                "sku": "search.pro",
                "unit": "search",
                "unit_price": price,
                "variants": [
                    {
                        "snippets": False,
                        "data_policy": "standard",
                        "unit_price": price,
                        "source": "contract",
                    },
                    {
                        "snippets": True,
                        "data_policy": "zdr",
                        "unit_price": price,
                        "source": "list",
                    },
                    {"snippets": "yes", "data_policy": "zdr", "unit_price": price},
                    {"snippets": True, "unit_price": price, "source": "list"},
                    {"snippets": True, "data_policy": "zdr", "source": "list"},
                    "junk",
                ],
            },
            {"sku": "fetch.live", "unit": "page", "unit_price": price},
            {"sku": "x", "unit": "page", "unit_price": price, "variants": {}},
        ]
    }
    keenable, _ = _client(_json(body))
    search, fetch, odd = keenable.billing().prices
    assert [(v.snippets, v.data_policy, v.source) for v in search.variants] == [
        (False, "standard", "contract"),
        (True, "zdr", "list"),
    ]
    assert search.variants[0].unit_price.amount_decimal == "0.0004"
    assert fetch.variants == [] and odd.variants == []


def test_activity_on_list_and_get() -> None:
    list_body = {
        "data": [MONITOR],
        "has_more": False,
        "next_cursor": None,
        "activity": {
            "active": 2,
            "empty": 4,
            "with_matches": 6,
            "by_importance": {"regular": 3, "major": 1, "bad": "x"},
        },
        "page_activity": {
            "mon_1": {"deliveries_7d": 10, "last_matches": 2, "days": DAYS},
            "mon_2": {"deliveries_7d": 0, "last_matches": None},
            "mon_3": "junk",
        },
    }
    keenable, seen = _client(_json(list_body), "k")
    page = keenable.monitors.list(activity=True)
    assert seen[0].url.params["activity"] == "true"
    assert page.activity is not None
    assert (page.activity.active, page.activity.empty) == (2, 4)
    assert page.activity.by_importance == {"regular": 3, "major": 1}
    assert page.activity.days == []
    assert set(page.page_activity) == {"mon_1", "mon_2"}
    one = page.page_activity["mon_1"]
    assert one.deliveries_7d == 10 and one.last_matches == 2
    assert [d.date for d in one.days] == ["2026-12-18", "2026-12-19"]
    assert one.days[0].spend is not None
    assert one.days[0].spend.amount_decimal == "0.012"
    older = page.page_activity["mon_2"]
    assert older.last_matches is None and older.days == []

    keenable.monitors.list()
    keenable.monitors.list(activity=False)
    assert "activity" not in seen[1].url.params
    assert "activity" not in seen[2].url.params


def test_list_all_refuses_activity_before_a_request() -> None:
    assert "activity" not in _ListOptions.__annotations__
    keenable, seen = _client(_json({"data": [MONITOR], "has_more": False}), "k")
    with pytest.raises(TypeError, match="activity"):
        keenable.monitors.list_all(activity=True)  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="activity"):
        keenable.monitors.list_all(activity=False)  # type: ignore[call-arg]
    assert seen == []
    assert [m.id for m in keenable.monitors.list_all()] == ["mon_1"]
    assert "activity" not in seen[0].url.params


async def test_async_list_all_refuses_activity_before_a_request() -> None:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [MONITOR], "has_more": False})

    async with AsyncKeenable(
        "k", client=httpx.AsyncClient(transport=httpx.MockTransport(record))
    ) as keenable:
        with pytest.raises(TypeError, match="activity"):
            keenable.monitors.list_all(activity=True)  # type: ignore[call-arg]
        assert seen == []
        assert [m.id async for m in keenable.monitors.list_all()] == ["mon_1"]
    assert "activity" not in seen[0].url.params


def test_get_activity_and_list_without_it() -> None:
    body = MONITOR | {
        "activity": {
            "active": 1,
            "empty": 0,
            "with_matches": 2,
            "by_importance": {},
            "days": DAYS,
        }
    }
    keenable, seen = _client(_json(body), "k")
    monitor = keenable.monitors.get("mon_1", activity=True)
    assert seen[0].url.params["activity"] == "true"
    assert monitor.activity is not None
    assert monitor.activity.with_matches == 2
    assert len(monitor.activity.days) == 2
    assert keenable.monitors.get("mon_1").activity is not None
    assert "activity" not in seen[1].url.params

    bare, _ = _client(_json(MONITOR), "k")
    assert bare.monitors.get("mon_1").activity is None
    assert bare.monitors.get("mon_1").activity is None


async def test_async_activity() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("mon_1"):
            return httpx.Response(200, json=MONITOR)
        return httpx.Response(
            200,
            json={
                "data": [MONITOR],
                "has_more": False,
                "next_cursor": None,
                "page_activity": {"mon_1": {"deliveries_7d": 1, "last_matches": 0}},
            },
        )

    keenable = AsyncKeenable(
        "k", client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    page = await keenable.monitors.list(activity=True)
    assert page.page_activity["mon_1"].last_matches == 0
    assert page.activity is None
    await keenable.monitors.get("mon_1", activity=True)
    assert [r.url.params["activity"] for r in seen] == ["true", "true"]


def test_keyless_monthly_budget_exhausted_raises_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []
    monkeypatch.setattr(client_module.time, "sleep", waits.append)
    body = {
        "code": "keyless_monthly_budget_exhausted",
        "type": "rate_limit_error",
        "message": "The keyless budget for this address is used up.",
        "retryable": True,
        "retry_after_seconds": 259200,
    }
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(429, json=body, headers={"Retry-After": "259200"})

    keenable = Keenable(
        client=httpx.Client(transport=httpx.MockTransport(handler)), max_retries=3
    )
    with pytest.raises(KeenableRateLimitError) as info:
        keenable.search("q")
    assert info.value.code == "keyless_monthly_budget_exhausted"
    assert info.value.retry_after_seconds == 259200
    assert info.value.limit is None
    assert len(seen) == 1 and waits == []

    with pytest.raises(KeenableRateLimitError):
        keenable.fetch("https://example.com")
    assert len(seen) == 2 and waits == []


def test_search_images_keep_only_entries_with_a_url() -> None:
    from keenable.models import SearchResult

    result = SearchResult._from_json(
        {
            "title": "t",
            "url": "https://e.com/",
            "images": [
                {"alt": "cover"},
                {"url": "https://e.com/c.png"},
                {"url": " "},
                3,
            ],
        }
    )
    assert result.images == [{"url": "https://e.com/c.png", "alt": None}]
