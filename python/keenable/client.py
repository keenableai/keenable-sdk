"""Sync and async clients for the Keenable API."""

from __future__ import annotations

import asyncio
import contextvars
import enum
import ipaddress
import json as jsonlib
import math
import random
import re
import socket
import ssl
import sys
import threading
import time
import unicodedata
import warnings
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Sized
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import islice
from os import environ
from typing import TYPE_CHECKING, Literal, NoReturn, TypedDict, Union
from urllib.parse import unquote, urlsplit

import httpcore
import httpx

if sys.version_info >= (3, 11):
    from typing import Unpack
else:
    from typing_extensions import Unpack

from ._filters import SEARCH_FILTERS
from ._json import JSONObject, JSONValue
from ._version import __version__
from .errors import (
    KeenableAPIError,
    KeenableAuthError,
    KeenableConnectionError,
    KeenableError,
    KeenableInsufficientCreditsError,
    KeenableInvalidRequestError,
    KeenableRateLimitError,
    KeenableTimeoutError,
    RateLimitInfo,
    SpendLimitInfo,
)
from .feedback import (
    FeedbackRating,
    FeedbackResultLabel,
    FeedbackTarget,
    _feedback_id,
    _feedback_payload,
)
from .live_monitors import AsyncMonitors, Monitors
from .models import Billing, FetchResponse, Identity, SearchResponse
from .monitors import AsyncMonitors as LegacyAsyncMonitors
from .monitors import Monitors as LegacyMonitors
from .monitors import _Call

if TYPE_CHECKING:
    from httpx._client import UseClientDefault

    # A call's timeout as httpx takes it: the client's own when it was passed in.
    _CallTimeout = Union[float, httpx.Timeout, None, UseClientDefault]

__all__ = ["Keenable", "AsyncKeenable", "DEFAULT_MAX_RETRIES"]

DEFAULT_BASE_URL = "https://api.keenable.ai"
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 2

# Retry timing, the same in the TypeScript and Go SDKs.
_INITIAL_RETRY_DELAY = 0.5
_MAX_RETRY_DELAY = 8.0
# A server-requested wait longer than this (seconds) is not waited out.
_MAX_RETRY_AFTER_WAIT = 60.0

_MONITORS_V1_DEPRECATED = (
    "client.monitors_v1 (Monitors v1) is deprecated and is removed on 9 March 2027; "
    "use client.monitors (Live Monitors v2), which returns LiveMonitor"
)

# Endpoints are named once; the keyless variant of each is the same path with a
# `/public` suffix, so a new endpoint is one name rather than two constants.
_SEARCH = "search"
_FETCH = "fetch"
# Billing is the one endpoint with a single path for both: the key is optional.
_BILLING = "billing"
# Feedback has one path too: keyless calls send it without a key.
_FEEDBACK = "feedback"
# The key's identity takes only a key: no /public variant, and keyless it is
# never sent.
_AUTH_USER = "auth/user"
# The endpoints with a /public variant; _url adds the suffix to no other.
_PUBLIC_VARIANT = frozenset({_SEARCH, _FETCH})

_BLOCKED_HOSTS = frozenset({"localhost", "metadata.google.internal"})
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

_STATUS_LABELS = {
    401: "Keenable authentication failed (401)",
    403: "Keenable authentication failed (403)",
    402: "Keenable: insufficient credits (402)",
    429: "Keenable rate limit exceeded (429)",
}


def _resolve_base_url(base_url: str | None) -> str:
    """Resolve and validate the API base URL, enforcing HTTPS off-localhost.

    Surrounding whitespace and trailing slashes are dropped, and a blank
    ``KEENABLE_API_URL`` counts as unset, as in the Go and TypeScript SDKs.
    """
    env = (environ.get("KEENABLE_API_URL") or "").strip()
    base = (base_url or env or DEFAULT_BASE_URL).strip().rstrip("/")
    try:
        parsed = urlsplit(base)
        host = parsed.hostname
    except ValueError:
        host = None
    # The API key is sent to this host. A backslash makes URL parsers disagree
    # on which host that is (http://evil.example\@localhost is evil.example to
    # a WHATWG parser), and a user name or password has no use here.
    authority = re.split(r"[/?#]", base.partition("://")[2], maxsplit=1)[0]
    if "\\" in authority or "@" in authority:
        raise KeenableInvalidRequestError(
            "base_url must not contain a backslash, user name or password "
            "before its path; pass an https:// URL with only a host, an "
            "optional port and an optional path",
            param="base_url",
        )
    if host and not parsed.query and not parsed.fragment:
        if parsed.scheme == "https":
            return base
        # Only the three plain spellings, with at most one trailing dot.
        written = host[:-1] if host.endswith(".") else host
        if parsed.scheme == "http" and written in _LOCAL_HOSTS:
            return base
    raise KeenableInvalidRequestError(
        "base_url must be an https:// URL with a host and no query or fragment "
        f"(http only to localhost, 127.0.0.1 or ::1), got {base!r}",
        param="base_url",
    )


def _folded_host(host: str) -> str:
    """The host as a URL parser reads it: width-folded and lowercased.

    Browsers, Node and the TypeScript SDK fold fullwidth characters and
    ideographic full stops (``１２７。０。０。１`` is 127.0.0.1), so the fetch
    check has to see the host the same way. Trailing dots stay on, so the
    caller can tell ``example.com.`` from ``example.com..``.
    """
    folded = unicodedata.normalize("NFKC", host)
    for stop in _IDEOGRAPHIC_STOPS:
        folded = folded.replace(stop, ".")
    # IDNA mapping deletes these, so "local\u00adhost" is localhost to a
    # WHATWG parser (and to the TypeScript SDK).
    for ignored in _IDNA_IGNORED:
        folded = folded.replace(ignored, "")
    return folded.strip().lower()


def _has_empty_label(host: str) -> bool:
    """Whether a folded hostname has an empty label: ``a..b``, ``.a``, ``a..``.

    One trailing dot is the root label and is fine. Resolvers and URL parsers
    disagree on what an empty label means, so such a name is never fetched.
    """
    name = host[:-1] if host.endswith(".") else host
    return bool(name) and ":" not in name and "" in name.split(".")


_IDEOGRAPHIC_STOPS = ("\u3002", "\uff0e", "\uff61")
_IDNA_IGNORED = ("\u00ad", "\u200b", "\u2060", "\ufeff")


def _numeric_ipv4(host: str) -> ipaddress.IPv4Address | None:
    """The IPv4 address a host spelled as numbers names, as a URL parser reads it.

    ``2130706433``, ``0x7f.1``, ``0177.0.0.1`` and ``127.1`` all reach
    127.0.0.1 in a browser or Node (and the TypeScript SDK refuses them), but
    ``ipaddress`` only knows the dotted-decimal spelling. Each part is decimal,
    ``0x`` hex or ``0``-prefixed octal; the last fills the remaining bytes.
    """
    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    numbers: list[int] = []
    for part in parts:
        if part[:2] in ("0x", "0X"):
            digits, base, allowed = part[2:], 16, "0123456789abcdefABCDEF"
        elif len(part) > 1 and part[0] == "0":
            digits, base, allowed = part[1:], 8, "01234567"
        else:
            digits, base, allowed = part, 10, "0123456789"
        if not part or not all(c in allowed for c in digits):
            return None
        # Over 11 significant digits is past 2**32 in any base; checking first
        # keeps int() clear of Python's integer-string length limit.
        digits = digits.lstrip("0")
        if len(digits) > 11:
            return None
        numbers.append(int(digits, base) if digits else 0)
    *leading, last = numbers
    if any(n > 255 for n in leading) or last >= 256 ** (4 - len(leading)):
        return None
    value = last
    for index, number in enumerate(leading):
        value += number << (8 * (3 - index))
    return ipaddress.IPv4Address(value)


# The ranges fetch() refuses, the same list in every SDK (see
# scripts/conformance/README.md). Written out rather than read from
# ipaddress's is_private and is_reserved, which change between Python versions.
_BLOCKED_IPV4 = tuple(
    ipaddress.IPv4Network(net)
    for net in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
    )
)
# IPv6 outside 2000::/3 is refused, and so are these special blocks inside it.
_GLOBAL_IPV6 = ipaddress.IPv6Network("2000::/3")
_BLOCKED_IPV6 = tuple(
    ipaddress.IPv6Network(net)
    for net in ("2001::/23", "2001:db8::/32", "2002::/16", "3fff::/20")
)

_FETCH_SCHEME = re.compile(r"(?i)https?://")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class _PrivateTargetError(KeenableInvalidRequestError):
    """A fetch target refused as an internal host or a private address."""


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        mapped = ip.ipv4_mapped
        if mapped is None:
            return ip not in _GLOBAL_IPV6 or any(ip in net for net in _BLOCKED_IPV6)
        ip = mapped
    return any(ip in net for net in _BLOCKED_IPV4)


def _reject_private_fetch_target(url: object) -> None:
    """Refuse obviously internal fetch targets before a request leaves the host.

    The backend enforces this too, but stopping here keeps an internal hostname
    out of an outbound request in the first place. The rules are shared with
    the Go and TypeScript SDKs (scripts/conformance/README.md).
    """
    if not isinstance(url, str):
        raise KeenableInvalidRequestError(
            f"fetch() needs a URL string, got {type(url).__name__}", param="url"
        )
    if _CONTROL_CHARS.search(url) or url[:1] == " " or url[-1:] == " ":
        raise KeenableInvalidRequestError(
            f"fetch() URL has a control character or surrounding space: {url!r}",
            param="url",
        )
    # Exactly "scheme://": WHATWG parsers read "https:host", "https:/host" and
    # "https:\\host" as https://host/, where this parser sees no host at all.
    scheme = _FETCH_SCHEME.match(url)
    if scheme is None:
        raise KeenableInvalidRequestError(
            f"fetch() needs an http(s) URL, got {url!r}", param="url"
        )
    # A backslash in the authority makes WHATWG and RFC 3986 parsers disagree
    # on the host: https://127.0.0.1\@example.com is 127.0.0.1 to one of them.
    authority = re.split(r"[/?#]", url[scheme.end() :], maxsplit=1)[0]
    if "\\" in authority:
        raise KeenableInvalidRequestError(
            f"fetch() URL has a backslash in its host: {url!r}", param="url"
        )
    try:
        hostname = urlsplit(url).hostname or ""
    except ValueError as exc:
        raise KeenableInvalidRequestError(
            f"fetch() URL is not valid: {url!r}", param="url"
        ) from exc

    # Percent-decoded as a URL parser decodes a host; a trailing dot resolves
    # to the same host but does not match it as a string.
    folded = _folded_host(unquote(hostname))
    if _has_empty_label(folded):
        raise KeenableInvalidRequestError(
            f"fetch() URL has an empty label in its host (two dots in a row, "
            f"or a leading dot): {url!r}",
            param="url",
        )
    host = folded.rstrip(".")
    if ":" in host:
        host = host.split("%", 1)[0]  # an IPv6 zone
    if not host:
        raise KeenableInvalidRequestError(
            f"fetch() URL has no host: {url!r}", param="url"
        )
    if host in _BLOCKED_HOSTS or host.endswith(".localhost"):
        raise _PrivateTargetError(
            f"refusing to fetch internal host {host!r}", param="url"
        )
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = _numeric_ipv4(host)
        if ip is None:
            return  # A hostname; the backend's SSRF guard is the backstop.
    if _is_blocked_ip(ip):
        raise _PrivateTargetError(
            f"refusing to fetch private address {host!r}", param="url"
        )


def _search_payload(
    query: str, mode: str | None, **filters: object
) -> dict[str, object]:
    """Build the search request body, dropping filters the caller left unset."""
    if not isinstance(query, str) or not query.strip():
        raise KeenableInvalidRequestError(
            "search() needs a non-empty query string", param="query"
        )

    payload: dict[str, object] = {"query": query}
    # Unset mode is left out so the organization's default search mode applies.
    if mode:
        payload["mode"] = mode
    # An empty string is unset, as in Go, which cannot tell the two apart.
    # A list filter's "" is sent as [""] so the API rejects it (fail closed).
    payload.update(
        {
            name: value
            for name, value in filters.items()
            if value is not None and not (isinstance(value, str) and value == "")
        }
    )
    for f in SEARCH_FILTERS:
        if f.json_type == "array" and filters.get(f.name) is not None:
            payload[f.name] = _as_list(filters[f.name])
        elif f.json_type == "boolean" and f.name in payload:
            # Sent only as true: false is the API default.
            if not isinstance(payload[f.name], bool):
                raise KeenableInvalidRequestError(
                    f"{f.name} must be True or False, got {payload[f.name]!r}",
                    param=f.name,
                )
            if payload[f.name] is False:
                del payload[f.name]
    try:
        jsonlib.dumps(payload, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise KeenableInvalidRequestError(
            f"could not encode the search request: {exc}. "
            "Pass JSON-encodable arguments.",
            param=_unencodable(payload),
        ) from exc
    return payload


def _unencodable(payload: Mapping[str, object]) -> str | None:
    """The first top-level field JSON cannot encode."""
    for name, value in payload.items():
        try:
            jsonlib.dumps(value, allow_nan=False)
        except (TypeError, ValueError):
            return name
    return None


@dataclass
class _FetchPlan:
    urls: list[str]
    refusals: dict[int, KeenableInvalidRequestError]

    @property
    def sent(self) -> list[str]:
        return [u for i, u in enumerate(self.urls) if i not in self.refusals]


_FETCH_MAX_URLS = 20
_FETCH_KEYLESS_MAX_URLS = 10

_NO_CONTENT_CODES = frozenset(
    {
        "page_not_found",
        "target_blocked",
        "target_paywalled",
        "target_wrong_page",
        "content_not_extracted",
        "target_http_error",
        "not_stored",
    }
)


class _FetchUrls(TypedDict):
    urls: list[str]


class _FetchPayload(_FetchUrls, total=False):
    content: Mapping[str, object]
    retrieval: Mapping[str, float]


def _check_fetch_string(target: object) -> None:
    """Rule 1 of a fetch() URL: raise when it is not a string, is empty, or
    has a control character or surrounding space. A mistake in the call, not
    in one URL, so a batch with one sends nothing."""
    if not isinstance(target, str):
        _reject_private_fetch_target(target)
        return
    if target == "":
        raise KeenableInvalidRequestError("fetch() needs a non-empty URL", param="url")
    if _CONTROL_CHARS.search(target) or target[:1] == " " or target[-1:] == " ":
        _reject_private_fetch_target(target)


def _fetch_url_limit_error(
    count: int, keyless: bool, exact: bool = True
) -> KeenableInvalidRequestError | None:
    """The error for a fetch() batch longer than the API takes, or None.

    ``exact`` is False when counting stopped just past the limit."""
    limit = _FETCH_KEYLESS_MAX_URLS if keyless else _FETCH_MAX_URLS
    if count <= limit:
        return None
    return KeenableInvalidRequestError(
        f"fetch() takes at most {limit} URLs per call"
        f"{' without an API key' if keyless else ''}, "
        f"got {count if exact else f'more than {limit}'}",
        param="urls",
    )


def _fetch_targets(urls: object, keyless: bool) -> list[object]:
    """fetch()'s ``urls`` as a list, raising when it is over the API's limit.

    Reads at most one entry past the limit, so an endless iterable is refused
    rather than read forever."""
    if isinstance(urls, (str, bytes, bytearray, memoryview, Mapping)) or not isinstance(
        urls, Iterable
    ):
        return [urls]
    limit = _FETCH_KEYLESS_MAX_URLS if keyless else _FETCH_MAX_URLS
    given = list(islice(urls, limit + 1))
    count = max(len(given), len(urls)) if isinstance(urls, Sized) else len(given)
    too_many = _fetch_url_limit_error(count, keyless, exact=isinstance(urls, Sized))
    if too_many is not None:
        raise too_many
    return given


def _fetch_payload(
    urls: str | Iterable[str],
    max_chars: int | None,
    prompt: str | None,
    schema: Mapping[str, object] | None,
    links: int | None,
    images: int | None,
    max_age_hours: float | None,
    keyless: bool,
) -> tuple[_FetchPayload, _FetchPlan]:
    """The POST /v1/fetch body: only the options set. The API checks their values.

    A URL refused by the local rules in a batch is left out of the body and
    kept in the plan, to come back as its own failed entry. A batch over the
    API's URL limit, refused URLs included, raises here."""
    given = _fetch_targets(urls, keyless)
    targets: list[str] = []
    refusals: dict[int, KeenableInvalidRequestError] = {}
    for index, target in enumerate(given):
        _check_fetch_string(target)
        if not isinstance(target, str):
            continue
        try:
            _reject_private_fetch_target(target)
        except KeenableInvalidRequestError as exc:
            refusals[index] = exc
        targets.append(target)
    if refusals and len(refusals) == len(targets):
        raise refusals[min(refusals)]
    plan = _FetchPlan(targets, refusals)
    payload: _FetchPayload = {"urls": plan.sent}
    content = {
        name: value
        for name, value in (
            ("max_chars", max_chars),
            ("prompt", prompt),
            ("schema", schema),
            ("links", links),
            ("images", images),
        )
        if value is not None and value != ""
    }
    if content:
        payload["content"] = content
    if max_age_hours is not None:
        payload["retrieval"] = {"max_age_hours": max_age_hours}
    try:
        jsonlib.dumps(payload, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise KeenableInvalidRequestError(
            f"could not encode the fetch request: {exc}. Pass JSON-encodable arguments."
        ) from exc
    return payload, plan


def _refusal_entry(url: str, refusal: KeenableInvalidRequestError) -> JSONObject:
    private = isinstance(refusal, _PrivateTargetError)
    return {
        "url": url,
        "status": "invalid_url",
        "error": {
            "status": 403 if private else 400,
            "error": "Forbidden" if private else "Invalid parameter",
            "message": str(refusal),
            "type": "permission_error" if private else "invalid_request_error",
            "code": "private_url_not_allowed" if private else "invalid_parameter",
            "retryable": False,
        },
    }


def _page_failed(entry: JSONObject) -> bool:
    status = entry.get("status")
    return isinstance(entry.get("error"), dict) or (
        isinstance(status, str) and status != "ok"
    )


def _merge_fetch(
    body: JSONObject, plan: _FetchPlan, request_id: str | None
) -> JSONObject:
    """The server's body with a failed ``invalid_url`` entry for each URL that
    was not sent, in its position, and ``status`` recomputed over all entries.

    The server's entries are matched to the URLs sent by position, so with a
    refusal the answer must hold exactly one object per URL sent."""
    if not plan.refusals:
        return body
    raw = body.get("results")
    server = [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []
    sent = len(plan.urls) - len(plan.refusals)
    if not isinstance(raw, list) or len(raw) != sent or len(server) != sent:
        raise KeenableAPIError(
            f"Unexpected fetch response from the Keenable API: expected "
            f"{sent} result objects, one per URL sent",
            200,
            request_id=request_id,
        )
    entries = iter(server)
    merged: list[JSONObject] = [
        _refusal_entry(url, plan.refusals[index])
        if index in plan.refusals
        else next(entries)
        for index, url in enumerate(plan.urls)
    ]
    failed = sum(1 for entry in merged if _page_failed(entry))
    status = "ok" if failed == 0 else "failed" if failed == len(merged) else "partial"
    merged_body: JSONObject = dict(body)
    merged_body["results"] = list(merged)
    merged_body["status"] = status
    return merged_body


def _target_error_body(error: KeenableAPIError, plan: _FetchPlan) -> JSONObject:
    """The body for a batch with refusals whose sent URLs all failed with one
    target error, which the API raised for the whole call: that error in each
    sent URL's place."""
    page_error: JSONObject = {
        "status": error.status_code,
        "error": error.error or "",
        "message": error.body,
        "type": error.type,
        "code": error.code,
        "fix": error.fix,
        "retryable": error.retryable,
    }
    status = "no_content" if error.code in _NO_CONTENT_CODES else "failed"
    results: list[JSONValue] = [
        {"url": url, "status": status, "error": dict(page_error)} for url in plan.sent
    ]
    return {"results": results}


def _is_target_error(error: KeenableAPIError, plan: _FetchPlan) -> bool:
    return bool(plan.refusals) and error.type == "target_error"


_SESSION_HEADER = "X-Keenable-Session-Id"
_CLIENT_MODEL_HEADER = "X-Keenable-Client-Model"


def _option_header(
    extra_headers: Mapping[str, str] | None,
    option: str,
    header: str,
    given: str | None,
) -> Mapping[str, str] | None:
    """The call's headers with the option ``given`` sent as ``header``.

    The value must be printable ASCII (U+0020 to U+007E), the one range every
    HTTP client sends the same way; surrounding spaces are dropped, as the API
    drops them, and an empty value is unset. It replaces a header of the same
    name from ``default_headers`` or ``extra_headers``.
    """
    if given is None:
        return extra_headers
    if not isinstance(given, str) or any(not " " <= c <= "~" for c in given):
        # Name the kind, never repr() the value: repr can raise (a huge int)
        # or run caller code, and the error must be the SDK's own.
        kind = (
            "a string with other characters"
            if isinstance(given, str)
            else f"a {type(given).__name__}"
        )
        raise KeenableInvalidRequestError(
            f"{option} must be a string of printable ASCII characters "
            f"(U+0020 to U+007E), got {kind}",
            param=option,
        )
    value = given.strip(" ")
    if not value:
        return extra_headers
    headers = {
        name: v
        for name, v in (extra_headers or {}).items()
        # ASCII case folding only, as HTTP compares names: str.lower() would
        # also match a Kelvin sign for K, and drop a name the transport check
        # must refuse.
        if not (
            isinstance(name, str) and name.isascii() and name.lower() == header.lower()
        )
    }
    headers[header] = value
    return headers


def _session_headers(
    extra_headers: Mapping[str, str] | None,
    session_id: str | None,
    client_model: str | None = None,
) -> Mapping[str, str] | None:
    """The call's headers with ``session_id`` as ``X-Keenable-Session-Id``
    and ``client_model`` as ``X-Keenable-Client-Model``."""
    headers = _option_header(extra_headers, "session_id", _SESSION_HEADER, session_id)
    return _option_header(headers, "client_model", _CLIENT_MODEL_HEADER, client_model)


def _as_list(value: object) -> object:
    """A lone string wrapped, any other iterable as a list, else as given.

    The API judges the entries. Bytes stay as they are, so encoding refuses them.
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, Iterable) and not isinstance(
        value, (bytes, bytearray, memoryview, Mapping)
    ):
        return list(value)
    return value


# Codes about the page being fetched rather than about Keenable or the caller,
# besides every ``target_*`` code. Servers before error format v1 send no
# ``type``, so it is derived from these and the status.
_TARGET_CODES = frozenset({"page_not_found", "content_not_extracted"})


def _derive_type(status: int, code: str | None) -> str:
    """The error ``type`` for a response that did not send one.

    Matches the API's catalog for every code it had when ``type`` was added.
    """
    if code and (code.startswith("target_") or code in _TARGET_CODES):
        return "target_error"
    if status == 401:
        return "authentication_error"
    if status == 403:
        return "permission_error"
    if status in (402, 451):
        return "billing_error"
    if status == 429:
        return "rate_limit_error"
    if 400 <= status < 500:
        return "invalid_request_error"
    return "api_error"


def _str_field(body: Mapping[str, object], key: str) -> str | None:
    value = body.get(key)
    return value if isinstance(value, str) and value.strip() else None


# The longest Retry-After delay reported, in seconds (a year).
_MAX_RETRY_AFTER = 365 * 24 * 60 * 60


def _seconds(value: object) -> float | None:
    """A non-negative, finite number of seconds capped at a year, else None.

    An integer too large for a float is treated like the non-finite number
    the Go and TypeScript SDKs see for it, and dropped, so the next source of
    the delay is used; ``math.isfinite`` would raise OverflowError on it.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        seconds = float(value)
    except OverflowError:
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    if seconds > _MAX_RETRY_AFTER:
        return _MAX_RETRY_AFTER
    # The value itself, so an integer delay stays an int.
    exact: float = value
    return exact


_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_LONG_WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
_MONTHS = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)
# The three HTTP-date forms of RFC 9110 section 5.6.7, as Go's http.ParseTime
# reads them: IMF-fixdate, RFC 850 and asctime. Names match in any case; the
# zone is GMT. A numeric or missing zone is not an HTTP date.
_IMF_FIXDATE = re.compile(
    r"((?i:[a-z]{3})), (\d\d) ((?i:[a-z]{3})) (\d{4}) (\d\d):(\d\d):(\d\d) GMT",
    re.ASCII,
)
_RFC_850 = re.compile(
    r"((?i:[a-z]{6,9})), (\d\d)-((?i:[a-z]{3}))-(\d\d) (\d\d):(\d\d):(\d\d) GMT",
    re.ASCII,
)
_ASCTIME = re.compile(
    r"((?i:[a-z]{3})) ((?i:[a-z]{3})) ( \d|\d\d?) (\d\d):(\d\d):(\d\d) (\d{4})",
    re.ASCII,
)


def _http_date(text: str) -> datetime | None:
    """An RFC 9110 HTTP-date in UTC, or None for anything else.

    The weekday must be a weekday name but is not checked against the date.
    """
    weekdays = _WEEKDAYS
    if match := _IMF_FIXDATE.fullmatch(text):
        weekday, day, month, year, hour, minute, second = match.groups()
    elif match := _RFC_850.fullmatch(text):
        weekday, day, month, short_year, hour, minute, second = match.groups()
        # Two-digit years: 69 to 99 are 19xx, as Go's time.Parse reads them.
        year = str((1900 if int(short_year) >= 69 else 2000) + int(short_year))
        weekdays = _LONG_WEEKDAYS
    elif match := _ASCTIME.fullmatch(text):
        weekday, month, day, hour, minute, second, year = match.groups()
    else:
        return None
    if weekday.lower() not in weekdays or month.lower() not in _MONTHS:
        return None
    try:
        return datetime(
            int(year),
            _MONTHS.index(month.lower()) + 1,
            int(day),
            int(hour),
            int(minute),
            int(second),
            tzinfo=timezone.utc,
        )
    except ValueError:  # Day, hour, minute or second out of range.
        return None


def _retry_after_header(value: str | None, now: datetime | None = None) -> float | None:
    """Parse a Retry-After header: delay-seconds or an RFC 9110 HTTP date.

    ``now`` is when a date is measured from; tests pin it.
    """
    if not value or not value.strip():
        return None
    text = value.strip()
    if text.isascii() and text.isdigit():
        # Cap at a year, as the Go SDK does; checking the length first keeps
        # int() clear of Python's integer-string length limit. Leading zeros
        # do not count: "0000000001" is one second.
        text = text.lstrip("0") or "0"
        if len(text) > len(str(_MAX_RETRY_AFTER)):
            return _MAX_RETRY_AFTER
        return min(int(text), _MAX_RETRY_AFTER)
    when = _http_date(text)
    if when is None:
        return None
    delay = math.ceil((when - (now or datetime.now(timezone.utc))).total_seconds())
    return min(max(0, delay), _MAX_RETRY_AFTER)


def _limit_info(value: object) -> RateLimitInfo | None:
    if not isinstance(value, dict):
        return None
    return RateLimitInfo(
        scope=_str_field(value, "scope"),
        window=_str_field(value, "window"),
        max=_limit_max(value.get("max")),
        resets_at=_str_field(value, "resets_at"),
    )


# The largest integer every SDK reads exactly: TypeScript's numbers are doubles.
_MAX_SAFE_INTEGER = 2**53 - 1


def _limit_max(value: object) -> int | None:
    """A whole number from 0 to 2**53 - 1, else None. ``1000.0`` is 1000."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None  # Also NaN and infinity.
    if not 0 <= value <= _MAX_SAFE_INTEGER:
        return None
    return int(value)


class _ErrorFields(TypedDict):
    """The keyword arguments every KeenableAPIError takes from a response."""

    code: str | None
    type: str
    error: str | None
    fix: str | None
    retryable: bool | None
    retry_after_seconds: float | None
    request_id: str | None
    param: str | None
    limit: RateLimitInfo | None
    value: str | None
    reason: str | None
    docs_url: str | None
    renews_at: str | None
    spend_limit: SpendLimitInfo | None


_ISO_TIME = re.compile(
    r"([0-9]{4})-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])"
    r"T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
    r"(\.[0-9]{1,9})?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])"
)


def _iso_time(value: object) -> str | None:
    """The string when it is an ISO 8601 time with a zone that exists, safe to
    put in a message, else None."""
    match = _ISO_TIME.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    # The pattern lets through a day its month does not have, such as February 30.
    year, month, day = (int(match.group(i)) for i in (1, 2, 3))
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    days = 28 + leap if month == 2 else 30 if month in (4, 6, 9, 11) else 31
    return match.group() if day <= days else None


def _spend_limit_info(value: object) -> SpendLimitInfo | None:
    if not isinstance(value, dict):
        return None
    return SpendLimitInfo(
        amount_usd=_dollars(value.get("amount_usd")),
        period=_str_field(value, "period"),
        resets_at=_iso_time(value.get("resets_at")),
    )


def _dollars(value: object) -> float | None:
    """A number above 0 and at most 2**53 - 1, else None. ``50.0`` is 50."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 < value <= _MAX_SAFE_INTEGER:  # Also NaN and infinity.
        return None
    return int(value) if value == int(value) else value


def _error_fields(raw: JSONObject | None, response: httpx.Response) -> _ErrorFields:
    """The agent-ready fields of an error body, None where the API left one out.

    The docs link, billing and top-up URLs and x402 payment offers a body may
    carry are not read: the SDK does not expose them.

    ``retry_after_seconds`` prefers the body, then the ``Retry-After`` header,
    then the older ``retryAfter`` body field; ``request_id`` prefers the body,
    then the ``X-Request-Id`` header; ``type`` is derived from the status and
    code when the API did not send it.
    """
    body = raw or {}
    retryable = body.get("retryable")
    retry_after = _seconds(body.get("retry_after_seconds"))
    if retry_after is None:
        retry_after = _retry_after_header(response.headers.get("Retry-After"))
    if retry_after is None:
        retry_after = _seconds(body.get("retryAfter"))
    header_id = (response.headers.get("X-Request-Id") or "").strip() or None
    code = _str_field(body, "code")
    invalid_filter = (
        response.status_code == 400 and body.get("error") == "invalid_filter"
    )
    return {
        "code": code,
        "type": _str_field(body, "type") or _derive_type(response.status_code, code),
        "error": _str_field(body, "error"),
        "fix": _str_field(body, "fix"),
        "retryable": retryable if isinstance(retryable, bool) else None,
        "retry_after_seconds": retry_after,
        "request_id": _str_field(body, "request_id") or header_id,
        "param": _str_field(body, "param")
        or (_str_field(body, "field") if invalid_filter else None),
        "limit": _limit_info(body.get("limit")),
        "value": _str_field(body, "value") if response.status_code == 400 else None,
        "reason": _str_field(body, "reason") if response.status_code == 400 else None,
        "docs_url": _str_field(body, "docs_url"),
        "renews_at": (
            _iso_time(body.get("renews_at")) if response.status_code == 402 else None
        ),
        "spend_limit": (
            _spend_limit_info(body.get("spend_limit"))
            if response.status_code == 402
            else None
        ),
    }


def _sentence(message: str, more: str) -> str:
    """Append ``more`` as a new sentence, without doubling a final period."""
    return f"{message}{' ' if message.endswith('.') else '. '}{more}"


def _parse_json(content: bytes) -> JSONValue:
    """Decode a JSON body as the Go and TypeScript SDKs do, or raise ValueError.

    Invalid UTF-8 is replaced rather than fatal and a leading byte order mark
    is ignored, as in a browser's ``response.text()``. ``NaN`` and
    ``Infinity`` are not JSON, although Python's parser takes them.
    """
    text = content.decode("utf-8", errors="replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    if _nested_too_deeply(text):
        raise ValueError("JSON nested too deeply")
    try:
        value: JSONValue = jsonlib.loads(text, parse_constant=_reject_constant)
    except RecursionError as exc:  # Nesting too deep for this interpreter.
        raise ValueError("JSON nested too deeply") from exc
    return value


# Nesting deeper than this is "not JSON" in all three SDKs (scripts/conformance),
# whatever the interpreter's own recursion limit is.
_MAX_JSON_DEPTH = 512


def _nested_too_deeply(text: str) -> bool:
    """Whether a JSON-looking body nests arrays/objects deeper than the limit.

    Only a body that starts like JSON and has enough brackets is walked, and
    the walk stops at the first level past the limit, so HTML and other error
    pages cost one count.
    """
    if text.lstrip()[:1] not in ("[", "{"):
        return False
    if text.count("[") + text.count("{") <= _MAX_JSON_DEPTH:
        return False
    depth = 0
    in_string = escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > _MAX_JSON_DEPTH:
                return True
        elif ch in "]}":
            depth -= 1
    return False


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


# The API key's own spend limit is reached; the organization may have credits.
# Unlike other 402s, the API's text for it is passed on: it names the limit and
# links to no billing or checkout page.
_KEY_SPEND_LIMIT = "api_key_spend_limit_reached"

# Any other 402's message is the SDK's own: the API's text links to billing
# pages and payment offers, which the SDK does not expose.
_PAYMENT_REQUIRED = (
    "Keenable: payment required (402). This SDK does not pay per request: "
    "set KEENABLE_API_KEY to call the API with a key instead."
)


def _insufficient_credits(renews_at: str | None) -> str:
    renewal = f"the free allowance renews at {renews_at} or " if renews_at else ""
    return (
        "Keenable: insufficient credits (402). The organization is out of credits; "
        f"retrying fails the same way until {renewal}a human with console access "
        "adds more."
    )


def _is_payment_offer(code: str | None, body: JSONObject | None) -> bool:
    """Whether a 402 asks to pay per request (x402) rather than for credits."""
    if code is not None and code.startswith("payment_"):
        return True
    return body is not None and ("accepts" in body or "x402Version" in body)


def _to_api_error(response: httpx.Response) -> KeenableAPIError:
    """Map a non-2xx response to the most specific SDK error available."""
    detail = ""
    body: JSONObject | None = None
    try:
        decoded = _parse_json(response.content)
    except ValueError:
        detail = (response.text or "").strip()
    else:
        # JSON that is not an object has no fields and no detail.
        if isinstance(decoded, dict):
            body = decoded
            # The first that is a string with more than whitespace, as Go and
            # TypeScript pick it; other types are skipped, not stringified.
            for key in ("message", "error", "detail"):
                text = body.get(key)
                if isinstance(text, str) and text.strip():
                    detail = text
                    break

    fields = _error_fields(body, response)
    status = response.status_code
    # A 401/403 about the page being fetched is not an authentication failure.
    auth = status in (401, 403) and fields["type"] != "target_error"
    if status == 402 and fields["code"] != _KEY_SPEND_LIMIT:
        message = (
            _PAYMENT_REQUIRED
            if _is_payment_offer(fields["code"], body)
            else _insufficient_credits(fields["renews_at"])
        )
    else:
        if status == 402:
            label = "Keenable: API key spend limit reached (402)"
        elif status in (401, 403) and not auth:
            label = f"Keenable API error ({status})"
        else:
            label = _STATUS_LABELS.get(status, f"Keenable API error ({status})")
        message = f"{label}: {detail}" if detail else label
        if fields["fix"]:
            # The API's next step, appended the same way in the Go and TS SDKs.
            message = _sentence(message, fields["fix"])
    # What to quote, as Stripe's SDKs print it; the same tail as the Go and TS
    # SDKs. The code goes in its own parentheses so the "(request_id: ...)" Go
    # has shipped reads the same everywhere.
    if fields["code"]:
        message = f"{message} (code: {fields['code']})"
    if fields["request_id"]:
        message = f"{message} (request_id: {fields['request_id']})"

    if auth:
        return KeenableAuthError(message, status, detail or None, **fields)
    if status == 402:
        return KeenableInsufficientCreditsError(
            message, status, detail or None, **fields
        )
    if status == 429:
        return KeenableRateLimitError(message, status, detail or None, **fields)
    return KeenableAPIError(message, status, detail or None, **fields)


class _RedirectError(KeenableConnectionError):
    """A redirect this SDK refused to follow; retrying would refuse it again."""


def _decode(response: httpx.Response) -> tuple[JSONObject, str | None]:
    """Validate the status and decode a JSON object body, with the request id."""
    if response.is_redirect or 300 <= response.status_code < 400:
        location = response.headers.get("Location")
        where = f" to {location}" if location else ""
        raise _RedirectError(
            f"the Keenable API redirected{where}. The redirect was not followed, "
            "so the API key was not sent. Check KEENABLE_API_URL."
        )
    if not response.is_success:
        raise _to_api_error(response)
    request_id = (response.headers.get("X-Request-Id") or "").strip() or None
    try:
        data = _parse_json(response.content)
    except ValueError as exc:
        snippet = (response.text or "")[:200]
        raise KeenableAPIError(
            f"Keenable API returned a non-JSON response: {snippet!r}",
            response.status_code,
            request_id=request_id,
        ) from exc
    if not isinstance(data, dict):
        raise KeenableAPIError(
            f"Unexpected response from the Keenable API: {data!r}",
            response.status_code,
            request_id=request_id,
        )
    return data, request_id


@contextmanager
def _transport_errors(timeout: object) -> Iterator[None]:
    """Translate httpx transport failures into a KeenableConnectionError.

    Wrapping the ``await`` inside the ``with`` body works for the async client
    too, so both clients share one definition of "could not reach the API".
    """
    try:
        yield
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        within = f" within {timeout} s" if isinstance(timeout, (int, float)) else ""
        raise KeenableTimeoutError(
            f"the Keenable API did not respond{within}: {exc!r}"
        ) from exc
    except httpx.HTTPError as exc:
        raise KeenableConnectionError(
            f"could not reach the Keenable API: {exc!r}"
        ) from exc


def _attempt_deadline(timeout: object) -> float | None:
    """The seconds one whole attempt may take, when ``timeout`` is a number.

    httpx applies a number to each phase on its own (connect, write, every
    read), so a server that keeps trickling bytes would never time out. A
    number is therefore also the deadline for the attempt as a whole, as in
    the TypeScript and Go SDKs. An ``httpx.Timeout``, ``None`` and a passed
    client's own timeout keep httpx's per-phase meaning, and so does a number
    on a sync ``httpx.Client`` you pass (see _bound_by_deadline).
    """
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        return None
    return float(timeout)


# When the attempt running on this thread must end, by time.monotonic(); None
# outside a deadline-bound attempt. Read by _DeadlineBackend on every socket
# operation, so a pooled connection reused by a later attempt obeys that
# attempt's deadline.
_ATTEMPT_ENDS: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "keenable_attempt_ends", default=None
)


def _within_deadline(
    timeout: float | None, expired: type[httpcore.TimeoutException]
) -> float | None:
    """``timeout`` shortened to what is left of the attempt, or ``expired`` raised."""
    ends = _ATTEMPT_ENDS.get()
    if ends is None:
        return timeout
    left = ends - time.monotonic()
    if left <= 0:
        raise expired("the attempt's deadline passed")
    return left if timeout is None else min(timeout, left)


class _DeadlineStream(httpcore.NetworkStream):
    """A network stream whose every read and write ends by the attempt's deadline.

    A timeout raised here is an ordinary httpcore timeout: httpcore closes the
    connection, so nothing is left running and the pool gets its slot back.
    """

    def __init__(self, stream: httpcore.NetworkStream) -> None:
        self._stream = stream

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._stream.read(
            max_bytes, _within_deadline(timeout, httpcore.ReadTimeout)
        )

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._stream.write(buffer, _within_deadline(timeout, httpcore.WriteTimeout))

    def close(self) -> None:
        self._stream.close()

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.NetworkStream:
        stream = self._stream.start_tls(
            ssl_context,
            server_hostname,
            _within_deadline(timeout, httpcore.ConnectTimeout),
        )
        try:
            # The handshake bounds each socket operation, not the whole of it.
            _within_deadline(None, httpcore.ConnectTimeout)
        except httpcore.ConnectTimeout:
            stream.close()
            raise
        return _DeadlineStream(stream)

    def get_extra_info(self, info: str) -> object:
        return self._stream.get_extra_info(info)


# At most this many name lookups run at once. The SDK only ever resolves the
# API host (and a proxy host), so the cap is reached only while lookups stall.
_DNS_LOOKUP_LIMIT = 4

# One entry of socket.getaddrinfo(); typeshed narrows it differently by version.
_AddrInfo = tuple[int, int, int, str, tuple[object, ...]]


class _Lookup:
    """One ``getaddrinfo`` in flight, shared by every attempt that needs it."""

    def __init__(self) -> None:
        self.finished = threading.Event()
        self.infos: Sequence[_AddrInfo] = []
        self.error: BaseException | None = None


_lookups: dict[tuple[str, int], _Lookup] = {}
_lookups_changed = threading.Condition()


def _start_lookup(host: str, port: int, seconds: float | None) -> _Lookup:
    """The lookup in flight for ``host``/``port``, started if there is none.

    An attempt whose lookup is already running waits on that one rather than
    starting another thread, so a stalled resolver costs one thread per name,
    and at most _DNS_LOOKUP_LIMIT in all: past it, an attempt waits for a slot
    until its deadline.
    """
    key = (host, port)
    ends = None if seconds is None else time.monotonic() + seconds
    with _lookups_changed:
        while key not in _lookups and len(_lookups) >= _DNS_LOOKUP_LIMIT:
            left = None if ends is None else ends - time.monotonic()
            if left is not None and left <= 0:
                raise httpcore.ConnectTimeout(
                    f"resolving {host} did not start in time: "
                    f"{_DNS_LOOKUP_LIMIT} lookups are still running"
                )
            _lookups_changed.wait(left)
        lookup = _lookups.get(key)
        if lookup is not None:
            return lookup
        lookup = _lookups[key] = _Lookup()

    def resolve() -> None:
        try:
            lookup.infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except BaseException as exc:  # handed to the waiting attempts
            lookup.error = exc
        finally:
            lookup.finished.set()
            with _lookups_changed:
                del _lookups[key]
                _lookups_changed.notify_all()

    try:
        threading.Thread(target=resolve, name="keenable-dns", daemon=True).start()
    except BaseException as exc:
        # No thread will ever finish this lookup: take it back out so it does
        # not hold a slot or strand the attempts already waiting on it.
        lookup.error = exc
        lookup.finished.set()
        with _lookups_changed:
            if _lookups.get(key) is lookup:
                del _lookups[key]
            _lookups_changed.notify_all()
        raise httpcore.ConnectError(f"could not start resolving {host}: {exc}") from exc
    return lookup


def _resolve_within(host: str, port: int, seconds: float | None) -> Sequence[_AddrInfo]:
    """``getaddrinfo`` for a TCP connection, given up on after ``seconds``.

    ``getaddrinfo`` takes no timeout, so a stalled resolver would hold the
    attempt past its deadline. The lookup runs on a daemon thread, shared with
    any other attempt resolving the same name (see _start_lookup); when the
    deadline passes first, only that lookup is left behind, never a connection.
    """
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    ends = None if seconds is None else time.monotonic() + seconds
    lookup = _start_lookup(host, port, seconds)
    left = None if ends is None else max(0.0, ends - time.monotonic())
    if not lookup.finished.wait(left):
        raise httpcore.ConnectTimeout(f"resolving {host} did not finish in time")
    if lookup.error is not None:
        raise httpcore.ConnectError(str(lookup.error)) from lookup.error
    return lookup.infos


class _DeadlineBackend(httpcore.NetworkBackend):
    """httpcore's network backend, bounded by the attempt's deadline.

    Outside a deadline-bound attempt it is the wrapped backend unchanged.
    Inside one, the name lookup, the connect, the TLS handshake and every read
    and write share what is left of the attempt, so a server that trickles
    bytes, or a resolver that stalls, cannot hold the attempt past it.
    """

    def __init__(self, backend: httpcore.NetworkBackend) -> None:
        self._backend = backend

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        if _ATTEMPT_ENDS.get() is None:
            return _DeadlineStream(
                self._backend.connect_tcp(
                    host, port, timeout, local_address, socket_options
                )
            )
        infos = _resolve_within(
            host, port, _within_deadline(timeout, httpcore.ConnectTimeout)
        )
        if not infos:
            raise httpcore.ConnectError(f"{host} has no address")
        # The order socket.create_connection would try them in; each connect
        # gets an address literal, so the wrapped backend does no lookup.
        last_error: Exception | None = None
        for info in infos:
            address = str(info[4][0])
            try:
                return _DeadlineStream(
                    self._backend.connect_tcp(
                        address,
                        port,
                        _within_deadline(timeout, httpcore.ConnectTimeout),
                        local_address,
                        socket_options,
                    )
                )
            except httpcore.ConnectError as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:  # pragma: no cover - the SDK never uses a socket path
        return _DeadlineStream(
            self._backend.connect_unix_socket(
                path,
                _within_deadline(timeout, httpcore.ConnectTimeout),
                socket_options,
            )
        )

    def sleep(self, seconds: float) -> None:
        self._backend.sleep(seconds)


def _bound_by_deadline(client: httpx.Client) -> bool:
    """Put _DeadlineBackend under every connection pool of ``client``.

    Covers the default transport and the proxy transports httpx mounts from the
    environment. It relies on httpx's ``_transport``/``_mounts`` and httpcore's
    pool ``_network_backend``, which are private: when they are missing (a
    future httpx), it changes nothing and returns False, and a numeric timeout
    keeps httpx's per-phase meaning.
    """
    transports = [getattr(client, "_transport", None)]
    transports += list((getattr(client, "_mounts", None) or {}).values())
    bound = False
    for transport in transports:
        pool = getattr(transport, "_pool", None)
        backend = getattr(pool, "_network_backend", None)
        if not isinstance(backend, httpcore.NetworkBackend):
            continue
        if not isinstance(backend, _DeadlineBackend):
            pool._network_backend = _DeadlineBackend(backend)  # type: ignore[union-attr]
        bound = True
    return bound


class _SendOptions(TypedDict):
    """What _send_within passes on to ``httpx.Client.request``."""

    params: Mapping[str, str] | None
    json: Mapping[str, object] | None
    headers: httpx.Headers
    timeout: _CallTimeout
    follow_redirects: bool


def _send_within(
    client: httpx.Client,
    deadline: float | None,
    method: str,
    url: str,
    **kwargs: Unpack[_SendOptions],
) -> httpx.Response:
    """``client.request``, with the whole attempt ending by ``deadline`` seconds.

    The request runs on the caller's thread. The deadline is handed to
    _DeadlineBackend, which shortens every socket operation to what is left of
    it: connecting, sending, the response headers, the body and its end. The
    pool wait is bounded by the request's own timeout, which is the same
    number. Only a client prepared by _bound_by_deadline enforces it; for any
    other, ``deadline`` should be None.
    """
    if deadline is None:
        return client.request(method, url, **kwargs)
    token = _ATTEMPT_ENDS.set(time.monotonic() + deadline)
    try:
        return client.request(method, url, **kwargs)
    finally:
        _ATTEMPT_ENDS.reset(token)


def _backoff(retry: int, jitter: float | None = None) -> float:
    """The exponential backoff in seconds before retry number ``retry`` (0 first).

    0.5 s doubling up to 8 s, shortened by up to 25% of jitter so clients that
    failed together do not retry together. Kept in step with TS and Go.
    """
    # The exponent stops at 5 (16 s, past the cap): 2.0**1024 overflows a
    # float and would raise OverflowError on a long retry budget.
    base = min(_INITIAL_RETRY_DELAY * 2.0 ** min(retry, 5), _MAX_RETRY_DELAY)
    return base * (1 - 0.25 * (random.random() if jitter is None else jitter))


def _is_retryable(error: BaseException) -> bool:
    """Whether sending the same request again can succeed.

    The API's ``retryable`` decides when it sent one; otherwise 408, 429 and
    5xx are retryable, and so are network failures and timeouts, but not a
    refused redirect.
    """
    if isinstance(error, KeenableAPIError):
        if error.retryable is not None:
            return error.retryable
        return error.status_code in (408, 429) or error.status_code >= 500
    return isinstance(error, KeenableConnectionError) and not isinstance(
        error, _RedirectError
    )


def _retry_delay(error: Exception, retry: int) -> float | None:
    """Seconds to wait before retrying after ``error``, or None not to retry.

    A target error other than ``target_timeout`` and a ``payment_*`` error are
    never retried (see ``_never_retried``). Otherwise whether to retry is
    :func:`_is_retryable`. A ``Retry-After`` over a minute is not waited out.
    """
    if not _is_retryable(error):
        return None
    if isinstance(error, KeenableAPIError) and _never_retried(error):
        return None
    if isinstance(error, KeenableAPIError) and error.retry_after_seconds is not None:
        wait = float(error.retry_after_seconds)
        return wait if wait <= _MAX_RETRY_AFTER_WAIT else None
    return _backoff(retry)


def _never_retried(error: KeenableAPIError) -> bool:
    """An error the SDK does not retry, even when the API marks it retryable.

    A target error other than ``target_timeout``: the API has already tried
    the site, and a site that is down or answered 429 gains nothing from more
    reads. A ``payment_*`` error: this SDK cannot pay, and an x402 payment may
    already have settled. The error keeps the API's ``retryable``.
    """
    code = error.code or ""
    if code.startswith("payment_"):
        return True
    return error.type == "target_error" and code != "target_timeout"


def _rate_limited(error: Exception) -> bool:
    """A 429: the API refused the request before acting on it."""
    return isinstance(error, KeenableAPIError) and error.status_code == 429


def _check_max_retries(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise KeenableInvalidRequestError(
            f"max_retries must be a non-negative integer, got {value!r}",
            param="max_retries",
        )
    return value


class _Unset(enum.Enum):
    """Marks a ``timeout`` the caller did not pass, as distinct from ``None``."""

    TOKEN = 0


_UNSET = _Unset.TOKEN


def _check_client_timeout(
    value: float | httpx.Timeout | None,
) -> float | httpx.Timeout | None:
    """Validate a timeout: ``None`` (no deadline) and ``httpx.Timeout`` pass."""
    if value is None or isinstance(value, httpx.Timeout):
        return value
    return _check_timeout(value)


# The longest timeout honoured, in seconds: the longest a JavaScript timer can
# wait, so the TypeScript SDK can keep it too. Longer ones are treated as this
# (a socket timeout past a C timeval would raise OverflowError anyway).
_MAX_TIMEOUT = 2_147_483.647


def _check_timeout(value: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise KeenableInvalidRequestError(
            f"timeout must be a positive number of seconds, got {value!r}",
            param="timeout",
        )
    return min(value, _MAX_TIMEOUT)


# An HTTP header name is a token (RFC 9110 section 5.6.2).
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")


def _check_headers(headers: Mapping[str, str], where: str) -> dict[str, str]:
    """Refuse a header httpx would fail to send, before anything is sent.

    Otherwise the failure is a transport error, which is retried although it
    can never succeed.
    """
    for name, value in headers.items():
        if not isinstance(name, str) or not _HEADER_NAME.fullmatch(name):
            raise KeenableInvalidRequestError(
                f"{where} has an invalid header name: {name!r}", param="headers"
            )
        if not isinstance(value, str) or any(c in value for c in "\r\n\x00"):
            raise KeenableInvalidRequestError(
                f"{where} has an invalid value for {name!r}: a header value is a "
                "string without CR, LF or NUL",
                param="headers",
            )
    return dict(headers)


class _BaseClient:
    """Shared configuration for the sync and async clients."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float | httpx.Timeout | None = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        default_headers: Mapping[str, str] | None = None,
        client_source: str = "Keenable SDK",
    ) -> None:
        key = api_key if api_key is not None else environ.get("KEENABLE_API_KEY")
        self._api_key = (key or "").strip() or None
        self._base_url = _resolve_base_url(base_url)
        self._client_source = client_source
        self._timeout = _check_client_timeout(timeout)
        self._max_retries = _check_max_retries(max_retries)
        self._default_headers = _check_headers(default_headers or {}, "default_headers")

    @property
    def keyless(self) -> bool:
        """True when no API key is configured and the public tier is in use."""
        return self._api_key is None

    def _headers(
        self, extra: Mapping[str, str] | None = None, *, json: bool = False
    ) -> httpx.Headers:
        """The SDK's headers, then ``default_headers``, then the call's.

        The API key is always the configured one, so a stray header cannot
        send a different key or turn a keyless call keyed.
        """
        headers = httpx.Headers(
            {
                "Accept": "application/json",
                "User-Agent": f"keenable-python/{__version__}",
                # The public tier rejects requests without this header.
                "X-Keenable-Title": self._client_source,
            }
        )
        for source in (
            self._default_headers,
            _check_headers(extra or {}, "extra_headers"),
        ):
            for name, value in source.items():
                if name.lower() != "x-api-key":
                    headers[name] = value
        if self._api_key is not None:
            headers["X-API-Key"] = self._api_key
        if json:
            headers["Content-Type"] = "application/json"
        return headers

    def _url(self, endpoint: str) -> str:
        """The endpoint URL: its ``/public`` variant when keyless and it has one."""
        keyless = self.keyless and endpoint in _PUBLIC_VARIANT
        suffix = "/public" if keyless else ""
        return f"{self._base_url}/v1/{endpoint}{suffix}"

    def _keyed_url(self, path: str, what: str, version: str = "v1") -> str:
        """The URL of an endpoint that takes only a key: keyless, nothing is
        sent and the missing-key error names ``what`` needs the key."""
        if self.keyless:
            raise KeenableAuthError(
                f"Keenable: {what} an API key. "
                "Pass api_key or set KEENABLE_API_KEY; create one at "
                "https://app.keenable.ai/console/api-keys. (code: missing_api_key)",
                401,
                code="missing_api_key",
                type="authentication_error",
                retryable=False,
            )
        return f"{self._base_url}/{version}/{path}"

    def _monitors_url(self, path: str) -> str:
        """A Monitors URL. Monitors need a key: keyless, nothing is sent."""
        return self._keyed_url(path, "Monitors need")

    def _call_settings(
        self, timeout: float | httpx.Timeout | None, max_retries: int | None
    ) -> tuple[_CallTimeout, int]:
        """The per-call timeout (or the client's) and retry budget."""
        call_timeout: _CallTimeout = (
            _check_client_timeout(timeout)
            if timeout is not None
            else self._call_default_timeout()
        )
        retries = (
            _check_max_retries(max_retries)
            if max_retries is not None
            else self._max_retries
        )
        return call_timeout, retries

    def _call_default_timeout(self) -> _CallTimeout:
        return self._timeout


class Keenable(_BaseClient):
    """Synchronous client for the Keenable web search API.

    Keyless by default: with no API key the client calls the public endpoints,
    which are rate limited per hour. Pass ``api_key`` (or set
    ``KEENABLE_API_KEY``) to lift that limit. Create a key at
    https://app.keenable.ai/console/api-keys.

    Example:
        >>> from keenable import Keenable
        >>> keenable = Keenable()
        >>> results = keenable.search("cerebras inference benchmarks")
        >>> print(results.to_context())

    The client can be reused across calls and is safe to keep for the lifetime
    of your process. Use it as a context manager (or call :meth:`close`) to
    release the underlying connection pool.

    Args:
        api_key: Falls back to ``KEENABLE_API_KEY``; omit it for the free tier.
        base_url: Falls back to ``KEENABLE_API_URL``.
        timeout: Deadline in seconds for each attempt, or an
            ``httpx.Timeout``; ``None`` means no deadline. With your own
            ``client``, that client's timeout applies unless you pass this.
        max_retries: How many times to retry a failed request (default 2,
            ``0`` turns retries off). Connection errors, timeouts, 408, 429
            and 5xx are retried, unless the API says the error is not
            retryable. A target error other than ``target_timeout`` and a
            ``payment_*`` error are never retried, even when the API marks
            them retryable; the error keeps the API's ``retryable``. The wait
            is the API's ``Retry-After`` when it sent one, else exponential
            backoff from 0.5 s to 8 s with jitter. A
            ``Retry-After`` over 60 s (such as the keyless hourly cap) is not
            waited out: the error is raised at once. With a key,
            ``fetch()`` is retried only on a 429: after any other failure a
            page may already have been read and billed, and sending the call
            again would bill it again.
        default_headers: Headers sent with every request.
        client_source: Name this client reports as its traffic source. Leave it
            alone unless you are building an integration on top of this SDK and
            want your own attribution.
        client: Bring your own ``httpx.Client`` (proxies, transport). A numeric
            ``timeout`` then keeps httpx's per-phase meaning: the SDK can only
            bound the whole attempt on the client it creates.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float | httpx.Timeout | None | _Unset = _UNSET,
        max_retries: int = DEFAULT_MAX_RETRIES,
        default_headers: Mapping[str, str] | None = None,
        client_source: str = "Keenable SDK",
        client: httpx.Client | None = None,
    ) -> None:
        super().__init__(
            api_key,
            base_url=base_url,
            timeout=DEFAULT_TIMEOUT if isinstance(timeout, _Unset) else timeout,
            max_retries=max_retries,
            default_headers=default_headers,
            client_source=client_source,
        )
        # A client you pass keeps its own timeout unless you set one here.
        self._use_client_timeout = client is not None and isinstance(timeout, _Unset)
        self._client = client or httpx.Client(timeout=self._timeout)
        self._owns_client = client is None
        # A number bounds the whole attempt only on the client created here:
        # the SDK cannot reach into a client you pass, so there it keeps
        # httpx's per-phase meaning.
        self._bounds_attempts = self._owns_client and _bound_by_deadline(self._client)
        self._monitors_v1 = LegacyMonitors(self)
        self._monitors_v1_warned = False
        self.monitors = Monitors(self)
        """Keenable Monitors: standing searches that report new results."""

    @property
    def monitors_v1(self) -> LegacyMonitors:
        """The v1 Monitors API (``/v1/monitors``).

        Deprecated: v1 is removed on 9 March 2027. Use :attr:`monitors`
        (Live Monitors v2), which returns :class:`LiveMonitor`. The first
        access on a client emits a :class:`DeprecationWarning`.
        """
        if not self._monitors_v1_warned:
            self._monitors_v1_warned = True
            warnings.warn(_MONITORS_V1_DEPRECATED, DeprecationWarning, stacklevel=2)
        return self._monitors_v1

    @monitors_v1.setter
    def monitors_v1(self, value: LegacyMonitors) -> None:
        self._monitors_v1 = value

    def _monitors_request(
        self,
        call: _Call,
        *,
        timeout: float | httpx.Timeout | None,
        max_retries: int | None,
        extra_headers: Mapping[str, str] | None,
    ) -> tuple[JSONObject, str | None]:
        headers = {**(call.headers or {}), **(extra_headers or {})}
        return self._request(
            call.path,
            json=call.json,
            params=call.params,
            timeout=timeout,
            max_retries=max_retries,
            extra_headers=headers,
            method=call.method,
            url=self._keyed_url(call.path, "Monitors need", call.version),
            safe=call.safe,
            on_response=call.record,
        )

    def _call_default_timeout(self) -> _CallTimeout:
        return httpx.USE_CLIENT_DEFAULT if self._use_client_timeout else self._timeout

    def __enter__(self) -> Keenable:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP connection pool."""
        if self._owns_client:
            self._client.close()

    def _request(
        self,
        endpoint: str,
        *,
        json: Mapping[str, object] | None = None,
        params: Mapping[str, str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
        method: str | None = None,
        url: str | None = None,
        safe: bool = True,
        on_response: Callable[[httpx.Response], None] | None = None,
    ) -> tuple[JSONObject, str | None]:
        """Send a request, retrying what can be retried, and decode the body.

        Every transport concern lives here: endpoint selection, headers,
        timeout, retries, error translation and decoding.
        """
        call_timeout, retries = self._call_settings(timeout, max_retries)
        headers = self._headers(extra_headers, json=json is not None)
        retry = 0
        while True:
            try:
                with _transport_errors(call_timeout):
                    response = _send_within(
                        self._client,
                        _attempt_deadline(call_timeout)
                        if self._bounds_attempts
                        else None,
                        method or ("GET" if json is None else "POST"),
                        url or self._url(endpoint),
                        params=params,
                        json=json,
                        headers=headers,
                        timeout=call_timeout,
                        # Never follow: httpx would carry X-API-Key to the
                        # host a redirect names.
                        follow_redirects=False,
                    )
                decoded = _decode(response)
                if on_response is not None:
                    on_response(response)
                return decoded
            except KeenableError as error:
                delay = (
                    _retry_delay(error, retry)
                    if retry < retries and (safe or _rate_limited(error))
                    else None
                )
                if delay is None:
                    raise
                time.sleep(delay)
                retry += 1

    def search(
        self,
        query: str,
        *,
        mode: Literal["pro", "realtime"] | None = None,
        site: str | None = None,
        exclude_domains: Iterable[str] | None = None,
        published_after: str | None = None,
        published_before: str | None = None,
        acquired_after: str | None = None,
        acquired_before: str | None = None,
        snippet_max_length: int | None = None,
        max_results: int | None = None,
        query_time: str | None = None,
        objective: str | None = None,
        disable_cards: bool | None = None,
        moderation: Literal["moderate", "strict"] | None = None,
        max_images: int | None = None,
        session_id: str | None = None,
        client_model: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> SearchResponse:
        """Search the web and return ranked results with page text.

        Args:
            query: What to look for. Describe the ideal page in natural
                language ("blog post comparing React and Vue performance")
                rather than typing keywords; the index is semantic.
            mode: Search mode. ``"pro"`` does deeper retrieval.
                ``"realtime"`` gives the fastest response, for
                latency-sensitive agent loops. ``None`` (the default) sends
                no mode, so your organization's default search mode applies:
                ``"pro"`` unless Keenable set another for your organization.
            site: Restrict results to one domain, e.g. ``"arxiv.org"``.
            exclude_domains: Never return results from these hosts and their
                subdomains. Any iterable of strings; a lone string is one host.
            published_after: Keep pages published on or after ``YYYY-MM-DD``.
            published_before: Keep pages published on or before ``YYYY-MM-DD``.
            acquired_after: Keep pages Keenable indexed on or after
                ``YYYY-MM-DD``. Use this for "what is new since ..." queries,
                where the publication date is unreliable or missing.
            acquired_before: Keep pages indexed on or before ``YYYY-MM-DD``.
            snippet_max_length: Cap the characters of page text per result.
            max_results: How many results to return, 1 to 50. The API
                default is 10.
            query_time: Search the index as it stood at this moment; pages
                newer than it are excluded. It sets no lower bound, so it is
                not a recency filter: use ``published_after`` for that.
                Accepts an ISO 8601 datetime, ``YYYY-MM-DD``, or an offset
                back from now such as ``"7d"`` (as of 7 days ago).
            objective: What the search is for, in two or three natural
                sentences: the facts a useful page must contain, the task
                context the query leaves out, the sources to prefer or
                exclude, and what is already known. Up to 1,000 characters.
                The ranker scores results for it together with the query;
                retrieval reads only the query, so keep the key words there.
                It does not change the price.
            disable_cards: ``True`` returns ordinary web pages in place of
                Keenable's cards, results Keenable writes for queries such as
                prices, exchange rates or company facts (their URLs expire
                after one day). Default ``False``. Works in ``"pro"`` and
                ``"realtime"`` modes. With ``mode`` unset, the organization's
                default mode must be ``"pro"`` or ``"realtime"``; set ``mode``
                explicitly to be sure.
            moderation: Filter unsafe results: ``"moderate"`` or ``"strict"``
                removes results a safety model judges unsafe at that level,
                so a search can return fewer results or none. ``None`` (the
                default) is no moderation. Works in ``"pro"`` and
                ``"realtime"`` modes, and not when the query is a URL or with
                ``query_time``; the API rejects it there. With ``mode`` unset,
                the organization's default mode must be ``"pro"`` or
                ``"realtime"``; set ``mode`` explicitly to be sure.
            max_images: How many images to return per result, 0 to 25. Each
                result's ``images`` then holds up to that many ``{"url",
                "alt"}`` entries. ``None`` (the default) sends nothing, so
                the API default applies.
            session_id: Your own ID for grouping related requests, such as
                one agent run's searches and fetches. Sent as the
                ``X-Keenable-Session-Id`` header. Printable ASCII; the API
                keeps the first 128 characters. To send it on every call, put
                the header in ``default_headers``.
            client_model: The exact, versioned ID of the model making the
                call, such as ``"claude-opus-5-5"``, ``"gpt-5.5"``,
                ``"gemini-2.5-pro"`` or ``"anthropic/claude-sonnet-4.5"``.
                Sent as the ``X-Keenable-Client-Model`` header, for Keenable's
                analytics only: it does not change the results or the price.
                Printable ASCII; leave it out if you don't know the exact ID
                (the API ignores placeholders and bare family names such as
                ``"unknown"`` or ``"claude"``, and still answers).
            timeout: Deadline in seconds (or an ``httpx.Timeout``) for each
                attempt of this call. ``None`` keeps the client's timeout.
            max_retries: Retry budget for this call; ``0`` turns retries off.
            extra_headers: Headers for this call, over ``default_headers``.

        Returns:
            A :class:`SearchResponse`; iterate it for results or call
            :meth:`SearchResponse.to_context` to build a prompt block.
        """
        payload = _search_payload(
            query,
            mode,
            site=site,
            exclude_domains=exclude_domains,
            published_after=published_after,
            published_before=published_before,
            acquired_after=acquired_after,
            acquired_before=acquired_before,
            snippet_max_length=snippet_max_length,
            max_results=max_results,
            query_time=query_time,
            objective=objective,
            disable_cards=disable_cards,
            moderation=moderation,
            max_images=max_images,
        )
        headers = _session_headers(extra_headers, session_id, client_model)
        body, request_id = self._request(
            _SEARCH,
            json=payload,
            timeout=timeout,
            max_retries=max_retries,
            extra_headers=headers,
        )
        return SearchResponse._from_json(body, query, request_id)

    def fetch(
        self,
        urls: str | Iterable[str],
        *,
        max_chars: int | None = None,
        prompt: str | None = None,
        schema: Mapping[str, object] | None = None,
        links: int | None = None,
        images: int | None = None,
        max_age_hours: float | None = None,
        session_id: str | None = None,
        client_model: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> FetchResponse:
        """Read pages as markdown with ``POST /v1/fetch``.

        ``results[i]`` is for ``urls[i]``: a :class:`Page`, with ``error`` set
        when that URL failed. The API checks every option and answers a bad
        one with a 400.

        Args:
            urls: ``http`` or ``https`` URLs; a lone string is one URL.
                Internal hosts and private addresses are refused before a
                request is sent. In a batch, a refused URL is not sent: it
                comes back in its position as an entry with ``status``
                ``"invalid_url"``, no ``id``, and ``error`` set as the API
                would (code ``private_url_not_allowed`` for a private
                target, else ``invalid_parameter``); the rest are sent, and
                the response ``status`` covers every entry. The call raises,
                sending nothing, when every URL is refused, when one is
                empty, has a control character or surrounding space, or is
                not a string, and when the batch is longer than the API
                allows (20 URLs, 10 without a key).
                With a URL held back, an error the API raises because every
                sent page failed the same way (``type`` ``"target_error"``)
                comes back as each sent URL's entry instead.
            max_chars: The most characters of content per page.
            prompt: Up to 2,000 characters; each page's ``content`` is then
                only an LLM's answer to it.
            schema: A JSON Schema; each page's answer is in ``Page.structured``.
            links: The most links per page to return.
            images: The most images per page to return.
            max_age_hours: Use a stored copy only if younger than this many
                hours (0 to 720); 0 reads every page live. -1 reads only the
                stored copy, of any age, never the live page: a page with no
                stored copy comes back with ``error`` set (404). Other negative
                values are refused with a 400. Unset uses a stored copy of any
                age, or reads live when there is none.
            session_id: Your own ID for grouping related requests, as in
                :meth:`search`.
            client_model: The exact ID of the model making the call, as in
                :meth:`search`.
            timeout: Deadline for each attempt of this call, as in
                :meth:`search`.
            max_retries: Retry budget for this call. With a key, only a 429 is
                retried: after a timeout, a lost connection or a 5xx a page
                may already have been read and billed, and a retry would bill
                it again.
            extra_headers: Headers for this call, over ``default_headers``.
        """
        payload, plan = _fetch_payload(
            urls,
            max_chars,
            prompt,
            schema,
            links,
            images,
            max_age_hours,
            self.keyless,
        )
        headers = _session_headers(extra_headers, session_id, client_model)
        try:
            body, request_id = self._request(
                _FETCH,
                json=payload,
                timeout=timeout,
                max_retries=max_retries,
                extra_headers=headers,
                # With a key, pages may have been read and billed already.
                safe=self.keyless,
            )
        except KeenableAPIError as error:
            if not _is_target_error(error, plan):
                raise
            body, request_id = _target_error_body(error, plan), error.request_id
        merged = _merge_fetch(body, plan, request_id)
        return FetchResponse._from_json(merged, plan.urls, request_id)

    def billing(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Billing:
        """Prices, and with an API key the balance, from ``GET /v1/billing``.

        Read-only and free. Without a key, ``prices`` are the public list
        prices and ``account`` is None. Amounts are numbers in US dollars.

        Args:
            timeout: Deadline for each attempt of this call, as in
                :meth:`search`.
            max_retries: Retry budget for this call, as in :meth:`search`.
            extra_headers: Headers for this call, over ``default_headers``.
        """
        body, request_id = self._request(
            _BILLING,
            timeout=timeout,
            max_retries=max_retries,
            extra_headers=extra_headers,
        )
        return Billing._from_json(body, request_id)

    def feedback(
        self,
        target: FeedbackTarget | Mapping[str, object],
        rating: FeedbackRating | str,
        *,
        results: Sequence[FeedbackResultLabel | Mapping[str, object]] | None = None,
        comment: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> str:
        """Tell Keenable whether a search, fetch, session, monitor or delivery
        helped, with ``POST /v1/feedback``. Returns the feedback's ``fbk_`` id.

        Example::

            response = keenable.search("rust async runtimes")
            first = response[0].id if len(response) else None
            labels = [{"id": first, "rating": "negative"}] if first else None
            keenable.feedback(
                {"type": "search", "id": response.id},
                "negative",
                results=labels,
                comment="#1 is from 2019." if len(response) else "No results.",
            )

        The same body sent again within 24 hours returns the first id, so a
        retry never stores it twice. The API checks every value; this SDK
        sends them as given, and ``None``, an empty ``results`` and ``""``
        are left out. Organizations with zero data retention cannot send
        feedback: the API answers 403 ``feedback_zdr_unsupported``.

        Args:
            target: ``{"type": ..., "id": ...}``. ``type`` is ``"search"``
                (``id`` is that response's ``srh_`` id), ``"fetch"`` (its
                ``fch_`` id; a Time Machine ``tmc_`` id works for either),
                ``"session"`` (your ``session_id``), ``"monitor"`` (``mon_``)
                or ``"delivery"`` (``dlv_``).
            rating: ``"positive"`` or ``"negative"``: did the target, as a
                whole, give you what you needed. For a session, did you
                finish the task with Keenable's help (send it once, at the
                end).
            results: Up to 100 ``{"id": ..., "rating": ...}`` verdicts on
                single results, for search, fetch and delivery targets, each
                id at most once. ``id`` is a result's ``id`` from that
                target: :attr:`SearchResult.id`, :attr:`Page.id` (a fetch),
                or a delivery result's ``id``. A verdict judges the result as
                shown: was the page relevant at that rank, and were the
                title and snippet right; say in ``comment`` which part was
                wrong. A result left out is not judged.
            comment: Up to 2,000 characters on what went wrong or right.
                Never put keys or other secrets in it: the API refuses
                them (``feedback_contains_secret``).
            timeout: Deadline for each attempt of this call, as in
                :meth:`search`.
            max_retries: Retry budget for this call, as in :meth:`search`.
            extra_headers: Headers for this call, over ``default_headers``.
        """
        payload = _feedback_payload(target, rating, results, comment)
        body, _ = self._request(
            _FEEDBACK,
            json=payload,
            timeout=timeout,
            max_retries=max_retries,
            extra_headers=extra_headers,
        )
        return _feedback_id(body)

    def identity(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Identity:
        """Who the API key belongs to, from ``GET /v1/auth/user``.

        Returns the organization the key bills to and the user who created
        it. Read-only and free. Needs an API key: without one, nothing is
        sent and :class:`KeenableAuthError` (code ``missing_api_key``) is
        raised. A key the API does not accept (``invalid_api_key``) or a
        revoked one (``credentials_forbidden``) raises it too.

        Args:
            timeout: Deadline for each attempt of this call, as in
                :meth:`search`.
            max_retries: Retry budget for this call, as in :meth:`search`.
            extra_headers: Headers for this call, over ``default_headers``.
        """
        url = self._keyed_url(_AUTH_USER, "identity() needs")
        body, request_id = self._request(
            _AUTH_USER,
            timeout=timeout,
            max_retries=max_retries,
            extra_headers=extra_headers,
            url=url,
        )
        return Identity._from_json(body, request_id)


class AsyncKeenable(_BaseClient):
    """Asynchronous client for the Keenable web search API.

    Mirrors :class:`Keenable` with awaitable methods and the same arguments.

    Example:
        >>> import asyncio
        >>> from keenable import AsyncKeenable
        >>> async def main():
        ...     async with AsyncKeenable() as keenable:
        ...         results = await keenable.search("wafer scale engine")
        ...         print(results.to_context())
        >>> asyncio.run(main())
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float | httpx.Timeout | None | _Unset = _UNSET,
        max_retries: int = DEFAULT_MAX_RETRIES,
        default_headers: Mapping[str, str] | None = None,
        client_source: str = "Keenable SDK",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            api_key,
            base_url=base_url,
            timeout=DEFAULT_TIMEOUT if isinstance(timeout, _Unset) else timeout,
            max_retries=max_retries,
            default_headers=default_headers,
            client_source=client_source,
        )
        self._use_client_timeout = client is not None and isinstance(timeout, _Unset)
        self._client = client or httpx.AsyncClient(timeout=self._timeout)
        self._owns_client = client is None
        self._monitors_v1 = LegacyAsyncMonitors(self)
        self._monitors_v1_warned = False
        self.monitors = AsyncMonitors(self)
        """Keenable Monitors, with awaitable methods."""

    @property
    def monitors_v1(self) -> LegacyAsyncMonitors:
        """The v1 Monitors API (``/v1/monitors``).

        Deprecated: v1 is removed on 9 March 2027. Use :attr:`monitors`
        (Live Monitors v2), which returns :class:`LiveMonitor`. The first
        access on a client emits a :class:`DeprecationWarning`.
        """
        if not self._monitors_v1_warned:
            self._monitors_v1_warned = True
            warnings.warn(_MONITORS_V1_DEPRECATED, DeprecationWarning, stacklevel=2)
        return self._monitors_v1

    @monitors_v1.setter
    def monitors_v1(self, value: LegacyAsyncMonitors) -> None:
        self._monitors_v1 = value

    async def _monitors_request(
        self,
        call: _Call,
        *,
        timeout: float | httpx.Timeout | None,
        max_retries: int | None,
        extra_headers: Mapping[str, str] | None,
    ) -> tuple[JSONObject, str | None]:
        headers = {**(call.headers or {}), **(extra_headers or {})}
        return await self._request(
            call.path,
            json=call.json,
            params=call.params,
            timeout=timeout,
            max_retries=max_retries,
            extra_headers=headers,
            method=call.method,
            url=self._keyed_url(call.path, "Monitors need", call.version),
            safe=call.safe,
            on_response=call.record,
        )

    def _call_default_timeout(self) -> _CallTimeout:
        return httpx.USE_CLIENT_DEFAULT if self._use_client_timeout else self._timeout

    async def __aenter__(self) -> AsyncKeenable:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP connection pool."""
        if self._owns_client:
            await self._client.aclose()

    async def _request(
        self,
        endpoint: str,
        *,
        json: Mapping[str, object] | None = None,
        params: Mapping[str, str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
        method: str | None = None,
        url: str | None = None,
        safe: bool = True,
        on_response: Callable[[httpx.Response], None] | None = None,
    ) -> tuple[JSONObject, str | None]:
        """Async counterpart of :meth:`Keenable._request`."""
        call_timeout, retries = self._call_settings(timeout, max_retries)
        headers = self._headers(extra_headers, json=json is not None)
        retry = 0
        while True:
            try:
                with _transport_errors(call_timeout):
                    # A number bounds the whole attempt, not only each phase.
                    response = await asyncio.wait_for(
                        self._client.request(
                            method or ("GET" if json is None else "POST"),
                            url or self._url(endpoint),
                            params=params,
                            json=json,
                            headers=headers,
                            timeout=call_timeout,
                            follow_redirects=False,
                        ),
                        _attempt_deadline(call_timeout),
                    )
                decoded = _decode(response)
                if on_response is not None:
                    on_response(response)
                return decoded
            except KeenableError as error:
                delay = (
                    _retry_delay(error, retry)
                    if retry < retries and (safe or _rate_limited(error))
                    else None
                )
                if delay is None:
                    raise
                await asyncio.sleep(delay)
                retry += 1

    async def search(
        self,
        query: str,
        *,
        mode: Literal["pro", "realtime"] | None = None,
        site: str | None = None,
        exclude_domains: Iterable[str] | None = None,
        published_after: str | None = None,
        published_before: str | None = None,
        acquired_after: str | None = None,
        acquired_before: str | None = None,
        snippet_max_length: int | None = None,
        max_results: int | None = None,
        query_time: str | None = None,
        objective: str | None = None,
        disable_cards: bool | None = None,
        moderation: Literal["moderate", "strict"] | None = None,
        max_images: int | None = None,
        session_id: str | None = None,
        client_model: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> SearchResponse:
        """Search the web. See :meth:`Keenable.search` for the arguments."""
        payload = _search_payload(
            query,
            mode,
            site=site,
            exclude_domains=exclude_domains,
            published_after=published_after,
            published_before=published_before,
            acquired_after=acquired_after,
            acquired_before=acquired_before,
            snippet_max_length=snippet_max_length,
            max_results=max_results,
            query_time=query_time,
            objective=objective,
            disable_cards=disable_cards,
            moderation=moderation,
            max_images=max_images,
        )
        headers = _session_headers(extra_headers, session_id, client_model)
        body, request_id = await self._request(
            _SEARCH,
            json=payload,
            timeout=timeout,
            max_retries=max_retries,
            extra_headers=headers,
        )
        return SearchResponse._from_json(body, query, request_id)

    async def fetch(
        self,
        urls: str | Iterable[str],
        *,
        max_chars: int | None = None,
        prompt: str | None = None,
        schema: Mapping[str, object] | None = None,
        links: int | None = None,
        images: int | None = None,
        max_age_hours: float | None = None,
        session_id: str | None = None,
        client_model: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> FetchResponse:
        """Read pages as markdown. See :meth:`Keenable.fetch` for the arguments."""
        payload, plan = _fetch_payload(
            urls,
            max_chars,
            prompt,
            schema,
            links,
            images,
            max_age_hours,
            self.keyless,
        )
        headers = _session_headers(extra_headers, session_id, client_model)
        try:
            body, request_id = await self._request(
                _FETCH,
                json=payload,
                timeout=timeout,
                max_retries=max_retries,
                extra_headers=headers,
                # With a key, pages may have been read and billed already.
                safe=self.keyless,
            )
        except KeenableAPIError as error:
            if not _is_target_error(error, plan):
                raise
            body, request_id = _target_error_body(error, plan), error.request_id
        merged = _merge_fetch(body, plan, request_id)
        return FetchResponse._from_json(merged, plan.urls, request_id)

    async def billing(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Billing:
        """Prices and, with a key, the account. See :meth:`Keenable.billing`."""
        body, request_id = await self._request(
            _BILLING,
            timeout=timeout,
            max_retries=max_retries,
            extra_headers=extra_headers,
        )
        return Billing._from_json(body, request_id)

    async def feedback(
        self,
        target: FeedbackTarget | Mapping[str, object],
        rating: FeedbackRating | str,
        *,
        results: Sequence[FeedbackResultLabel | Mapping[str, object]] | None = None,
        comment: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> str:
        """Rate a search, fetch, session, monitor or delivery and return the
        ``fbk_`` id. See :meth:`Keenable.feedback`."""
        payload = _feedback_payload(target, rating, results, comment)
        body, _ = await self._request(
            _FEEDBACK,
            json=payload,
            timeout=timeout,
            max_retries=max_retries,
            extra_headers=extra_headers,
        )
        return _feedback_id(body)

    async def identity(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Identity:
        """Who the API key belongs to. See :meth:`Keenable.identity`."""
        url = self._keyed_url(_AUTH_USER, "identity() needs")
        body, request_id = await self._request(
            _AUTH_USER,
            timeout=timeout,
            max_retries=max_retries,
            extra_headers=extra_headers,
            url=url,
        )
        return Identity._from_json(body, request_id)
