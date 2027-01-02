import os
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsError

from aepisode_ai.common.config import RepositorySettings, RuntimeSettings
from aepisode_ai.integrations.discord import (
    DiscordConfigurationError,
    DiscordSettings,
    DiscordTarget,
    DiscordWebhookConfig,
)
from aepisode_ai.integrations.notion import NotionSettings

SOURCE_ID = UUID("00000000-0000-4000-8000-000000000001")
MEETING_ID = UUID("00000000-0000-4000-8000-000000000002")
TOKEN = "synthetic-notion-token"
WEBHOOK = "https://discord.com/api/webhooks/1234/synthetic-webhook-token"
NORMALIZED_WEBHOOK = "https://discord.com/api/v10/webhooks/1234/synthetic-webhook-token"


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Never read a developer's actual .env or use their environment credentials.
    monkeypatch.chdir(tmp_path)
    for key in tuple(os.environ):
        if key.upper().startswith(("APP_", "NOTION_", "DISCORD_", "OPENAI_", "GH_")) or (
            key.upper() in {"DRY_RUN", "TARGET_REPOSITORIES"}
        ):
            monkeypatch.delenv(key)


def test_defaults_allow_offline_execution_without_credentials() -> None:
    runtime = RuntimeSettings()
    assert runtime.app_env == "local"
    assert runtime.dry_run is True
    assert runtime.app_timezone == "Asia/Seoul"
    assert NotionSettings().token is None
    assert NotionSettings().meeting_data_source_ids == ()
    assert RepositorySettings().target_repositories == ()
    assert (
        DiscordSettings().to_webhook_config(runtime).resolve_webhook(DiscordTarget.SUMMARY) is None
    )


def test_settings_load_dotenv_with_unrelated_fields_and_empty_optional_values(
    tmp_path: Path,
) -> None:
    (tmp_path / ".env").write_text(
        f"APP_ENV=test\nDRY_RUN=false\nAPP_TIMEZONE=Asia/Seoul\n"
        f"NOTION_TOKEN={TOKEN}\nNOTION_PLANNING_DATA_SOURCE_ID={SOURCE_ID.hex}\n"
        f'NOTION_DESIGN_DATA_SOURCE_ID=\nNOTION_MEETING_DATA_SOURCE_IDS=["{MEETING_ID}"]\n'
        f"DISCORD_TEST_WEBHOOK_URL={WEBHOOK}\nDISCORD_SUMMARY_WEBHOOK_URL=\n"
        'TARGET_REPOSITORIES=["aepisode/aepisode-BE","aepisode/aepisode-iOS"]\n'
        "GH_TOKEN=\nOPENAI_API_KEY=\n",
        encoding="utf-8",
    )

    runtime = RuntimeSettings()
    notion = NotionSettings()
    discord = DiscordSettings()
    repositories = RepositorySettings()

    assert runtime.app_env == "test"
    assert runtime.dry_run is False
    assert notion.require_token() == TOKEN
    assert notion.planning_data_source_id == SOURCE_ID
    assert notion.design_data_source_id is None
    assert notion.meeting_data_source_ids == (MEETING_ID,)
    assert discord.summary_webhook_url is None
    assert repositories.target_repositories == ("aepisode/aepisode-BE", "aepisode/aepisode-iOS")
    url = discord.to_webhook_config(runtime).resolve_webhook(DiscordTarget.NOTIFICATION)
    assert url is not None and url.get_secret_value() == NORMALIZED_WEBHOOK


def test_environment_overrides_dotenv_including_explicit_empty_secret(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / ".env").write_text(
        f"APP_ENV=production\nDRY_RUN=false\nNOTION_TOKEN={TOKEN}\n"
        f"DISCORD_TEST_WEBHOOK_URL={WEBHOOK}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("NOTION_TOKEN", "")
    monkeypatch.setenv("DISCORD_TEST_WEBHOOK_URL", "")

    runtime = RuntimeSettings()
    assert runtime.app_env == "test"
    assert runtime.dry_run is True
    assert NotionSettings().token is None
    assert DiscordSettings().test_webhook_url is None


def test_dotenv_can_be_disabled_for_ci(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("APP_ENV=production\nDRY_RUN=false\n", encoding="utf-8")

    runtime = RuntimeSettings(_env_file=None)
    assert runtime.app_env == "local"
    assert runtime.dry_run is True


@pytest.mark.parametrize(("raw", "expected"), [("true", True), ("false", False), ("FALSE", False)])
def test_boolean_environment_is_explicitly_converted(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: bool
) -> None:
    monkeypatch.setenv("DRY_RUN", raw)
    assert RuntimeSettings().dry_run is expected


@pytest.mark.parametrize("raw", ["", "0", "1", "off", "yes", "not-a-boolean"])
def test_ambiguous_boolean_environment_is_rejected(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("DRY_RUN", raw)
    with pytest.raises(ValidationError, match="dry_run"):
        RuntimeSettings()


@pytest.mark.parametrize("raw", ["staging", "", "prod"])
def test_invalid_execution_environment_is_rejected(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("APP_ENV", raw)
    with pytest.raises(ValidationError, match="app_env"):
        RuntimeSettings()


@pytest.mark.parametrize("raw", ["invalid-json", '"text"', '["not-a-uuid"]', '{"id": 1}'])
def test_invalid_meeting_data_source_array_is_rejected(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("NOTION_MEETING_DATA_SOURCE_IDS", raw)
    with pytest.raises((SettingsError, ValidationError), match="meeting_data_source_ids"):
        NotionSettings()


def test_invalid_notion_data_source_id_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOTION_PLANNING_DATA_SOURCE_ID", "not-a-uuid")
    with pytest.raises(ValidationError, match="planning_data_source_id"):
        NotionSettings()


@pytest.mark.parametrize("raw", ["invalid-json", '"owner/repo"', '["invalid-repo"]', "[123]"])
def test_invalid_repository_array_is_rejected(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("TARGET_REPOSITORIES", raw)
    with pytest.raises((SettingsError, ValidationError), match="target_repositories"):
        RepositorySettings()


def test_unrelated_service_settings_are_not_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOTION_MEETING_DATA_SOURCE_IDS", "invalid-json")
    monkeypatch.setenv("TARGET_REPOSITORIES", "invalid-json")
    monkeypatch.setenv("DISCORD_TEST_WEBHOOK_URL", WEBHOOK)

    runtime = RuntimeSettings()
    assert (
        DiscordSettings().to_webhook_config(runtime).resolve_webhook(DiscordTarget.SUMMARY) is None
    )


def test_required_secrets_are_checked_only_at_use(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DRY_RUN", "false")

    with pytest.raises(ValueError, match="NOTION_TOKEN"):
        NotionSettings().require_token()
    config = DiscordSettings().to_webhook_config(RuntimeSettings())
    with pytest.raises(DiscordConfigurationError):
        config.resolve_webhook(DiscordTarget.NOTIFICATION)


@pytest.mark.parametrize(
    ("app_env", "dry_run", "target", "expected_id"),
    [
        ("local", "false", DiscordTarget.NOTIFICATION, None),
        ("test", "false", DiscordTarget.NOTIFICATION, "1234"),
        ("test", "false", DiscordTarget.SUMMARY, "1234"),
        ("production", "false", DiscordTarget.NOTIFICATION, "2345"),
        ("production", "false", DiscordTarget.SUMMARY, "3456"),
        ("production", "true", DiscordTarget.SUMMARY, None),
    ],
)
def test_environment_settings_preserve_webhook_routing(
    monkeypatch: pytest.MonkeyPatch,
    app_env: str,
    dry_run: str,
    target: DiscordTarget,
    expected_id: str | None,
) -> None:
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("DRY_RUN", dry_run)
    monkeypatch.setenv("DISCORD_TEST_WEBHOOK_URL", WEBHOOK)
    monkeypatch.setenv("DISCORD_NOTIFICATION_WEBHOOK_URL", WEBHOOK.replace("1234", "2345"))
    monkeypatch.setenv("DISCORD_SUMMARY_WEBHOOK_URL", WEBHOOK.replace("1234", "3456"))

    config = DiscordSettings().to_webhook_config(RuntimeSettings())
    url = config.resolve_webhook(target)
    if expected_id is None:
        assert url is None
    else:
        assert url is not None
        assert url.get_secret_value() == NORMALIZED_WEBHOOK.replace("1234", expected_id)


def test_webhook_validation_is_preserved_and_settings_hide_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NOTION_TOKEN", TOKEN)
    monkeypatch.setenv("DISCORD_TEST_WEBHOOK_URL", WEBHOOK)
    monkeypatch.setenv("DISCORD_NOTIFICATION_WEBHOOK_URL", WEBHOOK)
    notion = NotionSettings()
    discord = DiscordSettings()
    assert TOKEN not in repr(notion)
    assert TOKEN not in notion.model_dump_json()
    assert "synthetic-webhook-token" not in repr(discord)
    assert "synthetic-webhook-token" not in discord.model_dump_json()

    with pytest.raises(ValidationError, match="distinct") as error:
        discord.to_webhook_config(RuntimeSettings())
    assert "synthetic-webhook-token" not in str(error.value)


def test_client_config_remains_independent_of_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.setenv("DISCORD_NOTIFICATION_WEBHOOK_URL", WEBHOOK)

    config = DiscordWebhookConfig()
    assert config.app_env == "local" and config.dry_run is True
    assert config.resolve_webhook(DiscordTarget.NOTIFICATION) is None
