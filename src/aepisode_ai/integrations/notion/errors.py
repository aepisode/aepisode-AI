"""Notion errors without credentials or external response content."""


class NotionError(Exception):
    """Base error for Notion integration failures."""


class NotionHttpError(NotionError):
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"Notion API request failed (HTTP {status_code}).")


class NotionAuthenticationError(NotionHttpError):
    """Notion rejected the connection token."""


class NotionRateLimitError(NotionHttpError):
    """Notion rate limited the request or is temporarily overloaded."""


class NotionNetworkError(NotionError):
    """Communication with Notion failed."""


class NotionTimeoutError(NotionNetworkError):
    """The Notion request timed out."""


class NotionResponseError(NotionError):
    """Notion returned invalid or inconsistent data."""


class NotionIncompleteResultError(NotionResponseError):
    """The query could not return all matching pages."""
