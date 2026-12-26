"""Gmail OAuth and mailbox adapter compatible with the outreach workflow."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid, parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import httpx
import portalocker

from .outlook import DeltaPage, OutlookAddress, OutlookDraftRequest, OutlookMessage


def _setting(settings: object, name: str, default: Any = None) -> Any:
    if isinstance(settings, Mapping):
        return settings.get(name, default)
    return getattr(settings, name, default)


class GmailConfigurationError(RuntimeError):
    pass


class GmailService:
    """Single-user Gmail adapter using OAuth authorization-code flow."""

    auth_mode = "delegated"

    def __init__(self, settings: object, *, client: httpx.AsyncClient | None = None) -> None:
        self.client_id = str(_setting(settings, "gmail_client_id", "") or "")
        self.client_secret = str(_setting(settings, "gmail_client_secret", "") or "")
        self.redirect_uri = str(_setting(settings, "gmail_redirect_uri", "") or "")
        self.client_state = str(_setting(settings, "gmail_client_state", "") or "")
        cache = _setting(settings, "gmail_token_cache_path", Path("data/gmail_oauth_tokens.json"))
        self.token_cache_path = Path(cache)
        self.token_cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_cache_lock_path = self.token_cache_path.with_suffix(".json.lock")
        self._client = client or httpx.AsyncClient(timeout=30.0)
        self._owns_client = client is None
        self._access_token = ""
        self._token_expires_at = datetime.min.replace(tzinfo=UTC)

    async def __aenter__(self) -> "GmailService":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    @property
    def authorization_ready(self) -> bool:
        return all((self.client_id, self.client_secret, self.redirect_uri, self.client_state))

    @property
    def configured(self) -> bool:
        return self.authorization_ready and bool(self._read_token_cache().get("refresh_token"))

    @property
    def delegated_connected(self) -> bool:
        return self.configured

    @staticmethod
    def _scope() -> str:
        # drafts.create / drafts.send require gmail.compose; gmail.send alone
        # only covers messages.send.
        return " ".join((
            "openid",
            "https://www.googleapis.com/auth/gmail.compose",
            "https://www.googleapis.com/auth/gmail.send",
            "https://www.googleapis.com/auth/gmail.readonly",
        ))

    def create_authorization_url(self) -> str:
        if not self.authorization_ready:
            raise GmailConfigurationError("Gmail OAuth yapılandırması eksik")
        query = urlencode({
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": self._scope(),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": self._signed_state(),
        })
        return f"https://accounts.google.com/o/oauth2/v2/auth?{query}"

    async def exchange_authorization_code(self, code: str, state: str) -> None:
        if not code or not self._validate_signed_state(state):
            raise GmailConfigurationError("Gmail OAuth state doğrulaması başarısız")
        response = await self._client.post("https://oauth2.googleapis.com/token", data={
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "code": code,
            "redirect_uri": self.redirect_uri,
            "grant_type": "authorization_code",
        })
        response.raise_for_status()
        payload = response.json()
        if not payload.get("refresh_token"):
            raise GmailConfigurationError("Google yenileme tokenı döndürmedi")
        self._write_token_cache(payload)
        self._cache_access_token(payload)

    async def get_access_token(self, *, force_refresh: bool = False) -> str:
        now = datetime.now(UTC)
        if not force_refresh and self._access_token and now < self._token_expires_at - timedelta(minutes=2):
            return self._access_token
        cached = self._read_token_cache()
        refresh_token = str(cached.get("refresh_token") or "")
        if not self.authorization_ready or not refresh_token:
            raise GmailConfigurationError("Gmail hesabı yetkilendirilmemiş")
        response = await self._client.post("https://oauth2.googleapis.com/token", data={
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        })
        response.raise_for_status()
        payload = response.json()
        payload["refresh_token"] = refresh_token
        self._write_token_cache(payload)
        self._cache_access_token(payload, now=now)
        return self._access_token

    async def health(self) -> bool:
        if not self.configured:
            return False
        try:
            await self._request("GET", "/users/me/profile")
            return True
        except Exception:
            return False

    async def create_draft(self, request: OutlookDraftRequest | Mapping[str, Any]) -> OutlookMessage:
        draft = request if isinstance(request, OutlookDraftRequest) else OutlookDraftRequest.model_validate(request)
        message = EmailMessage()
        message["To"] = ", ".join(item.address for item in draft.to)
        if draft.cc:
            message["Cc"] = ", ".join(item.address for item in draft.cc)
        if draft.reply_to:
            message["Reply-To"] = ", ".join(item.address for item in draft.reply_to)
        message["Subject"] = draft.subject
        message["Date"] = format_datetime(datetime.now(UTC))
        message["Message-ID"] = make_msgid(domain="aisummit.local")
        if draft.content_type == "HTML":
            message.set_content("Bu mesaj HTML içeriği içeriyor.")
            message.add_alternative(draft.body, subtype="html")
        else:
            message.set_content(draft.body)
        encoded = base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip("=")
        data = await self._request("POST", "/users/me/drafts", json={"message": {"raw": encoded}})
        gmail_message = data.get("message") or {}
        return OutlookMessage(
            id=str(data["id"]),
            conversationId=str(gmail_message.get("threadId") or "") or None,
            internetMessageId=str(message["Message-ID"]),
            subject=draft.subject,
            bodyPreview=draft.body[:255],
            body_content=draft.body,
            raw={"body": {"content": draft.body}, "gmailDraftId": data["id"]},
        )

    async def send_draft(self, message_id: str) -> None:
        await self._request("POST", f"/users/me/drafts/send", json={"id": message_id})

    async def get_message(self, message_id: str) -> OutlookMessage:
        data = await self._request(
            "GET", f"/users/me/messages/{quote(message_id, safe='')}", params={"format": "full"}
        )
        return self._message_from_gmail(data)

    async def inbox_delta(self, *, delta_url: str | None = None, page_size: int = 50) -> DeltaPage:
        # Re-listing a bounded recent inbox window is deliberate: repository
        # idempotency prevents duplicates and polling recovers missed runs.
        data = await self._request("GET", "/users/me/messages", params={
            "labelIds": "INBOX",
            "q": "newer_than:30d",
            "maxResults": max(1, min(page_size, 100)),
        })
        messages: list[OutlookMessage] = []
        for item in data.get("messages") or []:
            try:
                messages.append(await self.get_message(str(item["id"])))
            except Exception:
                continue
        return DeltaPage(messages=messages, delta_link="gmail-recent-inbox")

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        token = await self.get_access_token()
        response = await self._client.request(
            method,
            "https://gmail.googleapis.com/gmail/v1" + path,
            headers={"Authorization": f"Bearer {token}"},
            **kwargs,
        )
        if response.status_code == 401:
            token = await self.get_access_token(force_refresh=True)
            response = await self._client.request(
                method,
                "https://gmail.googleapis.com/gmail/v1" + path,
                headers={"Authorization": f"Bearer {token}"},
                **kwargs,
            )
        response.raise_for_status()
        return response.json() if response.content else {}

    @classmethod
    def _message_from_gmail(cls, value: Mapping[str, Any]) -> OutlookMessage:
        payload = value.get("payload") or {}
        headers = {
            str(item.get("name") or ""): str(item.get("value") or "")
            for item in payload.get("headers") or []
            if item.get("name")
        }
        lowered = {key.casefold(): val for key, val in headers.items()}
        body = cls._decode_payload(payload)
        sender_text = lowered.get("from", "")
        address = sender_text.rsplit("<", 1)[-1].rstrip("> ") if "<" in sender_text else sender_text
        received = None
        try:
            received = parsedate_to_datetime(lowered.get("date", "")).astimezone(UTC)
        except Exception:
            internal = value.get("internalDate")
            if internal:
                received = datetime.fromtimestamp(int(internal) / 1000, tz=UTC)
        return OutlookMessage(
            id=str(value["id"]),
            conversationId=str(value.get("threadId") or "") or None,
            internetMessageId=lowered.get("message-id"),
            subject=lowered.get("subject", ""),
            bodyPreview=str(value.get("snippet") or ""),
            receivedDateTime=received,
            sender=OutlookAddress(name=sender_text, address=address) if address else None,
            body_content=body,
            internet_message_headers=headers,
            raw={"body": {"content": body}, "gmail": dict(value)},
        )

    @classmethod
    def _decode_payload(cls, payload: Mapping[str, Any]) -> str:
        mime_type = str(payload.get("mimeType") or "")
        data = str((payload.get("body") or {}).get("data") or "")
        if data and mime_type in {"text/plain", "text/html"}:
            try:
                return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
            except Exception:
                return ""
        parts = payload.get("parts") or []
        plain = [part for part in parts if part.get("mimeType") == "text/plain"]
        for part in plain or parts:
            decoded = cls._decode_payload(part)
            if decoded:
                return decoded
        return ""

    def _signed_state(self) -> str:
        nonce = secrets.token_urlsafe(24)
        signature = hmac.new(self.client_state.encode(), nonce.encode(), hashlib.sha256).hexdigest()
        return f"{nonce}.{signature}"

    def _validate_signed_state(self, supplied: str) -> bool:
        try:
            nonce, signature = supplied.rsplit(".", 1)
        except ValueError:
            return False
        expected = hmac.new(self.client_state.encode(), nonce.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    def _read_token_cache(self) -> dict[str, Any]:
        with portalocker.Lock(str(self.token_cache_lock_path), timeout=10):
            if not self.token_cache_path.is_file():
                return {}
            try:
                return json.loads(self.token_cache_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return {}

    def _write_token_cache(self, payload: Mapping[str, Any]) -> None:
        previous = self._read_token_cache()
        safe = {**previous, **dict(payload)}
        descriptor, temp_name = tempfile.mkstemp(
            prefix=".gmail-oauth-", suffix=".json", dir=self.token_cache_path.parent
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(safe, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.token_cache_path)
            if os.name != "nt":
                self.token_cache_path.chmod(0o600)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def _cache_access_token(self, payload: Mapping[str, Any], *, now: datetime | None = None) -> None:
        self._access_token = str(payload.get("access_token") or "")
        self._token_expires_at = (now or datetime.now(UTC)) + timedelta(
            seconds=max(60, int(payload.get("expires_in") or 3600))
        )


__all__ = ["GmailConfigurationError", "GmailService"]
