"""Validated Discord messages and delivery results."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StrictBool,
    StrictInt,
    StrictStr,
    model_validator,
)

MAX_CONTENT_LENGTH = 2000
MAX_EMBEDS = 10
MAX_EMBED_FIELDS = 25
MAX_EMBED_TEXT_LENGTH = 6000
MAX_SNOWFLAKE = 2**64 - 1


class DiscordTarget(StrEnum):
    NOTIFICATION = "notification"
    SUMMARY = "summary"


def _text_length(value: str) -> int:
    # Count UTF-16 units conservatively for supplementary Unicode characters.
    return len(value.encode("utf-16-le")) // 2


def _bounded_text(limit: int) -> AfterValidator:
    def validate(value: str) -> str:
        try:
            valid = bool(value.strip()) and _text_length(value) <= limit
        except UnicodeError:
            raise ValueError("Discord message text contains invalid Unicode.") from None
        if not valid:
            raise ValueError(f"Discord text must be nonblank and at most {limit} characters.")
        return value

    return AfterValidator(validate)


def _validate_snowflake(value: str) -> str:
    if (
        not value.isascii()
        or not value.isdecimal()
        or len(value) > 20
        or value.startswith("0")
        or int(value) > MAX_SNOWFLAKE
    ):
        raise ValueError("Invalid Discord resource ID.")
    return value


Snowflake = Annotated[StrictStr, AfterValidator(_validate_snowflake)]
TitleText = Annotated[StrictStr, _bounded_text(256)]
DescriptionText = Annotated[StrictStr, _bounded_text(4096)]
FieldValueText = Annotated[StrictStr, _bounded_text(1024)]
FooterText = Annotated[StrictStr, _bounded_text(2048)]
MessageText = Annotated[StrictStr, _bounded_text(MAX_CONTENT_LENGTH)]


class _MessageModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class DiscordEmbedField(_MessageModel):
    name: TitleText = Field(repr=False)
    value: FieldValueText = Field(repr=False)
    inline: StrictBool = False


class DiscordEmbedFooter(_MessageModel):
    text: FooterText = Field(repr=False)


class DiscordEmbed(_MessageModel):
    title: TitleText | None = Field(default=None, repr=False)
    description: DescriptionText | None = Field(default=None, repr=False)
    url: HttpUrl | None = Field(default=None, repr=False)
    color: Annotated[StrictInt, Field(ge=0, le=0xFFFFFF)] | None = None
    fields: tuple[DiscordEmbedField, ...] = Field(
        default=(), max_length=MAX_EMBED_FIELDS, repr=False
    )
    footer: DiscordEmbedFooter | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def _validate_content(self) -> "DiscordEmbed":
        if not (self.title or self.description or self.fields or self.footer):
            raise ValueError("Discord embed must contain visible text.")
        return self

    @property
    def text_length(self) -> int:
        values = [self.title or "", self.description or ""]
        for field in self.fields:
            values.extend((field.name, field.value))
        if self.footer is not None:
            values.append(self.footer.text)
        return sum(map(_text_length, values))


class DiscordMessage(_MessageModel):
    content: MessageText | None = Field(default=None, repr=False)
    embeds: tuple[DiscordEmbed, ...] = Field(default=(), max_length=MAX_EMBEDS, repr=False)

    @model_validator(mode="after")
    def _validate_content(self) -> "DiscordMessage":
        if self.content is None and not self.embeds:
            raise ValueError("Discord message must contain content or embeds.")
        if sum(embed.text_length for embed in self.embeds) > MAX_EMBED_TEXT_LENGTH:
            raise ValueError("Discord message exceeds the combined embed text limit.")

        # Discord renders only the first embed when several embeds use the same URL.
        urls = [embed.url for embed in self.embeds if embed.url is not None]
        if len(urls) != len(set(urls)):
            raise ValueError("Discord message must not contain duplicate embed URLs.")
        return self

    def to_payload(self) -> dict[str, object]:
        """Use a fixed mention policy regardless of the input content."""
        payload = self.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
        payload["allowed_mentions"] = {"parse": []}
        return payload


class WebhookMessageReceipt(BaseModel):
    """Only the metadata needed to verify acceptance; never retain message content."""

    model_config = ConfigDict(hide_input_in_errors=True)

    id: Snowflake
    channel_id: Snowflake
    webhook_id: Snowflake | None = None


@dataclass(frozen=True, slots=True)
class DiscordSendResult:
    status: Literal["sent", "skipped"]
    target: DiscordTarget
    message_id: str | None = None
    channel_id: str | None = None
    skip_reason: Literal["dry_run", "local"] | None = None
