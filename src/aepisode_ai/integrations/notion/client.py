"""Asynchronous, read-only client for Notion data sources, pages and blocks."""

import math
import random
from asyncio import sleep
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel

from aepisode_ai.common.http import require_hook_free_client, send_prepared_request

from .errors import (
    NotionAuthenticationError,
    NotionError,
    NotionHttpError,
    NotionIncompleteResultError,
    NotionNetworkError,
    NotionRateLimitError,
    NotionResponseError,
    NotionTimeoutError,
)
from .models import (
    JsonObject,
    NotionBlock,
    NotionBlockList,
    NotionBlockNode,
    NotionDataSource,
    NotionList,
    NotionPage,
    NotionPageList,
)
from .text import render_blocks_as_text

NOTION_API_URL = "https://api.notion.com/v1"
NOTION_API_VERSION = "2025-09-03"
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_RETRIES = 2
MAX_RETRY_DELAY_SECONDS = 30.0
MAX_PAGE_SIZE = 100
DEFAULT_MAX_BLOCK_DEPTH = 20
MAX_BLOCK_DEPTH = 100
DEFAULT_MAX_BLOCKS = 5000
RATE_LIMIT_STATUS_CODES = frozenset({429, 529})
RETRYABLE_STATUS_CODES = RATE_LIMIT_STATUS_CODES | {500, 502, 503, 504}
SEPARATE_CONTENT_TYPES = frozenset(
    {"child_page", "child_database", "transcription", "meeting_notes"}
)


class NotionClient:
    """Reuse a hook-free, caller-managed HTTP client; never perform Notion writes."""

    def __init__(
        self,
        token: str,
        *,
        http_client: httpx.AsyncClient,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if not token or not all(33 <= ord(character) <= 126 for character in token):
            raise ValueError("A valid Notion token is required.")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Notion timeout must be finite and positive.")

        require_hook_free_client(http_client)
        self._http_client = http_client
        self._timeout = httpx.Timeout(timeout)
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_API_VERSION,
            "Accept": "application/json",
        }

    async def get_data_source(self, data_source_id: str | UUID) -> NotionDataSource:
        """Retrieve the schema of a data source, not its database or view ID."""
        resource_id = _normalize_id(data_source_id)
        data_source = await self._request_read(
            "GET", f"/data_sources/{resource_id}", NotionDataSource
        )
        if data_source.id != resource_id:
            raise NotionResponseError("Notion returned a different data source.")
        return data_source

    async def get_page(self, page_id: str | UUID) -> NotionPage:
        """Retrieve a page's metadata and properties, excluding its body."""
        resource_id = _normalize_id(page_id)
        page = await self._request_read("GET", f"/pages/{resource_id}", NotionPage)
        if page.id != resource_id:
            raise NotionResponseError("Notion returned a different page.")
        return page

    async def query_data_source(
        self,
        data_source_id: str | UUID,
        *,
        filter: JsonObject | None = None,
        sorts: list[JsonObject] | None = None,
        page_size: int = MAX_PAGE_SIZE,
    ) -> list[NotionPage]:
        """Return all matching pages or raise if pagination is incomplete."""
        resource_id = _normalize_id(data_source_id)
        payload: JsonObject = {"result_type": "page"}
        if filter is not None:
            payload["filter"] = filter
        if sorts is not None:
            payload["sorts"] = sorts

        return await self._collect_paginated(
            "POST",
            f"/data_sources/{resource_id}/query",
            NotionPageList,
            page_size=page_size,
            payload=payload,
        )

    async def get_block_children(
        self,
        block_id: str | UUID,
        *,
        page_size: int = MAX_PAGE_SIZE,
        max_blocks: int = DEFAULT_MAX_BLOCKS,
    ) -> list[NotionBlock]:
        """List all immediate children of a page or block, preserving their order."""
        resource_id = _normalize_id(block_id)
        _validate_max_blocks(max_blocks)
        return await self._collect_paginated(
            "GET",
            f"/blocks/{resource_id}/children",
            NotionBlockList,
            page_size=page_size,
            max_items=max_blocks,
        )

    async def get_page_blocks(
        self,
        page_id: str | UUID,
        *,
        page_size: int = MAX_PAGE_SIZE,
        max_depth: int = DEFAULT_MAX_BLOCK_DEPTH,
        max_blocks: int = DEFAULT_MAX_BLOCKS,
    ) -> list[NotionBlockNode]:
        """Read a page's block tree without entering separate pages or databases."""
        resource_id = _normalize_id(page_id)
        if type(max_depth) is not int or not 1 <= max_depth <= MAX_BLOCK_DEPTH:
            raise ValueError(
                f"Notion block depth must be an integer between 1 and {MAX_BLOCK_DEPTH}."
            )
        _validate_max_blocks(max_blocks)
        remaining = max_blocks

        async def visit(
            parent_id: UUID, depth: int, ancestors: frozenset[UUID]
        ) -> list[NotionBlockNode]:
            nonlocal remaining
            if depth > max_depth or remaining == 0:
                raise NotionIncompleteResultError("Notion block traversal limit exceeded.")

            blocks = await self.get_block_children(
                parent_id, page_size=page_size, max_blocks=remaining
            )
            if depth > 1 and not blocks:
                raise NotionIncompleteResultError("Notion returned no advertised child blocks.")
            remaining -= len(blocks)
            nodes = []
            for block in blocks:
                if block.id in ancestors:
                    raise NotionIncompleteResultError("Notion block traversal encountered a cycle.")

                children: list[NotionBlockNode] = []
                if (
                    block.has_children
                    and not block.archived
                    and not block.in_trash
                    and block.type not in SEPARATE_CONTENT_TYPES
                ):
                    children = await visit(block.id, depth + 1, ancestors | {block.id})
                nodes.append(NotionBlockNode(block, tuple(children)))
            return nodes

        return await visit(resource_id, 1, frozenset({resource_id}))

    async def get_page_text(
        self,
        page_id: str | UUID,
        *,
        page_size: int = MAX_PAGE_SIZE,
        max_depth: int = DEFAULT_MAX_BLOCK_DEPTH,
        max_blocks: int = DEFAULT_MAX_BLOCKS,
    ) -> str:
        """Read and render page body text without performing any content analysis."""
        blocks = await self.get_page_blocks(
            page_id, page_size=page_size, max_depth=max_depth, max_blocks=max_blocks
        )
        return render_blocks_as_text(blocks)

    async def _collect_paginated[Item: (NotionPage, NotionBlock)](
        self,
        method: Literal["GET", "POST"],
        path: str,
        response_model: type[NotionList[Item]],
        *,
        page_size: int,
        payload: JsonObject | None = None,
        max_items: int | None = None,
    ) -> list[Item]:
        if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("Notion page size must be an integer between 1 and 100.")

        body: JsonObject = {**(payload or {}), "page_size": page_size}
        params: dict[str, str | int] = {"page_size": page_size}
        items: list[Item] = []
        seen_ids: set[UUID] = set()
        seen_cursors: set[str] = set()

        while True:
            result = await self._request_read(
                method,
                path,
                response_model,
                payload=body if method == "POST" else None,
                params=params if method == "GET" else None,
            )
            if result.request_status is not None and result.request_status.type == "incomplete":
                raise NotionIncompleteResultError("Notion paginated result is incomplete.")

            if max_items is not None and len(items) + len(result.results) > max_items:
                raise NotionIncompleteResultError("Notion block count limit exceeded.")

            for item in result.results:
                if item.id in seen_ids:
                    raise NotionIncompleteResultError("Notion returned duplicate paginated items.")
                seen_ids.add(item.id)
                items.append(item)

            cursor = result.next_cursor
            if not result.has_more:
                if cursor is not None:
                    raise NotionResponseError("Notion returned an inconsistent pagination cursor.")
                return items
            if cursor is None or cursor in seen_cursors:
                raise NotionResponseError(
                    "Notion returned a missing or repeated pagination cursor."
                )

            seen_cursors.add(cursor)
            if max_items is not None and len(seen_cursors) >= max(100, max_items):
                raise NotionIncompleteResultError("Notion block pagination limit exceeded.")
            if method == "POST":
                body["start_cursor"] = cursor
            else:
                params["start_cursor"] = cursor

    async def _request_read[Response: BaseModel](
        self,
        method: Literal["GET", "POST"],
        path: str,
        response_model: type[Response],
        *,
        payload: JsonObject | None = None,
        params: dict[str, str | int] | None = None,
    ) -> Response:
        # POST data source queries are read-only and safe to retry, unlike writes.
        for attempt in range(MAX_RETRIES + 1):
            response: httpx.Response | None = None
            error: NotionError
            # Reuse the transport without inheriting another integration's request defaults.
            request = httpx.Request(
                method,
                f"{NOTION_API_URL}{path}",
                headers=self._headers,
                json=payload,
                params=params,
                extensions={"timeout": self._timeout.as_dict()},
            )
            try:
                response = await send_prepared_request(self._http_client, request)
            except httpx.TimeoutException:
                error = NotionTimeoutError("Notion API request timed out.")
            except (httpx.NetworkError, httpx.RemoteProtocolError):
                error = NotionNetworkError("Notion API network request failed.")
            except httpx.RequestError:
                raise NotionNetworkError("Notion API request failed.") from None
            else:
                if response.is_success:
                    try:
                        return response_model.model_validate(response.json())
                    except ValueError:
                        raise NotionResponseError(
                            "Notion API returned an invalid response."
                        ) from None

                error = _http_error(response.status_code)
                if response.status_code not in RETRYABLE_STATUS_CODES or _is_access_blocked(
                    response
                ):
                    raise error

            if attempt == MAX_RETRIES:
                raise error

            delay = _retry_delay(attempt, response)
            if delay is None:
                raise error
            await sleep(delay)

        raise AssertionError("Notion request retry loop did not terminate.")


def _normalize_id(resource_id: str | UUID) -> UUID:
    if isinstance(resource_id, UUID):
        return resource_id
    try:
        return UUID(resource_id)
    except (ValueError, AttributeError, TypeError):
        raise ValueError("A valid Notion resource UUID is required.") from None


def _validate_max_blocks(max_blocks: int) -> None:
    if type(max_blocks) is not int or max_blocks < 1:
        raise ValueError("Notion maximum block count must be a positive integer.")


def _http_error(status_code: int) -> NotionHttpError:
    if status_code == 401:
        return NotionAuthenticationError(status_code)
    if status_code in RATE_LIMIT_STATUS_CODES:
        return NotionRateLimitError(status_code)
    return NotionHttpError(status_code)


def _is_access_blocked(response: httpx.Response) -> bool:
    if response.status_code != 429:
        return False
    try:
        data = response.json()
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False
    additional_data = data.get("additional_data")
    return data.get("rate_limit_reason") == "public_api_request_blocked" or (
        isinstance(additional_data, dict)
        and additional_data.get("rate_limit_reason") == "public_api_request_blocked"
    )


def _retry_delay(attempt: int, response: httpx.Response | None) -> float | None:
    delay = float(2**attempt)
    if response is not None:
        retry_after = response.headers.get("Retry-After")
        if retry_after is not None:
            try:
                requested_delay = int(retry_after)
            except ValueError:
                pass
            else:
                if requested_delay > MAX_RETRY_DELAY_SECONDS:
                    return None
                if requested_delay >= 0:
                    delay = max(delay, float(requested_delay))

    return min(delay + random.uniform(0, 0.25), MAX_RETRY_DELAY_SECONDS)
