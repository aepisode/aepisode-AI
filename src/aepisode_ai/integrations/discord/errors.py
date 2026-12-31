"""Discord errors without webhook credentials or external response content."""


class DiscordError(Exception):
    """Base error for Discord integration failures."""


class DiscordConfigurationError(DiscordError):
    """The selected environment or destination cannot safely send a message."""


class DiscordHttpError(DiscordError):
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"Discord webhook request failed (HTTP {status_code}).")


class DiscordWebhookUnavailableError(DiscordHttpError):
    """The webhook is invalid, inaccessible or deleted."""


class DiscordRateLimitError(DiscordHttpError):
    def __init__(self, retry_after_seconds: float | None) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(429)


class DiscordDeliveryUncertainError(DiscordError):
    """A message may have been posted; do not automatically resend it."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        self.status_code = status_code
        super().__init__(message)


class DiscordNetworkError(DiscordDeliveryUncertainError):
    """Communication failed without a confirmed delivery result."""


class DiscordTimeoutError(DiscordNetworkError):
    """The webhook request timed out without a confirmed delivery result."""


class DiscordResponseError(DiscordDeliveryUncertainError):
    """Discord did not return a valid message confirmation."""
