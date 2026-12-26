"""Offline end-to-end smoke check for the core outreach workflow."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

from app.config import Settings
from app.excel_repository import ExcelRepository
from app.models import (
    ApprovalStatus,
    Campaign,
    Channel,
    MessageType,
    ResponseStatus,
    WorkflowStatus,
)
from app.runtime import build_workflow


async def main() -> None:
    configured_root = os.getenv("AISUMMIT_SMOKE_DATA_DIR", "").strip()
    root = (
        Path(configured_root)
        if configured_root
        else Path(tempfile.mkdtemp(prefix="aisummit-smoke-"))
    )
    root.mkdir(parents=True, exist_ok=True)
    # Ignore .env so real keys can never turn this offline check into live calls.
    settings = Settings(
        _env_file=None,
        linkedin_enabled=True,
        data_dir=root,
        excel_path=root / "summit.xlsx",
        checkpoint_db_path=root / "checkpoint.sqlite3",
        apollo_fixture_path=Path("fixtures/apollo_people.json"),
        google_cloud_project="",
        apollo_api_key="",
        microsoft_tenant_id="",
        microsoft_client_id="",
        microsoft_client_secret="",
    )
    repository = ExcelRepository(settings.excel_path)
    campaign = repository.save_campaign(
        Campaign(name="Smoke Summit", target_locations=["Turkey"], target_areas=[])
    )
    workflow = build_workflow(settings, repository)
    try:
        candidates = await workflow.discover_candidates(campaign.campaign_id, 5)
        assert candidates, "Fixture discovery returned no candidates"
        candidate = candidates[0]
        candidate.workflow_status = WorkflowStatus.SHORTLISTED
        repository.save_candidate(candidate)
        candidate = await workflow.enrich_candidate(candidate.candidate_id)

        await workflow.start_draft(
            candidate.candidate_id,
            "msg_smoke",
            Channel.LINKEDIN.value,
            MessageType.INITIAL.value,
        )
        draft = repository.get_communication("msg_smoke")
        assert draft.approval_status == ApprovalStatus.AWAITING

        await workflow.resume_draft(candidate.candidate_id, "msg_smoke", True)
        approved = repository.get_communication("msg_smoke")
        assert approved.approval_status == ApprovalStatus.APPROVED
        await workflow.log_linkedin(candidate.candidate_id, "SENT", approved.content)
        assert (
            repository.get_candidate(candidate.candidate_id).response_status
            == ResponseStatus.WAITING
        )

        await workflow.log_linkedin(
            candidate.candidate_id,
            "REPLY",
            "Memnuniyetle katılmak isterim, teşekkürler.",
        )
        final_candidate = repository.get_candidate(candidate.candidate_id)
        assert final_candidate.response_status == ResponseStatus.POSITIVE
        assert repository.healthy()
        print(
            {
                "candidates": len(candidates),
                "final": final_candidate.response_status,
                "excel": str(settings.excel_path),
            }
        )
    finally:
        await workflow.apollo.aclose()
        await workflow.ai.aclose()
        await workflow.outlook.aclose()


if __name__ == "__main__":
    asyncio.run(main())
