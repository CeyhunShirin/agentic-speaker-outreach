from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from openpyxl import load_workbook

from app.excel_repository import ExcelRepository
from app.models import Campaign, Candidate, Channel, Communication, WorkflowStatus


def test_workbook_schema_is_created_and_system_sheet_is_hidden(
    repository: ExcelRepository,
) -> None:
    workbook = load_workbook(repository.export_path(), read_only=False)
    try:
        assert workbook.sheetnames == ["Kampanyalar", "Adaylar", "Iletisim", "_Sistem"]
        assert workbook["_Sistem"].sheet_state == "hidden"
        assert workbook["Kampanyalar"]["A1"].value == "campaign_id"
        assert workbook["Adaylar"]["A1"].value == "candidate_id"
        assert workbook["Iletisim"]["A1"].value == "communication_id"
    finally:
        workbook.close()
    assert repository.healthy() is True


def test_crud_round_trip_and_search(repository: ExcelRepository) -> None:
    campaign = repository.save_campaign(
        Campaign(
            name="AI Summit 3",
            target_areas=["Yapay Zeka", "Sağlık"],
            area_quotas={"Yapay Zeka": 3},
            followup_days=[5, 10],
        )
    )
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ayşe",
            last_name="Yılmaz",
            title="Yapay Zeka Direktörü",
            organization="Örnek Sağlık",
            email="ayse@example.org",
            linkedin_url="https://linkedin.com/in/demo-ayse",
        )
    )
    communication = repository.save_communication(
        Communication(
            candidate_id=candidate.candidate_id,
            campaign_id=campaign.campaign_id,
            channel=Channel.EMAIL,
            subject="Davet",
            content="Merhaba",
        )
    )

    loaded_campaign = repository.get_campaign(campaign.campaign_id)
    loaded_candidate = repository.get_candidate(candidate.candidate_id)
    loaded_message = repository.get_communication(communication.communication_id)

    assert loaded_campaign.target_areas == ["Yapay Zeka", "Sağlık"]
    assert loaded_campaign.area_quotas == {"Yapay Zeka": 3}
    assert loaded_candidate.first_name == "Ayşe"
    assert loaded_message.subject == "Davet"
    assert repository.list_candidates(search="örnek sağlık") == [loaded_candidate]


def test_candidate_batch_deduplicates_apollo_linkedin_and_email(
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Dedup"))
    candidates = [
        Candidate(
            candidate_id="cand-1",
            campaign_id=campaign.campaign_id,
            first_name="A",
            apollo_id="apollo-1",
            linkedin_url="https://linkedin.com/in/a/",
            email="a@example.org",
        ),
        Candidate(
            candidate_id="cand-2",
            campaign_id=campaign.campaign_id,
            first_name="Apollo duplicate",
            apollo_id="apollo-1",
        ),
        Candidate(
            candidate_id="cand-3",
            campaign_id=campaign.campaign_id,
            first_name="LinkedIn duplicate",
            linkedin_url="HTTPS://LINKEDIN.COM/IN/A",
        ),
        Candidate(
            candidate_id="cand-4",
            campaign_id=campaign.campaign_id,
            first_name="Email duplicate",
            email="A@EXAMPLE.ORG",
        ),
        Candidate(
            candidate_id="cand-5",
            campaign_id=campaign.campaign_id,
            first_name="Unique",
            apollo_id="apollo-5",
        ),
    ]

    accepted = repository.save_candidates(candidates)

    assert [item.candidate_id for item in accepted] == ["cand-1", "cand-5"]
    assert {item.candidate_id for item in repository.list_candidates()} == {
        "cand-1",
        "cand-5",
    }


def test_prune_unselected_candidates_preserves_favorites(
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Replace pool"))
    replaceable = repository.save_candidate(
        Candidate(campaign_id=campaign.campaign_id, first_name="Yeni")
    )
    favorite = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Favori",
            workflow_status=WorkflowStatus.SHORTLISTED,
        )
    )

    assert repository.prune_unselected_candidates() == 1
    assert [item.candidate_id for item in repository.list_candidates()] == [
        favorite.candidate_id
    ]
    with pytest.raises(Exception):
        repository.get_candidate(replaceable.candidate_id)


def test_idempotency_key_prevents_reapplying_mutation(
    repository: ExcelRepository,
) -> None:
    campaign = Campaign(name="İlk değer")
    repository.save_campaign(campaign, idempotency_key="campaign:create:1")

    replay = campaign.model_copy(update={"name": "Tekrarda yazılmamalı"})
    replay_result = repository.save_campaign(
        replay, idempotency_key="campaign:create:1"
    )

    assert repository.get_campaign(campaign.campaign_id).name == "İlk değer"
    assert replay_result.name == "İlk değer"
    assert repository.get_system_value("idem:campaign:create:1") == "processed"
    assert any(repository.backup_dir.glob("*.xlsx"))


def test_failed_temp_save_preserves_last_valid_workbook(
    repository: ExcelRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Last valid"))
    before = repository.export_path().read_bytes()

    def fail_save(*args: object, **kwargs: object) -> None:
        raise OSError("simulated storage interruption")

    monkeypatch.setattr("openpyxl.workbook.workbook.Workbook.save", fail_save)
    with pytest.raises(OSError, match="simulated"):
        repository.save_campaign(campaign.model_copy(update={"name": "Broken"}))

    assert repository.export_path().read_bytes() == before
    assert repository.healthy()
    assert repository.get_campaign(campaign.campaign_id).name == "Last valid"


def test_concurrent_writes_are_serialized_without_corrupting_excel(
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Concurrent"))

    def save(index: int) -> None:
        repository.save_candidate(
            Candidate(
                candidate_id=f"concurrent-{index}",
                campaign_id=campaign.campaign_id,
                first_name=f"Aday {index}",
                apollo_id=f"apollo-{index}",
            )
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(save, range(20)))

    assert repository.healthy()
    assert len(repository.list_candidates(campaign_id=campaign.campaign_id)) == 20
