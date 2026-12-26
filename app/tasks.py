from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from celery import Celery
from celery.schedules import crontab

from app.config import get_settings
from app.events import publish_event
from app.models import WorkflowStatus
from app.runtime import build_workflow, get_repository


T = TypeVar("T")
settings = get_settings()

celery_app = Celery("aisummit", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone=settings.scheduler_timezone,
    enable_utc=True,
    task_track_started=True,
    result_expires=86400,
    beat_schedule={
        "outlook-delta-every-five-minutes": {
            "task": "aisummit.sync_outlook",
            "schedule": 300.0,
        },
        "prepare-followups-hourly": {
            "task": "aisummit.prepare_followups",
            "schedule": 3600.0,
        },
        "renew-outlook-subscription-daily": {
            "task": "aisummit.renew_outlook_subscription",
            "schedule": 86400.0,
        },
        "outlook-full-reconciliation-nightly": {
            "task": "aisummit.reconcile_outlook",
            "schedule": crontab(hour=2, minute=15),
        },
    },
)


def _run(operation: Callable[[Any], Awaitable[T]]) -> T:
    async def runner() -> T:
        workflow = build_workflow()
        try:
            return await operation(workflow)
        finally:
            await workflow.apollo.aclose()
            await workflow.ai.aclose()
            await workflow.outlook.aclose()
            if getattr(workflow, "hunter", None) is not None:
                await workflow.hunter.aclose()

    return asyncio.run(runner())


def _mark_error(candidate_id: str, exc: Exception) -> None:
    if not candidate_id:
        return
    try:
        repository = get_repository()
        candidate = repository.get_candidate(candidate_id)
        candidate.workflow_status = WorkflowStatus.ERROR
        candidate.manual_review = True
        candidate.notes = f"{candidate.notes}\nİş hatası: {type(exc).__name__}".strip()
        repository.save_candidate(candidate)
        publish_event("candidate.error", candidate_id)
    except Exception:
        return


@celery_app.task(name="aisummit.discover_candidates", bind=True)
def discover_candidates_task(
    self: Any,
    campaign_id: str,
    max_results: int = 100,
    minimum_fit_score: int = 0,
    candidate_names: list[str] | None = None,
) -> dict[str, Any]:
    try:
        candidates = _run(
            lambda workflow: workflow.discover_candidates(
                campaign_id, max_results, minimum_fit_score, candidate_names
            )
        )
        return {
            "campaign_id": campaign_id,
            "candidate_ids": [candidate.candidate_id for candidate in candidates],
            "count": len(candidates),
        }
    except Exception as exc:
        raise RuntimeError(f"Discovery failed: {type(exc).__name__}") from None


@celery_app.task(name="aisummit.enrich_candidate", bind=True)
def enrich_candidate_task(self: Any, candidate_id: str) -> dict[str, Any]:
    try:
        candidate = _run(lambda workflow: workflow.enrich_candidate(candidate_id))
        return {
            "candidate_id": candidate.candidate_id,
            "workflow_status": str(candidate.workflow_status),
        }
    except Exception as exc:
        _mark_error(candidate_id, exc)
        raise RuntimeError(f"Enrichment failed: {type(exc).__name__}") from None


@celery_app.task(name="aisummit.prepare_outreach", bind=True)
def prepare_outreach_task(self: Any, candidate_id: str) -> dict[str, Any]:
    """Shortlist follow-up: find the e-mail, then draft the first invitation."""
    try:
        candidate = _run(lambda workflow: workflow.prepare_outreach(candidate_id))
        return {
            "candidate_id": candidate.candidate_id,
            "workflow_status": str(candidate.workflow_status),
            "email_found": bool(candidate.email),
        }
    except Exception as exc:
        _mark_error(candidate_id, exc)
        raise RuntimeError(f"Outreach preparation failed: {type(exc).__name__}") from None


@celery_app.task(name="aisummit.start_draft", bind=True)
def start_draft_task(
    self: Any,
    candidate_id: str,
    communication_id: str,
    channel: str,
    message_type: str,
) -> dict[str, Any]:
    try:
        async def operation(workflow: Any) -> dict[str, Any]:
            await workflow.start_draft(
                candidate_id, communication_id, channel, message_type
            )
            # LangGraph's Interrupt object is intentionally not placed in the
            # Redis result backend; only technical identifiers leave the worker.
            return {
                "candidate_id": candidate_id,
                "communication_id": communication_id,
                "stage": "awaiting_approval",
            }

        return _run(operation)
    except Exception as exc:
        _mark_error(candidate_id, exc)
        raise RuntimeError(f"Draft generation failed: {type(exc).__name__}") from None


@celery_app.task(name="aisummit.resume_draft", bind=True)
def resume_draft_task(
    self: Any,
    candidate_id: str,
    communication_id: str,
    approved: bool,
) -> dict[str, Any]:
    try:
        async def operation(workflow: Any) -> dict[str, Any]:
            result = await workflow.resume_draft(
                candidate_id, communication_id, approved
            )
            return {
                "candidate_id": candidate_id,
                "communication_id": communication_id,
                "stage": str(result.get("stage") or "completed"),
            }

        return _run(operation)
    except Exception as exc:
        _mark_error(candidate_id, exc)
        raise RuntimeError(f"Approval continuation failed: {type(exc).__name__}") from None


@celery_app.task(name="aisummit.process_outlook_message", bind=True)
def process_outlook_message_task(self: Any, message_id: str) -> dict[str, Any] | None:
    async def operation(workflow: Any) -> dict[str, Any] | None:
        message = await workflow.outlook.get_message(message_id)
        communication = await workflow.handle_outlook_message(message)
        return (
            {
                "processed": True,
                "candidate_id": communication.candidate_id,
                "communication_id": communication.communication_id,
            }
            if communication
            else None
        )

    try:
        return _run(operation)
    except Exception as exc:
        raise RuntimeError(f"Outlook processing failed: {type(exc).__name__}") from None


@celery_app.task(name="aisummit.sync_outlook")
def sync_outlook_task() -> int:
    return _run(lambda workflow: workflow.sync_outlook_delta())


@celery_app.task(name="aisummit.prepare_followups")
def prepare_followups_task() -> int:
    return _run(lambda workflow: workflow.prepare_due_followups())


@celery_app.task(name="aisummit.renew_outlook_subscription")
def renew_outlook_subscription_task() -> str:
    return _run(lambda workflow: workflow.renew_outlook_subscription())


@celery_app.task(name="aisummit.reconcile_outlook")
def reconcile_outlook_task() -> int:
    async def operation(workflow: Any) -> int:
        workflow.repository.set_system_value("outlook_delta_url", "")
        return await workflow.sync_outlook_delta()

    return _run(operation)
