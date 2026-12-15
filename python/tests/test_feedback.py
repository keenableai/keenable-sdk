"""feedback() and the response id agents pass to it."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from keenable import (
    AsyncKeenable,
    FeedbackResultLabel,
    FeedbackTarget,
    Keenable,
    KeenableAuthError,
    KeenableInvalidRequestError,
)

Handler = Callable[[httpx.Request], httpx.Response]
SEARCH_ID = "0193d0aa-5b21-7c3e-9f10-aa11bb22cc33"


def _client(
    handler: Handler, api_key: str | None = None
) -> tuple[Keenable, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = Keenable(
        api_key,
        client=httpx.Client(transport=httpx.MockTransport(record)),
        max_retries=0,
    )
    return client, seen


def _accepted(_: httpx.Request) -> httpx.Response:
    return httpx.Response(202, json={"id": "fb_0123456789abcdef0123456789abcdef"})


def test_feedback_posts_the_body_and_returns_the_id() -> None:
    client, seen = _client(_accepted, api_key="sk-test")
    target: FeedbackTarget = {"type": "search", "id": SEARCH_ID}
    labels: list[FeedbackResultLabel] = [
        {"id": f"{SEARCH_ID}.1", "rating": "negative"},
        {"id": f"{SEARCH_ID}.3", "rating": "positive"},
    ]
    fid = client.feedback(
        target, "negative", results=labels, comment="#1 is from 2025."
    )
    assert fid == "fb_0123456789abcdef0123456789abcdef"
    assert len(seen) == 1
    request = seen[0]
    assert (request.method, request.url.path) == ("POST", "/v1/feedback")
    assert request.headers["X-API-Key"] == "sk-test"
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.content) == {
        "target": {"type": "search", "id": SEARCH_ID},
        "rating": "negative",
        "results": [
            {"id": f"{SEARCH_ID}.1", "rating": "negative"},
            {"id": f"{SEARCH_ID}.3", "rating": "positive"},
        ],
        "comment": "#1 is from 2025.",
    }


def test_feedback_leaves_unset_fields_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)
    client, seen = _client(_accepted)
    client.feedback({"type": "session", "id": "run-42"}, "positive")
    client.feedback(
        {"type": "session", "id": "run-42"}, "positive", results=[], comment=""
    )
    for request in seen:
        # Keyless feedback has no /public variant.
        assert request.url.path == "/v1/feedback"
        assert "X-API-Key" not in request.headers
        assert json.loads(request.content) == {
            "target": {"type": "session", "id": "run-42"},
            "rating": "positive",
        }


def test_feedback_sends_values_it_does_not_know() -> None:
    client, seen = _client(_accepted, api_key="sk-test")
    client.feedback(
        {"type": "bookmark", "id": "bk_1"},
        "mixed",
        results=[{"id": "bk_1.2", "rating": "neutral"}],
    )
    assert json.loads(seen[0].content) == {
        "target": {"type": "bookmark", "id": "bk_1"},
        "rating": "mixed",
        "results": [{"id": "bk_1.2", "rating": "neutral"}],
    }


def test_feedback_without_an_id_in_the_body_returns_empty() -> None:
    client, _ = _client(lambda _: httpx.Response(202, json={"id": 7}), api_key="k")
    assert client.feedback({"type": "monitor", "id": "mon_1"}, "positive") == ""


@pytest.mark.parametrize(
    ("target", "results"),
    [
        ("search", None),
        ({"type": "search", "id": SEARCH_ID}, "1:-"),
        (
            {"type": "search", "id": SEARCH_ID},
            {"id": f"{SEARCH_ID}.1", "rating": "negative"},
        ),
        (
            {"type": "search", "id": SEARCH_ID},
            [{"id": float("nan"), "rating": "x"}],
        ),
    ],
)
def test_feedback_refuses_bad_arguments_before_sending(
    target: object, results: object
) -> None:
    client, seen = _client(_accepted, api_key="k")
    with pytest.raises(KeenableInvalidRequestError):
        client.feedback(target, "negative", results=results)
    assert seen == []


def test_feedback_retries_a_503_and_raises_the_zdr_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("keenable.client.time.sleep", lambda _: None)
    replies = iter(
        [
            httpx.Response(
                503,
                json={"error": {"code": "feedback_unavailable"}, "retryable": True},
                headers={"Retry-After": "1"},
            ),
            _accepted(httpx.Request("POST", "https://api.keenable.ai/v1/feedback")),
        ]
    )
    client, seen = _client(lambda _: next(replies), api_key="k")
    assert client.feedback(
        {"type": "fetch", "id": SEARCH_ID}, "positive", max_retries=1
    )
    assert len(seen) == 2

    zdr, _ = _client(
        lambda _: httpx.Response(
            403,
            json={
                "error": "This organization does not store content.",
                "code": "feedback_zdr_unsupported",
                "type": "permission_error",
            },
        ),
        api_key="k",
    )
    with pytest.raises(KeenableAuthError) as raised:
        zdr.feedback({"type": "search", "id": SEARCH_ID}, "negative")
    assert raised.value.code == "feedback_zdr_unsupported"


async def test_async_feedback_matches_sync() -> None:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _accepted(request)

    client = AsyncKeenable(
        "k",
        client=httpx.AsyncClient(transport=httpx.MockTransport(record)),
        max_retries=0,
    )
    fid = await client.feedback(
        {"type": "delivery", "id": "dlv_9"},
        "negative",
        results=[{"id": "res_12", "rating": "negative"}],
    )
    assert fid.startswith("fb_")
    assert seen[0].url.path == "/v1/feedback"
    assert json.loads(seen[0].content)["results"] == [
        {"id": "res_12", "rating": "negative"}
    ]


def test_search_and_fetch_carry_the_id_to_rate() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/v1/search"):
            return httpx.Response(
                200, json={"query": "q", "results": [], "id": SEARCH_ID}
            )
        return httpx.Response(
            200, json={"results": []}, headers={"X-Request-Id": "fetch-id"}
        )

    client, _ = _client(handler, api_key="k")
    assert client.search("q").id == SEARCH_ID
    assert client.fetch("https://example.com/").id == "fetch-id"


def test_each_search_result_and_fetched_page_has_an_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/v1/search"):
            return httpx.Response(
                200,
                json={
                    "id": SEARCH_ID,
                    "results": [
                        {"id": f"{SEARCH_ID}.1", "title": "a"},
                        "skipped",
                        {"title": "c"},
                        {"id": "  ", "title": "d"},
                    ],
                },
            )
        return httpx.Response(
            200,
            json={"results": [{"content": "a"}, {"id": "own", "content": "b"}]},
            headers={"X-Request-Id": "fetch-id"},
        )

    client, _ = _client(handler, api_key="k")
    assert [r.id for r in client.search("q")] == [
        f"{SEARCH_ID}.1",
        f"{SEARCH_ID}.3",
        f"{SEARCH_ID}.4",
    ]
    pages = client.fetch(["https://a.example/", "https://b.example/"]).results
    assert [p.id for p in pages] == ["fetch-id.1", "own"]


def test_results_have_no_id_when_the_response_has_none() -> None:
    client, _ = _client(
        lambda r: httpx.Response(200, json={"results": [{"title": "a"}]}),
        api_key="k",
    )
    assert client.search("q").results[0].id is None
    assert client.fetch("https://a.example/").results[0].id is None
