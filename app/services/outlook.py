"""Microsoft Graph / Outlook integration for one controlled mailbox.

Both delegated OAuth (with ``offline_access``) and application permissions are
supported.  Delegated tokens live in a locked file outside Excel and are never
returned by the API or written to logs.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlencode

import httpx
import portalocker
from pydantic import BaseModel, ConfigDict, Field


DEFAULT_GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"


def _setting(settings: object, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(settings, Mapping) and name in settings:
            return settings[name]
        value = getattr(settings, name, None)
        if value is not None:
            return value
    return default


class OutlookAddress(BaseModel):
    name: str | None = None
    address: str = Field(min_length=3)


class OutlookDraftRequest(BaseModel):
    to: list[OutlookAddress] = Field(min_length=1)
    subject: str = Field(max_length=255)
    body: str = Field(min_length=1)
    content_type: Literal["Text", "HTML"] = "Text"
    cc: list[OutlookAddress] = Field(default_factory=list)
    reply_to: list[OutlookAddress] = Field(default_factory=list)


class OutlookMessage(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str
    conversation_id: str | None = Field(default=None, alias="conversationId")
    internet_message_id: str | None = Field(default=None, alias="internetMessageId")
    subject: str = ""
    body_preview: str = Field(default="", alias="bodyPreview")
    received_at: datetime | None = Field(default=None, alias="receivedDateTime")
    sent_at: datetime | None = Field(default=None, alias="sentDateTime")
    web_link: str | None = Field(default=None, alias="webLink")
    sender: OutlookAddress | None = None
    body_content: str = ""
    internet_message_headers: dict[str, str] = Field(default_factory=dict)
    removed: bool = False
    raw: dict[str, Any] = Field(default_factory=dict, exclude=True)

    @classmethod
    def from_graph(cls, value: Mapping[str, Any]) -> "OutlookMessage":
        raw = dict(value)
        sender_value = raw.get("from") or raw.get("sender") or {}
        if isinstance(sender_value, Mapping):
            sender_value = sender_value.get("emailAddress") or sender_value
        sender = None
        if isinstance(sender_value, Mapping) and sender_value.get("address"):
            sender = OutlookAddress.model_validate(sender_value)
        body = raw.get("body") or {}
        body_content = str(body.get("content") or "") if isinstance(body, Mapping) else ""
        headers = {
            str(item.get("name")): str(item.get("value") or "")
            for item in raw.get("internetMessageHeaders") or []
            if isinstance(item, Mapping) and item.get("name")
        }
        return cls.model_validate(
            {
                **raw,
                "sender": sender,
                "body_content": body_content,
                "internet_message_headers": headers,
                "removed": bool(raw.get("@removed")),
                "raw": raw,
            }
        )


class GraphSubscription(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str
    resource: str
    change_type: str = Field(alias="changeType")
    notification_url: str | None = Field(default=None, alias="notificationUrl")
    expiration_at: datetime = Field(alias="expirationDateTime")
    client_state: str | None = Field(default=None, alias="clientState")


class DeltaPage(BaseModel):
    messages: list[OutlookMessage] = Field(default_factory=list)
    removed_ids: list[str] = Field(default_factory=list)
    next_link: str | None = None
    delta_link: str | None = None


class OutlookConfigurationError(RuntimeError):
    pass


class OutlookService:
    """Async Microsoft Graph client for a single configured mailbox.

    Application permissions must grant ``Mail.ReadWrite`` and ``Mail.Send``.
    Tenant administrators should additionally scope mailbox access with an
    Exchange application access policy.
    """

    def __init__(
        self,
        settings: object,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self.tenant_id = str(_setting(settings, "microsoft_tenant_id", default="") or "")
        self.client_id = str(_setting(settings, "microsoft_client_id", default="") or "")
        self.client_secret = str(
            _setting(settings, "microsoft_client_secret", default="") or ""
        )
        self.auth_mode = str(
            _setting(settings, "microsoft_auth_mode", default="application")
            or "application"
        ).casefold()
        if self.auth_mode not in {"delegated", "application"}:
            raise ValueError("MICROSOFT_AUTH_MODE delegated veya application olmalıdır")
        self.mailbox = str(_setting(settings, "microsoft_mailbox", default="me") or "me")
        self.client_state = str(
            _setting(settings, "microsoft_client_state", default="") or ""
        )
        self.graph_base_url = str(
            _setting(settings, "microsoft_graph_base_url", default=DEFAULT_GRAPH_BASE_URL)
        ).rstrip("/")
        self.redirect_uri = str(
            _setting(settings, "outlook_redirect_uri", default="") or ""
        )
        token_cache_path = _setting(
            settings,
            "microsoft_token_cache_path",
            default=Path("data/microsoft_oauth_tokens.json"),
        )
        self.token_cache_path = Path(token_cache_path)
        self.token_cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_cache_lock_path = self.token_cache_path.with_suffix(
            self.token_cache_path.suffix + ".lock"
        )
        timeout = float(_setting(settings, "http_timeout_seconds", default=30.0))
        self._client = client or httpx.AsyncClient(timeout=timeout)
        self._owns_client = client is None
        self._access_token: str | None = None
        self._token_expires_at = datetime.min.replace(tzinfo=UTC)

    async def __aenter__(self) -> "OutlookService":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    @property
    def configured(self) -> bool:
        if not self.authorization_ready:
            return False
        if self.auth_mode == "application":
            return self.mailbox.casefold() != "me"
        return bool(self._read_token_cache().get("refresh_token"))

    @property
    def authorization_ready(self) -> bool:
        base = all((self.tenant_id, self.client_id, self.client_secret, self.mailbox))
        if self.auth_mode == "delegated":
            return base and bool(self.redirect_uri and self.client_state)
        return base

    @property
    def delegated_connected(self) -> bool:
        return self.auth_mode == "delegated" and bool(
            self._read_token_cache().get("refresh_token")
        )

    def create_authorization_url(self) -> str:
        if self.auth_mode != "delegated":
            raise OutlookConfigurationError("Outlook delegated OAuth modunda değil")
        if not self.authorization_ready:
            raise OutlookConfigurationError(
                "Microsoft tenant, client, secret, redirect URI ve clientState gerekli"
            )
        state = self._signed_state()
        query = urlencode(
            {
                "client_id": self.client_id,
                "response_type": "code",
                "redirect_uri": self.redirect_uri,
                "response_mode": "query",
                "scope": self._delegated_scope(),
                "state": state,
                "prompt": "select_account",
            }
        )
        return f"{self._authorize_url()}?{query}"

    async def exchange_authorization_code(self, code: str, state: str) -> None:
        if self.auth_mode != "delegated" or not self.authorization_ready:
            raise OutlookConfigurationError("Delegated Outlook OAuth yapılandırılmamış")
        if not code or not self._validate_signed_state(state):
            raise OutlookConfigurationError("Outlook OAuth state doğrulaması başarısız")
        payload = await self._token_request(
            {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code": code,
                "redirect_uri": self.redirect_uri,
                "scope": self._delegated_scope(),
                "grant_type": "authorization_code",
            }
        )
        if not payload.get("refresh_token"):
            raise OutlookConfigurationError("Microsoft offline_access tokenı döndürmedi")
        self._write_token_cache(payload)
        self._cache_access_token(payload)

    async def get_access_token(self, *, force_refresh: bool = False) -> str:
        if not self.configured:
            raise OutlookConfigurationError(
                "Microsoft Outlook yetkilendirmesi gerekli"
            )
        now = datetime.now(UTC)
        if (
            not force_refresh
            and self._access_token
            and now < self._token_expires_at - timedelta(minutes=2)
        ):
            return self._access_token

        if self.auth_mode == "delegated":
            cached = self._read_token_cache()
            refresh_token = str(cached.get("refresh_token") or "")
            payload = await self._token_request(
                {
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "refresh_token": refresh_token,
                    "scope": self._delegated_scope(),
                    "grant_type": "refresh_token",
                }
            )
            if not payload.get("refresh_token"):
                payload["refresh_token"] = refresh_token
            self._write_token_cache(payload)
        else:
            payload = await self._token_request({
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "scope": "https://graph.microsoft.com/.default",
                "grant_type": "client_credentials",
            })
        token = payload.get("access_token")
        if not token:
            raise OutlookConfigurationError("Microsoft access token dondurmedi")
        self._cache_access_token(payload, now=now)
        return str(self._access_token)

    async def health(self) -> bool:
        if not self.configured:
            return False
        try:
            await self.list_subscriptions()
            return True
        except Exception:
            return False

    async def create_draft(
        self, request: OutlookDraftRequest | Mapping[str, Any]
    ) -> OutlookMessage:
        draft = (
            request
            if isinstance(request, OutlookDraftRequest)
            else OutlookDraftRequest.model_validate(request)
        )
        payload: dict[str, Any] = {
            "subject": draft.subject,
            "body": {"contentType": draft.content_type, "content": draft.body},
            "toRecipients": self._recipients(draft.to),
            "ccRecipients": self._recipients(draft.cc),
        }
        if draft.reply_to:
            payload["replyTo"] = self._recipients(draft.reply_to)
        data = await self._request("POST", f"{self._mailbox_path}/messages", json=payload)
        return OutlookMessage.from_graph(data)

    async def send_draft(self, message_id: str) -> None:
        """Send an existing draft. Creation and approval happen separately."""

        if not message_id.strip():
            raise ValueError("message_id bos olamaz")
        await self._request(
            "POST", f"{self._mailbox_path}/messages/{quote(message_id, safe='')}/send"
        )

    async def create_and_send(
        self, request: OutlookDraftRequest | Mapping[str, Any]
    ) -> OutlookMessage:
        draft = await self.create_draft(request)
        await self.send_draft(draft.id)
        return draft

    async def get_message(self, message_id: str) -> OutlookMessage:
        select = (
            "id,conversationId,internetMessageId,subject,body,bodyPreview,"
            "from,toRecipients,ccRecipients,receivedDateTime,sentDateTime,"
            "internetMessageHeaders,webLink"
        )
        data = await self._request(
            "GET",
            f"{self._mailbox_path}/messages/{quote(message_id, safe='')}",
            params={"$select": select},
        )
        return OutlookMessage.from_graph(data)

    async def create_subscription(
        self,
        notification_url: str,
        *,
        expiration_at: datetime | None = None,
        change_type: str = "created,updated",
    ) -> GraphSubscription:
        # Keep overlap with the daily renewal job so a transient scheduler
        # outage does not leave the webhook unsubscribed.
        expiration = expiration_at or (datetime.now(UTC) + timedelta(hours=48))
        payload = {
            "changeType": change_type,
            "notificationUrl": notification_url,
            "resource": (
                f"{self._mailbox_path.lstrip('/')}/mailFolders('inbox')/messages"
            ),
            "expirationDateTime": expiration.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "clientState": self.client_state,
        }
        data = await self._request("POST", "/subscriptions", json=payload)
        return GraphSubscription.model_validate(data)

    async def renew_subscription(
        self, subscription_id: str, *, expiration_at: datetime | None = None
    ) -> GraphSubscription:
        expiration = expiration_at or (datetime.now(UTC) + timedelta(hours=48))
        data = await self._request(
            "PATCH",
            f"/subscriptions/{quote(subscription_id, safe='')}",
            json={
                "expirationDateTime": expiration.astimezone(UTC)
                .isoformat()
                .replace("+00:00", "Z")
            },
        )
        return GraphSubscription.model_validate(data)

    async def list_subscriptions(self) -> list[GraphSubscription]:
        data = await self._request("GET", "/subscriptions")
        return [GraphSubscription.model_validate(item) for item in data.get("value", [])]

    async def delete_subscription(self, subscription_id: str) -> None:
        await self._request("DELETE", f"/subscriptions/{quote(subscription_id, safe='')}")

    async def inbox_delta(
        self,
        *,
        delta_url: str | None = None,
        page_size: int = 50,
    ) -> DeltaPage:
        """Fetch one Inbox delta page.

        Persist either ``next_link`` (more pages) or ``delta_link`` (cursor for
        the next poll) outside this client.  Only Graph-owned cursor URLs are
        accepted to avoid forwarding the bearer token to another host.
        """

        if delta_url:
            normalized_base = self.graph_base_url.casefold() + "/"
            if not delta_url.casefold().startswith(normalized_base):
                raise ValueError("delta_url Microsoft Graph alaninda olmali")
            path = delta_url
            params = None
        else:
            path = f"{self._mailbox_path}/mailFolders/inbox/messages/delta"
            params = {
                "$select": (
                    "id,conversationId,internetMessageId,subject,body,bodyPreview,"
                    "from,receivedDateTime,sentDateTime,internetMessageHeaders,webLink"
                )
            }
        extra_headers = {
            "Prefer": (
                f'IdType="ImmutableId",odata.maxpagesize={max(1, min(page_size, 100))}'
            )
        }
        data = await self._request("GET", path, params=params, extra_headers=extra_headers)
        values = data.get("value", [])
        return DeltaPage(
            messages=[
                OutlookMessage.from_graph(item)
                for item in values
                if not item.get("@removed")
            ],
            removed_ids=[
                str(item["id"])
                for item in values
                if item.get("@removed") and item.get("id")
            ],
            next_link=data.get("@odata.nextLink"),
            delta_link=data.get("@odata.deltaLink"),
        )

    def validate_client_state(self, supplied: str | None) -> bool:
        """Constant-time validation is left to the webhook adapter's secret helper.

        Equality here is intentionally strict and rejects an unset configured
        value, so notifications cannot silently bypass client-state checking.
        """

        if not self.client_state or supplied is None:
            return False
        import hmac

        return hmac.compare_digest(self.client_state, supplied)

    def _authorize_url(self) -> str:
        tenant = quote(self.tenant_id, safe="")
        return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize"

    def _token_url(self) -> str:
        tenant = quote(self.tenant_id, safe="")
        return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"

    @staticmethod
    def _delegated_scope() -> str:
        return " ".join(
            (
                "openid",
                "profile",
                "offline_access",
                "https://graph.microsoft.com/Mail.ReadWrite",
                "https://graph.microsoft.com/Mail.Send",
            )
        )

    async def _token_request(self, data: Mapping[str, str]) -> dict[str, Any]:
        response = await self._client.post(
            self._token_url(),
            data=dict(data),
            headers={"Accept": "application/json"},
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            # Do not surface provider response bodies because they can contain
            # account metadata or token diagnostics.
            raise OutlookConfigurationError(
                f"Microsoft OAuth isteği başarısız ({exc.response.status_code})"
            ) from None
        payload = response.json()
        if not isinstance(payload, dict):
            raise OutlookConfigurationError("Microsoft OAuth beklenmeyen yanıt döndürdü")
        return payload

    def _cache_access_token(
        self, payload: Mapping[str, Any], *, now: datetime | None = None
    ) -> None:
        token = str(payload.get("access_token") or "")
        if not token:
            raise OutlookConfigurationError("Microsoft access token döndürmedi")
        self._access_token = token
        self._token_expires_at = (now or datetime.now(UTC)) + timedelta(
            seconds=max(int(payload.get("expires_in", 3600)), 60)
        )

    def _signed_state(self) -> str:
        issued_at = int(datetime.now(UTC).timestamp())
        unsigned = f"{issued_at}.{secrets.token_urlsafe(24)}"
        signature = hmac.new(
            self.client_state.encode("utf-8"),
            unsigned.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return f"{unsigned}.{signature}"

    def _validate_signed_state(self, state: str) -> bool:
        try:
            unsigned, supplied_signature = state.rsplit(".", 1)
            issued_at_value, _ = unsigned.split(".", 1)
            issued_at = int(issued_at_value)
        except (ValueError, TypeError):
            return False
        expected_signature = hmac.new(
            self.client_state.encode("utf-8"),
            unsigned.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        age = int(datetime.now(UTC).timestamp()) - issued_at
        return 0 <= age <= 900 and hmac.compare_digest(
            expected_signature, supplied_signature
        )

    def _read_token_cache(self) -> dict[str, Any]:
        with portalocker.Lock(str(self.token_cache_lock_path), mode="a+", timeout=10):
            if not self.token_cache_path.is_file():
                return {}
            try:
                payload = json.loads(self.token_cache_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return {}
            return payload if isinstance(payload, dict) else {}

    def _write_token_cache(self, payload: Mapping[str, Any]) -> None:
        safe_payload = {
            key: payload[key]
            for key in ("access_token", "refresh_token", "expires_in", "scope", "token_type")
            if payload.get(key) is not None
        }
        safe_payload["updated_at"] = datetime.now(UTC).isoformat()
        file_descriptor, temp_name = tempfile.mkstemp(
            prefix=".microsoft-oauth-",
            suffix=".json",
            dir=self.token_cache_path.parent,
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(file_descriptor, "w", encoding="utf-8") as handle:
                json.dump(safe_payload, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(temp_path, 0o600)
            except OSError:
                pass
            with portalocker.Lock(
                str(self.token_cache_lock_path), mode="a+", timeout=10
            ):
                os.replace(temp_path, self.token_cache_path)
        finally:
            temp_path.unlink(missing_ok=True)

    @property
    def _mailbox_path(self) -> str:
        if self.mailbox.casefold() == "me":
            return "/me"
        return f"/users/{quote(self.mailbox, safe='@.') }"

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        token = await self.get_access_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Prefer": 'IdType="ImmutableId"',
            **dict(extra_headers or {}),
        }
        url = path if path.startswith("http") else f"{self.graph_base_url}/{path.lstrip('/')}"
        response = await self._client.request(
            method, url, headers=headers, json=json, params=params
        )
        if response.status_code == 401:
            token = await self.get_access_token(force_refresh=True)
            headers["Authorization"] = f"Bearer {token}"
            response = await self._client.request(
                method, url, headers=headers, json=json, params=params
            )
        response.raise_for_status()
        if response.status_code == 204 or not response.content:
            return {}
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Microsoft Graph beklenmeyen bir yanit govdesi dondurdu")
        return data

    @staticmethod
    def _recipients(addresses: list[OutlookAddress]) -> list[dict[str, Any]]:
        return [
            {
                "emailAddress": {
                    "address": address.address,
                    **({"name": address.name} if address.name else {}),
                }
            }
            for address in addresses
        ]


__all__ = [
    "DeltaPage",
    "GraphSubscription",
    "OutlookAddress",
    "OutlookConfigurationError",
    "OutlookDraftRequest",
    "OutlookMessage",
    "OutlookService",
]
