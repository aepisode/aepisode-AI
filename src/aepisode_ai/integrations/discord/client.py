"""Asynchronous Discord webhook sender with explicit delivery confirmation."""

import logging
import math
import re
from asyncio import sleep

import httpx
from pydantic import SecretStr

from aepisode_ai.common.http import require_hook_free_client, send_prepared_request

from .config import DiscordWebhookConfig, webhook_id
from .errors import (
    DiscordDeliveryUncertainError,
    DiscordError,
    DiscordHttpError,
    DiscordNetworkError,
    DiscordRateLimitError,
    DiscordResponseError,
    DiscordTimeoutError,
    DiscordWebhookUnavailableError,
)
from .models import DiscordMessage, DiscordSendResult, DiscordTarget, WebhookMessageReceipt

DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_RETRIES = 2
MAX_RETRY_DELAY_SECONDS = 30.0
_WEBHOOK_LOG_URL = re.compile(
    r"(https://discord\.com/api/(?:v[0-9]+/)?webhooks/[0-9]+/)[A-Za-z0-9_-]+"
)


class _WebhookLogFilter(logging.Filter):
    """HTTPX INFO logs normally contain the webhook token in the request URL."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _WEBHOOK_LOG_URL.sub(r"\1[redacted]", message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


_WEBHOOK_LOG_FILTER = _WebhookLogFilter()


class DiscordWebhookClient:
    """Reuse a hook-free, caller-owned HTTP client; confirm writes before reporting success."""

    def __init__(
        self,
        config: DiscordWebhookConfig,
        *,
        http_client: httpx.AsyncClient,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Discord timeout must be finite and positive.")
        require_hook_free_client(http_client)
        self._config = config
        self._http_client = http_client
        self._timeout = httpx.Timeout(timeout)

        # Logger.addFilter is idempotent for the same filter instance.
        logging.getLogger("httpx").addFilter(_WEBHOOK_LOG_FILTER)

    async def send_message(
        self, target: DiscordTarget, message: DiscordMessage
    ) -> DiscordSendResult:
        """Send one message or return an explicit skip result when posting is disabled."""
        target = DiscordTarget(target)
        url = self._config.resolve_webhook(target)
        if url is None:
            reason = "dry_run" if self._config.dry_run is not False else "local"
            return DiscordSendResult(status="skipped", target=target, skip_reason=reason)

        payload = message.to_payload()
        for attempt in range(MAX_RETRIES + 1):
            response = await self._post(url, payload)
            if response.status_code == 200:
                receipt = _validate_receipt(response, url)
                return DiscordSendResult(
                    status="sent",
                    target=target,
                    message_id=receipt.id,
                    channel_id=receipt.channel_id,
                )

            if response.status_code != 429:
                raise _delivery_error(response.status_code)

            # Retry only explicit rate-limit rejections, never ambiguous write failures.
            retry_after = _retry_after_seconds(response)
            if (
                attempt == MAX_RETRIES
                or retry_after is None
                or retry_after > MAX_RETRY_DELAY_SECONDS
            ):
                raise DiscordRateLimitError(retry_after)
            await sleep(retry_after)

        raise AssertionError("Discord webhook retry loop did not terminate.")

    async def _post(self, url: SecretStr, payload: dict[str, object]) -> httpx.Response:
        # Construct the request explicitly so another integration's default auth,
        # cookies, headers or query parameters cannot leak into this webhook request.
        request = httpx.Request(
            "POST",
            url.get_secret_value(),
            params={"wait": "true"},
            json=payload,
            headers={
                "Accept": "application/json",
                "User-Agent": "DiscordBot (https://github.com/aepisode/aepisode-AI, 0.1.0)",
            },
            extensions={"timeout": self._timeout.as_dict()},
        )
        try:
            return await send_prepared_request(self._http_client, request)
        except httpx.TimeoutException:
            raise DiscordTimeoutError("Discord webhook timed out; delivery is uncertain.") from None
        except httpx.HTTPError:
            raise DiscordNetworkError("Discord webhook failed; delivery is uncertain.") from None


def _validate_receipt(response: httpx.Response, url: SecretStr) -> WebhookMessageReceipt:
    try:
        receipt = WebhookMessageReceipt.model_validate(response.json())
    except ValueError:
        raise DiscordResponseError(
            "Discord did not return a valid delivery confirmation.", status_code=200
        ) from None
    if receipt.webhook_id is not None and receipt.webhook_id != webhook_id(url):
        raise DiscordResponseError("Discord confirmed a different webhook.", status_code=200)
    return receipt


def _delivery_error(status_code: int) -> DiscordError:
    if status_code in {401, 403, 404}:
        return DiscordWebhookUnavailableError(status_code)
    if status_code >= 500 or status_code == 408 or 200 <= status_code < 300:
        return DiscordDeliveryUncertainError(
            "Discord did not confirm delivery; the message may have been posted.",
            status_code=status_code,
        )
    return DiscordHttpError(status_code)


def _parse_seconds(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        seconds = float(value)
    except (ValueError, OverflowError):
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _retry_after_seconds(response: httpx.Response) -> float | None:
    candidates = [_parse_seconds(response.headers.get("Retry-After"))]
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        candidates.append(_parse_seconds(body.get("retry_after")))
    valid = [seconds for seconds in candidates if seconds is not None]
    return max(valid) if valid else None
