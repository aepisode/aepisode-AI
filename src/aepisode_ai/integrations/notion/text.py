"""Render Notion blocks as ordered, analysis-ready text without doing I/O."""

from collections.abc import Sequence
from itertools import groupby

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictBool, StrictStr, TypeAdapter

from .errors import NotionResponseError
from .models import JsonObject, NotionBlock, NotionBlockNode


class _Annotations(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    strikethrough: StrictBool = False


class _RichText(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    plain_text: StrictStr = Field(repr=False)
    href: StrictStr | None = Field(default=None, repr=False)
    annotations: _Annotations = Field(default_factory=_Annotations)


_RICH_TEXT_LIST = TypeAdapter(list[_RichText])

_TEXT_PREFIXES = {
    "paragraph": "",
    "heading_1": "# ",
    "heading_2": "## ",
    "heading_3": "### ",
    "heading_4": "#### ",
    "bulleted_list_item": "- ",
    "numbered_list_item": "1. ",
    "quote": "> ",
    "callout": "[Callout] ",
    "toggle": "[Toggle] ",
    "template": "[Template] ",
}
_TRANSPARENT_TYPES = frozenset({"column_list", "column", "synced_block"})
_MEDIA_TYPES = frozenset({"audio", "file", "image", "pdf", "video"})
_LINK_TYPES = frozenset({"bookmark", "embed", "link_preview"})


def render_blocks_as_text(blocks: Sequence[NotionBlockNode]) -> str:
    """Preserve text, links, strikethrough, order and nesting; mark unavailable content."""
    lines: list[str] = []
    _render_nodes(blocks, depth=0, lines=lines)
    return "\n".join(lines).strip("\n")


def _render_nodes(nodes: Sequence[NotionBlockNode], *, depth: int, lines: list[str]) -> None:
    for node in nodes:
        block = node.block
        if block.archived or block.in_trash:
            continue

        text = _format_block(block)
        if text is not None:
            indent = "  " * depth
            lines.extend(f"{indent}{line}" if line else "" for line in text.split("\n"))

        if block.type == "table":
            _validate_table_rows(node)

        # Structural containers have no text of their own; avoid artificial indentation.
        child_depth = depth if text is None else depth + 1
        _render_nodes(node.children, depth=child_depth, lines=lines)


def _format_block(block: NotionBlock) -> str | None:
    block_type = block.type
    content = block.content

    if block_type in _TEXT_PREFIXES:
        return _TEXT_PREFIXES[block_type] + _rich_text(content.get("rich_text"))

    if block_type == "to_do":
        checked = _require_bool(content, "checked")
        return f"- [{'x' if checked else ' '}] {_rich_text(content.get('rich_text'))}"

    if block_type == "code":
        language = _require_string(content, "language")
        code = _rich_text(content.get("rich_text"))
        return _with_caption(f"[Code: {language}]\n{code}", content)

    if block_type == "table":
        column_header = _require_bool(content, "has_column_header")
        row_header = _require_bool(content, "has_row_header")
        headers = []
        if column_header:
            headers.append("first row is a header")
        if row_header:
            headers.append("first column is a header")
        return f"[Table: {', '.join(headers)}]" if headers else "[Table]"

    if block_type == "table_row":
        cells = content.get("cells")
        if not isinstance(cells, list) or not cells:
            raise NotionResponseError("Notion returned an invalid table row.")
        values = [_rich_text(cell).replace("|", r"\|").replace("\n", r"\n") for cell in cells]
        return "| " + " | ".join(values) + " |"

    if block_type == "synced_block" and not block.has_children and content.get("synced_from"):
        return "[Synced content not available]"

    if block_type in _TRANSPARENT_TYPES or block_type in {"breadcrumb", "table_of_contents"}:
        return None

    if block_type == "divider":
        return "---"

    if block_type in _LINK_TYPES:
        return _with_caption(f"[{block_type}: {_require_string(content, 'url')}]", content)

    if block_type in _MEDIA_TYPES:
        return _with_caption(f"[{block_type} attachment not read]", content)

    if block_type in {"child_page", "child_database"}:
        return f"[Separate {block_type}: {_require_string(content, 'title')}]"

    if block_type in {"transcription", "meeting_notes"}:
        title = _rich_text(content.get("title", []))
        return f"[AI meeting notes not read] {title}".rstrip()

    if block_type == "equation":
        return _require_string(content, "expression")

    if block_type == "link_to_page":
        return "[Linked page not read]"

    return f"[Unsupported block: {block_type}]"


def _rich_text(value: JsonValue) -> str:
    try:
        parts = _RICH_TEXT_LIST.validate_python(value)
    except ValueError:
        raise NotionResponseError("Notion returned invalid rich text.") from None

    rendered = []
    # Adjacent parts can differ in formatting while belonging to the same struck text.
    for struck, group in groupby(parts, key=lambda part: part.annotations.strikethrough):
        text = "".join(
            f"{part.plain_text} ({part.href})"
            if part.href and part.href != part.plain_text
            else part.plain_text
            for part in group
        )
        rendered.append(f"~~{text}~~" if struck and text else text)
    return "".join(rendered)


def _with_caption(text: str, content: JsonObject) -> str:
    caption = _rich_text(content.get("caption", []))
    return f"{text}\n{caption}" if caption else text


def _require_bool(content: JsonObject, field: str) -> bool:
    value = content.get(field)
    if not isinstance(value, bool):
        raise NotionResponseError("Notion returned an invalid block property.")
    return value


def _require_string(content: JsonObject, field: str) -> str:
    value = content.get(field)
    if not isinstance(value, str):
        raise NotionResponseError("Notion returned an invalid block property.")
    return value


def _validate_table_rows(node: NotionBlockNode) -> None:
    width = node.block.content.get("table_width")
    if type(width) is not int or width < 1:
        raise NotionResponseError("Notion returned an invalid table width.")

    for child in node.children:
        if child.block.archived or child.block.in_trash:
            continue
        cells = child.block.content.get("cells")
        if child.block.type != "table_row" or not isinstance(cells, list) or len(cells) != width:
            raise NotionResponseError("Notion returned an inconsistent table row.")
