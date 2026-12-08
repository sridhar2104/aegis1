"""Runtime configuration. Reads environment variables (and an optional backend/.env file)."""
import os
import re
from pathlib import Path


def _load_dotenv() -> None:
    p = Path(__file__).resolve().parent.parent / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if v[:1] not in ('"', "'"):
            v = re.split(r"\s+#", v, maxsplit=1)[0]  # inline comment: "0.5   # note" -> "0.5"
        os.environ.setdefault(k.strip(), v.strip('"').strip("'"))


_load_dotenv()


def _bool(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


class Settings:
    # --- LLM ---
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    generation_llm_models: list[str] = [
        model.strip()
        for model in os.getenv(
            "GENERATION_LLM_MODELS",
            os.getenv("GEMINI_MODEL_FAST", "gemini-2.5-flash")
            + ","
            + os.getenv("GEMINI_MODEL_PRO", "gemini-2.5-pro"),
        ).split(",")
        if model.strip()
    ]
    model_fast: str = generation_llm_models[0] if generation_llm_models else "gemini-2.5-flash"
    model_pro: str = (
        generation_llm_models[1]
        if len(generation_llm_models) > 1
        else model_fast
    )
    # tried in order after the configured models when Gemini answers 503 "high demand" / 504 / 429
    llm_fallback_models: list[str] = [
        m.strip() for m in os.getenv(
            "LLM_FALLBACK_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.5-flash,gemini-3.7-flash"
        ).split(",") if m.strip()
    ]
    llm_timeout: float = float(os.getenv("LLM_TIMEOUT", "25"))
    llm_cache: bool = _bool("LLM_CACHE", "1")

    # --- storage ---
    # sqlite:///./aegis.db   or   postgresql://user:pass@host:5432/aegis
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./aegis.db")
    checkpoint_db: str = os.getenv("CHECKPOINT_DB", "./checkpoints.db")

    # --- simulation ---
    sim_rate: float = float(os.getenv("SIM_RATE", "0.5"))  # simulated minutes per real second
    sim_start: str = os.getenv("SIM_START", "15:50")
    seed: int = int(os.getenv("SEED", "42"))
    live_weather: bool = _bool("LIVE_WEATHER", "1")

    # --- ops policy ---
    auto_approve_low: bool = _bool("AUTO_APPROVE_LOW", "0")
    manual_decision_baseline_min: float = float(os.getenv("MANUAL_DECISION_BASELINE_MIN", "45"))

    # --- sign-in (see app/auth.py) ---
    auth_enabled: bool = _bool("AUTH_ENABLED", "1")

    # --- web ---
    cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",")]
    portal_base: str = os.getenv("PORTAL_BASE_URL", "http://localhost:3000")


settings = Settings()
