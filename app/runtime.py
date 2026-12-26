from __future__ import annotations

from functools import lru_cache

from app.config import Settings, get_settings
from app.excel_repository import ExcelRepository
from app.services import (
    AIService,
    ApolloService,
    GmailService,
    HunterService,
    OutlookService,
)
from app.workflow import SpeakerWorkflow


@lru_cache
def get_repository() -> ExcelRepository:
    settings = get_settings()
    return ExcelRepository(settings.excel_path, settings.backup_retention_days)


def build_workflow(
    settings: Settings | None = None,
    repository: ExcelRepository | None = None,
) -> SpeakerWorkflow:
    settings = settings or get_settings()
    repository = repository or get_repository()
    return SpeakerWorkflow(
        settings=settings,
        repository=repository,
        apollo=ApolloService(settings),
        ai=AIService(settings),
        outlook=(
            GmailService(settings)
            if settings.email_provider == "gmail"
            else OutlookService(settings)
        ),
        hunter=HunterService(settings),
    )
