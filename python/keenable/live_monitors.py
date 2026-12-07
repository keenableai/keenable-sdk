"""Live Monitors v2. Start a topic monitor, then read its deliveries in ID order."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, AsyncIterator, Iterator, Mapping
from uuid import uuid4

from .monitors import ListPage, _Call, _list, _metadata_query, _path, _query, _segment


@dataclass
class Schedule:
    every: str | None = None
    daily_at: str | None = None
    cron: str | None = None
    timezone: str | None = None


@dataclass
class Webhook:
    url: str
    events: list[str] = field(default_factory=list)
    secret: str | None = field(default=None, repr=False)


@dataclass
class Monitor:
    id: str
    query: str
    name: str | None = None
    status: str = "active"
    importance: str = "all"
    moderation: str = "moderate"
    max_matches: int = 100
    exclude_domains: list[str] | None = None
    snippet_max_length: int | None = None
    metadata: dict[str, str] | None = None
    schedule: Schedule | None = None
    webhook: Webhook | None = None
    last_delivery_at: str | None = None
    next_delivery_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    restorable_until: str | None = None
    paused_reason: str | None = None
    request_id: str | None = None


@dataclass
class Match:
    id: str
    url: str
    title: str | None = None
    published_at: str | None = None
    published_at_source: str | None = None
    acquired_at: str | None = None
    matched_at: str | None = None
    type: str | None = None
    importance: str | None = None
    kind: str | None = None
    snippet: str | None = None


@dataclass
class Delivery:
    id: str
    delivered_at: str
    matches: list[Match]
    truncated: bool = False
    webhook_status: str | None = None
    webhook_status_code: int | None = None
    source: str | None = None


@dataclass
class BulkResult:
    affected: list[str]
    not_found: list[str]
    secrets: dict[str, str] = field(default_factory=dict, repr=False)
    request_id: str | None = None


def _model(cls, obj, **overrides):
    values = {f.name: obj[f.name] for f in fields(cls) if f.name in obj}
    return cls(**(values | overrides))


def _monitor(obj, request_id=None):
    return _model(
        Monitor,
        obj,
        request_id=request_id,
        schedule=_model(Schedule, obj["schedule"]) if obj.get("schedule") else None,
        webhook=_model(Webhook, obj["webhook"]) if obj.get("webhook") else None,
    )


def _delivery(obj):
    return _model(Delivery, obj, matches=[_model(Match, m) for m in obj["matches"]])


def _resource(mid, *suffix):
    return _path(_segment("monitor_id", mid), *suffix)


class Monitors:
    def __init__(self, client):
        self._client = client

    def create(
        self,
        query: str,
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
            json={"query": query, **fields},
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
        call = _Call("PATCH", _resource(monitor_id), json=fields, safe=False)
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

    def update_many(
        self,
        *,
        set: Mapping[str, Any],
        ids: list[str] | None = None,
        filter: Mapping[str, Any] | None = None,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> BulkResult:
        call = _Call(
            "PATCH",
            _path(),
            json={
                k: v
                for k, v in {"set": set, "ids": ids, "filter": filter}.items()
                if v is not None
            },
            safe=False,
        )
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _model(BulkResult, data, request_id=rid)

    def delete_many(
        self,
        *,
        ids: list[str] | None = None,
        filter: Mapping[str, Any] | None = None,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> BulkResult:
        call = _Call(
            "DELETE",
            _path(),
            json={
                k: v for k, v in {"ids": ids, "filter": filter}.items() if v is not None
            },
            safe=False,
        )
        call.version = "v2"
        data, rid = self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _model(BulkResult, data, request_id=rid)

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
        query: str,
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
            json={"query": query, **fields},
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
        call = _Call("PATCH", _resource(monitor_id), json=fields, safe=False)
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

    async def update_many(
        self,
        *,
        set: Mapping[str, Any],
        ids: list[str] | None = None,
        filter: Mapping[str, Any] | None = None,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> BulkResult:
        call = _Call(
            "PATCH",
            _path(),
            json={
                k: v
                for k, v in {"set": set, "ids": ids, "filter": filter}.items()
                if v is not None
            },
            safe=False,
        )
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _model(BulkResult, data, request_id=rid)

    async def delete_many(
        self,
        *,
        ids: list[str] | None = None,
        filter: Mapping[str, Any] | None = None,
        timeout=None,
        max_retries: int | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> BulkResult:
        call = _Call(
            "DELETE",
            _path(),
            json={
                k: v for k, v in {"ids": ids, "filter": filter}.items() if v is not None
            },
            safe=False,
        )
        call.version = "v2"
        data, rid = await self._client._monitors_request(
            call, timeout=timeout, max_retries=max_retries, extra_headers=extra_headers
        )
        return _model(BulkResult, data, request_id=rid)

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
