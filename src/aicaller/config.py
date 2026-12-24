from dataclasses import dataclass

from pydantic_settings import BaseSettings, SettingsConfigDict


@dataclass(frozen=True)
class TimeoutBudgets:
    """Versioned timeout and retry budgets from docs/TIMEOUT_FAILURE_MATRIX.md."""

    version: str = "1"
    webhook_ack_seconds: float = 2.0
    human_ring_seconds: float = 7.0
    ai_answer_timeout_seconds: float = 3.0
    media_connect_seconds: float = 2.0
    stt_timeout_seconds: float = 1.5
    llm_ttft_seconds: float = 1.0
    tts_first_audio_seconds: float = 0.8
    e2e_response_seconds: float = 2.0
    barge_in_ms: int = 250
    takeover_bridge_seconds: float = 3.0
    ws_reconnect_max_attempts: int = 2
    postprocess_seconds: float = 30.0

    def __post_init__(self) -> None:
        positive_fields = (
            ("webhook_ack_seconds", self.webhook_ack_seconds),
            ("ai_answer_timeout_seconds", self.ai_answer_timeout_seconds),
            ("media_connect_seconds", self.media_connect_seconds),
            ("stt_timeout_seconds", self.stt_timeout_seconds),
            ("llm_ttft_seconds", self.llm_ttft_seconds),
            ("tts_first_audio_seconds", self.tts_first_audio_seconds),
            ("e2e_response_seconds", self.e2e_response_seconds),
            ("barge_in_ms", self.barge_in_ms),
            ("takeover_bridge_seconds", self.takeover_bridge_seconds),
            ("postprocess_seconds", self.postprocess_seconds),
        )
        for name, value in positive_fields:
            if value <= 0:
                raise ValueError(f"{name} must be positive")
        if self.human_ring_seconds < 0:
            raise ValueError("human_ring_seconds must be non-negative")
        if self.ws_reconnect_max_attempts < 0:
            raise ValueError("ws_reconnect_max_attempts must be non-negative")


class Settings(BaseSettings):
    app_name: str = "Aicaller"
    app_version: str = "0.1.0"
    app_env: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000
    telephony_provider: str = "exotel"
    database_url: str = ""
    redis_url: str = ""
    object_storage_endpoint: str = ""
    object_storage_bucket: str = ""
    object_storage_access_key: str = ""
    object_storage_secret_key: str = ""
    exotel_api_key: str = ""
    exotel_api_token: str = ""
    ai_provider: str = "openai"
    openai_api_key: str = ""
    human_phone_number: str = ""
    dashboard_auth_secret: str = ""
    webhook_ack_timeout_seconds: float = 2.0
    human_ring_seconds: float = 7.0
    ai_answer_timeout_seconds: float = 3.0
    media_connect_timeout_seconds: float = 2.0
    stt_timeout_seconds: float = 1.5
    llm_ttft_timeout_seconds: float = 1.0
    tts_first_audio_timeout_seconds: float = 0.8
    e2e_response_timeout_seconds: float = 2.0
    barge_in_budget_ms: int = 250
    takeover_bridge_timeout_seconds: float = 3.0
    ws_reconnect_max_attempts: int = 2
    postprocess_timeout_seconds: float = 30.0
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="",
        case_sensitive=False,
        extra="ignore",
    )

    def timeout_budgets(self) -> TimeoutBudgets:
        return TimeoutBudgets(
            webhook_ack_seconds=self.webhook_ack_timeout_seconds,
            human_ring_seconds=self.human_ring_seconds,
            ai_answer_timeout_seconds=self.ai_answer_timeout_seconds,
            media_connect_seconds=self.media_connect_timeout_seconds,
            stt_timeout_seconds=self.stt_timeout_seconds,
            llm_ttft_seconds=self.llm_ttft_timeout_seconds,
            tts_first_audio_seconds=self.tts_first_audio_timeout_seconds,
            e2e_response_seconds=self.e2e_response_timeout_seconds,
            barge_in_ms=self.barge_in_budget_ms,
            takeover_bridge_seconds=self.takeover_bridge_timeout_seconds,
            ws_reconnect_max_attempts=self.ws_reconnect_max_attempts,
            postprocess_seconds=self.postprocess_timeout_seconds,
        )


settings = Settings()
