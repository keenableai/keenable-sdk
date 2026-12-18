"""feedback()."""

from __future__ import annotations

import json
from collections import UserList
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
SEARCH_ID = "srh_pawn-sip-vector-sad-agua-bower-low-kou"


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
    return httpx.Response(
        202, json={"id": "fbk_lake-mint-oval-rose-tide-pulp-fern-dusk"}
    )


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
    assert fid == "fbk_lake-mint-oval-rose-tide-pulp-fern-dusk"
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
        ({"type": "search", "id": SEARCH_ID}, 1),
        ({"type": "search", "id": SEARCH_ID}, {f"{SEARCH_ID}.1"}),
        ({"type": "search", "id": SEARCH_ID}, iter([])),
    ],
)
def test_feedback_refuses_bad_arguments_before_sending(
    target: object, results: object
) -> None:
    client, seen = _client(_accepted, api_key="k")
    with pytest.raises(KeenableInvalidRequestError):
        client.feedback(target, "negative", results=results)
    assert seen == []


def test_feedback_refusals_name_the_argument() -> None:
    client, seen = _client(_accepted, api_key="k")
    target = {"type": "search", "id": SEARCH_ID}
    with pytest.raises(KeenableInvalidRequestError) as no_target:
        client.feedback("search", "negative")  # type: ignore[arg-type]
    assert no_target.value.code == "invalid_request"
    assert no_target.value.param == "target"
    with pytest.raises(KeenableInvalidRequestError) as no_list:
        client.feedback(target, "negative", results="1:-")  # type: ignore[arg-type]
    assert no_list.value.param == "results"
    with pytest.raises(KeenableInvalidRequestError) as no_label:
        client.feedback(target, "negative", results=["1:-"])  # type: ignore[list-item]
    assert no_label.value.param == "results"
    assert seen == []


def test_feedback_takes_any_sequence_of_results() -> None:
    client, seen = _client(_accepted, api_key="k")
    label: FeedbackResultLabel = {"id": f"{SEARCH_ID}.1", "rating": "negative"}
    client.feedback(
        {"type": "search", "id": SEARCH_ID}, "negative", results=UserList([label])
    )
    assert json.loads(seen.pop().content)["results"] == [dict(label)]
    client.feedback({"type": "search", "id": SEARCH_ID}, "negative", results=(label,))
    client.feedback({"type": "search", "id": SEARCH_ID}, "negative", results=())
    assert json.loads(seen[0].content)["results"] == [dict(label)]
    assert "results" not in json.loads(seen[1].content)


def test_feedback_sends_only_the_wire_fields() -> None:
    client, seen = _client(_accepted, api_key="k")
    monitor = {"type": "monitor", "id": "mon_1", "webhook": {"secret": "never-sent"}}
    label = {"id": "mon_1.1", "rating": "negative", "title": "T"}
    client.feedback(monitor, "negative", results=[label])
    assert json.loads(seen[0].content) == {
        "target": {"type": "monitor", "id": "mon_1"},
        "rating": "negative",
        "results": [{"id": "mon_1.1", "rating": "negative"}],
    }


async def test_a_comment_utf8_cannot_encode_is_refused_before_sending() -> None:
    client, seen = _client(_accepted, api_key="k")
    with pytest.raises(KeenableInvalidRequestError):
        client.feedback({"type": "session", "id": "s"}, "negative", comment="\ud800")
    async_seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        async_seen.append(request)
        return _accepted(request)

    async_client = AsyncKeenable(
        "k",
        client=httpx.AsyncClient(transport=httpx.MockTransport(record)),
        max_retries=0,
    )
    with pytest.raises(KeenableInvalidRequestError):
        await async_client.feedback(
            {"type": "session", "id": "s"}, "negative", comment="\ud800"
        )
    assert seen == [] and async_seen == []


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
    assert fid.startswith("fbk_")
    assert seen[0].url.path == "/v1/feedback"
    assert json.loads(seen[0].content)["results"] == [
        {"id": "res_12", "rating": "negative"}
    ]
