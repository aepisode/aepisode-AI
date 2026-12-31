"""Asynchronous, read-only client for the Notion data source and page APIs."""

import math
import random
from asyncio import sleep
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel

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
from .models import JsonObject, NotionDataSource, NotionPage, NotionPageList

NOTION_API_URL = "https://api.notion.com/v1"
NOTION_API_VERSION = "2025-09-03"
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_RETRIES = 2
MAX_RETRY_DELAY_SECONDS = 30.0
MAX_PAGE_SIZE = 100
RATE_LIMIT_STATUS_CODES = frozenset({429, 529})
RETRYABLE_STATUS_CODES = RATE_LIMIT_STATUS_CODES | {500, 502, 503, 504}


class NotionClient:
    """Reuse a caller-managed HTTP client; never perform Notion writes."""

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

        self._http_client = http_client
        self._timeout = timeout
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
        if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("Notion page size must be an integer between 1 and 100.")

        payload: JsonObject = {"page_size": page_size, "result_type": "page"}
        if filter is not None:
            payload["filter"] = filter
        if sorts is not None:
            payload["sorts"] = sorts

        pages: list[NotionPage] = []
        seen_page_ids: set[UUID] = set()
        seen_cursors: set[str] = set()

        while True:
            result = await self._request_read(
                "POST",
                f"/data_sources/{resource_id}/query",
                NotionPageList,
                payload=payload,
            )
            if result.request_status is not None and result.request_status.type == "incomplete":
                raise NotionIncompleteResultError("Notion query result is incomplete.")

            for page in result.results:
                if page.id in seen_page_ids:
                    raise NotionIncompleteResultError("Notion query returned duplicate pages.")
                seen_page_ids.add(page.id)
                pages.append(page)

            cursor = result.next_cursor
            if not result.has_more:
                if cursor is not None:
                    raise NotionResponseError("Notion returned an inconsistent pagination cursor.")
                return pages
            if cursor is None or cursor in seen_cursors:
                raise NotionResponseError(
                    "Notion returned a missing or repeated pagination cursor."
                )

            seen_cursors.add(cursor)
            payload["start_cursor"] = cursor

    async def _request_read[Response: BaseModel](
        self,
        method: Literal["GET", "POST"],
        path: str,
        response_model: type[Response],
        *,
        payload: JsonObject | None = None,
    ) -> Response:
        # POST data source queries are read-only and safe to retry, unlike writes.
        for attempt in range(MAX_RETRIES + 1):
            response: httpx.Response | None = None
            error: NotionError
            try:
                response = await self._http_client.request(
                    method,
                    f"{NOTION_API_URL}{path}",
                    headers=self._headers,
                    json=payload,
                    timeout=self._timeout,
                    follow_redirects=False,
                )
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
