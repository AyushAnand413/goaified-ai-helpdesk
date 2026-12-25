from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        hide_input_in_errors=True, protected_namespaces=("settings_",)
    )
    llm_provider: Literal["ollama", "gemini", "sarvam"] = "ollama"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:4b"
    whisper_model: str = "base.en"
    model_dir: Path = Path("models")
    routing_version: Literal["a", "b", "c"] = "c"
    gemini_model: Literal["gemini-3.5-flash-lite"] = "gemini-3.5-flash-lite"
    gemini_api_key: SecretStr = SecretStr("")
    sarvam_api_key: SecretStr = SecretStr("")
    sarvam_model: Literal["sarvam-105b-conversations"] = "sarvam-105b-conversations"
    gemini_rpm: int = Field(5, ge=1, le=5)
    gemini_rpd: int = Field(20, ge=1, le=20)
    gemini_demo_reserve: int = Field(4, ge=4)
    gemini_verified_date: str = ""
    gemini_external_used: str = ""
    gemini_demo: bool = False
    helpdesk_trace: bool = False
    helpdesk_browser_trace: bool = False
    helpdesk_trace_content: bool = False
    helpdesk_generate: bool = False

    @property
    def model_id(self) -> str:
        if self.llm_provider == "sarvam":
            return self.sarvam_model
        return self.gemini_model if self.llm_provider == "gemini" else self.ollama_model

    def validate_web(self):
        if (
            self.llm_provider == "sarvam"
            and not self.sarvam_api_key.get_secret_value().strip()
        ):
            raise RuntimeError("Set SARVAM_API_KEY before starting Sarvam mode.")
        if (
            self.llm_provider == "gemini"
            and not self.gemini_api_key.get_secret_value().strip()
        ):
            raise RuntimeError(
                "Set GEMINI_API_KEY in your local .env before starting Gemini mode."
            )


EMBEDDING = "BAAI/bge-small-en-v1.5"
