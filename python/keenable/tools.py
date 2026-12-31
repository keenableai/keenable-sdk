"""Ready-made tool definitions for tool calling, in three formats.

``TOOLS`` is the OpenAI-compatible Chat Completions shape that most inference
APIs (Cerebras, OpenAI, Mistral, Ollama, vLLM and anything speaking the same
schema) take, so it can be passed straight into a
``chat.completions.create(tools=...)`` call:

    from keenable import Keenable, TOOLS, run_tool_call

    tools = TOOLS  # search + fetch
    ...
    output = run_tool_call(keenable, tool_call.function.name,
                           tool_call.function.arguments)

``ANTHROPIC_TOOLS`` is the same two tools in the Anthropic Messages shape
(``name``, ``description``, ``input_schema``), and ``GEMINI_TOOLS`` in the
Gemini Interactions API shape (``type: "function"``, ``name``, ``description``,
``parameters``). ``run_tool_call`` takes a call from any of them: the name,
and the arguments as a JSON string or a decoded dict (an Anthropic
``tool_use`` block's ``input``, a Gemini ``function_call``'s ``arguments``).
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from typing import Any, Callable, Literal, NamedTuple, TypedDict

import httpx

from ._filters import tool_filter_kwargs, tool_properties
from ._json import JSONValue
from .client import (
    _KEY_SPEND_LIMIT,
    _KEY_SPEND_LIMIT_LABEL,
    _PAYMENT_REQUIRED,
    AsyncKeenable,
    Keenable,
    _as_list,
    _check_fetch_string,
    _derive_type,
    _fetch_url_limit_error,
    _insufficient_credits,
    _is_retryable,
    _never_retried,
    _reject_private_fetch_target,
)
from .errors import (
    KeenableAPIError,
    KeenableConnectionError,
    KeenableInvalidRequestError,
    KeenableTimeoutError,
    _dollars,
    _iso_time,
)
from .models import DEFAULT_CONTEXT_MAX_CHARS, FetchError, FetchResponse, Page

__all__ = [
    "ANTHROPIC_TOOLS",
    "FETCH_TOOL",
    "GEMINI_TOOLS",
    "SEARCH_TOOL",
    "TOOLS",
    "AnthropicToolDefinition",
    "GeminiToolDefinition",
    "JSONValue",
    "ToolDefinition",
    "ToolFunction",
    "ToolInputSchema",
    "arun_tool_call",
    "run_tool_call",
    "tool_error_result",
]


class ToolInputSchema(TypedDict):
    """The JSON Schema of a tool's arguments: always an object."""

    type: Literal["object"]
    properties: dict[str, dict[str, JSONValue]]
    required: list[str]


class ToolFunction(TypedDict):
    """The function half of a :class:`ToolDefinition`."""

    name: str
    description: str
    parameters: ToolInputSchema


class ToolDefinition(TypedDict):
    """An OpenAI-compatible function tool."""

    type: Literal["function"]
    function: ToolFunction


class AnthropicToolDefinition(TypedDict):
    """A tool in the Anthropic Messages API shape."""

    name: str
    description: str
    input_schema: ToolInputSchema


class GeminiToolDefinition(TypedDict):
    """A function tool in the Gemini Interactions API shape."""

    type: Literal["function"]
    name: str
    description: str
    parameters: ToolInputSchema


_search_tool: ToolDefinition = {
    "type": "function",
    "function": {
        "name": "keenable_search",
        "description": (
            "Search the web for current information. Returns ranked pages with "
            "their title, URL and extracted page text. Use this whenever the "
            "answer depends on recent events or facts you are unsure about."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "What to look for, described in natural language "
                        "rather than keywords."
                    ),
                },
                # Only the filters marked tool-exposed; see ._filters.
                **tool_properties(),
            },
            "required": ["query"],
        },
    },
}

_fetch_tool: ToolDefinition = {
    "type": "function",
    "function": {
        "name": "keenable_fetch",
        "description": (
            "Fetch up to 20 web pages and return each one's main content as "
            "markdown. Use after keenable_search when a search snippet is not "
            "enough. Add a prompt to get back only the part you need from long "
            "pages."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "urls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 20,
                    "description": "The URLs of the pages to read, 1 to 20.",
                },
                "max_chars": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "The most characters of content to return for each page."
                    ),
                },
                "prompt": {
                    "type": "string",
                    "description": (
                        "An instruction applied to every page; each page's content "
                        "is then only the answer to it. Use it to get one detail "
                        "from long pages."
                    ),
                },
                "max_age_hours": {
                    "type": "number",
                    "minimum": -1,
                    "maximum": 720,
                    "description": (
                        "How old Keenable's stored copy may be, in hours; an older "
                        "copy is read again from the source. 0 reads every page live. "
                        "-1 reads only the stored copy, never the live page; other "
                        "negative values are refused."
                    ),
                },
            },
            "required": ["urls"],
        },
    },
}

_tools: list[ToolDefinition] = [_search_tool, _fetch_tool]

# The exports are typed Any so they pass straight into a provider SDK's
# ``tools=`` argument under ``mypy --strict``. A TypedDict of ours never matches
# a provider's own, which has extra optional keys that change between releases.
# The private names above and below keep the shapes checked here.
SEARCH_TOOL: Any = _search_tool
"""``keenable_search`` as an OpenAI-compatible tool: a :class:`ToolDefinition`."""

FETCH_TOOL: Any = _fetch_tool
"""``keenable_fetch`` as an OpenAI-compatible tool: a :class:`ToolDefinition`."""

TOOLS: list[Any] = _tools
"""Both tools, each a :class:`ToolDefinition`, for ``chat.completions.create``."""

_anthropic_tools: list[AnthropicToolDefinition] = [
    {
        "name": tool["function"]["name"],
        "description": tool["function"]["description"],
        "input_schema": copy.deepcopy(tool["function"]["parameters"]),
    }
    for tool in _tools
]

ANTHROPIC_TOOLS: list[Any] = _anthropic_tools
"""``TOOLS`` in the Anthropic Messages API shape, for ``messages.create``.

Pass each ``tool_use`` block's ``name`` and ``input`` to :func:`run_tool_call`.
Each entry is an :class:`AnthropicToolDefinition` with its own copy of the
schema, so changing it leaves ``TOOLS`` and ``GEMINI_TOOLS`` alone.
"""

_gemini_tools: list[GeminiToolDefinition] = [
    {
        "type": "function",
        "name": tool["function"]["name"],
        "description": tool["function"]["description"],
        "parameters": copy.deepcopy(tool["function"]["parameters"]),
    }
    for tool in _tools
]

GEMINI_TOOLS: list[Any] = _gemini_tools
"""``TOOLS`` in the Gemini Interactions API shape, for ``interactions.create``.

Pass each ``function_call`` step's ``name`` and ``arguments`` to
:func:`run_tool_call`. For ``generate_content``, make a function declaration
of each entry's ``name``, ``description`` and ``parameters`` as
``parameters_json_schema``. Each entry is a :class:`GeminiToolDefinition` with
its own copy of the schema, so changing it leaves ``TOOLS`` and
``ANTHROPIC_TOOLS`` alone.
"""


class _Call(NamedTuple):
    """A resolved tool call: which client method to run, and how to render it."""

    method: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    render: Callable[[Any], str]


def _page_error(e: FetchError, request_id: str | None = None) -> KeenableAPIError:
    """A failed URL's error, raised as the API error it stands for, with the
    request id of the fetch response it came in."""
    key_limit = e.status == 402 and e.code == _KEY_SPEND_LIMIT
    return KeenableAPIError(
        (e.message or "").strip()
        or (e.error or "").strip()
        or (_KEY_SPEND_LIMIT_LABEL if key_limit else "the page could not be read"),
        e.status,
        e.message,
        code=e.code,
        # As for an HTTP error: a page's target_unreachable without a type is
        # still a target error, which the client never retries.
        type=e.type or _derive_type(e.status, e.code),
        error=e.error,
        fix=e.fix,
        retryable=e.retryable,
        spend_limit=e.spend_limit,
        request_id=request_id,
    )


def _failed_block(
    n: int,
    url: str,
    message: str,
    *,
    status: int | None = None,
    code: str | None = None,
    retryable: bool | None = None,
    fix: str | None = None,
) -> str:
    """``[n] <url> - failed: <message> (status, code, retryable) Fix: <fix>``."""
    parts = []
    if status:
        parts.append(f"status: {status}")
    if code:
        parts.append(f"code: {code}")
    if retryable is not None:
        parts.append(f"retryable: {'true' if retryable else 'false'}")
    block = f"[{n}] {url} - failed: {message}"
    if parts:
        block += f" ({', '.join(parts)})"
    if fix:
        block += f" Fix: {fix}"
    return block


def _refused_block(n: int, url: str) -> str:
    return _failed_block(
        n,
        url,
        "the host's URL policy does not allow this URL",
        code="url_not_allowed",
        retryable=False,
    )


def _pages_context(
    urls: list[str], allowed: list[bool], response: FetchResponse, max_chars: Any
) -> str:
    """Each page as a numbered, citable block; a failed or refused URL as an
    error block.

    Raised only when no URL could be read.
    """
    # Pages match the URLs sent by their position in the API's results list:
    # an entry that was not an object leaves its URL without a page.
    positions: list[int] = getattr(
        response, "_entry_positions", list(range(len(response.results)))
    )
    by_position = dict(zip(positions, response.results))
    sent: list[Page | None] = [by_position.get(i) for i in range(sum(allowed))]
    fetched = iter(sent)
    pages: list[Page | None] = [next(fetched, None) if ok else None for ok in allowed]
    read = [page for page in pages if page is not None]
    if not read:
        raise KeenableAPIError(
            "the Keenable API returned no result for the URL",
            200,
            request_id=response.request_id,
        )
    failed = [page.error for page in read if page.error is not None]
    if len(failed) == len(read):
        raise _page_error(failed[0], response.request_id)
    # The API already cut each page to max_chars; leave room for its header.
    # Without max_chars, the default budget is split across the pages.
    budget = max(DEFAULT_CONTEXT_MAX_CHARS // len(urls), 1_000)
    if isinstance(max_chars, int) and not isinstance(max_chars, bool):
        budget = max_chars + 1_000
    blocks = []
    for n, (url, ok, page) in enumerate(zip(urls, allowed, pages), 1):
        if not ok:
            blocks.append(_refused_block(n, url))
        elif page is None:
            blocks.append(
                _failed_block(n, url, "the Keenable API returned no result for the URL")
            )
        elif page.error is None:
            blocks.append(f"[{n}]" + page.to_context(budget)[len("[1]") :])
        else:
            e = page.error
            blocks.append(
                _failed_block(
                    n,
                    page.url,
                    e.message or e.error or "the page could not be read",
                    status=e.status,
                    code=e.code,
                    retryable=e.retryable,
                    fix=e.fix,
                )
            )
    return "\n\n".join(blocks)


def _fetch_urls(args: dict[str, Any]) -> list[str]:
    """The ``urls`` a model sent: 1 to 20 non-blank strings."""
    raw = args.get("urls")
    urls = [raw] if isinstance(raw, str) else raw
    if (
        not isinstance(urls, list)
        or not urls
        or not all(isinstance(u, str) and u.strip() for u in urls)
    ):
        raise KeenableInvalidRequestError(
            "keenable_fetch needs 'urls': a list of 1 to 20 URLs", param="urls"
        )
    return urls


def _urls_error(exc: KeenableInvalidRequestError) -> KeenableInvalidRequestError:
    """A refused target is in the tool's ``urls``, not fetch()'s ``url``."""
    return KeenableInvalidRequestError(str(exc), param="urls")


def _parse_arguments(arguments: str | dict[str, Any]) -> dict[str, Any]:
    """Accept the model's raw JSON string or an already-decoded dict.

    Anything else is rejected here rather than inside ``json.loads``, which
    raises ``TypeError`` for non-strings and would escape the SDK's error
    contract: callers catching :class:`KeenableError` would still crash.
    """
    if isinstance(arguments, dict):
        return arguments
    if not isinstance(arguments, str):
        raise KeenableInvalidRequestError(
            f"tool call arguments must be a JSON string or a dict, "
            f"got {type(arguments).__name__}"
        )
    try:
        parsed = json.loads(arguments or "{}")
    except json.JSONDecodeError as exc:
        raise KeenableInvalidRequestError(
            f"tool call arguments are not valid JSON: {arguments!r}"
        ) from exc
    if not isinstance(parsed, dict):
        raise KeenableInvalidRequestError(
            f"tool call arguments must be a JSON object, got {parsed!r}"
        )
    return parsed


# What JavaScript's ``\s`` matches, as the API's URL check uses it: not
# Python's own whitespace, which also takes U+001C to U+001F and U+0085.
_JS_WHITESPACE = frozenset(
    "\t\n\v\f\r \u00a0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff"
    + "".join(chr(c) for c in range(0x2000, 0x200B))
)


def _url_query(query: str) -> str | None:
    """The URL the API would fetch for a ``keenable_search`` query, or None.

    The API fetches a query that is a single URL instead of searching (see
    ``scripts/conformance/README.md``, "Tool results"). This check is wider
    than the API's, which parses the URL, so such a query is never missed.
    """
    candidate = query.strip("".join(_JS_WHITESPACE))
    if any(ch in _JS_WHITESPACE for ch in candidate) or "." not in candidate:
        return None
    if candidate[:5].lower() == "site:":
        candidate = candidate[5:]
    lowered = candidate.lower()
    scheme = next((p for p in ("http://", "https://") if lowered.startswith(p)), None)
    rest = candidate[len(scheme) :] if scheme else candidate
    host_end = len(rest)
    for sep in "/\\?#":
        at = rest.find(sep)
        if at != -1:
            host_end = min(host_end, at)
    if scheme is None:
        before_query = rest
        for sep in "?#":
            at = before_query.find(sep)
            if at != -1:
                before_query = before_query[:at]
        if "/" not in before_query and "\\" not in before_query:
            return None
    host = rest[:host_end]
    if not ("." in host or "%" in host or any(ord(ch) > 0x7F for ch in host)):
        return None
    return candidate if scheme else "https://" + candidate


def _check_url_query(url: str) -> None:
    """Refuse a URL query that ``fetch()`` would refuse, before the policy.

    A URL that check refuses, such as one with a backslash in its host, can
    name one host to the policy's parser and another to the API's.
    """
    message = (
        "keenable_search: this URL query is not one the SDK would fetch; "
        "search with words instead"
    )
    # A percent-encoded host is decoded differently by different parsers, so
    # the policy could read another host than the API: refuse it outright.
    host = re.split(r"[/\\?#]", url.split("://", 1)[-1], maxsplit=1)[0]
    if "%" in host:
        raise KeenableInvalidRequestError(message, param="query")
    try:
        _reject_private_fetch_target(url)
    except KeenableInvalidRequestError as exc:
        raise KeenableInvalidRequestError(message, param="query") from exc


def _require_str(value: Any, message: str, param: str) -> str:
    """Read a required string argument the model was supposed to supply."""
    if not isinstance(value, str) or not value.strip():
        raise KeenableInvalidRequestError(message, param=param)
    return value


def _plan(
    name: str,
    arguments: str | dict[str, Any],
    allow_url: Callable[[str], bool] | None,
    keyless: bool,
    transport: dict[str, Any],
) -> _Call:
    """Resolve a tool call into the client call it stands for.

    Both entry points below share this, so sync and async cannot drift apart,
    and a new tool is one branch rather than two.
    """
    args = _parse_arguments(arguments)

    if name == "keenable_search":
        query = _require_str(
            args.get("query"), "keenable_search needs a 'query'", "query"
        )
        filters = tool_filter_kwargs(args)
        if "exclude_domains" in filters:
            # Converted once, so the policy decision and the request see the
            # same list: an iterable cannot read as empty to one only.
            filters["exclude_domains"] = _as_list(filters["exclude_domains"])  # type: ignore[assignment]
        excluded = filters.get("exclude_domains")
        if allow_url is not None and not (isinstance(excluded, list) and excluded):
            url = _url_query(query)
            if url is not None:
                _check_url_query(url)
                # Only exactly True allows the URL, as for keenable_fetch.
                if allow_url(url) is not True:
                    raise KeenableInvalidRequestError(
                        "keenable_search: the host's URL policy does not allow "
                        "this URL; search with words instead",
                        param="query",
                    )
        return _Call(
            "search",
            (query,),
            {**filters, **transport},
            lambda response: response.to_context(),
        )
    if name == "keenable_fetch":
        options = {
            key: args[key]
            for key in ("max_chars", "prompt", "max_age_hours")
            if args.get(key) not in (None, "")
        }
        # A copy, taken once: the caller may change their list while the
        # request is out, and the policy, request and numbering must agree.
        urls = list(_fetch_urls(args))
        if allow_url is not None:
            # Checked as fetch() would check the whole list, before the policy
            # can hide a malformed URL or the list's length from it.
            too_many = _fetch_url_limit_error(len(urls), keyless)
            if too_many is not None:
                raise too_many
            for url in urls:
                _check_fetch_string(url)
        # Only exactly True allows a URL, so a policy that returns None refuses.
        allowed = [allow_url is None or allow_url(url) is True for url in urls]
        send = [url for url, ok in zip(urls, allowed) if ok]
        if not send:
            raise KeenableInvalidRequestError(
                "keenable_fetch: the host's URL policy does not allow any of "
                "these URLs",
                param="urls",
            )
        return _Call(
            "fetch",
            (send,),
            {**options, **transport},
            lambda response: _pages_context(
                urls, allowed, response, options.get("max_chars")
            ),
        )

    raise KeenableInvalidRequestError(f"unknown Keenable tool: {name!r}")


def _transport(
    timeout: float | httpx.Timeout | None,
    max_retries: int | None,
    extra_headers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """The host's transport settings for the client call, only those set."""
    settings: dict[str, Any] = {
        "timeout": timeout,
        "max_retries": max_retries,
        "extra_headers": extra_headers,
    }
    return {key: value for key, value in settings.items() if value is not None}


def run_tool_call(
    client: Keenable,
    name: str,
    arguments: str | dict[str, Any],
    *,
    allow_url: Callable[[str], bool] | None = None,
    timeout: float | httpx.Timeout | None = None,
    max_retries: int | None = None,
    extra_headers: Mapping[str, str] | None = None,
) -> str:
    """Execute one tool call and return the string to send back as the result.

    Args:
        client: The :class:`Keenable` client to run the call against.
        name: The tool name the model chose (``keenable_search`` or
            ``keenable_fetch``).
        arguments: The model's arguments, as the raw JSON string from the API
            (OpenAI-compatible ``function.arguments``) or an already-decoded
            dict (an Anthropic ``tool_use`` block's ``input``, a Gemini
            ``function_call``'s ``arguments``).
        allow_url: The host's URL policy for ``keenable_fetch``, asked about
            each URL before anything is sent. A URL it does not return
            ``True`` for is not fetched and comes back to the model as a
            failed block with code ``url_not_allowed``; if it refuses every
            URL, :class:`KeenableInvalidRequestError` is raised. Use it to keep
            a model that has private data in context from sending it out in a
            URL. It is also asked about a ``keenable_search`` query that is a
            single URL (the API would fetch that page); a refused one raises
            :class:`KeenableInvalidRequestError` with nothing sent. Before
            asking it, the whole ``urls`` list is checked as ``fetch()``
            would: a malformed URL, or more URLs than the API takes (20, 10
            without a key), raises :class:`KeenableInvalidRequestError`.
        timeout: Deadline for each attempt of this call, as in
            :meth:`Keenable.search`.
        max_retries: Retry budget for this call, as in :meth:`Keenable.search`.
        extra_headers: Headers for this call, over ``default_headers``.

        The last three are your transport settings, never the model's: they
        go to the search or fetch the call runs.

    Returns:
        Text ready to be sent back as the tool result (a ``role="tool"``
        message, an Anthropic ``tool_result`` block, a Gemini
        ``function_result``), rendered as the
        same numbered, citable block for both tools. A URL that failed while
        others were read becomes an error block; if none was read, its error
        is raised. Hand a raised error back to the model with
        :func:`tool_error_result`.
    """
    try:
        call = _plan(
            name,
            arguments,
            allow_url,
            client.keyless,
            _transport(timeout, max_retries, extra_headers),
        )
        result = getattr(client, call.method)(*call.args, **call.kwargs)
    except KeenableInvalidRequestError as exc:
        if exc.param != "url":
            raise
        raise _urls_error(exc) from exc
    return call.render(result)


async def arun_tool_call(
    client: AsyncKeenable,
    name: str,
    arguments: str | dict[str, Any],
    *,
    allow_url: Callable[[str], bool] | None = None,
    timeout: float | httpx.Timeout | None = None,
    max_retries: int | None = None,
    extra_headers: Mapping[str, str] | None = None,
) -> str:
    """Async counterpart of :func:`run_tool_call`."""
    try:
        call = _plan(
            name,
            arguments,
            allow_url,
            client.keyless,
            _transport(timeout, max_retries, extra_headers),
        )
        result = await getattr(client, call.method)(*call.args, **call.kwargs)
    except KeenableInvalidRequestError as exc:
        if exc.param != "url":
            raise
        raise _urls_error(exc) from exc
    return call.render(result)


def _whole(amount: float | None) -> float | None:
    """50 for 50.0, as the other SDKs write it in JSON."""
    return int(amount) if amount is not None and amount.is_integer() else amount


def tool_error_result(error: BaseException) -> str:
    """Render an error from :func:`run_tool_call` as the tool result to send
    back to the model.

    The result is a JSON object with ``error`` (a stable code), ``message``
    and, when set, ``status``, ``retryable``, ``retry_after_seconds``, ``fix``
    and ``request_id``, so the model can retry, change its arguments or try
    another source. ``retryable`` says whether sending the call again can
    succeed, after waiting ``retry_after_seconds`` when it is set, however long
    (the client's own 60-second cap on waiting is about blocking the caller,
    not about whether a retry helps). It is false for a ``payment_*`` code and
    a target error other than ``target_timeout``, which the client never
    retries. A 402 carries the SDK's own message and no ``fix``, and
    ``renews_at``, when the free allowance renews, if the API sent it. A 402
    for the API key's own spend limit (``api_key_spend_limit_reached``) carries
    the API's message and ``fix``, and ``spend_limit``, if the API sent it::

        try:
            content = run_tool_call(keenable, call.function.name,
                                    call.function.arguments)
        except KeenableError as exc:
            content = tool_error_result(exc)
    """
    result: dict[str, Any] = {}
    if isinstance(error, KeenableAPIError):
        payment = error.status_code == 402
        # A caller can build an error, so check the time here too.
        renews_at = _iso_time(error.renews_at) if payment else None
        key_limit = payment and error.code == _KEY_SPEND_LIMIT
        result["error"] = error.code or error.type or "api_error"
        if payment and not key_limit:
            # The SDK's own 402 message: the API's links to billing and
            # checkout pages are not passed on, here or in ``fix``. An HTTP
            # 402 keeps the one the client chose; a failed page's 402 has the
            # API's text, so its code decides.
            result["message"] = (
                _PAYMENT_REQUIRED
                if str(error).startswith(_PAYMENT_REQUIRED)
                or (error.code or "").startswith("payment_")
                else _insufficient_credits(renews_at)
            )
        else:
            result["message"] = (
                (error.body or "").strip() or (error.error or "").strip() or str(error)
            )
        # A failed page's error without a status has 0: leave it out.
        if error.status_code:
            result["status"] = error.status_code
        result["retryable"] = _is_retryable(error) and not _never_retried(error)
        if error.retry_after_seconds is not None:
            result["retry_after_seconds"] = error.retry_after_seconds
        if renews_at:
            result["renews_at"] = renews_at
        if key_limit and error.spend_limit:
            limit = error.spend_limit
            result["spend_limit"] = {
                key: value
                for key, value in (
                    ("amount_usd", _whole(_dollars(limit.amount_usd))),
                    ("period", limit.period),
                    ("resets_at", _iso_time(limit.resets_at)),
                )
                if value is not None
            }
        if error.fix and (key_limit or not payment):
            result["fix"] = error.fix
        if error.request_id:
            result["request_id"] = error.request_id
    elif isinstance(error, KeenableInvalidRequestError):
        result["error"] = "invalid_request"
        result["message"] = str(error)
        result["retryable"] = False
    elif isinstance(error, KeenableConnectionError):
        timeout = isinstance(error, KeenableTimeoutError)
        result["error"] = "timeout" if timeout else "connection"
        result["message"] = str(error)
        result["retryable"] = _is_retryable(error)
    else:
        result["error"] = "tool_error"
        result["message"] = str(error) or type(error).__name__
    return json.dumps(result, separators=(",", ":"), ensure_ascii=False)
