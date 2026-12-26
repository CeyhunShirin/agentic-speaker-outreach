from __future__ import annotations

import json

import httpx
import pytest

from app import mcp_server

_REAL_CLIENT = mcp_server._client

def _install(monkeypatch, handler) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    monkeypatch.setenv("AISUMMIT_API_PASSWORD", "secret")

    def client() -> httpx.AsyncClient:
        real = _REAL_CLIENT()
        return httpx.AsyncClient(
            base_url=real.base_url,
            auth=real.auth,
            transport=httpx.MockTransport(recording),
        )

    monkeypatch.setattr(mcp_server, "_client", client)
    return seen


@pytest.mark.asyncio
async def test_sending_stays_a_human_step() -> None:
    names = {tool.name for tool in await mcp_server.mcp.list_tools()}
    assert {"get_overview", "run_speaker_search", "create_draft", "add_knowledge"} <= names
    assert not any("approve" in name or "reject" in name or "send" in name for name in names)


@pytest.mark.asyncio
async def test_create_draft_maps_values_and_is_idempotent(monkeypatch) -> None:
    seen = _install(
        monkeypatch, lambda _: httpx.Response(202, json={"job_id": "j1", "status": "queued"})
    )

    await mcp_server.create_draft("cand_1", "EMAIL", "INITIAL")
    await mcp_server.create_draft("cand_1", "EMAIL", "INITIAL")

    first, second = seen
    assert first.url.path == "/api/candidates/cand_1/drafts"
    assert json.loads(first.content) == {"channel": "E-POSTA", "message_type": "İLK DAVET"}
    assert first.headers["Idempotency-Key"] == second.headers["Idempotency-Key"]
    assert first.headers["Authorization"].startswith("Basic ")


@pytest.mark.asyncio
async def test_knowledge_goes_through_the_api(monkeypatch) -> None:
    seen = _install(monkeypatch, lambda _: httpx.Response(201, json={"document_id": "doc_1"}))

    result = await mcp_server.add_knowledge("Brief", "AI Summit 3")

    assert result == {"document_id": "doc_1"}
    assert seen[0].url.path == "/api/knowledge/documents"


@pytest.mark.asyncio
async def test_list_candidates_drops_empty_filters(monkeypatch) -> None:
    seen = _install(monkeypatch, lambda _: httpx.Response(200, json=[{"id": i} for i in range(5)]))

    result = await mcp_server.list_candidates(workflow_status="KISA LİSTE", limit=2)

    assert len(result) == 2
    assert dict(seen[0].url.params) == {"status": "KISA LİSTE"}


@pytest.mark.asyncio
async def test_errors_are_readable(monkeypatch) -> None:
    _install(monkeypatch, lambda _: httpx.Response(401))
    with pytest.raises(mcp_server.ApiError, match="AISUMMIT_API_PASSWORD"):
        await mcp_server.list_campaigns()

    _install(monkeypatch, lambda _: httpx.Response(409, json={"detail": "Mesaj onay beklemiyor"}))
    with pytest.raises(mcp_server.ApiError, match="409: Mesaj onay beklemiyor"):
        await mcp_server.update_draft("msg_1", content="yeni")
