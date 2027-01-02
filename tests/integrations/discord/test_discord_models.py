import pytest
from pydantic import ValidationError

from aepisode_ai.integrations.discord import (
    DiscordEmbed,
    DiscordEmbedField,
    DiscordEmbedFooter,
    DiscordMessage,
    DiscordWebhookConfig,
)

SECRET = "synthetic_secret_token"
TEST_ID = "123456789012345678"
OTHER_ID = "223456789012345678"
URL = f"https://discord.com/api/webhooks/{TEST_ID}/{SECRET}"


def test_webhook_config_normalizes_valid_url_and_hides_secret() -> None:
    settings = DiscordWebhookConfig(test_webhook_url=URL)
    assert settings.test_webhook_url is not None
    assert settings.test_webhook_url.get_secret_value() == (
        f"https://discord.com/api/v10/webhooks/{TEST_ID}/{SECRET}"
    )
    assert SECRET not in repr(settings)
    assert SECRET not in settings.model_dump_json()


@pytest.mark.parametrize(
    "url",
    [
        f"http://discord.com/api/webhooks/{TEST_ID}/{SECRET}",
        f"https://discord.com.example.invalid/api/webhooks/{TEST_ID}/{SECRET}",
        f"https://discord.com@example.invalid/api/webhooks/{TEST_ID}/{SECRET}",
        f"https://discord.com:8443/api/webhooks/{TEST_ID}/{SECRET}",
        f"{URL}?wait=false",
        f"{URL}#fragment",
        f"{URL}/",
        f"{URL}%2Fextra",
        f"https://discord.com/api/webhooks/invalid/{SECRET}",
        f"https://discord.com/api/webhooks/18446744073709551616/{SECRET}",
    ],
)
def test_untrusted_or_invalid_webhook_url_is_rejected(url: str) -> None:
    with pytest.raises(ValidationError) as error:
        DiscordWebhookConfig(test_webhook_url=url)

    assert SECRET not in str(error.value)


def test_empty_example_value_is_treated_as_missing() -> None:
    assert DiscordWebhookConfig(test_webhook_url="").test_webhook_url is None


@pytest.mark.parametrize("other_field", ["notification_webhook_url", "summary_webhook_url"])
def test_test_and_production_webhook_ids_cannot_overlap(other_field: str) -> None:
    with pytest.raises(ValidationError, match="distinct"):
        DiscordWebhookConfig.model_validate(
            {
                "test_webhook_url": URL,
                other_field: f"https://discord.com/api/v10/webhooks/{TEST_ID}/rotated_token",
            }
        )


def test_production_destinations_cannot_use_the_same_webhook() -> None:
    with pytest.raises(ValidationError, match="distinct"):
        DiscordWebhookConfig(
            notification_webhook_url=URL,
            summary_webhook_url=URL,
        )


@pytest.mark.parametrize(
    "settings",
    [
        {"app_env": "staging"},
        {"app_env": ""},
        {"dry_run": "false"},
        {"dry_run": 0},
        {"unexpected": True},
    ],
)
def test_invalid_environment_or_boolean_is_rejected(settings: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        DiscordWebhookConfig.model_validate(settings)


def test_message_payload_supports_embeds_source_links_and_fields() -> None:
    message = DiscordMessage(
        content="Synthetic update",
        embeds=(
            DiscordEmbed(
                title="Decision",
                description="Synthetic decision",
                url="https://example.com/source",
                color=0x123456,
                fields=(DiscordEmbedField(name="Status", value="Done", inline=True),),
                footer=DiscordEmbedFooter(text="Synthetic date"),
            ),
        ),
    )

    assert message.to_payload() == {
        "content": "Synthetic update",
        "embeds": [
            {
                "title": "Decision",
                "description": "Synthetic decision",
                "url": "https://example.com/source",
                "color": 0x123456,
                "fields": [{"name": "Status", "value": "Done", "inline": True}],
                "footer": {"text": "Synthetic date"},
            }
        ],
        "allowed_mentions": {"parse": []},
    }
    assert "Synthetic decision" not in repr(message)
    assert "Synthetic decision" not in repr(message.embeds[0])


def test_plain_text_and_embed_only_messages_are_supported() -> None:
    assert DiscordMessage(content="Test").to_payload() == {
        "content": "Test",
        "allowed_mentions": {"parse": []},
    }
    assert DiscordMessage(embeds=(DiscordEmbed(title="Test"),)).to_payload() == {
        "embeds": [{"title": "Test"}],
        "allowed_mentions": {"parse": []},
    }


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"content": ""},
        {"content": "   "},
        {"content": 123},
        {"content": "a" * 2001},
        {"content": "😀" * 1001},
        {"content": chr(0xD800)},
        {"content": "Test", "allowed_mentions": {"parse": ["everyone"]}},
        {"embeds": [{}]},
        {"embeds": [{"url": "https://example.com"}]},
        {"embeds": [{"title": "a" * 257}]},
        {"embeds": [{"description": "a" * 4097}]},
        {"embeds": [{"title": "Title", "color": -1}]},
        {"embeds": [{"title": "Title", "color": 0x1000000}]},
        {"embeds": [{"title": "Title", "color": True}]},
        {"embeds": [{"title": "Title", "url": "javascript:alert(1)"}]},
        {"embeds": [{"fields": [{"name": "a" * 257, "value": "Test"}]}]},
        {"embeds": [{"fields": [{"name": "Test", "value": "a" * 1025}]}]},
        {"embeds": [{"fields": [{"name": "Test", "value": "Val", "inline": "false"}]}]},
        {"embeds": [{"footer": {"text": "a" * 2049}}]},
        {"embeds": [{"title": "Title"}] * 11},
        {"embeds": [{"fields": [{"name": "A", "value": "B"}] * 26}]},
        {"embeds": [{"description": "a" * 4000}, {"description": "b" * 2001}]},
        {
            "embeds": [
                {"title": "First", "url": "https://example.com/"},
                {"title": "Second", "url": "https://example.com"},
            ]
        },
    ],
)
def test_invalid_or_excessive_message_payload_is_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        DiscordMessage.model_validate(payload)


def test_exact_content_and_embed_constraints_are_accepted() -> None:
    message = DiscordMessage(
        content="😀" * 1000,
        embeds=(
            DiscordEmbed(description="a" * 4096),
            DiscordEmbed(description="b" * 1904),
        ),
    )
    assert sum(embed.text_length for embed in message.embeds) == 6000

    assert (
        len(DiscordMessage(embeds=tuple(DiscordEmbed(title="A") for _ in range(10))).embeds) == 10
    )
    fields = tuple(DiscordEmbedField(name="A", value="B") for _ in range(25))
    assert len(DiscordEmbed(fields=fields).fields) == 25


def test_combined_embed_limit_includes_nested_fields_and_footer() -> None:
    with pytest.raises(ValidationError, match="combined embed"):
        DiscordMessage(
            embeds=(
                DiscordEmbed(
                    description="a" * 4096,
                    fields=(DiscordEmbedField(name="Name", value="b" * 1024),),
                    footer=DiscordEmbedFooter(text="c" * 881),
                ),
            )
        )
