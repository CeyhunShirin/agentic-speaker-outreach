"""Hunter.io Email Finder: second e-mail source after Apollo enrichment.

Only addresses Hunter has verified are returned. A catch-all domain
("accept_all") cannot be verified by SMTP, so it is accepted only above a
confidence score. Anything else is dropped: inviting a guessed address that
bounces hurts the sending mailbox's reputation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from app.models import PERSONAL_EMAIL_DOMAINS

DEFAULT_HUNTER_BASE_URL = "https://api.hunter.io/v2"


def _setting(settings: object, name: str, default: Any = None) -> Any:
    if isinstance(settings, Mapping):
        return settings.get(name, default)
    value = getattr(settings, name, None)
    return default if value is None else value


class HunterError(RuntimeError):
    """Hunter could not answer (bad key, quota used up, outage)."""


@dataclass(frozen=True)
class FoundEmail:
    email: str
    score: int
    verification: str
    source: str = "Hunter"

    @property
    def note(self) -> str:
        if self.verification == "valid":
            return f"E-posta {self.source} ile bulundu ve doğrulandı (güven {self.score})."
        return (
            f"E-posta {self.source} ile bulundu; alan adı her adresi kabul ettiği için "
            f"tam doğrulanamadı (güven {self.score})."
        )


class HunterService:
    def __init__(self, settings: object, *, client: httpx.AsyncClient | None = None) -> None:
        self.api_key = str(_setting(settings, "hunter_api_key", "") or "").strip()
        self.base_url = str(
            _setting(settings, "hunter_base_url", DEFAULT_HUNTER_BASE_URL)
            or DEFAULT_HUNTER_BASE_URL
        ).rstrip("/")
        self.min_score = int(_setting(settings, "hunter_min_score", 90))
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0))
        self._owns_client = client is None

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def find_email(
        self,
        *,
        first_name: str,
        last_name: str,
        domain: str | None = None,
        company: str | None = None,
    ) -> FoundEmail | None:
        """Return a verified business address, or None when Hunter has none."""
        if not self.configured:
            return None
        domain = _clean_domain(domain)
        if not first_name or not last_name or "*" in last_name or not (domain or company):
            return None
        params = {
            "first_name": first_name,
            "last_name": last_name,
        }
        if domain:
            params["domain"] = domain
        else:
            params["company"] = company or ""
        try:
            response = await self._client.get(
                f"{self.base_url}/email-finder",
                params=params,
                # Never in the URL: URLs end up in proxy and client logs.
                headers={"X-API-KEY": self.api_key},
            )
        except httpx.HTTPError as exc:
            raise HunterError(f"Hunter'a ulaşılamadı ({type(exc).__name__})") from exc
        if response.status_code in {401, 403}:
            raise HunterError("Hunter API anahtarı geçersiz veya erişim reddedildi")
        if response.status_code == 429:
            raise HunterError("Hunter aylık arama hakkı doldu")
        if response.status_code in {400, 404, 422}:
            return None
        if response.is_error:
            raise HunterError(f"Hunter hata verdi ({response.status_code})")
        data = (response.json() or {}).get("data") or {}
        email = str(data.get("email") or "").strip().casefold()
        if not email or email.rsplit("@", 1)[-1] in PERSONAL_EMAIL_DOMAINS:
            return None
        score = int(data.get("score") or 0)
        verification = str((data.get("verification") or {}).get("status") or "").casefold()
        if verification == "valid" or (
            verification == "accept_all" and score >= self.min_score
        ):
            return FoundEmail(email=email, score=score, verification=verification)
        return None


def _clean_domain(value: str | None) -> str:
    domain = str(value or "").strip().casefold()
    for prefix in ("https://", "http://"):
        domain = domain.removeprefix(prefix)
    return domain.removeprefix("www.").split("/", 1)[0]


__all__ = ["FoundEmail", "HunterError", "HunterService"]
