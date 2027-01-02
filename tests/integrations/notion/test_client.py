import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
import pytest

from aepisode_ai.integrations.notion import (
    NotionAuthenticationError,
    NotionClient,
    NotionHttpError,
    NotionIncompleteResultError,
    NotionNetworkError,
    NotionRateLimitError,
    NotionResponseError,
    NotionTimeoutError,
)
from aepisode_ai.integrations.notion import client as client_module
from aepisode_ai.integrations.notion.models import JsonObject

TOKEN = "synthetic-token"
SOURCE_ID = UUID("00000000-0000-4000-8000-000000000001")
PAGE_ID = UUID("00000000-0000-4000-8000-000000000002")
SECOND_PAGE_ID = UUID("00000000-0000-4000-8000-000000000003")


def page_payload(page_id: UUID = PAGE_ID) -> JsonObject:
    return {
        "object": "page",
        "id": str(page_id),
        "url": f"https://www.notion.so/{page_id.hex}",
        "created_time": "2026-12-30T00:00:00.000Z",
        "last_edited_time": "2026-12-31T00:00:00.000Z",
        "properties": {
            "Name": {
                "id": "title",
                "type": "title",
                "title": [{"plain_text": "Synthetic page"}],
            },
            "Status": {
                "id": "status",
                "type": "status",
                "status": {"name": "Done"},
            },
        },
    }


def list_payload(
    *page_ids: UUID,
    has_more: bool = False,
    next_cursor: str | None = None,
) -> JsonObject:
    return {
        "object": "list",
        "results": [page_payload(page_id) for page_id in page_ids],
        "has_more": has_more,
        "next_cursor": next_cursor,
    }


@asynccontextmanager
async def mock_client(
    transport: httpx.AsyncBaseTransport,
) -> AsyncIterator[NotionClient]:
    async with httpx.AsyncClient(transport=transport) as http_client:
        yield NotionClient(TOKEN, http_client=http_client)


@pytest.fixture
def retry_delays(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    delays: list[float] = []

    async def record_delay(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr(client_module, "sleep", record_delay)
    return delays


def responses(*items: httpx.Response) -> httpx.MockTransport:
    pending: Iterator[httpx.Response] = iter(items)

    def handler(request: httpx.Request) -> httpx.Response:
        return next(pending)

    return httpx.MockTransport(handler)


async def test_get_data_source_sends_authentication_and_preserves_schema() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url == f"https://api.notion.com/v1/data_sources/{SOURCE_ID}"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert request.headers["Notion-Version"] == "2025-09-03"
        assert request.extensions["timeout"]["read"] == 10.0
        return httpx.Response(
            200,
            json={
                "object": "data_source",
                "id": str(SOURCE_ID),
                "properties": {
                    "Custom status": {
                        "id": "custom",
                        "type": "status",
                        "status": {"options": [{"name": "Done"}]},
                    }
                },
            },
        )

    async with mock_client(httpx.MockTransport(handler)) as client:
        source = await client.get_data_source(SOURCE_ID.hex)

    assert source.id == SOURCE_ID
    assert source.properties["Custom status"].model_extra == {
        "status": {"options": [{"name": "Done"}]}
    }


async def test_shared_http_client_credentials_and_query_parameters_are_not_sent() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert request.headers["Notion-Version"] == "2025-09-03"
        assert "X-Other-Service-Token" not in request.headers
        assert "Cookie" not in request.headers
        assert request.extensions["timeout"] == httpx.Timeout(3).as_dict()

        if request.method == "GET":
            assert request.url.path == f"/v1/blocks/{PAGE_ID}/children"
            assert dict(request.url.params) == {"page_size": "2"}
        else:
            assert request.method == "POST"
            assert request.url.path == f"/v1/data_sources/{SOURCE_ID}/query"
            assert not request.url.params
            assert json.loads(request.content) == {"result_type": "page", "page_size": 2}

        return httpx.Response(200, json=list_payload())

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        auth=("synthetic-user", "synthetic-password"),
        headers={"X-Other-Service-Token": "synthetic-secret"},
        cookies={"session": "synthetic-session"},
        params={"page_size": "99", "other": "synthetic-param"},
        timeout=30,
    ) as http_client:
        client = NotionClient(TOKEN, http_client=http_client, timeout=3)
        assert await client.get_block_children(PAGE_ID, page_size=2) == []
        assert await client.query_data_source(SOURCE_ID, page_size=2) == []


async def test_redirect_is_not_followed_even_with_a_redirecting_shared_client() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(307, headers={"Location": "https://example.invalid/redirect"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
    ) as http_client:
        client = NotionClient(TOKEN, http_client=http_client)
        with pytest.raises(NotionHttpError) as error:
            await client.get_page(PAGE_ID)

    assert len(requests) == 1
    assert error.value.status_code == 307


@pytest.mark.parametrize("hook_kind", ["request", "response"])
async def test_shared_client_with_event_hooks_is_rejected(hook_kind: str) -> None:
    async def hook(event: httpx.Request | httpx.Response) -> None:
        pytest.fail("An unsupported HTTP hook must not run.")

    async with httpx.AsyncClient(
        transport=responses(), event_hooks={hook_kind: [hook]}
    ) as http_client:
        with pytest.raises(ValueError, match="event hooks"):
            NotionClient(TOKEN, http_client=http_client)
        assert http_client.event_hooks[hook_kind] == [hook]


@pytest.mark.parametrize("hook_kind", ["request", "response"])
async def test_event_hooks_added_after_construction_are_rejected_before_sending(
    hook_kind: str,
) -> None:
    async def hook(event: httpx.Request | httpx.Response) -> None:
        pytest.fail("An unsupported HTTP hook must not run.")

    async with httpx.AsyncClient(transport=responses()) as http_client:
        client = NotionClient(TOKEN, http_client=http_client)
        http_client.event_hooks[hook_kind].append(hook)

        with pytest.raises(ValueError, match="event hooks"):
            await client.get_page(PAGE_ID)

        assert http_client.event_hooks[hook_kind] == [hook]


async def test_event_hooks_added_during_retry_delay_prevent_second_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503)

    async def raise_for_status(response: httpx.Response) -> None:
        response.raise_for_status()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = NotionClient(TOKEN, http_client=http_client)

        async def register_hook(delay: float) -> None:
            http_client.event_hooks["response"].append(raise_for_status)

        monkeypatch.setattr(client_module, "sleep", register_hook)
        with pytest.raises(ValueError, match="event hooks"):
            await client.get_page(PAGE_ID)

    assert attempts == 1


async def test_get_page_returns_metadata_and_typed_properties() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == f"/v1/pages/{PAGE_ID}"
        return httpx.Response(200, json=page_payload())

    async with mock_client(httpx.MockTransport(handler)) as client:
        page = await client.get_page(PAGE_ID)

    assert page.id == PAGE_ID
    assert page.last_edited_time.isoformat() == "2026-12-31T00:00:00+00:00"
    assert page.properties["Status"].type == "status"
    assert page.properties["Status"].model_extra == {"status": {"name": "Done"}}


async def test_query_preserves_filter_and_sort_across_pages() -> None:
    requests: list[JsonObject] = []
    query_filter: JsonObject = {
        "timestamp": "last_edited_time",
        "last_edited_time": {"on_or_after": "2026-12-30"},
    }
    sorts: list[JsonObject] = [{"timestamp": "last_edited_time", "direction": "ascending"}]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == f"/v1/data_sources/{SOURCE_ID}/query"
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return httpx.Response(
                200, json=list_payload(PAGE_ID, has_more=True, next_cursor="cursor-1")
            )
        if len(requests) == 2:
            return httpx.Response(200, json=list_payload(has_more=True, next_cursor="cursor-2"))
        return httpx.Response(200, json=list_payload(SECOND_PAGE_ID))

    async with mock_client(httpx.MockTransport(handler)) as client:
        pages = await client.query_data_source(
            SOURCE_ID, filter=query_filter, sorts=sorts, page_size=1
        )

    assert [page.id for page in pages] == [PAGE_ID, SECOND_PAGE_ID]
    expected = {"result_type": "page", "page_size": 1, "filter": query_filter, "sorts": sorts}
    assert requests == [
        expected,
        {**expected, "start_cursor": "cursor-1"},
        {**expected, "start_cursor": "cursor-2"},
    ]


async def test_query_without_matches_returns_empty_list() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {"page_size": 100, "result_type": "page"}
        return httpx.Response(200, json=list_payload())

    async with mock_client(httpx.MockTransport(handler)) as client:
        assert await client.query_data_source(SOURCE_ID) == []


@pytest.mark.parametrize(
    "payloads",
    [
        [list_payload(has_more=True)],
        [list_payload(next_cursor="unexpected")],
        [
            list_payload(has_more=True, next_cursor="cursor-1"),
            list_payload(has_more=True, next_cursor="cursor-1"),
        ],
    ],
)
async def test_query_rejects_invalid_pagination(payloads: list[JsonObject]) -> None:
    transport = responses(*(httpx.Response(200, json=payload) for payload in payloads))
    async with mock_client(transport) as client:
        with pytest.raises(NotionResponseError):
            await client.query_data_source(SOURCE_ID)


async def test_query_rejects_duplicate_pages() -> None:
    transport = responses(
        httpx.Response(200, json=list_payload(PAGE_ID, has_more=True, next_cursor="cursor")),
        httpx.Response(200, json=list_payload(PAGE_ID)),
    )
    async with mock_client(transport) as client:
        with pytest.raises(NotionIncompleteResultError):
            await client.query_data_source(SOURCE_ID)


async def test_query_rejects_incomplete_results() -> None:
    payload = list_payload(PAGE_ID)
    payload["request_status"] = {"type": "incomplete"}
    async with mock_client(responses(httpx.Response(200, json=payload))) as client:
        with pytest.raises(NotionIncompleteResultError):
            await client.query_data_source(SOURCE_ID)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not JSON"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"object": "page", "id": str(PAGE_ID)}),
        httpx.Response(200, json={**page_payload(), "last_edited_time": "2026-12-31"}),
        httpx.Response(200, json={**page_payload(), "properties": {"Name": {"type": "title"}}}),
        httpx.Response(200, json=page_payload(SECOND_PAGE_ID)),
    ],
)
async def test_get_page_rejects_invalid_response(response: httpx.Response) -> None:
    async with mock_client(responses(response)) as client:
        with pytest.raises(NotionResponseError):
            await client.get_page(PAGE_ID)


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (400, NotionHttpError),
        (401, NotionAuthenticationError),
        (403, NotionHttpError),
        (404, NotionHttpError),
    ],
)
async def test_permanent_http_error_is_not_retried(
    status: int, error_type: type[NotionHttpError], retry_delays: list[float]
) -> None:
    transport = responses(httpx.Response(status, json={"message": "private-marker"}))
    async with mock_client(transport) as client:
        with pytest.raises(error_type) as error:
            await client.get_page(PAGE_ID)

    assert error.value.status_code == status
    assert "private-marker" not in str(error.value)
    assert TOKEN not in str(error.value)
    assert retry_delays == []


@pytest.mark.parametrize("status", [429, 529, 500, 502, 503, 504])
async def test_transient_response_is_retried(status: int, retry_delays: list[float]) -> None:
    transport = responses(
        httpx.Response(status, headers={"Retry-After": "5"}),
        httpx.Response(200, json=page_payload()),
    )
    async with mock_client(transport) as client:
        assert (await client.get_page(PAGE_ID)).id == PAGE_ID

    assert len(retry_delays) == 1
    assert 5 <= retry_delays[0] <= 5.25


async def test_retry_limit_applies_to_read_only_post(retry_delays: list[float]) -> None:
    transport = responses(*(httpx.Response(503) for _ in range(3)))
    async with mock_client(transport) as client:
        with pytest.raises(NotionHttpError) as error:
            await client.query_data_source(SOURCE_ID)

    assert error.value.status_code == 503
    assert len(retry_delays) == 2
    assert 1 <= retry_delays[0] <= 1.25
    assert 2 <= retry_delays[1] <= 2.25


async def test_excessive_retry_after_is_not_shortened(retry_delays: list[float]) -> None:
    transport = responses(httpx.Response(429, headers={"Retry-After": "120"}))
    async with mock_client(transport) as client:
        with pytest.raises(NotionRateLimitError):
            await client.get_page(PAGE_ID)

    assert retry_delays == []


async def test_access_blocked_response_is_not_retried(retry_delays: list[float]) -> None:
    transport = responses(
        httpx.Response(
            429, json={"additional_data": {"rate_limit_reason": "public_api_request_blocked"}}
        )
    )
    async with mock_client(transport) as client:
        with pytest.raises(NotionRateLimitError):
            await client.get_page(PAGE_ID)

    assert retry_delays == []


@pytest.mark.parametrize(
    ("httpx_error", "notion_error"),
    [
        (httpx.ConnectError, NotionNetworkError),
        (httpx.ReadTimeout, NotionTimeoutError),
    ],
)
async def test_network_failures_have_bounded_retries(
    httpx_error: type[httpx.RequestError],
    notion_error: type[NotionNetworkError],
    retry_delays: list[float],
) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx_error("private-marker", request=request)

    async with mock_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(notion_error) as error:
            await client.get_page(PAGE_ID)

    assert attempts == 3
    assert len(retry_delays) == 2
    assert "private-marker" not in str(error.value)


@pytest.mark.parametrize("page_size", [0, 101, True])
async def test_invalid_page_size_is_rejected_before_request(page_size: int) -> None:
    async with mock_client(responses()) as client:
        with pytest.raises(ValueError, match="page size"):
            await client.query_data_source(SOURCE_ID, page_size=page_size)


async def test_invalid_resource_id_is_rejected_before_request() -> None:
    async with mock_client(responses()) as client:
        with pytest.raises(ValueError, match="UUID"):
            await client.get_page("not-a-uuid")


@pytest.mark.parametrize("token", ["", " ", "token\n", "invalid token"])
async def test_invalid_token_is_rejected(token: str) -> None:
    async with httpx.AsyncClient(transport=responses()) as http_client:
        with pytest.raises(ValueError, match="token"):
            NotionClient(token, http_client=http_client)
