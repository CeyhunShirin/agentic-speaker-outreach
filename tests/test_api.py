from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

import app.main as api
from app.config import Settings
from app.models import ApprovalStatus, Candidate, Channel, Communication, WorkflowStatus


class AsyncCloser:
    async def aclose(self) -> None:
        return None


def test_campaign_candidate_dashboard_and_export_endpoints(
    test_settings: Settings,
    monkeypatch: Any,
) -> None:
    lifecycle_workflow = SimpleNamespace(
        apollo=AsyncCloser(),
        ai=AsyncCloser(),
        outlook=AsyncCloser(),
        cancel_pending_followups=lambda candidate_id: None,
    )
    monkeypatch.setattr(api, "settings", test_settings)
    monkeypatch.setattr(
        api,
        "build_workflow",
        lambda settings, repository: lifecycle_workflow,
    )

    with TestClient(api.app) as client:
        created = client.post(
            "/api/campaigns",
            headers={"Idempotency-Key": "api-campaign-1"},
            json={
                "name": "AI Summit 3",
                "target_areas": ["AI", "Health"],
                "followup_days": [5, 10],
            },
        )
        assert created.status_code == 201
        campaign_id = created.json()["campaign_id"]
        replay = client.post(
            "/api/campaigns",
            headers={"Idempotency-Key": "api-campaign-1"},
            json={"name": "Aynı istek yeniden oynatıldı"},
        )
        assert replay.status_code == 201
        assert replay.json()["campaign_id"] == campaign_id
        assert len(client.get("/api/campaigns").json()) == 1
        assert client.get("/api/campaigns").json()[0]["name"] == "AI Summit 3"

        repository = api.repository(SimpleNamespace(app=api.app))
        candidate = repository.save_candidate(
            Candidate(
                campaign_id=campaign_id,
                first_name="Ada",
                organization="Acme",
            )
        )

        shortlisted = client.post(
            f"/api/candidates/{candidate.candidate_id}/shortlist"
        )
        assert shortlisted.status_code == 200
        assert shortlisted.json()["workflow_status"] == WorkflowStatus.SHORTLISTED.value

        removed = client.delete(
            f"/api/candidates/{candidate.candidate_id}/shortlist"
        )
        assert removed.status_code == 200
        assert removed.json()["workflow_status"] == WorkflowStatus.NEW.value

        shortlisted = client.post(
            f"/api/candidates/{candidate.candidate_id}/shortlist"
        )
        assert shortlisted.status_code == 200

        dashboard = client.get("/api/dashboard")
        assert dashboard.status_code == 200
        assert dashboard.json()["total_candidates"] == 1
        assert dashboard.json()["shortlisted"] == 1

        message = repository.save_communication(
            Communication(
                candidate_id=candidate.candidate_id,
                campaign_id=campaign_id,
                channel=Channel.LINKEDIN,
                content="Bu gövde aktivite API'sinde dönmemeli",
                approval_status=ApprovalStatus.AWAITING,
            )
        )
        activity = client.get("/api/activity").json()
        assert activity[0]["activity_id"] == message.communication_id
        assert activity[0]["event"] == "Taslak onay bekliyor"
        assert "content" not in activity[0]

        candidate.manual_review = True
        candidate.notes = "Operatör kararı gerekli"
        repository.save_candidate(candidate)
        repository.set_system_value("unmatched:graph-message-1", "Re: Bilinmeyen davet")
        issues = client.get("/api/issues").json()
        assert {item["kind"] for item in issues} == {
            "MANUEL_İNCELEME",
            "OUTLOOK_EŞLEŞME",
        }
        assert all("access_token" not in item for item in issues)

        resolved = client.patch(
            f"/api/candidates/{candidate.candidate_id}",
            headers={"Idempotency-Key": "manual-resolution-1"},
            json={"response_status": "OLUMLU"},
        )
        assert resolved.status_code == 200
        assert resolved.json()["workflow_status"] == "TAMAMLANDI"
        assert resolved.json()["manual_review"] is False

        export = client.get("/api/export")
        assert export.status_code == 200
        assert export.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        assert export.content.startswith(b"PK")


def test_missing_candidate_returns_json_404(
    test_settings: Settings,
    monkeypatch: Any,
) -> None:
    lifecycle_workflow = SimpleNamespace(
        apollo=AsyncCloser(),
        ai=AsyncCloser(),
        outlook=AsyncCloser(),
        cancel_pending_followups=lambda candidate_id: None,
    )
    monkeypatch.setattr(api, "settings", test_settings)
    monkeypatch.setattr(
        api,
        "build_workflow",
        lambda settings, repository: lifecycle_workflow,
    )

    with TestClient(api.app) as client:
        response = client.get("/api/candidates/missing")

    assert response.status_code == 404
    assert "detail" in response.json()
