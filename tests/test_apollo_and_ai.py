from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
import respx

from app.config import Settings
from app.services.ai import AIService, ReplyDisposition
from app.services.apollo import ApolloEnrichmentRequest, ApolloSearchRequest, ApolloService


@pytest.mark.asyncio
async def test_fixture_apollo_paginates_and_deduplicates(
    test_settings: Settings,
) -> None:
    fixture = {
        "people": [
            {
                "person_id": "p1",
                "first_name": "Ada",
                "title": "AI Director",
                "country": "Turkey",
                "linkedin_url": "https://linkedin.com/in/demo-ada",
                "email": "ada@corp.example",
            },
            {
                "id": "p1",
                "first_name": "Ada duplicate",
                "title": "AI Director",
                "country": "Turkey",
            },
            {
                "id": "p2",
                "first_name": "Bora",
                "last_name": "Ak",
                "title": "Health AI Head",
                "country": "Turkey",
                "email": "bora@corp.example",
            },
            {
                "id": "p3",
                "first_name": "Cem",
                "title": "Robotics Founder",
                "country": "Turkey",
            },
        ]
    }
    test_settings.apollo_fixture_path.write_text(
        json.dumps(fixture), encoding="utf-8"
    )
    service = ApolloService(test_settings)
    try:
        page_one = await service.search_people(
            ApolloSearchRequest(locations=["Turkey"], page=1, per_page=2)
        )
        page_two = await service.search_people(
            ApolloSearchRequest(locations=["Turkey"], page=2, per_page=2)
        )
        enriched = await service.enrich_person(
            ApolloEnrichmentRequest(apollo_id="p2")
        )
    finally:
        await service.aclose()

    assert page_one.fixture is True
    assert page_one.total_entries == 3
    assert page_one.total_pages == 2
    assert [person.id for person in page_one.people] == ["p1", "p2"]
    assert [person.id for person in page_two.people] == ["p3"]
    assert enriched is not None and enriched.email == "bora@corp.example"


@pytest.mark.asyncio
async def test_fixture_apollo_handles_120_candidates_across_pages(
    test_settings: Settings,
) -> None:
    fixture = {
        "people": [
            {
                "id": f"bulk-{index:03d}",
                "first_name": f"Aday {index}",
                "title": "AI Director",
                "country": "Turkey",
            }
            for index in range(120)
        ]
    }
    test_settings.apollo_fixture_path.write_text(
        json.dumps(fixture), encoding="utf-8"
    )
    service = ApolloService(test_settings)
    try:
        people = []
        for page in range(1, 4):
            result = await service.search_people(
                ApolloSearchRequest(locations=["Turkey"], page=page, per_page=50)
            )
            people.extend(result.people)
    finally:
        await service.aclose()

    assert len(people) == 120
    assert len({person.id for person in people}) == 120
    assert result.total_entries == 120
    assert result.total_pages == 3


@pytest.mark.asyncio
async def test_fixture_enrichment_never_returns_personal_email(
    test_settings: Settings,
) -> None:
    test_settings.apollo_fixture_path.write_text(
        json.dumps(
            {
                "people": [
                    {
                        "id": "personal-1",
                        "first_name": "Demo",
                        "email": "demo@gmail.com",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    service = ApolloService(test_settings)
    try:
        enriched = await service.enrich_person(
            ApolloEnrichmentRequest(apollo_id="personal-1")
        )
    finally:
        await service.aclose()

    assert enriched is not None
    assert enriched.email is None


@pytest.mark.asyncio
async def test_ai_fallback_classifies_clear_and_automatic_replies(
    test_settings: Settings,
) -> None:
    service = AIService(test_settings)
    try:
        positive = await service.classify_reply(
            "I am interested and would be happy to participate."
        )
        automatic = await service.classify_reply(
            "Automatic reply: I am out of office until Monday."
        )
    finally:
        await service.aclose()

    assert positive.disposition == ReplyDisposition.POSITIVE
    assert positive.confidence >= 0.85
    assert automatic.disposition == ReplyDisposition.UNCERTAIN
    assert automatic.is_auto_reply is True
    assert automatic.needs_manual_review is True


@pytest.mark.asyncio
async def test_vertex_glm_uses_structured_json_output(
    test_settings: Settings,
) -> None:
    calls: list[dict[str, object]] = []

    class FakeModels:
        async def generate_content(self, **kwargs: object) -> SimpleNamespace:
            calls.append(dict(kwargs))
            return SimpleNamespace(
                text=json.dumps(
                    {
                        "score": 91,
                        "field": "Sağlıkta Yapay Zeka",
                        "rationale": "Alan ve kıdem hedefleriyle güçlü eşleşme.",
                        "suitable": True,
                    },
                    ensure_ascii=False,
                )
            )

        async def count_tokens(self, **_: object) -> SimpleNamespace:
            return SimpleNamespace(input_tokens=1)

    fake_client = SimpleNamespace(models=FakeModels())
    service = AIService(test_settings, client=fake_client)
    result = await service.score_candidate(
        {"title": "AI Director"},
        {"target_areas": ["Sağlıkta Yapay Zeka"]},
    )

    assert result.score == 91
    assert result.suitable is True
    assert calls[0]["model"] == "zai-org/glm-5.2-maas"
    config = calls[0]["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema["title"] == "CandidateScore"


def test_gemini_api_provider_builds_api_key_client(
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_with: dict[str, object] = {}

    class FakeAsyncClient:
        async def aclose(self) -> None:
            return None

    class FakeRootClient:
        def __init__(self) -> None:
            self.aio = FakeAsyncClient()

        def close(self) -> None:
            return None

    def fake_client(**kwargs: object) -> FakeRootClient:
        created_with.update(kwargs)
        return FakeRootClient()

    monkeypatch.setattr("app.services.ai.genai.Client", fake_client)
    test_settings.ai_provider = "gemini_api"
    test_settings.gemini_api_key = "test-only-key"
    test_settings.writing_model = "gemini-2.5-flash"
    test_settings.classification_model = "gemini-2.5-flash"

    service = AIService(test_settings)

    assert service.configured is True
    assert created_with == {"api_key": "test-only-key"}


@pytest.mark.asyncio
@respx.mock
async def test_zai_glm_uses_chat_completions_json_mode(
    test_settings: Settings,
) -> None:
    test_settings.ai_provider = "zai_api"
    test_settings.zai_api_key = "test-only-key"
    test_settings.writing_model = "glm-5.3"
    test_settings.classification_model = "glm-5.3"
    route = respx.post(
        "https://api.z.ai/api/paas/v4/chat/completions"
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "score": 93,
                                    "field": "Sağlıkta Yapay Zeka",
                                    "rationale": "Güçlü eşleşme.",
                                    "suitable": True,
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            },
        )
    )

    service = AIService(test_settings)
    try:
        result = await service.score_candidate(
            {"title": "AI Director"},
            {"target_areas": ["Sağlıkta Yapay Zeka"]},
        )
    finally:
        await service.aclose()

    assert result.score == 93
    assert route.called
    request = json.loads(route.calls[0].request.content)
    assert request["model"] == "glm-5.3"
    assert request["response_format"] == {"type": "json_object"}
    assert request["thinking"] == {"type": "enabled"}
    assert route.calls[0].request.headers["authorization"] == "Bearer test-only-key"
