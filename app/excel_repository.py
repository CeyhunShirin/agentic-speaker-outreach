from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TypeVar

import portalocker
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel
from pydantic_core import PydanticUndefined

from app.models import Campaign, Candidate, Communication, WorkflowStatus, utc_now
from app.text import fold


T = TypeVar("T", bound=BaseModel)

CAMPAIGN_HEADERS = list(Campaign.model_fields)
CANDIDATE_HEADERS = list(Candidate.model_fields)
COMMUNICATION_HEADERS = list(Communication.model_fields)
SYSTEM_HEADERS = ["key", "value", "updated_at"]

JSON_FIELDS = {
    "target_areas",
    "target_titles",
    "seniorities",
    "target_locations",
    "area_quotas",
    "followup_days",
}
BOOL_FIELDS = {"manual_review"}

SHEETS: dict[str, tuple[list[str], type[BaseModel] | None, str]] = {
    "Kampanyalar": (CAMPAIGN_HEADERS, Campaign, "campaign_id"),
    "Adaylar": (CANDIDATE_HEADERS, Candidate, "candidate_id"),
    "Iletisim": (COMMUNICATION_HEADERS, Communication, "communication_id"),
    "_Sistem": (SYSTEM_HEADERS, None, "key"),
}


class RepositoryError(RuntimeError):
    pass


class NotFoundError(RepositoryError):
    pass


class DuplicateError(RepositoryError):
    pass


class ExcelRepository:
    """Workbook-backed repository with process-safe locking and atomic saves."""

    def __init__(self, path: Path, backup_retention_days: int = 30) -> None:
        self.path = Path(path)
        self.backup_dir = self.path.parent / "backups"
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        self.backup_retention_days = backup_retention_days
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def initialize(self) -> None:
        with self._lock():
            if self.path.exists():
                self._validate_workbook(self.path)
                return
            workbook = Workbook()
            default = workbook.active
            workbook.remove(default)
            for name, (headers, _, _) in SHEETS.items():
                sheet = workbook.create_sheet(name)
                sheet.append(headers)
                self._style_sheet(sheet, headers)
            workbook["_Sistem"].sheet_state = "hidden"
            workbook["_Sistem"].append(["schema_version", "1", utc_now().isoformat()])
            self._save_atomic(workbook, make_backup=False)

    def healthy(self) -> bool:
        try:
            with self._lock():
                self._validate_workbook(self.path)
            return True
        except Exception:
            return False

    def list_campaigns(self) -> list[Campaign]:
        return self._list_models("Kampanyalar", Campaign)

    def get_campaign(self, campaign_id: str) -> Campaign:
        return self._get_model("Kampanyalar", Campaign, "campaign_id", campaign_id)

    def save_campaign(self, campaign: Campaign, idempotency_key: str = "") -> Campaign:
        campaign.updated_at = utc_now()
        applied = self._upsert_model(
            "Kampanyalar", campaign, "campaign_id", idempotency_key
        )
        return campaign if applied else self.get_campaign(campaign.campaign_id)

    def list_candidates(
        self,
        campaign_id: str | None = None,
        workflow_status: str | None = None,
        response_status: str | None = None,
        search: str | None = None,
    ) -> list[Candidate]:
        candidates = self._list_models("Adaylar", Candidate)
        if campaign_id:
            candidates = [item for item in candidates if item.campaign_id == campaign_id]
        if workflow_status:
            candidates = [item for item in candidates if item.workflow_status == workflow_status]
        if response_status:
            candidates = [item for item in candidates if item.response_status == response_status]
        if search:
            needle = fold(search)
            candidates = [
                item
                for item in candidates
                if needle
                in fold(" ".join([item.first_name, item.last_name, item.title, item.organization, item.email]))
            ]
        return sorted(candidates, key=lambda item: item.updated_at, reverse=True)

    def get_candidate(self, candidate_id: str) -> Candidate:
        return self._get_model("Adaylar", Candidate, "candidate_id", candidate_id)

    def save_candidate(self, candidate: Candidate, idempotency_key: str = "") -> Candidate:
        candidate.updated_at = utc_now()
        applied = self._upsert_model(
            "Adaylar", candidate, "candidate_id", idempotency_key
        )
        return candidate if applied else self.get_candidate(candidate.candidate_id)

    def save_candidates(
        self,
        candidates: Iterable[Candidate],
        idempotency_key: str = "",
    ) -> list[Candidate]:
        items = list(candidates)
        if not items:
            return []

        def mutation(workbook: Workbook) -> list[Candidate]:
            sheet = workbook["Adaylar"]
            existing = self._rows_as_dicts(sheet)
            seen_apollo = {str(row.get("apollo_id", "")).strip() for row in existing if row.get("apollo_id")}
            seen_linkedin = {
                self._normalize_url(str(row.get("linkedin_url", "")))
                for row in existing
                if row.get("linkedin_url")
            }
            seen_email = {
                str(row.get("email", "")).strip().casefold() for row in existing if row.get("email")
            }
            accepted: list[Candidate] = []
            for candidate in items:
                apollo = candidate.apollo_id.strip()
                linkedin = self._normalize_url(candidate.linkedin_url)
                email = candidate.email.strip().casefold()
                if (apollo and apollo in seen_apollo) or (linkedin and linkedin in seen_linkedin) or (
                    email and email in seen_email
                ):
                    continue
                candidate.updated_at = utc_now()
                self._write_row(
                    sheet,
                    self._next_row(sheet),
                    self._model_row(candidate, CANDIDATE_HEADERS),
                )
                accepted.append(candidate)
                if apollo:
                    seen_apollo.add(apollo)
                if linkedin:
                    seen_linkedin.add(linkedin)
                if email:
                    seen_email.add(email)
            return accepted

        return self._mutate(mutation, idempotency_key) or []

    def prune_unselected_candidates(self) -> int:
        """Remove replaceable discovery results while preserving user choices."""

        def mutation(workbook: Workbook) -> int:
            sheet = workbook["Adaylar"]
            status_column = CANDIDATE_HEADERS.index("workflow_status") + 1
            rows_to_delete = [
                row
                for row in range(2, sheet.max_row + 1)
                if str(sheet.cell(row=row, column=status_column).value or "")
                == WorkflowStatus.NEW.value
            ]
            for row in reversed(rows_to_delete):
                sheet.delete_rows(row)
            return len(rows_to_delete)

        return int(self._mutate(mutation) or 0)

    def list_communications(
        self,
        candidate_id: str | None = None,
        approval_status: str | None = None,
    ) -> list[Communication]:
        items = self._list_models("Iletisim", Communication)
        if candidate_id:
            items = [item for item in items if item.candidate_id == candidate_id]
        if approval_status:
            items = [item for item in items if item.approval_status == approval_status]
        return sorted(items, key=lambda item: item.created_at, reverse=True)

    def get_communication(self, communication_id: str) -> Communication:
        return self._get_model(
            "Iletisim", Communication, "communication_id", communication_id
        )

    def save_communication(
        self,
        communication: Communication,
        idempotency_key: str = "",
    ) -> Communication:
        communication.updated_at = utc_now()
        applied = self._upsert_model(
            "Iletisim", communication, "communication_id", idempotency_key
        )
        return (
            communication
            if applied
            else self.get_communication(communication.communication_id)
        )

    def get_system_value(self, key: str, default: str = "") -> str:
        with self._lock():
            workbook = load_workbook(self.path, data_only=False)
            try:
                for row in self._rows_as_dicts(workbook["_Sistem"]):
                    if row.get("key") == key:
                        return str(row.get("value") or "")
                return default
            finally:
                workbook.close()

    def list_system_values(self, prefix: str) -> list[dict[str, str]]:
        """Read technical records by an explicit prefix without exposing secrets."""

        if not prefix:
            raise ValueError("Sistem kayıtları için prefix zorunludur")
        with self._lock():
            workbook = load_workbook(self.path, data_only=False)
            try:
                return [
                    {
                        "key": str(row.get("key") or ""),
                        "value": str(row.get("value") or ""),
                        "updated_at": str(row.get("updated_at") or ""),
                    }
                    for row in self._rows_as_dicts(workbook["_Sistem"])
                    if str(row.get("key") or "").startswith(prefix)
                ]
            finally:
                workbook.close()

    def set_system_value(self, key: str, value: str) -> None:
        def mutation(workbook: Workbook) -> None:
            self._upsert_dict(
                workbook["_Sistem"],
                {"key": key, "value": value, "updated_at": utc_now().isoformat()},
                SYSTEM_HEADERS,
                "key",
            )

        self._mutate(mutation)

    def export_path(self) -> Path:
        if not self.path.exists():
            self.initialize()
        return self.path

    def _list_models(self, sheet_name: str, model: type[T]) -> list[T]:
        with self._lock():
            workbook = load_workbook(self.path, data_only=False)
            try:
                return [
                    model.model_validate(self._deserialize(row, model))
                    for row in self._rows_as_dicts(workbook[sheet_name])
                ]
            finally:
                workbook.close()

    def _get_model(
        self,
        sheet_name: str,
        model: type[T],
        key_field: str,
        key_value: str,
    ) -> T:
        for item in self._list_models(sheet_name, model):
            if getattr(item, key_field) == key_value:
                return item
        raise NotFoundError(f"{sheet_name} kaydı bulunamadı: {key_value}")

    def _upsert_model(
        self,
        sheet_name: str,
        model: BaseModel,
        key_field: str,
        idempotency_key: str = "",
    ) -> bool:
        headers = SHEETS[sheet_name][0]

        def mutation(workbook: Workbook) -> bool:
            self._upsert_dict(
                workbook[sheet_name],
                self._serialize_model(model),
                headers,
                key_field,
            )
            return True

        return bool(self._mutate(mutation, idempotency_key))

    def _mutate(
        self,
        callback: Callable[[Workbook], T | None],
        idempotency_key: str = "",
    ) -> T | None:
        with self._lock():
            workbook = load_workbook(self.path, data_only=False)
            try:
                if idempotency_key and self._system_has_key(workbook, f"idem:{idempotency_key}"):
                    return None
                result = callback(workbook)
                if idempotency_key:
                    self._upsert_dict(
                        workbook["_Sistem"],
                        {
                            "key": f"idem:{idempotency_key}",
                            "value": "processed",
                            "updated_at": utc_now().isoformat(),
                        },
                        SYSTEM_HEADERS,
                        "key",
                    )
                self._save_atomic(workbook)
                return result
            except Exception:
                workbook.close()
                raise

    def _save_atomic(self, workbook: Workbook, make_backup: bool = True) -> None:
        if make_backup and self.path.exists():
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            shutil.copy2(self.path, self.backup_dir / f"{self.path.stem}-{timestamp}.xlsx")
        file_descriptor, temp_name = tempfile.mkstemp(
            prefix=f".{self.path.stem}-", suffix=".xlsx", dir=self.path.parent
        )
        os.close(file_descriptor)
        temp_path = Path(temp_name)
        try:
            workbook.save(temp_path)
            workbook.close()
            self._validate_workbook(temp_path)
            os.replace(temp_path, self.path)
            self._prune_backups()
        finally:
            workbook.close()
            temp_path.unlink(missing_ok=True)

    def _validate_workbook(self, path: Path) -> None:
        workbook = load_workbook(path, read_only=True, data_only=False)
        try:
            missing = set(SHEETS) - set(workbook.sheetnames)
            if missing:
                raise RepositoryError(f"Excel sayfaları eksik: {', '.join(sorted(missing))}")
            for name, (headers, _, _) in SHEETS.items():
                actual = [cell.value for cell in next(workbook[name].iter_rows(min_row=1, max_row=1))]
                if actual[: len(headers)] != headers:
                    raise RepositoryError(f"{name} başlık şeması geçersiz")
        finally:
            workbook.close()

    def _prune_backups(self) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.backup_retention_days)
        for path in self.backup_dir.glob(f"{self.path.stem}-*.xlsx"):
            modified = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            if modified < cutoff:
                path.unlink(missing_ok=True)

    def _lock(self) -> portalocker.Lock:
        return portalocker.Lock(str(self.lock_path), mode="a+", timeout=30)

    @staticmethod
    def _rows_as_dicts(sheet: Any) -> list[dict[str, Any]]:
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            return []
        headers = [str(value) if value is not None else "" for value in rows[0]]
        return [
            {headers[index]: value for index, value in enumerate(row) if index < len(headers)}
            for row in rows[1:]
            if any(value is not None for value in row)
        ]

    @staticmethod
    def _serialize_model(model: BaseModel) -> dict[str, Any]:
        data = model.model_dump(mode="json")
        return {
            key: json.dumps(value, ensure_ascii=False) if key in JSON_FIELDS else value
            for key, value in data.items()
        }

    @classmethod
    def _model_row(cls, model: BaseModel, headers: list[str]) -> list[Any]:
        data = cls._serialize_model(model)
        return [data.get(header, "") for header in headers]

    @staticmethod
    def _deserialize(
        row: dict[str, Any], model: type[BaseModel]
    ) -> dict[str, Any]:
        data = dict(row)
        for field in JSON_FIELDS:
            if field in data:
                value = data[field]
                if value in (None, ""):
                    data[field] = {} if field == "area_quotas" else []
                elif isinstance(value, str):
                    data[field] = json.loads(value)
        for field in BOOL_FIELDS:
            if field in data:
                value = data[field]
                if isinstance(value, str):
                    data[field] = value.casefold() in {"true", "1", "evet"}
        # openpyxl reads cells containing an empty string as ``None``. Restore
        # declared Pydantic defaults so a workbook round-trip is lossless.
        for name, field in model.model_fields.items():
            if data.get(name) is not None:
                continue
            if field.default is not PydanticUndefined:
                data[name] = field.default
        return data

    @staticmethod
    def _upsert_dict(
        sheet: Any,
        data: dict[str, Any],
        headers: list[str],
        key_field: str,
    ) -> None:
        key_index = headers.index(key_field) + 1
        target_row: int | None = None
        for row_number in range(2, sheet.max_row + 1):
            if str(sheet.cell(row=row_number, column=key_index).value or "") == str(data[key_field]):
                target_row = row_number
                break
        if target_row is None:
            target_row = sheet.max_row + 1
        ExcelRepository._write_row(
            sheet, target_row, [data.get(header, "") for header in headers]
        )

    @staticmethod
    def _next_row(sheet: Any) -> int:
        return sheet.max_row + 1

    @staticmethod
    def _write_row(sheet: Any, row_number: int, values: list[Any]) -> None:
        for index, value in enumerate(values, start=1):
            cell = sheet.cell(row=row_number, column=index)
            if isinstance(value, str):
                # Control characters are not allowed in XLSX. One such byte in
                # an incoming e-mail would otherwise abort the whole sync.
                value = ILLEGAL_CHARACTERS_RE.sub("", value)
            # Worksheet.cell(..., value=None) leaves an existing value intact.
            # Assign explicitly so nullable fields (for example follow-up dates)
            # can be cleared during an update.
            cell.value = value
            if cell.data_type == "f":
                # Reply text and Apollo data are untrusted: keep "=..." as text
                # so opening the exported workbook never runs a formula.
                cell.data_type = "s"

    @staticmethod
    def _system_has_key(workbook: Workbook, key: str) -> bool:
        for row in ExcelRepository._rows_as_dicts(workbook["_Sistem"]):
            if row.get("key") == key:
                return True
        return False

    @staticmethod
    def _normalize_url(value: str) -> str:
        return value.strip().rstrip("/").casefold()

    @staticmethod
    def _style_sheet(sheet: Any, headers: list[str]) -> None:
        fill = PatternFill("solid", fgColor="10243E")
        for cell in sheet[1]:
            cell.font = Font(color="FFFFFF", bold=True)
            cell.fill = fill
            cell.alignment = Alignment(vertical="center")
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}1"
        sheet.row_dimensions[1].height = 24
        for index, header in enumerate(headers, start=1):
            width = max(14, min(42, len(header) + 4))
            sheet.column_dimensions[get_column_letter(index)].width = width
