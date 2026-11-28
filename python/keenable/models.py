"""Typed results returned by the Keenable API."""

from __future__ import annotations

import math
import re
import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import urljoin, urlsplit

# Default budget for the `to_context()` renderers. Roughly 3k tokens: large
# enough that a handful of results keep their substance, small enough to sit in
# front of a user question without crowding out the rest of the prompt.
DEFAULT_CONTEXT_MAX_CHARS = 12_000

# Default per-result cap for `SearchResponse.to_context()`. Search snippets are
# often whole pages (4,000 to 13,000 characters); without a cap the first one
# or two results eat the budget and crowd out every other source.
DEFAULT_CONTEXT_MAX_SNIPPET_CHARS = 2_000


def _str_or_none(value: Any) -> str | None:
    """Return a non-empty string, or None for anything else (incl. "")."""
    if isinstance(value, str) and value.strip():
        return value
    return None


# The last Unix second with a four-digit year, 9999-12-31T23:59:59Z. A larger
# number is not a date the API sends (a millisecond value lands past it).
_MAX_UNIX_SECONDS = 253_402_300_799

# The largest integer every SDK holds exactly (JavaScript's Number.MAX_SAFE_INTEGER).
_MAX_SAFE_INTEGER = 2**53 - 1


def _timestamp_or_none(value: Any) -> str | None:
    """A date as the API sends it, as one ISO 8601 string, or None.

    Search sends ISO 8601 strings, kept as sent (when not blank). Fetch sends
    Unix seconds, which become ISO 8601 UTC to the second, such as
    ``"2024-05-01T12:00:00Z"``; a fraction is dropped. A number below 1 (the
    API omits an unknown date rather than send 0), past the year 9999, not
    finite, or a boolean is None, as is anything else.
    """
    if isinstance(value, str):
        return _str_or_none(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    seconds = math.floor(value)
    if not 1 <= seconds <= _MAX_UNIX_SECONDS:
        return None
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _bool_or_none(value: Any) -> bool | None:
    """A JSON boolean, or None for anything else (never ``bool()``)."""
    return value if isinstance(value, bool) else None


def _count_or_none(value: Any) -> int | None:
    """A whole number from 0 to 2**53 - 1, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None  # Also NaN and infinities.
    if not 0 <= value <= _MAX_SAFE_INTEGER:
        return None
    return int(value)


_DECIMAL = re.compile(r"-?[0-9]+(?:\.[0-9]{1,9})?")

_NANOS = 10**9


def _decimal_text(value: Any) -> str | None:
    """A plain decimal string as sent (``^-?[0-9]+(\\.[0-9]{1,9})?$``), else None."""
    if isinstance(value, str) and _DECIMAL.fullmatch(value):
        return value
    return None


def _money_amount(data: dict[str, Any]) -> str:
    """A Money's amount as an exact decimal string, never through a float.

    The body's ``amount`` when it is a plain decimal string (accepted, though
    the API sends a number), else its ``amount_decimal`` when it is one (what
    the API sends next to the number), else a finite number ``amount`` written
    with at most nine decimal places (a server without ``amount_decimal``),
    else ``"0"``.
    """
    amount = data.get("amount")
    text = _decimal_text(amount) or _decimal_text(data.get("amount_decimal"))
    if text is not None:
        return text
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        return "0"
    try:
        number = float(amount)
    except OverflowError:
        return "0"
    if not math.isfinite(number):
        return "0"
    text = f"{number:.9f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _to_nanos(amount: str) -> int:
    """A plain decimal string as an integer number of nano-dollars."""
    negative = amount.startswith("-")
    whole, _, fraction = amount.lstrip("-").partition(".")
    nanos = int(whole) * _NANOS + int(fraction.ljust(9, "0") or "0")
    return -nanos if negative else nanos


def _from_nanos(nanos: int) -> str:
    """Integer nano-dollars as a decimal string: no trailing zeros, ``"0"`` for zero."""
    sign = "-" if nanos < 0 else ""
    whole, fraction = divmod(abs(nanos), _NANOS)
    text = f"{whole}.{fraction:09d}".rstrip("0").rstrip(".")
    return "0" if text == "0" else sign + text


def _divide_nanos(nanos: int, quantity: int) -> int:
    """``nanos / quantity`` rounded to a whole nano, halves away from zero."""
    quotient, remainder = divmod(abs(nanos), quantity)
    if remainder * 2 >= quantity:
        quotient += 1
    return -quotient if nanos < 0 else quotient


def _str_or_empty(value: Any) -> str:
    """Return the string as sent, or "" for anything else (never ``str()``)."""
    return value if isinstance(value, str) else ""


def _collapse(text: str) -> str:
    """Squeeze runs of whitespace into single spaces.

    Snippets are raw page text and carry newlines. Left alone they collide with
    the blank line that separates rendered sources, so a model cannot tell where
    one source ends, and the character budget gets spent on layout.
    """
    return " ".join(text.split())


# Markup that means nothing to a model once the page is flattened into a prompt.
# The patterns are kept in step with the TypeScript and Go SDKs. Every repeated
# group has alternatives that start with different characters, so a match
# attempt never backtracks into itself, and each attempt stops at the next
# bracket or parenthesis: cleaning stays linear on hostile input.
#
# Image alt text may hold one level of [brackets] and the URL one level of
# (parentheses), as in Wikipedia's File_(1).png; a title rides along inside.
_MD_IMAGE = re.compile(
    r"!\[(?:[^\[\]\n]|\[[^\[\]\n]*\])*\]\((?:[^()\n]|\([^()\n]*\))*\)"
)
_HTML_IMAGE = re.compile(r"<img\b(?:[^<>\"']|\"[^\"\n]*\"|'[^'\n]*')*>", re.IGNORECASE)
_MD_LINK = re.compile(
    r"\[([^\[\]\n]*)\]\(((?:[^()\s]|\([^()\s]*\))*)(?:\s+\"[^\"\n]*\")?\)"
)
_URL_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_SPACE_RUN = re.compile(r"[ \t]+")
_ONLY_TABLE_RULE = re.compile(r"^[ \t|:-]*$")
# CommonMark: optional blockquote markers, then at most 3 spaces before a fence.
_FENCE = re.compile(r"^(?:[ \t]{0,3}>[ \t]?)*[ \t]{0,3}(`{3,}|~{3,})(.*)$")
_PLACEHOLDER = re.compile(r"\x00(\d+)\x00")
_WORD_CHAR = re.compile(r"[A-Za-z0-9_]")
_CODE_IDENT = re.compile(r"^[A-Za-z0-9_]*$")


def _resolve_link(match: re.Match[str], base_url: str) -> str:
    text, href = match.group(1), match.group(2)
    start = match.start()
    # `handlers[name](event)` and `fns[i]()` are code, not links. Ordinary
    # adjacent links like `docs[API](/api)` still resolve.
    if (
        start > 0
        and _WORD_CHAR.match(match.string[start - 1])
        and _CODE_IDENT.match(href)
    ):
        return match.group(0)
    # A code span inside the URL would not survive URL normalisation.
    if "\x00" in href:
        return match.group(0)
    if not text.strip():
        return ""
    if _URL_SCHEME.match(href):
        return match.group(0)
    if not href:
        return text
    try:
        base = urlsplit(base_url)
        if base.scheme not in ("http", "https") or not base.netloc:
            return text
        return f"[{text}]({urljoin(base_url, href)})"
    except ValueError:
        return text


def _protect_code_spans(line: str) -> tuple[str, list[str]]:
    """Swap inline code spans for placeholders the cleanup patterns skip.

    Opening and closing backtick runs must be the same length, so a shorter
    run inside a longer span (``a ` ![x](y)``) stays protected.
    """
    spans: list[str] = []
    if "\x00" in line:
        return line, spans

    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] != "`":
            out.append(line[i])
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        open_len = j - i
        k = j
        closer = -1
        while k < n:
            if line[k] != "`":
                k += 1
                continue
            end = k
            while end < n and line[end] == "`":
                end += 1
            if end - k == open_len:
                closer = end
                break
            k = end
        if closer < 0:
            out.append(line[i:j])
            i = j
            continue
        spans.append(line[i:closer])
        out.append(f"\x00{len(spans) - 1}\x00")
        i = closer
    return "".join(out), spans


def _restore_code_spans(text: str, spans: list[str]) -> str:
    if not spans:
        return text
    return _PLACEHOLDER.sub(lambda m: spans[int(m.group(1))], text)


def _is_table_delimiter(line: str) -> bool:
    return "|" in line and "-" in line and bool(_ONLY_TABLE_RULE.match(line.rstrip()))


def _cell_pipes(line: str) -> int:
    """How many ``|`` in ``line`` separate cells.

    A pipe after an odd run of backslashes (``\\|``, ``\\\\\\|``) is
    escaped; after an even run (``\\\\|``) the backslashes escape each other.
    """
    count = 0
    backslashes = 0
    for ch in line:
        if ch == "\\":
            backslashes += 1
            continue
        if ch == "|" and backslashes % 2 == 0:
            count += 1
        backslashes = 0
    return count


def _looks_like_row(line: str) -> bool:
    """Whether ``line`` has a row's shape on its own: ``| a | b |``.

    It must start and end with a cell pipe and hold at least two cells, so
    prose that merely starts with a pipe (``|x| is ...``) is not a row.
    """
    trimmed = line.strip(" \t\r")
    if not (trimmed.startswith("|") and trimmed.endswith("|")):
        return False
    body = trimmed[:-1]
    escapes = len(body) - len(body.rstrip("\\"))
    return escapes % 2 == 0 and _cell_pipes(trimmed) >= 3


def _table_cells(line: str) -> list[str]:
    """The non-empty cells of a table row, trimmed, with ``\\|`` read as ``|``."""
    cells: list[str] = []
    cell: list[str] = []
    backslashes = 0
    for ch in line:
        if ch == "|" and backslashes % 2 == 1:
            cell[-1] = "|"
        elif ch == "|":
            cells.append("".join(cell))
            cell = []
        else:
            cell.append(ch)
            backslashes = backslashes + 1 if ch == "\\" else 0
            continue
        backslashes = 0
    cells.append("".join(cell))
    return [c for c in (_SPACE_RUN.sub(" ", c).strip() for c in cells) if c]


def _clean_context_text(text: str, base_url: str) -> str:
    """Strip markup a model cannot use from page text bound for a prompt.

    Markdown images and ``<img>`` tags are removed. Links with an absolute URL
    are kept as written; relative links are resolved against ``base_url`` (the
    page the text came from), or reduced to their text when that is not
    possible. Markdown tables are flattened: delimiter rows (``|---|:-:|``)
    are dropped, and each row becomes its non-empty cells joined with " · "
    and ended with ";" (``\\|`` is a literal pipe), so rows stay apart once
    whitespace is collapsed; a row left with no cells is dropped. A line is
    a row when it sits under another row or over a delimiter row, or has a
    row's shape on its own (``| a | b |``). Fenced
    code blocks and inline code spans are left alone, and so is
    ``name[i](x)``, which is code rather than a link. Other lines are tidied
    only if they changed: runs of spaces squeezed, and the line dropped if
    nothing but pipes and dashes is left. Text without images, links or tables
    is returned unchanged.
    """
    lines = text.split("\n")
    out: list[str] = []
    fence: str | None = None
    in_table = False
    for i, line in enumerate(lines):
        marker = _FENCE.match(line)
        if fence is not None:
            out.append(line)
            if (
                marker
                and marker.group(1)[0] == fence[0]
                and len(marker.group(1)) >= len(fence)
                and not marker.group(2).strip()
            ):
                fence = None
            continue
        if marker and not (marker.group(1)[0] == "`" and "`" in marker.group(2)):
            fence = marker.group(1)
            in_table = False
            out.append(line)
            continue
        if _is_table_delimiter(line):
            in_table = True
            continue

        protected, spans = _protect_code_spans(line)
        cleaned = _HTML_IMAGE.sub("", _MD_IMAGE.sub("", protected))
        cleaned = _MD_LINK.sub(lambda m: _resolve_link(m, base_url), cleaned)
        # A table row has a cell pipe and sits under another row or over a
        # delimiter row, or has a row's shape on its own (a snippet can start
        # below the header).
        if _cell_pipes(cleaned) and (
            in_table
            or (i + 1 < len(lines) and _is_table_delimiter(lines[i + 1]))
            or _looks_like_row(cleaned)
        ):
            in_table = True
            cells = _table_cells(cleaned)
            if cells:
                row = _restore_code_spans(" · ".join(cells), spans)
                out.append(row if row.endswith(";") else row + ";")
            continue
        in_table = False
        if cleaned == protected:
            out.append(line)
            continue
        rest = cleaned.lstrip(" \t")
        indent = cleaned[: len(cleaned) - len(rest)]
        cleaned = indent + _SPACE_RUN.sub(" ", rest).rstrip()
        if _ONLY_TABLE_RULE.match(cleaned):
            continue
        out.append(_restore_code_spans(cleaned, spans))
    return "\n".join(out)


def _cap_snippet(text: str, limit: int | None) -> str:
    """Cut ``text`` to ``limit`` characters at a word boundary, ending in "…".

    The cut falls at the last space at or before ``limit`` (a hard cut when
    there is none). Text at or under the limit is returned as is.
    """
    if limit is None or limit < 1 or len(text) <= limit:
        return text
    space = text.rfind(" ", 0, limit + 1)
    head = text[:space] if space > 0 else text[:limit]
    return head.rstrip() + "…"


def _context_block(header: str, body: str) -> str:
    """One rendered source: its header line, then its text."""
    return f"{header}\n{body}" if body else header


@dataclass
class SearchResult:
    """A single web page returned by :meth:`Keenable.search`."""

    title: str
    url: str
    snippet: str
    """Page text extracted for this query. This is the field to put in a
    prompt: it carries the actual content, unlike ``description``."""

    description: str | None = None
    """Deprecated: always empty, the API no longer fills it. Read ``snippet``.
    Kept for compatibility; see https://docs.keenable.ai/versioning."""

    published_at: str | None = None
    """ISO-8601 timestamp of publication, when the page exposes one. A date the
    API sends as Unix seconds is given as ISO 8601 UTC, such as
    ``"2024-05-01T12:00:00Z"``."""

    acquired_at: str | None = None
    """ISO-8601 timestamp of when Keenable indexed the page, in the same form
    as ``published_at``."""

    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    """The unmodified JSON object, so new API fields are reachable before this
    SDK models them."""

    @classmethod
    def _from_json(cls, data: dict[str, Any]) -> SearchResult:
        return cls(
            title=_str_or_empty(data.get("title")),
            url=_str_or_empty(data.get("url")),
            snippet=_str_or_empty(data.get("snippet")),
            description=_str_or_none(data.get("description")),
            published_at=_timestamp_or_none(data.get("published_at")),
            acquired_at=_timestamp_or_none(data.get("acquired_at")),
            raw=data,
        )


def _result_body(result: SearchResult, max_snippet_chars: int | None) -> str:
    """The text rendered under a search result's header, as budgeted."""
    text = result.snippet or result.description or ""
    return _cap_snippet(
        _collapse(_clean_context_text(text, result.url)), max_snippet_chars
    )


@dataclass
class SearchWarning:
    """Something in the request to change, such as a deprecated parameter.

    The request was still served.
    """

    code: str
    """What kind of warning, such as ``"deprecated_parameter"``."""

    path: str
    """JSON pointer to the request parameter, such as ``"/safety_mode"``."""

    message: str
    """What to change and by when."""

    @classmethod
    def _from_json(cls, data: dict[str, Any]) -> SearchWarning:
        return cls(
            code=_str_or_empty(data.get("code")),
            path=_str_or_empty(data.get("path")),
            message=_str_or_empty(data.get("message")),
        )


@dataclass
class SearchResponse:
    """The result set for one :meth:`Keenable.search` call."""

    query: str
    results: list[SearchResult]
    mode: str | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    request_id: str | None = None
    """The API's id for this request. Quote it when reporting a problem."""
    warnings: list[SearchWarning] = field(default_factory=list)
    """What the request should change, such as a deprecated parameter it
    used. Empty when the API sent none."""
    usage: Usage | None = None
    """What the search was billed and, with a key, the balance left after
    it. None when the API sent none, as on keyless calls."""

    def __iter__(self) -> Iterator[SearchResult]:
        return iter(self.results)

    def __len__(self) -> int:
        return len(self.results)

    def __getitem__(self, index: int) -> SearchResult:
        return self.results[index]

    @classmethod
    def _from_json(
        cls, data: dict[str, Any], query: str, request_id: str | None = None
    ) -> SearchResponse:
        raw_results = data.get("results")
        results = (
            [SearchResult._from_json(r) for r in raw_results if isinstance(r, dict)]
            if isinstance(raw_results, list)
            else []
        )
        return cls(
            # A blank or non-string echo keeps the query asked, as TS and Go do.
            query=_str_or_none(data.get("query")) or query,
            results=results,
            mode=_str_or_none(data.get("mode")),
            raw=data,
            request_id=_str_or_none(data.get("request_id")) or request_id,
            warnings=[
                SearchWarning._from_json(w) for w in _dicts(data.get("warnings")) or []
            ],
            usage=_usage(data.get("usage")),
        )

    def cited(
        self,
        max_chars: int = DEFAULT_CONTEXT_MAX_CHARS,
        max_results: int | None = None,
        include_dates: bool = True,
        max_snippet_chars: int | None = DEFAULT_CONTEXT_MAX_SNIPPET_CHARS,
    ) -> list[SearchResult]:
        """The results :meth:`to_context` would render, in citation order.

        Use this to print a source list that matches the citations in a model's
        answer: index ``0`` here is the source the model cites as ``[1]``.
        Without it, a caller listing every result would number sources the model
        never saw once the budget trimmed them. Takes the same arguments as
        :meth:`to_context`.
        """
        selected = self.results if max_results is None else self.results[:max_results]
        kept: list[SearchResult] = []
        used = 0

        for index, result in enumerate(selected, start=1):
            body = _result_body(result, max_snippet_chars)
            header = self._header(index, result, include_dates=include_dates)
            # Measure before building: past the budget the block is discarded,
            # and each discarded snippet is kilobytes of throwaway string.
            block_len = len(header) + (1 + len(body) if body else 0)
            cost = block_len + (2 if kept else 0)  # +2 for the separating line
            if kept and used + cost > max_chars:
                break
            kept.append(result)
            used += cost

        return kept

    def to_context(
        self,
        max_chars: int = DEFAULT_CONTEXT_MAX_CHARS,
        max_results: int | None = None,
        include_dates: bool = True,
        max_snippet_chars: int | None = DEFAULT_CONTEXT_MAX_SNIPPET_CHARS,
    ) -> str:
        """Render the results as a numbered, citable block for a prompt.

        Each result becomes a ``[n] title (url)`` header followed by its
        snippet, which lets the model cite sources by number and lets you map
        those numbers back to URLs. Snippets are cleaned first (images
        dropped, relative links resolved, tables flattened), then each is cut
        to ``max_snippet_chars`` at a word boundary and ends in "…". Results
        are then added whole until ``max_chars`` is reached, and the budget
        counts the cleaned, capped text; ``snippet`` itself is left untouched.
        The first result is always kept, even if it alone exceeds
        ``max_chars``.

        Args:
            max_chars: Approximate character budget for the whole block.
            max_results: Keep at most this many results before the budget is
                applied.
            include_dates: Append the publication date to each header when the
                page exposes one. Useful when recency matters to the answer.
            max_snippet_chars: Cap each result's text at about this many
                characters (plus the "…"), so one whole-page snippet cannot
                take the whole budget. ``None`` means no cap; a value below 1
                also disables the cap (in Go, 0 means the default and a
                negative value disables it).
        """
        return "\n\n".join(
            _context_block(
                self._header(index, result, include_dates=include_dates),
                _result_body(result, max_snippet_chars),
            )
            for index, result in enumerate(
                self.cited(
                    max_chars=max_chars,
                    max_results=max_results,
                    include_dates=include_dates,
                    max_snippet_chars=max_snippet_chars,
                ),
                start=1,
            )
        )

    @staticmethod
    def _header(index: int, result: SearchResult, include_dates: bool = True) -> str:
        header = f"[{index}] {result.title} ({result.url})"
        if include_dates and result.published_at:
            header += f" - published {result.published_at}"
        return header


@dataclass
class FetchError:
    """Why one URL of a :meth:`Keenable.fetch` call failed, as the API sent it."""

    status: int
    error: str
    code: str | None = None
    type: str | None = None
    message: str | None = None
    fix: str | None = None
    retryable: bool | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def _from_json(cls, data: dict[str, Any]) -> FetchError:
        retryable = data.get("retryable")
        return cls(
            status=_count_or_none(data.get("status")) or 0,
            error=_str_or_empty(data.get("error")),
            code=_str_or_none(data.get("code")),
            type=_str_or_none(data.get("type")),
            message=_str_or_none(data.get("message")),
            fix=_str_or_none(data.get("fix")),
            retryable=retryable if isinstance(retryable, bool) else None,
            raw=data,
        )


def _dicts(value: Any) -> list[dict[str, Any]] | None:
    if not isinstance(value, list):
        return None
    return [item for item in value if isinstance(item, dict)]


def _dict_or_none(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


@dataclass
class Page:
    """One result of :meth:`Keenable.fetch`: a page as markdown, or ``error``."""

    url: str
    title: str
    content: str
    """The page's main content as markdown, with navigation and boilerplate
    stripped."""

    description: str | None = None
    """Deprecated: always empty, the API no longer fills it. Read ``content``.
    Kept for compatibility; see https://docs.keenable.ai/versioning."""

    author: str | None = None
    published_at: str | None = None
    """When the page was published, as ISO 8601. The API sends Unix seconds
    for a fetch; they are given in UTC to the second, such as
    ``"2024-05-01T12:00:00Z"``, the form search results use. None when
    unknown."""

    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    truncated: bool | None = None
    """True when the page was longer than the API's ``max_chars`` and
    ``content`` was cut (cut content ends with ``...``). None when the API did
    not say."""

    total_chars: int | None = None
    """Length of the full extracted content in Unicode code points, before
    any cut. None when the API did not say."""

    image: str | None = None
    favicon: str | None = None
    links: list[dict[str, Any]] | None = None
    """``{"url", "text"}`` for each link, when ``links`` was asked for."""

    images: list[dict[str, Any]] | None = None
    """``{"url", "alt"}`` for each image."""

    structured: dict[str, Any] | None = None
    """The answer for ``schema``."""

    answer_error: dict[str, Any] | None = None
    """``{"code", "message"}`` when the answer for ``schema`` failed."""

    stale: bool | None = None
    usage: Usage | None = None
    """Deprecated: what this page cost, as the API reported it for the page.
    None when it sent none. Read :attr:`FetchResponse.usage` for the whole
    call."""
    error: FetchError | None = None
    """Set when this URL failed; the other fields are then empty."""

    @classmethod
    def _from_json(cls, data: dict[str, Any], url: str) -> Page:
        error = data.get("error")
        return cls(
            url=_str_or_none(data.get("url")) or url,
            title=_str_or_empty(data.get("title")),
            content=_str_or_empty(data.get("content")),
            description=_str_or_none(data.get("description")),
            author=_str_or_none(data.get("author")),
            published_at=_timestamp_or_none(data.get("published_at")),
            raw=data,
            truncated=_bool_or_none(data.get("truncated")),
            total_chars=_count_or_none(data.get("total_chars")),
            image=_str_or_none(data.get("image")),
            favicon=_str_or_none(data.get("favicon")),
            links=_dicts(data.get("links")),
            images=_dicts(data.get("images")),
            structured=_dict_or_none(data.get("structured")),
            answer_error=_dict_or_none(data.get("answer_error")),
            stale=_bool_or_none(data.get("stale")),
            usage=_usage(data.get("usage")),
            error=FetchError._from_json(error) if isinstance(error, dict) else None,
        )

    def to_context(self, max_chars: int = DEFAULT_CONTEXT_MAX_CHARS) -> str:
        """Render the page as a citable block for a prompt.

        Same shape as :meth:`SearchResponse.to_context`, so a model can cite a
        fetched page the way it cites a search result instead of receiving
        anonymous markdown. Unlike search results the content is one document,
        so an oversized page is cut at the budget rather than dropped. The
        content is cleaned the same way before the cut; ``content`` itself is
        left untouched.
        """
        header = f"[1] {self.title} ({self.url})"
        if self.published_at:
            header += f" - published {self.published_at}"

        budget = max_chars - len(header) - 1
        if budget <= 0:
            return header
        content = _clean_context_text(self.content, self.url)
        return _context_block(header, content[:budget].rstrip())


@dataclass
class FetchResponse:
    """What :meth:`Keenable.fetch` returns: ``results[i]`` is for ``urls[i]``."""

    results: list[Page] = field(default_factory=list)
    request_id: str | None = None
    """The API's id for this request. Quote it when reporting a problem."""

    usage: Usage | None = None
    """What the whole call was billed and, with a key, the balance after it.
    When the API sends no call-level usage (a server that bills only per
    page), it is built from the pages' usage: items merged by SKU and price,
    the exact sum as the total, and the last page's balance. None when
    nothing was billed."""

    @classmethod
    def _from_json(
        cls, data: dict[str, Any], urls: list[str], request_id: str | None
    ) -> FetchResponse:
        entries = data.get("results")
        results = [
            Page._from_json(entry, urls[i] if i < len(urls) else "")
            for i, entry in enumerate(entries if isinstance(entries, list) else [])
            if isinstance(entry, dict)
        ]
        usage = _usage(data.get("usage"))
        if usage is None:
            pages = [page.usage for page in results if page.usage is not None]
            usage = Usage._from_pages(pages) if pages else None
        return cls(
            results=results,
            request_id=_str_or_none(data.get("request_id")) or request_id,
            usage=usage,
        )


@dataclass
class Money:
    """An amount of money."""

    amount: str
    """The amount in US dollars as an exact decimal string, such as
    ``"0.004"``: up to nine decimal places, no trailing zeros, no exponent,
    ``"-"`` when negative (an organization in debt), ``"0"`` for zero. It is a
    string so that amounts add up exactly, for example when checking a bill
    against usage: add them with :meth:`decimal`, never as floats. The API
    sends a number with ``amount_decimal`` next to it; this is that exact
    amount."""

    currency: str
    """Lowercase ISO 4217 code, such as ``"usd"``."""

    def decimal(self) -> Decimal:
        """The amount as a :class:`decimal.Decimal`, for exact arithmetic."""
        return Decimal(self.amount)

    @classmethod
    def _from_json(cls, value: Any) -> Money:
        data = _dict_or_none(value) or {}
        return cls(
            amount=_money_amount(data),
            currency=_str_or_empty(data.get("currency")),
        )


def _optional_money(value: Any) -> Money | None:
    return Money._from_json(value) if isinstance(value, dict) else None


_USAGE_KEYS = ("sku", "amount", "credits", "paid", "credits_remaining")


@dataclass
class UsageItem:
    """One SKU and unit price of a :class:`Usage`."""

    sku: str
    """What was billed, such as ``"search.pro"`` or ``"fetch.live"``."""

    quantity: int
    """How many units the call used."""

    price: Money
    """The price of one unit. ``quantity`` times ``price`` is this item's share
    of :attr:`Usage.total`."""

    @classmethod
    def _from_json(cls, data: dict[str, Any]) -> UsageItem:
        return cls(
            sku=_str_or_empty(data.get("sku")),
            quantity=_count_or_none(data.get("quantity")) or 0,
            price=Money._from_json(data.get("price")),
        )


@dataclass
class Usage:
    """What a call was billed: one item per SKU and unit price, the total, and
    the organization's balance after the call.

    Amounts are exact decimal strings in US dollars (see :class:`Money`).
    The API sends the standard fields (``items``, ``total``, ``balance``) next
    to the older ``{sku, amount, credits, paid, credits_remaining, cost}``
    ones; :attr:`items` and :attr:`total` come from the standard fields when
    they are present. A usage with only the older fields is read into the same
    model: its ``cost`` becomes :attr:`total` and one item priced
    ``cost / amount``.

    Deprecated: reading the old fields as a dict (``usage["sku"]``,
    ``usage.get("credits")``) still works and warns. It reads the usage object
    as the API sent it, so the old fields are there while the API sends
    them.
    """

    items: list[UsageItem] = field(default_factory=list)
    """One entry per SKU and unit price."""

    total: Money = field(default_factory=lambda: Money("0", "usd"))
    """The cost of the whole call."""

    balance: Money | None = None
    """An estimate of the organization's balance after the call. None when
    the API did not say (as on keyless calls)."""

    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    """The usage object as the API sent it; empty for a fetch's usage built
    from its pages."""

    @classmethod
    def _from_json(cls, data: dict[str, Any]) -> Usage:
        entries = data.get("items")
        if isinstance(entries, list):
            return cls(
                items=[UsageItem._from_json(e) for e in entries if isinstance(e, dict)],
                total=Money._from_json(data.get("total")),
                balance=_optional_money(data.get("balance")),
                raw=data,
            )
        # Only the older fields: build the standard ones from them.
        cost = _optional_money(data.get("cost"))
        quantity = _count_or_none(data.get("amount")) or 0
        items: list[UsageItem] = []
        if _str_or_none(data.get("sku")) is not None or cost is not None:
            price = Money("0", cost.currency if cost else "usd")
            if cost is not None and quantity > 0:
                price.amount = _from_nanos(
                    _divide_nanos(_to_nanos(cost.amount), quantity)
                )
            items.append(
                UsageItem(
                    sku=_str_or_empty(data.get("sku")), quantity=quantity, price=price
                )
            )
        return cls(
            items=items,
            total=cost or Money("0", "usd"),
            balance=_optional_money(data.get("balance")),
            raw=data,
        )

    @classmethod
    def _from_pages(cls, usages: list[Usage]) -> Usage:
        """One call's usage from its pages' (when the API sends no call-level usage)."""
        merged: dict[tuple[str, str, str], UsageItem] = {}
        nanos = 0
        balance: Money | None = None
        for usage in usages:
            for item in usage.items:
                key = (item.sku, item.price.amount, item.price.currency)
                if key in merged:
                    merged[key].quantity += item.quantity
                else:
                    merged[key] = UsageItem(
                        item.sku,
                        item.quantity,
                        Money(item.price.amount, item.price.currency),
                    )
            nanos += _to_nanos(usage.total.amount)
            if usage.balance is not None:
                balance = usage.balance
        return cls(
            items=list(merged.values()),
            total=Money(_from_nanos(nanos), usages[0].total.currency),
            balance=balance,
        )

    def _warn(self, key: object) -> None:
        warnings.warn(
            f"usage[{key!r}] is deprecated: read usage.items, usage.total and "
            "usage.balance instead",
            DeprecationWarning,
            stacklevel=3,
        )

    def __getitem__(self, key: str) -> Any:
        self._warn(key)
        return self.raw[key]

    def get(self, key: str, default: Any = None) -> Any:
        """Deprecated: the old dict-style read of the usage object as sent."""
        self._warn(key)
        return self.raw.get(key, default)

    def __contains__(self, key: object) -> bool:
        self._warn(key)
        return key in self.raw

    def keys(self) -> Any:
        """Deprecated: the keys of the usage object as sent."""
        self._warn("keys")
        return self.raw.keys()


def _usage(value: Any) -> Usage | None:
    """A usage object read into :class:`Usage`, None unless an object."""
    return Usage._from_json(value) if isinstance(value, dict) else None


@dataclass
class BillingPrice:
    """The price of one SKU, from :meth:`Keenable.billing`."""

    sku: str
    """What is billed, such as ``"search.pro"`` or ``"fetch.live"``."""

    unit: str
    """What one unit is: ``"search"``, ``"result"`` or ``"page"``."""

    unit_price: Money
    """The price of one unit."""

    list_unit_price: Money | None = None
    """The public list price of one unit. Only with an API key."""

    source: str | None = None
    """``"list"`` when ``unit_price`` is the list price, ``"contract"`` when
    the organization has its own. Only with an API key."""

    @classmethod
    def _from_json(cls, data: dict[str, Any]) -> BillingPrice:
        list_price = data.get("list_unit_price")
        return cls(
            sku=_str_or_empty(data.get("sku")),
            unit=_str_or_empty(data.get("unit")),
            unit_price=Money._from_json(data.get("unit_price")),
            list_unit_price=(
                Money._from_json(list_price) if isinstance(list_price, dict) else None
            ),
            source=_str_or_none(data.get("source")),
        )


@dataclass
class BillingBalance:
    """What the organization can still spend."""

    available: Money
    """The unused free allowance for this month plus the purchased balance."""


@dataclass
class BillingAccount:
    """The organization's balance, from :meth:`Keenable.billing`."""

    balance: BillingBalance
    billing_url: str
    """Console page where a person can add funds."""

    as_of: str
    """When this was read (ISO 8601)."""

    @classmethod
    def _from_json(cls, data: dict[str, Any]) -> BillingAccount:
        balance = _dict_or_none(data.get("balance")) or {}
        return cls(
            balance=BillingBalance(
                available=Money._from_json(balance.get("available")),
            ),
            billing_url=_str_or_empty(data.get("billing_url")),
            as_of=_str_or_empty(data.get("as_of")),
        )


@dataclass
class Billing:
    """What :meth:`Keenable.billing` returns: prices, and the account with a key."""

    prices: list[BillingPrice] = field(default_factory=list)
    """Without an API key, the public list prices. With one, your
    organization's prices; a SKU without a price on your plan is left out."""

    account: BillingAccount | None = None
    """Balance. None without an API key."""

    request_id: str | None = None
    """The API's id for this request. Quote it when reporting a problem."""

    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def _from_json(cls, data: dict[str, Any], request_id: str | None) -> Billing:
        account = data.get("account")
        return cls(
            prices=[
                BillingPrice._from_json(price)
                for price in _dicts(data.get("prices")) or []
            ],
            account=(
                BillingAccount._from_json(account)
                if isinstance(account, dict)
                else None
            ),
            request_id=_str_or_none(data.get("request_id")) or request_id,
            raw=data,
        )
