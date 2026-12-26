from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from typing import Any, TypedDict
from uuid import NAMESPACE_URL, uuid5

from bs4 import BeautifulSoup
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.config import Settings
from app.events import publish_event
from app.excel_repository import ExcelRepository
from app.models import (
    ApprovalStatus,
    Campaign,
    Candidate,
    Channel,
    Communication,
    DeliveryStatus,
    Direction,
    MessageType,
    ResponseStatus,
    WorkflowStatus,
    utc_now,
)
from app.services import (
    AIService,
    ApolloEnrichmentRequest,
    ApolloSearchRequest,
    ApolloService,
    DraftMessage,
    FoundEmail,
    HunterError,
    HunterService,
    OutlookAddress,
    OutlookDraftRequest,
    OutlookMessage,
    OutlookService,
    ReplyDisposition,
)


class OutreachState(TypedDict, total=False):
    campaign_id: str
    candidate_id: str
    communication_id: str
    channel: str
    message_type: str
    stage: str
    approved: bool


class SpeakerWorkflow:
    """Coordinates specialist agents while keeping PII out of graph state."""

    def __init__(
        self,
        settings: Settings,
        repository: ExcelRepository,
        apollo: ApolloService,
        ai: AIService,
        outlook: OutlookService,
        hunter: HunterService | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.apollo = apollo
        self.ai = ai
        self.outlook = outlook
        self.hunter = hunter

    @property
    def linkedin_enabled(self) -> bool:
        return bool(getattr(self.settings, "linkedin_enabled", False))

    async def discover_candidates(
        self,
        campaign_id: str,
        max_results: int,
        minimum_fit_score: int = 0,
        candidate_names: list[str] | None = None,
    ) -> list[Candidate]:
        campaign = self.repository.get_campaign(campaign_id)
        search_limit = min(100, max_results * 5) if minimum_fit_score else max_results
        people: list[Any] = []
        seen_people: set[str] = set()

        def collect(result: Any) -> None:
            for person in result.people:
                if person.id in seen_people:
                    continue
                seen_people.add(person.id)
                people.append(person)
                if len(people) >= search_limit:
                    break

        if candidate_names:
            for name in candidate_names:
                if len(people) >= search_limit:
                    break
                collect(
                    await self.apollo.search_people(
                        ApolloSearchRequest(
                            keywords=name,
                            locations=campaign.target_locations,
                            per_page=min(100, search_limit - len(people)),
                        )
                    )
                )
        strict = self._targeting_filters(
            campaign, page=1, per_page=min(100, search_limit)
        )
        if candidate_names:
            strict = ApolloSearchRequest(page=1, per_page=1)
        while not candidate_names and len(people) < search_limit:
            strict.per_page = min(100, search_limit - len(people))
            result = await self.apollo.search_people(strict)
            collect(result)
            if not result.people or strict.page >= result.total_pages:
                break
            strict.page += 1

        # Apollo treats multiple generated concepts as a very narrow combined
        # query. Fill a partial result set with separate, still-relevant area
        # and title searches while always preserving the requested location.
        if not candidate_names and len(people) < search_limit:
            for search in self._discovery_searches(campaign, search_limit)[1:]:
                if len(people) >= search_limit:
                    break
                search.per_page = min(100, search_limit - len(people))
                collect(await self.apollo.search_people(search))

        # OpenRouter free models apply tight request-per-minute limits. Serial
        # scoring avoids a burst of parallel 429 responses and preserves use of
        # the real model instead of immediately falling back locally.
        ai_provider = str(getattr(self.ai, "provider", ""))
        ai_model = str(getattr(self.ai, "classification_model", ""))
        semaphore = asyncio.Semaphore(
            1 if ai_provider == "openrouter" and ai_model.endswith(":free") else 8
        )

        async def normalize(person: Any) -> Candidate:
            candidate = Candidate(
                campaign_id=campaign.campaign_id,
                first_name=person.first_name,
                last_name=person.last_name,
                title=person.title,
                organization=person.organization_name,
                location=", ".join(filter(None, [person.city, person.country])),
                apollo_id=person.id,
                linkedin_url=person.linkedin_url or "",
                # Search results never become a contact source; enrichment owns email.
                email="",
            )
            async with semaphore:
                score = await self.ai.score_candidate(candidate, campaign)
            candidate.fit_score = score.score
            candidate.fit_reason = score.rationale
            candidate.area = score.field
            return candidate

        normalized = await asyncio.gather(*(normalize(person) for person in people[:search_limit]))
        if minimum_fit_score:
            normalized = [
                candidate
                for candidate in normalized
                if candidate.fit_score >= minimum_fit_score
            ]
        selected = self._apply_area_quotas(normalized, campaign)
        selected = selected[:max_results]
        saved = self.repository.save_candidates(
            selected,
        )
        publish_event("candidates.discovered", campaign_id, count=len(saved))
        return saved

    async def verify_discovery_access(self, campaign: Campaign) -> None:
        """Fail fast when Apollo blocks People Search before a job is queued."""

        await self.apollo.search_people(
            self._targeting_filters(campaign, page=1, per_page=1)
        )

    async def enrich_candidate(self, candidate_id: str) -> Candidate:
        candidate = self.repository.get_candidate(candidate_id)
        if candidate.workflow_status not in {
            WorkflowStatus.SHORTLISTED,
            WorkflowStatus.ENRICHED,
        }:
            raise ValueError("Yalnızca kısa listedeki adaylar enrich edilebilir")
        if candidate.workflow_status == WorkflowStatus.ENRICHED and candidate.email:
            return candidate

        enriched = await self.apollo.enrich_person(
            ApolloEnrichmentRequest(
                apollo_id=candidate.apollo_id or None,
                first_name=candidate.first_name or None,
                last_name=candidate.last_name or None,
                organization_name=candidate.organization or None,
                linkedin_url=candidate.linkedin_url or None,
            )
        )
        domain: str | None = None
        if not enriched:
            candidate.notes = self._append_note(candidate.notes, "Apollo enrichment sonucu bulunamadı.")
        else:
            candidate.first_name = enriched.first_name or candidate.first_name
            candidate.last_name = enriched.last_name or candidate.last_name
            candidate.title = enriched.title or candidate.title
            candidate.email = enriched.email or candidate.email
            candidate.linkedin_url = enriched.linkedin_url or candidate.linkedin_url
            candidate.organization = enriched.organization_name or candidate.organization
            domain = enriched.organization_domain
            if enriched.email:
                candidate.notes = self._append_note(candidate.notes, "E-posta Apollo ile bulundu.")

        if not candidate.email:
            found = await self._find_email_with_hunter(candidate, domain)
            if found:
                candidate.email = found.email
                candidate.notes = self._append_note(candidate.notes, found.note)

        if candidate.email or (
            enriched and self.linkedin_enabled and candidate.linkedin_url
        ):
            candidate.workflow_status = WorkflowStatus.ENRICHED
        else:
            candidate.manual_review = True
            candidate.workflow_status = WorkflowStatus.MANUAL_REVIEW
            sources = "Apollo ve Hunter" if self.hunter and self.hunter.configured else "Apollo"
            candidate.notes = self._append_note(
                candidate.notes,
                f"Kurumsal e-posta bulunamadı ({sources}). Adresi elle ekleyebilirsiniz.",
            )
        self.repository.save_candidate(candidate)
        publish_event("candidate.enriched", candidate_id)
        return candidate

    async def _find_email_with_hunter(
        self, candidate: Candidate, domain: str | None
    ) -> FoundEmail | None:
        if self.hunter is None or not self.hunter.configured:
            return None
        try:
            return await self.hunter.find_email(
                first_name=candidate.first_name,
                last_name=candidate.last_name,
                domain=domain,
                company=candidate.organization or None,
            )
        except HunterError as exc:
            candidate.notes = self._append_note(candidate.notes, str(exc))
            return None

    async def prepare_outreach(self, candidate_id: str) -> Candidate:
        """Agent chain run after shortlisting: find the e-mail, then write the
        first invitation draft. The draft waits for human approval; nothing is
        sent here."""
        candidate = self.repository.get_candidate(candidate_id)
        if candidate.workflow_status not in {
            WorkflowStatus.SHORTLISTED,
            WorkflowStatus.ENRICHED,
        }:
            # Already drafted, contacted or waiting for a human: a retried job
            # must not repeat paid lookups or create a second draft.
            return candidate
        candidate = await self.enrich_candidate(candidate_id)
        if not candidate.email:
            return candidate
        already_contacted = any(
            item.direction == Direction.OUTBOUND
            for item in self.repository.list_communications(candidate_id=candidate_id)
        )
        if already_contacted:
            return candidate
        communication_id = (
            "msg_" + uuid5(NAMESPACE_URL, f"aisummit:auto-draft:{candidate_id}").hex[:16]
        )
        await self.start_draft(
            candidate_id,
            communication_id,
            Channel.EMAIL.value,
            MessageType.INITIAL.value,
        )
        return self.repository.get_candidate(candidate_id)

    async def start_draft(
        self,
        candidate_id: str,
        communication_id: str,
        channel: str,
        message_type: str,
    ) -> dict[str, Any]:
        candidate = self.repository.get_candidate(candidate_id)
        resolved_channel = self._channel(channel)
        resolved_message_type = self._message_type(message_type)
        if resolved_message_type == MessageType.INITIAL and candidate.workflow_status not in {
            WorkflowStatus.ENRICHED,
            WorkflowStatus.MANUAL_REVIEW,
        }:
            raise ValueError("İlk taslak yalnızca enrichment sonrasında hazırlanabilir")
        if resolved_message_type != MessageType.INITIAL and (
            candidate.response_status != ResponseStatus.WAITING
        ):
            raise ValueError("Takip taslağı yalnızca yanıt beklenen aday için hazırlanabilir")
        if resolved_channel == Channel.LINKEDIN and not self.linkedin_enabled:
            raise ValueError("LinkedIn kanalı kapalı; iletişim yalnızca e-posta ile yapılır")
        if resolved_channel == Channel.EMAIL and not candidate.email:
            raise ValueError("E-posta taslağı için kurumsal e-posta adresi gerekli")
        if resolved_channel == Channel.LINKEDIN and not candidate.linkedin_url:
            raise ValueError("LinkedIn taslağı için profil URL'si gerekli")
        pending = [
            item
            for item in self.repository.list_communications(candidate_id=candidate_id)
            if item.communication_id != communication_id
            and item.approval_status in {
                ApprovalStatus.DRAFT,
                ApprovalStatus.AWAITING,
            }
        ]
        if pending:
            raise ValueError("Aday için zaten onay bekleyen bir taslak var")
        state: OutreachState = {
            "campaign_id": candidate.campaign_id,
            "candidate_id": candidate_id,
            "communication_id": communication_id,
            "channel": resolved_channel.value,
            "message_type": resolved_message_type.value,
            "stage": "started",
        }
        return await self._invoke_graph(state, communication_id=communication_id)

    async def resume_draft(
        self,
        candidate_id: str,
        communication_id: str,
        approved: bool,
    ) -> dict[str, Any]:
        # candidate_id is intentionally part of the thread namespace.
        return await self._invoke_graph(
            Command(resume={"approved": approved}),
            communication_id=communication_id,
            candidate_id=candidate_id,
        )

    async def log_linkedin(self, candidate_id: str, kind: str, content: str) -> Communication:
        candidate = self.repository.get_candidate(candidate_id)
        if kind == "SENT":
            if candidate.response_status in {
                ResponseStatus.POSITIVE,
                ResponseStatus.NEGATIVE,
            }:
                raise ValueError(
                    "Sonuçlanmış aday için yeni LinkedIn gönderimi kaydedilemez"
                )
            messages = [
                item
                for item in self.repository.list_communications(candidate_id=candidate_id)
                if item.channel == Channel.LINKEDIN
                and item.direction == Direction.OUTBOUND
                and item.approval_status == ApprovalStatus.APPROVED
            ]
            if not messages:
                raise ValueError("Gönderilmeye hazır onaylı LinkedIn taslağı bulunamadı")
            communication = messages[0]
            if content.strip():
                communication.content = content.strip()
            communication.approval_status = ApprovalStatus.SENT
            communication.delivery_status = DeliveryStatus.SENT
            communication.sent_at = utc_now()
            self._mark_candidate_contacted(candidate, Channel.LINKEDIN)
            self._schedule_next_followup(candidate, communication.sent_at)
            self.repository.save_communication(communication)
            self.repository.save_candidate(candidate)
            publish_event("linkedin.sent", candidate_id)
            return communication

        if not content.strip():
            raise ValueError("LinkedIn yanıt metni boş olamaz")
        return await self._record_inbound(
            candidate=candidate,
            channel=Channel.LINKEDIN,
            subject="LinkedIn yanıtı",
            body=content.strip(),
            outlook_message=None,
        )

    async def handle_outlook_message(self, message: OutlookMessage) -> Communication | None:
        if any(
            item.outlook_message_id == message.id
            or (
                message.internet_message_id
                and item.internet_message_id == message.internet_message_id
            )
            for item in self.repository.list_communications()
        ):
            return None

        candidate = self._match_outlook_candidate(message)
        if candidate is None:
            self.repository.set_system_value(
                f"unmatched:{message.id}",
                "Aday eşleştirmesi bekliyor",
            )
            publish_event("outlook.unmatched", message.id)
            return None

        raw_body = (message.raw.get("body") or {}).get("content") or message.body_preview
        body = self._plain_text(str(raw_body or ""))
        return await self._record_inbound(
            candidate=candidate,
            channel=Channel.EMAIL,
            subject=message.subject,
            body=body,
            outlook_message=message,
        )

    async def sync_outlook_delta(self) -> int:
        if not self.outlook.configured:
            return 0
        cursor = self.repository.get_system_value("outlook_delta_url") or None
        processed = 0
        while True:
            page = await self.outlook.inbox_delta(delta_url=cursor)
            for message in page.messages:
                if await self.handle_outlook_message(message):
                    processed += 1
            if page.next_link:
                cursor = page.next_link
                continue
            if page.delta_link:
                self.repository.set_system_value("outlook_delta_url", page.delta_link)
            break
        return processed

    async def renew_outlook_subscription(self) -> str:
        # Graph webhook subscriptions exist only for Outlook; Gmail is polled.
        if getattr(self.settings, "email_provider", "outlook") != "outlook":
            return ""
        if not self.outlook.configured or not self.settings.public_webhook_url:
            return ""
        subscription_id = self.repository.get_system_value("outlook_subscription_id")
        try:
            if subscription_id:
                subscription = await self.outlook.renew_subscription(subscription_id)
            else:
                subscription = await self.outlook.create_subscription(
                    self.settings.public_webhook_url
                )
        except Exception:
            subscription = await self.outlook.create_subscription(self.settings.public_webhook_url)
        self.repository.set_system_value("outlook_subscription_id", subscription.id)
        self.repository.set_system_value(
            "outlook_subscription_expires_at", subscription.expiration_at.isoformat()
        )
        return subscription.id

    async def prepare_due_followups(self) -> int:
        now = utc_now()
        count = 0
        for candidate in self.repository.list_candidates(
            response_status=ResponseStatus.WAITING
        ):
            if not candidate.next_followup_at or candidate.next_followup_at > now:
                continue
            sent = [
                item
                for item in self.repository.list_communications(candidate_id=candidate.candidate_id)
                if item.direction == Direction.OUTBOUND
                and item.approval_status == ApprovalStatus.SENT
            ]
            followup_index = len(sent)
            if followup_index not in {1, 2}:
                candidate.next_followup_at = None
                self.repository.save_candidate(candidate)
                continue
            message_type = (
                MessageType.FOLLOWUP_1 if followup_index == 1 else MessageType.FOLLOWUP_2
            )
            channel = candidate.last_channel or Channel.EMAIL
            if channel == Channel.LINKEDIN and not self.linkedin_enabled:
                if not candidate.email:
                    candidate.next_followup_at = None
                    self.repository.save_candidate(candidate)
                    continue
                channel = Channel.EMAIL
            communication = Communication(
                communication_id=(
                    "msg_"
                    + uuid5(
                        NAMESPACE_URL,
                        f"aisummit:followup:{candidate.candidate_id}:{message_type.value}",
                    ).hex[:16]
                ),
                candidate_id=candidate.candidate_id,
                campaign_id=candidate.campaign_id,
                channel=channel,
                message_type=message_type,
            )
            await self.start_draft(
                candidate.candidate_id,
                communication.communication_id,
                str(communication.channel),
                str(message_type),
            )
            candidate = self.repository.get_candidate(candidate.candidate_id)
            candidate.next_followup_at = None
            self.repository.save_candidate(candidate)
            count += 1
        return count

    async def _invoke_graph(
        self,
        input_value: OutreachState | Command,
        *,
        communication_id: str,
        candidate_id: str | None = None,
    ) -> dict[str, Any]:
        if candidate_id is None and isinstance(input_value, dict):
            candidate_id = input_value["candidate_id"]
        thread_id = f"candidate:{candidate_id}"
        async with AsyncSqliteSaver.from_conn_string(
            str(self.settings.checkpoint_db_path)
        ) as checkpointer:
            graph = self._build_outreach_graph(checkpointer)
            result = await graph.ainvoke(
                input_value,
                config={"configurable": {"thread_id": thread_id}},
            )
            return dict(result)

    def _build_outreach_graph(self, checkpointer: Any) -> Any:
        builder = StateGraph(OutreachState)
        builder.add_node("invitation_agent", self._invitation_agent)
        builder.add_node("quality_agent", self._quality_agent)
        builder.add_node("record_agent", self._record_agent)
        builder.add_node("approval_gate", self._approval_gate)
        builder.add_node("delivery_agent", self._delivery_agent)
        builder.add_node("rejection_agent", self._rejection_agent)
        builder.add_edge(START, "invitation_agent")
        builder.add_edge("invitation_agent", "quality_agent")
        builder.add_edge("quality_agent", "record_agent")
        builder.add_edge("record_agent", "approval_gate")
        builder.add_conditional_edges(
            "approval_gate",
            lambda state: "approved" if state.get("approved") else "rejected",
            {"approved": "delivery_agent", "rejected": "rejection_agent"},
        )
        builder.add_edge("delivery_agent", END)
        builder.add_edge("rejection_agent", END)
        return builder.compile(checkpointer=checkpointer)

    async def _invitation_agent(self, state: OutreachState) -> OutreachState:
        candidate = self.repository.get_candidate(state["candidate_id"])
        campaign = self.repository.get_campaign(state["campaign_id"])
        channel = self._channel(state["channel"])
        draft = await self.ai.generate_draft(
            candidate,
            campaign,
            channel="EMAIL" if channel == Channel.EMAIL else "LINKEDIN",
            message_type=state["message_type"],
        )
        communication = Communication(
            communication_id=state["communication_id"],
            candidate_id=candidate.candidate_id,
            campaign_id=campaign.campaign_id,
            channel=channel,
            message_type=self._message_type(state["message_type"]),
            subject=draft.subject,
            content=draft.body,
            approval_status=ApprovalStatus.DRAFT,
        )
        self.repository.save_communication(communication)
        return {"stage": "drafted"}

    async def _quality_agent(self, state: OutreachState) -> OutreachState:
        candidate = self.repository.get_candidate(state["candidate_id"])
        campaign = self.repository.get_campaign(state["campaign_id"])
        communication = self.repository.get_communication(state["communication_id"])
        review = await self.ai.review_draft(
            DraftMessage(
                subject=communication.subject,
                body=communication.content,
                channel="EMAIL" if communication.channel == Channel.EMAIL else "LINKEDIN",
            ),
            candidate,
            campaign,
        )
        if review.corrected_subject is not None:
            communication.subject = review.corrected_subject
        if review.corrected_body is not None:
            communication.content = review.corrected_body
        if review.risk_level == "HIGH":
            candidate.manual_review = True
        communication.approval_status = ApprovalStatus.AWAITING
        self.repository.save_communication(communication)
        candidate.workflow_status = WorkflowStatus.AWAITING_APPROVAL
        self.repository.save_candidate(candidate)
        return {"stage": "quality_checked"}

    async def _record_agent(self, state: OutreachState) -> OutreachState:
        publish_event("draft.awaiting_approval", state["communication_id"])
        return {"stage": "awaiting_approval"}

    async def _approval_gate(self, state: OutreachState) -> OutreachState:
        decision = interrupt(
            {
                "type": "message_approval",
                "candidate_id": state["candidate_id"],
                "communication_id": state["communication_id"],
            }
        )
        return {"approved": bool(decision.get("approved"))}

    async def _delivery_agent(self, state: OutreachState) -> OutreachState:
        candidate = self.repository.get_candidate(state["candidate_id"])
        communication = self.repository.get_communication(state["communication_id"])
        if communication.approval_status == ApprovalStatus.SENT:
            return {"stage": "sent"}
        if candidate.response_status in {
            ResponseStatus.POSITIVE,
            ResponseStatus.NEGATIVE,
        }:
            communication.approval_status = ApprovalStatus.REJECTED
            self.repository.save_communication(communication)
            publish_event("draft.cancelled_after_reply", communication.communication_id)
            return {"stage": "cancelled_after_reply"}
        communication.approved_at = utc_now()
        communication.approval_status = ApprovalStatus.APPROVED
        if communication.channel == Channel.EMAIL:
            if not candidate.email:
                raise ValueError("Adayın kurumsal e-posta adresi bulunmuyor")
            if not self.outlook.configured:
                raise ValueError("Outlook entegrasyonu yapılandırılmamış")
            if not communication.outlook_message_id:
                result = await self.outlook.create_draft(
                    OutlookDraftRequest(
                        to=[
                            OutlookAddress(
                                name=f"{candidate.first_name} {candidate.last_name}".strip(),
                                address=candidate.email,
                            )
                        ],
                        subject=communication.subject,
                        body=communication.content,
                    )
                )
                communication.outlook_message_id = result.id
                communication.outlook_conversation_id = result.conversation_id or ""
                communication.internet_message_id = result.internet_message_id or ""
                self.repository.save_communication(communication)
            try:
                await self.outlook.send_draft(communication.outlook_message_id)
            except Exception:
                # A worker may have stopped after Graph accepted /send but
                # before Excel was marked. Immutable IDs let us reconcile it.
                existing = await self.outlook.get_message(
                    communication.outlook_message_id
                )
                if not existing.sent_at:
                    raise
            communication.sent_at = utc_now()
            communication.delivery_status = DeliveryStatus.SENT
            communication.approval_status = ApprovalStatus.SENT
            self._mark_candidate_contacted(candidate, Channel.EMAIL)
            self._schedule_next_followup(candidate, communication.sent_at)
            self.repository.save_candidate(candidate)
            publish_event("email.sent", candidate.candidate_id)
        self.repository.save_communication(communication)
        return {"stage": "sent" if communication.channel == Channel.EMAIL else "approved"}

    async def _rejection_agent(self, state: OutreachState) -> OutreachState:
        communication = self.repository.get_communication(state["communication_id"])
        communication.approval_status = ApprovalStatus.REJECTED
        self.repository.save_communication(communication)
        candidate = self.repository.get_candidate(state["candidate_id"])
        candidate.workflow_status = (
            WorkflowStatus.ENRICHED if candidate.email else WorkflowStatus.SHORTLISTED
        )
        self.repository.save_candidate(candidate)
        publish_event("draft.rejected", communication.communication_id)
        return {"stage": "rejected"}

    async def _record_inbound(
        self,
        *,
        candidate: Candidate,
        channel: Channel,
        subject: str,
        body: str,
        outlook_message: OutlookMessage | None,
    ) -> Communication:
        classification = await self.ai.classify_reply(body, subject=subject)
        confidence = classification.confidence
        high_confidence = confidence >= self.settings.reply_confidence_threshold
        communication = Communication(
            candidate_id=candidate.candidate_id,
            campaign_id=candidate.campaign_id,
            channel=channel,
            direction=Direction.INBOUND,
            message_type=MessageType.REPLY,
            subject=subject,
            content=body,
            approval_status=ApprovalStatus.SENT,
            delivery_status=(
                DeliveryStatus.BOUNCED if classification.is_bounce else DeliveryStatus.SENT
            ),
            received_at=(outlook_message.received_at if outlook_message else utc_now()),
            outlook_message_id=(outlook_message.id if outlook_message else ""),
            outlook_conversation_id=(
                outlook_message.conversation_id or "" if outlook_message else ""
            ),
            internet_message_id=(
                outlook_message.internet_message_id or "" if outlook_message else ""
            ),
            reply_classification=(
                ResponseStatus.POSITIVE
                if classification.disposition == ReplyDisposition.POSITIVE
                else ResponseStatus.NEGATIVE
                if classification.disposition == ReplyDisposition.NEGATIVE
                else None
            ),
            confidence=confidence,
        )
        if high_confidence and classification.disposition == ReplyDisposition.POSITIVE:
            candidate.response_status = ResponseStatus.POSITIVE
            candidate.workflow_status = WorkflowStatus.COMPLETED
            candidate.manual_review = False
            candidate.next_followup_at = None
        elif high_confidence and classification.disposition == ReplyDisposition.NEGATIVE:
            candidate.response_status = ResponseStatus.NEGATIVE
            candidate.workflow_status = WorkflowStatus.COMPLETED
            candidate.manual_review = False
            candidate.next_followup_at = None
        else:
            candidate.manual_review = True
            candidate.workflow_status = WorkflowStatus.MANUAL_REVIEW
            if classification.is_bounce:
                candidate.next_followup_at = None
        if (
            classification.is_bounce
            or classification.is_opt_out
            or (
                high_confidence
                and classification.disposition
                in {ReplyDisposition.POSITIVE, ReplyDisposition.NEGATIVE}
            )
        ):
            self.cancel_pending_followups(candidate.candidate_id)
        candidate.last_reply_at = communication.received_at or utc_now()
        self.repository.save_communication(
            communication,
            idempotency_key=(
                f"outlook:{outlook_message.id}" if outlook_message else ""
            ),
        )
        self.repository.save_candidate(candidate)
        publish_event("reply.classified", candidate.candidate_id)
        return communication

    def cancel_pending_followups(self, candidate_id: str) -> None:
        for item in self.repository.list_communications(candidate_id=candidate_id):
            if (
                item.direction == Direction.OUTBOUND
                and item.message_type in {MessageType.FOLLOWUP_1, MessageType.FOLLOWUP_2}
                and item.approval_status
                in {
                    ApprovalStatus.DRAFT,
                    ApprovalStatus.AWAITING,
                    ApprovalStatus.APPROVED,
                }
            ):
                item.approval_status = ApprovalStatus.REJECTED
                self.repository.save_communication(item)

    def _match_outlook_candidate(self, message: OutlookMessage) -> Candidate | None:
        if message.conversation_id:
            for communication in self.repository.list_communications():
                if (
                    communication.outlook_conversation_id == message.conversation_id
                    and communication.direction == Direction.OUTBOUND
                ):
                    return self.repository.get_candidate(communication.candidate_id)
        headers = {
            name.casefold(): value
            for name, value in message.internet_message_headers.items()
        }
        reply_chain = " ".join(
            filter(None, [headers.get("in-reply-to", ""), headers.get("references", "")])
        ).casefold()
        if reply_chain:
            for communication in self.repository.list_communications():
                if communication.direction != Direction.OUTBOUND:
                    continue
                if (
                    communication.internet_message_id
                    and communication.internet_message_id.casefold() in reply_chain
                ):
                    return self.repository.get_candidate(communication.candidate_id)
        sender = (
            ((message.raw.get("from") or {}).get("emailAddress") or {}).get("address")
            or (message.sender.address if message.sender else "")
            or ""
        ).casefold()
        if sender:
            matches = [
                candidate
                for candidate in self.repository.list_candidates()
                if candidate.email.casefold() == sender
            ]
            if len(matches) == 1:
                return matches[0]
        return None

    def _mark_candidate_contacted(self, candidate: Candidate, channel: Channel) -> None:
        now = utc_now()
        candidate.first_channel = candidate.first_channel or channel
        candidate.last_channel = channel
        candidate.first_contact_at = candidate.first_contact_at or now
        candidate.last_contact_at = now
        candidate.response_status = ResponseStatus.WAITING
        candidate.workflow_status = WorkflowStatus.SENT

    def _schedule_next_followup(self, candidate: Candidate, sent_at: datetime) -> None:
        campaign = self.repository.get_campaign(candidate.campaign_id)
        sent_count = len(
            [
                item
                for item in self.repository.list_communications(candidate_id=candidate.candidate_id)
                if item.direction == Direction.OUTBOUND
                and item.approval_status == ApprovalStatus.SENT
            ]
        ) + 1
        index = sent_count - 1
        first_contact_at = candidate.first_contact_at or sent_at
        candidate.next_followup_at = (
            first_contact_at + timedelta(days=campaign.followup_days[index])
            if index < len(campaign.followup_days)
            else None
        )

    @staticmethod
    def _apply_area_quotas(candidates: list[Candidate], campaign: Campaign) -> list[Candidate]:
        if not campaign.area_quotas:
            return sorted(candidates, key=lambda item: item.fit_score, reverse=True)
        counts: dict[str, int] = {}
        selected: list[Candidate] = []
        for candidate in sorted(candidates, key=lambda item: item.fit_score, reverse=True):
            quota = campaign.area_quotas.get(candidate.area)
            if quota is not None and counts.get(candidate.area, 0) >= quota:
                continue
            selected.append(candidate)
            counts[candidate.area] = counts.get(candidate.area, 0) + 1
        return selected

    @staticmethod
    def _targeting_filters(
        campaign: Campaign, *, page: int, per_page: int
    ) -> ApolloSearchRequest:
        """Translate dashboard-friendly targeting values into Apollo filters."""

        seniority_aliases = {
            "c-level": "c_suite",
            "c level": "c_suite",
            "c_suite": "c_suite",
            "yonetici": "c_suite",
            "yönetici": "c_suite",
            "vp": "vp",
            "baskan yardimcisi": "vp",
            "başkan yardımcısı": "vp",
            "head": "head",
            "bolum baskani": "head",
            "bölüm başkanı": "head",
            "director": "director",
            "direktor": "director",
            "direktör": "director",
            "founder": "founder",
            "kurucu": "founder",
            "owner": "owner",
            "sahip": "owner",
        }
        seniorities: list[str] = []
        for value in campaign.seniorities:
            normalized = value.strip().casefold()
            translated = seniority_aliases.get(normalized, normalized)
            if translated and translated not in seniorities:
                seniorities.append(translated)
        return ApolloSearchRequest(
            keywords=" ".join(campaign.target_areas) or None,
            titles=campaign.target_titles,
            locations=campaign.target_locations,
            seniorities=seniorities,
            page=page,
            per_page=per_page,
        )

    @classmethod
    def _discovery_searches(
        cls, campaign: Campaign, max_results: int
    ) -> list[ApolloSearchRequest]:
        """Build progressively broader searches without relaxing location.

        LLM-generated areas and titles are useful search concepts, but sending
        every value to Apollo at once can over-constrain People Search. Start
        precise, then search each concept separately and finally relax only
        seniority. AI scoring still evaluates every returned candidate.
        """

        strict = cls._targeting_filters(
            campaign, page=1, per_page=min(100, max_results)
        )
        searches = [strict]
        for area in campaign.target_areas:
            searches.append(
                ApolloSearchRequest(
                    keywords=area,
                    locations=campaign.target_locations,
                    seniorities=strict.seniorities,
                    per_page=min(100, max_results),
                )
            )
        for area in campaign.target_areas:
            searches.append(
                ApolloSearchRequest(
                    keywords=area,
                    locations=campaign.target_locations,
                    per_page=min(100, max_results),
                )
            )
        for title in campaign.target_titles:
            searches.append(
                ApolloSearchRequest(
                    titles=[title],
                    locations=campaign.target_locations,
                    seniorities=strict.seniorities,
                    per_page=min(100, max_results),
                )
            )
        return searches

    @staticmethod
    def _plain_text(value: str) -> str:
        if "<" in value and ">" in value:
            value = BeautifulSoup(value, "html.parser").get_text("\n")
        return re.sub(r"\n{3,}", "\n\n", value).strip()

    @staticmethod
    def _append_note(current: str, note: str) -> str:
        return f"{current}\n{note}".strip()

    @staticmethod
    def _channel(value: str) -> Channel:
        return Channel.EMAIL if value in {Channel.EMAIL, "EMAIL", "EPOSTA"} else Channel.LINKEDIN

    @staticmethod
    def _message_type(value: str) -> MessageType:
        for message_type in MessageType:
            if value in {message_type, message_type.value, message_type.name}:
                return message_type
        return MessageType.INITIAL
