"""Environment settings loaded explicitly by each automation entry point."""

from typing import Annotated, Literal

from pydantic import BeforeValidator, SecretStr, StrictBool, StringConstraints, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnvironment = Literal["local", "test", "production"]


def empty_to_none(value: object) -> object:
    """Treat blank optional entries in .env.example as missing, not as values."""
    return None if value == "" else value


OptionalSecret = Annotated[SecretStr | None, BeforeValidator(empty_to_none)]
RepositoryName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$")]


class EnvironmentSettings(BaseSettings):
    """Load the requested settings only; process environment overrides the local file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        hide_input_in_errors=True,
    )


class RuntimeSettings(EnvironmentSettings):
    """Shared execution settings, without requiring any integration credentials."""

    app_env: AppEnvironment = "local"
    dry_run: StrictBool = True
    app_timezone: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = (
        "Asia/Seoul"
    )

    @field_validator("dry_run", mode="before")
    @classmethod
    def _parse_dry_run(cls, value: object) -> object:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"true", "false"}:
                return normalized == "true"
        return value


class RepositorySettings(EnvironmentSettings):
    """Repositories selected explicitly for activity collection."""

    target_repositories: tuple[RepositoryName, ...] = ()
