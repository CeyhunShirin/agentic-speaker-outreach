"""Regression tests for secret handling and untrusted text."""

from __future__ import annotations

import logging

import httpx
import pytest
import respx
from openpyxl import load_workbook

from app.config import Settings
from app.excel_repository import ExcelRepository
from app.models import Channel, Communication, CommunicationUpdate, Direction
from app.services import HunterService


def _inbound(content: str) -> Communication:
    return Communication(
        communication_id="msg_in",
        candidate_id="cand_1",
        campaign_id="cmp_1",
        channel=Channel.EMAIL,
        direction=Direction.INBOUND,
        content=content,
    )


def test_reply_text_is_never_stored_as_a_formula(repository: ExcelRepository) -> None:
    text = '=HYPERLINK("http://evil.example","click")'
    repository.save_communication(_inbound(text))

    workbook = load_workbook(repository.path)
    types = {cell.data_type for row in workbook["Iletisim"].iter_rows(min_row=2) for cell in row}
    workbook.close()
    assert "f" not in types
    assert repository.get_communication("msg_in").content == text


def test_formula_text_survives_a_later_save(repository: ExcelRepository) -> None:
    repository.save_communication(_inbound("=1+1"))
    repository.set_system_value("another", "write")

    workbook = load_workbook(repository.path)
    types = {cell.data_type for row in workbook["Iletisim"].iter_rows(min_row=2) for cell in row}
    workbook.close()
    assert "f" not in types


def test_control_characters_in_a_reply_do_not_break_the_save(
    repository: ExcelRepository,
) -> None:
    repository.save_communication(_inbound("Merhaba\x0b, uygunum\x00"))
    assert repository.get_communication("msg_in").content == "Merhaba, uygunum"


@pytest.mark.parametrize(
    "secret", ["change-me-to-a-long-random-secret", "replace-with-a-long-random-secret"]
)
def test_production_rejects_published_example_secrets(tmp_path, secret: str) -> None:
    outlook = Settings(
        _env_file=None,
        app_env="production",
        data_dir=tmp_path,
        microsoft_tenant_id="tenant",
        microsoft_client_state=secret,
    )
    gmail = Settings(
        _env_file=None,
        app_env="production",
        data_dir=tmp_path,
        email_provider="gmail",
        gmail_client_state=secret,
    )
    with pytest.raises(ValueError):
        outlook.ensure_directories()
    with pytest.raises(ValueError):
        gmail.ensure_directories()


@pytest.mark.asyncio
@respx.mock
async def test_hunter_key_and_names_stay_out_of_urls_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    route = respx.get("https://api.hunter.io/v2/email-finder").mock(
        return_value=httpx.Response(404)
    )
    async with httpx.AsyncClient() as client:
        service = HunterService({"hunter_api_key": "not-a-real-key"}, client=client)
        await service.find_email(first_name="Ada", last_name="Demo", domain="corp.example")

    request = route.calls.last.request
    assert "not-a-real-key" not in str(request.url)
    assert request.headers["X-API-KEY"] == "not-a-real-key"
    assert "corp.example" not in caplog.text


def test_text_edit_cannot_change_the_approval_status() -> None:
    update = CommunicationUpdate.model_validate(
        {"content": "yeni metin", "approval_status": "ONAYLANDI"}
    )
    assert "approval_status" not in update.model_dump()
