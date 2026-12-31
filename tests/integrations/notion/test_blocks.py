from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
import pytest

from aepisode_ai.integrations.notion import (
    NotionBlock,
    NotionBlockNode,
    NotionClient,
    NotionHttpError,
    NotionIncompleteResultError,
    NotionResponseError,
    render_blocks_as_text,
)
from aepisode_ai.integrations.notion import client as client_module
from aepisode_ai.integrations.notion.models import JsonObject

TOKEN = "synthetic-token"
PAGE_ID = UUID(int=1)
FIRST_ID = UUID(int=2)
SECOND_ID = UUID(int=3)
THIRD_ID = UUID(int=4)
FOURTH_ID = UUID(int=5)
FIFTH_ID = UUID(int=6)


def block_payload(
    block_id: UUID,
    block_type: str = "paragraph",
    *,
    content: JsonObject | None = None,
    has_children: bool = False,
) -> JsonObject:
    return {
        "object": "block",
        "id": str(block_id),
        "type": block_type,
        "has_children": has_children,
        block_type: {"rich_text": [{"plain_text": "Synthetic text"}]}
        if content is None
        else content,
    }


def list_payload(
    *blocks: JsonObject,
    has_more: bool = False,
    next_cursor: str | None = None,
) -> JsonObject:
    return {
        "object": "list",
        "results": list(blocks),
        "has_more": has_more,
        "next_cursor": next_cursor,
    }


def text_content(text: str) -> JsonObject:
    return {"rich_text": [{"plain_text": text}]}


def children_path(block_id: UUID) -> str:
    return f"/v1/blocks/{block_id}/children"


@asynccontextmanager
async def mock_client(transport: httpx.AsyncBaseTransport) -> AsyncIterator[NotionClient]:
    async with httpx.AsyncClient(transport=transport) as http_client:
        yield NotionClient(TOKEN, http_client=http_client)


def responses(*items: httpx.Response) -> httpx.MockTransport:
    pending: Iterator[httpx.Response] = iter(items)

    def handler(request: httpx.Request) -> httpx.Response:
        return next(pending)

    return httpx.MockTransport(handler)


async def test_get_block_children_uses_get_query_parameters_and_preserves_order() -> None:
    queries: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == children_path(PAGE_ID)
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert request.headers["Notion-Version"] == "2025-09-03"
        assert request.content == b""
        queries.append(dict(request.url.params))
        if len(queries) == 1:
            return httpx.Response(
                200,
                json=list_payload(block_payload(FIRST_ID), has_more=True, next_cursor="cursor-1"),
            )
        if len(queries) == 2:
            return httpx.Response(200, json=list_payload(has_more=True, next_cursor="cursor-2"))
        return httpx.Response(200, json=list_payload(block_payload(SECOND_ID)))

    async with mock_client(httpx.MockTransport(handler)) as client:
        blocks = await client.get_block_children(PAGE_ID.hex, page_size=1)

    assert [block.id for block in blocks] == [FIRST_ID, SECOND_ID]
    assert blocks[0].content == text_content("Synthetic text")
    assert queries == [
        {"page_size": "1"},
        {"page_size": "1", "start_cursor": "cursor-1"},
        {"page_size": "1", "start_cursor": "cursor-2"},
    ]


async def test_nested_page_blocks_preserve_structure_and_reset_cursors() -> None:
    requests: list[tuple[str, str | None]] = []
    responses_by_path = {
        (children_path(PAGE_ID), None): list_payload(
            block_payload(FIRST_ID, "heading_2", content=text_content("Meeting")),
            block_payload(SECOND_ID, "toggle", content=text_content("Tasks"), has_children=True),
            has_more=True,
            next_cursor="root-cursor",
        ),
        (children_path(PAGE_ID), "root-cursor"): list_payload(
            block_payload(FIFTH_ID, content=text_content("Closing"))
        ),
        (children_path(SECOND_ID), None): list_payload(
            block_payload(THIRD_ID, "bulleted_list_item", content=text_content("Task A")),
            has_more=True,
            next_cursor="child-cursor",
        ),
        (children_path(SECOND_ID), "child-cursor"): list_payload(
            block_payload(FOURTH_ID, "to_do", content={**text_content("Task B"), "checked": True})
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        key = (request.url.path, request.url.params.get("start_cursor"))
        requests.append(key)
        return httpx.Response(200, json=responses_by_path[key])

    async with mock_client(httpx.MockTransport(handler)) as client:
        nodes = await client.get_page_blocks(PAGE_ID, page_size=2)

    assert [node.block.id for node in nodes] == [FIRST_ID, SECOND_ID, FIFTH_ID]
    assert [node.block.id for node in nodes[1].children] == [THIRD_ID, FOURTH_ID]
    assert render_blocks_as_text(nodes) == (
        "## Meeting\n[Toggle] Tasks\n  - Task A\n  - [x] Task B\nClosing"
    )
    assert requests == list(responses_by_path)


async def test_get_page_text_reads_multiple_levels_and_table_rows() -> None:
    table_content: JsonObject = {
        "table_width": 2,
        "has_column_header": True,
        "has_row_header": False,
    }
    data = {
        children_path(PAGE_ID): list_payload(
            block_payload(FIRST_ID, "column_list", content={}, has_children=True)
        ),
        children_path(FIRST_ID): list_payload(
            block_payload(SECOND_ID, "column", content={}, has_children=True)
        ),
        children_path(SECOND_ID): list_payload(
            block_payload(THIRD_ID, "table", content=table_content, has_children=True)
        ),
        children_path(THIRD_ID): list_payload(
            block_payload(
                FOURTH_ID,
                "table_row",
                content={"cells": [[{"plain_text": "Task"}], [{"plain_text": "Status"}]]},
            ),
            block_payload(
                FIFTH_ID,
                "table_row",
                content={"cells": [[{"plain_text": "Test"}], [{"plain_text": "Done"}]]},
            ),
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=data[request.url.path])

    async with mock_client(httpx.MockTransport(handler)) as client:
        text = await client.get_page_text(PAGE_ID)

    assert text == "[Table: first row is a header]\n  | Task | Status |\n  | Test | Done |"


async def test_separate_content_and_archived_blocks_are_not_traversed() -> None:
    transport = responses(
        httpx.Response(
            200,
            json=list_payload(
                block_payload(
                    FIRST_ID, "child_page", content={"title": "Another page"}, has_children=True
                ),
                block_payload(
                    SECOND_ID, "child_database", content={"title": "Database"}, has_children=True
                ),
                block_payload(
                    THIRD_ID,
                    "transcription",
                    content={"title": [{"plain_text": "AI meeting"}]},
                    has_children=True,
                ),
                {**block_payload(FOURTH_ID, has_children=True), "archived": True},
                {**block_payload(FIFTH_ID, has_children=True), "in_trash": True},
            ),
        )
    )
    async with mock_client(transport) as client:
        text = await client.get_page_text(PAGE_ID)

    assert text == (
        "[Separate child_page: Another page]\n"
        "[Separate child_database: Database]\n"
        "[AI meeting notes not read] AI meeting"
    )


async def test_empty_page_returns_empty_text() -> None:
    async with mock_client(responses(httpx.Response(200, json=list_payload()))) as client:
        assert await client.get_page_text(PAGE_ID) == ""


async def test_get_page_text_preserves_withdrawn_meeting_decisions() -> None:
    transport = responses(
        httpx.Response(
            200,
            json=list_payload(
                block_payload(
                    FIRST_ID,
                    "bulleted_list_item",
                    content={
                        "rich_text": [
                            {"plain_text": "정책 A 확정", "annotations": {"strikethrough": True}}
                        ]
                    },
                ),
                block_payload(
                    SECOND_ID, "bulleted_list_item", content=text_content("정책 B 검토 중")
                ),
            ),
        )
    )
    async with mock_client(transport) as client:
        assert await client.get_page_text(PAGE_ID) == "- ~~정책 A 확정~~\n- 정책 B 검토 중"


@pytest.mark.parametrize(
    "payloads",
    [
        [list_payload(has_more=True)],
        [list_payload(next_cursor="unexpected")],
        [
            list_payload(has_more=True, next_cursor="same-cursor"),
            list_payload(has_more=True, next_cursor="same-cursor"),
        ],
    ],
)
async def test_block_pagination_rejects_invalid_cursors(payloads: list[JsonObject]) -> None:
    transport = responses(*(httpx.Response(200, json=payload) for payload in payloads))
    async with mock_client(transport) as client:
        with pytest.raises(NotionResponseError):
            await client.get_block_children(PAGE_ID)


async def test_block_pagination_rejects_duplicate_siblings() -> None:
    transport = responses(
        httpx.Response(
            200, json=list_payload(block_payload(FIRST_ID), has_more=True, next_cursor="cursor")
        ),
        httpx.Response(200, json=list_payload(block_payload(FIRST_ID))),
    )
    async with mock_client(transport) as client:
        with pytest.raises(NotionIncompleteResultError, match="duplicate"):
            await client.get_block_children(PAGE_ID)


@pytest.mark.parametrize(
    "block",
    [
        {"object": "block", "id": str(FIRST_ID)},
        {**block_payload(FIRST_ID), "object": "page"},
        {**block_payload(FIRST_ID), "has_children": "true"},
        {**block_payload(FIRST_ID), "paragraph": "private-marker"},
        {**block_payload(FIRST_ID), "id": "not-a-uuid"},
    ],
)
async def test_block_response_envelope_is_validated(block: JsonObject) -> None:
    transport = responses(httpx.Response(200, json=list_payload(block)))
    async with mock_client(transport) as client:
        with pytest.raises(NotionResponseError) as error:
            await client.get_block_children(PAGE_ID)

    assert "private-marker" not in str(error.value)
    assert TOKEN not in str(error.value)


async def test_unknown_block_without_type_payload_is_represented_if_unsupported() -> None:
    block = block_payload(FIRST_ID, "unsupported", content={})
    del block["unsupported"]
    transport = responses(httpx.Response(200, json=list_payload(block)))
    async with mock_client(transport) as client:
        assert await client.get_page_text(PAGE_ID) == "[Unsupported block: unsupported]"


async def test_child_lookup_failure_does_not_return_partial_text() -> None:
    transport = responses(
        httpx.Response(
            200,
            json=list_payload(block_payload(FIRST_ID), block_payload(SECOND_ID, has_children=True)),
        ),
        httpx.Response(403, json={"message": "private-marker"}),
    )
    async with mock_client(transport) as client:
        with pytest.raises(NotionHttpError) as error:
            await client.get_page_text(PAGE_ID)

    assert error.value.status_code == 403
    assert "private-marker" not in str(error.value)


async def test_missing_advertised_children_fails_instead_of_returning_partial_text() -> None:
    transport = responses(
        httpx.Response(200, json=list_payload(block_payload(FIRST_ID, has_children=True))),
        httpx.Response(200, json=list_payload()),
    )
    async with mock_client(transport) as client:
        with pytest.raises(NotionIncompleteResultError, match="advertised child"):
            await client.get_page_text(PAGE_ID)


async def test_page_block_traversal_detects_ancestor_cycle() -> None:
    transport = responses(
        httpx.Response(200, json=list_payload(block_payload(FIRST_ID, has_children=True))),
        httpx.Response(200, json=list_payload(block_payload(PAGE_ID, has_children=True))),
    )
    async with mock_client(transport) as client:
        with pytest.raises(NotionIncompleteResultError, match="cycle"):
            await client.get_page_blocks(PAGE_ID)


async def test_synced_blocks_can_repeat_descendants_in_different_branches() -> None:
    transport = responses(
        httpx.Response(
            200,
            json=list_payload(
                block_payload(
                    FIRST_ID, "synced_block", content={"synced_from": None}, has_children=True
                ),
                block_payload(
                    SECOND_ID,
                    "synced_block",
                    content={"synced_from": {"block_id": str(FIRST_ID)}},
                    has_children=True,
                ),
            ),
        ),
        httpx.Response(200, json=list_payload(block_payload(THIRD_ID))),
        httpx.Response(200, json=list_payload(block_payload(THIRD_ID))),
    )
    async with mock_client(transport) as client:
        assert await client.get_page_text(PAGE_ID) == "Synthetic text\nSynthetic text"


async def test_max_depth_stops_before_fetching_deeper_children() -> None:
    transport = responses(
        httpx.Response(200, json=list_payload(block_payload(FIRST_ID, has_children=True)))
    )
    async with mock_client(transport) as client:
        with pytest.raises(NotionIncompleteResultError, match="traversal limit"):
            await client.get_page_blocks(PAGE_ID, max_depth=1)


async def test_max_blocks_is_shared_between_parent_and_descendant_lists() -> None:
    transport = responses(
        httpx.Response(
            200,
            json=list_payload(block_payload(FIRST_ID), block_payload(SECOND_ID, has_children=True)),
        ),
        httpx.Response(200, json=list_payload(block_payload(THIRD_ID), block_payload(FOURTH_ID))),
    )
    async with mock_client(transport) as client:
        with pytest.raises(NotionIncompleteResultError, match="block count"):
            await client.get_page_text(PAGE_ID, max_blocks=3)


async def test_block_count_limit_is_checked_during_pagination() -> None:
    transport = responses(
        httpx.Response(
            200, json=list_payload(block_payload(FIRST_ID), has_more=True, next_cursor="cursor")
        ),
        httpx.Response(200, json=list_payload(block_payload(SECOND_ID))),
    )
    async with mock_client(transport) as client:
        with pytest.raises(NotionIncompleteResultError, match="block count"):
            await client.get_block_children(PAGE_ID, max_blocks=1)


@pytest.mark.parametrize(
    "limits",
    [
        {"max_depth": 0},
        {"max_depth": 101},
        {"max_depth": True},
        {"max_blocks": 0},
        {"max_blocks": True},
        {"page_size": 101},
    ],
)
async def test_invalid_page_traversal_limits_are_rejected_before_request(
    limits: dict[str, int],
) -> None:
    async with mock_client(responses()) as client:
        with pytest.raises(ValueError):
            await client.get_page_blocks(PAGE_ID, **limits)


async def test_block_retry_keeps_the_current_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    queries: list[dict[str, str]] = []
    delays: list[float] = []

    async def record_delay(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr(client_module, "sleep", record_delay)

    def handler(request: httpx.Request) -> httpx.Response:
        queries.append(dict(request.url.params))
        if len(queries) == 1:
            return httpx.Response(
                200, json=list_payload(block_payload(FIRST_ID), has_more=True, next_cursor="cursor")
            )
        if len(queries) == 2:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json=list_payload(block_payload(SECOND_ID)))

    async with mock_client(httpx.MockTransport(handler)) as client:
        assert [block.id for block in await client.get_block_children(PAGE_ID)] == [
            FIRST_ID,
            SECOND_ID,
        ]

    assert queries == [
        {"page_size": "100"},
        {"page_size": "100", "start_cursor": "cursor"},
        {"page_size": "100", "start_cursor": "cursor"},
    ]
    assert len(delays) == 1


def node(
    block_type: str,
    content: JsonObject,
    *children: NotionBlockNode,
) -> NotionBlockNode:
    block = NotionBlock.model_validate(
        block_payload(FIRST_ID, block_type, content=content, has_children=bool(children))
    )
    return NotionBlockNode(block, children)


def test_renderer_preserves_rich_text_links_checkbox_state_and_nested_order() -> None:
    blocks = [
        node(
            "heading_1",
            {"rich_text": [{"plain_text": "Decision: "}, {"plain_text": "Release"}]},
        ),
        node(
            "paragraph",
            {"rich_text": [{"plain_text": "Design", "href": "https://example.com/design"}]},
        ),
        node(
            "numbered_list_item",
            text_content("Plan"),
            node("to_do", {**text_content("Unfinished"), "checked": False}),
            node("quote", text_content("Confirmed")),
        ),
        node("callout", text_content("Important")),
        node("equation", {"expression": "a + b"}),
    ]

    assert render_blocks_as_text(blocks) == (
        "# Decision: Release\n"
        "Design (https://example.com/design)\n"
        "1. Plan\n"
        "  - [ ] Unfinished\n"
        "  > Confirmed\n"
        "[Callout] Important\n"
        "a + b"
    )


def test_renderer_preserves_consecutive_struck_text_and_links() -> None:
    block = node(
        "paragraph",
        {
            "rich_text": [
                {"plain_text": "기존 결정: "},
                {"plain_text": "정책 ", "annotations": {"strikethrough": True}},
                {
                    "plain_text": "A",
                    "href": "https://example.com/policy",
                    "annotations": {"bold": True, "strikethrough": True},
                },
                {"plain_text": " → ", "annotations": {"strikethrough": False}},
                {"plain_text": "정책 B", "annotations": {"bold": True}},
            ]
        },
    )

    assert render_blocks_as_text([block]) == (
        "기존 결정: ~~정책 A (https://example.com/policy)~~ → 정책 B"
    )


def test_renderer_preserves_strikethrough_in_tables_and_captions() -> None:
    struck: JsonObject = {"plain_text": "Withdrawn", "annotations": {"strikethrough": True}}
    blocks = [
        node(
            "table",
            {"table_width": 2, "has_column_header": False, "has_row_header": False},
            node("table_row", {"cells": [[struck], [{"plain_text": "Pending"}]]}),
        ),
        node("image", {"caption": [struck]}),
    ]

    assert render_blocks_as_text(blocks) == (
        "[Table]\n  | ~~Withdrawn~~ | Pending |\n[image attachment not read]\n~~Withdrawn~~"
    )


def test_renderer_preserves_captions_without_exposing_attachment_urls() -> None:
    blocks = [
        node(
            "image",
            {
                "caption": [{"plain_text": "Prototype screenshot"}],
                "file": {"url": "https://example.com/private-file?token=secret-marker"},
            },
        ),
        node("code", {**text_content("line 1\nline 2"), "language": "python"}),
        node("bookmark", {"url": "https://example.com/reference"}),
        node("link_to_page", {"type": "page_id", "page_id": str(PAGE_ID)}),
        node("synced_block", {"synced_from": {"block_id": str(SECOND_ID)}}),
        node("future_block", {}),
    ]

    assert render_blocks_as_text(blocks) == (
        "[image attachment not read]\nPrototype screenshot\n"
        "[Code: python]\nline 1\nline 2\n"
        "[bookmark: https://example.com/reference]\n"
        "[Linked page not read]\n"
        "[Synced content not available]\n"
        "[Unsupported block: future_block]"
    )


def test_renderer_preserves_table_cell_separators() -> None:
    table = node(
        "table",
        {"table_width": 2, "has_column_header": False, "has_row_header": True},
        node("table_row", {"cells": [[{"plain_text": "A | B"}], [{"plain_text": "C\nD"}]]}),
    )
    assert (
        render_blocks_as_text([table]) == "[Table: first column is a header]\n  | A \\| B | C\\nD |"
    )


@pytest.mark.parametrize(
    ("block_type", "content"),
    [
        ("paragraph", {"rich_text": "private-marker"}),
        ("paragraph", {"rich_text": [{"type": "text"}]}),
        ("paragraph", {"rich_text": [{"plain_text": "text", "href": 42}]}),
        (
            "paragraph",
            {
                "rich_text": [
                    {"plain_text": "private-marker", "annotations": {"strikethrough": "false"}}
                ]
            },
        ),
        (
            "paragraph",
            {"rich_text": [{"plain_text": "private-marker", "annotations": {"strikethrough": 1}}]},
        ),
        ("paragraph", {"rich_text": [{"plain_text": "private-marker", "annotations": None}]}),
        ("to_do", {**text_content("Task"), "checked": "false"}),
        ("table_row", {"cells": [42]}),
        ("table", {"table_width": 0, "has_column_header": False, "has_row_header": False}),
        ("child_page", {}),
        ("bookmark", {"url": None}),
    ],
)
def test_renderer_rejects_malformed_known_block_content(
    block_type: str, content: JsonObject
) -> None:
    with pytest.raises(NotionResponseError) as error:
        render_blocks_as_text([node(block_type, content)])
    assert "private-marker" not in str(error.value)


def test_renderer_rejects_inconsistent_table_width() -> None:
    table = node(
        "table",
        {"table_width": 2, "has_column_header": False, "has_row_header": False},
        node("table_row", {"cells": [[{"plain_text": "Only one cell"}]]}),
    )
    with pytest.raises(NotionResponseError, match="inconsistent table row"):
        render_blocks_as_text([table])
