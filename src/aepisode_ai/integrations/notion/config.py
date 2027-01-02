"""Environment inputs for Notion reads, independent of other integrations."""

from typing import Annotated
from uuid import UUID

from pydantic import BeforeValidator, Field
from pydantic_settings import SettingsConfigDict

from aepisode_ai.common.config import EnvironmentSettings, OptionalSecret, empty_to_none

OptionalDataSourceId = Annotated[UUID | None, BeforeValidator(empty_to_none)]


class NotionSettings(EnvironmentSettings):
    """Load optional credentials and typed data source IDs for the selected operation."""

    model_config = SettingsConfigDict(env_prefix="NOTION_")

    token: OptionalSecret = Field(default=None, repr=False)
    planning_data_source_id: OptionalDataSourceId = None
    design_data_source_id: OptionalDataSourceId = None
    meeting_data_source_ids: tuple[UUID, ...] = ()

    def require_token(self) -> str:
        """Require a token only when a Notion client is needed."""
        if self.token is None:
            raise ValueError("NOTION_TOKEN is required for Notion API calls.")
        return self.token.get_secret_value()
