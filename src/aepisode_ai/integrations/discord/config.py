"""Environment-aware routing for the collaboration bots' Discord messages."""

import re

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    field_validator,
    model_validator,
)
from pydantic_settings import SettingsConfigDict

from aepisode_ai.common.config import (
    AppEnvironment,
    EnvironmentSettings,
    OptionalSecret,
    RuntimeSettings,
)

from .errors import DiscordConfigurationError
from .models import MAX_SNOWFLAKE, DiscordTarget

_WEBHOOK_URL = re.compile(
    r"https://discord\.com/api/(?:v10/)?webhooks/([1-9][0-9]{0,19})/([A-Za-z0-9_-]+)"
)


def _webhook_parts(url: SecretStr) -> tuple[str, str]:
    match = _WEBHOOK_URL.fullmatch(url.get_secret_value())
    if match is None or int(match[1]) > MAX_SNOWFLAKE:
        raise ValueError("A valid official Discord webhook URL is required.")
    return match[1], match[2]


def webhook_id(url: SecretStr) -> str:
    return _webhook_parts(url)[0]


class DiscordWebhookConfig(BaseModel):
    """Receive explicit settings from the caller, without loading the environment."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    app_env: AppEnvironment = "local"
    dry_run: StrictBool = True
    test_webhook_url: SecretStr | None = Field(default=None, repr=False)
    notification_webhook_url: SecretStr | None = Field(default=None, repr=False)
    summary_webhook_url: SecretStr | None = Field(default=None, repr=False)

    @field_validator("test_webhook_url", "notification_webhook_url", "summary_webhook_url")
    @classmethod
    def _normalize_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value():
            return None
        resource_id, token = _webhook_parts(value)
        return SecretStr(f"https://discord.com/api/v10/webhooks/{resource_id}/{token}")

    @model_validator(mode="after")
    def _check_distinct_webhooks(self) -> "DiscordWebhookConfig":
        urls = (self.test_webhook_url, self.notification_webhook_url, self.summary_webhook_url)
        ids = [webhook_id(url) for url in urls if url is not None]
        if len(ids) != len(set(ids)):
            raise ValueError("Discord destinations must use distinct webhooks.")
        return self

    def resolve_webhook(self, target: DiscordTarget) -> SecretStr | None:
        """Fail closed: never fall back from a missing test or production URL."""
        target = DiscordTarget(target)
        if self.dry_run is not False or self.app_env == "local":
            return None
        if self.app_env == "test":
            url = self.test_webhook_url
        elif self.app_env == "production":
            url = (
                self.notification_webhook_url
                if target == DiscordTarget.NOTIFICATION
                else self.summary_webhook_url
            )
        else:
            raise DiscordConfigurationError("The Discord execution environment is invalid.")

        if url is None:
            raise DiscordConfigurationError("The required Discord webhook is not configured.")
        return url


class DiscordSettings(EnvironmentSettings):
    """Load webhook secrets, leaving validation and routing to DiscordWebhookConfig."""

    model_config = SettingsConfigDict(env_prefix="DISCORD_")

    test_webhook_url: OptionalSecret = Field(default=None, repr=False)
    notification_webhook_url: OptionalSecret = Field(default=None, repr=False)
    summary_webhook_url: OptionalSecret = Field(default=None, repr=False)

    def to_webhook_config(self, runtime: RuntimeSettings) -> DiscordWebhookConfig:
        """Build the explicit client configuration using the shared runtime settings."""
        return DiscordWebhookConfig(
            app_env=runtime.app_env,
            dry_run=runtime.dry_run,
            test_webhook_url=self.test_webhook_url,
            notification_webhook_url=self.notification_webhook_url,
            summary_webhook_url=self.summary_webhook_url,
        )
