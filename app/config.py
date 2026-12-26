from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


# Example values shipped in .env.example and the code defaults. They are public,
# so production must refuse to sign OAuth state or accept webhooks with them.
PLACEHOLDER_SECRETS = {
    "",
    "change-me-to-a-long-random-secret",
    "replace-with-a-long-random-secret",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "AI Summit 3 Konuşmacı Yönetimi"
    app_env: str = "development"
    api_prefix: str = "/api"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"]
    )

    data_dir: Path = Path("data")
    excel_path: Path = Path("data/aisummit_konusmacilar.xlsx")
    checkpoint_db_path: Path = Path("data/langgraph.sqlite3")
    rag_db_path: Path = Path("data/rag.sqlite3")
    apollo_fixture_path: Path = Path("fixtures/apollo_people.json")
    redis_url: str = "redis://localhost:6379/0"

    ai_provider: Literal["gemini_api", "vertex_model_garden", "zai_api", "openrouter"] = "vertex_model_garden"
    gemini_api_key: str = ""
    zai_api_key: str = ""
    zai_base_url: str = "https://api.z.ai/api/paas/v4"
    zai_reasoning_effort: Literal["low", "high", "max"] = "high"
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "openrouter/free"
    google_cloud_project: str = ""
    google_cloud_location: str = "global"
    google_application_credentials: str = ""
    writing_model: str = "zai-org/glm-5.2-maas"
    classification_model: str = "zai-org/glm-5.2-maas"
    ai_max_output_tokens: int = Field(default=4096, ge=256, le=64000)
    # Ordered backup routes tried when the primary provider fails, e.g.
    # "openrouter:meta-llama/llama-3.3-70b-instruct:free,gemini_api:gemini-2.5-flash".
    ai_fallbacks: Annotated[list[str], NoDecode] = Field(default_factory=list)

    email_provider: Literal["outlook", "gmail"] = "outlook"
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_redirect_uri: str = ""
    gmail_client_state: str = ""
    gmail_token_cache_path: Path = Path("data/gmail_oauth_tokens.json")

    apollo_api_key: str = ""
    apollo_base_url: str = "https://api.apollo.io/api/v1"

    # Second e-mail source when Apollo has none; empty key disables it.
    hunter_api_key: str = ""
    hunter_base_url: str = "https://api.hunter.io/v2"
    hunter_min_score: int = Field(default=90, ge=0, le=100)
    # Shortlisting a candidate finds their e-mail and writes the first draft.
    auto_outreach_on_shortlist: bool = True
    # Outreach is e-mail only unless explicitly re-enabled.
    linkedin_enabled: bool = False

    microsoft_tenant_id: str = ""
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    microsoft_auth_mode: Literal["delegated", "application"] = "delegated"
    microsoft_mailbox: str = "me"
    microsoft_client_state: str = "change-me-to-a-long-random-secret"
    microsoft_graph_base_url: str = "https://graph.microsoft.com/v1.0"
    outlook_redirect_uri: str = ""
    microsoft_token_cache_path: Path = Path("data/microsoft_oauth_tokens.json")
    public_webhook_url: str = ""

    reply_confidence_threshold: float = Field(default=0.85, ge=0, le=1)
    backup_retention_days: int = Field(default=30, ge=1, le=365)
    scheduler_timezone: str = "Europe/Istanbul"
    use_inline_tasks: bool = False

    @field_validator("cors_origins", "ai_fallbacks", mode="before")
    @classmethod
    def parse_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    def ensure_directories(self) -> None:
        if self.app_env.casefold() == "production":
            outlook_requested = bool(
                self.microsoft_tenant_id
                or self.microsoft_client_id
                or self.microsoft_client_secret
                or self.public_webhook_url
            )
            if outlook_requested and (
                self.microsoft_client_state in PLACEHOLDER_SECRETS
                or len(self.microsoft_client_state) < 32
            ):
                raise ValueError(
                    "Üretimde MICROSOFT_CLIENT_STATE güçlü ve benzersiz olmalıdır"
                )
            if self.email_provider == "gmail" and (
                self.gmail_client_state in PLACEHOLDER_SECRETS
                or len(self.gmail_client_state) < 32
            ):
                raise ValueError(
                    "Üretimde GMAIL_CLIENT_STATE güçlü ve benzersiz olmalıdır"
                )
            if self.public_webhook_url and not self.public_webhook_url.startswith(
                "https://"
            ):
                raise ValueError("Üretimde PUBLIC_WEBHOOK_URL HTTPS olmalıdır")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.excel_path.parent.mkdir(parents=True, exist_ok=True)
        self.checkpoint_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.rag_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.microsoft_token_cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.gmail_token_cache_path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def is_ai_configured(self) -> bool:
        if self.ai_provider == "gemini_api":
            return bool(self.gemini_api_key.strip())
        if self.ai_provider == "zai_api":
            return bool(self.zai_api_key.strip() and self.zai_base_url.strip())
        if self.ai_provider == "openrouter":
            return bool(
                self.openrouter_api_key.strip()
                and self.openrouter_base_url.strip()
                and self.openrouter_model.strip()
            )
        return bool(self.google_cloud_project.strip() and self.google_cloud_location.strip())

    @property
    def is_apollo_configured(self) -> bool:
        return bool(self.apollo_api_key)

    @property
    def is_outlook_configured(self) -> bool:
        base = all(
            [
                self.microsoft_tenant_id,
                self.microsoft_client_id,
                self.microsoft_client_secret,
                self.microsoft_mailbox,
            ]
        )
        if self.microsoft_auth_mode == "application":
            return base and self.microsoft_mailbox.casefold() != "me"
        return base and bool(self.outlook_redirect_uri) and self.microsoft_token_cache_path.is_file()

    @property
    def is_gmail_authorization_ready(self) -> bool:
        return all(
            (
                self.gmail_client_id.strip(),
                self.gmail_client_secret.strip(),
                self.gmail_redirect_uri.strip(),
                self.gmail_client_state.strip(),
            )
        )


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
