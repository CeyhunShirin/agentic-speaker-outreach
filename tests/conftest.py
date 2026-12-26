from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from app.config import Settings
from app.excel_repository import ExcelRepository


@pytest.fixture
def tmp_path() -> Iterator[Path]:
    """Workspace-local replacement for pytest's sandbox-inaccessible temp root."""

    path = Path.cwd() / "tests" / ".artifacts" / uuid4().hex
    path.mkdir(parents=True, exist_ok=False)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=False)


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    settings = Settings(
        # A developer's real .env must never leak into the tests.
        _env_file=None,
        data_dir=tmp_path,
        excel_path=tmp_path / "aisummit_konusmacilar.xlsx",
        checkpoint_db_path=tmp_path / "langgraph.sqlite3",
        apollo_fixture_path=tmp_path / "apollo_people.json",
        redis_url="redis://127.0.0.1:1/15",
        ai_provider="vertex_model_garden",
        gemini_api_key="",
        zai_api_key="",
        google_cloud_project="",
        writing_model="zai-org/glm-5.2-maas",
        classification_model="zai-org/glm-5.2-maas",
        ai_fallbacks=[],
        apollo_api_key="",
        hunter_api_key="",
        # Existing tests drive each step by hand and cover the LinkedIn path;
        # tests for the automatic e-mail-only flow switch these explicitly.
        auto_outreach_on_shortlist=False,
        linkedin_enabled=True,
        microsoft_tenant_id="",
        microsoft_client_id="",
        microsoft_client_secret="",
        microsoft_mailbox="me",
        use_inline_tasks=True,
    )
    settings.ensure_directories()
    return settings


@pytest.fixture
def repository(test_settings: Settings) -> ExcelRepository:
    return ExcelRepository(test_settings.excel_path, backup_retention_days=30)


@pytest.fixture(autouse=True)
def disable_event_publication(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests must never wait for or publish to a real Redis instance."""

    monkeypatch.setattr("app.workflow.publish_event", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.main.publish_event", lambda *args, **kwargs: None)
