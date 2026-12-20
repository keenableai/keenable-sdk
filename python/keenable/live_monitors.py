"""Live Monitors v2. Start a topic monitor, then read its deliveries in ID order."""

from __future__ import annotations

import builtins
import sys
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from dataclasses import Field, asdict, dataclass, field, fields, is_dataclass
from typing import (
    TYPE_CHECKING,
    ClassVar,
    Literal,
    Protocol,
    TypedDict,
    TypeVar,
    Union,
    cast,
)
from uuid import uuid4

if sys.version_info >= (3, 11):
    from typing import Unpack
else:
    from typing_extensions import Unpack

from ._json import JSONObject
from .errors import KeenableAPIError
from .models import Money
from .monitors import (
    ListPage,
    Timeout,
    _Call,
    _list,
    _metadata_query,
    _path,
    _query,
    _segment,
)

if TYPE_CHECKING:
    from .client import AsyncKeenable, Keenable


# _typeshed.DataclassInstance, which pdoc cannot import at runtime.
class _Dataclass(Protocol):
    __dataclass_fields__: ClassVar[dict[str, Field[object]]]


_M = TypeVar("_M", bound=_Dataclass)

LIVE: Literal["live"] = "live"
"""The ``schedule`` that delivers each result as soon as it is found."""

Importance = Literal["regular", "notable", "major"]
DeliveryOrder = Literal["asc", "desc"]
"""The order of :meth:`deliveries`: ``"asc"`` oldest first, ``"desc"`` newest first."""


@dataclass
class Search:
    query: str
    objective: str | None = None
    exclude_domains: list[str] | None = None
    moderation: str | None = None


@dataclass
class Schedule:
    """A delivery every ``interval`` (``"6h"``, ``"90m"``; from 5m), or at the
    times of ``cron`` in ``timezone`` (``UTC`` when not sent). Pass
    ``"live"`` instead of a ``Schedule`` for live delivery; leave the schedule
    out on create for a delivery every 10 minutes."""

    interval: str | None = None
    cron: str | None = None
    timezone: str | None = None


ScheduleValue = Union[Schedule, Literal["live"]]
"""A schedule as the API sends it: a :class:`Schedule` or ``"live"``."""


@dataclass
class Webhook:
    url: str
    events: list[str] = field(default_factory=list)
    headers: dict[str, str] | None = field(default=None, repr=False)
    secret: str | None = field(default=None, repr=False)


@dataclass
class Day:
    """One UTC day of a monitor's deliveries."""

    date: str
    """The day, as ``YYYY-MM-DD``."""
    deliveries: int = 0
    """Deliveries made that day, including those with no results."""
    results: int = 0
    """Results delivered that day."""
    spend: Money | None = None
    """What that day's deliveries cost."""


@dataclass
class Activity:
    """Counts over the past seven days, from ``activity=True``."""

    active: int = 0
    """Active monitors in scope: the organization's on a list, this one (1 or
    0) on :meth:`Monitors.get`."""
    empty: int = 0
    """Deliveries with no results."""
    with_matches: int = 0
    """Deliveries with at least one result."""
    by_importance: dict[str, int] = field(default_factory=dict)
    """Results delivered, by importance; one with none is left out."""
    days: list[Day] = field(default_factory=list)
    """The monitor's last 14 UTC days, oldest first. Only on
    :meth:`Monitors.get`; empty on a server that predates it."""


@dataclass
class PageActivity:
    """One monitor's counts on a list page, from ``activity=True``."""

    deliveries_7d: int = 0
    """Deliveries over the past seven days."""
    last_matches: int | None = None
    """Results in the latest delivery; ``None`` before its first."""
    days: list[Day] = field(default_factory=list)
    """The last 14 UTC days, oldest first; empty on a server that predates
    it."""


@dataclass
class Monitor:
    id: str
    search: Search
    name: str = ""
    status: str = "active"
    """``active``, ``paused`` or ``deleted``."""
    paused_reason: str | None = None
    schedule: ScheduleValue | None = None
    """``"live"`` or a :class:`Schedule`; ``None`` only when the API sent none."""
    webhook: Webhook | None = None
    max_results: int | None = 10
    snippet_max_length: int | None = None
    """Most characters of a result's snippet, 180 to 10,000; ``None`` keeps
    the snippet's own length."""
    min_importance: str = "regular"
    """``regular``, ``notable`` or ``major``."""
    metadata: dict[str, str] | None = None
    last_delivery_at: str | None = None
    next_delivery_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    deleted_at: str | None = None
    """When it was deleted, on a deleted monitor."""
    restorable_until: str | None = None
    """Until when :meth:`Monitors.restore` brings it back, on a deleted
    monitor."""
    request_id: str | None = None
    deduplicate: bool = True
    activity: Activity | None = None
    """Counts and days, with ``activity=True`` on :meth:`Monitors.get`."""


@dataclass
class MonitorList(ListPage[Monitor]):
    """A page of monitors; ``activity=True`` adds the two fields below."""

    data: list[Monitor]
    has_more: bool
    next_cursor: str | None
    raw: JSONObject = field(default_factory=dict, repr=False)
    request_id: str | None = None
    activity: Activity | None = None
    """The organization's totals over the past seven days. Only on the first
    page."""
    page_activity: dict[str, PageActivity] = field(default_factory=dict)
    """Counts for each monitor on this page, by monitor id."""


@dataclass
class Result:
    id: str
    url: str
    title: str = ""
    snippet: str = ""
    published_at: str | None = None
    acquired_at: str | None = None
    matched_at: str | None = None
    importance: str = "regular"
    duplicates: int = 0
    duplicate_of: str | None = None
    source_url: str | None = None


@dataclass
class UsageItem:
    sku: str
    quantity: int
    price: Money


@dataclass
class Usage:
    """What a delivery was billed: one item per SKU, and the total."""

    items: list[UsageItem]
    total: Money


def _delivery_query(
    after: str | None, before: str | None, order: str | None, limit: int | None
) -> dict[str, str]:
    params = _query(after=after, limit=limit)
    if before is not None:
        params["before"] = before
    if order is not None:
        params["order"] = order
    return params


@dataclass
class Delivery:
    id: str
    """``dlv_`` and a number, growing; pass the last one you got as ``after``
    (oldest first) or, with ``order="desc"``, as ``before``."""
    delivered_at: str
    results: list[Result]
    truncated: bool = False
    next_cursor: str | None = None
    next_url: str | None = None
    reason: str | None = None
    webhook_status: str | None = None
    webhook_status_code: int | None = None
    usage: Usage | None = None


@dataclass
class ResultPage:
    """The next results of one delivery, from :meth:`Monitors.delivery_page`."""

    results: list[Result]
    next_cursor: str | None = None
    next_url: str | None = None


@dataclass
class BulkUpdateResult:
    affected: list[str]
    not_found: list[str] = field(default_factory=list)
    secrets: list[JSONObject] = field(default_factory=list, repr=False)
    """``{"id", "webhook": {"secret"}}`` for each monitor given its first
    webhook."""


@dataclass
class BulkDeleteResult:
    affected: list[str]
    not_found: list[str] = field(default_factory=list)
    data: list[Monitor] = field(default_factory=list)
    """The deleted monitors."""


class MonitorFields(TypedDict, total=False):
    """The settings :meth:`Monitors.create` takes besides ``search``."""

    name: str
    schedule: Schedule | Mapping[str, str] | Literal["live"]
    webhook: Webhook | Mapping[str, object] | None
    max_results: int | None
    snippet_max_length: int | None
    min_importance: Importance
    deduplicate: bool
    metadata: Mapping[str, str]


class MonitorChanges(MonitorFields, total=False):
    """The fields :meth:`Monitors.update` changes; the rest keep their values."""

    search: Search | Mapping[str, object]
    status: Literal["active", "paused"]


class _ListOptions(TypedDict, total=False):
    """What :meth:`Monitors.list_all` passes on to :meth:`Monitors.list`."""

    status: str | None
    name: str | None
    metadata: Mapping[str, str] | None
    cursor: str | None
    limit: int | None
    timeout: Timeout
    max_retries: int | None
    extra_headers: Mapping[str, str] | None


def _no_activity(options: Mapping[str, object]) -> None:
    if "activity" in options:
        raise TypeError(
            "list_all() got an unexpected keyword argument 'activity': "
            "activity counts are on list() and get()"
        )


def _model(cls: type[_M], obj: Mapping[str, object], **overrides: object) -> _M:
    values = {f.name: obj[f.name] for f in fields(cls) if f.name in obj}
    return cls(**(values | overrides))


def _schedule(value: object) -> ScheduleValue | None:
    if value == LIVE:
        return LIVE
    if isinstance(value, Mapping):
        return _model(Schedule, value)
    return None


# The casts below type what the decoders take on trust, as they always have;
# they check nothing at runtime.
_Object = Mapping[str, object]


def _count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _day(value: object) -> Day | None:
    if not isinstance(value, Mapping) or not isinstance(value.get("date"), str):
        return None
    spend = value.get("spend")
    return Day(
        date=cast(str, value["date"]),
        deliveries=_count(value.get("deliveries")),
        results=_count(value.get("results")),
        spend=Money._from_json(spend) if isinstance(spend, Mapping) else None,
    )


def _days(value: object) -> list[Day]:
    if not isinstance(value, list):
        return []
    return [day for day in map(_day, value) if day is not None]


def _activity(value: object) -> Activity | None:
    if not isinstance(value, Mapping):
        return None
    by_importance = value.get("by_importance")
    return Activity(
        active=_count(value.get("active")),
        empty=_count(value.get("empty")),
        with_matches=_count(value.get("with_matches")),
        by_importance={
            k: v
            for k, v in (
                by_importance.items() if isinstance(by_importance, Mapping) else ()
            )
            if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
        },
        days=_days(value.get("days")),
    )


def _page_activity(value: object) -> dict[str, PageActivity]:
    if not isinstance(value, Mapping):
        return {}
    last: object
    out: dict[str, PageActivity] = {}
    for key, entry in value.items():
        if not isinstance(key, str) or not isinstance(entry, Mapping):
            continue
        last = entry.get("last_matches")
        out[key] = PageActivity(
            deliveries_7d=_count(entry.get("deliveries_7d")),
            last_matches=_count(last)
            if isinstance(last, int) and not isinstance(last, bool)
            else None,
            days=_days(entry.get("days")),
        )
    return out


def _monitor(obj: Mapping[str, object], request_id: str | None = None) -> Monitor:
    return _model(
        Monitor,
        obj,
        activity=_activity(obj.get("activity")),
        request_id=request_id or obj.get("request_id"),
        search=_model(Search, cast(_Object, obj.get("search") or {"query": ""})),
        schedule=_schedule(obj.get("schedule")),
        webhook=_model(Webhook, cast(_Object, obj["webhook"]))
        if obj.get("webhook")
        else None,
    )


def _results(value: object) -> list[Result]:
    if value is not None and not isinstance(value, list):
        raise ValueError("delivery results must be a list")
    return [_model(Result, r) for r in (value or [])]


def _usage(value: object) -> Usage | None:
    if not isinstance(value, Mapping):
        return None
    items = value.get("items")
    return Usage(
        items=[
            UsageItem(
                sku=str(item.get("sku") or ""),
                quantity=int(item.get("quantity") or 0),
                price=Money._from_json(item.get("price")),
            )
            for item in (items if isinstance(items, list) else [])
            if isinstance(item, Mapping)
        ],
        total=Money._from_json(value.get("total")),
    )


def _delivery(obj: Mapping[str, object]) -> Delivery:
    return _model(
        Delivery,
        obj,
        results=_results(obj.get("results")),
        usage=_usage(obj.get("usage")),
    )


class _Malformed(Exception):
    """A 2xx body without a field the SDK needs; never carries the body."""


_READ_ADVICE = "Retry the request. If it keeps failing, confirm KEENABLE_API_URL."
_WRITE_ADVICE = (
    "The change may have been applied: read the monitors with list() or get() "
    "before you send it again."
)


def _request_id(obj: Mapping[str, object], header: str | None) -> str | None:
    value = obj.get("request_id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return header


R = TypeVar("R")


def _checked(
    call: _Call,
    obj: JSONObject,
    header: str | None,
    decode: Callable[[JSONObject, str | None], R],
) -> R:
    request_id = _request_id(obj, header)
    try:
        return decode(obj, request_id)
    except _Malformed as exc:
        advice = _READ_ADVICE if call.safe else _WRITE_ADVICE
        raise KeenableAPIError(
            f"Unexpected response from the Keenable API: {exc}. {advice}",
            call.status,
            request_id=request_id,
        ) from None


def _result_page(obj: Mapping[str, object], request_id: str | None) -> ResultPage:
    results = obj.get("results")
    if not isinstance(results, list):
        raise _Malformed("results must be a list")
    return _model(ResultPage, obj, results=_results(results))


def _ids(obj: Mapping[str, object], key: str) -> list[str]:
    value = obj.get(key)
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise _Malformed(f"{key} must be a list of IDs")
    return list(value)


def _optional_list(obj: Mapping[str, object], key: str) -> list[JSONObject]:
    value = obj.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise _Malformed(f"{key} must be a list")
    return cast("list[JSONObject]", list(value))


_T = TypeVar("_T")


def _monitor_page(obj: JSONObject, request_id: str | None) -> MonitorList:
    page = _page(_monitor)(obj, request_id)
    return MonitorList(
        data=page.data,
        has_more=page.has_more,
        next_cursor=page.next_cursor,
        raw=page.raw,
        request_id=page.request_id,
        activity=_activity(obj.get("activity")),
        page_activity=_page_activity(obj.get("page_activity")),
    )


def _page(
    item: Callable[[JSONObject], _T],
) -> Callable[[JSONObject, str | None], ListPage[_T]]:
    def decode(obj: JSONObject, request_id: str | None) -> ListPage[_T]:
        rows = obj.get("data")
        if not isinstance(rows, list):
            raise _Malformed("data must be a list")
        if not all(isinstance(row, dict) for row in rows):
            raise _Malformed("each entry of data must be an object")
        return _list(obj, request_id, item)

    return decode


def _bulk_update(obj: Mapping[str, object], request_id: str | None) -> BulkUpdateResult:
    return BulkUpdateResult(
        affected=_ids(obj, "affected"),
        not_found=_ids(obj, "not_found"),
        secrets=_optional_list(obj, "secrets"),
    )


def _bulk_delete(obj: Mapping[str, object], request_id: str | None) -> BulkDeleteResult:
    return BulkDeleteResult(
        affected=_ids(obj, "affected"),
        not_found=_ids(obj, "not_found"),
        data=[_monitor(m, request_id) for m in _optional_list(obj, "data")],
    )


def _wire(value: object) -> object:
    if is_dataclass(value) and not isinstance(value, type):
        return {
            k: _wire(v)
            for k, v in asdict(value).items()
            if v is not None and (v != [] or k == "exclude_domains") and k != "secret"
        }
    if isinstance(value, Mapping):
        return {k: _wire(v) for k, v in value.items()}
    return value


def _body(values: Mapping[str, object]) -> dict[str, object]:
    return {k: _wire(v) for k, v in values.items()}


def _resource(mid: str, *suffix: str) -> str:
    return _path(_segment("monitor_id", mid), *suffix)


class Monitors:
    def __init__(self, client: Keenable) -> None:
        self._client = client

    def create(
        self,
        search: Search | Mapping[str, object],
        *,
        idempotency_key: str | None = None,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
        **fields: Unpack[MonitorFields],
    ) -> Monitor:
        call = _Call(
            "POST",
            _path(),
            json=_body({"search": search, **fields}),
            headers={"Idempotency-Key": idempotency_key or str(uuid4())},
        )
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def create_many(
        self,
        monitors: Sequence[Mapping[str, object]],
        *,
        idempotency_key: str | None = None,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> builtins.list[Monitor]:
        call = _Call(
            "POST",
            _path(),
            json={"monitors": [_body(m) for m in monitors]},
            version="v2",
            safe=True,
            headers={"Idempotency-Key": idempotency_key or str(uuid4())},
        )
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return [_monitor(m, rid) for m in cast("list[JSONObject]", data["data"])]

    def update_many(
        self,
        selector: Mapping[str, object],
        changes: MonitorChanges,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> BulkUpdateResult:
        call = _Call(
            "PATCH",
            _path(),
            json={**selector, "set": _body(changes)},
            version="v2",
            safe=False,
        )
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _checked(call, data, rid, _bulk_update)

    def delete_many(
        self,
        selector: Mapping[str, object],
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> BulkDeleteResult:
        call = _Call("DELETE", _path(), json=dict(selector), version="v2", safe=False)
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _checked(call, data, rid, _bulk_delete)

    def list(
        self,
        *,
        status: str | None = None,
        name: str | None = None,
        metadata: Mapping[str, str] | None = None,
        activity: bool | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> MonitorList:
        call = _Call(
            "GET",
            _path(),
            params=_query(
                status=status,
                name=name,
                activity=activity or None,
                cursor=cursor,
                limit=limit,
            )
            | _metadata_query(metadata),
        )
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _checked(call, data, rid, _monitor_page)

    def get(
        self,
        monitor_id: str,
        *,
        activity: bool | None = None,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call(
            "GET", _resource(monitor_id), params=_query(activity=activity or None)
        )
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def update(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
        **fields: Unpack[MonitorChanges],
    ) -> Monitor:
        call = _Call("PATCH", _resource(monitor_id), json=_body(fields), safe=False)
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def delivery_page(
        self,
        monitor_id: str,
        delivery_id: str,
        cursor: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ResultPage:
        call = _Call(
            "GET",
            _resource(monitor_id, "deliveries", _segment("delivery_id", delivery_id)),
            params={"cursor": cursor},
            version="v2",
        )
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _checked(call, data, rid, _result_page)

    def deliveries(
        self,
        monitor_id: str,
        *,
        after: str | None = None,
        before: str | None = None,
        order: DeliveryOrder | None = None,
        limit: int | None = None,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ListPage[Delivery]:
        """List a monitor's deliveries of the last 10 days.

        By default (``order="asc"``) oldest first: page with ``after``, the id
        of the last delivery you got. With ``order="desc"`` newest first: page
        with ``before``. The API refuses ``after`` with ``"desc"`` and
        ``before`` without it (``400 invalid_request``).
        """
        call = _Call(
            "GET",
            _resource(monitor_id, "deliveries"),
            params=_delivery_query(after, before, order, limit),
        )
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _checked(call, data, rid, _page(_delivery))

    def pause(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call(
            "PATCH", _resource(monitor_id), json={"status": "paused"}, safe=False
        )
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def resume(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call(
            "PATCH", _resource(monitor_id), json={"status": "active"}, safe=False
        )
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def delete(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call("DELETE", _resource(monitor_id), json=None, safe=False)
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def restore(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call("POST", _resource(monitor_id, "restore"), json=None, safe=False)
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def trigger(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call("POST", _resource(monitor_id, "trigger"), json=None, safe=False)
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def list_all(self, **options: Unpack[_ListOptions]) -> Iterator[Monitor]:
        """Iterate over every monitor, page by page. It takes
        :meth:`list`'s options except ``activity``, which raises
        ``TypeError``: activity counts are on :meth:`list` and :meth:`get`."""
        _no_activity(options)
        return self._list_all(options)

    def _list_all(self, options: _ListOptions) -> Iterator[Monitor]:
        while True:
            page = self.list(**options)
            yield from page.data
            if not page.has_more or not page.next_cursor:
                return
            options["cursor"] = page.next_cursor


class AsyncMonitors:
    def __init__(self, client: AsyncKeenable) -> None:
        self._client = client

    async def create(
        self,
        search: Search | Mapping[str, object],
        *,
        idempotency_key: str | None = None,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
        **fields: Unpack[MonitorFields],
    ) -> Monitor:
        call = _Call(
            "POST",
            _path(),
            json=_body({"search": search, **fields}),
            headers={"Idempotency-Key": idempotency_key or str(uuid4())},
        )
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    async def create_many(
        self,
        monitors: Sequence[Mapping[str, object]],
        *,
        idempotency_key: str | None = None,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> builtins.list[Monitor]:
        call = _Call(
            "POST",
            _path(),
            json={"monitors": [_body(m) for m in monitors]},
            version="v2",
            safe=True,
            headers={"Idempotency-Key": idempotency_key or str(uuid4())},
        )
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return [_monitor(m, rid) for m in cast("list[JSONObject]", data["data"])]

    async def update_many(
        self,
        selector: Mapping[str, object],
        changes: MonitorChanges,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> BulkUpdateResult:
        call = _Call(
            "PATCH",
            _path(),
            json={**selector, "set": _body(changes)},
            version="v2",
            safe=False,
        )
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _checked(call, data, rid, _bulk_update)

    async def delete_many(
        self,
        selector: Mapping[str, object],
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> BulkDeleteResult:
        call = _Call("DELETE", _path(), json=dict(selector), version="v2", safe=False)
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _checked(call, data, rid, _bulk_delete)

    async def list(
        self,
        *,
        status: str | None = None,
        name: str | None = None,
        metadata: Mapping[str, str] | None = None,
        activity: bool | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> MonitorList:
        call = _Call(
            "GET",
            _path(),
            params=_query(
                status=status,
                name=name,
                activity=activity or None,
                cursor=cursor,
                limit=limit,
            )
            | _metadata_query(metadata),
        )
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _checked(call, data, rid, _monitor_page)

    async def get(
        self,
        monitor_id: str,
        *,
        activity: bool | None = None,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call(
            "GET", _resource(monitor_id), params=_query(activity=activity or None)
        )
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    async def update(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
        **fields: Unpack[MonitorChanges],
    ) -> Monitor:
        call = _Call("PATCH", _resource(monitor_id), json=_body(fields), safe=False)
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    async def delivery_page(
        self,
        monitor_id: str,
        delivery_id: str,
        cursor: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ResultPage:
        call = _Call(
            "GET",
            _resource(monitor_id, "deliveries", _segment("delivery_id", delivery_id)),
            params={"cursor": cursor},
            version="v2",
        )
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _checked(call, data, rid, _result_page)

    async def deliveries(
        self,
        monitor_id: str,
        *,
        after: str | None = None,
        before: str | None = None,
        order: DeliveryOrder | None = None,
        limit: int | None = None,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ListPage[Delivery]:
        """List a monitor's deliveries of the last 10 days.

        By default (``order="asc"``) oldest first: page with ``after``, the id
        of the last delivery you got. With ``order="desc"`` newest first: page
        with ``before``. The API refuses ``after`` with ``"desc"`` and
        ``before`` without it (``400 invalid_request``).
        """
        call = _Call(
            "GET",
            _resource(monitor_id, "deliveries"),
            params=_delivery_query(after, before, order, limit),
        )
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _checked(call, data, rid, _page(_delivery))

    async def pause(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call(
            "PATCH", _resource(monitor_id), json={"status": "paused"}, safe=False
        )
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    async def resume(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call(
            "PATCH", _resource(monitor_id), json={"status": "active"}, safe=False
        )
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    async def delete(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call("DELETE", _resource(monitor_id), json=None, safe=False)
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    async def restore(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call("POST", _resource(monitor_id, "restore"), json=None, safe=False)
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    async def trigger(
        self,
        monitor_id: str,
        *,
        timeout: Timeout = None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call("POST", _resource(monitor_id, "trigger"), json=None, safe=False)
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def list_all(self, **options: Unpack[_ListOptions]) -> AsyncIterator[Monitor]:
        """Iterate over every monitor. See :meth:`Monitors.list_all`."""
        _no_activity(options)
        return self._list_all(options)

    async def _list_all(self, options: _ListOptions) -> AsyncIterator[Monitor]:
        while True:
            page = await self.list(**options)
            for monitor in page.data:
                yield monitor
            if not page.has_more or not page.next_cursor:
                return
            options["cursor"] = page.next_cursor
