from __future__ import annotations

import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Any
from uuid import NAMESPACE_URL, uuid5

import httpx
from celery.result import AsyncResult
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    StreamingResponse,
)
from redis.asyncio import Redis as AsyncRedis

from app import __version__
from app.config import get_settings
from app.events import event_stream, publish_event
from app.excel_repository import ExcelRepository, NotFoundError, RepositoryError
from app.models import (
    ActivityItem,
    AgentCommandRequest,
    AgentExecutionResult,
    AgentSearchPlan,
    ApprovalRequest,
    ApprovalStatus,
    Campaign,
    CampaignCreate,
    CampaignUpdate,
    Candidate,
    CandidateUpdate,
    Channel,
    Communication,
    CommunicationUpdate,
    DashboardSummary,
    Direction,
    DiscoveryRequest,
    DraftRequest,
    HealthResponse,
    IssueItem,
    JobAccepted,
    KnowledgeDocumentCreate,
    KnowledgeSearchRequest,
    LinkedInLogRequest,
    OutlookOAuthStatus,
    ResponseStatus,
    WorkflowStatus,
    new_id,
    utc_now,
)
from app.rag import LocalRagStore
from app.runtime import build_workflow
from app.services import ApolloAccessError
from app.tasks import (
    celery_app,
    discover_candidates_task,
    enrich_candidate_task,
    prepare_followups_task,
    prepare_outreach_task,
    process_outlook_message_task,
    renew_outlook_subscription_task,
    resume_draft_task,
    start_draft_task,
    sync_outlook_task,
)


settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    repository = ExcelRepository(settings.excel_path, settings.backup_retention_days)
    workflow = build_workflow(settings, repository)
    app.state.repository = repository
    app.state.workflow = workflow
    yield
    await workflow.apollo.aclose()
    await workflow.ai.aclose()
    await workflow.outlook.aclose()
    if getattr(workflow, "hunter", None) is not None:
        await workflow.hunter.aclose()


app = FastAPI(
    title=settings.app_name,
    version=__version__,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def repository(request: Request) -> ExcelRepository:
    return request.app.state.repository


def workflow(request: Request) -> Any:
    return request.app.state.workflow


def rag_store() -> LocalRagStore:
    return LocalRagStore(settings.rag_db_path)


def accepted(task: Any) -> JobAccepted:
    return JobAccepted(job_id=task.id, status="queued")


def stable_id(prefix: str, scope: str, idempotency_key: str | None) -> str:
    if not idempotency_key:
        return new_id(prefix)
    digest = uuid5(NAMESPACE_URL, f"aisummit:{scope}:{idempotency_key}").hex[:16]
    return f"{prefix}_{digest}"


def replayed_job(
    request: Request, scope: str, idempotency_key: str | None
) -> JobAccepted | None:
    if not idempotency_key:
        return None
    value = repository(request).get_system_value(
        f"api_job:{scope}:{idempotency_key}"
    )
    if not value:
        return None
    status_value, _, job_id = value.partition(":")
    return JobAccepted(
        job_id=job_id or value,
        status="completed" if status_value == "completed" else "queued",
    )


def remember_job(
    request: Request,
    scope: str,
    idempotency_key: str | None,
    result: JobAccepted,
) -> None:
    if idempotency_key:
        repository(request).set_system_value(
            f"api_job:{scope}:{idempotency_key}",
            f"{result.status}:{result.job_id}",
        )


def replayed_communication(
    request: Request, scope: str, idempotency_key: str | None
) -> Communication | None:
    if not idempotency_key:
        return None
    communication_id = repository(request).get_system_value(
        f"api_result:{scope}:{idempotency_key}"
    )
    return (
        repository(request).get_communication(communication_id)
        if communication_id
        else None
    )


def remember_communication(
    request: Request,
    scope: str,
    idempotency_key: str | None,
    communication: Communication,
) -> None:
    if idempotency_key:
        repository(request).set_system_value(
            f"api_result:{scope}:{idempotency_key}",
            communication.communication_id,
        )


@app.exception_handler(NotFoundError)
async def not_found_handler(_: Request, exc: NotFoundError) -> Response:
    return JSONResponse({"detail": str(exc)}, status_code=404)


@app.exception_handler(RepositoryError)
async def repository_handler(_: Request, exc: RepositoryError) -> Response:
    return JSONResponse({"detail": str(exc)}, status_code=500)


@app.exception_handler(ValueError)
async def value_error_handler(_: Request, exc: ValueError) -> Response:
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.get("/api/health", response_model=HealthResponse)
async def health(request: Request, live: bool = False) -> HealthResponse:
    redis_ok = False
    client = AsyncRedis.from_url(settings.redis_url, socket_connect_timeout=1)
    try:
        redis_ok = bool(await client.ping())
    except Exception:
        redis_ok = False
    finally:
        await client.aclose()
    excel_ok = repository(request).healthy()
    apollo_fixture = bool(getattr(workflow(request).apollo, "fixture_mode", False))
    apollo_ok = apollo_fixture or settings.is_apollo_configured
    ai_ok = workflow(request).ai.configured
    outlook_service = workflow(request).outlook
    email_provider = settings.email_provider
    outlook_ok = outlook_service.configured
    if live:
        apollo_ok, ai_ok, outlook_ok = await asyncio.gather(
            workflow(request).apollo.health(),
            workflow(request).ai.health(),
            workflow(request).outlook.health(),
        )
    details = {
        "version": __version__,
        "environment": settings.app_env,
        "apollo_mode": "live" if settings.is_apollo_configured else "fixture",
        "ai_provider": settings.ai_provider,
        "ai_model": workflow(request).ai.writing_model,
        "ai_routes": workflow(request).ai.route_names,
        "email_finder": (
            "Apollo + Hunter"
            if getattr(workflow(request), "hunter", None) and workflow(request).hunter.configured
            else "Apollo"
        ),
        "auto_outreach_on_shortlist": settings.auto_outreach_on_shortlist,
        "linkedin_enabled": settings.linkedin_enabled,
        "ai_mode": "live" if workflow(request).ai.configured else "safe_fallback",
        "email_provider": email_provider,
        "outlook_mode": "live" if outlook_service.configured else "not_configured",
        "outlook_auth_mode": outlook_service.auth_mode,
        "outlook_authorization_ready": outlook_service.authorization_ready,
        "outlook_connected": outlook_service.configured,
        "apollo": (
            "fixture modu hazır"
            if apollo_fixture
            else "erişilebilir"
            if apollo_ok
            else "yapılandırılmamış veya erişilemiyor"
        ),
        "ai": (
            "erişilebilir"
            if ai_ok
            else "yapılandırıldı; sağlayıcı geçici olarak sınırlı, güvenli yerel yedek mod aktif"
            if workflow(request).ai.configured
            else "yapılandırılmamış"
        ),
        "outlook": f"{email_provider} erişilebilir" if outlook_ok else f"{email_provider} yapılandırılmamış veya erişilemiyor",
    }
    return HealthResponse(
        status="ok" if excel_ok and redis_ok else "degraded",
        excel=excel_ok,
        redis=redis_ok,
        ai=ai_ok,
        apollo=apollo_ok,
        outlook=outlook_ok,
        details=details,
    )


@app.post("/api/knowledge/documents", status_code=status.HTTP_201_CREATED)
async def add_knowledge_document(payload: KnowledgeDocumentCreate) -> dict[str, str]:
    """Index trusted context for RAG. This operation has no LLM/API-key dependency."""
    return {
        "document_id": rag_store().add_document(
            payload.title, payload.content, payload.metadata
        )
    }


@app.post("/api/knowledge/search")
async def search_knowledge(payload: KnowledgeSearchRequest) -> list[dict[str, object]]:
    return [hit.__dict__ for hit in rag_store().search(payload.query, payload.limit)]


@app.get("/api/campaigns", response_model=list[Campaign])
async def list_campaigns(request: Request) -> list[Campaign]:
    return repository(request).list_campaigns()


@app.post("/api/agent/plan", response_model=AgentSearchPlan)
async def plan_agent_command(
    payload: AgentCommandRequest,
    request: Request,
) -> AgentSearchPlan:
    return await workflow(request).ai.plan_agent_command(payload.command)


@app.post(
    "/api/agent/execute",
    response_model=AgentExecutionResult,
    status_code=status.HTTP_202_ACCEPTED,
)
async def execute_agent_plan(
    payload: AgentSearchPlan,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> AgentExecutionResult:
    campaign_id = stable_id("cmp", "agent:execute", idempotency_key)
    try:
        campaign = repository(request).get_campaign(campaign_id)
    except NotFoundError:
        campaign = Campaign(
            campaign_id=campaign_id,
            name=payload.campaign_name,
            description=payload.objective,
            target_areas=payload.target_areas,
            target_titles=payload.target_titles,
            target_locations=payload.target_locations,
            seniorities=payload.seniorities,
        )
        try:
            await workflow(request).verify_discovery_access(campaign)
        except ApolloAccessError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        removed = repository(request).prune_unselected_candidates()
        if removed:
            publish_event("candidates.pruned", campaign.campaign_id, count=removed)
        repository(request).save_campaign(
            campaign,
            f"agent:campaign:{idempotency_key}" if idempotency_key else "",
        )
        publish_event("campaign.created", campaign.campaign_id)

    scope = f"campaign:{campaign.campaign_id}:discover"
    if settings.use_inline_tasks:
        await workflow(request).discover_candidates(
            campaign.campaign_id,
            payload.max_results,
            payload.minimum_fit_score,
            payload.target_names,
        )
        job = JobAccepted(
            job_id=stable_id("inline", scope, idempotency_key), status="completed"
        )
    else:
        job = accepted(
            discover_candidates_task.delay(
                campaign.campaign_id,
                payload.max_results,
                payload.minimum_fit_score,
                payload.target_names,
            )
        )
    return AgentExecutionResult(campaign=campaign, job=job)


@app.post("/api/campaigns", response_model=Campaign, status_code=status.HTTP_201_CREATED)
async def create_campaign(
    request: Request,
    payload: CampaignCreate,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Campaign:
    campaign_id = stable_id("cmp", "campaign:create", idempotency_key)
    if idempotency_key:
        try:
            return repository(request).get_campaign(campaign_id)
        except NotFoundError:
            pass
    campaign = Campaign(campaign_id=campaign_id, **payload.model_dump())
    repository(request).save_campaign(
        campaign,
        f"campaign:create:{idempotency_key}" if idempotency_key else "",
    )
    publish_event("campaign.created", campaign.campaign_id)
    return campaign


@app.patch("/api/campaigns/{campaign_id}", response_model=Campaign)
async def update_campaign(
    campaign_id: str,
    payload: CampaignUpdate,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Campaign:
    current = repository(request).get_campaign(campaign_id)
    updated = current.model_copy(update=payload.model_dump(exclude_none=True))
    return repository(request).save_campaign(
        updated,
        f"campaign:update:{campaign_id}:{idempotency_key}"
        if idempotency_key
        else "",
    )


@app.post("/api/campaigns/{campaign_id}/discover", response_model=JobAccepted, status_code=202)
async def discover(
    campaign_id: str,
    payload: DiscoveryRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JobAccepted:
    repository(request).get_campaign(campaign_id)
    scope = f"campaign:{campaign_id}:discover"
    if replay := replayed_job(request, scope, idempotency_key):
        return replay
    if settings.use_inline_tasks:
        await workflow(request).discover_candidates(campaign_id, payload.max_results)
        result = JobAccepted(
            job_id=stable_id("inline", scope, idempotency_key), status="completed"
        )
    else:
        result = accepted(
            discover_candidates_task.delay(campaign_id, payload.max_results)
        )
    remember_job(request, scope, idempotency_key, result)
    return result


@app.get("/api/candidates", response_model=list[Candidate])
async def list_candidates(
    request: Request,
    campaign_id: str | None = None,
    status_filter: str | None = Query(None, alias="status"),
    response_status: str | None = None,
    search: str | None = None,
) -> list[Candidate]:
    return repository(request).list_candidates(
        campaign_id=campaign_id,
        workflow_status=status_filter,
        response_status=response_status,
        search=search,
    )


@app.get("/api/candidates/{candidate_id}", response_model=Candidate)
async def get_candidate(candidate_id: str, request: Request) -> Candidate:
    return repository(request).get_candidate(candidate_id)


@app.patch("/api/candidates/{candidate_id}", response_model=Candidate)
async def update_candidate(
    candidate_id: str,
    payload: CandidateUpdate,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Candidate:
    current = repository(request).get_candidate(candidate_id)
    changes = payload.model_dump(exclude_none=True)
    updated = current.model_copy(update=changes)
    if "response_status" in changes:
        if updated.response_status in {
            ResponseStatus.POSITIVE,
            ResponseStatus.NEGATIVE,
        }:
            updated.workflow_status = WorkflowStatus.COMPLETED
            updated.manual_review = False
            updated.next_followup_at = None
            workflow(request).cancel_pending_followups(candidate_id)
        elif updated.response_status == ResponseStatus.WAITING:
            updated.workflow_status = WorkflowStatus.SENT
            updated.manual_review = False
    return repository(request).save_candidate(
        updated,
        f"candidate:update:{candidate_id}:{idempotency_key}"
        if idempotency_key
        else "",
    )


@app.post("/api/candidates/{candidate_id}/shortlist", response_model=Candidate)
async def shortlist(
    candidate_id: str,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Candidate:
    candidate = repository(request).get_candidate(candidate_id)
    already_shortlisted = candidate.workflow_status == WorkflowStatus.SHORTLISTED
    candidate.workflow_status = WorkflowStatus.SHORTLISTED
    candidate.manual_review = False
    candidate = repository(request).save_candidate(
        candidate,
        f"candidate:shortlist:{candidate_id}:{idempotency_key}"
        if idempotency_key
        else "",
    )
    publish_event("candidate.shortlisted", candidate_id)
    if settings.auto_outreach_on_shortlist and not already_shortlisted:
        # The e-mail finder and drafting agents take over from here; the
        # resulting draft still waits for human approval before sending.
        if settings.use_inline_tasks:
            candidate = await workflow(request).prepare_outreach(candidate_id)
        else:
            prepare_outreach_task.delay(candidate_id)
    return candidate


@app.delete("/api/candidates/{candidate_id}/shortlist", response_model=Candidate)
async def remove_from_shortlist(
    candidate_id: str,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Candidate:
    candidate = repository(request).get_candidate(candidate_id)
    if candidate.workflow_status == WorkflowStatus.NEW:
        return candidate
    if candidate.workflow_status != WorkflowStatus.SHORTLISTED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="İletişim veya enrichment sürecine geçmiş aday kısa listeden çıkarılamaz.",
        )
    candidate.workflow_status = WorkflowStatus.NEW
    candidate.manual_review = False
    candidate = repository(request).save_candidate(
        candidate,
        f"candidate:unshortlist:{candidate_id}:{idempotency_key}"
        if idempotency_key
        else "",
    )
    publish_event("candidate.unshortlisted", candidate_id)
    return candidate


@app.post("/api/candidates/{candidate_id}/enrich", response_model=JobAccepted, status_code=202)
async def enrich(
    candidate_id: str,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JobAccepted:
    repository(request).get_candidate(candidate_id)
    scope = f"candidate:{candidate_id}:enrich"
    if replay := replayed_job(request, scope, idempotency_key):
        return replay
    if settings.use_inline_tasks:
        await workflow(request).enrich_candidate(candidate_id)
        result = JobAccepted(
            job_id=stable_id("inline", scope, idempotency_key), status="completed"
        )
    else:
        result = accepted(enrich_candidate_task.delay(candidate_id))
    remember_job(request, scope, idempotency_key, result)
    return result


@app.post("/api/candidates/{candidate_id}/drafts", response_model=JobAccepted, status_code=202)
async def create_draft(
    candidate_id: str,
    payload: DraftRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JobAccepted:
    repository(request).get_candidate(candidate_id)
    scope = f"candidate:{candidate_id}:draft"
    if replay := replayed_job(request, scope, idempotency_key):
        return replay
    communication_id = stable_id("msg", scope, idempotency_key)
    if settings.use_inline_tasks:
        await workflow(request).start_draft(
            candidate_id,
            communication_id,
            payload.channel.value,
            payload.message_type.value,
        )
        result = JobAccepted(job_id=communication_id, status="completed")
    else:
        task = start_draft_task.delay(
            candidate_id,
            communication_id,
            payload.channel.value,
            payload.message_type.value,
        )
        result = accepted(task)
    remember_job(request, scope, idempotency_key, result)
    return result


@app.post("/api/candidates/{candidate_id}/linkedin", response_model=Communication)
async def log_linkedin(
    candidate_id: str,
    payload: LinkedInLogRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Communication:
    scope = f"candidate:{candidate_id}:linkedin:{payload.kind}"
    if replay := replayed_communication(request, scope, idempotency_key):
        return replay
    result = await workflow(request).log_linkedin(
        candidate_id, payload.kind, payload.content
    )
    remember_communication(request, scope, idempotency_key, result)
    return result


@app.get("/api/communications", response_model=list[Communication])
async def list_communications(
    request: Request,
    candidate_id: str | None = None,
    approval_status: str | None = None,
) -> list[Communication]:
    return repository(request).list_communications(candidate_id, approval_status)


@app.patch("/api/communications/{communication_id}", response_model=Communication)
async def update_communication(
    communication_id: str,
    payload: CommunicationUpdate,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Communication:
    current = repository(request).get_communication(communication_id)
    if current.approval_status not in {ApprovalStatus.DRAFT, ApprovalStatus.AWAITING}:
        raise HTTPException(409, "Gönderilmiş veya sonuçlanmış mesaj düzenlenemez")
    updated = current.model_copy(update=payload.model_dump(exclude_none=True))
    return repository(request).save_communication(
        updated,
        f"communication:update:{communication_id}:{idempotency_key}"
        if idempotency_key
        else "",
    )


@app.post("/api/communications/{communication_id}/approve", response_model=JobAccepted, status_code=202)
async def approve_communication(
    communication_id: str,
    payload: ApprovalRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JobAccepted:
    scope = f"communication:{communication_id}:approve"
    if replay := replayed_job(request, scope, idempotency_key):
        return replay
    communication = repository(request).get_communication(communication_id)
    if communication.approval_status != ApprovalStatus.AWAITING:
        raise HTTPException(409, "Mesaj onay beklemiyor")
    if communication.channel == Channel.EMAIL:
        candidate = repository(request).get_candidate(communication.candidate_id)
        if not candidate.email:
            raise HTTPException(409, "Adayın kurumsal e-posta adresi bulunmuyor")
        if not workflow(request).outlook.configured:
            raise HTTPException(409, "Onaydan önce Outlook hesabını bağlayın")
    if payload.content is not None:
        communication.content = payload.content.strip()
    if payload.subject is not None:
        communication.subject = payload.subject.strip()
    if not communication.content:
        raise HTTPException(422, "Mesaj içeriği boş olamaz")
    repository(request).save_communication(
        communication,
        f"communication:approve:{communication_id}:{idempotency_key}"
        if idempotency_key
        else "",
    )
    if settings.use_inline_tasks:
        await workflow(request).resume_draft(
            communication.candidate_id, communication_id, True
        )
        result = JobAccepted(job_id=communication_id, status="completed")
    else:
        result = accepted(
            resume_draft_task.delay(communication.candidate_id, communication_id, True)
        )
    remember_job(request, scope, idempotency_key, result)
    return result


@app.post("/api/communications/{communication_id}/reject", response_model=JobAccepted, status_code=202)
async def reject_communication(
    communication_id: str,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JobAccepted:
    scope = f"communication:{communication_id}:reject"
    if replay := replayed_job(request, scope, idempotency_key):
        return replay
    communication = repository(request).get_communication(communication_id)
    if communication.approval_status != ApprovalStatus.AWAITING:
        raise HTTPException(409, "Mesaj onay beklemiyor")
    if settings.use_inline_tasks:
        await workflow(request).resume_draft(
            communication.candidate_id, communication_id, False
        )
        result = JobAccepted(job_id=communication_id, status="completed")
    else:
        result = accepted(
            resume_draft_task.delay(communication.candidate_id, communication_id, False)
        )
    remember_job(request, scope, idempotency_key, result)
    return result


@app.get("/api/dashboard", response_model=DashboardSummary)
async def dashboard(request: Request) -> DashboardSummary:
    candidates = repository(request).list_candidates()
    communications = repository(request).list_communications()
    now = utc_now()
    by_area = Counter(candidate.area or "Belirtilmedi" for candidate in candidates)
    by_workflow = Counter(str(candidate.workflow_status) for candidate in candidates)
    return DashboardSummary(
        total_candidates=len(candidates),
        shortlisted=sum(
            candidate.workflow_status == WorkflowStatus.SHORTLISTED for candidate in candidates
        ),
        awaiting_approval=sum(
            item.approval_status == ApprovalStatus.AWAITING for item in communications
        ),
        waiting_reply=sum(
            candidate.response_status == ResponseStatus.WAITING for candidate in candidates
        ),
        positive=sum(
            candidate.response_status == ResponseStatus.POSITIVE for candidate in candidates
        ),
        negative=sum(
            candidate.response_status == ResponseStatus.NEGATIVE for candidate in candidates
        ),
        manual_review=sum(candidate.manual_review for candidate in candidates),
        due_followups=sum(
            bool(candidate.next_followup_at and candidate.next_followup_at <= now)
            for candidate in candidates
        ),
        by_area=dict(by_area),
        by_workflow=dict(by_workflow),
    )


@app.get("/api/activity", response_model=list[ActivityItem])
async def activity(request: Request, limit: int = Query(20, ge=1, le=100)) -> list[ActivityItem]:
    candidates = {
        candidate.candidate_id: candidate
        for candidate in repository(request).list_candidates()
    }
    items: list[ActivityItem] = []
    for communication in repository(request).list_communications()[:limit]:
        candidate = candidates.get(communication.candidate_id)
        candidate_name = (
            f"{candidate.first_name} {candidate.last_name}".strip()
            if candidate
            else communication.candidate_id
        )
        if communication.direction == Direction.INBOUND:
            event = "Yanıt alındı"
            event_status = str(
                communication.reply_classification or "MANUEL İNCELEME"
            )
        elif communication.approval_status == ApprovalStatus.AWAITING:
            event = "Taslak onay bekliyor"
            event_status = str(communication.message_type)
        elif communication.approval_status == ApprovalStatus.SENT:
            event = "Mesaj gönderildi"
            event_status = str(communication.delivery_status)
        elif communication.approval_status == ApprovalStatus.REJECTED:
            event = "Taslak reddedildi"
            event_status = str(communication.message_type)
        else:
            event = "Taslak güncellendi"
            event_status = str(communication.approval_status)
        items.append(
            ActivityItem(
                activity_id=communication.communication_id,
                candidate_id=communication.candidate_id,
                candidate_name=candidate_name,
                channel=communication.channel,
                event=event,
                occurred_at=(
                    communication.received_at
                    or communication.sent_at
                    or communication.approved_at
                    or communication.drafted_at
                ),
                status=event_status,
            )
        )
    return items


@app.get("/api/issues", response_model=list[IssueItem])
async def issues(
    request: Request, limit: int = Query(50, ge=1, le=200)
) -> list[IssueItem]:
    items: list[IssueItem] = []
    for candidate in repository(request).list_candidates():
        if not candidate.manual_review and candidate.workflow_status != WorkflowStatus.ERROR:
            continue
        kind = (
            "ADAY_HATASI"
            if candidate.workflow_status == WorkflowStatus.ERROR
            else "MANUEL_İNCELEME"
        )
        items.append(
            IssueItem(
                issue_id=f"candidate:{candidate.candidate_id}",
                kind=kind,
                title=f"{candidate.first_name} {candidate.last_name}".strip(),
                description=candidate.notes or "Adayın manuel olarak incelenmesi gerekiyor.",
                candidate_id=candidate.candidate_id,
                occurred_at=candidate.updated_at,
            )
        )
    for row in repository(request).list_system_values("unmatched:"):
        occurred_at = None
        if row["updated_at"]:
            try:
                occurred_at = datetime.fromisoformat(row["updated_at"])
            except ValueError:
                occurred_at = None
        items.append(
            IssueItem(
                issue_id=row["key"],
                kind="OUTLOOK_EŞLEŞME",
                title=f"Eşleşmeyen {'Gmail' if settings.email_provider == 'gmail' else 'Outlook'} mesajı",
                description=row["value"],
                occurred_at=occurred_at,
            )
        )
    return sorted(
        items,
        key=lambda item: item.occurred_at.timestamp() if item.occurred_at else 0,
        reverse=True,
    )[:limit]


@app.get("/api/jobs/{job_id}")
async def job_status(job_id: str) -> dict[str, Any]:
    result = AsyncResult(job_id, app=celery_app)
    payload: dict[str, Any] = {"job_id": job_id, "status": result.status.lower()}
    if result.successful():
        payload["result"] = result.result
    elif result.failed():
        payload["error"] = type(result.result).__name__
    return payload


@app.get("/api/export")
async def export_excel(request: Request) -> FileResponse:
    path = repository(request).export_path()
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="aisummit_konusmacilar.xlsx",
    )


@app.get("/api/events")
async def events() -> StreamingResponse:
    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get(
    "/api/integrations/outlook/oauth/status",
    response_model=OutlookOAuthStatus,
)
async def outlook_oauth_status(request: Request) -> OutlookOAuthStatus:
    service = workflow(request).outlook
    return OutlookOAuthStatus(
        provider=settings.email_provider,
        mode=service.auth_mode,
        authorization_ready=service.authorization_ready,
        connected=service.configured,
        start_url=(
            f"/api/integrations/{settings.email_provider}/oauth/start"
            if service.auth_mode == "delegated" and service.authorization_ready
            else None
        ),
    )


@app.get("/api/integrations/outlook/oauth/start")
async def start_outlook_oauth(request: Request) -> RedirectResponse:
    try:
        url = workflow(request).outlook.create_authorization_url()
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return RedirectResponse(url, status_code=status.HTTP_302_FOUND)


@app.get("/api/integrations/outlook/oauth/callback")
async def complete_outlook_oauth(
    request: Request,
    code: str | None = None,
    state_value: str | None = Query(None, alias="state"),
    error: str | None = None,
) -> RedirectResponse:
    if error or not code or not state_value:
        raise HTTPException(status_code=400, detail="Microsoft OAuth bağlantısı tamamlanamadı")
    try:
        await workflow(request).outlook.exchange_authorization_code(code, state_value)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    publish_event("outlook.oauth.connected", "outlook")
    return RedirectResponse("/entegrasyonlar?outlook=connected", status_code=303)


@app.get("/api/integrations/gmail/oauth/start")
async def start_gmail_oauth(request: Request) -> RedirectResponse:
    if settings.email_provider != "gmail":
        raise HTTPException(status_code=409, detail="Gmail sağlayıcısı aktif değil")
    try:
        url = workflow(request).outlook.create_authorization_url()
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return RedirectResponse(url, status_code=status.HTTP_302_FOUND)


@app.get("/api/integrations/gmail/oauth/callback")
async def complete_gmail_oauth(
    request: Request,
    code: str | None = None,
    state_value: str | None = Query(None, alias="state"),
    error: str | None = None,
) -> RedirectResponse:
    if error or not code or not state_value:
        raise HTTPException(status_code=400, detail="Google OAuth bağlantısı tamamlanamadı")
    try:
        await workflow(request).outlook.exchange_authorization_code(code, state_value)
    except (RuntimeError, ValueError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    publish_event("gmail.oauth.connected", "gmail")
    return RedirectResponse("/entegrasyonlar?gmail=connected", status_code=303)


@app.post("/api/integrations/outlook/sync", response_model=JobAccepted, status_code=202)
async def trigger_outlook_sync(
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JobAccepted:
    scope = "integration:outlook:sync"
    if replay := replayed_job(request, scope, idempotency_key):
        return replay
    if settings.use_inline_tasks:
        await workflow(request).sync_outlook_delta()
        result = JobAccepted(
            job_id=stable_id("inline", scope, idempotency_key), status="completed"
        )
    else:
        result = accepted(sync_outlook_task.delay())
    remember_job(request, scope, idempotency_key, result)
    return result


@app.post("/api/integrations/outlook/subscription", response_model=JobAccepted, status_code=202)
async def trigger_subscription(
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JobAccepted:
    scope = "integration:outlook:subscription"
    if replay := replayed_job(request, scope, idempotency_key):
        return replay
    if settings.use_inline_tasks:
        await workflow(request).renew_outlook_subscription()
        result = JobAccepted(
            job_id=stable_id("inline", scope, idempotency_key), status="completed"
        )
    else:
        result = accepted(renew_outlook_subscription_task.delay())
    remember_job(request, scope, idempotency_key, result)
    return result


@app.post("/api/integrations/followups/run", response_model=JobAccepted, status_code=202)
async def trigger_followups(
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JobAccepted:
    scope = "integration:followups:run"
    if replay := replayed_job(request, scope, idempotency_key):
        return replay
    if settings.use_inline_tasks:
        await workflow(request).prepare_due_followups()
        result = JobAccepted(
            job_id=stable_id("inline", scope, idempotency_key), status="completed"
        )
    else:
        result = accepted(prepare_followups_task.delay())
    remember_job(request, scope, idempotency_key, result)
    return result


@app.api_route("/api/webhooks/outlook", methods=["GET", "POST"])
async def outlook_webhook(
    request: Request,
    validation_token: str | None = Query(None, alias="validationToken"),
) -> Response:
    if validation_token is not None:
        return PlainTextResponse(validation_token)
    payload = await request.json()
    notifications = payload.get("value", []) if isinstance(payload, dict) else []
    for notification in notifications:
        if not workflow(request).outlook.validate_client_state(
            str(notification.get("clientState") or "")
        ):
            continue
        resource_data = notification.get("resourceData") or {}
        message_id = resource_data.get("id")
        if not message_id:
            resource = str(notification.get("resource") or "")
            message_id = resource.rsplit("/", 1)[-1] if "/" in resource else ""
        if message_id:
            if settings.use_inline_tasks:
                message = await workflow(request).outlook.get_message(message_id)
                await workflow(request).handle_outlook_message(message)
            else:
                process_outlook_message_task.delay(message_id)
    return Response(status_code=status.HTTP_202_ACCEPTED)
