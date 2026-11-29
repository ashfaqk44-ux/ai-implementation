"""Central configuration (README section 4: model name, dormancy days, thresholds, paths).

Values come from environment variables or a local `.env` file. Secrets are held as
`SecretStr` so they are masked in repr/str and never end up in logs by accident.
Switching from the mock to the real Pixxi API is a configuration change only:
set PIXXI_MODE=real, PIXXI_BASE_URL=https://dataapi.pixxicrm.ae and PIXXI_TOKEN.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

PIXXI_REAL_BASE_URL = "https://dataapi.pixxicrm.ae"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Pixxi (test bed: mock until real access exists; see docs/decisions.md) ---
    pixxi_mode: Literal["mock", "real"] = "mock"
    pixxi_base_url: str = "http://127.0.0.1:8001"
    pixxi_token: SecretStr | None = None  # sent as X-PIXXI-TOKEN
    pixxi_app_name: str = "PixxiAgents"  # {AppName} path segment on addLog
    pixxi_timeout_seconds: float = 15.0
    # Real API: at least 2 s between read requests (writes are exempt). 0 disables.
    pixxi_min_read_interval: float = 2.0
    pixxi_page_size: int = Field(default=100, ge=1, le=500)
    pixxi_max_retries_on_429: int = 3
    # Pixxi timestamps carry no timezone; assumed Gulf Standard Time (unverified).
    pixxi_timezone: str = "Asia/Dubai"

    # --- Webhook receiver (C3) ---
    webhook_secret: SecretStr | None = None  # required as ?key=... on callback URLs
    webhook_public_base_url: str = "http://127.0.0.1:8002"
    # UPDATE_LEADS on a lead we wrote to within this many seconds is treated as self-caused.
    self_write_window_seconds: int = 120

    # --- LLM (C7). Optional until an agent needs it. ---
    # Provider is switchable; the declared evaluation model is still open (docs/decisions.md).
    llm_provider: Literal["openai", "anthropic"] = "openai"
    llm_model: str = "gpt-4.1-mini"
    llm_temperature: float = 0.0
    # Hard cap on output tokens per call, to keep API spend small.
    llm_max_tokens: int = Field(default=800, ge=1)
    # Spend guard: the LLM service refuses further calls after this many in one process.
    llm_max_calls_per_process: int = Field(default=50, ge=0)
    # USD per 1M tokens, used only to log an estimated cost per call. Defaults are OpenAI's
    # published gpt-4.1-mini list prices; update them when the model changes.
    llm_price_input_per_mtok: float | None = 0.40
    llm_price_output_per_mtok: float | None = 1.60
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None

    @property
    def llm_api_key(self) -> SecretStr | None:
        """The key for the selected provider (None if not set)."""
        return self.openai_api_key if self.llm_provider == "openai" else self.anthropic_api_key

    # --- Domain thresholds ---
    dormancy_days: int = 30
    budget_tolerance: float = 0.10  # +/- 10 percent, Section 3.12
    # M2 response prioritisation. Off = the baseline used in the evaluation's "without M2" runs:
    # every lead gets the same standard window and no LLM call (README section 9).
    m2_enabled: bool = True
    m2_baseline_window_hours: int = Field(default=24, ge=1)

    # --- C1 Scheduler (timer runs, e.g. dormancy checks). Off by default: each sweep can call the LLM. ---
    scheduler_enabled: bool = False
    scheduler_interval_minutes: float = Field(default=1440, gt=0)  # once a day

    # --- Paths ---
    data_dir: Path = PROJECT_ROOT / "data"
    state_db: Path = PROJECT_ROOT / "data" / "middleware.sqlite"  # write ledger, webhook dedup
    audit_log: Path = PROJECT_ROOT / "data" / "audit" / "writes.jsonl"
    checkpoint_db: Path = PROJECT_ROOT / "data" / "checkpoints.sqlite"
    eval_runs_dir: Path = PROJECT_ROOT / "eval" / "runs"


@lru_cache
def get_settings() -> Settings:
    return Settings()
