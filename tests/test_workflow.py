from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.config import Settings
from app.excel_repository import ExcelRepository
from app.models import (
    ApprovalStatus,
    Campaign,
    Candidate,
    Channel,
    Communication,
    Direction,
    MessageType,
    ResponseStatus,
    WorkflowStatus,
)
from app.services import (
    ApolloPerson,
    ApolloSearchResult,
    CandidateScore,
    DraftMessage,
    OutlookMessage,
    QualityReview,
    ReplyClassification,
    ReplyDisposition,
)
from app.workflow import SpeakerWorkflow


class StubApollo:
    def __init__(self, pages: dict[int, list[ApolloPerson]] | None = None) -> None:
        self.pages = pages or {}
        self.search_pages: list[int] = []
        self.enrich_calls = 0

    async def search_people(self, request: Any) -> ApolloSearchResult:
        self.search_pages.append(request.page)
        return ApolloSearchResult(
            people=self.pages.get(request.page, []),
            page=request.page,
            per_page=request.per_page,
            total_entries=sum(len(items) for items in self.pages.values()),
            total_pages=max(self.pages, default=0),
            fixture=True,
        )

    async def enrich_person(self, request: Any) -> ApolloPerson | None:
        self.enrich_calls += 1
        return ApolloPerson(
            id=request.apollo_id or "enriched",
            first_name=request.first_name or "",
            last_name=request.last_name or "",
            email="speaker@corp.example",
            linkedin_url=request.linkedin_url,
        )


class StubAI:
    async def score_candidate(self, candidate: Candidate, campaign: Campaign) -> CandidateScore:
        area = "AI" if "AI" in candidate.title else "Health"
        score = 90 if candidate.first_name in {"Ada", "Can"} else 70
        return CandidateScore(score=score, field=area, rationale="fixture", suitable=True)

    async def generate_draft(
        self,
        candidate: Candidate,
        campaign: Campaign,
        *,
        channel: str,
        message_type: str,
    ) -> DraftMessage:
        return DraftMessage(
            subject="AI Summit 3 konuşmacı daveti" if channel == "EMAIL" else "",
            body=f"Merhaba {candidate.first_name}, uygun olursanız görüşelim.",
            channel=channel,
        )

    async def review_draft(
        self, draft: DraftMessage, candidate: Candidate, campaign: Campaign
    ) -> QualityReview:
        return QualityReview(approved=True, risk_level="LOW")

    async def classify_reply(self, body: str, *, subject: str = "") -> ReplyClassification:
        if "delivery failed" in body.casefold():
            return ReplyClassification(
                disposition=ReplyDisposition.UNCERTAIN,
                confidence=0.99,
                rationale="bounce",
                is_bounce=True,
                needs_manual_review=True,
            )
        if "unsubscribe" in body.casefold():
            return ReplyClassification(
                disposition=ReplyDisposition.NEGATIVE,
                confidence=0.99,
                rationale="opt-out",
                is_opt_out=True,
            )
        if "automatic" in body.casefold():
            return ReplyClassification(
                disposition=ReplyDisposition.UNCERTAIN,
                confidence=0.99,
                rationale="automatic",
                is_auto_reply=True,
                needs_manual_review=True,
            )
        return ReplyClassification(
            disposition=ReplyDisposition.POSITIVE,
            confidence=0.92,
            rationale="accepted",
        )


class StubOutlook:
    def __init__(self, configured: bool = False) -> None:
        self.configured = configured
        self.send_calls = 0

    async def create_draft(self, request: Any) -> Any:
        return SimpleNamespace(
            id="outlook-sent-1",
            conversation_id="conversation-1",
            internet_message_id="<sent-1@example.org>",
        )

    async def send_draft(self, message_id: str) -> None:
        self.send_calls += 1

    async def get_message(self, message_id: str) -> Any:
        return SimpleNamespace(sent_at=datetime.now(timezone.utc))


def make_workflow(
    settings: Settings,
    repository: ExcelRepository,
    *,
    apollo: StubApollo | None = None,
    outlook: StubOutlook | None = None,
) -> SpeakerWorkflow:
    return SpeakerWorkflow(
        settings=settings,
        repository=repository,
        apollo=apollo or StubApollo(),  # type: ignore[arg-type]
        ai=StubAI(),  # type: ignore[arg-type]
        outlook=outlook or StubOutlook(),  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_discovery_pages_deduplicates_and_enforces_area_quota(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(
        Campaign(
            name="Quota",
            target_areas=["AI", "Health"],
            area_quotas={"AI": 1, "Health": 1},
        )
    )
    duplicate = ApolloPerson(id="p2", first_name="Bora", title="AI Head")
    apollo = StubApollo(
        {
            1: [
                ApolloPerson(id="p1", first_name="Ada", title="AI Director"),
                duplicate,
            ],
            2: [
                duplicate,
                ApolloPerson(id="p3", first_name="Can", title="Health Director"),
                ApolloPerson(id="p4", first_name="Deniz", title="Health Head"),
            ],
        }
    )
    workflow = make_workflow(test_settings, repository, apollo=apollo)

    result = await workflow.discover_candidates(campaign.campaign_id, 10)

    assert apollo.search_pages[:2] == [1, 2]
    assert len(apollo.search_pages) > 2
    assert len(result) == 2
    assert {candidate.area for candidate in result} == {"AI", "Health"}
    assert len(repository.list_candidates()) == 2


@pytest.mark.asyncio
async def test_enrichment_is_blocked_until_candidate_is_shortlisted(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Enrichment gate"))
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            apollo_id="p1",
            workflow_status=WorkflowStatus.NEW,
        )
    )
    apollo = StubApollo()
    workflow = make_workflow(test_settings, repository, apollo=apollo)

    with pytest.raises(ValueError, match="enrich"):
        await workflow.enrich_candidate(candidate.candidate_id)

    assert apollo.enrich_calls == 0
    assert repository.get_candidate(candidate.candidate_id).email == ""


@pytest.mark.asyncio
async def test_initial_draft_cannot_skip_enrichment(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Draft gate"))
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            linkedin_url="https://linkedin.com/in/demo-ada",
            workflow_status=WorkflowStatus.SHORTLISTED,
        )
    )
    workflow = make_workflow(test_settings, repository)

    with pytest.raises(ValueError, match="enrichment"):
        await workflow.start_draft(
            candidate.candidate_id,
            "msg-too-early",
            Channel.LINKEDIN.value,
            "INITIAL",
        )

    assert repository.list_communications(candidate_id=candidate.candidate_id) == []


@pytest.mark.asyncio
async def test_graph_stops_for_approval_and_does_not_send_email(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Approval gate"))
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            email="ada@corp.example",
            workflow_status=WorkflowStatus.ENRICHED,
        )
    )
    outlook = StubOutlook(configured=True)
    workflow = make_workflow(test_settings, repository, outlook=outlook)

    result = await workflow.start_draft(
        candidate.candidate_id,
        "msg-approval",
        Channel.EMAIL.value,
        "INITIAL",
    )

    communication = repository.get_communication("msg-approval")
    assert "__interrupt__" in result
    assert communication.approval_status == ApprovalStatus.AWAITING
    assert repository.get_candidate(candidate.candidate_id).workflow_status == (
        WorkflowStatus.AWAITING_APPROVAL
    )
    assert outlook.send_calls == 0


@pytest.mark.asyncio
async def test_approved_graph_resume_sends_once_and_schedules_followup(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(
        Campaign(name="Approved", followup_days=[5, 10])
    )
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            email="ada@corp.example",
            workflow_status=WorkflowStatus.ENRICHED,
        )
    )
    outlook = StubOutlook(configured=True)
    workflow = make_workflow(test_settings, repository, outlook=outlook)
    await workflow.start_draft(
        candidate.candidate_id, "msg-approved", Channel.EMAIL.value, "INITIAL"
    )

    # Simulate an API/worker restart: state must resume from SQLite rather
    # than from the original Python object.
    restarted_workflow = make_workflow(
        test_settings, repository, outlook=outlook
    )
    result = await restarted_workflow.resume_draft(
        candidate.candidate_id, "msg-approved", approved=True
    )

    saved_candidate = repository.get_candidate(candidate.candidate_id)
    saved_message = repository.get_communication("msg-approved")
    assert result["stage"] == "sent"
    assert outlook.send_calls == 1
    assert saved_message.approval_status == ApprovalStatus.SENT
    assert saved_candidate.response_status == ResponseStatus.WAITING
    assert saved_candidate.next_followup_at is not None
    assert saved_candidate.first_contact_at is not None
    assert (saved_candidate.next_followup_at - saved_candidate.first_contact_at).days == 5


@pytest.mark.asyncio
async def test_due_followup_is_prepared_but_waits_for_human_approval(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(
        Campaign(name="Follow-up approval", followup_days=[5, 10])
    )
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            email="ada@corp.example",
            last_channel=Channel.EMAIL,
            response_status=ResponseStatus.WAITING,
            workflow_status=WorkflowStatus.SENT,
            first_contact_at=datetime.now(timezone.utc),
            next_followup_at=datetime.now(timezone.utc),
        )
    )
    repository.save_communication(
        Communication(
            candidate_id=candidate.candidate_id,
            campaign_id=campaign.campaign_id,
            channel=Channel.EMAIL,
            direction=Direction.OUTBOUND,
            message_type=MessageType.INITIAL,
            approval_status=ApprovalStatus.SENT,
        )
    )
    outlook = StubOutlook(configured=True)
    workflow = make_workflow(test_settings, repository, outlook=outlook)

    count = await workflow.prepare_due_followups()

    messages = repository.list_communications(candidate_id=candidate.candidate_id)
    followup = next(item for item in messages if item.message_type == MessageType.FOLLOWUP_1)
    assert count == 1
    assert followup.approval_status == ApprovalStatus.AWAITING
    assert outlook.send_calls == 0
    assert repository.get_candidate(candidate.candidate_id).next_followup_at is None


@pytest.mark.asyncio
async def test_outlook_reply_is_matched_and_duplicate_notification_is_ignored(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Replies"))
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            email="ada@corp.example",
            response_status=ResponseStatus.WAITING,
            workflow_status=WorkflowStatus.SENT,
        )
    )
    repository.save_communication(
        Communication(
            candidate_id=candidate.candidate_id,
            campaign_id=campaign.campaign_id,
            channel=Channel.EMAIL,
            direction=Direction.OUTBOUND,
            approval_status=ApprovalStatus.SENT,
            outlook_message_id="sent-1",
            outlook_conversation_id="conv-1",
        )
    )
    workflow = make_workflow(test_settings, repository)
    incoming = OutlookMessage.from_graph(
        {
            "id": "incoming-1",
            "conversationId": "conv-1",
            "internetMessageId": "<incoming-1@example.org>",
            "subject": "Re: Davet",
            "body": {"contentType": "text", "content": "Happy to participate"},
            "from": {"emailAddress": {"address": "ada@corp.example"}},
        }
    )

    first = await workflow.handle_outlook_message(incoming)
    replay = await workflow.handle_outlook_message(incoming)

    saved = repository.get_candidate(candidate.candidate_id)
    assert first is not None
    assert replay is None
    assert saved.response_status == ResponseStatus.POSITIVE
    assert saved.workflow_status == WorkflowStatus.COMPLETED
    assert len(repository.list_communications(candidate_id=candidate.candidate_id)) == 2


@pytest.mark.asyncio
async def test_automatic_reply_goes_to_manual_review_without_changing_response(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Manual review"))
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            response_status=ResponseStatus.WAITING,
            workflow_status=WorkflowStatus.SENT,
        )
    )
    workflow = make_workflow(test_settings, repository)

    await workflow.log_linkedin(
        candidate.candidate_id, "REPLY", "Automatic reply: out of office"
    )

    saved = repository.get_candidate(candidate.candidate_id)
    assert saved.response_status == ResponseStatus.WAITING
    assert saved.workflow_status == WorkflowStatus.MANUAL_REVIEW
    assert saved.manual_review is True


@pytest.mark.asyncio
async def test_outlook_reply_matches_in_reply_to_when_conversation_id_is_missing(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Header matching"))
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            email="ada@corp.example",
            response_status=ResponseStatus.WAITING,
            workflow_status=WorkflowStatus.SENT,
        )
    )
    repository.save_communication(
        Communication(
            candidate_id=candidate.candidate_id,
            campaign_id=campaign.campaign_id,
            channel=Channel.EMAIL,
            direction=Direction.OUTBOUND,
            approval_status=ApprovalStatus.SENT,
            internet_message_id="<original@example.org>",
        )
    )
    workflow = make_workflow(test_settings, repository)
    incoming = OutlookMessage.from_graph(
        {
            "id": "incoming-header-1",
            "internetMessageId": "<reply@example.org>",
            "subject": "Re: Davet",
            "body": {"contentType": "text", "content": "Happy to participate"},
            "internetMessageHeaders": [
                {"name": "In-Reply-To", "value": "<original@example.org>"}
            ],
            "from": {"emailAddress": {"address": "another@corp.example"}},
        }
    )

    communication = await workflow.handle_outlook_message(incoming)

    assert communication is not None
    assert communication.candidate_id == candidate.candidate_id
    assert repository.get_candidate(candidate.candidate_id).response_status == (
        ResponseStatus.POSITIVE
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "expected_status"),
    [
        ("Delivery failed", ResponseStatus.WAITING),
        ("Please unsubscribe me", ResponseStatus.NEGATIVE),
    ],
)
async def test_bounce_and_opt_out_cancel_followups(
    test_settings: Settings,
    repository: ExcelRepository,
    reply: str,
    expected_status: ResponseStatus,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Stop followup"))
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            linkedin_url="https://linkedin.com/in/demo-ada",
            response_status=ResponseStatus.WAITING,
            workflow_status=WorkflowStatus.SENT,
            next_followup_at=datetime.now(timezone.utc),
        )
    )
    workflow = make_workflow(test_settings, repository)
    pending_followup = repository.save_communication(
        Communication(
            candidate_id=candidate.candidate_id,
            campaign_id=campaign.campaign_id,
            channel=Channel.LINKEDIN,
            direction=Direction.OUTBOUND,
            message_type=MessageType.FOLLOWUP_1,
            approval_status=ApprovalStatus.AWAITING,
        )
    )

    await workflow.log_linkedin(candidate.candidate_id, "REPLY", reply)

    saved = repository.get_candidate(candidate.candidate_id)
    assert saved.response_status == expected_status
    assert saved.next_followup_at is None
    assert repository.get_communication(pending_followup.communication_id).approval_status == (
        ApprovalStatus.REJECTED
    )


@pytest.mark.asyncio
async def test_terminal_candidate_cannot_be_marked_as_linkedin_sent(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    campaign = repository.save_campaign(Campaign(name="Terminal guard"))
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            linkedin_url="https://linkedin.com/in/demo-ada",
            response_status=ResponseStatus.POSITIVE,
            workflow_status=WorkflowStatus.COMPLETED,
        )
    )
    repository.save_communication(
        Communication(
            candidate_id=candidate.candidate_id,
            campaign_id=campaign.campaign_id,
            channel=Channel.LINKEDIN,
            content="Onaylı taslak",
            approval_status=ApprovalStatus.APPROVED,
        )
    )
    workflow = make_workflow(test_settings, repository)

    with pytest.raises(ValueError, match="Sonuçlanmış"):
        await workflow.log_linkedin(candidate.candidate_id, "SENT", "")

    saved = repository.get_candidate(candidate.candidate_id)
    assert saved.response_status == ResponseStatus.POSITIVE
    assert saved.workflow_status == WorkflowStatus.COMPLETED


class NoEmailApollo(StubApollo):
    async def enrich_person(self, request: Any) -> ApolloPerson | None:
        self.enrich_calls += 1
        return ApolloPerson(
            id=request.apollo_id or "enriched",
            first_name="Ada",
            last_name="Yılmaz",
            organization_name="Corp",
            organization_domain="corp.example",
            linkedin_url="https://linkedin.com/in/demo-ada",
        )


class StubHunter:
    def __init__(self, email: str | None) -> None:
        self.email = email
        self.calls: list[dict[str, Any]] = []
        self.configured = True

    async def find_email(self, **kwargs: Any) -> Any:
        from app.services import FoundEmail

        self.calls.append(kwargs)
        return FoundEmail(self.email, 95, "valid") if self.email else None


def _shortlisted(repository: ExcelRepository) -> Candidate:
    campaign = repository.save_campaign(Campaign(name="E-posta akışı"))
    return repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            last_name="Y***z",
            organization="Corp",
            apollo_id="p1",
            workflow_status=WorkflowStatus.SHORTLISTED,
        )
    )


@pytest.mark.asyncio
async def test_outreach_finds_email_with_hunter_and_waits_for_approval(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    test_settings.linkedin_enabled = False
    candidate = _shortlisted(repository)
    hunter = StubHunter("ada.yilmaz@corp.example")
    outlook = StubOutlook(configured=True)
    workflow = make_workflow(test_settings, repository, apollo=NoEmailApollo(), outlook=outlook)
    workflow.hunter = hunter  # type: ignore[assignment]

    result = await workflow.prepare_outreach(candidate.candidate_id)

    # Hunter gets Apollo's full surname and company domain, not the masked search name.
    assert hunter.calls == [
        {"first_name": "Ada", "last_name": "Yılmaz", "domain": "corp.example", "company": "Corp"}
    ]
    assert result.email == "ada.yilmaz@corp.example"
    assert result.workflow_status == WorkflowStatus.AWAITING_APPROVAL
    [draft] = repository.list_communications(candidate_id=candidate.candidate_id)
    assert draft.channel == Channel.EMAIL
    assert draft.approval_status == ApprovalStatus.AWAITING
    assert outlook.send_calls == 0

    # Running the chain again (e.g. a retried job) does not create a second draft.
    await workflow.prepare_outreach(candidate.candidate_id)
    assert len(repository.list_communications(candidate_id=candidate.candidate_id)) == 1


@pytest.mark.asyncio
async def test_outreach_without_any_email_goes_to_manual_review(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    test_settings.linkedin_enabled = False
    candidate = _shortlisted(repository)
    workflow = make_workflow(test_settings, repository, apollo=NoEmailApollo())
    workflow.hunter = StubHunter(None)  # type: ignore[assignment]

    result = await workflow.prepare_outreach(candidate.candidate_id)

    assert result.email == ""
    assert result.workflow_status == WorkflowStatus.MANUAL_REVIEW
    assert "Apollo ve Hunter" in result.notes
    assert repository.list_communications(candidate_id=candidate.candidate_id) == []


@pytest.mark.asyncio
async def test_linkedin_drafts_are_refused_when_channel_is_disabled(
    test_settings: Settings,
    repository: ExcelRepository,
) -> None:
    test_settings.linkedin_enabled = False
    campaign = repository.save_campaign(Campaign(name="Yalnız e-posta"))
    candidate = repository.save_candidate(
        Candidate(
            campaign_id=campaign.campaign_id,
            first_name="Ada",
            linkedin_url="https://linkedin.com/in/demo-ada",
            workflow_status=WorkflowStatus.ENRICHED,
        )
    )
    workflow = make_workflow(test_settings, repository)

    with pytest.raises(ValueError, match="yalnızca e-posta"):
        await workflow.start_draft(
            candidate.candidate_id, "msg-li", Channel.LINKEDIN.value, "INITIAL"
        )
