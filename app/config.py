"""
Configuration for the UAV propulsion selector.

The LLM is optional: it only turns a plain-English request into Requirements.
Any OpenAI-compatible endpoint works: OpenRouter, OpenAI, or Ollama (it serves /v1).
"""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parents[1]


def _csv(value: str) -> list[str]:
    return [x.strip() for x in value.split(",") if x.strip()]


class Config:
    DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
    STATIC_DIR = ROOT / "static"

    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama")  # "openrouter", "openai", "ollama" or "none"

    OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
    OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "google/gemma-4-31b-it:free")
    # Tried in order when the main model is rate-limited or down (OpenRouter `models` routing)
    OPENROUTER_FALLBACK_MODELS = _csv(os.getenv("OPENROUTER_FALLBACK_MODELS", "nvidia/nemotron-3-super-120b-a12b:free"))
    OPENROUTER_BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")

    OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
    OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")

    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
    OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL") or None

    LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "45"))

    @staticmethod
    def _real_key(key: str) -> bool:
        return bool(key) and not key.startswith("your-")

    @classmethod
    def llm_settings(cls) -> dict | None:
        """Client settings for the OpenAI SDK, or None when the LLM is disabled or has no key."""
        if cls.LLM_PROVIDER == "none":
            return None
        if cls.LLM_PROVIDER == "openrouter":
            if not cls._real_key(cls.OPENROUTER_API_KEY):
                return None
            return {
                "base_url": cls.OPENROUTER_BASE_URL, "api_key": cls.OPENROUTER_API_KEY, "model": cls.OPENROUTER_MODEL,
                "extra_body": {
                    "models": [cls.OPENROUTER_MODEL, *cls.OPENROUTER_FALLBACK_MODELS],
                    # only route to providers that honour tools + tool_choice, instead of silently ignoring them
                    "provider": {"require_parameters": True},
                },
                "extra_headers": {"X-Title": "UAV Propulsion Selector"},
            }
        if cls.LLM_PROVIDER == "openai":
            if not cls._real_key(cls.OPENAI_API_KEY):
                return None
            return {"base_url": cls.OPENAI_BASE_URL, "api_key": cls.OPENAI_API_KEY, "model": cls.OPENAI_MODEL}
        return {"base_url": cls.OLLAMA_BASE_URL.rstrip("/") + "/v1", "api_key": "ollama", "model": cls.OLLAMA_MODEL}

    @classmethod
    def llm_info(cls) -> dict:
        s = cls.llm_settings()
        return {"provider": cls.LLM_PROVIDER, "enabled": s is not None, "model": s["model"] if s else None}
