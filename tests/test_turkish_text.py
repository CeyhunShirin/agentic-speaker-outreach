"""Capital "İ" must behave like "i" everywhere text is matched."""

from __future__ import annotations

import pytest

from app.config import Settings
from app.models import Candidate
from app.rag import LocalRagStore
from app.services import AIService


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("command", "location"),
    [
        ("İstanbul'da sağlık alanında 5 konuşmacı bul", "Istanbul"),
        ("İZMİR için teknoloji alanında 5 konuşmacı bul", "Izmir"),
        ("istanbul için 5 konuşmacı bul", "Istanbul"),
    ],
)
async def test_city_in_a_command_is_kept(
    test_settings: Settings, command: str, location: str
) -> None:
    plan = await AIService(test_settings).plan_agent_command(command)
    assert plan.target_locations == [location]


@pytest.mark.asyncio
async def test_opt_out_starting_with_a_capital_is_detected(test_settings: Settings) -> None:
    result = await AIService(test_settings).classify_reply("İletişim kurmayın lütfen.")
    assert result.is_opt_out


def test_knowledge_search_ignores_turkish_capitals(tmp_path) -> None:
    store = LocalRagStore(tmp_path / "rag.sqlite3")
    store.add_document("Mekan", "Etkinlik İstanbul içinde yapılır.")
    assert store.search("istanbul")


def test_candidate_search_ignores_turkish_capitals(repository) -> None:
    repository.save_candidate(Candidate(campaign_id="cmp_1", first_name="İpek", last_name="Demo"))
    assert len(repository.list_candidates(search="ipek")) == 1
