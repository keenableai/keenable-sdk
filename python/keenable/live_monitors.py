"""Live Monitors v2. Start a topic monitor, then read its deliveries in ID order."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from typing import Any, AsyncIterator, Iterator, Mapping
from uuid import uuid4

from .monitors import ListPage, _Call, _list, _metadata_query, _path, _query, _segment


@dataclass
class Search:
    query: str
    objective: str | None = None
    exclude_domains: list[str] | None = None
    moderation: str | None = None


@dataclass
class Schedule:
    interval: str | None = None
    cron: str | None = None
    timezone: str | None = None


@dataclass
class Webhook:
    url: str
    events: list[str] = field(default_factory=list)
    headers: dict[str, str] | None = field(default=None, repr=False)
    secret: str | None = field(default=None, repr=False)


@dataclass
class Monitor:
    id: str
    search: Search
    name: str = ""
    status: str = "active"
    paused_reason: str | None = None
    schedule: Schedule | None = None
    webhook: Webhook | None = None
    max_results: int | None = 10
    min_importance: str = "regular"
    metadata: dict[str, str] | None = None
    last_delivery_at: str | None = None
    next_delivery_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    restorable_until: str | None = None
    request_id: str | None = None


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


@dataclass
class Delivery:
    id: str
    delivered_at: str
    results: list[Result]
    truncated: bool = False
    next_cursor: str | None = None
    next_url: str | None = None
    reason: str | None = None
    webhook_status: str | None = None
    webhook_status_code: int | None = None


def _model(cls, obj, **overrides):
    values = {f.name: obj[f.name] for f in fields(cls) if f.name in obj}
    return cls(**(values | overrides))


def _monitor(obj, request_id=None):
    return _model(
        Monitor,
        obj,
        request_id=request_id,
        search=_model(Search, obj.get("search") or {"query": ""}),
        schedule=_model(Schedule, obj["schedule"]) if obj.get("schedule") else None,
        webhook=_model(Webhook, obj["webhook"]) if obj.get("webhook") else None,
    )


def _delivery(obj):
    return _model(
        Delivery,
        obj,
        results=[_model(Result, r) for r in obj.get("results") or []],
    )


def _wire(value):
    if is_dataclass(value) and not isinstance(value, type):
        return {
            k: _wire(v)
            for k, v in asdict(value).items()
            if v is not None and v != [] and k != "secret"
        }
    return value


def _body(values):
    return {k: _wire(v) for k, v in values.items()}


def _resource(mid, *suffix):
    return _path(_segment("monitor_id", mid), *suffix)


class Monitors:
    def __init__(self, client):
        self._client = client

    def create(
        self,
        search: Search | Mapping[str, Any],
        *,
        idempotency_key: str | None = None,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
        **fields,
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

    def list(
        self,
        *,
        status: str | None = None,
        name: str | None = None,
        metadata: Mapping[str, str] | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ListPage[Monitor]:
        call = _Call(
            "GET",
            _path(),
            params=_query(status=status, name=name, cursor=cursor, limit=limit)
            | _metadata_query(metadata),
        )
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _list(data, rid, _monitor)

    def get(
        self,
        monitor_id: str,
        *,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call("GET", _resource(monitor_id))
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def update(
        self,
        monitor_id: str,
        *,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
        **fields,
    ) -> Monitor:
        call = _Call("PATCH", _resource(monitor_id), json=_body(fields), safe=False)
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def deliveries(
        self,
        monitor_id: str,
        *,
        after: str | None = None,
        limit: int | None = None,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ListPage[Delivery]:
        call = _Call(
            "GET",
            _resource(monitor_id, "deliveries"),
            params=_query(after=after, limit=limit),
        )
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _list(data, rid, _delivery)

    def pause(
        self,
        monitor_id: str,
        *,
        timeout=None,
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
        timeout=None,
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
        timeout=None,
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
        timeout=None,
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
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call("POST", _resource(monitor_id, "trigger"), json=None, safe=False)
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    def list_all(self, **options) -> Iterator[Monitor]:
        while True:
            page = self.list(**options)
            for monitor in page.data:
                yield monitor
            if not page.has_more or not page.next_cursor:
                return
            options["cursor"] = page.next_cursor


class AsyncMonitors:
    def __init__(self, client):
        self._client = client

    async def create(
        self,
        search: Search | Mapping[str, Any],
        *,
        idempotency_key: str | None = None,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
        **fields,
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

    async def list(
        self,
        *,
        status: str | None = None,
        name: str | None = None,
        metadata: Mapping[str, str] | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ListPage[Monitor]:
        call = _Call(
            "GET",
            _path(),
            params=_query(status=status, name=name, cursor=cursor, limit=limit)
            | _metadata_query(metadata),
        )
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _list(data, rid, _monitor)

    async def get(
        self,
        monitor_id: str,
        *,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call("GET", _resource(monitor_id))
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    async def update(
        self,
        monitor_id: str,
        *,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
        **fields,
    ) -> Monitor:
        call = _Call("PATCH", _resource(monitor_id), json=_body(fields), safe=False)
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    async def deliveries(
        self,
        monitor_id: str,
        *,
        after: str | None = None,
        limit: int | None = None,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ListPage[Delivery]:
        call = _Call(
            "GET",
            _resource(monitor_id, "deliveries"),
            params=_query(after=after, limit=limit),
        )
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _list(data, rid, _delivery)

    async def pause(
        self,
        monitor_id: str,
        *,
        timeout=None,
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
        timeout=None,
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
        timeout=None,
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
        timeout=None,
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
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Monitor:
        call = _Call("POST", _resource(monitor_id, "trigger"), json=None, safe=False)
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _monitor(data, rid)

    async def list_all(self, **options) -> AsyncIterator[Monitor]:
        while True:
            page = await self.list(**options)
            for monitor in page.data:
                yield monitor
            if not page.has_more or not page.next_cursor:
                return
            options["cursor"] = page.next_cursor
