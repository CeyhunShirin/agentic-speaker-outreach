"""Async Apollo People Search and enrichment integration.

The service deliberately accepts a settings object instead of importing the
application configuration.  That keeps this module usable from FastAPI,
Celery, tests, and command-line maintenance jobs alike.
"""

from __future__ import annotations

import asyncio
import json
import unicodedata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator


DEFAULT_APOLLO_BASE_URL = "https://api.apollo.io/api/v1"


class ApolloAccessError(RuntimeError):
    """Raised when Apollo accepts the key but blocks the requested endpoint."""


def _setting(settings: object, *names: str, default: Any = None) -> Any:
    """Read a setting from either an object or a mapping."""

    for name in names:
        if isinstance(settings, Mapping) and name in settings:
            return settings[name]
        value = getattr(settings, name, None)
        if value is not None:
            return value
    return default


class ApolloPerson(BaseModel):
    """Normalized subset of a person returned by Apollo."""

    model_config = ConfigDict(extra="allow")

    id: str
    first_name: str = ""
    last_name: str = ""
    name: str = ""
    title: str = ""
    linkedin_url: str | None = None
    email: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    organization_name: str = ""
    organization_domain: str | None = None

    @classmethod
    def from_apollo(cls, value: Mapping[str, Any]) -> "ApolloPerson":
        organization = value.get("organization") or {}
        person_id = str(
            value.get("id") or value.get("person_id") or value.get("apollo_id") or ""
        )
        first_name = str(value.get("first_name") or "")
        # People Search intentionally masks surnames (for example ``De***i``).
        # Preserve that useful display value until paid enrichment returns the
        # complete surname for an operator-approved candidate.
        last_name = str(
            value.get("last_name") or value.get("last_name_obfuscated") or ""
        )
        name = str(value.get("name") or f"{first_name} {last_name}".strip())
        normalized = dict(value)
        normalized.update(
            id=person_id,
            first_name=first_name,
            last_name=last_name,
            name=name,
            organization_name=str(
                value.get("organization_name") or organization.get("name") or ""
            ),
            organization_domain=(
                value.get("organization_domain")
                or organization.get("primary_domain")
                or organization.get("website_url")
            ),
        )
        return cls.model_validate(normalized)


class ApolloSearchRequest(BaseModel):
    """Application-facing search request, normalized to Apollo parameters."""

    keywords: str | None = None
    titles: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    seniorities: list[str] = Field(default_factory=list)
    organization_domains: list[str] = Field(default_factory=list)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=25, ge=1, le=100)

    def to_apollo_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"page": self.page, "per_page": self.per_page}
        optional = {
            "q_keywords": self.keywords,
            "person_titles": self.titles,
            "person_locations": self.locations,
            "person_seniorities": self.seniorities,
            "q_organization_domains_list": self.organization_domains,
        }
        payload.update({key: value for key, value in optional.items() if value})
        return payload


class ApolloSearchResult(BaseModel):
    people: list[ApolloPerson] = Field(default_factory=list)
    page: int = 1
    per_page: int = 25
    total_entries: int = 0
    total_pages: int = 0
    fixture: bool = False


class ApolloEnrichmentRequest(BaseModel):
    apollo_id: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    organization_name: str | None = None
    domain: str | None = None
    linkedin_url: str | None = None

    @model_validator(mode="after")
    def ensure_match_fields(self) -> "ApolloEnrichmentRequest":
        has_name = bool(self.first_name and self.last_name)
        if not (self.apollo_id or self.linkedin_url or has_name):
            raise ValueError(
                "Enrichment icin Apollo ID, LinkedIn URL veya ad-soyad gerekli"
            )
        return self

    def to_apollo_payload(self) -> dict[str, Any]:
        # Personal e-mail addresses and phone numbers are intentionally never
        # revealed by this application, including if Apollo changes defaults.
        payload = {
            "id": self.apollo_id,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "organization_name": self.organization_name,
            "domain": self.domain,
            "linkedin_url": self.linkedin_url,
            "reveal_personal_emails": False,
            "reveal_phone_number": False,
        }
        return {key: value for key, value in payload.items() if value is not None}


class ApolloService:
    """Small, typed async client for the Apollo endpoints used by the app."""

    def __init__(
        self,
        settings: object,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self.api_key = str(_setting(settings, "apollo_api_key", default="") or "")
        configured_flag = _setting(settings, "is_apollo_configured", default=None)
        if configured_flag is False:
            self.api_key = ""
        self.base_url = str(
            _setting(settings, "apollo_base_url", default=DEFAULT_APOLLO_BASE_URL)
        ).rstrip("/")
        timeout = float(_setting(settings, "http_timeout_seconds", default=30.0))
        self._client = client or httpx.AsyncClient(timeout=timeout)
        self._owns_client = client is None
        fixture_path = _setting(settings, "apollo_fixture_path", default=None)
        self.fixture_path = Path(fixture_path) if fixture_path else None

    @property
    def fixture_mode(self) -> bool:
        return not bool(self.api_key)

    async def __aenter__(self) -> "ApolloService":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def health(self) -> bool:
        """Return whether live Apollo credentials are accepted.

        Fixture mode is healthy by definition because it does not depend on a
        remote service.
        """

        if self.fixture_mode:
            return True
        try:
            response = await self._client.get(
                f"{self.base_url}/auth/health", headers=self._headers()
            )
            return response.is_success
        except httpx.HTTPError:
            return False

    async def search_people(
        self, request: ApolloSearchRequest | Mapping[str, Any]
    ) -> ApolloSearchResult:
        search = (
            request
            if isinstance(request, ApolloSearchRequest)
            else ApolloSearchRequest.model_validate(request)
        )
        if self.fixture_mode:
            return self._search_fixture(search)

        payload = await self._post("mixed_people/api_search", search.to_apollo_payload())
        raw_people = payload.get("people") or payload.get("contacts") or []
        people = self._deduplicate(
            ApolloPerson.from_apollo(person)
            for person in raw_people
            if person.get("id") or person.get("person_id") or person.get("apollo_id")
        )
        pagination = payload.get("pagination") or {}
        total_entries = int(
            pagination.get("total_entries")
            or pagination.get("total_entries_int")
            or len(people)
        )
        total_pages = int(
            pagination.get("total_pages")
            or ((total_entries + search.per_page - 1) // search.per_page)
        )
        return ApolloSearchResult(
            people=people,
            page=int(pagination.get("page") or search.page),
            per_page=int(pagination.get("per_page") or search.per_page),
            total_entries=total_entries,
            total_pages=total_pages,
            fixture=False,
        )

    async def enrich_person(
        self, request: ApolloEnrichmentRequest | Mapping[str, Any]
    ) -> ApolloPerson | None:
        enrichment = (
            request
            if isinstance(request, ApolloEnrichmentRequest)
            else ApolloEnrichmentRequest.model_validate(request)
        )
        if self.fixture_mode:
            return self._enrich_fixture(enrichment)

        payload = await self._post("people/match", enrichment.to_apollo_payload())
        person = payload.get("person")
        if not person or not (
            person.get("id") or person.get("person_id") or person.get("apollo_id")
        ):
            return None
        normalized = ApolloPerson.from_apollo(person)
        # Apollo can return personal addresses in other product configurations;
        # only verified business addresses are accepted here when metadata is
        # available.
        if normalized.email and not self._is_business_email(person):
            normalized.email = None
        return normalized

    async def _post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        response: httpx.Response | None = None
        for attempt in range(4):
            response = await self._client.post(
                f"{self.base_url}/{path.lstrip('/')}",
                headers=self._headers(),
                json=dict(payload),
            )
            if response.status_code not in {429, 500, 502, 503, 504}:
                break
            if attempt < 3:
                retry_after = response.headers.get("Retry-After", "")
                try:
                    delay = min(max(float(retry_after), 0.25), 8.0)
                except ValueError:
                    delay = min(0.5 * (2**attempt), 8.0)
                await asyncio.sleep(delay)
        assert response is not None
        if response.status_code == 403:
            raise ApolloAccessError(
                "Apollo kişi arama erişimini reddetti. Ücretsiz Apollo hesaplarında "
                "People API Search için iş e-postasıyla kayıt ve hesap uygunluğu gerekir. "
                "Apollo hesabınızı/planınızı kontrol edip API anahtarını yenileyin."
            )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Apollo beklenmeyen bir yanit govdesi dondurdu")
        return data

    def _headers(self) -> dict[str, str]:
        return {"X-Api-Key": self.api_key, "Accept": "application/json"}

    def _fixture_people(self) -> list[ApolloPerson]:
        values: Sequence[Mapping[str, Any]]
        if self.fixture_path and self.fixture_path.is_file():
            loaded = json.loads(self.fixture_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                loaded = loaded.get("people", [])
            values = loaded if isinstance(loaded, list) else []
        else:
            values = _DEFAULT_FIXTURE_PEOPLE
        return [
            ApolloPerson.from_apollo(value)
            for value in values
            if value.get("id") or value.get("person_id") or value.get("apollo_id")
        ]

    def _search_fixture(self, request: ApolloSearchRequest) -> ApolloSearchResult:
        people = self._deduplicate(self._fixture_people())
        if request.keywords:
            keywords = [
                self._normalized(value)
                for value in request.keywords.split()
                if value.strip()
            ]
            people = [
                person
                for person in people
                if any(keyword in self._search_text(person) for keyword in keywords)
            ]
        if request.titles:
            titles = [self._normalized(value) for value in request.titles]
            people = [
                person
                for person in people
                if any(title in self._normalized(person.title) for title in titles)
            ]
        if request.locations:
            locations = [self._normalized(value) for value in request.locations]
            people = [
                person
                for person in people
                if any(
                    location
                    in self._normalized(
                        " ".join(filter(None, [person.city, person.state, person.country]))
                    )
                    for location in locations
                )
            ]
        if request.seniorities:
            seniorities = [self._normalized(value) for value in request.seniorities]
            people_with_seniority = [
                person
                for person in people
                if str(getattr(person, "seniority", "")).strip()
            ]
            # Some local fixture sets predate the seniority field.  They remain
            # usable offline; when the fixture provides seniority, live-API
            # semantics are applied.
            if people_with_seniority:
                people = [
                    person
                    for person in people_with_seniority
                    if self._normalized(str(getattr(person, "seniority", "")))
                    in seniorities
                ]
        if request.organization_domains:
            domains = {
                value.casefold().removeprefix("www.")
                for value in request.organization_domains
            }
            people = [
                person
                for person in people
                if str(person.organization_domain or "")
                .casefold()
                .removeprefix("www.")
                in domains
            ]
        total_entries = len(people)
        start = (request.page - 1) * request.per_page
        page_people = people[start : start + request.per_page]
        return ApolloSearchResult(
            people=page_people,
            page=request.page,
            per_page=request.per_page,
            total_entries=total_entries,
            total_pages=(total_entries + request.per_page - 1) // request.per_page,
            fixture=True,
        )

    def _enrich_fixture(self, request: ApolloEnrichmentRequest) -> ApolloPerson | None:
        for person in self._fixture_people():
            if request.apollo_id and person.id == request.apollo_id:
                return self._business_only(person)
            if request.linkedin_url and person.linkedin_url == request.linkedin_url:
                return self._business_only(person)
            if (
                request.first_name
                and request.last_name
                and person.first_name.casefold() == request.first_name.casefold()
                and person.last_name.casefold() == request.last_name.casefold()
            ):
                return self._business_only(person)
        return None

    @staticmethod
    def _business_only(person: ApolloPerson) -> ApolloPerson:
        if not person.email:
            return person
        domain = person.email.rsplit("@", 1)[-1].casefold()
        return (
            person.model_copy(update={"email": None})
            if domain in _PERSONAL_EMAIL_DOMAINS
            else person
        )

    @staticmethod
    def _deduplicate(people: Sequence[ApolloPerson] | Any) -> list[ApolloPerson]:
        result: list[ApolloPerson] = []
        seen: set[str] = set()
        for person in people:
            key = person.id or person.linkedin_url or person.email
            normalized = str(key).strip().casefold()
            if normalized and normalized not in seen:
                seen.add(normalized)
                result.append(person)
        return result

    @staticmethod
    def _search_text(person: ApolloPerson) -> str:
        return ApolloService._normalized(
            " ".join(
                filter(
                    None,
                    [
                        person.name,
                        person.title,
                        person.organization_name,
                        person.city,
                        person.state,
                        person.country,
                    ],
                )
            )
        )

    @staticmethod
    def _normalized(value: str) -> str:
        decomposed = unicodedata.normalize("NFKD", value.casefold()).replace("ı", "i")
        normalized = "".join(
            character
            for character in decomposed
            if not unicodedata.combining(character)
        )
        return normalized.replace("turkey", "turkiye")

    @staticmethod
    def _is_business_email(raw_person: Mapping[str, Any]) -> bool:
        if not raw_person.get("email"):
            return True
        domain = str(raw_person.get("email")).rsplit("@", 1)[-1].casefold()
        if domain in _PERSONAL_EMAIL_DOMAINS:
            return False
        status = str(raw_person.get("email_status") or "").casefold()
        if status in {"personal", "guessed_personal"}:
            return False
        emails = raw_person.get("email_sources") or raw_person.get("emails") or []
        matching = [
            item
            for item in emails
            if isinstance(item, Mapping)
            and str(item.get("email") or "").casefold()
            == str(raw_person.get("email") or "").casefold()
        ]
        return not matching or all(
            str(item.get("type") or item.get("email_type") or "work").casefold()
            not in {"personal", "home"}
            for item in matching
        )


_PERSONAL_EMAIL_DOMAINS = {
    "gmail.com",
    "hotmail.com",
    "icloud.com",
    "live.com",
    "outlook.com",
    "proton.me",
    "protonmail.com",
    "yahoo.com",
    "yandex.com",
}


_DEFAULT_FIXTURE_PEOPLE: list[dict[str, Any]] = [
    {
        "id": "fixture-ai-001",
        "first_name": "Deniz",
        "last_name": "Yilmaz",
        "name": "Deniz Yilmaz",
        "title": "AI ve Yapay Zeka Direktörü",
        "seniority": "director",
        "linkedin_url": "https://www.linkedin.com/in/fixture-deniz-yilmaz",
        "email": "deniz.yilmaz@example.org",
        "city": "İstanbul",
        "country": "Turkey",
        "organization_name": "Örnek Teknoloji",
        "organization_domain": "example.org",
        "email_status": "verified",
    },
    {
        "id": "fixture-health-001",
        "first_name": "Ece",
        "last_name": "Kaya",
        "name": "Ece Kaya",
        "title": "Dijital Sağlık Lideri",
        "seniority": "head",
        "linkedin_url": "https://www.linkedin.com/in/fixture-ece-kaya",
        "email": "ece.kaya@example.com",
        "city": "İstanbul",
        "country": "Turkey",
        "organization_name": "Örnek Sağlık",
        "organization_domain": "example.com",
        "email_status": "verified",
    },
]


__all__ = [
    "ApolloEnrichmentRequest",
    "ApolloPerson",
    "ApolloSearchRequest",
    "ApolloSearchResult",
    "ApolloService",
]
