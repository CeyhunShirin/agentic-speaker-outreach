from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from app.config import Settings
from app.services.gmail import GmailService
from app.workflow import SpeakerWorkflow


@pytest.mark.asyncio
async def test_gmail_authorization_requests_draft_compatible_scopes(tmp_path) -> None:
    settings = SimpleNamespace(
        gmail_client_id="client",
        gmail_client_secret="secret",
        gmail_redirect_uri="https://summit.example/api/integrations/gmail/oauth/callback",
        gmail_client_state="a-long-random-client-state-for-tests",
        gmail_token_cache_path=tmp_path / "gmail_tokens.json",
    )
    service = GmailService(settings)
    try:
        query = parse_qs(urlparse(service.create_authorization_url()).query)
    finally:
        await service.aclose()

    scopes = query["scope"][0].split()
    # The adapter creates and sends drafts, which gmail.send alone does not allow.
    assert "https://www.googleapis.com/auth/gmail.compose" in scopes
    assert "https://www.googleapis.com/auth/gmail.readonly" in scopes
    assert query["access_type"] == ["offline"]


@pytest.mark.asyncio
async def test_subscription_renewal_is_skipped_for_gmail() -> None:
    fake_workflow = SimpleNamespace(
        settings=SimpleNamespace(
            email_provider="gmail", public_webhook_url="https://summit.example/api/webhooks/outlook"
        ),
        # GmailService has no create_subscription; reaching it would raise.
        outlook=SimpleNamespace(configured=True),
    )

    assert await SpeakerWorkflow.renew_outlook_subscription(fake_workflow) == ""


def test_production_rejects_weak_gmail_client_state(tmp_path) -> None:
    settings = Settings(
        _env_file=None,
        app_env="production",
        data_dir=tmp_path,
        email_provider="gmail",
        gmail_client_state="replace-with-a-long-random-secret",
        public_webhook_url="",
    )

    with pytest.raises(ValueError, match="GMAIL_CLIENT_STATE"):
        settings.ensure_directories()
