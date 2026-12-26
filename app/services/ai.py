"""Structured Google Cloud Model Garden operations for the outreach workflow."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Iterable, Mapping
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

import httpx
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.models import AgentSearchPlan
from app.rag import LocalRagStore
from app.text import fold


T = TypeVar("T", bound=BaseModel)

logger = logging.getLogger(__name__)

_PROVIDERS = {"gemini_api", "vertex_model_garden", "zai_api", "openrouter"}
# A failed route is skipped for this long so every request does not wait for
# the same dead provider to time out again.
ROUTE_COOLDOWN_SECONDS = 300.0


def _setting(settings: object, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(settings, Mapping) and name in settings:
            return settings[name]
        value = getattr(settings, name, None)
        if value is not None:
            return value
    return default


def parse_fallback_routes(value: str | Iterable[str] | None) -> list[tuple[str, str]]:
    """Parse ``provider[:model]`` entries; the model may itself contain ':'."""
    items = value.split(",") if isinstance(value, str) else list(value or [])
    routes: list[tuple[str, str]] = []
    for item in items:
        entry = str(item).strip()
        if not entry:
            continue
        provider, _, model = entry.partition(":")
        provider = provider.strip().casefold()
        if provider not in _PROVIDERS:
            logger.warning("AI_FALLBACKS içinde bilinmeyen sağlayıcı atlandı: %s", entry)
            continue
        routes.append((provider, model.strip()))
    return routes


class _RouteSettings:
    """Settings view that points one backup route at its own provider/model."""

    def __init__(self, base: object, provider: str, model: str) -> None:
        self._base = base
        self._provider = provider
        self._model = model

    def __getattr__(self, name: str) -> Any:
        if name == "ai_provider":
            return self._provider
        if name in {"ai_fallbacks", "is_ai_configured"}:
            return None
        if self._model and name in {
            "writing_model",
            "classification_model",
            "openrouter_model",
        }:
            return self._model
        return _setting(self._base, name)


def _plain(value: BaseModel | Mapping[str, Any]) -> dict[str, Any]:
    return value.model_dump(mode="json") if isinstance(value, BaseModel) else dict(value)


class ReplyDisposition(StrEnum):
    POSITIVE = "OLUMLU"
    NEGATIVE = "OLUMSUZ"
    UNCERTAIN = "BELIRSIZ"


class CandidateScore(BaseModel):
    score: int = Field(ge=0, le=100)
    field: str
    rationale: str
    suitable: bool


class DraftMessage(BaseModel):
    subject: str
    body: str
    channel: str = Field(pattern="^(EMAIL|LINKEDIN)$")
    personalization_notes: list[str] = Field(default_factory=list)


class QualityReview(BaseModel):
    approved: bool
    corrected_subject: str | None = None
    corrected_body: str | None = None
    issues: list[str] = Field(default_factory=list)
    risk_level: str = Field(pattern="^(LOW|MEDIUM|HIGH)$")


class ReplyClassification(BaseModel):
    disposition: ReplyDisposition
    confidence: float = Field(ge=0, le=1)
    rationale: str
    is_auto_reply: bool = False
    is_bounce: bool = False
    is_opt_out: bool = False
    needs_manual_review: bool = False


class AIService:
    """AI facade with Z.AI, Gemini API and Vertex Model Garden support.

    Gemini API authenticates with ``GEMINI_API_KEY``; Vertex authenticates with
    Google Application Default Credentials. Both providers return JSON constrained
    by a schema, and every response is validated locally with Pydantic.
    """

    def __init__(self, settings: object, *, client: Any | None = None) -> None:
        self._settings = settings
        # API processes can rotate a key by updating .env. Unit tests and callers
        # with an explicitly supplied Settings instance remain deterministic.
        self._hot_reload = settings is get_settings()
        self._env_mtime_ns = self._env_mtime()
        self.provider = str(
            _setting(settings, "ai_provider", default="vertex_model_garden")
        ).strip().casefold()
        self.gemini_api_key = str(
            _setting(settings, "gemini_api_key", default="") or ""
        )
        self.zai_api_key = str(_setting(settings, "zai_api_key", default="") or "")
        self.zai_base_url = str(
            _setting(settings, "zai_base_url", default="https://api.z.ai/api/paas/v4")
            or "https://api.z.ai/api/paas/v4"
        ).rstrip("/")
        self.zai_reasoning_effort = str(
            _setting(settings, "zai_reasoning_effort", default="high") or "high"
        )
        self.openrouter_api_key = str(
            _setting(settings, "openrouter_api_key", default="") or ""
        )
        self.openrouter_base_url = str(
            _setting(
                settings,
                "openrouter_base_url",
                default="https://openrouter.ai/api/v1",
            )
            or "https://openrouter.ai/api/v1"
        ).rstrip("/")
        self.openrouter_model = str(
            _setting(settings, "openrouter_model", default="openrouter/free")
            or "openrouter/free"
        )
        self.project_id = str(_setting(settings, "google_cloud_project", default="") or "")
        self.location = str(
            _setting(settings, "google_cloud_location", default="global") or "global"
        )
        configured_flag = _setting(settings, "is_ai_configured", default=None)
        self.writing_model = str(
            _setting(
                settings,
                "writing_model",
                default="zai-org/glm-5.2-maas",
            )
        )
        self.classification_model = str(
            _setting(
                settings,
                "classification_model",
                default="zai-org/glm-5.2-maas",
            )
        )
        if self.provider == "openrouter":
            self.writing_model = self.openrouter_model
            self.classification_model = self.openrouter_model
        self.max_output_tokens = int(
            _setting(settings, "ai_max_output_tokens", default=4096)
        )
        self._root_client: Any | None = None
        self._client = client
        self._zai_client: httpx.AsyncClient | None = None
        if self._client is None and configured_flag is not False:
            try:
                if self.provider == "zai_api" and self.zai_api_key:
                    self._zai_client = httpx.AsyncClient(
                        base_url=f"{self.zai_base_url}/",
                        headers={
                            "Authorization": f"Bearer {self.zai_api_key}",
                            "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
                        },
                        timeout=httpx.Timeout(120.0, connect=10.0),
                    )
                elif self.provider == "openrouter" and self.openrouter_api_key:
                    self._zai_client = httpx.AsyncClient(
                        base_url=f"{self.openrouter_base_url}/",
                        headers={
                            "Authorization": f"Bearer {self.openrouter_api_key}",
                            "HTTP-Referer": "https://localhost",
                            "X-OpenRouter-Title": "AI Summit Speaker Management",
                        },
                        timeout=httpx.Timeout(120.0, connect=10.0),
                    )
                elif self.provider == "gemini_api" and self.gemini_api_key:
                    self._root_client = genai.Client(api_key=self.gemini_api_key)
                elif self.provider == "vertex_model_garden" and self.project_id:
                    self._root_client = genai.Client(
                        vertexai=True,
                        project=self.project_id,
                        location=self.location,
                    )
                if self._root_client is not None:
                    self._client = self._root_client.aio
            except Exception:
                # Missing/invalid credentials must not prevent the API from starting.
                # The deterministic fallback remains available until credentials work.
                self._client = None
        self._owns_client = client is None and self._client is not None
        self.route_name = f"{self.provider}:{self.writing_model}"
        self._down_until = 0.0
        self.fallbacks: list[AIService] = []
        if client is None:
            for provider, model in parse_fallback_routes(
                _setting(settings, "ai_fallbacks", default=None)
            ):
                backup = AIService(_RouteSettings(settings, provider, model))
                if backup.route_configured:
                    self.fallbacks.append(backup)
                else:
                    logger.warning(
                        "AI yedek rotası atlandı (anahtar/proje eksik): %s",
                        backup.route_name,
                    )

    @staticmethod
    def _env_mtime() -> int | None:
        try:
            return Path(".env").stat().st_mtime_ns
        except FileNotFoundError:
            return None

    async def _reload_if_key_rotated(self) -> None:
        """Replace only this adapter when .env changes; requests never need a restart."""
        if not self._hot_reload:
            return
        current_mtime = self._env_mtime()
        if current_mtime == self._env_mtime_ns:
            return
        await self.aclose()
        replacement = AIService(Settings())
        replacement._hot_reload = True
        replacement._env_mtime_ns = current_mtime
        self.__dict__.update(replacement.__dict__)

    def _knowledge_context(self, query: str) -> list[dict[str, object]]:
        path = _setting(self._settings, "rag_db_path", default=None)
        if not path:
            return []
        try:
            return [
                {"title": hit.title, "content": hit.content, "score": hit.score}
                for hit in LocalRagStore(Path(path)).search(query, 3)
            ]
        except Exception:
            return []

    @property
    def route_configured(self) -> bool:
        """Whether this route itself (not its backups) has a usable client."""
        return self._client is not None or self._zai_client is not None

    @property
    def configured(self) -> bool:
        return self.route_configured or any(b.route_configured for b in self.fallbacks)

    @property
    def route_names(self) -> list[str]:
        return [route.route_name for route in (self, *self.fallbacks) if route.route_configured]

    async def __aenter__(self) -> "AIService":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        for backup in self.fallbacks:
            await backup.aclose()
        if self._zai_client is not None:
            await self._zai_client.aclose()
        if self._owns_client and self._client is not None:
            await self._client.aclose()
        if self._owns_client and self._root_client is not None:
            self._root_client.close()

    async def health(self) -> bool:
        """True when the primary route or any backup route answers."""
        await self._reload_if_key_rotated()
        for route in (self, *self.fallbacks):
            if route.route_configured and await route._route_health():
                return True
        return False

    async def _route_health(self) -> bool:
        if self._zai_client is not None:
            try:
                if self.provider == "openrouter":
                    # Validate credentials without consuming a generation or
                    # spending the free model's request-rate allowance.
                    response = await self._zai_client.get("key")
                    response.raise_for_status()
                    return True
                await self._zai_completion(
                    model=self.classification_model,
                    instructions="Yalnızca geçerli JSON döndür.",
                    payload={"health": True},
                    schema={
                        "type": "object",
                        "properties": {"ok": {"type": "boolean"}},
                        "required": ["ok"],
                    },
                    # Reasoning-capable OpenRouter models can spend the first
                    # tokens internally before emitting the tiny JSON payload.
                    max_tokens=256 if self.provider == "openrouter" else 32,
                )
                return True
            except Exception:
                return False
        if self._client is None:
            return False
        try:
            await self._client.models.count_tokens(
                model=self.classification_model,
                contents="health check",
            )
            return True
        except Exception:
            return False

    async def score_candidate(
        self,
        candidate: BaseModel | Mapping[str, Any],
        campaign: BaseModel | Mapping[str, Any],
    ) -> CandidateScore:
        await self._reload_if_key_rotated()
        candidate_data, campaign_data = _plain(candidate), _plain(campaign)
        fallback = self._fallback_score(candidate_data, campaign_data)
        if not self.configured:
            return fallback
        result = await self._parse(
            role="classification",
            schema=CandidateScore,
            instructions=(
                "Bir AI Summit konusmaci secim uzmani gibi davran. Yalnizca verilen "
                "aday ve kampanya bilgilerini kullan; bilgi uydurma. 0-100 arasi "
                "uygunluk puani, kisa Turkce gerekce ve uygunluk karari ver. Alan "
                "degeri kampanyadaki target_areas listesinden birebir biri olmali; "
                "liste bossa Genel kullan."
            ),
            payload={"aday": candidate_data, "kampanya": campaign_data},
            fallback=fallback,
        )
        targets = campaign_data.get("target_areas") or []
        if isinstance(targets, str):
            targets = [item.strip() for item in targets.split(",") if item.strip()]
        canonical = {
            str(item).strip().casefold(): str(item).strip()
            for item in targets
            if str(item).strip()
        }
        if canonical:
            result.field = canonical.get(result.field.strip().casefold(), fallback.field)
        else:
            result.field = "Genel"
        return result

    async def plan_agent_command(self, command: str) -> AgentSearchPlan:
        await self._reload_if_key_rotated()
        normalized = command.strip()
        fallback = AgentSearchPlan(
            objective=normalized,
            campaign_name="Sağlık Konuşmacı Araştırması",
            target_names=[],
            target_areas=["Sağlıkta Yapay Zeka"],
            target_titles=[
                "Chief Medical Officer",
                "Healthcare Director",
                "Professor",
                "Digital Health Director",
            ],
            target_locations=["Turkey"],
            seniorities=["c_suite", "vp", "head", "director"],
            max_results=20,
            minimum_fit_score=0,
            explanation="Komut, sağlık alanındaki karar verici ve uzman konuşmacıları bulacak şekilde planlandı.",
        )
        if not self.configured:
            return self._apply_explicit_command_constraints(fallback, normalized)
        plan = await self._parse(
            role="classification",
            schema=AgentSearchPlan,
            instructions=(
                "Kullanıcının Türkçe doğal dil komutunu Apollo konuşmacı arama planına dönüştür. "
                "Yalnızca aday keşfi planla; mesaj gönderme veya kullanıcı onayı gerektiren işlemleri "
                "çalıştırma. target_titles Apollo'da aranabilecek İngilizce meslek unvanları, "
                "target_names kullanıcı belirli bir kişinin adını verdiyse yalnızca tam kişi adlarını, "
                "aksi halde boş liste içermeli. İsim aramasında kullanıcı konum belirtmediyse "
                "target_locations boş olmalı. "
                "target_locations ülke veya şehir adları, seniorities ise yalnız c_suite, vp, head, "
                "director, manager, senior değerlerinden oluşmalı. Kullanıcının belirttiği şehir, aday "
                "sayısı ve minimum uyum yüzdesini aynen koru; sayı vermediyse 20, eşik vermediyse 0 seç. "
                "Sağlık komutlarında klinik, dijital sağlık, medikal teknoloji ve sağlıkta yapay zeka "
                "alanlarını uygun biçimde kapsa. Kısa bir Türkçe açıklama ekle."
            ),
            payload={"kullanici_komutu": normalized},
            fallback=fallback,
        )
        return self._apply_explicit_command_constraints(plan, normalized)

    @staticmethod
    def _apply_explicit_command_constraints(
        plan: AgentSearchPlan, command: str
    ) -> AgentSearchPlan:
        """Make explicit numeric/location constraints deterministic, not probabilistic."""

        text = fold(command)
        updates: dict[str, Any] = {}
        target_names = list(plan.target_names)
        if not target_names:
            name_patterns = (
                r"^\s*([A-Za-zÇĞİÖŞÜçğıöşü.-]+(?:\s+[A-Za-zÇĞİÖŞÜçğıöşü.-]+){1,3})['’](?:i|ı|u|ü|yi|yı|yu|yü)\s+(?:linkedin(?:['’]?(?:den|dan))?\s+)?bul\b",
                r"^\s*([A-Za-zÇĞİÖŞÜçğıöşü.-]+(?:\s+[A-Za-zÇĞİÖŞÜçğıöşü.-]+){1,3})\s+kişisini\s+(?:linkedin(?:['’]?(?:den|dan))?\s+)?bul\b",
                r"^\s*([A-Za-zÇĞİÖŞÜçğıöşü.-]+(?:\s+[A-Za-zÇĞİÖŞÜçğıöşü.-]+){1,3})\s+(?:isimli|adlı)\s+(?:kişiyi|konuşmacıyı)\s+bul\b",
            )
            for pattern in name_patterns:
                match = re.search(pattern, command, flags=re.IGNORECASE)
                if match:
                    target_names = [match.group(1).strip()]
                    updates["target_names"] = target_names
                    break
        count = re.search(
            r"(?<!\d)(\d{1,3})\s*(?:adet\s*)?(?:konuşmacı|konusmaci|aday|kişi|kisi)",
            text,
        )
        if count:
            updates["max_results"] = min(max(int(count.group(1)), 1), 100)
        elif target_names:
            updates["max_results"] = len(target_names)
        threshold = re.search(r"(?:yüzde|yuzde|%)\s*(\d{1,3})", text)
        if not threshold:
            threshold = re.search(r"(\d{1,3})\s*%", text)
        if threshold:
            updates["minimum_fit_score"] = min(int(threshold.group(1)), 100)

        locations = {
            "istanbul": "Istanbul",
            "ankara": "Ankara",
            "izmir": "Izmir",
            "bursa": "Bursa",
            "antalya": "Antalya",
            "türkiye": "Turkey",
            "turkiye": "Turkey",
            "turkey": "Turkey",
        }
        explicit_location = False
        for token, canonical in locations.items():
            if re.search(rf"\b{re.escape(token)}", text):
                updates["target_locations"] = [canonical]
                explicit_location = True
                break
        if target_names and not explicit_location:
            updates["target_locations"] = []

        mentions_ai = "yapay zeka" in text or "yapay zekâ" in text or " ai " in f" {text} "
        mentions_health = any(
            token in text
            for token in ("sağlık", "saglik", "medikal", "medical", "klinik", "clinical")
        )
        if mentions_ai and not mentions_health:
            updates.update(
                campaign_name="Yapay Zeka Konuşmacı Araştırması",
                target_areas=["Artificial Intelligence"],
                target_titles=[
                    "AI Engineer",
                    "AI Researcher",
                    "Head of AI",
                    "Chief Technology Officer",
                    "Professor",
                ],
                explanation=(
                    "Komut, yapay zeka alanındaki konuşmacı adaylarını belirtilen "
                    "konum, sayı ve uyum koşullarıyla bulacak şekilde planlandı."
                ),
            )
        domain_profiles = (
            (
                ("finans", "finance", "fintech", "bankacılık", "bankacilik"),
                "Finans Konuşmacı Araştırması",
                ["Finance", "FinTech"],
                [
                    "Chief Financial Officer",
                    "Finance Director",
                    "FinTech Founder",
                    "Economist",
                    "Professor",
                ],
                "finans ve finansal teknolojiler",
            ),
            (
                ("eğitim", "egitim", "education", "edtech"),
                "Eğitim Konuşmacı Araştırması",
                ["Education", "EdTech"],
                ["Education Director", "EdTech Founder", "Professor", "Researcher"],
                "eğitim ve eğitim teknolojileri",
            ),
            (
                ("teknoloji", "technology", "software", "yazılım", "yazilim"),
                "Teknoloji Konuşmacı Araştırması",
                ["Technology"],
                ["Chief Technology Officer", "Technology Director", "Founder", "Engineer"],
                "teknoloji",
            ),
        )
        if not target_names and not mentions_health and not mentions_ai:
            for tokens, campaign_name, areas, titles, label in domain_profiles:
                if any(token in text for token in tokens):
                    updates.update(
                        campaign_name=campaign_name,
                        target_areas=areas,
                        target_titles=titles,
                        explanation=(
                            f"Komut, {label} alanındaki konuşmacı adaylarını belirtilen "
                            "konum, sayı ve uyum koşullarıyla bulacak şekilde planlandı."
                        ),
                    )
                    break
        return plan.model_copy(update=updates)

    async def generate_draft(
        self,
        candidate: BaseModel | Mapping[str, Any],
        campaign: BaseModel | Mapping[str, Any],
        *,
        channel: str = "EMAIL",
        message_type: str = "ILK_DAVET",
    ) -> DraftMessage:
        await self._reload_if_key_rotated()
        channel = str(getattr(channel, "value", channel)).upper()
        if channel in {"E-POSTA", "EPOSTA", "MAIL"}:
            channel = "EMAIL"
        if channel not in {"EMAIL", "LINKEDIN"}:
            raise ValueError("channel EMAIL veya LINKEDIN olmali")
        candidate_data, campaign_data = _plain(candidate), _plain(campaign)
        fallback = self._fallback_draft(
            candidate_data, campaign_data, channel=channel, message_type=message_type
        )
        if not self.configured:
            return fallback
        return await self._parse(
            role="writing",
            schema=DraftMessage,
            instructions=(
                "Turkce profesyonel konusmaci daveti yaz. Yalnizca girdideki gercekleri "
                "kullan, basari veya tanisiklik uydurma. Ton kisa, saygili ve kisisel "
                "olsun. Kanal EMAIL ise konu ekle; LINKEDIN ise kisa tut. Cagri, etkinlik "
                "detaylarini gorusmek icin yanit istemeli. guvenilir_bilgi_kaynagi alaninda "
                "kaynak varsa yalnizca ilgili bilgiyi kullan, kaynak disina cikma."
            ),
            payload={
                "aday": candidate_data,
                "kampanya": campaign_data,
                "guvenilir_bilgi_kaynagi": self._knowledge_context(
                    f"{candidate_data.get('organization', '')} {campaign_data.get('name', '')} {campaign_data.get('description', '')}"
                ),
                "kanal": channel,
                "mesaj_turu": message_type,
            },
            fallback=fallback,
        )

    async def review_draft(
        self,
        draft: DraftMessage | Mapping[str, Any],
        candidate: BaseModel | Mapping[str, Any],
        campaign: BaseModel | Mapping[str, Any],
    ) -> QualityReview:
        await self._reload_if_key_rotated()
        draft_data = _plain(draft)
        candidate_data, campaign_data = _plain(candidate), _plain(campaign)
        fallback = self._fallback_review(draft_data)
        if not self.configured:
            return fallback
        return await self._parse(
            role="writing",
            schema=QualityReview,
            instructions=(
                "Konusmaci davetini kalite ve guvenlik acisindan denetle. Verilmeyen "
                "basari, unvan, iliski veya etkinlik detayi iddialarini; baskici dili, "
                "tekrari ve spam riskini isaretle. guvenilir_bilgi_kaynagi alanini "
                "doğrulanabilir bağlam olarak kullan. Sorun varsa duzeltilmis Turkce konu "
                "ve govde ver."
            ),
            payload={
                "taslak": draft_data,
                "aday": candidate_data,
                "kampanya": campaign_data,
                "guvenilir_bilgi_kaynagi": self._knowledge_context(
                    f"{candidate_data.get('organization', '')} {campaign_data.get('name', '')}"
                ),
            },
            fallback=fallback,
        )

    async def classify_reply(
        self,
        reply_text: str,
        *,
        subject: str = "",
    ) -> ReplyClassification:
        await self._reload_if_key_rotated()
        fallback = self._fallback_reply(reply_text, subject=subject)
        if not self.configured:
            return fallback
        return await self._parse(
            role="classification",
            schema=ReplyClassification,
            instructions=(
                "AI Summit konusmaci davetine gelen Turkce veya Ingilizce yaniti "
                "siniflandir. Acik kabul/ilgi OLUMLU; acik ret, katilamama veya opt-out "
                "OLUMSUZ; otomatik yanit, teslimat hatasi ya da belirsiz metin BELIRSIZ. "
                "Belirsiz veya guveni 0.85 altinda olan her sonuc manuel inceleme ister."
            ),
            payload={"konu": subject, "yanit": reply_text},
            fallback=fallback,
        )

    async def _parse(
        self,
        *,
        role: str,
        schema: type[T],
        instructions: str,
        payload: Mapping[str, Any],
        fallback: T,
    ) -> T:
        """Try the primary route, then each backup in order.

        A route that fails (HTTP error, timeout, removed model or invalid JSON)
        is skipped for ROUTE_COOLDOWN_SECONDS. Only when every route fails does
        the caller get the conservative local result, so Celery jobs stay
        recoverable during provider outages.
        """
        routes = [route for route in (self, *self.fallbacks) if route.route_configured]
        now = time.monotonic()
        # If every route is cooling down, try them all rather than give up.
        candidates = [route for route in routes if route._down_until <= now] or routes
        for route in candidates:
            try:
                result = await route._parse_once(
                    role=role, schema=schema, instructions=instructions, payload=payload
                )
            except Exception as exc:
                route._down_until = time.monotonic() + ROUTE_COOLDOWN_SECONDS
                logger.warning(
                    "AI rotası başarısız: %s (%s); sıradaki deneniyor",
                    route.route_name,
                    type(exc).__name__,
                )
                continue
            route._down_until = 0.0
            if route is not self:
                logger.warning("AI yedek rota kullanıldı: %s", route.route_name)
            return result
        logger.error(
            "Tüm AI rotaları başarısız (%s); güvenli yerel şablon kullanıldı",
            ", ".join(route.route_name for route in candidates) or "yok",
        )
        return fallback

    async def _parse_once(
        self,
        *,
        role: str,
        schema: type[T],
        instructions: str,
        payload: Mapping[str, Any],
    ) -> T:
        model = self.writing_model if role == "writing" else self.classification_model
        if self._zai_client is not None:
            content = await self._zai_completion(
                model=model,
                instructions=instructions,
                payload=payload,
                schema=schema.model_json_schema(),
                max_tokens=self.max_output_tokens,
            )
            return schema.model_validate_json(content)
        if self._client is None:
            raise RuntimeError(f"AI rotası yapılandırılmamış: {self.route_name}")
        response = await self._client.models.generate_content(
            model=model,
            contents=json.dumps(payload, ensure_ascii=False, default=str),
            config=types.GenerateContentConfig(
                system_instruction=instructions,
                max_output_tokens=self.max_output_tokens,
                response_mime_type="application/json",
                response_json_schema=schema.model_json_schema(),
            ),
        )
        return schema.model_validate_json(response.text)

    async def _zai_completion(
        self,
        *,
        model: str,
        instructions: str,
        payload: Mapping[str, Any],
        schema: Mapping[str, Any],
        max_tokens: int,
    ) -> str:
        if self._zai_client is None:
            raise RuntimeError("Z.AI istemcisi yapılandırılmamış")
        system_message = (
            f"{instructions}\n\nYalnızca geçerli bir JSON nesnesi döndür. "
            "Yanıt açıklama veya Markdown kod bloğu içermemeli ve şu JSON Schema'ya "
            f"uymalıdır:\n{json.dumps(schema, ensure_ascii=False)}"
        )
        request_data: dict[str, Any] = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_message},
                    {
                        "role": "user",
                        "content": json.dumps(payload, ensure_ascii=False, default=str),
                    },
                ],
                "max_tokens": max_tokens,
                "stream": False,
            }
        if self.provider == "zai_api":
            request_data["response_format"] = {"type": "json_object"}
            request_data["thinking"] = {"type": "enabled"}
            request_data["reasoning_effort"] = self.zai_reasoning_effort
        response: httpx.Response | None = None
        for attempt in range(3):
            response = await self._zai_client.post(
                "chat/completions", json=request_data
            )
            if response.status_code != 429:
                break
            if attempt < 2:
                retry_after = response.headers.get("Retry-After", "")
                try:
                    delay = min(max(float(retry_after), 1.0), 8.0)
                except ValueError:
                    delay = float(2**attempt)
                await asyncio.sleep(delay)
        assert response is not None
        response.raise_for_status()
        data = response.json()
        return str(data["choices"][0]["message"]["content"])

    @staticmethod
    def _fallback_score(
        candidate: Mapping[str, Any], campaign: Mapping[str, Any]
    ) -> CandidateScore:
        candidate_text = fold(" ".join(str(value) for value in candidate.values()))
        targets = (
            campaign.get("target_fields")
            or campaign.get("target_areas")
            or campaign.get("hedef_alanlar")
            or []
        )
        if isinstance(targets, str):
            targets = [part.strip() for part in targets.split(",") if part.strip()]
        matched = [str(target) for target in targets if fold(str(target)) in candidate_text]
        title = str(candidate.get("title") or candidate.get("unvan") or "")
        senior_terms = ("chief", "head", "director", "direktör", "prof", "founder", "kurucu")
        score = 35 + (35 if matched else 0) + (15 if any(x in fold(title) for x in senior_terms) else 0)
        score = min(score, 100)
        field = matched[0] if matched else (str(targets[0]) if targets else "Genel")
        return CandidateScore(
            score=score,
            field=field,
            rationale=(
                "Aday bilgileri hedef alanla eşleşiyor; insan değerlendirmesi önerilir."
                if matched
                else "Hedef alanla açık eşleşme bulunamadı; manuel inceleme gerekir."
            ),
            suitable=score >= 60,
        )

    @staticmethod
    def _fallback_draft(
        candidate: Mapping[str, Any],
        campaign: Mapping[str, Any],
        *,
        channel: str,
        message_type: str,
    ) -> DraftMessage:
        name = str(
            candidate.get("name")
            or candidate.get("ad_soyad")
            or " ".join(
                filter(
                    None,
                    [
                        str(candidate.get("first_name") or candidate.get("ad") or ""),
                        str(candidate.get("last_name") or candidate.get("soyad") or ""),
                    ],
                )
            )
            or "Sayın Yetkili"
        ).strip()
        summit = str(campaign.get("name") or campaign.get("summit_name") or "AI Summit 3")
        date = str(
            campaign.get("event_date") or campaign.get("date") or campaign.get("tarih") or ""
        )
        location = str(campaign.get("location") or campaign.get("yer") or "")
        signature = str(campaign.get("signature") or campaign.get("imza") or "AI Summit ekibi")
        detail = " ".join(part for part in (date, location) if part).strip()
        normalized_message_type = (
            str(getattr(message_type, "value", message_type))
            .upper()
            .replace("İ", "I")
            .replace(" ", "_")
        )
        follow_up = normalized_message_type not in {"ILK_DAVET", "INITIAL"}
        opening = (
            f"Merhaba {name}, önceki {summit} davetimizi nazikçe hatırlatmak istedik."
            if follow_up
            else f"Merhaba {name}, sizi {summit} etkinliğimize konuşmacı olarak davet etmek istiyoruz."
        )
        body = (
            f"{opening}\n\n"
            + (f"Etkinlik bilgisi: {detail}.\n\n" if detail else "")
            + "Uygun olursanız ayrıntıları paylaşmak için sizinle görüşmekten memnuniyet duyarız.\n\n"
            + f"Saygılarımızla,\n{signature}"
        )
        return DraftMessage(
            subject=f"{summit} konuşmacı daveti" if channel == "EMAIL" else "",
            body=body,
            channel=channel,
            personalization_notes=["Güvenli şablon kullanıldı; göndermeden önce insan onayı gerekir."],
        )

    @staticmethod
    def _fallback_review(draft: Mapping[str, Any]) -> QualityReview:
        subject, body = str(draft.get("subject") or ""), str(draft.get("body") or "")
        issues: list[str] = []
        if not body.strip():
            issues.append("Mesaj gövdesi boş.")
        if len(body) > 3000:
            issues.append("Mesaj gereksiz uzun.")
        if not re.search(r"yanıt|yanit|görüş|gorus|uygun", body, flags=re.IGNORECASE):
            issues.append("Açık bir sonraki adım bulunmuyor.")
        return QualityReview(
            approved=not issues,
            corrected_subject=subject or None,
            corrected_body=body or None,
            issues=issues,
            risk_level="LOW" if not issues else "MEDIUM",
        )

    @staticmethod
    def _fallback_reply(reply_text: str, *, subject: str = "") -> ReplyClassification:
        text = fold(f"{subject}\n{reply_text}")
        auto_terms = (
            "automatic reply",
            "otomatik yanit",
            "otomatik yanıt",
            "out of office",
            "ofis disinda",
            "ofis dışında",
        )
        bounce_terms = (
            "undeliverable",
            "delivery failed",
            "teslim edilemedi",
            "mailbox unavailable",
        )
        opt_out_terms = (
            "unsubscribe",
            "listeden cik",
            "listeden çık",
            "iletisim kurmayin",
            "iletişim kurmayın",
            "do not contact",
        )
        negative_terms = (
            "katilamayacagim",
            "katılamayacağım",
            "katilamiyorum",
            "katılamıyorum",
            "malesef",
            "maalesef",
            "uygun degilim",
            "uygun değilim",
            "tesekkurler ama",
            "teşekkürler ama",
            "not interested",
            "cannot attend",
            "decline",
        )
        positive_terms = (
            "memnuniyetle",
            "katilmak isterim",
            "katılmak isterim",
            "olumlu",
            "ilgileniyorum",
            "uygunum",
            "happy to",
            "would be glad",
            "interested",
            "accept",
        )
        is_auto = any(term in text for term in auto_terms)
        is_bounce = any(term in text for term in bounce_terms)
        is_opt_out = any(term in text for term in opt_out_terms)
        if is_opt_out:
            return ReplyClassification(
                disposition=ReplyDisposition.NEGATIVE,
                confidence=0.99,
                rationale="Açık iletişimden çıkma talebi algılandı.",
                is_opt_out=True,
            )
        if is_auto or is_bounce:
            return ReplyClassification(
                disposition=ReplyDisposition.UNCERTAIN,
                confidence=0.99,
                rationale="Otomatik yanıt veya teslimat hatası algılandı.",
                is_auto_reply=is_auto,
                is_bounce=is_bounce,
                needs_manual_review=True,
            )
        negative = any(term in text for term in negative_terms)
        positive = any(term in text for term in positive_terms)
        if negative != positive:
            disposition = ReplyDisposition.NEGATIVE if negative else ReplyDisposition.POSITIVE
            return ReplyClassification(
                disposition=disposition,
                confidence=0.9,
                rationale="Açık kabul veya ret ifadesi algılandı.",
            )
        return ReplyClassification(
            disposition=ReplyDisposition.UNCERTAIN,
            confidence=0.4,
            rationale="Kesin kabul veya ret ifadesi bulunamadı.",
            needs_manual_review=True,
        )


__all__ = [
    "AIService",
    "CandidateScore",
    "DraftMessage",
    "QualityReview",
    "ReplyClassification",
    "ReplyDisposition",
]
