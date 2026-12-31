"""Read the routing policy and send validated messages through Discord webhooks."""

from .client import DiscordWebhookClient
from .config import DiscordSettings, DiscordWebhookConfig
from .errors import (
    DiscordConfigurationError,
    DiscordDeliveryUncertainError,
    DiscordError,
    DiscordHttpError,
    DiscordNetworkError,
    DiscordRateLimitError,
    DiscordResponseError,
    DiscordTimeoutError,
    DiscordWebhookUnavailableError,
)
from .models import (
    DiscordEmbed,
    DiscordEmbedField,
    DiscordEmbedFooter,
    DiscordMessage,
    DiscordSendResult,
    DiscordTarget,
)

__all__ = [
    "DiscordConfigurationError",
    "DiscordDeliveryUncertainError",
    "DiscordEmbed",
    "DiscordEmbedField",
    "DiscordEmbedFooter",
    "DiscordError",
    "DiscordHttpError",
    "DiscordMessage",
    "DiscordNetworkError",
    "DiscordRateLimitError",
    "DiscordResponseError",
    "DiscordSendResult",
    "DiscordSettings",
    "DiscordTarget",
    "DiscordTimeoutError",
    "DiscordWebhookClient",
    "DiscordWebhookConfig",
    "DiscordWebhookUnavailableError",
]
