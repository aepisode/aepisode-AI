"""Shared HTTP transport rules for integrations that handle their own responses."""

import httpx


def require_hook_free_client(client: httpx.AsyncClient) -> None:
    """Reject hooks that could change credentials or interrupt response processing."""
    if any(client.event_hooks.values()):
        raise ValueError("The shared HTTP client must not have request or response event hooks.")


async def send_prepared_request(
    client: httpx.AsyncClient, request: httpx.Request
) -> httpx.Response:
    """Send an integration-owned request without client auth, redirects or event hooks.

    Check again before each attempt because callers own the client. Callers must
    not change its event hooks while integrations are using it.
    """
    require_hook_free_client(client)
    return await client.send(request, auth=None, follow_redirects=False)
