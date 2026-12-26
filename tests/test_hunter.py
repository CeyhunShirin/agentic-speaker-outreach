from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
import respx

from app.services.hunter import HunterError, HunterService

FINDER = "https://api.hunter.io/v2/email-finder"


def _service(min_score: int = 90) -> HunterService:
    return HunterService(SimpleNamespace(hunter_api_key="test-only-key", hunter_min_score=min_score))


def _found(email: str, score: int, status: str | None) -> httpx.Response:
    return httpx.Response(
        200, json={"data": {"email": email, "score": score, "verification": {"status": status}}}
    )


@pytest.mark.asyncio
@respx.mock
async def test_verified_address_is_returned_with_domain_lookup() -> None:
    route = respx.get(FINDER).mock(return_value=_found("ada.yilmaz@corp.example", 96, "valid"))
    service = _service()
    try:
        found = await service.find_email(
            first_name="Ada", last_name="Yılmaz", domain="https://www.corp.example/about"
        )
    finally:
        await service.aclose()

    assert found is not None and found.email == "ada.yilmaz@corp.example"
    params = route.calls[0].request.url.params
    assert params["domain"] == "corp.example"
    assert "company" not in params


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize(
    ("email", "score", "status"),
    [
        ("ada@corp.example", 70, "accept_all"),  # catch-all below the score bar
        ("ada@corp.example", 99, "unknown"),
        ("ada@corp.example", 99, None),
        ("ada@gmail.com", 99, "valid"),  # personal address
    ],
)
async def test_unverified_or_personal_addresses_are_dropped(
    email: str, score: int, status: str | None
) -> None:
    respx.get(FINDER).mock(return_value=_found(email, score, status))
    service = _service()
    try:
        assert await service.find_email(first_name="Ada", last_name="Kaya", company="Corp") is None
    finally:
        await service.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_masked_surname_is_not_sent_to_hunter() -> None:
    route = respx.get(FINDER).mock(return_value=_found("x@corp.example", 99, "valid"))
    service = _service()
    try:
        assert await service.find_email(first_name="Ada", last_name="Ka***a", company="Corp") is None
    finally:
        await service.aclose()
    assert not route.called


@pytest.mark.asyncio
@respx.mock
async def test_quota_exhaustion_is_reported() -> None:
    respx.get(FINDER).mock(return_value=httpx.Response(429))
    service = _service()
    try:
        with pytest.raises(HunterError, match="arama hakkı"):
            await service.find_email(first_name="Ada", last_name="Kaya", company="Corp")
    finally:
        await service.aclose()
