from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        hide_input_in_errors=True, protected_namespaces=("settings_",)
    )
    llm_provider: Literal["gemini", "sarvam"] = "sarvam"
    whisper_model: str = "base.en"
    model_dir: Path = Path("models")
    gemini_model: Literal["gemini-3.5-flash-lite"] = "gemini-3.5-flash-lite"
    gemini_api_key: SecretStr = SecretStr("")
    sarvam_api_key: SecretStr = SecretStr("")
    sarvam_model: Literal["sarvam-105b-conversations"] = "sarvam-105b-conversations"
    helpdesk_trace: bool = False
    helpdesk_browser_trace: bool = False
    helpdesk_trace_content: bool = False
    helpdesk_generate: bool = False

    @property
    def model_id(self) -> str:
        if self.llm_provider == "sarvam":
            return self.sarvam_model
        return self.gemini_model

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
