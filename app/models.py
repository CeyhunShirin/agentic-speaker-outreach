from __future__ import annotations

from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


PERSONAL_EMAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "icloud.com",
    "me.com",
    "proton.me",
    "protonmail.com",
    "yahoo.com",
    "yandex.com",
}


def validate_business_email(value: str) -> str:
    normalized = value.strip().casefold()
    if not normalized:
        return ""
    if normalized.count("@") != 1 or "." not in normalized.rsplit("@", 1)[-1]:
        raise ValueError("Geçerli bir kurumsal e-posta adresi gerekli")
    if normalized.rsplit("@", 1)[-1] in PERSONAL_EMAIL_DOMAINS:
        raise ValueError("Kişisel e-posta adresleri kullanılamaz")
    return normalized


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


class ResponseStatus(StrEnum):
    UNCONTACTED = "ULAŞILMADI"
    WAITING = "CEVAP BEKLENİYOR"
    POSITIVE = "OLUMLU"
    NEGATIVE = "OLUMSUZ"


class WorkflowStatus(StrEnum):
    NEW = "YENİ"
    SHORTLISTED = "KISA LİSTE"
    ENRICHED = "ENRICH EDİLDİ"
    DRAFT_READY = "TASLAK HAZIR"
    AWAITING_APPROVAL = "ONAY BEKLİYOR"
    SENT = "GÖNDERİLDİ"
    MANUAL_REVIEW = "MANUEL İNCELEME"
    COMPLETED = "TAMAMLANDI"
    ERROR = "HATA"


class Channel(StrEnum):
    EMAIL = "E-POSTA"
    LINKEDIN = "LINKEDIN"


class Direction(StrEnum):
    OUTBOUND = "GİDEN"
    INBOUND = "GELEN"


class MessageType(StrEnum):
    INITIAL = "İLK DAVET"
    FOLLOWUP_1 = "TAKİP 1"
    FOLLOWUP_2 = "TAKİP 2"
    REPLY = "YANIT"


class ApprovalStatus(StrEnum):
    DRAFT = "TASLAK"
    AWAITING = "ONAY BEKLİYOR"
    APPROVED = "ONAYLANDI"
    REJECTED = "REDDEDİLDİ"
    SENT = "GÖNDERİLDİ"


class DeliveryStatus(StrEnum):
    PENDING = "BEKLİYOR"
    SENT = "GÖNDERİLDİ"
    BOUNCED = "BOUNCE"
    ERROR = "HATA"


class Campaign(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    campaign_id: str = Field(default_factory=lambda: new_id("cmp"))
    name: str = "AI Summit 3"
    description: str = ""
    event_date: date | None = None
    location: str = ""
    target_areas: list[str] = Field(default_factory=list)
    target_titles: list[str] = Field(default_factory=list)
    seniorities: list[str] = Field(default_factory=lambda: ["c_suite", "vp", "head", "director"])
    target_locations: list[str] = Field(default_factory=lambda: ["Turkey"])
    area_quotas: dict[str, int] = Field(default_factory=dict)
    signature: str = "AI Summit Organizasyon Ekibi"
    followup_days: list[int] = Field(default_factory=lambda: [5, 10])
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("followup_days")
    @classmethod
    def validate_followups(cls, value: list[int]) -> list[int]:
        clean = sorted({day for day in value if 1 <= day <= 60})
        if len(clean) > 2:
            raise ValueError("En fazla iki takip günü tanımlanabilir")
        return clean


class CampaignCreate(BaseModel):
    name: str
    description: str = ""
    event_date: date | None = None
    location: str = ""
    target_areas: list[str] = Field(default_factory=list)
    target_titles: list[str] = Field(default_factory=list)
    seniorities: list[str] = Field(default_factory=list)
    target_locations: list[str] = Field(default_factory=lambda: ["Turkey"])
    area_quotas: dict[str, int] = Field(default_factory=dict)
    signature: str = "AI Summit Organizasyon Ekibi"
    followup_days: list[int] = Field(default_factory=lambda: [5, 10])


class CampaignUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    event_date: date | None = None
    location: str | None = None
    target_areas: list[str] | None = None
    target_titles: list[str] | None = None
    seniorities: list[str] | None = None
    target_locations: list[str] | None = None
    area_quotas: dict[str, int] | None = None
    signature: str | None = None
    followup_days: list[int] | None = None


class AgentCommandRequest(BaseModel):
    command: str = Field(min_length=5, max_length=2000)


class AgentSearchPlan(BaseModel):
    objective: str
    campaign_name: str
    target_names: list[str] = Field(default_factory=list, max_length=20)
    target_areas: list[str] = Field(min_length=1, max_length=10)
    target_titles: list[str] = Field(min_length=1, max_length=20)
    target_locations: list[str] = Field(default_factory=lambda: ["Turkey"], max_length=10)
    seniorities: list[str] = Field(
        default_factory=lambda: ["c_suite", "vp", "head", "director"],
        max_length=10,
    )
    max_results: int = Field(default=20, ge=1, le=100)
    minimum_fit_score: int = Field(default=0, ge=0, le=100)
    explanation: str = ""


class Candidate(BaseModel):
    model_config = ConfigDict(use_enum_values=True, validate_assignment=True)

    candidate_id: str = Field(default_factory=lambda: new_id("cand"))
    campaign_id: str
    first_name: str
    last_name: str = ""
    title: str = ""
    organization: str = ""
    area: str = ""
    location: str = ""
    apollo_id: str = ""
    linkedin_url: str = ""
    email: str = ""
    fit_score: int = Field(default=0, ge=0, le=100)
    fit_reason: str = ""
    first_channel: Channel | None = None
    last_channel: Channel | None = None
    response_status: ResponseStatus = ResponseStatus.UNCONTACTED
    workflow_status: WorkflowStatus = WorkflowStatus.NEW
    first_contact_at: datetime | None = None
    last_contact_at: datetime | None = None
    last_reply_at: datetime | None = None
    next_followup_at: datetime | None = None
    manual_review: bool = False
    notes: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("email")
    @classmethod
    def business_email_only(cls, value: str) -> str:
        return validate_business_email(value)


class CandidateUpdate(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    title: str | None = None
    organization: str | None = None
    area: str | None = None
    location: str | None = None
    linkedin_url: str | None = None
    email: str | None = None
    fit_score: int | None = Field(default=None, ge=0, le=100)
    fit_reason: str | None = None
    response_status: ResponseStatus | None = None
    workflow_status: WorkflowStatus | None = None
    manual_review: bool | None = None
    notes: str | None = None

    @field_validator("email")
    @classmethod
    def business_email_only(cls, value: str | None) -> str | None:
        return validate_business_email(value) if value is not None else None


class Communication(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    communication_id: str = Field(default_factory=lambda: new_id("msg"))
    candidate_id: str
    campaign_id: str
    channel: Channel
    direction: Direction = Direction.OUTBOUND
    message_type: MessageType = MessageType.INITIAL
    subject: str = ""
    content: str = ""
    approval_status: ApprovalStatus = ApprovalStatus.DRAFT
    delivery_status: DeliveryStatus = DeliveryStatus.PENDING
    drafted_at: datetime = Field(default_factory=utc_now)
    approved_at: datetime | None = None
    sent_at: datetime | None = None
    received_at: datetime | None = None
    outlook_message_id: str = ""
    outlook_conversation_id: str = ""
    internet_message_id: str = ""
    reply_classification: ResponseStatus | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    idempotency_key: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class CommunicationUpdate(BaseModel):
    """Text edits only; approval changes go through approve/reject."""

    subject: str | None = None
    content: str | None = None


class DiscoveryRequest(BaseModel):
    max_results: int = Field(default=100, ge=1, le=500)


class DraftRequest(BaseModel):
    channel: Channel
    message_type: MessageType = MessageType.INITIAL


class ApprovalRequest(BaseModel):
    content: str | None = None
    subject: str | None = None


class LinkedInLogRequest(BaseModel):
    kind: Literal["SENT", "REPLY"]
    content: str = ""


class ManualReplyRequest(BaseModel):
    content: str
    channel: Channel = Channel.LINKEDIN


class DashboardSummary(BaseModel):
    total_candidates: int = 0
    shortlisted: int = 0
    awaiting_approval: int = 0
    waiting_reply: int = 0
    positive: int = 0
    negative: int = 0
    manual_review: int = 0
    due_followups: int = 0
    by_area: dict[str, int] = Field(default_factory=dict)
    by_workflow: dict[str, int] = Field(default_factory=dict)


class ActivityItem(BaseModel):
    activity_id: str
    candidate_id: str
    candidate_name: str
    channel: Channel
    event: str
    occurred_at: datetime
    status: str = ""


class JobAccepted(BaseModel):
    job_id: str
    status: Literal["queued", "completed"]


class AgentExecutionResult(BaseModel):
    campaign: Campaign
    job: JobAccepted


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    excel: bool
    redis: bool
    ai: bool
    apollo: bool
    outlook: bool
    details: dict[str, Any] = Field(default_factory=dict)


class KnowledgeDocumentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=100_000)
    metadata: dict[str, str] = Field(default_factory=dict)


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=2_000)
    limit: int = Field(default=5, ge=1, le=10)


class OutlookOAuthStatus(BaseModel):
    provider: Literal["outlook", "gmail"] = "outlook"
    mode: Literal["delegated", "application"]
    authorization_ready: bool
    connected: bool
    start_url: str | None = None


class IssueItem(BaseModel):
    issue_id: str
    kind: Literal["OUTLOOK_EŞLEŞME", "ADAY_HATASI", "MANUEL_İNCELEME"]
    title: str
    description: str = ""
    candidate_id: str | None = None
    occurred_at: datetime | None = None
