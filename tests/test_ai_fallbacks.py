from __future__ import annotations

import json

import httpx
import pytest
import respx

from app.config import Settings
from app.services.ai import AIService, parse_fallback_routes

OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
SCORE = {"score": 88, "field": "Genel", "rationale": "Uygun.", "suitable": True}


def _openrouter(settings: Settings, primary: str, fallbacks: list[str]) -> Settings:
    settings.ai_provider = "openrouter"
    settings.openrouter_api_key = "test-only-key"
    settings.openrouter_model = primary
    settings.ai_fallbacks = fallbacks
    return settings


def test_parse_routes_keeps_model_suffix_and_drops_unknown() -> None:
    assert parse_fallback_routes(
        "openrouter:meta-llama/llama-3.3-70b-instruct:free, gemini_api , nope:x"
    ) == [
        ("openrouter", "meta-llama/llama-3.3-70b-instruct:free"),
        ("gemini_api", ""),
    ]


def test_backup_without_credentials_is_skipped(test_settings: Settings) -> None:
    _openrouter(test_settings, "primary/model", ["gemini_api:gemini-2.5-flash"])
    test_settings.gemini_api_key = ""

    service = AIService(test_settings)

    assert service.fallbacks == []
    assert service.route_names == ["openrouter:primary/model"]


@pytest.mark.asyncio
@respx.mock
async def test_failed_primary_switches_to_backup_and_cools_down(
    test_settings: Settings,
) -> None:
    _openrouter(test_settings, "primary/model", ["openrouter:backup/model:free"])
    models: list[str] = []

    def reply(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        models.append(model)
        if model == "primary/model":
            return httpx.Response(404, json={"error": "model removed"})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(SCORE)}}]}
        )

    respx.post(OPENROUTER).mock(side_effect=reply)
    service = AIService(test_settings)
    try:
        first = await service.score_candidate({"title": "CTO"}, {"target_areas": []})
        second = await service.score_candidate({"title": "CTO"}, {"target_areas": []})
    finally:
        await service.aclose()

    assert first.score == second.score == 88
    # The dead primary is tried once, then skipped while it cools down.
    assert models == ["primary/model", "backup/model:free", "backup/model:free"]


@pytest.mark.asyncio
@respx.mock
async def test_all_routes_failing_returns_safe_local_result(
    test_settings: Settings,
) -> None:
    _openrouter(test_settings, "primary/model", ["openrouter:backup/model"])
    route = respx.post(OPENROUTER).mock(return_value=httpx.Response(500))

    service = AIService(test_settings)
    try:
        result = await service.classify_reply("Maalesef katılamıyorum.")
    finally:
        await service.aclose()

    assert route.call_count == 2
    assert result.disposition == "OLUMSUZ"
