"""Types for JSON as the API sends it."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Union

if sys.version_info >= (3, 10):
    from typing import TypeAlias
else:
    from typing_extensions import TypeAlias

if TYPE_CHECKING:
    JSONValue: TypeAlias = Union[
        str, int, float, bool, None, list["JSONValue"], dict[str, "JSONValue"]
    ]
else:
    # Not recursive at runtime, so typing.get_type_hints() resolves it from
    # any module without the name "JSONValue" in scope.
    JSONValue = Union[str, int, float, bool, None, list, dict]
"""Any value a JSON document can hold."""

JSONObject: TypeAlias = dict[str, JSONValue]
"""A JSON object."""
