import asyncio

import httpx
from keenable import AsyncKeenable, Keenable


def test_delivery_and_idempotent_create():
    calls = []

    def handle(req):
        calls.append(req)
        if req.method == "POST":
            return httpx.Response(201, json={"id": "m", "query": "new plants"})
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "11",
                        "delivered_at": "2026-12-01T00:00:00Z",
                        "matches": [
                            {
                                "id": "h",
                                "url": "https://example.com",
                                "importance": "major",
                            }
                        ],
                    }
                ],
                "has_more": False,
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as hc:
        client = Keenable(api_key="test", client=hc)
        assert client.monitors.create("new plants").id == "m"
        assert (
            calls[0].headers["Idempotency-Key"] and calls[0].url.path == "/v2/monitors"
        )
        assert (
            client.monitors.deliveries("m", after="10").data[0].matches[0].importance
            == "major"
        )
        assert calls[1].url.params["after"] == "10"


def test_async_restore():
    async def run():
        def handle(req):
            assert req.method == "POST" and req.url.path == "/v2/monitors/m/restore"
            return httpx.Response(200, json={"id": "m", "query": "plants"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as hc:
            assert (
                await AsyncKeenable(api_key="test", client=hc).monitors.restore("m")
            ).id == "m"

    asyncio.run(run())
