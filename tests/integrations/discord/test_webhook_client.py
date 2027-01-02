import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest

from aepisode_ai.integrations.discord import (
    DiscordConfigurationError,
    DiscordDeliveryUncertainError,
    DiscordEmbed,
    DiscordHttpError,
    DiscordMessage,
    DiscordNetworkError,
    DiscordRateLimitError,
    DiscordResponseError,
    DiscordTarget,
    DiscordTimeoutError,
    DiscordWebhookClient,
    DiscordWebhookConfig,
    DiscordWebhookUnavailableError,
)
from aepisode_ai.integrations.discord import client as client_module

TEST_ID = "111111111111111111"
NOTIFICATION_ID = "222222222222222222"
SUMMARY_ID = "333333333333333333"
MESSAGE_ID = "444444444444444444"
CHANNEL_ID = "555555555555555555"
TOKEN = "synthetic_webhook_token"
TEST_URL = f"https://discord.com/api/webhooks/{TEST_ID}/{TOKEN}"
NOTIFICATION_URL = f"https://discord.com/api/webhooks/{NOTIFICATION_ID}/{TOKEN}"
SUMMARY_URL = f"https://discord.com/api/v10/webhooks/{SUMMARY_ID}/{TOKEN}"
MESSAGE = DiscordMessage(
    content="@everyone Synthetic notification", embeds=(DiscordEmbed(title="Test"),)
)


def config(app_env: str = "test", dry_run: bool = False) -> DiscordWebhookConfig:
    return DiscordWebhookConfig.model_validate(
        {
            "app_env": app_env,
            "dry_run": dry_run,
            "test_webhook_url": TEST_URL,
            "notification_webhook_url": NOTIFICATION_URL,
            "summary_webhook_url": SUMMARY_URL,
        }
    )


def confirmed(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": MESSAGE_ID,
            "channel_id": CHANNEL_ID,
            "webhook_id": request.url.path.split("/")[-2],
            "content": "Synthetic response content",
        },
    )


@asynccontextmanager
async def mock_client(
    settings: DiscordWebhookConfig, handler: httpx.MockTransport
) -> AsyncIterator[DiscordWebhookClient]:
    async with httpx.AsyncClient(transport=handler) as http_client:
        yield DiscordWebhookClient(settings, http_client=http_client)


def responses(*items: httpx.Response) -> httpx.MockTransport:
    pending = iter(items)

    def handler(request: httpx.Request) -> httpx.Response:
        return next(pending)

    return httpx.MockTransport(handler)


@pytest.mark.parametrize(
    ("app_env", "dry_run", "reason"),
    [
        ("local", True, "dry_run"),
        ("local", False, "local"),
        ("test", True, "dry_run"),
        ("production", True, "dry_run"),
    ],
)
@pytest.mark.parametrize("target", list(DiscordTarget))
async def test_disabled_posting_never_calls_the_api(
    app_env: str, dry_run: bool, reason: str, target: DiscordTarget
) -> None:
    async with mock_client(config(app_env, dry_run), responses()) as client:
        result = await client.send_message(target, MESSAGE)

    assert result.status == "skipped"
    assert result.target == target
    assert result.skip_reason == reason
    assert result.message_id is None
    assert result.channel_id is None


async def test_default_config_needs_no_secrets() -> None:
    async with mock_client(DiscordWebhookConfig(), responses()) as client:
        result = await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert result.status == "skipped"


async def test_unvalidated_environment_copy_does_not_route_to_production() -> None:
    # Pydantic model_copy(update=...) skips validation; the routing guard must still fail closed.
    settings = config("production").model_copy(update={"app_env": "unknown"})
    async with mock_client(settings, responses()) as client:
        with pytest.raises(DiscordConfigurationError):
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)


async def test_unvalidated_dry_run_copy_requires_explicit_false() -> None:
    settings = config("production").model_copy(update={"dry_run": None})
    async with mock_client(settings, responses()) as client:
        result = await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert result.status == "skipped"
    assert result.skip_reason == "dry_run"


@pytest.mark.parametrize(
    ("app_env", "target", "expected_id"),
    [
        ("test", DiscordTarget.NOTIFICATION, TEST_ID),
        ("test", DiscordTarget.SUMMARY, TEST_ID),
        ("production", DiscordTarget.NOTIFICATION, NOTIFICATION_ID),
        ("production", DiscordTarget.SUMMARY, SUMMARY_ID),
    ],
)
async def test_selects_only_the_expected_webhook_and_confirms_delivery(
    app_env: str, target: DiscordTarget, expected_id: str
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "POST"
        assert (
            request.url == f"https://discord.com/api/v10/webhooks/{expected_id}/{TOKEN}?wait=true"
        )
        assert request.extensions["timeout"]["read"] == 10.0
        assert json.loads(request.content) == {
            "content": "@everyone Synthetic notification",
            "embeds": [{"title": "Test"}],
            "allowed_mentions": {"parse": []},
        }
        return confirmed(request)

    async with mock_client(config(app_env), httpx.MockTransport(handler)) as client:
        result = await client.send_message(target, MESSAGE)

    assert len(requests) == 1
    assert result.status == "sent"
    assert result.target == target
    assert result.message_id == MESSAGE_ID
    assert result.channel_id == CHANNEL_ID
    assert result.skip_reason is None
    assert "Synthetic response content" not in repr(result)


@pytest.mark.parametrize(
    ("app_env", "target", "overrides"),
    [
        ("test", DiscordTarget.NOTIFICATION, {"notification_webhook_url": NOTIFICATION_URL}),
        ("test", DiscordTarget.SUMMARY, {"summary_webhook_url": SUMMARY_URL}),
        ("production", DiscordTarget.NOTIFICATION, {"test_webhook_url": TEST_URL}),
        ("production", DiscordTarget.SUMMARY, {"notification_webhook_url": NOTIFICATION_URL}),
    ],
)
async def test_missing_destination_never_falls_back(
    app_env: str, target: DiscordTarget, overrides: dict[str, str]
) -> None:
    settings = DiscordWebhookConfig.model_validate(
        {
            "app_env": app_env,
            "dry_run": False,
            **overrides,
        }
    )
    async with mock_client(settings, responses()) as client:
        with pytest.raises(DiscordConfigurationError):
            await client.send_message(target, MESSAGE)


async def test_shared_http_client_credentials_and_query_parameters_are_not_sent() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "Authorization" not in request.headers
        assert "Cookie" not in request.headers
        assert "X-Other-Service-Token" not in request.headers
        assert dict(request.url.params) == {"wait": "true"}
        assert request.extensions["timeout"]["read"] == 3.0
        return confirmed(request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        auth=("synthetic-user", "synthetic-password"),
        headers={"X-Other-Service-Token": "synthetic-secret"},
        cookies={"session": "synthetic-session"},
        params={"wait": "false", "thread_id": "1234"},
    ) as http_client:
        client = DiscordWebhookClient(config(), http_client=http_client, timeout=3)
        assert (await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)).status == "sent"


async def test_redirect_is_not_followed_even_with_a_redirecting_shared_client() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(307, headers={"Location": "https://example.invalid/redirect"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
    ) as http_client:
        client = DiscordWebhookClient(config(), http_client=http_client)
        with pytest.raises(DiscordHttpError) as error:
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert len(requests) == 1
    assert error.value.status_code == 307


async def test_httpx_log_masks_webhook_token(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="httpx")
    async with mock_client(config(), httpx.MockTransport(confirmed)) as client:
        await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert TOKEN not in caplog.text
    assert "webhooks/" + TEST_ID + "/[redacted]" in caplog.text
    assert "Synthetic notification" not in caplog.text


async def test_status_raising_response_hook_is_rejected_before_sending() -> None:
    async def raise_for_status(response: httpx.Response) -> None:
        response.raise_for_status()

    async with httpx.AsyncClient(
        transport=responses(),
        event_hooks={"response": [raise_for_status]},
    ) as http_client:
        with pytest.raises(ValueError, match="event hooks") as error:
            DiscordWebhookClient(config(), http_client=http_client)
        assert http_client.event_hooks["response"] == [raise_for_status]

    assert TOKEN not in str(error.value)


async def test_shared_client_with_request_hook_is_rejected() -> None:
    async def modify_request(request: httpx.Request) -> None:
        request.headers["Authorization"] = "Bearer synthetic-other-service-token"

    async with httpx.AsyncClient(
        transport=responses(), event_hooks={"request": [modify_request]}
    ) as http_client:
        with pytest.raises(ValueError, match="event hooks"):
            DiscordWebhookClient(config(), http_client=http_client)
        assert http_client.event_hooks["request"] == [modify_request]


@pytest.mark.parametrize("hook_kind", ["request", "response"])
async def test_event_hooks_added_after_construction_are_rejected_before_sending(
    hook_kind: str,
) -> None:
    async def hook(event: httpx.Request | httpx.Response) -> None:
        pytest.fail("An unsupported HTTP hook must not run.")

    async with httpx.AsyncClient(transport=responses()) as http_client:
        client = DiscordWebhookClient(config(), http_client=http_client)
        http_client.event_hooks[hook_kind].append(hook)

        with pytest.raises(ValueError, match="event hooks") as error:
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

        assert http_client.event_hooks[hook_kind] == [hook]
        assert TOKEN not in str(error.value)


async def test_event_hooks_added_during_retry_delay_prevent_second_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(429, json={"retry_after": 1})

    async def raise_for_status(response: httpx.Response) -> None:
        response.raise_for_status()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = DiscordWebhookClient(config(), http_client=http_client)

        async def register_hook(delay: float) -> None:
            http_client.event_hooks["response"].append(raise_for_status)

        monkeypatch.setattr(client_module, "sleep", register_hook)
        with pytest.raises(ValueError, match="event hooks"):
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert attempts == 1


@pytest.mark.parametrize("status_code", [401, 403, 404])
async def test_unavailable_webhook_is_not_retried(status_code: int) -> None:
    async with mock_client(
        config(), responses(httpx.Response(status_code, json={"message": TOKEN}))
    ) as client:
        with pytest.raises(DiscordWebhookUnavailableError) as error:
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert error.value.status_code == status_code
    assert TOKEN not in str(error.value)


@pytest.mark.parametrize("status_code", [400, 405, 413])
async def test_permanent_http_error_is_not_retried(status_code: int) -> None:
    async with mock_client(config(), responses(httpx.Response(status_code))) as client:
        with pytest.raises(DiscordHttpError) as error:
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert error.value.status_code == status_code


@pytest.mark.parametrize("status_code", [201, 204, 408, 500, 502, 503, 504])
async def test_unconfirmed_delivery_is_not_retried(status_code: int) -> None:
    async with mock_client(config(), responses(httpx.Response(status_code))) as client:
        with pytest.raises(DiscordDeliveryUncertainError) as error:
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert error.value.status_code == status_code


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="invalid JSON synthetic_webhook_token"),
        httpx.Response(200, json={"id": MESSAGE_ID}),
        httpx.Response(200, json={"id": 17, "channel_id": CHANNEL_ID}),
        httpx.Response(200, json={"id": "0", "channel_id": CHANNEL_ID}),
        httpx.Response(
            200, json={"id": MESSAGE_ID, "channel_id": CHANNEL_ID, "webhook_id": SUMMARY_ID}
        ),
    ],
)
async def test_invalid_confirmation_never_reports_success_or_retries(
    response: httpx.Response,
) -> None:
    async with mock_client(config(), responses(response)) as client:
        with pytest.raises(DiscordResponseError) as error:
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert error.value.status_code == 200
    assert TOKEN not in str(error.value)


@pytest.mark.parametrize(
    ("httpx_error", "discord_error"),
    [
        (httpx.ReadTimeout, DiscordTimeoutError),
        (httpx.ConnectTimeout, DiscordTimeoutError),
        (httpx.ReadError, DiscordNetworkError),
        (httpx.ConnectError, DiscordNetworkError),
        (httpx.RemoteProtocolError, DiscordNetworkError),
    ],
)
async def test_ambiguous_network_failure_is_not_retried(
    httpx_error: type[httpx.RequestError],
    discord_error: type[DiscordNetworkError],
) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx_error(f"synthetic failure {request.url}", request=request)

    async with mock_client(config(), httpx.MockTransport(handler)) as client:
        with pytest.raises(discord_error) as error:
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert attempts == 1
    assert TOKEN not in str(error.value)
    assert error.value.__suppress_context__


@pytest.fixture
def retry_delays(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    delays: list[float] = []

    async def record_sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr(client_module, "sleep", record_sleep)
    return delays


@pytest.mark.parametrize(
    ("headers", "body", "expected_delay"),
    [
        ({}, {"retry_after": 0.25}, 0.25),
        ({"Retry-After": "1.5"}, {}, 1.5),
        ({"Retry-After": "2"}, {"retry_after": 1.25}, 2),
        ({"Retry-After": "invalid"}, {"retry_after": 0.5}, 0.5),
    ],
)
async def test_rate_limit_retries_same_payload_after_server_delay(
    headers: dict[str, str],
    body: dict[str, float],
    expected_delay: float,
    retry_delays: list[float],
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(429, headers=headers, json=body)
        return confirmed(request)

    async with mock_client(config(), httpx.MockTransport(handler)) as client:
        result = await client.send_message(DiscordTarget.SUMMARY, MESSAGE)

    assert result.status == "sent"
    assert retry_delays == [expected_delay]
    assert len(requests) == 2
    assert requests[0].url == requests[1].url
    assert requests[0].content == requests[1].content


async def test_rate_limit_has_bounded_retry_count(retry_delays: list[float]) -> None:
    transport = responses(*(httpx.Response(429, json={"retry_after": 0.2}) for _ in range(3)))
    async with mock_client(config(), transport) as client:
        with pytest.raises(DiscordRateLimitError) as error:
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert error.value.retry_after_seconds == 0.2
    assert retry_delays == [0.2, 0.2]


@pytest.mark.parametrize(
    ("response", "expected_delay"),
    [
        (httpx.Response(429, json={"retry_after": 31}), 31),
        (httpx.Response(429, text="unknown"), None),
        (httpx.Response(429, json={"retry_after": -1}), None),
        (httpx.Response(429, json={"retry_after": True}), None),
        (httpx.Response(429, headers={"Retry-After": "NaN"}), None),
        (httpx.Response(429, headers={"Retry-After": "inf"}), None),
    ],
)
async def test_missing_invalid_or_excessive_rate_limit_delay_is_not_retried(
    response: httpx.Response, expected_delay: float | None, retry_delays: list[float]
) -> None:
    async with mock_client(config(), responses(response)) as client:
        with pytest.raises(DiscordRateLimitError) as error:
            await client.send_message(DiscordTarget.NOTIFICATION, MESSAGE)

    assert error.value.retry_after_seconds == expected_delay
    assert retry_delays == []


async def test_rate_limit_then_server_error_does_not_retry_uncertain_delivery(
    retry_delays: list[float],
) -> None:
    transport = responses(httpx.Response(429, json={"retry_after": 0}), httpx.Response(503))
    async with mock_client(config(), transport) as client:
        with pytest.raises(DiscordDeliveryUncertainError):
            await client.send_message(DiscordTarget.SUMMARY, MESSAGE)

    assert retry_delays == [0]


@pytest.mark.parametrize("timeout_value", [0, -1, float("inf"), float("nan")])
async def test_invalid_timeout_is_rejected(timeout_value: float) -> None:
    async with httpx.AsyncClient(transport=responses()) as http_client:
        with pytest.raises(ValueError, match="timeout"):
            DiscordWebhookClient(config(), http_client=http_client, timeout=timeout_value)
