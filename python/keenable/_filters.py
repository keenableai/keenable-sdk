"""The search filter set, declared once.

Three consumers read this table: the client builds its request payload from it,
the tool schema generates its ``properties`` from the tool-exposed rows, and the
tool dispatcher uses those same rows as its allow-list. Adding a filter is one
row here plus the keyword on ``search()``, instead of an edit in every consumer
that can silently fall out of step.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ._json import JSONObject, JSONValue
from .errors import KeenableInvalidRequestError


@dataclass(frozen=True)
class Filter:
    """One optional search filter, as sent to the API and shown to a model."""

    name: str
    """Wire name, and the keyword argument on ``search()``."""

    description: str
    """Shown to the model when the filter is exposed as a tool parameter."""

    json_type: str = "string"

    tool_exposed: bool = False
    """Whether a model may set this filter through the search tool. The subset
    is kept small: a model picks better from fewer knobs."""

    enum: tuple[str, ...] | None = None
    """The values the tool schema offers, when the filter takes a fixed set."""


SEARCH_FILTERS: tuple[Filter, ...] = (
    Filter(
        "site",
        "Optional. Restrict results to one domain, e.g. 'arxiv.org'.",
        tool_exposed=True,
    ),
    Filter(
        "exclude_domains",
        "Optional. Never return results from these hosts or their subdomains, "
        "e.g. 'pinterest.com'. Hosts only, no paths or wildcards. Up to 1,000.",
        json_type="array",
        tool_exposed=True,
    ),
    Filter(
        "published_after",
        "Optional. Only pages published on or after this date (YYYY-MM-DD).",
        tool_exposed=True,
    ),
    Filter(
        "published_before",
        "Optional. Only pages published on or before this date (YYYY-MM-DD).",
    ),
    Filter(
        "acquired_after",
        "Optional. Only pages indexed on or after this date (YYYY-MM-DD).",
    ),
    Filter(
        "acquired_before",
        "Optional. Only pages indexed on or before this date (YYYY-MM-DD).",
    ),
    Filter(
        "snippet_max_length",
        "Optional. Cap the characters of page text returned per result.",
        json_type="integer",
    ),
    Filter(
        "max_results",
        "Optional. How many results to return, 1 to 50. The API default is 10.",
        json_type="integer",
    ),
    Filter(
        "max_images",
        "Optional. How many images to return per result, 0 to 25.",
        json_type="integer",
    ),
    Filter(
        "query_time",
        "Optional. Search the index as it stood at this moment: pages newer "
        "than it are excluded. Not a recency filter (use published_after for "
        "that). An ISO 8601 datetime, YYYY-MM-DD, or an offset back from now "
        "such as '7d'.",
    ),
    Filter(
        "objective",
        "Strongly encouraged: always fill this in. Write 2-3 natural "
        "sentences, with no field labels and no line breaks, that cover: the "
        "facts, figures, dates or names a useful page would state (only ones "
        "you actually know; never guess); task context the query does not "
        "state (who, where, when, eligibility, date window); which kinds of "
        "sources count or must be excluded; what is already established from "
        "earlier steps; and what is still unknown. Do not paste the "
        "conversation. At most 1,000 characters.",
        tool_exposed=True,
    ),
    Filter(
        "disable_cards",
        "Optional. true returns ordinary web pages in place of Keenable's cards "
        "(results Keenable writes for prices, exchange rates or company facts, "
        "whose URLs expire after one day). Default false.",
        json_type="boolean",
        tool_exposed=True,
    ),
    Filter(
        "moderation",
        "Filter unsafe results: 'moderate' or 'strict'. Leave it out for no "
        "moderation. Not supported for a URL query unless exclude_domains is set.",
        tool_exposed=True,
        enum=("moderate", "strict"),
    ),
)

TOOL_FILTERS: tuple[Filter, ...] = tuple(f for f in SEARCH_FILTERS if f.tool_exposed)


def _schema(f: Filter) -> JSONObject:
    if f.json_type == "array":
        return {
            "type": "array",
            "items": {"type": "string"},
            "description": f.description,
        }
    schema: JSONObject = {"type": f.json_type, "description": f.description}
    if f.enum is not None:
        schema["enum"] = list(f.enum)
    return schema


def tool_properties() -> dict[str, dict[str, JSONValue]]:
    """The JSON-schema ``properties`` entries for the tool-exposed filters."""
    return {f.name: _schema(f) for f in TOOL_FILTERS}


def tool_filter_kwargs(args: Mapping[str, JSONValue]) -> JSONObject:
    """Keep only the filters the tool schema actually offers the model."""
    kwargs: JSONObject = {}
    for f in TOOL_FILTERS:
        value = args.get(f.name)
        # A model's None and "" are unset; search() would send a list's "" as [""].
        if f.json_type == "array":
            keep = value is not None and not (isinstance(value, str) and value == "")
        elif f.json_type == "boolean":
            # false is the default. search() rejects anything but a bool.
            keep = value is not None and value is not False and value != ""
        else:
            if f.enum is not None and value is not None and not isinstance(value, str):
                choices = " or ".join(f'"{v}"' for v in f.enum)
                raise KeenableInvalidRequestError(
                    f"{f.name} must be {choices}. Pass a JSON string, or leave it out.",
                    param=f.name,
                )
            keep = bool(value)
        if keep:
            kwargs[f.name] = value
    return kwargs
