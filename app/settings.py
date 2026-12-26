"""Environment-driven settings. Everything tunable lives here."""
from __future__ import annotations
from dotenv import load_dotenv
load_dotenv()
import os
from dataclasses import dataclass, field, fields


def _b(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    # --- TMS ---
    tms_base_url: str = field(default_factory=lambda: os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net"))
    tms_api_key: str = field(default_factory=lambda: os.getenv("TMS_API_KEY", ""))
    tms_auto_tenant: bool = field(default_factory=lambda: _b("TMS_AUTO_TENANT", True))
    tms_rate_per_min: int = field(default_factory=lambda: int(os.getenv("TMS_RATE_PER_MIN", "30")))
    tms_rate_safety: int = field(default_factory=lambda: int(os.getenv("TMS_RATE_SAFETY", "2")))
    tms_reserve_for_writes: int = field(default_factory=lambda: int(os.getenv("TMS_RESERVE_FOR_WRITES", "8")))
    tms_timeout_s: float = field(default_factory=lambda: float(os.getenv("TMS_TIMEOUT_S", "10")))
    tms_max_retries: int = field(default_factory=lambda: int(os.getenv("TMS_MAX_RETRIES", "6")))
    tms_backoff_base_s: float = field(default_factory=lambda: float(os.getenv("TMS_BACKOFF_BASE_S", "0.5")))
    tms_backoff_cap_s: float = field(default_factory=lambda: float(os.getenv("TMS_BACKOFF_CAP_S", "20")))
    # --- app ---
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", "ndr_rescue.db"))
    enable_eval_hooks: bool = field(default_factory=lambda: _b("ENABLE_EVAL_HOOKS", False))
    poll_enabled: bool = field(default_factory=lambda: _b("POLL_ENABLED", True))
    poll_interval_s: int = field(default_factory=lambda: int(os.getenv("POLL_INTERVAL_S", "60")))
    max_new_per_cycle: int = field(default_factory=lambda: int(os.getenv("MAX_NEW_PER_CYCLE", "25")))
    reminder_after_s: int = field(default_factory=lambda: int(os.getenv("REMINDER_AFTER_S", "7200")))
    handoff_after_s: int = field(default_factory=lambda: int(os.getenv("HANDOFF_AFTER_S", "14400")))
    writeback_retry_s: int = field(default_factory=lambda: int(os.getenv("WRITEBACK_RETRY_S", "30")))
    ops_token: str = field(default_factory=lambda: os.getenv("OPS_TOKEN", ""))
    public_url: str = field(default_factory=lambda: os.getenv("PUBLIC_URL", ""))
    hash_secret: str = field(default_factory=lambda: os.getenv("HASH_SECRET", "change-me-in-prod"))
    brands_config: str = field(default_factory=lambda: os.getenv("BRANDS_CONFIG", "config/brands.yaml"))
    support_line: str = field(default_factory=lambda: os.getenv("SUPPORT_LINE", ""))
    # --- optional Twilio channels ---
    twilio_account_sid: str = field(default_factory=lambda: os.getenv("TWILIO_ACCOUNT_SID", ""))
    twilio_auth_token: str = field(default_factory=lambda: os.getenv("TWILIO_AUTH_TOKEN", ""))
    twilio_whatsapp_from: str = field(default_factory=lambda: os.getenv("TWILIO_WHATSAPP_FROM", ""))
    twilio_voice_from: str = field(default_factory=lambda: os.getenv("TWILIO_VOICE_FROM", ""))
    twilio_validate_signature: bool = field(default_factory=lambda: _b("TWILIO_VALIDATE_SIGNATURE", True))
    twilio_timeout_s: float = field(default_factory=lambda: float(os.getenv("TWILIO_TIMEOUT_S", "10")))
    # --- LLM fallback (optional; rules handle the common paths with zero LLM cost) ---
    llm_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "gemini-2.5-flash"))
    rewrite_enabled: bool = field(default_factory=lambda: _b("REWRITE_ENABLED", True))
    rewrite_model: str = field(default_factory=lambda: os.getenv("REWRITE_MODEL", "gemini-2.5-flash"))
    rewrite_timeout_s: float = field(default_factory=lambda: float(os.getenv("REWRITE_TIMEOUT_S", "6")))
    cost_rw_in_per_mtok_inr: float = field(default_factory=lambda: float(os.getenv("COST_RW_IN_PER_MTOK_INR", "26")))
    cost_rw_out_per_mtok_inr: float = field(default_factory=lambda: float(os.getenv("COST_RW_OUT_PER_MTOK_INR", "213")))
    # --- cost model (INR). Defaults are assumptions: see docs/discovery.md ---
    cost_template_msg_inr: float = field(default_factory=lambda: float(os.getenv("COST_TEMPLATE_MSG_INR", "0.15")))
    cost_session_msg_inr: float = field(default_factory=lambda: float(os.getenv("COST_SESSION_MSG_INR", "0.0")))
    cost_llm_in_per_mtok_inr: float = field(default_factory=lambda: float(os.getenv("COST_LLM_IN_PER_MTOK_INR", "26")))
    cost_llm_out_per_mtok_inr: float = field(default_factory=lambda: float(os.getenv("COST_LLM_OUT_PER_MTOK_INR", "213")))
    rto_cost_saved_inr: float = field(default_factory=lambda: float(os.getenv("RTO_COST_SAVED_INR", "175")))


def load_settings(**overrides) -> Settings:
    s = Settings()
    valid = {f.name for f in fields(Settings)}
    for k, v in overrides.items():
        if k not in valid:
            raise TypeError(f"unknown setting {k}")
        setattr(s, k, v)
    return s
