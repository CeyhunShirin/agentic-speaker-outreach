"""MCP entrypoint that lets an AI assistant run the speaker workflow.

Run with: python -m app.mcp_server

Every tool goes through the application's HTTP API (behind Caddy), so the MCP
client sees and changes the same data as the web UI and the Docker workers,
including the RAG store in the ``/data`` volume.

Environment:
    AISUMMIT_API_URL       Base URL of the app (default: http://localhost)
    AISUMMIT_API_USER      Basic Auth user (default: admin)
    AISUMMIT_API_PASSWORD  Basic Auth password (plain text, not the Caddy hash)

Approving or rejecting a message is deliberately not exposed: sending email
stays a human decision in the web UI.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Literal

import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("AI Summit")

_CHANNELS = {"EMAIL": "E-POSTA", "LINKEDIN": "LINKEDIN"}
_MESSAGE_TYPES = {
    "INITIAL": "İLK DAVET",
    "FOLLOWUP_1": "TAKİP 1",
    "FOLLOWUP_2": "TAKİP 2",
}
_AWAITING_APPROVAL = "ONAY BEKLİYOR"


class ApiError(RuntimeError):
    """A readable error the MCP client can show to the model."""


def _client() -> httpx.AsyncClient:
    base_url = os.environ.get("AISUMMIT_API_URL", "http://localhost").rstrip("/")
    password = os.environ.get("AISUMMIT_API_PASSWORD", "")
    user = os.environ.get("AISUMMIT_API_USER", "admin")
    return httpx.AsyncClient(
        base_url=base_url,
        auth=(user, password) if password else None,
        timeout=httpx.Timeout(60.0, connect=5.0),
    )


async def _request(
    method: str,
    path: str,
    *,
    json_body: Any = None,
    params: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> Any:
    headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
    clean_params = {k: v for k, v in (params or {}).items() if v is not None}
    async with _client() as client:
        try:
            response = await client.request(
                method,
                f"/api{path}",
                json=json_body,
                params=clean_params or None,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise ApiError(
                f"Uygulamaya ulaşılamadı ({type(exc).__name__}). "
                "Docker servisleri çalışıyor mu? AISUMMIT_API_URL doğru mu?"
            ) from exc
    if response.status_code == 401:
        raise ApiError(
            "Kimlik doğrulama başarısız: AISUMMIT_API_USER/AISUMMIT_API_PASSWORD değerlerini kontrol edin."
        )
    if response.is_error:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise ApiError(f"API {response.status_code}: {detail}")
    return response.json()


def _stable_key(prefix: str, value: Any) -> str:
    digest = hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()[:24]
    return f"mcp:{prefix}:{digest}"


# --- Overview ---------------------------------------------------------------


@mcp.tool()
async def get_overview() -> dict[str, Any]:
    """Project status in one call: candidate/approval counts, open issues and
    whether the mailbox is connected. Start here before deciding what to do."""
    return {
        "dashboard": await _request("GET", "/dashboard"),
        "issues": await _request("GET", "/issues", params={"limit": 20}),
        "email_connection": await _request("GET", "/integrations/outlook/oauth/status"),
    }


@mcp.tool()
async def list_campaigns() -> list[dict[str, Any]]:
    """List speaker search campaigns."""
    return await _request("GET", "/campaigns")


@mcp.tool()
async def get_job_status(job_id: str) -> dict[str, Any]:
    """Check a background job (search, enrichment, draft) by the job_id another tool returned."""
    return await _request("GET", f"/jobs/{job_id}")


# --- Speaker search ---------------------------------------------------------


@mcp.tool()
async def plan_speaker_search(command: str) -> dict[str, Any]:
    """Turn a Turkish request (e.g. "İstanbul'da sağlıkta yapay zeka alanında 10
    konuşmacı bul") into a search plan. Nothing is searched yet; review the plan,
    adjust it if needed, then pass it to run_speaker_search."""
    return await _request("POST", "/agent/plan", json_body={"command": command})


@mcp.tool()
async def run_speaker_search(plan: dict[str, Any]) -> dict[str, Any]:
    """Create a campaign from a plan (as returned by plan_speaker_search) and start
    candidate discovery on Apollo. Uses Apollo credits. Running the same plan
    again reuses its campaign instead of creating a duplicate. Returns the
    campaign and a job_id for get_job_status."""
    return await _request(
        "POST",
        "/agent/execute",
        json_body=plan,
        idempotency_key=_stable_key("search", plan),
    )


# --- Candidates -------------------------------------------------------------


@mcp.tool()
async def list_candidates(
    campaign_id: str | None = None,
    workflow_status: str | None = None,
    response_status: str | None = None,
    search: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List candidates, optionally filtered.

    workflow_status values: YENİ, KISA LİSTE, ENRICH EDİLDİ, TASLAK HAZIR,
    ONAY BEKLİYOR, GÖNDERİLDİ, MANUEL İNCELEME, TAMAMLANDI, HATA.
    response_status values: ULAŞILMADI, CEVAP BEKLENİYOR, OLUMLU, OLUMSUZ.
    """
    candidates = await _request(
        "GET",
        "/candidates",
        params={
            "campaign_id": campaign_id,
            "status": workflow_status,
            "response_status": response_status,
            "search": search,
        },
    )
    return candidates[: max(1, min(limit, 500))]


@mcp.tool()
async def get_candidate(candidate_id: str) -> dict[str, Any]:
    """One candidate with all of their messages (drafts, sent mail and replies)."""
    return {
        "candidate": await _request("GET", f"/candidates/{candidate_id}"),
        "communications": await _request(
            "GET", "/communications", params={"candidate_id": candidate_id}
        ),
    }


@mcp.tool()
async def shortlist_candidate(candidate_id: str) -> dict[str, Any]:
    """Move a candidate to the shortlist (KISA LİSTE). When automatic outreach
    is on (the default), this also starts the e-mail finder (Apollo, then
    Hunter) and, if an address is found, writes the first invitation draft for
    human approval. Uses Apollo/Hunter credits."""
    return await _request("POST", f"/candidates/{candidate_id}/shortlist")


@mcp.tool()
async def enrich_candidate(candidate_id: str) -> dict[str, Any]:
    """Find the candidate's verified business e-mail (Apollo, then Hunter) and
    details. Uses Apollo/Hunter credits. Returns a job_id for get_job_status."""
    return await _request(
        "POST",
        f"/candidates/{candidate_id}/enrich",
        idempotency_key=f"mcp:enrich:{candidate_id}",
    )


# --- Drafts (sending stays human) ------------------------------------------


@mcp.tool()
async def create_draft(
    candidate_id: str,
    channel: Literal["EMAIL", "LINKEDIN"] = "EMAIL",
    message_type: Literal["INITIAL", "FOLLOWUP_1", "FOLLOWUP_2"] = "INITIAL",
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Have the agents write and quality-check an invitation draft. The draft
    then waits for a human to approve it in the web UI; nothing is sent here.
    Repeating the same call returns the same job; pass a new idempotency_key
    to request a fresh draft (for example after a rejection)."""
    return await _request(
        "POST",
        f"/candidates/{candidate_id}/drafts",
        json_body={
            "channel": _CHANNELS[channel],
            "message_type": _MESSAGE_TYPES[message_type],
        },
        idempotency_key=idempotency_key
        or f"mcp:draft:{candidate_id}:{channel}:{message_type}",
    )


@mcp.tool()
async def list_pending_approvals() -> list[dict[str, Any]]:
    """Drafts waiting for human approval in the web UI."""
    return await _request(
        "GET", "/communications", params={"approval_status": _AWAITING_APPROVAL}
    )


@mcp.tool()
async def update_draft(
    communication_id: str,
    subject: str | None = None,
    content: str | None = None,
) -> dict[str, Any]:
    """Edit the subject or text of a draft that has not been sent yet."""
    if subject is None and content is None:
        raise ApiError("subject veya content verilmeli")
    return await _request(
        "PATCH",
        f"/communications/{communication_id}",
        json_body={"subject": subject, "content": content},
    )


# --- Knowledge (RAG) --------------------------------------------------------


@mcp.tool()
async def search_knowledge(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Search the trusted AI Summit knowledge base the drafting agents use.
    Matching is by exact words, so use the terms a document would contain."""
    return await _request(
        "POST",
        "/knowledge/search",
        json_body={"query": query, "limit": max(1, min(limit, 10))},
    )


@mcp.tool()
async def add_knowledge(title: str, content: str) -> dict[str, str]:
    """Add a trusted source (event brief, speaker policy, verified organisation
    info). Drafting and quality review will cite it."""
    return await _request(
        "POST",
        "/knowledge/documents",
        json_body={"title": title, "content": content},
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
