"""Typed results returned by the Keenable API."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

from ._json import JSONObject
from .errors import SpendLimitInfo, _spend_limit_info

# Default budget for the `to_context()` renderers. Roughly 3k tokens: large
# enough that a handful of results keep their substance, small enough to sit in
# front of a user question without crowding out the rest of the prompt.
DEFAULT_CONTEXT_MAX_CHARS = 12_000

# Default per-result cap for `SearchResponse.to_context()`. Search snippets are
# often whole pages (4,000 to 13,000 characters); without a cap the first one
# or two results eat the budget and crowd out every other source.
DEFAULT_CONTEXT_MAX_SNIPPET_CHARS = 2_000


def _str_or_none(value: object) -> str | None:
    """Return a non-empty string, or None for anything else (incl. "")."""
    if isinstance(value, str) and value.strip():
        return value
    return None


# The last Unix second with a four-digit year, 9999-12-31T23:59:59Z. A larger
# number is not a date the API sends (a millisecond value lands past it).
_MAX_UNIX_SECONDS = 253_402_300_799

# The largest integer every SDK holds exactly (JavaScript's Number.MAX_SAFE_INTEGER).
_MAX_SAFE_INTEGER = 2**53 - 1


def _timestamp_or_none(value: object) -> str | None:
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


def _bool_or_none(value: object) -> bool | None:
    """A JSON boolean, or None for anything else (never ``bool()``)."""
    return value if isinstance(value, bool) else None


def _count_or_none(value: object) -> int | None:
    """A whole number from 0 to 2**53 - 1, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None  # Also NaN and infinities.
    if not 0 <= value <= _MAX_SAFE_INTEGER:
        return None
    return int(value)


def _amount(value: object) -> float:
    """A finite JSON number as a float, or 0 for anything else (never parsed
    from a string)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    try:
        amount = float(value)
    except OverflowError:
        return 0.0
    return amount if math.isfinite(amount) else 0.0


_DECIMAL = re.compile(r"-?[0-9]+(?:\.[0-9]{1,9})?")


def _amount_decimal(value: object, amount: float) -> str:
    """The API's exact decimal string when it is one, else ``amount`` as one.

    An older server sends no ``amount_decimal``: then it is ``amount`` with at
    most nine decimal places, trailing zeros trimmed, and ``"0"`` for zero.
    """
    if isinstance(value, str) and _DECIMAL.fullmatch(value):
        return value
    text = f"{amount:.9f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _str_or_empty(value: object) -> str:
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
# A reference-style image, full (![alt][ref]) or collapsed (![alt][]). A
# backslash escapes the next character, so \\] does not end the alt or label.
_MD_REF_IMAGE = re.compile(
    r"!\[(?:[^\[\]\\\n]|\\[^\n]|\[[^\[\]\n]*\])*\]"
    r"\[(?:[^\[\]\\\n]|\\[^\n])*\]"
)
# <img>, and the tags that load an image elsewhere: <source> inside <picture>
# and <image> inside <svg>. _drop_image_tag keeps those two unless they name
# an image, so <source src> in <audio> and List<Source > stay.
_HTML_IMAGE = re.compile(
    r"<(?:img\b|(?:source|image)[ \t\r\f])(?:[^<>\"']|\"[^\"\n]*\"|'[^'\n]*')*>",
    re.IGNORECASE,
)
# The attribute that makes a <source> or an <image> tag load an image, as a
# name before "=", not as text inside a value.
_SOURCE_IMAGE_ATTR = re.compile(r"[ \t\r\f\"'/]srcset[ \t\r\f]*=", re.IGNORECASE)
_IMAGE_URL_ATTR = re.compile(r"[ \t\r\f\"'/:](?:href|src)[ \t\r\f]*=", re.IGNORECASE)
# A "!" run and the "[" after it, if any. Matching the run whether or not a
# "[" follows keeps a long run of "!" linear: no attempt restarts inside it.
_IMAGE_BANG = re.compile(r"!+\[?")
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


def _drop_image_tag(match: re.Match[str]) -> str:
    tag = match.group(0)
    lowered = tag.lower()
    if lowered.startswith("<img"):
        return ""
    if lowered.startswith("<source"):
        return "" if _SOURCE_IMAGE_ATTR.search(tag) else tag
    return "" if _IMAGE_URL_ATTR.search(tag) else tag


def _drop_image_bang(match: re.Match[str]) -> str:
    run = match.group(0)
    return "[" if run.endswith("[") else run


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

    Markdown images, inline and reference-style, are removed, and so are
    ``<img>`` tags, ``<source srcset>`` tags and ``<image>`` tags with a URL.
    A ``![`` left after that loses its ``!``. Links with an absolute URL are kept as
    written; relative links are resolved against ``base_url`` (the page the
    text came from), or reduced to their text when that is not possible.
    Markdown tables are flattened: delimiter rows (``|---|:-:|``)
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
        cleaned = _MD_REF_IMAGE.sub("", _MD_IMAGE.sub("", protected))
        # Any "![" still here opens a shortcut image (![alt]) or one the
        # patterns above do not span; without its "!" run it is no image.
        cleaned = _HTML_IMAGE.sub(_drop_image_tag, cleaned)
        cleaned = _IMAGE_BANG.sub(_drop_image_bang, cleaned)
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
    prompt."""

    published_at: str | None = None
    """ISO-8601 timestamp of publication, when the page exposes one. A date the
    API sends as Unix seconds is given as ISO 8601 UTC, such as
    ``"2024-05-01T12:00:00Z"``."""

    acquired_at: str | None = None
    """ISO-8601 timestamp of when Keenable indexed the page, in the same form
    as ``published_at``."""

    raw: JSONObject = field(default_factory=dict, repr=False)
    """The unmodified JSON object, so new API fields are reachable before this
    SDK models them."""

    id: str | None = None
    """This result's id: the search's :attr:`SearchResponse.id`, a dot and the
    result's rank from 1, such as ``"srh_pawn-sip-vector-sad-agua-bower-low-kou.1"``.
    None when the API sent none."""

    image: str | None = None
    """The page's ``og:image`` URL. None when it has none."""

    favicon: str | None = None
    """The page's favicon URL. None when it has none."""

    images: list[JSONObject] | None = None
    """``{"url", "alt"}`` for each image, up to ``max_images``. None when the
    API sent none."""

    @classmethod
    def _from_json(cls, data: JSONObject) -> SearchResult:
        return cls(
            title=_str_or_empty(data.get("title")),
            url=_str_or_empty(data.get("url")),
            snippet=_str_or_empty(data.get("snippet")),
            published_at=_timestamp_or_none(data.get("published_at")),
            acquired_at=_timestamp_or_none(data.get("acquired_at")),
            raw=data,
            image=_str_or_none(data.get("image")),
            favicon=_str_or_none(data.get("favicon")),
            images=_search_images(data.get("images")),
            id=_str_or_none(data.get("id")),
        )


def _result_body(result: SearchResult, max_snippet_chars: int | None) -> str:
    """The text rendered under a search result's header, as budgeted."""
    return _cap_snippet(
        _collapse(_clean_context_text(result.snippet, result.url)), max_snippet_chars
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
    def _from_json(cls, data: JSONObject) -> SearchWarning:
        return cls(
            code=_str_or_empty(data.get("code")),
            path=_str_or_empty(data.get("path")),
            message=_str_or_empty(data.get("message")),
        )


@dataclass
class SearchResponse:
    """The result set for one :meth:`Keenable.search` call."""

    query: str
    """The query as the API ran it."""
    results: list[SearchResult]
    """The ranked results, best first. Iterating the response yields these."""
    mode: str | None = None
    """The search mode the API used, when it said."""
    raw: JSONObject = field(default_factory=dict, repr=False)
    """The response body as the API sent it, for fields the SDK does not model."""
    request_id: str | None = None
    """The API's id for this request. Quote it when reporting a problem."""
    warnings: list[SearchWarning] = field(default_factory=list)
    """What the request should change, such as a deprecated parameter it
    used. Empty when the API sent none."""
    usage: JSONObject | None = None
    """What the search cost: the dict the API sent (``sku``, ``credits``, ...)
    with, when a key is set, ``cost`` and ``balance`` in US dollars, each read
    as a :class:`Money` and given as its dict ``{"amount": 0.004,
    "amount_decimal": "0.004", "currency": "usd"}``. Add costs with
    ``Decimal(usage["cost"]["amount_decimal"])``, not the float ``amount``.
    A ``cost`` or ``balance`` that is not an object is left out. None on
    keyless calls."""
    id: str | None = None
    """This search's id: ``srh_`` and eight lowercase words joined by hyphens, such as
    ``"srh_pawn-sip-vector-sad-agua-bower-low-kou"``. Not the same value as
    :attr:`request_id`. None when the API sent none."""

    def __iter__(self) -> Iterator[SearchResult]:
        return iter(self.results)

    def __len__(self) -> int:
        return len(self.results)

    def __getitem__(self, index: int) -> SearchResult:
        return self.results[index]

    @classmethod
    def _from_json(
        cls, data: JSONObject, query: str, request_id: str | None = None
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
            id=_str_or_none(data.get("id")),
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
    """Why one URL of a :meth:`Keenable.fetch` call failed, as the API sent it.

    ``spend_limit`` is the API key's own limit, on a 402 with the code
    ``api_key_spend_limit_reached``.
    """

    status: int
    error: str
    code: str | None = None
    type: str | None = None
    message: str | None = None
    fix: str | None = None
    retryable: bool | None = None
    raw: JSONObject = field(default_factory=dict, repr=False)
    spend_limit: SpendLimitInfo | None = None

    @classmethod
    def _from_json(cls, data: JSONObject) -> FetchError:
        retryable = data.get("retryable")
        status = _count_or_none(data.get("status")) or 0
        limit = data.get("spend_limit") if status == 402 else None
        return cls(
            status=status,
            spend_limit=_spend_limit_info(limit),
            error=_str_or_empty(data.get("error")),
            code=_str_or_none(data.get("code")),
            type=_str_or_none(data.get("type")),
            message=_str_or_none(data.get("message")),
            fix=_str_or_none(data.get("fix")),
            retryable=retryable if isinstance(retryable, bool) else None,
            raw=data,
        )


def _dicts(value: object) -> list[JSONObject] | None:
    if not isinstance(value, list):
        return None
    return [item for item in value if isinstance(item, dict)]


def _search_images(value: object) -> list[JSONObject] | None:
    if not isinstance(value, list):
        return None
    images: list[JSONObject] = [
        {"url": url, "alt": _str_or_none(item.get("alt"))}
        for item in value
        if isinstance(item, dict) and (url := _str_or_none(item.get("url")))
    ]
    return images or None


def _dict_or_none(value: object) -> JSONObject | None:
    return value if isinstance(value, dict) else None


def _usage(value: object) -> JSONObject | None:
    """The usage dict as sent, with ``cost`` and ``balance`` read as Money
    dicts, so money from an older server gains ``amount_decimal``; a
    money field that is not an object is left out."""
    usage = _dict_or_none(value)
    if usage is None:
        return None
    usage = dict(usage)
    for key in ("cost", "balance"):
        money = usage.pop(key, None)
        if isinstance(money, dict):
            usage[key] = asdict(Money._from_json(money))
    return usage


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

    raw: JSONObject = field(default_factory=dict, repr=False)

    truncated: bool | None = None
    """True when the page was longer than the API's ``max_chars`` and
    ``content`` was cut (cut content ends with ``...``). None when the API did
    not say."""

    total_chars: int | None = None
    """Length of the full extracted content in Unicode code points, before
    any cut. None when the API did not say."""

    image: str | None = None
    favicon: str | None = None
    links: list[JSONObject] | None = None
    """``{"url", "text"}`` for each link, when ``links`` was asked for."""

    images: list[JSONObject] | None = None
    """``{"url", "alt"}`` for each image."""

    structured: JSONObject | None = None
    """The answer for ``schema``."""

    answer_error: JSONObject | None = None
    """``{"code", "message"}`` when the answer for ``schema`` failed."""

    stale: bool | None = None
    usage: JSONObject | None = None
    """What this page cost, read like :attr:`SearchResponse.usage`."""
    error: FetchError | None = None
    """Set when this URL failed; the other fields are then empty."""
    id: str | None = None
    """This page's id: the fetch's :attr:`FetchResponse.id`, a dot and the
    place of its URL among the URLs sent, from 1, such as
    ``"fch_pawn-sip-vector-sad-agua-bower-low-kou.2"``. A page the API failed
    has one too; a URL the SDK refused and did not send has none, and the
    pages after it count from a lower number, so read this field rather than
    building an id from a page's index. None when the API sent none."""

    status: str | None = None
    """``"ok"`` on a page; ``"invalid_url"``, ``"no_content"`` or ``"failed"``
    on an entry with ``error``. The values are typed as sent, so ones the API
    adds later come through. None on servers that predate it."""
    warnings: list[SearchWarning] = field(default_factory=list)
    """Why ``prompt`` did not run in full, such as
    ``prompt_input_truncated`` or ``prompt_answer_truncated``. Empty when the
    API sent none."""
    acquired_at: str | None = None
    """When Keenable captured the copy the content comes from, as ISO 8601
    (UTC). None when the API did not say."""

    @classmethod
    def _from_json(cls, data: JSONObject, url: str) -> Page:
        error = data.get("error")
        return cls(
            url=_str_or_none(data.get("url")) or url,
            title=_str_or_empty(data.get("title")),
            content=_str_or_empty(data.get("content")),
            description=_str_or_none(data.get("description")),
            author=_str_or_none(data.get("author")),
            published_at=_timestamp_or_none(data.get("published_at")),
            acquired_at=_timestamp_or_none(data.get("acquired_at")),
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
            status=_str_or_none(data.get("status")),
            warnings=[
                SearchWarning._from_json(w) for w in _dicts(data.get("warnings")) or []
            ],
            id=_str_or_none(data.get("id")),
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
    id: str | None = None
    """This fetch's id: ``fch_`` and eight lowercase words joined by hyphens, such as
    ``"fch_pawn-sip-vector-sad-agua-bower-low-kou"``. Not the same value as
    :attr:`request_id`. None when the API sent none."""
    status: str | None = None
    """``"ok"`` (every URL ok), ``"partial"`` (some) or ``"failed"`` (none,
    still HTTP 200). None on servers that predate it."""

    @classmethod
    def _from_json(
        cls, data: JSONObject, urls: list[str], request_id: str | None
    ) -> FetchResponse:
        entries = data.get("results")
        kept = [
            (i, entry)
            for i, entry in enumerate(entries if isinstance(entries, list) else [])
            if isinstance(entry, dict)
        ]
        response = cls(
            results=[
                Page._from_json(entry, urls[i] if i < len(urls) else "")
                for i, entry in kept
            ],
            request_id=_str_or_none(data.get("request_id")) or request_id,
            id=_str_or_none(data.get("id")),
            status=_str_or_none(data.get("status")),
        )
        # Each page's position in the API's results list, for the tool runner:
        # an entry that is not an object is dropped from ``results`` but must
        # not move a later page into its URL's slot. Not a dataclass field, so
        # it stays out of the public shape.
        object.__setattr__(response, "_entry_positions", [i for i, _ in kept])
        return response


@dataclass
class Money:
    """An amount of money, as the API sent it."""

    amount: float
    """Amount in the currency's major unit (US dollars), such as ``0.004``,
    with up to nine decimal places. Negative for an account in debt. 0 when
    the API sent no finite number. For display: add amounts with
    ``amount_decimal``."""

    amount_decimal: str
    """The same amount as an exact decimal string, such as ``"0.004"``: up to
    nine decimal places, no trailing zeros, no exponent, ``"-"`` when
    negative, ``"0"`` for zero. Add amounts exactly with
    ``decimal.Decimal(money.amount_decimal)``, never by summing ``amount``.
    From an older server that sends none, ``amount`` written this way."""

    currency: str
    """Lowercase ISO 4217 code, such as ``"usd"``."""

    @classmethod
    def _from_json(cls, value: object) -> Money:
        data = _dict_or_none(value) or {}
        amount = _amount(data.get("amount"))
        return cls(
            amount=amount,
            amount_decimal=_amount_decimal(data.get("amount_decimal"), amount),
            currency=_str_or_empty(data.get("currency")),
        )


@dataclass
class BillingPriceVariant:
    """The price of a search SKU for one combination of snippets and data
    policy."""

    snippets: bool
    """Whether the search returns snippets."""

    data_policy: str
    """``"standard"``, or ``"zdr"`` when zero data retention applies."""

    unit_price: Money
    """The price of one search in this combination."""

    source: str
    """``"list"`` when ``unit_price`` is the public list price, ``"contract"``
    otherwise."""

    @classmethod
    def _from_json(cls, data: JSONObject) -> BillingPriceVariant | None:
        snippets = data.get("snippets")
        policy = _str_or_none(data.get("data_policy"))
        source = _str_or_none(data.get("source"))
        price = data.get("unit_price")
        if (
            not isinstance(snippets, bool)
            or policy is None
            or source is None
            or not isinstance(price, dict)
        ):
            return None
        return cls(
            snippets=snippets,
            data_policy=policy,
            unit_price=Money._from_json(price),
            source=source,
        )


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

    variants: list[BillingPriceVariant] = field(default_factory=list)
    """One price for each combination of snippets and data policy, on a search
    SKU whose price depends on them. Only with an API key; empty otherwise.
    Entries that are not well-formed are skipped."""

    @classmethod
    def _from_json(cls, data: JSONObject) -> BillingPrice:
        list_price = data.get("list_unit_price")
        raw_variants = data.get("variants")
        return cls(
            sku=_str_or_empty(data.get("sku")),
            unit=_str_or_empty(data.get("unit")),
            unit_price=Money._from_json(data.get("unit_price")),
            list_unit_price=(
                Money._from_json(list_price) if isinstance(list_price, dict) else None
            ),
            source=_str_or_none(data.get("source")),
            variants=[
                v
                for v in (
                    BillingPriceVariant._from_json(x)
                    for x in (raw_variants if isinstance(raw_variants, list) else [])
                    if isinstance(x, dict)
                )
                if v is not None
            ],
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
    def _from_json(cls, data: JSONObject) -> BillingAccount:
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

    raw: JSONObject = field(default_factory=dict, repr=False)

    @classmethod
    def _from_json(cls, data: JSONObject, request_id: str | None) -> Billing:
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


@dataclass
class Identity:
    """Who an API key belongs to, from :meth:`Keenable.identity`."""

    user_id: str
    """The ID of the user who created the key."""

    email: str | None
    """That user's email address, or None when it isn't available."""

    display_name: str | None
    """That user's first and last name, or None when neither is set."""

    org_id: str
    """The organization the key belongs to. Calls made with the key draw on
    this organization's balance and rate limit."""

    org_name: str | None
    """The organization's name, or None when it isn't available."""

    request_id: str | None = None
    """The API's id for this request. Quote it when reporting a problem."""

    raw: JSONObject = field(default_factory=dict, repr=False)

    @classmethod
    def _from_json(cls, data: JSONObject, request_id: str | None) -> Identity:
        return cls(
            user_id=_str_or_empty(data.get("user_id")),
            email=_str_or_none(data.get("email")),
            display_name=_str_or_none(data.get("display_name")),
            org_id=_str_or_empty(data.get("org_id")),
            org_name=_str_or_none(data.get("org_name")),
            request_id=_str_or_none(data.get("request_id")) or request_id,
            raw=data,
        )
