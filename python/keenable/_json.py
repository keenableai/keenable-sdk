"""Types for JSON as the API sends it."""

from __future__ import annotations

import sys
from typing import Union

if sys.version_info >= (3, 10):
    from typing import TypeAlias
else:
    from typing_extensions import TypeAlias

# Evaluated at runtime, so Union rather than | while 3.9 is supported.
JSONValue: TypeAlias = Union[
    str, int, float, bool, None, list["JSONValue"], dict[str, "JSONValue"]
]
"""Any value a JSON document can hold."""

JSONObject: TypeAlias = dict[str, JSONValue]
"""A JSON object."""
