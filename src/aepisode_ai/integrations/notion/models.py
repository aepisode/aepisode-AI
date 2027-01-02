"""Validated Notion response models independent of any part's schema."""

from __future__ import annotations

from dataclasses import dataclass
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
    model_validator,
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


class NotionBlock(BaseModel):
    """A block with a validated envelope and its type-specific JSON content."""

    model_config = ConfigDict(hide_input_in_errors=True)

    object: Literal["block"]
    id: UUID
    type: NonEmptyString
    has_children: StrictBool
    archived: StrictBool = False
    in_trash: StrictBool = False
    content: JsonObject = Field(repr=False)

    @model_validator(mode="before")
    @classmethod
    def _extract_content(cls, value: object) -> object:
        # Notion stores the payload under a key matching the block type.
        if not isinstance(value, dict) or not isinstance(block_type := value.get("type"), str):
            return value
        default = {} if block_type == "unsupported" else None
        return {**value, "content": value.get(block_type, default)}


@dataclass(frozen=True, slots=True)
class NotionBlockNode:
    """A block and its descendants in Notion's original display order."""

    block: NotionBlock
    children: tuple[NotionBlockNode, ...] = ()


class NotionList[Item: BaseModel](BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    object: Literal["list"]
    results: list[Item] = Field(repr=False)
    has_more: StrictBool
    next_cursor: NonEmptyString | None = Field(repr=False)
    request_status: NotionQueryStatus | None = None


class NotionPageList(NotionList[NotionPage]):
    pass


class NotionBlockList(NotionList[NotionBlock]):
    pass
