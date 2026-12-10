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
