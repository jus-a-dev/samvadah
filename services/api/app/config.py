"""Application settings. Every tunable value lives here and comes from the environment."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

API_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = API_ROOT.parents[1] if len(API_ROOT.parents) > 1 else API_ROOT

SttProvider = Literal["deepgram", "groq", "mock"]
TtsProvider = Literal["deepgram", "groq", "mock"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", API_ROOT / ".env"), extra="ignore", env_ignore_empty=True
    )

    # Application
    environment: Literal["development", "production", "test"] = "development"
    log_level: str = "INFO"
    secret_key: SecretStr = SecretStr("development-only-secret-change-me")
    cookie_secure: bool = False
    allowed_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    inference_mode: Literal["live", "mock"] = "live"

    # Database
    database_url: str = "postgresql://localhost:5432/samvadah"

    # Language model (any OpenAI-compatible endpoint)
    llm_base_url: str = "https://api.groq.com/openai/v1"
    groq_api_key: SecretStr | None = None
    llm_api_key: SecretStr | None = None
    llm_model_primary: str = "openai/gpt-oss-120b"
    llm_model_fast: str = "openai/gpt-oss-20b"
    llm_reasoning_effort: Literal["low", "medium", "high", ""] = "low"
    llm_temperature: float = Field(0.4, ge=0, le=2)
    llm_timeout_seconds: float = Field(30, gt=0)
    llm_max_wait_seconds: float = Field(12, ge=0)
    # Free-plan ceilings, per model. 0 means unlimited.
    llm_requests_per_minute: int = Field(10, ge=0)
    llm_requests_per_day: int = Field(100, ge=0)
    llm_tokens_per_minute: int = Field(8_000, ge=0)
    llm_tokens_per_day: int = Field(200_000, ge=0)

    # Speech to text
    stt_provider: SttProvider = "deepgram"
    stt_fallback_provider: Literal["groq", "none"] = "groq"
    deepgram_api_key: SecretStr | None = None
    deepgram_stt_url: str = "wss://api.deepgram.com/v2/listen"
    deepgram_stt_model: str = "flux-general-en"
    deepgram_eot_threshold: float = Field(0.8, ge=0.5, le=1.0)
    deepgram_eot_timeout_ms: int = Field(6_000, ge=500, le=60_000)
    # Excludes candidate audio and text from Deepgram's model improvement program.
    deepgram_opt_out: bool = True
    groq_stt_model: str = "whisper-large-v3-turbo"
    stt_language: str = "en"
    stt_low_confidence_threshold: float = Field(0.65, ge=0, le=1)

    # Text to speech
    tts_provider: TtsProvider = "deepgram"
    tts_fallback_provider: Literal["groq", "none"] = "groq"
    deepgram_tts_url: str = "https://api.deepgram.com/v1/speak"
    deepgram_tts_model: str = "aura-2-thalia-en"
    groq_tts_model: str = "canopylabs/orpheus-v1-english"
    groq_tts_voice: str = "hannah"
    tts_timeout_seconds: float = Field(15, gt=0)

    # Voice turn-taking
    answer_silence_seconds: float = Field(4.0, gt=0)
    answer_countdown_seconds: int = Field(3, ge=1, le=15)
    transcript_auto_submit_seconds: int = Field(6, ge=0, le=60)
    max_answer_seconds: int = Field(300, ge=30, le=1200)

    # Interview behaviour
    prompt_version: str = "v1"
    max_followups_per_topic: int = Field(2, ge=0, le=6)
    wrap_up_seconds: int = Field(75, ge=15)

    # Uploads
    resume_max_bytes: int = Field(5 * 1024 * 1024, gt=0)
    resume_max_pages: int = Field(12, gt=0)
    resume_parse_timeout_seconds: float = Field(15, gt=0)

    # Retention. 0 hours of audio means audio is never written to disk.
    audio_retention_hours: int = Field(0, ge=0)
    audio_dir: Path = REPO_ROOT / "data" / "audio"
    interview_retention_days: int = Field(0, ge=0)

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip().rstrip("/") for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def _check_production(self) -> Settings:
        if self.environment == "production":
            secret = self.secret_key.get_secret_value()
            if len(secret) < 32 or secret.startswith("development-only"):
                raise ValueError("SECRET_KEY must be a random value of at least 32 characters in production")
        return self

    @property
    def is_mock(self) -> bool:
        return self.inference_mode == "mock"

    @property
    def language_model_key(self) -> str | None:
        key = self.llm_api_key or self.groq_api_key
        return key.get_secret_value() if key else None

    @property
    def sqlalchemy_url(self) -> str:
        return "postgresql+psycopg://" + self.database_url.split("://", 1)[1]

    @property
    def psycopg_url(self) -> str:
        return "postgresql://" + self.database_url.split("://", 1)[1]

    def missing_keys(self) -> list[str]:
        """Names of the environment variables live mode still needs. Never returns values."""
        if self.is_mock:
            return []
        missing = []
        if not self.language_model_key:
            missing.append("GROQ_API_KEY")
        if "deepgram" in (self.stt_provider, self.tts_provider) and not self.deepgram_api_key:
            missing.append("DEEPGRAM_API_KEY")
        return missing


@lru_cache
def get_settings() -> Settings:
    return Settings()
