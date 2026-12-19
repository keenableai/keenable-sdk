"""Types and the request body for ``feedback()`` (``POST /v1/feedback``)."""

from __future__ import annotations

import json as jsonlib
from collections.abc import Mapping, Sequence
from typing import Literal, TypedDict

from ._json import JSONObject
from .errors import KeenableInvalidRequestError

FeedbackTargetType = Literal["search", "fetch", "session", "monitor", "delivery"]
"""What a feedback call rates. The API may add types: any string is sent."""

FeedbackRating = Literal["positive", "negative"]
"""A verdict. The API may add values: any string is sent."""


class FeedbackTarget(TypedDict):
    """The search, fetch, session, monitor or delivery being rated.

    ``id`` is a search's ``srh_`` id or a fetch's ``fch_`` id (a Time Machine
    ``tmc_`` id for either), your ``session_id``, a monitor's ``mon_`` id or a
    delivery's ``dlv_`` id.
    """

    type: FeedbackTargetType | str
    id: str


class FeedbackResultLabel(TypedDict):
    """A verdict on one result, named by its ``id``: a search result's or
    fetched page's ``id`` (``<target id>.<n>``) or a delivery result's ``id``.
    It judges the result as shown: was the page relevant at that rank, and
    were the title and snippet right. A result left out is not judged."""

    id: str
    rating: FeedbackRating | str


def _wire(entry: Mapping[str, object], keys: tuple[str, str]) -> dict[str, object]:
    """Only the wire fields of a target or label, so other keys the caller's
    mapping holds (a monitor's webhook secret) are never sent."""
    return {key: entry[key] for key in keys if key in entry}


def _feedback_payload(
    target: FeedbackTarget | Mapping[str, object],
    rating: FeedbackRating | str,
    results: Sequence[FeedbackResultLabel | Mapping[str, object]] | None,
    comment: str | None,
) -> JSONObject:
    """The request body. Values are sent as given for the API to judge; ``None``,
    an empty ``results`` and an empty ``comment`` are left out. A target sends
    only ``type`` and ``id``, a label only ``id`` and ``rating``."""
    if not isinstance(target, Mapping):
        raise KeenableInvalidRequestError(
            "feedback() needs a target such as "
            '{"type": "search", "id": response.id}, '
            f"got a {type(target).__name__}",
            param="target",
        )
    payload: dict[str, object] = {
        "target": _wire(target, ("type", "id")),
        "rating": rating,
    }
    if results is not None:
        if not isinstance(results, Sequence) or isinstance(
            results, (str, bytes, bytearray)
        ):
            raise KeenableInvalidRequestError(
                "results must be a list of {id, rating} dicts, "
                f"got a {type(results).__name__}",
                param="results",
            )
        labels = []
        for label in results:
            if not isinstance(label, Mapping):
                raise KeenableInvalidRequestError(
                    "each result must be a {id, rating} dict, "
                    f"got a {type(label).__name__}",
                    param="results",
                )
            labels.append(_wire(label, ("id", "rating")))
        if labels:
            payload["results"] = labels
    if comment is not None and comment != "":
        payload["comment"] = comment
    try:
        # Encoded as httpx encodes it (UTF-8, no ASCII escapes), so what
        # httpx cannot send, such as a lone surrogate, fails here.
        text = jsonlib.dumps(payload, allow_nan=False, ensure_ascii=False)
        text.encode("utf-8")
        decoded: JSONObject = jsonlib.loads(text)
    except (TypeError, ValueError) as exc:
        raise KeenableInvalidRequestError(
            f"could not encode the feedback request: {exc}. "
            "Pass JSON-encodable arguments."
        ) from exc
    return decoded


def _feedback_id(data: JSONObject) -> str:
    """The ``fbk_`` id from a 2xx body, or ``""`` when it sent none."""
    value = data.get("id")
    return value if isinstance(value, str) and value.strip() else ""
