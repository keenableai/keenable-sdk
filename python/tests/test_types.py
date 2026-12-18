"""Public annotations resolve at runtime, as serializers and validators read them."""

from __future__ import annotations

import dataclasses
import sys
import types
import typing

import pytest

import keenable

# Before 3.10 the "X | None" annotations cannot be evaluated at all.
pytestmark = pytest.mark.skipif(
    sys.version_info < (3, 10), reason="X | None annotations need Python 3.10"
)


@pytest.mark.parametrize(
    "cls",
    [
        getattr(keenable, name)
        for name in keenable.__all__
        if dataclasses.is_dataclass(getattr(keenable, name))
    ],
)
def test_every_public_dataclass_has_resolvable_hints(cls: type) -> None:
    typing.get_type_hints(cls)


def test_json_object_resolves_where_only_it_is_imported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = types.ModuleType("only_json_object")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(
        "from __future__ import annotations\n"
        "from keenable import JSONObject\n"
        "class Holder:\n"
        "    raw: JSONObject\n",
        module.__dict__,
    )
    hints = typing.get_type_hints(module.__dict__["Holder"])
    assert typing.get_origin(hints["raw"]) is dict


def test_search_response_keeps_its_positional_order() -> None:
    warnings = [keenable.SearchWarning("c", "p", "m")]
    usage: keenable.JSONObject = {"sku": "search"}
    response = keenable.SearchResponse("q", [], None, {}, "req", warnings, usage)
    assert (response.request_id, response.warnings, response.usage, response.id) == (
        "req",
        warnings,
        usage,
        None,
    )


POSITIONAL_FIELDS: list[tuple[type, list[str]]] = [
    (
        keenable.SearchResponse,
        ["query", "results", "mode", "raw", "request_id", "warnings", "usage", "id"],
    ),
    (
        keenable.SearchResult,
        ["title", "url", "snippet", "description", "published_at", "acquired_at"]
        + ["raw", "id"],
    ),
    (keenable.FetchResponse, ["results", "request_id", "id"]),
    (
        keenable.Page,
        ["url", "title", "content", "description", "author", "published_at", "raw"]
        + ["truncated", "total_chars", "image", "favicon", "links", "images"]
        + ["structured", "answer_error", "stale", "usage", "error", "id"],
    ),
]


@pytest.mark.parametrize(("cls", "released"), POSITIONAL_FIELDS)
def test_released_fields_keep_their_positions(cls: type, released: list[str]) -> None:
    names = [f.name for f in dataclasses.fields(cls)]
    assert names[: len(released)] == released
