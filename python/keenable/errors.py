"""Exceptions raised by the Keenable SDK."""

from __future__ import annotations

import re
from dataclasses import dataclass


class KeenableError(Exception):
    """Base class for every error raised by this SDK."""


class KeenableConnectionError(KeenableError):
    """The Keenable API could not be reached (DNS, TLS, timeout, ...)."""


class KeenableTimeoutError(KeenableConnectionError):
    """The Keenable API did not answer within the deadline (``timeout``).

    A :class:`KeenableConnectionError`, so code that catches that keeps working.
    """


@dataclass(frozen=True)
class RateLimitInfo:
    """The limit a 429 hit, from the API's ``limit`` object.

    ``scope`` is who the limit counts (``"organization"``, ``"ip"``,
    ``"payer"`` or ``"agent"``), ``window`` its length (``"second"`` or
    ``"hour"``), ``max`` the requests allowed per window and ``resets_at`` an
    ISO 8601 time when the window opens again. A field the API left out is
    ``None``.
    """

    scope: str | None = None
    window: str | None = None
    max: int | None = None
    resets_at: str | None = None


@dataclass(frozen=True)
class SpendLimitInfo:
    """The spend limit an API key reached, from a 402's ``spend_limit`` object.

    ``amount_usd`` is the limit in US dollars, ``period`` what it covers
    (``"day"``, ``"week"``, ``"month"``, ``"year"`` or ``"total"``; a newer API may send
    others) and
    ``resets_at`` the ISO 8601 time when it starts again, ``None`` when it does
    not. A field the API left out is ``None``.
    """

    amount_usd: float | None = None
    period: str | None = None
    resets_at: str | None = None


_MAX_SAFE_INTEGER = 2**53 - 1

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
    period = value.get("period")
    return SpendLimitInfo(
        amount_usd=_dollars(value.get("amount_usd")),
        period=period if isinstance(period, str) and period.strip() else None,
        resets_at=_iso_time(value.get("resets_at")),
    )


def _dollars(value: object) -> float | None:
    """A number above 0 and at most 2**53 - 1, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 < value <= _MAX_SAFE_INTEGER:  # Also NaN and infinity.
        return None
    return float(value)


class KeenableAPIError(KeenableError):
    """The Keenable API returned a non-2xx response.

    ``status_code`` is the HTTP status and ``body`` the decoded error message
    from the API when it sent one.

    The API's error body adds fields an agent can act on. Each is ``None``
    when the API did not send it, which is the case for older responses:

    - ``code``: a stable, machine-readable reason such as
      ``"rate_limit_per_second"`` or ``"target_blocked"``. Branch on this, not
      on the message.
    - ``type``: the error's category, one of ``"invalid_request_error"``,
      ``"authentication_error"``, ``"permission_error"``, ``"billing_error"``,
      ``"rate_limit_error"``, ``"target_error"`` (the page being fetched
      failed, not Keenable) or ``"api_error"``. Derived from the status and
      ``code`` when the API did not send it, so it is set on every response
      error.
    - ``error``: the API's short error title, e.g. ``"Rate limit exceeded"``.
    - ``fix``: one sentence on what to do next.
    - ``retryable``: whether sending the same request again can succeed.
    - ``retry_after_seconds``: how long to wait before retrying, from the
      body's ``retry_after_seconds`` or else the ``Retry-After`` header.
    - ``request_id``: quote it when reporting a problem.
    - ``param``: the request parameter a 400 is about.
    - ``docs_url``: the error's entry in the error reference,
      ``https://docs.keenable.ai/errors#<code>`` with ``_`` written as ``-``.
      Taken from the body when it is such a link, else built from ``code``;
      ``None`` when there is no code.
    - ``limit``: a :class:`RateLimitInfo` on 429s.
    - ``renews_at``: on a 402, the ISO 8601 time when the organization's free
      allowance renews, when the API sends it. Until then a retry returns the
      same 402, unless someone adds credits.
    - ``spend_limit``: a :class:`SpendLimitInfo` on a 402 with the code
      ``"api_key_spend_limit_reached"``: the limit set on this API key.
    - ``value`` and ``reason``: what a 400 error (code ``invalid_parameter``)
      rejected and why, when the API names it; ``param`` names the
      parameter. ``value`` is usually the entry as sent, but a size cap
      reports the list's size (``"2500 entries"`` or ``"more than 1000
      distinct hosts"``) or the first 64 characters of an over-long entry
      followed by ``"..."``.

    ``str(err)`` ends with ``(code: <code>)`` and ``(request_id: <id>)`` when
    the API sent them.
    """

    def __init__(
        self,
        message: str,
        status_code: int,
        body: str | None = None,
        *,
        code: str | None = None,
        type: str | None = None,
        error: str | None = None,
        fix: str | None = None,
        retryable: bool | None = None,
        retry_after_seconds: float | None = None,
        request_id: str | None = None,
        param: str | None = None,
        limit: RateLimitInfo | None = None,
        value: str | None = None,
        reason: str | None = None,
        docs_url: str | None = None,
        renews_at: str | None = None,
        spend_limit: SpendLimitInfo | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.body = body
        self.code = code
        self.type = type
        self.error = error
        self.fix = fix
        self.retryable = retryable
        self.retry_after_seconds = retry_after_seconds
        self.request_id = request_id
        self.param = param
        self.limit = limit
        self.value = value
        self.reason = reason
        self.docs_url = _docs_url(docs_url, code)
        self.renews_at = renews_at
        self.spend_limit = spend_limit


_DOCS_URL = re.compile(r"https://docs\.keenable\.ai/errors#[a-z0-9-]+")
_CODE = re.compile(r"[a-z0-9_]+")


def _docs_url(sent: str | None, code: str | None) -> str | None:
    """The error reference link: the body's when it is one, else from the code.

    Only a link into https://docs.keenable.ai/errors is passed on, so the error
    never carries another URL from the response.
    """
    if isinstance(sent, str) and _DOCS_URL.fullmatch(sent):
        return sent
    if isinstance(code, str) and _CODE.fullmatch(code):
        return "https://docs.keenable.ai/errors#" + code.replace("_", "-")
    return None


class KeenableAuthError(KeenableAPIError):
    """The API key was rejected (HTTP 401/403)."""


class KeenableRateLimitError(KeenableAPIError):
    """The rate limit was exceeded (HTTP 429).

    Keyless requests share a lower hourly cap. Setting ``KEENABLE_API_KEY``
    lifts it. Without a key, requests to some sites fail with the code
    ``public_domain_requires_api_key``, and only a key helps. Otherwise wait
    ``retry_after_seconds`` before retrying; ``limit`` says which limit was hit.
    """


class KeenableInsufficientCreditsError(KeenableAPIError):
    """The organization has no credits left, or the API key reached its own
    spend limit (HTTP 402).

    Retrying returns the same error until the free allowance renews, at
    ``renews_at`` when the API sends it, or credits are added. Also raised for
    a pay-per-request (x402) 402, which this SDK cannot pay: call the API with
    a key instead. The SDK does not expose billing links or payment offers.

    With the code ``"api_key_spend_limit_reached"`` the organization may still
    have credits: only this API key is stopped, until ``spend_limit.resets_at``
    or until an admin raises its limit. The message is then the API's own.
    """


KeenableCreditsError = KeenableInsufficientCreditsError
"""Alias of :class:`KeenableInsufficientCreditsError`, the name the docs use."""


class KeenableInvalidRequestError(KeenableError):
    """The arguments passed to the SDK are invalid; no request was sent.

    ``code`` is always ``"invalid_request"``, the same in every Keenable SDK.
    ``param`` names the argument at fault, spelled as the API spells it
    (``"query"``, ``"url"``, ``"max_retries"``, ``"base_url"``, ...), or is
    ``None`` when no single argument is.
    """

    code = "invalid_request"

    def __init__(self, *args: object, param: str | None = None):
        super().__init__(*args)
        self.param = param


class WebhookVerificationError(KeenableError):
    """A webhook delivery failed :func:`keenable.verify_webhook`.

    The signature did not match, a header was missing, the timestamp was too
    far from now, or the signed body was not a JSON object. Answer such a
    request with a 400 and do not act on it.
    """
