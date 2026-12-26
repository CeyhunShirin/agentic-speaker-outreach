from __future__ import annotations

import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.services.outlook import OutlookConfigurationError, OutlookService


@pytest.mark.asyncio
async def test_delegated_oauth_persists_and_refreshes_without_exposing_tokens(
    tmp_path,
) -> None:
    requests: list[dict[str, list[str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode("utf-8"))
        requests.append(form)
        if form.get("grant_type") == ["authorization_code"]:
            return httpx.Response(
                200,
                json={
                    "access_token": "access-initial",
                    "refresh_token": "refresh-initial",
                    "expires_in": 3600,
                    "scope": "Mail.ReadWrite Mail.Send offline_access",
                    "token_type": "Bearer",
                },
            )
        return httpx.Response(
            200,
            json={
                "access_token": "access-refreshed",
                "expires_in": 3600,
                "token_type": "Bearer",
            },
        )

    cache_path = tmp_path / "tokens.json"
    settings = SimpleNamespace(
        microsoft_tenant_id="tenant",
        microsoft_client_id="client",
        microsoft_client_secret="secret",
        microsoft_auth_mode="delegated",
        microsoft_mailbox="me",
        microsoft_client_state="a-long-random-client-state",
        microsoft_graph_base_url="https://graph.microsoft.com/v1.0",
        outlook_redirect_uri="https://summit.example/callback",
        microsoft_token_cache_path=cache_path,
        http_timeout_seconds=5,
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = OutlookService(settings, client=client)
    try:
        authorize_url = service.create_authorization_url()
        query = parse_qs(urlparse(authorize_url).query)
        state = query["state"][0]

        assert "offline_access" in query["scope"][0]
        assert "Mail.ReadWrite" in query["scope"][0]
        assert service.configured is False

        await service.exchange_authorization_code("one-time-code", state)
        assert service.configured is True
        assert await service.get_access_token() == "access-initial"
        assert await service.get_access_token(force_refresh=True) == "access-refreshed"
    finally:
        await client.aclose()

    stored = json.loads(cache_path.read_text(encoding="utf-8"))
    assert stored["refresh_token"] == "refresh-initial"
    assert stored["access_token"] == "access-refreshed"
    assert "one-time-code" not in cache_path.read_text(encoding="utf-8")
    assert requests[1]["refresh_token"] == ["refresh-initial"]


@pytest.mark.asyncio
async def test_delegated_oauth_rejects_tampered_state(tmp_path) -> None:
    settings = SimpleNamespace(
        microsoft_tenant_id="tenant",
        microsoft_client_id="client",
        microsoft_client_secret="secret",
        microsoft_auth_mode="delegated",
        microsoft_mailbox="me",
        microsoft_client_state="a-long-random-client-state",
        microsoft_graph_base_url="https://graph.microsoft.com/v1.0",
        outlook_redirect_uri="https://summit.example/callback",
        microsoft_token_cache_path=tmp_path / "tokens.json",
        http_timeout_seconds=5,
    )
    service = OutlookService(settings)
    try:
        with pytest.raises(OutlookConfigurationError, match="state"):
            await service.exchange_authorization_code("code", "tampered")
    finally:
        await service.aclose()
