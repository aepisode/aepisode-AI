"""Validated Notion response models independent of any part's schema."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    JsonValue,
    StrictBool,
    StrictStr,
)

type JsonObject = dict[str, JsonValue]

NonEmptyString = Annotated[StrictStr, Field(min_length=1)]


class NotionProperty(BaseModel):
    """A property descriptor or value; the type-specific JSON stays available."""

    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)

    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

    id: NonEmptyString
    type: NonEmptyString


class NotionDataSource(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    object: Literal["data_source"]
    id: UUID
    properties: dict[str, NotionProperty] = Field(repr=False)


class NotionPage(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    object: Literal["page"]
    id: UUID
    url: HttpUrl = Field(repr=False)
    created_time: AwareDatetime
    last_edited_time: AwareDatetime
    properties: dict[str, NotionProperty] = Field(repr=False)
    archived: StrictBool | None = None
    in_trash: StrictBool | None = None


class NotionQueryStatus(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    type: Literal["complete", "incomplete"]


class NotionPageList(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    object: Literal["list"]
    results: list[NotionPage] = Field(repr=False)
    has_more: StrictBool
    next_cursor: NonEmptyString | None = Field(repr=False)
    request_status: NotionQueryStatus | None = None
