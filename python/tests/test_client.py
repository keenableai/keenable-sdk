"""Unit tests for the Keenable client, run against a mock transport."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from itertools import repeat
from typing import Any

import httpx
import pytest

from keenable import (
    ANTHROPIC_TOOLS,
    GEMINI_TOOLS,
    TOOLS,
    AsyncKeenable,
    Keenable,
    KeenableAPIError,
    KeenableAuthError,
    KeenableInvalidRequestError,
    KeenableRateLimitError,
    KeenableTimeoutError,
    SearchWarning,
    SpendLimitInfo,
    arun_tool_call,
    run_tool_call,
    tool_error_result,
)

SEARCH_BODY: dict[str, Any] = {
    "query": "wafer scale engine",
    "mode": "pro",
    "results": [
        {
            "title": "How Cerebras works",
            "url": "https://cerebras.ai/chip",
            "description": "",
            "snippet": "The WSE keeps the whole model\nin on-chip memory.",
            "published_at": "2026-05-31T23:57:19Z",
            "acquired_at": "2026-07-24T01:32:23Z",
        },
        {
            "title": "MoE guide",
            "url": "https://cerebras.ai/blog/moe-guide-scale",
            "snippet": "Mixture-of-experts routing at scale.",
        },
    ],
}

PAGE_BODY: dict[str, Any] = {
    "url": "https://example.com/",
    "title": "Example Domain",
    "content": "# Example Domain\n\nThis domain is for use in examples.",
    "description": "",
}
FETCH_BODY: dict[str, Any] = {"results": [PAGE_BODY]}

Handler = Any
Seen = list[httpx.Request]


def _recording(handler: Handler, seen: Seen) -> Handler:
    """Wrap a response handler so every request it serves is logged."""

    def _record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return _record


def _client(
    handler: Handler,
    api_key: str | None = None,
    client_source: str = "Keenable SDK",
) -> tuple[Keenable, Seen]:
    """A Keenable client wired to a mock transport, plus the request log."""
    seen: Seen = []
    transport = httpx.MockTransport(_recording(handler, seen))
    client = Keenable(
        api_key,
        client_source=client_source,
        client=httpx.Client(transport=transport),
        max_retries=0,
    )
    return client, seen


def _aclient(
    handler: Handler, api_key: str | None = None
) -> tuple[AsyncKeenable, Seen]:
    """The async sibling of :func:`_client`, sharing its request log shape."""
    seen: Seen = []
    transport = httpx.MockTransport(_recording(handler, seen))
    return AsyncKeenable(
        api_key, client=httpx.AsyncClient(transport=transport), max_retries=0
    ), seen


def _ok(body: dict[str, Any], status: int = 200) -> Handler:
    return lambda request: httpx.Response(status, json=body)


def _routed(request: httpx.Request) -> httpx.Response:
    """Serve whichever endpoint was asked for."""
    if request.url.path.startswith("/v1/search"):
        return httpx.Response(200, json=SEARCH_BODY)
    return httpx.Response(200, json=FETCH_BODY)


def test_search_parses_results_and_prefers_snippet() -> None:
    keenable, _ = _client(_ok(SEARCH_BODY))
    response = keenable.search("wafer scale engine")

    assert len(response) == 2
    assert response[0].title == "How Cerebras works"
    assert response[0].snippet.startswith("The WSE")
    # An API that still sends the empty description: only raw carries it.
    assert not hasattr(response[0], "description")
    assert response[0].raw["description"] == ""
    assert response[0].published_at == "2026-05-31T23:57:19Z"


def test_search_sends_filters_and_no_mode_when_unset() -> None:
    keenable, seen = _client(_ok(SEARCH_BODY))
    keenable.search(
        "wafer scale engine", site="cerebras.ai", published_after="2026-01-01"
    )

    # No mode is sent, so the organization's default search mode applies.
    payload = json.loads(seen[0].content)
    assert payload == {
        "query": "wafer scale engine",
        "site": "cerebras.ai",
        "published_after": "2026-01-01",
    }


async def test_async_search_sends_mode_only_when_set() -> None:
    keenable, seen = _aclient(_routed)
    async with keenable:
        await keenable.search("q")
        await keenable.search("q", mode="pro")
    assert json.loads(seen[0].content) == {"query": "q"}
    assert json.loads(seen[1].content) == {"query": "q", "mode": "pro"}


def test_search_sends_max_results_and_query_time() -> None:
    keenable, seen = _client(_ok(SEARCH_BODY))
    keenable.search("un security council", max_results=25, query_time="2026-05-01")

    payload = json.loads(seen[0].content)
    assert payload["max_results"] == 25
    assert payload["query_time"] == "2026-05-01"


def test_search_sends_objective_and_leaves_it_out_when_unset() -> None:
    keenable, seen = _client(_ok(SEARCH_BODY))
    keenable.search("q", objective="Find the 2024 CBP count for NAICS 812112.")
    keenable.search("q", objective="")
    keenable.search("q")

    sent = [json.loads(request.content) for request in seen]
    assert sent[0]["objective"] == "Find the 2024 CBP count for NAICS 812112."
    assert "objective" not in sent[1]
    assert "objective" not in sent[2]


def test_tool_schema_offers_objective() -> None:
    from keenable import TOOLS

    search = next(t for t in TOOLS if t["function"]["name"] == "keenable_search")
    properties = search["function"]["parameters"]["properties"]
    assert properties["objective"]["type"] == "string"
    # Canonical agent-facing description, shared with the MCP tool and docs.
    assert properties["objective"]["description"] == (
        "Strongly encouraged: always fill this in. Write 2-3 natural "
        "sentences, with no field labels and no line breaks, that cover: the "
        "facts, figures, dates or names a useful page would state (only ones "
        "you actually know; never guess); task context the query does not "
        "state (who, where, when, eligibility, date window); which kinds of "
        "sources count or must be excluded; what is already established from "
        "earlier steps; and what is still unknown. Do not paste the "
        "conversation. At most 1,000 characters."
    )


@pytest.mark.parametrize(
    "make",
    [
        lambda: (d for d in ["un.org", "who.int"]),
        lambda: {"un.org"},
        lambda: {"un.org": 1, "who.int": 2}.keys(),
    ],
    ids=["generator", "set", "dict_keys"],
)
def test_search_sends_any_iterable_as_an_array(make: Any) -> None:
    keenable, seen = _client(_ok(SEARCH_BODY))
    expected = list(make())
    keenable.search("q", exclude_domains=make())

    payload = json.loads(seen[0].content)
    assert payload["exclude_domains"] == expected


def test_search_sends_a_mapping_unchanged() -> None:
    keenable, seen = _client(_ok(SEARCH_BODY))
    keenable.search("q", exclude_domains={"un.org": True})

    payload = json.loads(seen[0].content)
    assert payload["exclude_domains"] == {"un.org": True}


class _ArrayLike:
    """Iterable, but ambiguous as a truth value or in ``==``, like numpy."""

    def __init__(self, items: list[str]) -> None:
        self._items = items

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __eq__(self, other: object) -> bool:
        raise ValueError("ambiguous")

    def __bool__(self) -> bool:
        raise ValueError("ambiguous")


def test_search_and_tool_call_accept_an_array_like() -> None:
    keenable, seen = _client(_routed)
    keenable.search("q", exclude_domains=_ArrayLike(["un.org"]))
    run_tool_call(
        keenable,
        "keenable_search",
        {"query": "q", "exclude_domains": _ArrayLike(["who.int"])},
    )

    direct, tool = (json.loads(r.content) for r in seen)
    assert direct["exclude_domains"] == ["un.org"]
    assert tool["exclude_domains"] == ["who.int"]


@pytest.mark.parametrize(
    "value",
    [[float("nan")], [object()], [b"x.com"], b"x.com", bytearray(b"x.com")],
    ids=["nan", "object", "bytes-entry", "bytes", "bytearray"],
)
def test_an_unencodable_domain_list_is_an_invalid_request(value: Any) -> None:
    keenable, seen = _client(_routed)
    with pytest.raises(KeenableInvalidRequestError, match="could not encode") as direct:
        keenable.search("q", exclude_domains=value)
    assert direct.value.param == "exclude_domains"
    with pytest.raises(KeenableInvalidRequestError, match="could not encode") as tool:
        run_tool_call(
            keenable, "keenable_search", {"query": "q", "exclude_domains": value}
        )
    assert tool.value.param == "exclude_domains"
    assert seen == []


async def test_async_an_unencodable_domain_list_is_an_invalid_request() -> None:
    keenable, seen = _aclient(_routed)
    async with keenable:
        with pytest.raises(KeenableInvalidRequestError):
            await arun_tool_call(
                keenable, "keenable_search", {"query": "q", "exclude_domains": [b"x"]}
            )
    assert seen == []


@pytest.mark.parametrize("value", [True, False, 1, ["strict"], {"level": "strict"}])
def test_a_tool_call_rejects_a_moderation_that_is_not_a_string(value: Any) -> None:
    keenable, seen = _client(_routed)
    with pytest.raises(
        KeenableInvalidRequestError, match='moderation must be "moderate" or "strict"'
    ):
        run_tool_call(keenable, "keenable_search", {"query": "q", "moderation": value})
    assert seen == []


def test_search_raw_keeps_the_filter_warning() -> None:
    body = {**SEARCH_BODY, "warning": "3 results were removed by your domain filter"}
    keenable, _ = _client(_ok(body))
    response = keenable.search("q", exclude_domains=["spam.com"])

    assert response.raw["warning"] == "3 results were removed by your domain filter"
    assert response.raw["results"] == SEARCH_BODY["results"]


async def test_async_search_raw_keeps_the_filter_warning() -> None:
    body = {**SEARCH_BODY, "warning": "3 results were removed by your domain filter"}
    keenable, _ = _aclient(_ok(body))
    async with keenable:
        response = await keenable.search("q", exclude_domains=["spam.com"])

    assert response.raw["warning"] == "3 results were removed by your domain filter"


def test_keyless_client_uses_public_endpoint_and_identifies_itself() -> None:
    keenable, seen = _client(_ok(SEARCH_BODY))
    keenable.search("hello")

    assert keenable.keyless is True
    assert seen[0].url.path == "/v1/search/public"
    assert "X-API-Key" not in seen[0].headers
    # The public tier rejects requests without this header.
    assert seen[0].headers["X-Keenable-Title"] == "Keenable SDK"
    assert seen[0].headers["Accept"] == "application/json"


def test_client_source_is_overridable_for_wrapping_integrations() -> None:
    keenable, seen = _client(_ok(SEARCH_BODY), client_source="Acme Agent")
    keenable.search("hello")

    assert seen[0].headers["X-Keenable-Title"] == "Acme Agent"


def test_api_key_switches_to_the_keyed_endpoint() -> None:
    keenable, seen = _client(_ok(SEARCH_BODY), api_key="keen_test")
    keenable.search("hello")

    assert keenable.keyless is False
    assert seen[0].url.path == "/v1/search"
    assert seen[0].headers["X-API-Key"] == "keen_test"


def test_to_context_numbers_results_and_respects_the_budget() -> None:
    keenable, _ = _client(_ok(SEARCH_BODY))
    response = keenable.search("wafer scale engine")

    context = response.to_context()
    assert context.startswith("[1] How Cerebras works (https://cerebras.ai/chip)")
    assert "[2] MoE guide" in context
    # Snippets are raw page text; their newlines would otherwise collide with
    # the blank line that separates one source from the next.
    assert "The WSE keeps the whole model in on-chip memory." in context

    # A budget that only fits the first block drops the second one whole.
    trimmed = response.to_context(max_chars=120)
    assert "[1]" in trimmed
    assert "[2]" not in trimmed
    assert trimmed.endswith("memory.")

    assert response.to_context(max_results=1) == trimmed


def test_to_context_stops_at_the_first_result_that_does_not_fit() -> None:
    """Citation numbers stay contiguous: no [1] followed by [3].

    An oversized middle result ends the block rather than being skipped over,
    because a gap in the numbering breaks the mapping from the model's
    citations back to the results.
    """
    body = {
        "query": "q",
        "results": [
            {"title": "First", "url": "https://example.com/1", "snippet": "short"},
            {"title": "Second", "url": "https://example.com/2", "snippet": "x" * 500},
            {"title": "Third", "url": "https://example.com/3", "snippet": "also short"},
        ],
    }
    keenable, _ = _client(_ok(body))
    context = keenable.search("q").to_context(max_chars=120)

    assert "[1] First" in context
    assert "[2]" not in context
    assert "Third" not in context


def test_cited_reports_the_results_that_were_rendered() -> None:
    keenable, _ = _client(_ok(SEARCH_BODY))
    response = keenable.search("wafer scale engine")

    assert [r.title for r in response.cited()] == ["How Cerebras works", "MoE guide"]
    # Whatever the budget keeps is what to_context numbered, so a caller can
    # print a source list that matches the model's citations.
    assert [r.title for r in response.cited(max_chars=120)] == ["How Cerebras works"]


def test_fetch_posts_the_urls_and_only_the_options_set() -> None:
    keenable, seen = _client(_ok(FETCH_BODY))
    keenable.fetch(
        ["https://example.com"],
        max_chars=500,
        prompt="List the prices",
        schema={"type": "object"},
        links=5,
        images=2,
        max_age_hours=0,
    )
    keenable.fetch("https://example.com", prompt="")

    assert seen[0].method == "POST"
    assert seen[0].url.path == "/v1/fetch/public"
    assert json.loads(seen[0].content) == {
        "urls": ["https://example.com"],
        "content": {
            "max_chars": 500,
            "prompt": "List the prices",
            "schema": {"type": "object"},
            "links": 5,
            "images": 2,
        },
        "retrieval": {"max_age_hours": 0},
    }
    assert json.loads(seen[1].content) == {"urls": ["https://example.com"]}


@pytest.mark.parametrize(
    ("urls", "got"),
    [
        (repeat("https://example.com/"), "got more than 20"),
        (["https://example.com/"] * 137, "got 137"),
        (dict.fromkeys(f"https://e{i}.com/" for i in range(30)).keys(), "got 30"),
    ],
)
async def test_fetch_stops_reading_urls_past_the_limit(urls: Any, got: str) -> None:
    with pytest.raises(KeenableInvalidRequestError, match=got) as raised:
        Keenable(api_key="k").fetch(urls)
    assert raised.value.param == "urls"
    with pytest.raises(KeenableInvalidRequestError, match=got):
        await AsyncKeenable(api_key="k").fetch(urls)


def test_fetch_parses_a_page_and_a_failed_url() -> None:
    failed = {
        "url": "https://e.com/x",
        "error": {"status": 404, "error": "Not found", "code": "page_not_found"},
    }
    keenable, _ = _client(_ok({"results": [PAGE_BODY, failed]}))
    response = keenable.fetch(["https://example.com", "https://e.com/x"])

    page, missing = response.results
    assert page.title == "Example Domain"
    assert page.content.startswith("# Example Domain")
    assert page.error is None
    assert missing.url == "https://e.com/x"
    assert missing.error is not None
    assert (missing.error.status, missing.error.code) == (404, "page_not_found")


def test_fetch_keeps_the_cost_and_balance_in_usage() -> None:
    billed = {
        **PAGE_BODY,
        "usage": {
            "sku": "fetch",
            "amount": 1,
            "credits": 1,
            "paid": True,
            "cost": {"amount": 0.004, "amount_decimal": "0.004", "currency": "usd"},
            "balance": {
                "amount": 47.992,
                "amount_decimal": "47.992",
                "currency": "usd",
            },
        },
    }
    keenable, _ = _client(_ok({"results": [billed]}))
    page = keenable.fetch("https://example.com").results[0]

    assert page.usage is not None
    assert page.usage["cost"] == {
        "amount": 0.004,
        "amount_decimal": "0.004",
        "currency": "usd",
    }
    assert page.usage["balance"] == {
        "amount": 47.992,
        "amount_decimal": "47.992",
        "currency": "usd",
    }


def test_page_to_context_is_citable_like_search_results() -> None:
    keenable, _ = _client(_ok(FETCH_BODY))
    page = keenable.fetch("https://example.com").results[0]

    context = page.to_context()
    assert context.startswith("[1] Example Domain (https://example.com/)")
    assert "This domain is for use in examples." in context
    # One document, so an oversized page is cut rather than dropped entirely.
    assert page.to_context(max_chars=60).startswith("[1] Example Domain")


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8080/admin",
        "http://127.0.0.1/",
        "https://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
        "https://metadata.google.internal/",
        # A trailing dot resolves to the same host without matching it as a
        # string, and IPv4-mapped IPv6 reaches the same address as the bare v4
        # form. Both are ways past a naive blocklist.
        "https://localhost./",
        "https://metadata.google.internal./",
        "https://[::ffff:169.254.169.254]/latest/meta-data/",
        "https://[::ffff:127.0.0.1]/",
        "https://[::ffff:10.0.0.1]/",
    ],
)
def test_fetch_refuses_internal_targets_before_sending(url: str) -> None:
    keenable, seen = _client(_ok(FETCH_BODY))
    with pytest.raises(KeenableInvalidRequestError):
        keenable.fetch(url)
    assert seen == []


def test_empty_query_is_rejected_locally() -> None:
    keenable, seen = _client(_ok(SEARCH_BODY))
    with pytest.raises(KeenableInvalidRequestError):
        keenable.search("   ")
    assert seen == []


def test_rate_limit_and_auth_errors_carry_the_api_message() -> None:
    keenable, _ = _client(_ok({"message": "hourly cap reached"}, status=429))
    with pytest.raises(KeenableRateLimitError) as excinfo:
        keenable.search("q")
    assert excinfo.value.status_code == 429
    assert "hourly cap reached" in str(excinfo.value)

    keenable, _ = _client(_ok({"error": "bad key"}, status=401))
    with pytest.raises(KeenableAuthError):
        keenable.search("q")


def test_bad_base_url_is_rejected() -> None:
    with pytest.raises(KeenableInvalidRequestError):
        Keenable(base_url="ftp://api.keenable.ai")
    with pytest.raises(KeenableInvalidRequestError):
        Keenable(base_url="http://api.keenable.ai")  # plain http off-localhost


def test_run_tool_call_dispatches_search_and_fetch() -> None:
    keenable, seen = _client(_routed)

    searched = run_tool_call(
        keenable, "keenable_search", '{"query": "wafer scale", "site": "cerebras.ai"}'
    )
    assert searched.startswith("[1] How Cerebras works")
    assert json.loads(seen[0].content)["site"] == "cerebras.ai"

    fetched = run_tool_call(
        keenable, "keenable_fetch", {"urls": ["https://example.com"]}
    )
    # Both tools render the same citable shape, so a model can cite either.
    assert fetched.startswith("[1] Example Domain (https://example.com/)")

    with pytest.raises(KeenableInvalidRequestError):
        run_tool_call(keenable, "keenable_search", "not json")
    with pytest.raises(KeenableInvalidRequestError):
        run_tool_call(keenable, "nope", "{}")


def test_a_refused_fetch_tool_target_names_urls() -> None:
    keenable, seen = _client(_routed)
    with pytest.raises(KeenableInvalidRequestError) as direct:
        keenable.fetch(["ftp://example.com"])
    assert direct.value.param == "url"
    with pytest.raises(KeenableInvalidRequestError) as tool:
        run_tool_call(keenable, "keenable_fetch", {"urls": ["ftp://example.com"]})
    assert tool.value.param == "urls"
    assert str(tool.value) == str(direct.value)
    assert seen == []


async def test_async_a_refused_fetch_tool_target_names_urls() -> None:
    keenable, seen = _aclient(_routed)
    async with keenable:
        with pytest.raises(KeenableInvalidRequestError) as tool:
            await arun_tool_call(
                keenable, "keenable_fetch", {"urls": ["ftp://example.com"]}
            )
    assert tool.value.param == "urls"
    assert seen == []


def test_anthropic_tools_are_tools_in_the_messages_shape() -> None:
    assert [
        {
            "name": tool["function"]["name"],
            "description": tool["function"]["description"],
            "input_schema": tool["function"]["parameters"],
        }
        for tool in TOOLS
    ] == ANTHROPIC_TOOLS
    assert [t["name"] for t in ANTHROPIC_TOOLS] == ["keenable_search", "keenable_fetch"]
    assert all(
        set(t) == {"name", "description", "input_schema"} for t in ANTHROPIC_TOOLS
    )
    assert all(t["input_schema"]["type"] == "object" for t in ANTHROPIC_TOOLS)


def test_gemini_tools_are_tools_in_the_interactions_shape() -> None:
    assert [
        {
            "type": "function",
            "name": tool["function"]["name"],
            "description": tool["function"]["description"],
            "parameters": tool["function"]["parameters"],
        }
        for tool in TOOLS
    ] == GEMINI_TOOLS
    assert [t["name"] for t in GEMINI_TOOLS] == ["keenable_search", "keenable_fetch"]
    assert all(
        set(t) == {"type", "name", "description", "parameters"} for t in GEMINI_TOOLS
    )


def test_each_tool_format_has_its_own_schemas() -> None:
    search = TOOLS[0]["function"]["parameters"]
    anthropic = ANTHROPIC_TOOLS[0]["input_schema"]
    gemini = GEMINI_TOOLS[0]["parameters"]
    assert search is not anthropic and search is not gemini and anthropic is not gemini
    assert search["properties"] is not anthropic["properties"]
    assert search["properties"] is not gemini["properties"]
    assert search["required"] is not anthropic["required"]


def test_run_tool_call_takes_anthropic_and_gemini_calls() -> None:
    keenable, seen = _client(_routed)
    # An Anthropic tool_use block's input and a Gemini function_call's
    # arguments are decoded objects, passed as they come.
    tool_use = {"type": "tool_use", "id": "toolu_1", "name": "keenable_search"}
    tool_use["input"] = {"query": "wafer scale", "site": "cerebras.ai"}
    out = run_tool_call(keenable, tool_use["name"], tool_use["input"])
    assert out.startswith("[1] How Cerebras works")
    assert json.loads(seen[0].content)["site"] == "cerebras.ai"

    function_call = {"type": "function_call", "id": "c1", "name": "keenable_fetch"}
    function_call["arguments"] = {"urls": ["https://example.com"]}
    out = run_tool_call(keenable, function_call["name"], function_call["arguments"])
    assert out.startswith("[1] Example Domain (https://example.com/)")


def test_fetch_tool_reads_several_urls_and_keeps_a_failed_one_as_a_block() -> None:
    failed = {"url": "https://e.com/x", "error": {"status": 404, "error": "Not found"}}
    keenable, seen = _client(_ok({"results": [PAGE_BODY, failed]}))
    out = run_tool_call(
        keenable,
        "keenable_fetch",
        {
            "urls": ["https://example.com", "https://e.com/x"],
            "max_chars": 500,
            "prompt": "Who runs it?",
            "max_age_hours": 0,
        },
    )
    assert json.loads(seen[0].content) == {
        "urls": ["https://example.com", "https://e.com/x"],
        "content": {"max_chars": 500, "prompt": "Who runs it?"},
        "retrieval": {"max_age_hours": 0},
    }
    assert out.startswith("[1] Example Domain (https://example.com/)")
    assert out.endswith("\n\n[2] https://e.com/x - failed: Not found (status: 404)")


def test_fetch_tool_raises_the_page_error_with_the_apis_message_as_body() -> None:
    failed = {
        "url": "https://e.com/x",
        "error": {
            "status": 404,
            "error": "Not found",
            "code": "page_not_found",
            "message": "The page returned 404.",
        },
    }
    keenable, _ = _client(_ok({"results": [failed]}))
    with pytest.raises(KeenableAPIError) as info:
        run_tool_call(keenable, "keenable_fetch", {"urls": ["https://e.com/x"]})
    assert info.value.body == "The page returned 404."
    assert json.loads(tool_error_result(info.value))["message"] == (
        "The page returned 404."
    )


def test_fetch_tool_does_not_send_a_url_the_host_refuses() -> None:
    keenable, seen = _client(_ok({"results": [PAGE_BODY]}))
    asked: list[str] = []

    def allow_url(url: str) -> bool:
        asked.append(url)
        return url != "https://secret.example/?token=abc"

    out = run_tool_call(
        keenable,
        "keenable_fetch",
        {"urls": ["https://secret.example/?token=abc", "https://example.com"]},
        allow_url=allow_url,
    )
    assert asked == ["https://secret.example/?token=abc", "https://example.com"]
    assert json.loads(seen[0].content)["urls"] == ["https://example.com"]
    blocks = out.split("\n\n[2] ")
    assert blocks[0] == (
        "[1] https://secret.example/?token=abc - failed: the host's URL policy "
        "does not allow this URL (code: url_not_allowed, retryable: false)"
    )
    assert blocks[1].startswith("Example Domain (https://example.com/)")


def test_fetch_tool_allows_a_url_only_for_exactly_true() -> None:
    keenable, seen = _client(_ok({"results": [PAGE_BODY]}))
    truthy: Any = lambda url: 1  # noqa: E731
    with pytest.raises(KeenableInvalidRequestError):
        run_tool_call(
            keenable,
            "keenable_fetch",
            {"urls": ["https://example.com"]},
            allow_url=truthy,
        )
    assert seen == []


async def test_fetch_tool_reads_its_own_copy_of_the_urls() -> None:
    sent = asyncio.Event()
    release = asyncio.Event()
    seen: Seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        sent.set()
        await release.wait()
        other = {**PAGE_BODY, "url": "https://e.com/x"}
        return httpx.Response(200, json={"results": [PAGE_BODY, other]})

    keenable = AsyncKeenable(
        "keen_test",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )
    urls = ["https://example.com", "https://e.com/x"]
    async with keenable:
        call = asyncio.ensure_future(
            arun_tool_call(
                keenable,
                "keenable_fetch",
                {"urls": urls},
                allow_url=lambda url: True,
            )
        )
        await sent.wait()
        urls.clear()
        release.set()
        out = await call
    assert json.loads(seen[0].content)["urls"] == [
        "https://example.com",
        "https://e.com/x",
    ]
    assert out.startswith("[1] Example Domain")
    assert "\n\n[2] " in out


@pytest.mark.parametrize("tool", ["keenable_search", "keenable_fetch"])
def test_tool_call_takes_the_hosts_transport_settings(tool: str) -> None:
    seen: Seen = []
    keenable = Keenable(
        "keen_test",
        client=httpx.Client(
            transport=httpx.MockTransport(
                _recording(lambda request: httpx.Response(503, json={}), seen)
            )
        ),
        max_retries=3,
    )
    args = {"query": "q"} if tool == "keenable_search" else {"urls": ["https://a.com"]}
    with pytest.raises(KeenableAPIError):
        run_tool_call(
            keenable,
            tool,
            args,
            max_retries=0,
            extra_headers={"X-Trace": "t1"},
            timeout=5,
        )
    assert len(seen) == 1
    assert seen[0].headers["X-Trace"] == "t1"


async def test_async_tool_call_takes_the_hosts_transport_settings() -> None:
    seen: Seen = []
    keenable = AsyncKeenable(
        "keen_test",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                _recording(lambda request: httpx.Response(503, json={}), seen)
            )
        ),
        max_retries=3,
    )
    async with keenable:
        with pytest.raises(KeenableAPIError):
            await arun_tool_call(
                keenable,
                "keenable_fetch",
                {"urls": ["https://a.com"]},
                max_retries=0,
                extra_headers={"X-Trace": "t1"},
            )
    assert len(seen) == 1
    assert seen[0].headers["X-Trace"] == "t1"


def test_tool_call_settings_never_come_from_the_model() -> None:
    keenable, seen = _client(_routed, api_key="keen_test")
    run_tool_call(
        keenable,
        "keenable_search",
        {"query": "q", "extra_headers": {"X-Trace": "m"}, "max_retries": 9},
    )
    assert "X-Trace" not in seen[0].headers


def test_tool_error_result_for_a_timeout() -> None:
    error = KeenableTimeoutError("the Keenable API did not respond within 5 s")
    assert json.loads(tool_error_result(error)) == {
        "error": "timeout",
        "message": "the Keenable API did not respond within 5 s",
        "retryable": True,
    }


def test_tool_error_result_for_an_error_that_is_not_keenables() -> None:
    assert tool_error_result(ValueError("bad value")) == (
        '{"error":"tool_error","message":"bad value"}'
    )
    assert json.loads(tool_error_result(RuntimeError())) == {
        "error": "tool_error",
        "message": "RuntimeError",
    }


@pytest.mark.parametrize(
    ("amount", "rendered"),
    [
        (float("nan"), '{"period":"month"}'),
        (float("inf"), '{"period":"month"}'),
        (-5.0, '{"period":"month"}'),
        (50.0, '{"amount_usd":50,"period":"month"}'),
        (0.5, '{"amount_usd":0.5,"period":"month"}'),
    ],
)
def test_tool_error_result_checks_the_spend_limit_of_a_built_error(
    amount: float, rendered: str
) -> None:
    error = KeenableAPIError(
        "m",
        402,
        code="api_key_spend_limit_reached",
        spend_limit=SpendLimitInfo(amount_usd=amount, period="month"),
    )
    assert f'"spend_limit":{rendered}' in tool_error_result(error)


def test_tool_error_result_keeps_the_key_order_and_unicode() -> None:
    error = KeenableInvalidRequestError("keenable_fetch needs 'urls' – ä")
    assert tool_error_result(error) == (
        '{"error":"invalid_request","message":"keenable_fetch needs \'urls\' – ä",'
        '"retryable":false}'
    )


@pytest.mark.parametrize(
    ("status", "renews_at", "kept"),
    [
        (402, "2027-01-15T00:00:00Z", True),
        (402, "https://pay.example.com", False),
        (402, "2027-02-29T00:00:00Z", False),
        (429, "2027-01-15T00:00:00Z", False),
    ],
)
def test_tool_error_result_checks_renews_at_of_a_built_error(
    status: int, renews_at: str, kept: bool
) -> None:
    text = tool_error_result(KeenableAPIError("m", status, renews_at=renews_at))
    assert json.loads(text).get("renews_at") == (renews_at if kept else None)
    assert (renews_at in text) == kept


@pytest.mark.parametrize("arguments", [123, None, [], b"{}"])
def test_tool_arguments_of_the_wrong_type_stay_inside_the_error_contract(
    arguments: Any,
) -> None:
    """A caller catching KeenableError should never see a raw TypeError."""
    keenable, _ = _client(_routed)
    with pytest.raises(KeenableInvalidRequestError):
        run_tool_call(keenable, "keenable_search", arguments)


def test_tool_call_forwards_only_the_filters_the_schema_offers() -> None:
    keenable, seen = _client(_routed)
    run_tool_call(
        keenable,
        "keenable_search",
        {"query": "q", "site": "cerebras.ai", "acquired_after": "2026-01-01"},
    )

    payload = json.loads(seen[0].content)
    assert payload["site"] == "cerebras.ai"
    # acquired_after is a real client filter but is not in the tool schema, so
    # a model cannot reach past the subset it was offered.
    assert "acquired_after" not in payload


def test_tool_schema_offers_site_and_exclude_domains() -> None:
    search = next(t for t in TOOLS if t["function"]["name"] == "keenable_search")
    props = search["function"]["parameters"]["properties"]
    assert props["exclude_domains"]["type"] == "array"
    assert props["exclude_domains"]["items"] == {"type": "string"}
    assert props["site"]["type"] == "string"


def test_tool_schema_offers_disable_cards_as_a_boolean() -> None:
    search = next(t for t in TOOLS if t["function"]["name"] == "keenable_search")
    props = search["function"]["parameters"]["properties"]
    assert props["disable_cards"]["type"] == "boolean"
    assert "cards" in props["disable_cards"]["description"]


def test_disable_cards_is_sent_only_as_true() -> None:
    keenable, seen = _client(_routed)
    keenable.search("q", disable_cards=True)
    keenable.search("q", disable_cards=False)
    keenable.search("q")
    sent = [json.loads(request.content) for request in seen]
    assert sent[0] == {"query": "q", "disable_cards": True}
    assert "disable_cards" not in sent[1]
    assert "disable_cards" not in sent[2]


@pytest.mark.parametrize("value", ["true", 1, 0, "false", [True]])
def test_disable_cards_rejects_a_non_boolean_before_sending(value: Any) -> None:
    keenable, seen = _client(_routed)
    with pytest.raises(KeenableInvalidRequestError, match="disable_cards"):
        keenable.search("q", disable_cards=value)
    assert seen == []


async def test_async_search_sends_disable_cards() -> None:
    keenable, seen = _aclient(_routed)
    async with keenable:
        await keenable.search("q", mode="realtime", disable_cards=True)
    assert json.loads(seen[0].content) == {
        "query": "q",
        "mode": "realtime",
        "disable_cards": True,
    }


def test_search_sends_moderation_only_when_set() -> None:
    keenable, seen = _client(_routed)
    keenable.search("q", moderation="strict")
    keenable.search("q", mode="realtime", moderation="moderate")
    keenable.search("q", moderation=None)
    keenable.search("q")
    sent = [json.loads(request.content) for request in seen]
    assert sent[0] == {"query": "q", "moderation": "strict"}
    assert sent[1] == {"query": "q", "mode": "realtime", "moderation": "moderate"}
    assert "moderation" not in sent[2]
    assert "moderation" not in sent[3]


async def test_async_search_sends_moderation() -> None:
    keenable, seen = _aclient(_routed)
    async with keenable:
        await keenable.search("q", moderation="moderate")
    assert json.loads(seen[0].content) == {
        "query": "q",
        "moderation": "moderate",
    }


def test_tool_schema_offers_moderation_as_an_enum() -> None:
    search = next(t for t in TOOLS if t["function"]["name"] == "keenable_search")
    prop = search["function"]["parameters"]["properties"]["moderation"]
    assert prop["type"] == "string"
    assert prop["enum"] == ["moderate", "strict"]
    assert "no moderation" in prop["description"]


def test_tool_call_passes_moderation() -> None:
    keenable, seen = _client(_routed)
    run_tool_call(keenable, "keenable_search", {"query": "q", "moderation": "strict"})
    assert json.loads(seen[0].content)["moderation"] == "strict"


def test_search_response_parses_warnings() -> None:
    body = {
        "query": "q",
        "results": [],
        "warnings": [
            {
                "code": "deprecated_parameter",
                "path": "/safety_mode",
                "message": "safety_mode is deprecated. Use moderation.",
            }
        ],
    }
    keenable, _ = _client(_ok(body))
    response = keenable.search("q")
    assert response.warnings == [
        SearchWarning(
            code="deprecated_parameter",
            path="/safety_mode",
            message="safety_mode is deprecated. Use moderation.",
        )
    ]


def test_search_response_warnings_default_to_empty() -> None:
    keenable, _ = _client(_ok(SEARCH_BODY))
    assert keenable.search("q").warnings == []


def test_tool_schema_keeps_max_results_and_query_time_out() -> None:
    from keenable import TOOLS

    search = next(t for t in TOOLS if t["function"]["name"] == "keenable_search")
    props = search["function"]["parameters"]["properties"]
    assert "max_results" not in props
    assert "query_time" not in props


async def test_async_client_mirrors_the_sync_one() -> None:
    keenable, seen = _aclient(_routed)
    async with keenable:
        response = await keenable.search("wafer scale engine")
        rendered = await arun_tool_call(
            keenable, "keenable_fetch", {"urls": ["https://example.com"]}
        )

    assert [r.title for r in response] == ["How Cerebras works", "MoE guide"]
    assert rendered.startswith("[1] Example Domain")
    assert seen[0].url.path == "/v1/search/public"
    assert seen[0].headers["X-Keenable-Title"] == "Keenable SDK"


async def test_async_search_matches_the_sync_payloads() -> None:
    generator: Any = (d for d in ["spam.com"])
    a_set: Any = {"export.arxiv.org"}
    keenable, seen = _aclient(_routed)
    async with keenable:
        await keenable.search("q", exclude_domains=generator)
        await keenable.search("q", exclude_domains=[])
        await keenable.search("q", site="arxiv.org", exclude_domains=a_set)
        await keenable.search("q", exclude_domains="x")
        await keenable.search("q", exclude_domains="")

    from_generator, empty_exclude, mixed, lone, blank = (
        json.loads(r.content) for r in seen
    )
    assert from_generator["exclude_domains"] == ["spam.com"]
    assert empty_exclude["exclude_domains"] == []
    assert mixed["site"] == "arxiv.org"
    assert mixed["exclude_domains"] == ["export.arxiv.org"]
    assert lone["exclude_domains"] == ["x"]
    assert blank["exclude_domains"] == [""]


def test_fetch_tool_definition_allows_minus_one_max_age_hours() -> None:
    from keenable.tools import FETCH_TOOL

    prop = FETCH_TOOL["function"]["parameters"]["properties"]["max_age_hours"]
    assert prop["minimum"] == -1
    assert "-1 reads only the stored copy" in prop["description"]


def test_billing_retries_and_sends_the_call_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("keenable.client.time.sleep", lambda _: None)
    replies = iter(
        [
            httpx.Response(503, json={"error": "busy"}),
            httpx.Response(
                200, json={"object": "billing", "prices": [], "account": None}
            ),
        ]
    )
    client, seen = _client(lambda _: next(replies), api_key="sk-test")
    billing = client.billing(max_retries=1, extra_headers={"X-Trace": "t"})
    assert billing.prices == [] and billing.account is None
    assert [r.url.path for r in seen] == ["/v1/billing", "/v1/billing"]
    assert seen[-1].headers["X-Trace"] == "t"
    assert seen[-1].headers["X-API-Key"] == "sk-test"


def test_identity_reads_the_key_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("keenable.client.time.sleep", lambda _: None)
    replies = iter(
        [
            httpx.Response(503, json={"error": "busy"}),
            httpx.Response(
                200,
                json={
                    "user_id": "u1",
                    "email": "ada@example.com",
                    "display_name": None,
                    "org_id": "o1",
                    "org_name": "Analytical Engines",
                },
                headers={"X-Request-Id": "req-9"},
            ),
        ]
    )
    client, seen = _client(lambda _: next(replies), api_key="sk-test")
    identity = client.identity(max_retries=1, extra_headers={"X-Trace": "t"})
    assert (identity.user_id, identity.email, identity.display_name) == (
        "u1",
        "ada@example.com",
        None,
    )
    assert (identity.org_id, identity.org_name) == ("o1", "Analytical Engines")
    assert identity.request_id == "req-9"
    assert [r.url.path for r in seen] == ["/v1/auth/user", "/v1/auth/user"]
    assert seen[-1].method == "GET"
    assert seen[-1].headers["X-Trace"] == "t"
    assert seen[-1].headers["X-API-Key"] == "sk-test"


async def test_identity_without_a_key_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)
    client, seen = _client(lambda _: httpx.Response(200, json={}))
    with pytest.raises(KeenableAuthError) as raised:
        client.identity()
    assert raised.value.code == "missing_api_key"
    assert "identity() needs an API key" in str(raised.value)
    aclient, aseen = _aclient(lambda _: httpx.Response(200, json={}))
    with pytest.raises(KeenableAuthError):
        await aclient.identity()
    assert seen == [] and aseen == []


@pytest.mark.parametrize(
    ("query", "url"),
    [
        ("https://e.example/a", "https://e.example/a"),
        ("e.example/a", "https://e.example/a"),
        ("site:e.example/a", "https://e.example/a"),
        ("\u3000https://e.example/a\ufeff", "https://e.example/a"),
        ("e.example#/a", None),
        ("e.example", None),
        ("a/b.c", None),
        ("https://e.example/a\u2005b", None),
        ("https://e.example/a\x1cb", "https://e.example/a\x1cb"),
    ],
)
def test_url_query_finds_what_the_api_would_fetch(query: str, url: str | None) -> None:
    from keenable.tools import _url_query

    assert _url_query(query) == url


def test_url_query_with_a_percent_in_the_host_counts() -> None:
    from keenable.tools import _url_query

    assert _url_query("e%E3%80%82example/a.b") == "https://e%E3%80%82example/a.b"


def test_an_empty_iterable_exclude_domains_still_asks_the_policy() -> None:
    client, seen = _client(lambda _: httpx.Response(200, json={"results": []}))
    asked: list[str] = []

    def policy(url: str) -> bool:
        asked.append(url)
        return True

    run_tool_call(
        client,
        "keenable_search",
        {"query": "https://e.example/a", "exclude_domains": (d for d in [])},
        allow_url=policy,
    )
    assert asked == ["https://e.example/a"]
    assert json.loads(seen[0].content)["exclude_domains"] == []


def test_a_non_empty_iterable_exclude_domains_skips_the_policy() -> None:
    client, seen = _client(lambda _: httpx.Response(200, json={"results": []}))
    asked: list[str] = []

    def policy(url: str) -> bool:
        asked.append(url)
        return False

    run_tool_call(
        client,
        "keenable_search",
        {"query": "https://e.example/a", "exclude_domains": (d for d in ["a.com"])},
        allow_url=policy,
    )
    assert asked == []
    assert json.loads(seen[0].content)["exclude_domains"] == ["a.com"]
